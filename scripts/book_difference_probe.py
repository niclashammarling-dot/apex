"""Where demo and live differ on the same signal, column by column, and why their stops differ (read-only).

The figures behind vault ruling R218's question (demo's config against live's; Niclas 2026-12-22: "vilka som borde vara
samma och vilka som kan skilja"). A pair is the first row each book wrote for the same ticker, signal_ts and bar_date.
A differing stop is the book's own state when either stop is a rule on its positions, exits, cooloff, account size or
portfolio limits; the rest are read as config, timing or a separate model call.

Usage: PYTHONPATH=. venv/bin/python scripts/book_difference_probe.py [SINCE, default 2026-11-23] [DB, default data/apex.db]
"""
import collections
import json
import sqlite3
import sys

OWN = ("POSITION_OPEN", "COOLOFF", "NOTIONAL", "L0_", "OVERFLOW", "SECTOR_CAP", "MAX_POS", "BROKER", "BLOCKLIST", "DRAWDOWN")
KEYS = {"id", "timestamp", "ticker", "signal_ts", "bar_date", "cycle_started_at"}


def main(since: str = "2026-11-23", db: str = "data/apex.db") -> None:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    held: dict = {}
    for book in ("demo", "live"):
        for r in conn.execute(f"SELECT * FROM {book}_gate_history WHERE timestamp >= ? ORDER BY id", (since,)):
            if r["signal_ts"]:
                held.setdefault((r["ticker"], r["signal_ts"], r["bar_date"]), {}).setdefault(book, r)
    pairs = [(v["demo"], v["live"]) for v in held.values() if len(v) == 2]
    print(f"signals both books hold since {since}: {len(pairs)}")
    if not pairs:
        return
    for col in sorted((set(pairs[0][0].keys()) & set(pairs[0][1].keys())) - KEYS):
        both = [(a[col], b[col]) for a, b in pairs if a[col] is not None and b[col] is not None]
        print(f"  {col:30} both set {len(both):5}  differ {sum(a != b for a, b in both):5}")
    stops = [(a["stop_code"], b["stop_code"]) for a, b in pairs if a["stop_code"] != b["stop_code"]]
    rest = [s for s in stops if not any(k in (s[0] or "") or k in (s[1] or "") for k in OWN)]
    print(f"stops differ {len(stops)}: the book's own state {len(stops) - len(rest)}, other {len(rest)} "
          f"{dict(collections.Counter(rest))}")
    sub: collections.Counter = collections.Counter()
    for a, b in pairs:
        if a["l5_positioning_checks"] and b["l5_positioning_checks"]:
            x, y = json.loads(a["l5_positioning_checks"]), json.loads(b["l5_positioning_checks"])
            for k in x:
                if isinstance(x[k], dict) and isinstance(y.get(k), dict):
                    sub[k, "read by both"] += 1
                    sub[k, "opposite verdicts"] += x[k].get("pass") != y[k].get("pass")
    for (k, what), n in sorted(sub.items()):
        print(f"  L5 {k}: {what} {n}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
