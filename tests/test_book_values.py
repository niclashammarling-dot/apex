"""The page's backtest takes the chosen book's own values where a field is left empty (2026-12-27; vault apex Friday 12-25 order, Inkommet 8).
Until then it ran on demo's numbers of May 2026, and the field said "default"."""
import inspect

import pytest

from backend.backtest import book_values, engine_fast, historical
from backend.demo_config import get_demo_config
from backend.live_config import get_live_config
from backend.routers import signals_router as sr


@pytest.fixture
def ran(monkeypatch):
    calls = []
    monkeypatch.setattr(engine_fast, "run", lambda start, end, balance, **kw: calls.append(kw) or {"total_return_pct": 1.0})
    return calls


def test_an_empty_field_is_the_books_and_a_filled_one_is_the_pages(ran):
    sr.run_backtest(sr.BacktestRequest(start_date="2026-01-01", end_date="2026-06-30", stop_loss_pct=0.05))
    live, kw = get_live_config(), ran[0]
    assert kw["stop_loss_pct"] == 0.05 and kw["take_profit_pct"] == live["take_profit_pct"] and kw["time_stop_days"] == live["max_hold_days"]
    assert kw["l3_score_threshold_min"] == live["l3_score_threshold_min"] and kw["l2_risk_max_positions_count"] == live["l2_risk_max_positions_count"]
    assert kw["regime_layer"] is live["l1_eligibility_regime_on"] and "book" not in kw
    assert kw["time_stop_days"] != historical.HISTORICAL_TIME_STOP_DAYS, "May's forty days"


def test_a_book_without_a_bar_asks_of_every_name(ran):
    sr.run_backtest(sr.BacktestRequest(start_date="2026-01-01", end_date="2026-06-30", book="demo"))
    assert get_demo_config()["l3_score_threshold_on"] is False and ran[0]["l3_score_threshold_min"] == 0.0
    assert ran[0]["l2_risk_max_positions_count"] == get_demo_config()["l2_risk_max_positions_count"]


def test_every_value_is_one_the_engine_takes():
    takes = set(inspect.signature(engine_fast.run).parameters)
    for cfg in (get_demo_config(), get_live_config()):
        assert set(book_values.engine_values(cfg)) <= takes


def test_the_page_is_told_the_numbers_and_what_the_engine_leaves_out():
    p = sr.get_book_values("demo")
    assert p["fields"]["stop_loss_pct"] == get_demo_config()["stop_loss_pct"] and set(p["fields"]) == set(book_values.FIELDS)
    assert "its own order" in p["unlike"] and "its own order" not in sr.get_book_values("live")["unlike"]


def test_the_page_opens_on_a_period_it_may_ask_for(monkeypatch):
    # From 2026-12-28 the form's own end was today, and every run as the page opened was refused (seen 2026-12-27).
    from datetime import date

    from backend.backtest import unread
    monkeypatch.setattr(unread, "_today", lambda: date(2027, 1, 15))
    until = book_values.page("live")["until"]
    unread.refuse(until, "the page")
    assert until == "2026-12-27"
    monkeypatch.setattr(unread, "_today", lambda: date(2027, 3, 29))
    assert book_values.page("demo")["until"] == "2027-03-29"
