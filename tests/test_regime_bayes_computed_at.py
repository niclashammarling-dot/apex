"""/api/sectors/regime-bayes carries computed_at, the time the shown session's row was written (2026-11-30).

The card labels the result by the session whose close it reads, and that row is written the next NYSE morning
(08:30 ET cron or the startup catch-up). On Monday 2026-11-30 the card read "as of 2026-11-27" and looked stale,
while the row had been written at 13:17 UTC that day (Niclas: "Men varför är allokeringen inte uppdaterad idag?").
"""
from types import SimpleNamespace
from unittest.mock import patch

from backend import db
from backend.routers import signals_router


def _clear():
    conn = db.get_db()
    conn.execute("DELETE FROM sector_posterior_history")
    conn.execute("DELETE FROM sector_posteriors")
    conn.commit()
    conn.close()


def _result(date):
    entry = SimpleNamespace(rank=1, sector="RealEstate", aggregate_score=0.504, posterior=0.642,
                            adjusted_score=0.323, allocation=0.0, signal_trace={})
    return SimpleNamespace(date=date, leader="RealEstate", qualifiers=[], allocation={"RealEstate": 0.0},
                           leaderboard=[entry])


def _call(date, tmp_path):
    rb = SimpleNamespace(last_result=lambda: _result(date))
    with patch("backend.scheduler._get_regime_bayes", return_value=rb), \
         patch("backend.regime.ipo_sentiment.CACHE_PATH", tmp_path / "no-ipo-cache.json"):
        return signals_router.sectors_regime_bayes()


def test_computed_at_is_the_write_time_of_the_shown_session(tmp_path):
    _clear()
    db.persist_session_posteriors("2026-11-25", {"RealEstate": 0.60})
    db.persist_session_posteriors("2026-11-27", {"RealEstate": 0.642})
    conn = db.get_db()
    conn.execute("UPDATE sector_posterior_history SET written_at = '2026-11-27T13:17:45+00:00' WHERE date = '2026-11-25'")
    conn.execute("UPDATE sector_posterior_history SET written_at = '2026-11-30T13:17:58+00:00' WHERE date = '2026-11-27'")
    conn.commit()
    conn.close()
    out = _call("2026-11-27", tmp_path)
    assert out["date"] == "2026-11-27"
    assert out["computed_at"] == "2026-11-30T13:17:58+00:00"
    assert db.sector_posteriors_written_at("2026-11-25") == "2026-11-27T13:17:45+00:00"


def test_computed_at_is_none_without_a_row_and_the_waiting_reason_names_the_morning_slot(tmp_path):
    _clear()
    assert _call("2026-11-27", tmp_path)["computed_at"] is None
    assert db.sector_posteriors_written_at("2026-11-27") is None
    rb = SimpleNamespace(last_result=lambda: None)
    with patch("backend.scheduler._get_regime_bayes", return_value=rb):
        out = signals_router.sectors_regime_bayes()
    assert out == {"available": False,
                   "reason": "Waiting for the first EOD regime run (08:30 ET before the open, for the previous session)"}
