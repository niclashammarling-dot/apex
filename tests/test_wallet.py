"""
Demo wallet: exits, the cash floor, the daily realized loss and the equity curve, as pytest tests.

Until 2026-12-17 this file was a module-level script (Inkommet 1 of 12-16): it ran at collection, fetched live
prices for NVDA and MSFT, printed PASS/FAIL that pytest never read, and was the only caller of several db money
functions. Run 2026-12-17: 7 of its 13 prints passed and 6 failed silently, every one an expectation the code had
moved past, none a defect: the time stop is max_hold_days NYSE sessions (25 since 11-14, R013), not 5 weekdays; the
daily loss cap moved to L0 at the cycle's start (R067 a, 11-21), so execute_trade no longer refuses on it; the equity
curve starts at demo_config's starting_balance, not $10,000. Prices are stubbed; nothing here touches the network.
"""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from backend import wallet
from backend.db import DB_PATH, close_trade, get_db, get_equity_curve, get_open_trades, init_db, insert_signals, insert_trade
from backend.demo_config import starting_balance

init_db()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(wallet, "_catch_up", lambda *a, **k: None)   # no 5-minute bar fetch
    _clear()
    yield
    _clear()


def _clear():
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("DELETE FROM trades")
    conn.commit()
    conn.close()


def _now(days_ago: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _open(ticker, price=100.0, amount=1800.0, ts=None, sector="Energy"):
    return insert_trade({
        "timestamp": ts or _now(), "ticker": ticker, "sector": sector, "action": "BUY", "price": price,
        "shares": amount / price, "amount": amount, "signal_score": 0.74, "sentiment_score": 0.7,
        "claude_confidence": 0.8, "claude_reasoning": "test", "outcome": "OPEN", "pnl": None})


def _gate_result(ticker, sector, price):
    insert_signals([{
        "timestamp": _now(), "ticker": ticker, "sector": sector, "price": price, "ma20": price * 0.97, "rsi": 64.0,
        "volume": 20_000_000, "avg_vol_30d": 10_000_000, "volume_ratio": 2.0, "signal_score": 0.74,
        "momentum_score": 0.70, "volume_score": 0.82, "ev": 0.09, "kelly_size": 0.18, "high_60d": price * 1.10,
        "low_60d": price * 0.90, "atr_pct": 0.015, "effective_sl": 0.05, "trend_score": 0.65, "macd_hist": 0.02,
        "ma50": price * 0.99, "rs_score": 0.55}])
    return {"id": get_db().execute("SELECT MAX(id) FROM signals").fetchone()[0], "ticker": ticker, "sector": sector, "signal_score": 0.74,
            "l3_score": {"passed": True, "score": 0.74}, "l4_sentiment": None,
            "l6_review": {"passed": True, "decision": "BUY", "confidence": 0.8, "position_size_pct": 0.18,
                          "reasoning": "test"},
            "sentiment_score": 0.7, "claude_confidence": 0.8, "claude_reasoning": "test"}


def test_stop_loss_closes_a_position_far_under_entry(monkeypatch):
    _open("NVDA", price=500.0)
    monkeypatch.setattr(wallet, "_batch_prices", lambda t: {"NVDA": 300.0})
    closed = wallet.check_exits()
    assert [(c["ticker"], c["exit_reason"], c["outcome"]) for c in closed] == [("NVDA", "SL", "LOSS")]
    assert closed[0]["pnl"] < 0 and get_open_trades() == []


def test_time_stop_fires_at_max_hold_days_sessions_not_before(monkeypatch):
    _open("MSFT", price=380.0, ts=_now(60))
    monkeypatch.setattr(wallet, "_batch_prices", lambda t: {"MSFT": 381.0})   # inside TP/SL: only time can close it
    max_hold = wallet.get_demo_exit_config()["max_hold_days"]
    monkeypatch.setattr(wallet, "_trading_days_since", lambda ts: max_hold - 1)
    assert wallet.check_exits() == [] and len(get_open_trades()) == 1
    monkeypatch.setattr(wallet, "_trading_days_since", lambda ts: max_hold)
    closed = wallet.check_exits()
    assert [(c["exit_reason"], c["outcome"]) for c in closed] == [("TIME", "EXPIRED")]


def test_a_missing_price_skips_the_position_and_keeps_it_open(monkeypatch):
    _open("FAKE")
    monkeypatch.setattr(wallet, "_batch_prices", lambda t: {})
    assert wallet.check_exits() == [] and len(get_open_trades()) == 1


def test_a_trade_is_refused_when_cash_is_spent():
    bal = starting_balance()
    for i, sector in enumerate(["Energy", "Financials", "Industrials", "Healthcare", "ConsumerDisc", "Technology"]):
        _open(f"T{i}", amount=bal * 0.99 / 6, sector=sector)
    assert wallet.execute_trade(_gate_result("NEE", "Energy", 70.0), 70.0) is None


def test_daily_realized_loss_sums_todays_losses_only():
    for i, (pnl, outcome, day) in enumerate([(-300.0, "LOSS", 0), (-300.0, "LOSS", 0), (200.0, "WIN", 0),
                                              (-500.0, "LOSS", 3)]):
        tid = _open(f"L{i}")
        close_trade(tid, 90.0, pnl, outcome, "SL" if pnl < 0 else "TP", _now(day))
    assert wallet._daily_realized_loss() == 600.0


def test_equity_curve_starts_at_the_configured_balance_and_adds_closed_pnl():
    for pnl, outcome, reason, days in [(200.0, "WIN", "TP", 2), (-100.0, "LOSS", "SL", 1)]:          # a day apart: the curve reads by time
        tid = _open("EQ")
        close_trade(tid, 100.0, pnl, outcome, reason, _now(days))
    curve = get_equity_curve()
    start = starting_balance()
    booked = [p for p in curve if not p.get("mtm")]          # the last point is the mark-to-market one
    assert len(booked) == 3 and booked[0]["balance"] == start
    assert [round(p["balance"] - start, 2) for p in booked] == [0.0, 200.0, 100.0]
    assert curve[-1].get("mtm") and abs(curve[-1]["balance"] - (start + 100.0)) < 0.01


def test_the_curves_last_point_stands_on_each_open_names_newest_poll():
    """2026-12-30: the newest price was found by asking for the newest poll once for every row there is, 3.5 s in production and growing."""
    for name in ("EQA", "EQB", "EQC"):
        _open(name, price=100.0, amount=1000.0)                                         # EQC has no poll yet: nothing is said of it
    for name, price in (("EQA", 90.0), ("EQB", 100.0), ("EQA", 110.0), ("EQD", 1.0)):   # polled in this order
        _gate_result(name, "Energy", price)
    start = starting_balance()
    assert get_equity_curve()[-1]["unrealised"] == 100.0 and get_equity_curve()[-1]["balance"] == start + 100.0
    assert get_equity_curve({"EQA": 90.0, "EQC": 120.0})[-1]["unrealised"] == 100.0     # the prices it is given are the ones it takes


# ── _batch_prices: the price source every demo exit reads (stubbed yfinance) ──────────────────────
# Added 2026-12-17: the old script reached _batch_prices through the network; the rewrite above stubs it, which
# left it unexercised (CI 496/497 ratchet). These run its own branches on a stubbed yf.

class _FakeTicker:
    def __init__(self, frame):
        self._frame = frame

    def history(self, period):
        return self._frame


def test_batch_prices_single_ticker_reads_the_last_close_and_skips_nan(monkeypatch):
    import pandas as pd
    monkeypatch.setattr(wallet.yf, "Ticker", lambda t: _FakeTicker(pd.DataFrame({"Close": [10.0, 11.5]})))
    assert wallet._batch_prices(["NVDA"]) == {"NVDA": 11.5}
    monkeypatch.setattr(wallet.yf, "Ticker", lambda t: _FakeTicker(pd.DataFrame({"Close": [10.0, float("nan")]})))
    assert wallet._batch_prices(["NVDA"]) == {}
    monkeypatch.setattr(wallet.yf, "Ticker", lambda t: _FakeTicker(pd.DataFrame({"Close": []})))
    assert wallet._batch_prices(["NVDA"]) == {}
    assert wallet._batch_prices([]) == {}


def test_batch_prices_many_tickers_drop_missing_columns_and_nan(monkeypatch):
    import pandas as pd
    closes = pd.DataFrame({"NVDA": [100.0], "MSFT": [float("nan")]})
    frame = pd.concat({"Close": closes}, axis=1)
    monkeypatch.setattr(wallet.yahoo_bars, "download", lambda *a, **k: frame)
    assert wallet._batch_prices(["NVDA", "MSFT", "AAPL"]) == {"NVDA": 100.0}


def test_batch_prices_a_failed_fetch_returns_nothing(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no network")
    monkeypatch.setattr(wallet.yahoo_bars, "download", boom)
    assert wallet._batch_prices(["NVDA", "MSFT"]) == {}
