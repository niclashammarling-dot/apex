"""PRODUCTION_GAP row 36 (fixed 2026-12-07): the engines' time stop counts NYSE sessions, as live's does
(market_calendar), not weekdays. A holiday inside a hold counted as a session and the stop fired a session early."""
from datetime import date, timedelta

import pytest

from backend.backtest import engine, engine_fast
from backend.market_calendar import count_sessions, sessions_after


@pytest.mark.parametrize("count", [engine_fast._trading_days_count, engine._trading_days_count])
def test_a_hold_across_thanksgiving_counts_sessions_not_weekdays(count):
    assert count("2026-11-25", "2026-11-27") == 1           # 11-26 closed: the parent counted 2
    assert count("2025-12-24", "2025-12-26") == 1           # 12-25 closed
    assert count("2026-11-25", "2026-11-25") == 0


def test_an_unparseable_date_raises_instead_of_reading_as_zero():
    with pytest.raises(ValueError):
        engine_fast._trading_days_count("garbage", "2026-11-27")


def test_the_fast_count_equals_live_s_count_across_years():
    """One definition: the year-schedule count equals sessions_after, which live and demo read."""
    start = date(2014, 12, 15)
    for k in range(0, 900, 150):                          # 6 starts x 5 spans: sessions_after reads mcal per pair
        s = start + timedelta(days=k)
        for span in (1, 3, 9, 30, 400):
            assert count_sessions(s, s + timedelta(days=span)) == sessions_after(s, s + timedelta(days=span))
