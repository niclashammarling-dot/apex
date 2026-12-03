"""Intake funnel probe (2026-12-03): why did each live gate cycle end without an entry? The regime layer (no sector
open), the slots (every position taken), the score (no name in an open sector cleared it), held names, the price
against the largest notional, the calendar, or a later lock. Read-only: the DB opened mode=ro and the regime signal
trace.

The 10-05 condition (vault raw/inbox/ideas/2026-10-05-apex-universe-expansion-after-the-funnel-reads.md): the universe
is expanded only when the funnel shows candidates lost at intake rather than downstream. Niclas 2026-12-03: "Varför
skulle vi inte göra jobben? De ger oss data på hur vi kan utöka." Record: vault raw/notes/2026-12/
2026-12-03-apex-intake-funnel-where-live-cycles-end.md.

A ticker below its sector's score threshold, or with a stale signal, never gets a gate row (db.get_l3_score_candidates),
so the score's share is the universe per cycle minus the rows. A sector is open in session S when the trace's last
record before S gives it an allocation above zero (the allocation is written before each open from the last close).
The trace's reading is checked against the rows: a row in a sector the trace calls open must not carry the regime stop.

Usage: python scripts/intake_funnel_probe.py [--db data/apex.db] [--trace data/regime_signal_trace.jsonl]
                                             [--since 2026-11-02] [--until 2026-12-03] [--out DIR]
"""
import argparse
import json
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NY = ZoneInfo("America/New_York")

# Each stop code's stage, in the order a candidate meets them: the checks before the chain (held, then the price
# against the largest notional), then L1 in the chain (regime, calendar), then the later locks and execution.
STAGE_OF = {
    "FILTERED_L1_ELIGIBILITY_POSITION_OPEN": "held", "FILTERED_L1_ELIGIBILITY_COOLOFF": "held",
    "FILTERED_L1_ELIGIBILITY_EXIT_COOLOFF": "held", "FILTERED_L1_ELIGIBILITY_EXIT_COOLOFF_WIN": "held",
    "FILTERED_L1_ELIGIBILITY_BLOCKLIST": "held", "FILTERED_L1_ELIGIBILITY_BROKER_HOLDS": "held",
    "FILTERED_L1_ELIGIBILITY_BROKER_READ_FAILED": "held",
    "FILTERED_L1_ELIGIBILITY_NOTIONAL_TOO_SMALL": "price", "FILTERED_L1_ELIGIBILITY_PRICE_MISSING": "price",
    "FILTERED_L1_ELIGIBILITY_REGIME": "regime",
    "FILTERED_L1_ELIGIBILITY_MACRO_EVENT": "calendar", "FILTERED_L1_ELIGIBILITY_MACRO_PRE_EVENT": "calendar",
    "FILTERED_L1_ELIGIBILITY_VIX": "calendar",
    "TRADE_EXECUTED": "entered",
}
REACH = ["held", "price", "regime", "calendar", "portfolio", "later", "entered"]


def stage(code: str | None) -> str:
    if code in STAGE_OF:
        return STAGE_OF[code]
    if code and code.startswith("FILTERED_L0_"):
        return "portfolio"
    if code and code.startswith(("FILTERED_L2_", "FILTERED_L3_", "FILTERED_L4_", "FILTERED_L5_", "FILTERED_L6_")):
        return "later"
    return "unknown"


def read_trace(path: Path) -> dict[str, set[str]]:
    """{close date: open sectors}; the last record per (date, sector) wins, since replays append."""
    recs = {}
    with open(path) as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                recs[(r["date"], r["sector"])] = r
    out: dict[str, set[str]] = defaultdict(set)
    for (d, s), r in recs.items():
        out[d]
        if r["allocation"] > 0:
            out[d].add(s)
    return dict(out)


def open_sectors(trace: dict[str, set[str]], session: str) -> set[str] | None:
    """The sectors open in `session`: the trace's last close strictly before it; None when the trace has none."""
    before = [d for d in trace if d < session]
    return trace[max(before)] if before else None


def ny_date(ts: str) -> str:
    return datetime.fromisoformat(ts).astimezone(NY).date().isoformat()


def classify(cycle: dict, rows: list[dict], open_secs: set[str] | None) -> str:
    """Why the cycle ended as it did, in this order: an entry; every slot taken; no open sector; no name in an open
    sector cleared the score; otherwise the furthest stage any open-sector row reached."""
    if any(r["stop_code"] == "TRADE_EXECUTED" for r in rows):
        return "entered"
    if cycle["max_positions"] is not None and cycle["held"] is not None and cycle["held"] >= cycle["max_positions"]:
        return "slots full"
    if open_secs is None:
        return "no trace"
    if not open_secs:
        return "regime: no sector open"
    mine = [r for r in rows if r["sector"] in open_secs]
    if not mine:
        return "score: no open-sector name cleared it"
    reached = max((stage(r["stop_code"]) for r in mine), key=lambda s: REACH.index(s) if s in REACH else -1)
    return {"held": "held: open-sector names held or cooling", "price": "price above the largest notional",
            "regime": "regime stop in an open sector (trace disagrees)", "calendar": "calendar",
            "portfolio": "portfolio stop", "later": "a later lock"}.get(reached, "unknown")


def load(db: Path, since: str, until: str) -> tuple[list[dict], dict[str, list[dict]], list[tuple]]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cycles = [dict(started=r["started_at"], held=r["held_at_start"], max_positions=r["l2_risk_max_positions_count"],
                       reason=r["reason"], stale=r["stale_excluded"])
                  for r in conn.execute("SELECT * FROM gate_cycles WHERE job = 'run_live_gate' AND started_at >= ? "
                                        "AND started_at < ? ORDER BY started_at", (since, until))]
        rows: dict[str, list[dict]] = defaultdict(list)
        for r in conn.execute("SELECT cycle_started_at, ticker, sector, stop_code FROM live_gate_history WHERE "
                              "timestamp >= ? AND timestamp < ? AND gate_decision IS NOT NULL", (since, until)):
            rows[r["cycle_started_at"]].append(dict(ticker=r["ticker"], sector=r["sector"], stop_code=r["stop_code"]))
        trades = [(r["timestamp"], r["exited_at"]) for r in conn.execute(
            "SELECT timestamp, exited_at FROM live_trades WHERE outcome NOT IN ('CANCELLED', 'REJECTED')")]
    finally:
        conn.close()
    return cycles, dict(rows), trades


def open_at(trades: list[tuple], ts: str) -> int:
    """Live positions open at `ts`: entered at or before it and not exited before it. gate_cycles.held_at_start is
    written from 2026-11-09 (the 11-07 code's first start); an earlier cycle's count is recounted here, and the recount
    is held to held_at_start on every cycle that has both."""
    return sum(1 for t, x in trades if t <= ts and (x is None or x > ts))


def funnel(cycles: list[dict], rows: dict[str, list[dict]], trace: dict[str, set[str]],
           universe: dict[str, int], trades: list[tuple] | None = None) -> dict:
    n_universe = sum(universe.values())
    known_max = Counter(c["max_positions"] for c in cycles if c["max_positions"] is not None)
    assumed_max = known_max.most_common(1)[0][0] if known_max else None
    held_source, recount_match, recount_known = Counter(), 0, 0
    if trades is not None:
        for c in cycles:
            if c["held"] is not None:
                recount_known += 1
                recount_match += open_at(trades, c["started"]) == c["held"]
    filled = []
    for c in cycles:
        c = dict(c)
        if c["held"] is None and trades is not None and c["reason"] == "evaluated":
            c["held"], c["held_source"] = open_at(trades, c["started"]), "recount"
        else:
            c["held_source"] = "gate_cycles" if c["held"] is not None else "none"
        if c["max_positions"] is None and c["held"] is not None:
            c["max_positions"], c["held_source"] = assumed_max, c["held_source"] + ", max assumed"
        held_source[c["held_source"]] += 1
        filled.append(c)
    cycles = filled
    classes, by_session = Counter(), defaultdict(Counter)
    row_stages, disagree, past_closed = Counter(), [], []
    per_sector = {s: Counter() for s in universe}
    seen = set()
    for c in cycles:
        cr = rows.get(c["started"], [])
        seen.add(c["started"])
        session = ny_date(c["started"])
        secs = open_sectors(trace, session)
        k = classify(c, cr, secs)
        classes[k] += 1
        by_session[session][k] += 1
        for r in cr:
            row_stages[stage(r["stop_code"])] += 1
            if secs and r["sector"] in secs and r["stop_code"] == "FILTERED_L1_ELIGIBILITY_REGIME":
                disagree.append((c["started"], r["ticker"], r["sector"]))
            if secs is not None and r["sector"] not in secs and stage(r["stop_code"]) in ("calendar", "portfolio",
                                                                                         "later", "entered"):
                past_closed.append((c["started"], r["ticker"], r["sector"], r["stop_code"]))
        for s in (secs or ()):
            if s in per_sector:
                n = sum(1 for r in cr if r["sector"] == s)
                per_sector[s]["open cycles"] += 1
                per_sector[s]["candidate rows"] += n
                per_sector[s]["open cycles with no candidate"] += n == 0
    orphans = sum(len(v) for k, v in rows.items() if k not in seen)
    n_rows = sum(row_stages.values())
    return {
        "cycles": len(cycles), "sessions": len(by_session),
        "first_session": min(by_session) if by_session else None, "last_session": max(by_session) if by_session else None,
        "universe": n_universe,
        "ticker_cycles": n_universe * len(cycles),
        "score_or_stale": n_universe * len(cycles) - n_rows,
        "rows_by_stage": dict(row_stages),
        "cycle_class": dict(classes.most_common()),
        "by_session": {s: dict(v) for s, v in sorted(by_session.items())},
        "open_sectors_by_session": {s: sorted(open_sectors(trace, s) or []) for s in sorted(by_session)},
        "per_sector": {s: {"names": universe[s], **dict(v)} for s, v in per_sector.items() if v},
        # The trace against the rows, both ways: a regime stop in a sector it calls open, and a row past L1's regime
        # rule in a sector it calls closed. Either one means the trace is not the allocation the cycle read.
        "control_regime_rows_in_open_sectors": len(disagree), "control_examples": disagree[:5],
        "control_rows_past_regime_in_closed_sectors": len(past_closed), "control_closed_examples": past_closed[:5],
        "rows_outside_cycles": orphans,
        "held_source": dict(held_source), "assumed_max_positions": assumed_max,
        "held_range": [min((c["held"] for c in cycles if c["held"] is not None), default=None),
                       max((c["held"] for c in cycles if c["held"] is not None), default=None)],
        "control_recount_equals_held_at_start": [recount_match, recount_known],
    }


def producer(paths: list[Path]) -> dict:
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", *map(str, paths)],
                           capture_output=True, text=True).stdout.strip()
    return {"commit": head, "file_clean": not dirty}


def main(argv=None, universe: dict[str, int] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "apex.db"))
    ap.add_argument("--trace", default=str(ROOT / "data" / "regime_signal_trace.jsonl"))
    ap.add_argument("--since", default="2026-11-02")
    ap.add_argument("--until", default="2026-12-03")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if universe is None:
        from backend.ticker_config import get_sectors, tradable_tickers
        tradable = tradable_tickers()
        universe = {s: sum(t in tradable for t in v["tickers"]) for s, v in get_sectors().items()}
        universe = {s: n for s, n in universe.items() if n}
    cycles, rows, trades = load(Path(a.db), a.since, a.until)
    if not cycles:
        raise SystemExit(f"no live gate cycle in [{a.since}, {a.until})")
    out = funnel(cycles, rows, read_trace(Path(a.trace)), universe, trades)
    out["window"] = [a.since, a.until]
    out["producer"] = producer([Path(__file__)])
    text = json.dumps(out, indent=2, default=str)
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        (Path(a.out) / "intake_funnel.json").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
