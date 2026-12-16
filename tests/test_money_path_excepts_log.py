"""R159 b's money-path read (2026-12-16): a failed fetch on the live money path names its cause in the log instead of
passing in silence; the value it returns is the documented fallback."""
from unittest.mock import MagicMock, patch

import pandas as pd

from backend import live_trades_tracker, wallet
from backend.gate import l4_sentiment


def test_rss_failure_is_logged_and_judged_without_headlines():
    with patch("backend.data.fetcher_rss.fetch_headlines", side_effect=RuntimeError("feed down")), \
         patch.object(l4_sentiment, "logger") as log:
        assert l4_sentiment._fetch_rss("AAPL") == []
    assert "feed down" in log.warning.call_args[0][0] and "AAPL" in log.warning.call_args[0][0]


def test_rss_headlines_pass_through():
    items = [{"headline": "a"}, {"headline": ""}, {"headline": "b"}]
    with patch("backend.data.fetcher_rss.fetch_headlines", return_value=items):
        assert l4_sentiment._fetch_rss("AAPL") == ["a", "b"]


def _ticker(closes=None, error=None):
    t = MagicMock()
    if error:
        t.history.side_effect = error
    else:
        t.history.return_value = pd.DataFrame({"Close": closes})
    return t


def test_down_day_history_failure_is_logged_in_both_books():
    for mod in (wallet, live_trades_tracker):
        with patch.object(mod.yf, "Ticker", return_value=_ticker(error=RuntimeError("yahoo down"))), \
             patch.object(mod, "logger") as log:
            assert mod._ticker_consecutive_down_days("XOM", 3) is False
        assert "yahoo down" in log.warning.call_args[0][0] and "XOM" in log.warning.call_args[0][0]


def test_down_days_are_counted_on_real_closes():
    for mod in (wallet, live_trades_tracker):
        with patch.object(mod.yf, "Ticker", return_value=_ticker([10, 9, 8, 7, 6])):
            assert mod._ticker_consecutive_down_days("XOM", 3) is True
        with patch.object(mod.yf, "Ticker", return_value=_ticker([10, 9, 8, 9, 8])):
            assert mod._ticker_consecutive_down_days("XOM", 3) is False
