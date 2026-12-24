"""NYSE sessions for hold counts (2026-11-14, codebase audit finding 7, R013).

The live and demo time stops counted weekdays (`pd.bdate_range`), so a holiday inside a
hold counted as a session and the stop fired a session early; Thanksgiving 2026-11-26 is
the next case. One count for both books, on the NYSE calendar the scheduler uses, in New
York dates. A half day (2026-11-27, close 13:00 ET) is one session. The regime exits'
staleness guards (live and demo) count the same way: a result from the last session before
a holiday is one session old, not two.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from loguru import logger

NY = ZoneInfo("America/New_York")


def require_calendar() -> None:
    """Refuse to start without the NYSE calendar (2026-12-17, Niclas: "jag tror på a, som du säger det ger fel dagar").

    Without pandas-market-calendars, sessions_after() falls back to weekdays: both time stops and both regime
    staleness guards count a holiday as a session (measured 2026-11-24 under /usr/bin/python3: 11-25..11-27 counted
    2, NYSE 1), and the only trace was a WARNING in the backend log plus that evening's CHECK 80/82/85/86/87/96
    "calendar unavailable" lines. Called first in the backend's lifespan, so a serving process never runs on the
    fallback; the launcher logs the failed start, the cycle watch mails within 45 min, CHECK 82 reads it that
    evening. Raises RuntimeError naming the cause."""
    try:
        import pandas_market_calendars as mcal
        mcal.get_calendar("NYSE")
    except Exception as e:
        raise RuntimeError(f"NYSE calendar unavailable ({e!r}): refusing to start. Hold counts and regime staleness "
                           f"would count weekdays; install pandas-market-calendars in this interpreter "
                           f"(requirements.txt)") from e


def _today_ny() -> date:
    return datetime.now(NY).date()


@lru_cache(maxsize=256)
def sessions_after(start: date, through: date) -> int:
    """NYSE sessions strictly after `start`, up to and including `through`.

    If the calendar cannot be read, weekdays are counted instead (holidays not skipped)
    and a WARNING says so, once per date pair (the result is cached)."""
    if through <= start:
        return 0
    try:
        import pandas_market_calendars as mcal
        sched = mcal.get_calendar("NYSE").schedule(start_date=start.isoformat(), end_date=through.isoformat())
        return sum(1 for ts in sched.index if ts.date() > start)
    except Exception as e:
        import pandas as pd
        logger.warning(f"NYSE calendar unavailable ({e}): hold count {start}..{through} counts weekdays, "
                       f"holidays not skipped")
        return max(0, len(pd.bdate_range(start, through)) - 1)


def session_after(start: date, n: int) -> date:
    """The n:th NYSE session strictly after `start` (sessions_after's other way round)."""
    if n < 1:
        raise ValueError(f"n must be 1 or more, not {n}")
    ahead = [d for y in (start.year, start.year + 1) for d in _nyse_year(y) if d > start]
    return ahead[n - 1]


@lru_cache(maxsize=64)
def _nyse_year(year: int) -> tuple[date, ...]:
    """Every NYSE session of `year`, in order. Raises if the calendar cannot be read."""
    import pandas_market_calendars as mcal
    sched = mcal.get_calendar("NYSE").schedule(start_date=f"{year}-01-01", end_date=f"{year}-12-31")
    return tuple(ts.date() for ts in sched.index)


def count_sessions(start: date, through: date) -> int:
    """NYSE sessions strictly after `start`, up to and including `through`: sessions_after's count, read from one
    schedule per year, for the backtest engines' time stop (PRODUCTION_GAP row 36, built 2026-12-07), which ask it
    for every open trade on every simulated day. No weekday fallback: a backtest without the calendar raises rather
    than count holidays as sessions, which is the defect this replaces."""
    from bisect import bisect_right
    if through <= start:
        return 0
    n = 0
    for y in range(start.year, through.year + 1):
        days = _nyse_year(y)
        n += bisect_right(days, through) - bisect_right(days, start)
    return n


def last_session_of_week(day: date) -> date | None:
    """The last NYSE session of `day`'s ISO week: Friday, or the day before a closed one (2026-12-25, 2027-01-01). None in a week
    without a session. Raises if the calendar cannot be read, as _nyse_year does."""
    monday = day - timedelta(days=day.weekday())
    sunday = monday + timedelta(days=6)
    held = [d for y in range(monday.year, sunday.year + 1) for d in _nyse_year(y) if monday <= d <= sunday]
    return held[-1] if held else None


def sessions_since(d: date) -> int:
    """NYSE sessions after date `d`, up to and including today's New York date."""
    return sessions_after(d, _today_ny())


def trading_days_since(iso_timestamp: str) -> int:
    """NYSE sessions held since an entry timestamp: sessions after the entry's New York
    date, up to and including today's New York date."""
    ts = datetime.fromisoformat(iso_timestamp)
    entry = ts.astimezone(NY).date() if ts.tzinfo else ts.date()
    return sessions_after(entry, _today_ny())
