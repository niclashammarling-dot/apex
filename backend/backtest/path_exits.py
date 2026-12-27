"""One trade walked over its five-minute prices by the exits live runs: a resting stop, a target, and a lock that a poll every fifth minute lifts.

Written for cell P of the lock study (lock_path_2026_12, 2026-12-22) and read since by the studies of the target and of the exits. It has a
home of its own since the running system asks it too (backend/demo_watch.py, 2026-12-27), and that imports no dated research module.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from backend.backtest.exit_rules import STOP_SLIP_GAP_PCT, STOP_SLIP_INTRADAY_PCT

NY = ZoneInfo("America/New_York")


def regular(bars: list[dict]) -> list[tuple[str, float, float, float, float]]:
    """(New York time, open, high, low, close) of the bars inside the regular session, 09:30 to 16:00."""
    out = []
    for b in bars:
        t = datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(NY)
        if "09:30" <= t.strftime("%H:%M") < "16:00":
            out.append((t.strftime("%Y-%m-%d %H:%M"), float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"])))
    return out


def replay(bars: list[tuple], entry: float, lock: list[float], tp: float, sl: float) -> dict | None:
    """The first exit on the path with the lock as live runs it: before each bar the stop rests at the fixed stop or, once
    a poll has seen the trigger, at the highest polled price less the trail; the poll is the bar's close. None: still open."""
    trigger, trail = lock
    peak, fixed, target, day = entry, entry * (1 - sl), entry * (1 + tp), None
    for n, (t, o, h, low, c) in enumerate(bars):
        armed = peak >= entry * (1 + trigger)
        stop = max(fixed, peak * (1 - trail)) if armed else fixed
        first_of_day, day = t[:10] != day, t[:10]
        if o <= stop or low <= stop:
            gap = o <= stop
            slip = STOP_SLIP_GAP_PCT if gap and first_of_day else STOP_SLIP_INTRADAY_PCT
            fill = max((o if gap else stop) * (1 - slip), low)
            return {"pnl": fill / entry - 1, "reason": "TSL" if armed and stop > fixed else "SL", "at": t, "bars": n + 1}
        if h >= target:
            return {"pnl": max(o, target) / entry - 1, "reason": "TP", "at": t, "bars": n + 1}
        peak = max(peak, c)
    return None
