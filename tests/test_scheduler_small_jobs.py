"""The scheduler's small jobs: each hands on to its module and lives through a module that fails (their first tests, 2026-12-25)."""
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
