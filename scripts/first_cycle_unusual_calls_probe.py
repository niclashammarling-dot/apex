"""First-cycle unusual_calls probe (2026-12-21, the Monday 12-21 order's row 8; Saturday 12-19 Inkommet 8).

Question: does an L5 rejection decided by unusual_calls' "no volume today" (the options market has not traded yet)
delay or lose an entry? L5 passes when the price group passes and either PCR or unusual_calls passes, and an L5 fail
starts no cooloff (lock_codes.COOLOFF_STOPS), so the ticker is evaluated again next cycle.

For each book, every gate row whose unusual_calls failed "no volume today" is classed pivotal when the price group
passed and PCR failed (the row's L5 verdict turned on it). For each pivotal ticker-day (New York date): minutes from
the open, whether a later row the same day passed L5, whether the ticker was entered (TRADE_EXECUTED) that day, and
the delay from the pivotal row to that entry.

Usage: venv/bin/python scripts/first_cycle_unusual_calls_probe.py DB   (read only, mode=ro)
"""
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def rows(con, table):
    return con.execute(f"SELECT timestamp, ticker, gate_decision, l5_positioning_checks, l5_positioning_pass FROM {table} "
                       "ORDER BY timestamp").fetchall()


def _checks(raw):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def price_pass(c):
    """l5_positioning.evaluate's price group: no error in either check and at least one passing."""
    pc = [c.get("relative_strength") or {}, c.get("volume_accumulation") or {}]
    return not any(x.get("error") for x in pc) and any(x.get("pass") for x in pc)


def measure(rs):
    by_day = defaultdict(list)
    for ts, t, dec, raw, l5 in rs:
        d = datetime.fromisoformat(ts).astimezone(NY)
        by_day[(t, d.date().isoformat())].append((d, dec, _checks(raw), l5))
    out = {"no_volume_rows": 0, "pivotal_rows": 0, "pivotal_days": [], "minutes_from_open": []}
    for (t, day), evs in sorted(by_day.items()):
        piv = None
        for d, dec, c, _l5 in evs:
            if not c or c.get("unusual_calls", {}).get("reason") != "no volume today":
                continue
            out["no_volume_rows"] += 1
            if price_pass(c) and not c.get("put_call_ratio", {}).get("pass"):
                out["pivotal_rows"] += 1
                piv = piv or d
                out["minutes_from_open"].append(round((d - d.replace(hour=9, minute=30, second=0, microsecond=0)).total_seconds() / 60))
        if piv is None:
            continue
        later_pass = next((d for d, dec, c, l5 in evs if d > piv and l5 == 1), None)   # the row's stored verdict
        entry = next((d for d, dec, c, l5 in evs if dec == "TRADE_EXECUTED"), None)
        out["pivotal_days"].append({"ticker": t, "day": day, "pivotal_at": piv.strftime("%H:%M"),
                                    "later_l5_pass": later_pass.strftime("%H:%M") if later_pass else None,
                                    "entered": entry.strftime("%H:%M") if entry else None,
                                    "delay_min": round((entry - piv).total_seconds() / 60) if entry and entry > piv else None})
    return out


def main(argv):
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print(__doc__.strip().splitlines()[-1]); return 0 if argv[:1] in (["-h"], ["--help"]) else 2
    con = sqlite3.connect(f"file:{argv[0]}?mode=ro", uri=True)
    for book, table in (("demo", "demo_gate_history"), ("live", "live_gate_history")):
        m = measure(rows(con, table))
        days = m["pivotal_days"]
        mins = sorted(m["minutes_from_open"])
        print(f"{book}: 'no volume today' rows {m['no_volume_rows']}, pivotal rows {m['pivotal_rows']}, pivotal ticker-days {len(days)}; "
              f"minutes from open min {mins[0] if mins else '-'} max {mins[-1] if mins else '-'}")
        print(f"  later L5 pass same day {sum(1 for d in days if d['later_l5_pass'])}, entered same day {sum(1 for d in days if d['entered'])}")
        for d in days:
            print(f"  {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
