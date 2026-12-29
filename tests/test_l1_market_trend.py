"""L1's market-trend rule (Niclas 2026-12-16, "A på alla, bara spy"): SPY's last completed close against the mean of
the 50 completed closes ending there; today's partial bar is not read; fewer than 50 closes is unreadable."""
from datetime import date
from unittest.mock import patch

import pandas as pd

from backend.gate import l1_eligibility as l1m


def _closes(values, last: str):
    idx = pd.bdate_range(end=last, periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


def test_the_last_completed_close_against_its_50_day_mean():
    s = _closes([100.0] * 49 + [90.0], "2026-12-15")
    t = l1m.market_trend_from_closes(s, date(2026, 12, 16))
    assert t["date"] == "2026-12-15" and t["close"] == 90.0 and abs(t["sma"] - (49 * 100 + 90) / 50) < 1e-9
    assert t["close"] < t["sma"]


def test_todays_partial_bar_is_not_read():
    # A rally inside today's session must not lift the rule before the close: the 12-16 bar is dropped.
    s = _closes([100.0] * 49 + [90.0, 200.0], "2026-12-16")
    t = l1m.market_trend_from_closes(s, date(2026, 12, 16))
    assert t["date"] == "2026-12-15" and t["close"] == 90.0


def test_a_trend_nobody_answers_for_is_asked_once_and_still_fails_closed():
    l1m._trend_cache.clear()
    with patch("backend.data.yahoo_bars.download", side_effect=TimeoutError("no answer")) as asked:
        assert l1m._get_market_trend() is None and l1m._get_market_trend() is None and asked.call_count == 1
    l1m._trend_cache.clear()


def test_fewer_than_50_closes_is_unreadable():
    assert l1m.market_trend_from_closes(_closes([100.0] * 49, "2026-12-15"), date(2026, 12, 16)) is None


def test_a_failed_fetch_is_none_and_not_cached():
    l1m._trend_cache.clear()
    with patch("backend.data.yahoo_bars.download", side_effect=RuntimeError("down")):
        assert l1m._get_market_trend() is None
    assert "value" not in l1m._trend_cache


def test_the_market_day_is_new_york_s():
    # 00:30 in Stockholm on 12-17 is still 12-16 in New York: the 12-16 bar is then today's, not a completed one.
    from datetime import datetime
    from zoneinfo import ZoneInfo

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 16, 23, 30, tzinfo=ZoneInfo("UTC")).astimezone(tz)

    with patch("datetime.datetime", _Clock):
        assert l1m._market_today() == date(2026, 12, 16)
