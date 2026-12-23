"""The lock chain review (SIGNAL_REGISTER S19): what each lock takes away alone, what in L5 and in L1 is worth something, and
what Claude's rejections have rested on.

    venv/bin/python -m backend.backtest.lock_review_2026_12 OUT.json [--db data/apex.db]

Written before the run: vault raw/notes/2026-12/2026-12-23-apex-s19-lock-chain-review.md. Reads stored rows only: the wider
history's name-days (2000 to 2026, wider_history_2026_12) and the monthly read's events with their results (2026-12-18,
rejected_candidates_2026_10), split here by the group or the rule that stopped each.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import wider_history_2026_12 as wh
from backend.backtest.rejected_candidates_2026_10 import mde, within_day_perm

ROOT = Path(__file__).resolve().parents[2]
WHY = "raw/notes/2026-12/2026-12-23-apex-s19-lock-chain-review.md"
WIDER = Path("/home/promenix/apex-battery/wider-2026-12-22")
MONTHLY = Path("/home/promenix/apex-battery/t7-2026-12-18/t7-read-2026-12-18.rows.csv")
PRICE, OPTIONS = ("relative_strength", "volume_accumulation"), ("put_call_ratio", "unusual_calls")
PERMS = 10_000
SEED = 20261223
FEWEST = 10                                  # stops a group needs before it is compared with the entered trades
SINCE = "2026-07-07"                         # live's sample
# What a rejection of Claude's gives as its reason, L2's two rules first: the count (audit CHECK 84's own words) and the sector's room.
CAP = re.compile(r"max_sector_exposure|sector[_ ]cap|sector exposure[^.]{0,60}(?:cap|limit|max)|concentration", re.I)


def alone(d: pd.DataFrame) -> dict:
    """Per condition the share of the candidates it stops, and the share it stops with every other condition passing."""
    stops = pd.DataFrame({k: ~m.fillna(False).astype(bool) for k, m in wh.filters(d).items()})
    n = stops.sum(axis=1)
    return {"name-days": len(d), "pass every condition": float((n == 0).mean()),
            "conditions": {k: {"stops": float(stops[k].mean()), "stops alone": float((stops[k] & (n == 1)).mean())} for k in stops}}


def candidates(d: pd.DataFrame) -> pd.DataFrame:
    from backend.config import EXCLUDED_SECTORS
    return d[(d["score"] >= wh.THR) & ~d["sector"].isin(EXCLUDED_SECTORS)]


def group_of(checks: str | None) -> str:
    """Which of L5's two groups failed: a group passes when either of its checks does."""
    try:
        c = json.loads(checks or "")
    except ValueError:
        return "no checks stored"
    ok = {name: any((c.get(k) or {}).get("pass") for k in keys) for name, keys in (("price", PRICE), ("options", OPTIONS))}
    failed = [k for k, passed in ok.items() if not passed]
    return "both" if len(failed) == 2 else f"{failed[0]} only" if failed else "neither (a later rule)"


def labels(con: sqlite3.Connection, events: pd.DataFrame, layer: str) -> pd.Series:
    """The group (L5) or the rule (L1) behind each of the layer's events, from the last row of its lock that day."""
    from backend.gate.lock_codes import parse_stop_code
    owner = {"leading": "FILTERED_L5_POSITIONING", "eligibility": "FILTERED_L1_ELIGIBILITY"}[layer]
    out = []
    for t, d in zip(events["ticker"], events["d"]):
        r = con.execute("SELECT stop_code, l5_positioning_checks FROM live_gate_history WHERE ticker = ? AND substr(timestamp, 1, 10) = ? "
                        "AND gate_decision = ? ORDER BY timestamp DESC LIMIT 1", (t, d, owner)).fetchone()
        out.append("no row" if r is None else group_of(r[1]) if layer == "leading" else parse_stop_code(r[0])[1])
    return pd.Series(out, index=events.index)


def split(m: pd.DataFrame, layer: str, label: pd.Series, rng: np.random.Generator, perms: int = PERMS) -> dict:
    """Each part of the layer's stops against the entered trades of the same days: points a trade entered less stopped, and
    after ten days."""
    sd = float(m.loc[m["layer"].isin(["entered", layer]), "pnl"].std())
    out = {}
    for name, idx in label.groupby(label).groups.items():
        part = pd.concat([m[m["layer"] == "entered"], m.loc[idx].assign(layer=name)])
        row = {"n": len(idx), "mean": float(m.loc[idx, "pnl"].mean())}
        if len(idx) >= FEWEST:
            row |= {k: within_day_perm(part, "entered", name, k, perms, rng) for k in ("pnl", "fwd10")}
            row["sees"] = mde(sd, row["pnl"]["n_a"], row["pnl"]["n_g"])
        out[str(name)] = row
    return out


def reason_of(why: str | None) -> str:
    """The rule a rejection rests on: the position count, the sector's cap, or something neither L2 rule says."""
    from audit.checks_gate import _C84_CITED
    text = why or ""
    if _C84_CITED.search(text):
        return "the position count (L2)"
    return "the sector's cap (L2)" if CAP.search(text) and "not the primary concern" not in text else "its own"


def claude(con: sqlite3.Connection, table: str) -> dict:
    """Claude's first judgement on each ticker-day since SINCE: approved, no answer, or rejected and on what."""
    from backend.gate.lock_codes import stop_code
    first: dict[tuple[str, str], tuple] = {}
    for ts, t, ok, code, why in con.execute(f"SELECT timestamp, ticker, l6_review_pass, stop_code, decision_reason FROM {table} "
                                            "WHERE l6_review_pass IS NOT NULL AND timestamp >= ? ORDER BY timestamp", (SINCE,)):
        first.setdefault((t, ts[:10]), (ok, code, why))
    out: dict = {"ticker-days": len(first), "approved": 0, "no answer": 0, "rejected": {}}
    for ok, code, why in first.values():
        if ok:
            out["approved"] += 1
        elif code == stop_code(6, "claude"):
            out["rejected"][r] = out["rejected"].get(r := reason_of(why), 0) + 1
        else:
            out["no answer"] += 1
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--db", type=Path, default=ROOT / "data/apex.db")
    a = ap.parse_args(argv)
    cols = ["date", "ticker", "sector", "score", "allocated", "trend", "vix", "rs", "etf5"]
    d = pd.concat([pd.read_parquet(WIDER / f"rows_{w}.parquet", columns=cols) for w in wh.RUNS])
    m = pd.read_csv(MONTHLY)
    m = m[m["covered"]]
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    rng = np.random.default_rng(SEED)
    out: dict = {"what each condition takes away": alone(candidates(d)), "entered": {"n": int((m["layer"] == "entered").sum()), "mean": float(m.loc[m["layer"] == "entered", "pnl"].mean())}}
    for layer, name in (("leading", "L5 by the group that failed"), ("eligibility", "L1 by rule")):
        out[name] = split(m, layer, labels(con, m[m["layer"] == layer], layer), rng)
    five = labels(con, m[m["layer"] == "leading"], "leading")
    x = m.assign(layer=five.reindex(m.index).fillna(m["layer"]))
    out["L5, options only against price only"] = within_day_perm(x, "price only", "options only", "pnl", PERMS, rng)
    out["Claude's first word on each ticker-day"] = {t.split("_")[0]: claude(con, t) for t in ("live_gate_history", "demo_gate_history")}
    archive.write(a.out, out, why=WHY)
    return 0


if __name__ == "__main__":
    sys.exit(main())
