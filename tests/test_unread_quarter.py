"""Prices from 2026-12-28 on are read by no test before 2027-03-29 (R231 a, Niclas 2026-12-23; backend/backtest/unread.py)."""
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from backend.backtest import engine, engine_fast, unread

BACKTEST = Path(__file__).resolve().parents[1] / "backend" / "backtest"
INSIDE, AFTER = date(2027, 1, 15), date(2027, 3, 29)
# Modules that fetch by themselves and need not ask: what they fetch cannot reach the quarter, or is not a price a test chooses by.
ITS_OWN = {
    "battery_2026_10.py": "the rate and VIX9D over WINDOWS, which end 2026-10-16",
    "earnings_source.py": "report dates, no price", "earnings_cell_2026_11.py": "report dates, no price",
    "profit_read_2026_10.py": "the rate to 2026-10-17, written out", "range_position_diagnostic.py": "to DIAG_END, 2026-05-01",
    "time10_shadow_2026_11.py": "the rate over the period its own engine run was given", "exits_t8_2026_10.py": "the factors of Kenneth French, months behind"}


@pytest.mark.parametrize("end, today, refused", [("2026-12-27", INSIDE, False), ("2026-12-28", INSIDE, True), ("2027-02-01", INSIDE, True), ("2027-02-01", AFTER, False),
                                                  ("2026-12-28T09:30:00-05:00", date(2026, 12, 28), True)])
def test_a_period_that_reaches_the_quarter_is_refused_until_it_opens(end, today, refused):
    if refused:
        with pytest.raises(unread.UnreadQuarter, match="read by no test before 2027-03-29"):
            unread.refuse(end, "x", today)
    else:
        unread.refuse(end, "x", today)


def test_a_question_without_an_end_stops_at_the_last_day_a_test_may_read():
    assert [unread.until(d) for d in (date(2026, 12, 23), INSIDE, AFTER)] == ["2026-12-23", "2026-12-27", "2027-03-29"]


@pytest.fixture
def january(monkeypatch):
    monkeypatch.setattr(unread, "_today", lambda: INSIDE)


def test_both_engines_refuse_before_they_read_a_file_or_ask_the_source(january, monkeypatch):
    asked = []
    monkeypatch.setattr(engine.yf, "download", lambda *a, **k: asked.append(k) or pd.DataFrame())
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: asked.append(a))
    for e in (engine, engine_fast):
        with pytest.raises(unread.UnreadQuarter):
            e._download_all(["AAPL"], date(2026, 1, 2), date(2027, 1, 8))
    assert asked == []
    assert engine._download_all(["AAPL"], date(2026, 1, 2), date(2027, 1, 8), repair=True).empty and len(asked) == 1        # a missing snapshot rebuilt


def test_the_pages_own_backtest_says_why(january):
    from fastapi import HTTPException

    from backend.routers.signals_router import BacktestRequest, run_backtest
    with pytest.raises(HTTPException) as e:
        run_backtest(BacktestRequest(start_date="2026-10-01", end_date="2027-01-08"))
    assert e.value.status_code == 400 and "R231 a" in e.value.detail


def test_every_module_that_fetches_by_itself_asks_or_says_why_not():
    fetches = re.compile(r"yf\.download\(|yf\.Ticker\(|get_stock_bars\(|urlopen\(|\byfinance\b")
    found = {f.name for f in BACKTEST.glob("*.py") if fetches.search(f.read_text(encoding="utf-8"))}
    asks = {f for f in found if re.search(r"\bunread\.(refuse|until)\(", (BACKTEST / f).read_text(encoding="utf-8"))}
    assert found - asks == set(ITS_OWN) and len(asks) >= 8, (sorted(found - asks - set(ITS_OWN)), sorted(set(ITS_OWN) - (found - asks)))


def test_no_module_writes_out_a_day_in_the_quarter_as_its_end():
    late = re.compile(r"[\"'](2026-12-(?:2[89]|3[01])|2027-\d\d-\d\d)[\"']")
    named = {f.name: late.findall(f.read_text(encoding="utf-8")) for f in BACKTEST.glob("*.py") if f.name != "unread.py"}
    assert {k: v for k, v in named.items() if v} == {}
