"""The regime's STALE label is decided on the NYSE calendar in the backend (2026-11-30).

The dial counted weekdays as sessions, so on 2026-11-27, the day after Thanksgiving, it read
"STALE · last updated 2026-11-25" while 11-25 was the newest session whose row should exist.
Niclas: "Regimratten: bygg. Inget får vara stale."
"""
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend import scheduler
from backend.routers import signals_router

NY = scheduler.NY
ROOT = Path(__file__).resolve().parent.parent


def _at(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=NY)


@pytest.mark.parametrize("now, expected", [
    (_at(2026, 11, 27, 10, 0), date(2026, 11, 25)),   # founding case: the weekday rule wanted 11-26 (Thanksgiving)
    (_at(2026, 11, 27, 8, 0),  date(2026, 11, 24)),   # before Friday's slot: Wednesday's slot wrote Tuesday
    (_at(2026, 11, 29, 12, 0), date(2026, 11, 25)),   # Sunday: Friday's slot wrote Wednesday
    (_at(2026, 11, 30, 8, 30), date(2026, 11, 25)),   # the cron's own minute is not yet due (EOD_SLOT_LATE)
    (_at(2026, 11, 30, 8, 31), date(2026, 11, 27)),   # Monday after the slot: Friday's row
    (_at(2026, 9, 8, 9, 0),    date(2026, 9, 4)),     # the morning after Labor Day
])
def test_newest_due_session_follows_the_nyse_calendar(now, expected):
    assert scheduler.eod_newest_due_session(now) == expected


@pytest.fixture
def one_calendar(monkeypatch):
    """The real NYSE calendar, read once: each _nyse_sessions_between call builds a schedule (~0.5 s)."""
    sessions = scheduler._nyse_sessions_between(date(2026, 10, 1), date(2026, 12, 31))
    on = set(sessions)

    def between(after, through):
        start = after + timedelta(days=1) if after else through - timedelta(days=30)
        return [d for d in sessions if start <= d <= through]
    monkeypatch.setattr(scheduler, "_nyse_sessions_between", between)
    monkeypatch.setattr(scheduler, "_nyse_sessions_for_date", lambda ds: int(date.fromisoformat(ds) in on))
    return sessions


def test_it_is_the_newest_session_the_catch_up_calls_overdue(one_calendar):
    """Same rule as _eod_overdue, so the label and the catch-up's warning cannot disagree."""
    assert date(2026, 11, 26) not in one_calendar and date(2026, 11, 27) in one_calendar
    day, n = date(2026, 11, 20), 0
    while day < date(2026, 12, 3):
        for hh, mm in ((0, 0), (8, 30), (8, 31), (12, 0), (20, 0)):
            t = _at(day.year, day.month, day.day, hh, mm)
            due = scheduler.eod_newest_due_session(t)
            nxt = scheduler._nyse_sessions_between(due, due + timedelta(days=10))[0]
            assert scheduler._eod_overdue(due, t), t
            assert not scheduler._eod_overdue(nxt, t), t
            n += 1
        day += timedelta(days=1)
    assert n == 65


def _call(result_date, due, tmp_path):
    entry = SimpleNamespace(rank=1, sector="RealEstate", aggregate_score=0.504, posterior=0.642,
                            adjusted_score=0.323, allocation=0.0, signal_trace={})
    result = SimpleNamespace(date=result_date, leader="RealEstate", qualifiers=[],
                             allocation={"RealEstate": 0.0}, leaderboard=[entry])
    rb = SimpleNamespace(last_result=lambda: result)
    with patch("backend.scheduler._get_regime_bayes", return_value=rb), \
         patch("backend.regime.ipo_sentiment.CACHE_PATH", tmp_path / "no-ipo-cache.json"), \
         patch("backend.scheduler.eod_newest_due_session", **due):
        return signals_router.sectors_regime_bayes()


def test_the_endpoint_says_stale_only_when_the_row_is_older_than_the_due_session(tmp_path):
    out = _call("2026-11-25", {"return_value": date(2026, 11, 25)}, tmp_path)
    assert (out["expected_date"], out["stale"]) == ("2026-11-25", False)
    out = _call("2026-11-24", {"return_value": date(2026, 11, 25)}, tmp_path)
    assert (out["expected_date"], out["stale"]) == ("2026-11-25", True)


def test_a_calendar_failure_is_unknown_not_fresh(tmp_path):
    out = _call("2026-11-25", {"side_effect": RuntimeError("calendar down")}, tmp_path)
    assert out["expected_date"] is None and out["stale"] is None


def test_the_dashboard_reads_the_backend_decision_not_weekdays():
    terminal = (ROOT / "frontend/src/components/ApexTerminal.jsx").read_text()
    app = (ROOT / "frontend/src/App.jsx").read_text()
    card = (ROOT / "frontend/src/components/RegimeBayes.jsx").read_text()
    assert "_prevWeekday" not in terminal and "getUTCDay" not in terminal
    assert "regimeStaleness(D.regimeDate, D.regimeStale, D.regimeExpected)" in terminal
    assert "regimeData?.stale" in app and "regimeData?.expected_date" in app
    assert "data.stale" in card and "STALENESS UNKNOWN" in card
