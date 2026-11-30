"""Allocation lag probe (2026-11-30): was each session's regime row written before the next open,
and how much does the allocation move from one session to the next? Read-only: the signal trace
and the DB opened mode=ro.

Niclas 2026-11-30: "Varför ingen ny allokering innan varje öppning? Känns som lagg att handla på
regime från flera dagar gammal data." Record: vault raw/notes/2026-11/
2026-11-30-apex-allocation-recomputed-before-every-open-from-the-last-close.md.

Usage: python scripts/allocation_lag_probe.py [--trace data/regime_signal_trace.jsonl] [--db data/apex.db]
"""
import argparse
import json
import sqlite3
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
STHLM = ZoneInfo("Europe/Stockholm")


def read_trace(path: Path) -> dict[str, dict[str, dict]]:
    """{date: {sector: record}}; the last record per (date, sector) wins, since replays append."""
    rows = {}
    with open(path) as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                rows[(r["date"], r["sector"])] = r
    by_date: dict[str, dict[str, dict]] = defaultdict(dict)
    for (d, s), r in rows.items():
        by_date[d][s] = r
    return dict(by_date)


def movement(by_date: dict[str, dict[str, dict]]) -> dict:
    dates = sorted(by_date)
    pairs = set_changes = any_change = invested = 0
    moves, post = [], []
    for a, b in zip(dates, dates[1:]):
        A, B = by_date[a], by_date[b]
        secs = sorted(set(A) & set(B))
        if not secs:
            continue
        pairs += 1
        invested += any(B[s]["allocation"] > 0 for s in secs)
        set_changes += {s for s in secs if A[s]["allocation"] > 0} != {s for s in secs if B[s]["allocation"] > 0}
        m = max(abs(B[s]["allocation"] - A[s]["allocation"]) for s in secs)
        any_change += m > 0
        if m > 0:
            moves.append(m)
        post += [abs(B[s]["posterior"] - A[s]["posterior"]) for s in secs]
    return {
        "sessions": len(dates), "first": dates[0] if dates else None, "last": dates[-1] if dates else None,
        "pairs": pairs, "invested": invested, "set_changes": set_changes, "any_change": any_change,
        "move_median": statistics.median(moves) if moves else None, "move_max": max(moves) if moves else None,
        "posterior_median": statistics.median(post) if post else None,
        "posterior_p90": sorted(post)[int(0.9 * len(post))] if post else None,
    }


def write_timing(db_path: Path, opens: list[tuple[str, datetime]]) -> list[dict]:
    """Per session with written_at: the latest write, the next open after it, and whether the write came first.
    `opens` is [(session date, market open as an aware datetime)], sorted."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT date, MAX(written_at) FROM sector_posterior_history "
                            "WHERE written_at IS NOT NULL GROUP BY date ORDER BY date").fetchall()
    finally:
        conn.close()
    out = []
    for d, wa in rows:
        t = datetime.fromisoformat(wa)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        nxt = next((o for od, o in opens if od > d), None)
        out.append({"session": d, "written": t, "next_open": nxt,
                    "before_open": nxt is not None and t < nxt})
    return out


def nyse_opens(start: str, end: str) -> list[tuple[str, datetime]]:
    import pandas_market_calendars as mcal
    sched = mcal.get_calendar("NYSE").schedule(start_date=start, end_date=end)
    return [(ts.date().isoformat(), row.market_open.to_pydatetime()) for ts, row in sched.iterrows()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trace", type=Path, default=ROOT / "data" / "regime_signal_trace.jsonl")
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "apex.db")
    ap.add_argument("--until", default="2026-12-31", help="last date of the NYSE calendar read")
    a = ap.parse_args(argv)
    m = movement(read_trace(a.trace))
    print(f"MOVEMENT: {m['sessions']} sessions {m['first']}..{m['last']}, {m['pairs']} pairs; "
          f"allocated in {m['invested']}; allocated set changed in {m['set_changes']}; "
          f"any allocation changed in {m['any_change']}; largest move median {m['move_median']}, max {m['move_max']}; "
          f"posterior move median {m['posterior_median']}, p90 {m['posterior_p90']}")
    timing = write_timing(a.db, nyse_opens("2026-01-01", a.until))
    late = [t for t in timing if not t["before_open"]]
    print(f"WRITE-TIMING: {len(timing)} sessions with written_at; {len(late)} written at or after the next open")
    for t in late:
        nxt = t["next_open"].astimezone(STHLM).strftime("%Y-%m-%d %H:%M") if t["next_open"] else "-"
        print(f"  LATE {t['session']}: written {t['written'].astimezone(STHLM):%Y-%m-%d %H:%M}, next open {nxt} Stockholm")
    for t in timing[-5:]:
        print(f"  {t['session']}: written {t['written'].astimezone(STHLM):%Y-%m-%d %H:%M} Stockholm")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
