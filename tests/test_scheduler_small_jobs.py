"""The scheduler's small jobs: each hands on to its module and lives through a module that fails (their first tests, 2026-12-25)."""
import sqlite3
from datetime import datetime, timedelta

import pytest
from loguru import logger

import backend.scheduler as sch


@pytest.fixture
def log():
    seen = []
    sink = logger.add(lambda m: seen.append((m.record["level"].name, m.record["message"])))
    yield seen
    logger.remove(sink)


@pytest.mark.parametrize("job, behind, level", [("recalibrate_thresholds", "backend.ticker_threshold_calibration.calibrate", "WARNING"),
                                                 ("run_weekend_sweep", "backend.backtest.weekend_sweep.run_sweep", "ERROR"),
                                                 ("run_optimizer", "backend.backtest.optimizer.run_optimizer", "ERROR")])
def test_a_research_job_that_fails_is_said_and_stops_nothing(monkeypatch, log, job, behind, level):
    done = []
    monkeypatch.setattr(behind, lambda: done.append(1))
    getattr(sch, job)()
    assert done == [1] and log == []
    monkeypatch.setattr(behind, lambda: (_ for _ in ()).throw(RuntimeError("no data")))
    getattr(sch, job)()
    assert [(lvl, "no data" in m) for lvl, m in log] == [(level, True)]


def test_demos_exits_are_looked_at_while_the_market_is_open(monkeypatch, log):
    from backend import wallet
    asked = []
    monkeypatch.setattr(wallet, "check_exits", lambda: asked.append("exits") or [1, 2])
    monkeypatch.setattr(wallet, "check_regime_exits", lambda: asked.append("regime") or [1])
    monkeypatch.setattr(sch, "is_market_open", lambda: False)
    sch.check_exit_conditions()
    assert asked == []
    monkeypatch.setattr(sch, "is_market_open", lambda: True)
    sch.check_exit_conditions()
    assert asked == ["exits", "regime"] and [m for _, m in log] == ["Exit check: closed 2 position(s)", "Regime exit check: closed 1 position(s)"]


def test_a_start_in_market_hours_looks_at_lives_exits_at_once(monkeypatch):
    done = []
    monkeypatch.setattr(sch, "check_live_exit_conditions", lambda: done.append(1))
    monkeypatch.setattr(sch, "is_market_open", lambda: False)
    sch._check_missed_live_exits()
    assert done == []
    monkeypatch.setattr(sch, "is_market_open", lambda: True)
    sch._check_missed_live_exits()
    assert done == [1]


@pytest.fixture
def prefetch(monkeypatch, tmp_path):
    """A cache whose newest row is `at`; returns what ran."""
    import backend.db as db
    ran = []
    monkeypatch.setattr("backend.sentiment.sentiment_prefetch.run", lambda: ran.append(1) or {"success": 1, "tickers": 2})

    class Wednesday(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 23, 10, 0, tzinfo=tz)
    monkeypatch.setattr(sch, "datetime", Wednesday)

    def cache(at):
        path = tmp_path / "c.db"
        path.unlink(missing_ok=True)
        con = sqlite3.connect(path)
        if at != "no table":
            con.execute("CREATE TABLE sentiment_cache (fetched_at TEXT)")
            if at:
                con.execute("INSERT INTO sentiment_cache VALUES (?)", (at,))
        con.commit()
        con.close()
        monkeypatch.setattr(db, "get_db", lambda: sqlite3.connect(path))
        ran.clear()
        sch._check_missed_sentiment_prefetch()
        return len(ran)
    return cache


@pytest.mark.parametrize("at, runs", [("2026-12-23T09:35:00-05:00", 0), ("2026-12-22T09:35:00-05:00", 0), ("2026-12-22T07:30:00-05:00", 1), ("2026-12-22T09:35:00", 0),
                                      (None, 1), ("no table", 1), ("yesterday", 1)],
                         ids=["today's", "a day old", "more than 26 hours", "without a zone: New York's", "an empty cache", "no cache", "no time"])
def test_the_sentiments_fetch_is_made_good_when_it_is_more_than_a_day_old(prefetch, at, runs):
    assert prefetch(at) == runs


def test_the_sentiments_fetch_waits_over_the_weekend_and_a_failed_one_is_said(prefetch, monkeypatch, log):
    monkeypatch.setattr("backend.sentiment.sentiment_prefetch.run", lambda: (_ for _ in ()).throw(RuntimeError("feed down")))
    prefetch(None)
    assert any("feed down" in m for _, m in log)
    log.clear()

    class Saturday(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 23, 10, 0, tzinfo=tz) + timedelta(days=3)
    monkeypatch.setattr(sch, "datetime", Saturday)
    sch._check_missed_sentiment_prefetch()
    assert log == []
