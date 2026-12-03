"""The NYSE calendar is built once per year (2026-12-03, Saturday 12-05 order, core 6).

Until then `scheduler._nyse_session_bounds` built one schedule per date under a 32-date cache. The ops-window
tests' window grew by one date a day, so their time grew with the calendar and not the code: 67 dates and
20-22 s per test on 12-03. The direction (Niclas 2026-12-03): build the calendar once and fix the test's
window, rather than raise the cache's limit.
"""
from datetime import date, datetime, timedelta

import pandas_market_calendars as mcal
import pytest

import backend.scheduler as sch
from backend.scheduler import NY


def _per_date(ds: str):
    """The pre-12-03 path: one schedule for the one date."""
    s = mcal.get_calendar("NYSE").schedule(start_date=ds, end_date=ds)
    if s.empty:
        return None
    r = s.iloc[0]
    return r["market_open"].tz_convert(NY).to_pydatetime(), r["market_close"].tz_convert(NY).to_pydatetime()


@pytest.mark.parametrize("ds", [
    "2026-09-17",                # full session
    "2026-11-26", "2026-11-27",  # Thanksgiving, then the 13:00 half day
    "2026-12-24", "2026-12-25",  # half day, holiday
    "2026-12-05",                # Saturday
    "2026-12-31", "2027-01-01", "2027-01-04",   # across the year boundary
])
def test_year_table_equals_the_per_date_schedule(ds):
    assert sch._nyse_session_bounds(ds) == _per_date(ds)


def test_half_day_closes_at_13_and_holiday_is_none():
    assert sch._nyse_session_bounds("2026-11-27")[1] == datetime(2026, 11, 27, 13, 0, tzinfo=NY)
    assert sch._nyse_session_bounds("2026-11-26") is None


def test_the_calendar_is_built_once_per_year(monkeypatch):
    calls = []
    real = mcal.get_calendar

    class _Counting:
        def __init__(self, cal):
            self.cal = cal

        def schedule(self, **kw):
            calls.append((kw["start_date"], kw["end_date"]))
            return self.cal.schedule(**kw)

    monkeypatch.setattr(mcal, "get_calendar", lambda name: _Counting(real(name)))
    sch._nyse_year.cache_clear()
    try:
        days = [(date(2026, 11, 1) + timedelta(days=i)).isoformat() for i in range(120)]   # into 2027
        for _ in range(2):                         # a second pass, as get_market_window and _regime_due make
            for ds in days:
                sch._nyse_session_bounds(ds)
        assert calls == [("2026-01-01", "2026-12-31"), ("2027-01-01", "2027-12-31")]
    finally:
        sch._nyse_year.cache_clear()               # the next caller rebuilds from the real calendar


def test_a_calendar_failure_is_not_cached(monkeypatch):
    sch._nyse_year.cache_clear()
    real = mcal.get_calendar
    monkeypatch.setattr(mcal, "get_calendar", lambda name: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        sch._nyse_session_bounds("2026-12-03")
    monkeypatch.setattr(mcal, "get_calendar", real)
    assert sch._nyse_session_bounds("2026-12-03") is not None
    sch._nyse_year.cache_clear()


def test_a_malformed_date_raises_rather_than_reads_as_a_non_session():
    with pytest.raises(ValueError):
        sch._nyse_session_bounds("2026-13-01")


def test_the_ops_window_reads_its_clock_through_the_seam(tmp_path, monkeypatch):
    """Positive control for the fixed test window: the sessions end at the seam's date, not the real today."""
    import backend.routers.signals_router as sr
    from backend.db import init_db
    init_db()
    monkeypatch.setattr(sr, "_LOG_DIR", tmp_path)
    monkeypatch.setattr(sr, "_window_now", lambda: datetime(2026, 10, 8, 12, 0, tzinfo=NY))
    dates = [s["date"] for s in sr.get_market_window(days=10)["sessions"]]
    assert dates == ["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02",
                     "2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08"]
