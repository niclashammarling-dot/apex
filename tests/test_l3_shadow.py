"""L3 shadow (R088 a, built 2026-12-16, riktning Niclas: "Bygg a"): thresholds from the 07-07 reset recorded beside the
live ones at the candidate filter, where the entries the shadow would add are visible (a gate-row field sees only those
it would remove)."""
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from backend import l3_shadow
from backend.db import get_db, get_l3_score_candidates, init_db

init_db()

SESSION = "2031-03-07"
NOW     = datetime(2031, 3, 7, 15, 0, tzinfo=timezone.utc)
FRESH   = "2031-03-07T14:45:00+00:00"


def _signal(ticker, score, ts=FRESH, sector="Technology"):
    conn = get_db()
    try:
        conn.execute("INSERT INTO signals (timestamp, ticker, sector, price, signal_score, bar_date) "
                     "VALUES (?, ?, ?, 100.0, ?, ?)", (ts, ticker, sector, score, SESSION))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def universe(monkeypatch):
    monkeypatch.setattr("backend.ticker_config.get_sectors", lambda: {
        "Technology": {"etf": "XLK", "tickers": ["SHA", "SHR", "SHB", "SHS", "SHN"]},
        "Energy": {"etf": "XLE", "tickers": ["SHF"]}})


def test_the_filter_records_what_the_shadow_adds_and_removes(universe):
    _signal("SHA", 0.62)                                   # shadow 0.60 admits, current 0.70 does not: added
    _signal("SHR", 0.75)                                   # both admit under shadow 0.60: no row
    _signal("SHB", 0.90)                                   # both admit: no row
    _signal("SHN", 0.30)                                   # neither: no row
    _signal("SHS", 0.62, ts="2031-03-07T13:20:00+00:00")   # shadow-only but stale: never recorded
    _signal("SHF", 0.66, sector="Energy")                  # no shadow for Energy: the fallback 0.65 admits, current 0.70 not
    shadow: list = []
    got = get_l3_score_candidates(threshold=0.65, sector_thresholds={"Technology": 0.70, "Energy": 0.70}, now=NOW,
                                  shadow_thresholds={"Technology": 0.60}, shadow_out=shadow)
    got = {c["ticker"] for c in got if c["ticker"].startswith("SH")}
    assert got == {"SHR", "SHB"}                           # the candidates are the current threshold's alone
    rows = {r["ticker"]: r for r in shadow if r["ticker"].startswith("SH")}
    assert set(rows) == {"SHA", "SHF"}
    assert rows["SHA"]["verdict"] == "added" and rows["SHA"]["threshold_shadow"] == 0.60 \
        and rows["SHA"]["threshold_current"] == 0.70 and rows["SHA"]["shadow_fallback"] is False
    assert rows["SHF"]["verdict"] == "added" and rows["SHF"]["shadow_fallback"] is True \
        and rows["SHF"]["threshold_shadow"] == 0.65


def test_a_higher_shadow_records_the_removed(universe):
    _signal("SHR", 0.75)
    shadow: list = []
    get_l3_score_candidates(threshold=0.65, sector_thresholds={"Technology": 0.70}, now=NOW,
                            shadow_thresholds={"Technology": 0.80}, shadow_out=shadow)
    row = [r for r in shadow if r["ticker"] == "SHR"][0]
    assert row["verdict"] == "removed" and row["threshold_current"] == 0.70 and row["threshold_shadow"] == 0.80


def test_without_the_shadow_nothing_changes(universe):
    _signal("SHA", 0.62)
    got = get_l3_score_candidates(threshold=0.65, sector_thresholds={"Technology": 0.70}, now=NOW)
    assert "SHA" not in {c["ticker"] for c in got}


def test_thresholds_store_load_and_record(monkeypatch):
    week = datetime(2031, 3, 7, tzinfo=timezone.utc)
    seen = {}

    def fake_thresholds(min_rows=500, since=None):
        seen["since"] = since
        return {"Technology": 0.61, "Energy": 0.55}
    monkeypatch.setattr("backend.ticker_threshold_calibration.thresholds", fake_thresholds)
    from tests.book_cfg import live_cfg
    monkeypatch.setattr("backend.live_config.get_live_config", lambda: live_cfg(live_account_since="2026-07-07"))
    assert l3_shadow.load(week) is None
    l3_shadow.ensure_this_week(week)
    assert seen["since"] == "2026-07-07" and l3_shadow.load(week) == {"Technology": 0.61, "Energy": 0.55}
    seen.clear()
    l3_shadow.ensure_this_week(week)                       # stored this week: not recomputed
    assert seen == {}
    l3_shadow.record("2031-03-07T15:00:00+00:00", "demo",
                     [{"ticker": "SHA", "sector": "Technology", "signal_score": 0.62, "threshold_current": 0.70,
                       "threshold_shadow": 0.61, "shadow_fallback": False, "verdict": "added", "timestamp": FRESH}],
                     "test")
    conn = get_db()
    try:
        row = conn.execute("SELECT book, verdict, threshold_shadow FROM l3_shadow WHERE ticker = 'SHA' "
                           "AND cycle_started_at = '2031-03-07T15:00:00+00:00'").fetchone()
    finally:
        conn.close()
    assert tuple(row) == ("demo", "added", 0.61)


def test_an_unreadable_shadow_is_logged_and_the_cycle_runs_without_it():
    with patch.object(l3_shadow, "load", side_effect=RuntimeError("locked")), patch.object(l3_shadow, "logger") as log:
        assert l3_shadow.for_cycle("Gate runner") is None
    assert "locked" in log.warning.call_args[0][0]


def test_the_window_reaches_ticker_history():
    from backend.ticker_threshold_calibration import _distribution_thresholds
    captured = {}

    class Conn:
        def execute(self, sql, params=()):
            captured["sql"], captured["params"] = sql, params
            return self
        def fetchall(self):
            return []
        def close(self):
            pass
    with patch("backend.db.get_db", return_value=Conn()):
        _distribution_thresholds(500, since="2026-07-07")
    assert "day >= ?" in captured["sql"] and captured["params"] == ("2026-07-07", "2026-07-07")


def test_the_card_summary_names_both_thresholds_and_the_disagreements(monkeypatch):
    when = datetime(2031, 3, 7, 16, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(l3_shadow, "load", lambda now=None: {"Technology": 0.61})
    monkeypatch.setattr("backend.db.get_ticker_thresholds", lambda: {"Technology": 0.70, "Energy": 0.60})
    l3_shadow.record("2031-03-07T15:30:00+00:00", "live",
                     [{"ticker": "SHC", "sector": "Technology", "signal_score": 0.65, "threshold_current": 0.70,
                       "threshold_shadow": 0.61, "shadow_fallback": False, "verdict": "added"}], "test")
    s = l3_shadow.summary(7, now=when)
    assert s["shadow_present"] and {"sector": "Energy", "current": 0.60, "shadow": None} in s["thresholds"]
    assert {"d": "2031-03-07", "book": "live", "sector": "Technology", "verdict": "added", "n": 1, "cycles": 1} \
        in s["disagreements"]


def test_thresholds_take_the_higher_of_the_two_methods(monkeypatch):
    from backend import ticker_threshold_calibration as tc
    monkeypatch.setattr(tc, "_distribution_thresholds", lambda m, s=None: {"A": 0.6, "B": 0.5})
    monkeypatch.setattr(tc, "_outcome_thresholds", lambda m, s=None: {"A": 0.55, "C": 0.7})
    assert tc.thresholds(500, since="2026-07-07") == {"A": 0.6, "B": 0.5, "C": 0.7}


def test_outcome_thresholds_read_the_window_and_find_a_sustained_level():
    from backend import ticker_threshold_calibration as tc
    # A level held every day: every candidate level is sustained, so the sweep ends at its top (p95).
    rows = [{"ticker": f"T{k}", "sector": "S", "day": f"2026-08-{d:02d}", "signal_score": 0.7}
            for k in range(30) for d in range(1, 31)]
    captured = {}

    class Conn:
        def execute(self, sql, params=()):
            captured["params"] = params
            return self
        def fetchall(self):
            return rows
        def close(self):
            pass
    with patch("backend.db.get_db", return_value=Conn()):
        out = tc._outcome_thresholds(100, since="2026-07-07")
    assert captured["params"] == ("2026-07-07", "2026-07-07") and out == {"S": 0.7}


def test_calibrate_stores_the_shadow_and_a_shadow_failure_never_blocks_it(monkeypatch):
    from backend import ticker_threshold_calibration as tc
    monkeypatch.setattr(tc, "_distribution_thresholds", lambda m, s=None: {"A": 0.6})
    monkeypatch.setattr(tc, "_outcome_thresholds", lambda m, s=None: {})
    saved = {}
    monkeypatch.setattr("backend.db.save_ticker_thresholds", lambda d: saved.update(d))
    monkeypatch.setattr(tc, "_mark_calibrated", lambda: None)
    calls = []
    monkeypatch.setattr(l3_shadow, "compute_and_save", lambda m=500: calls.append(m))
    assert tc.calibrate() == {"A": 0.6} and saved == {"A": 0.6} and calls == [500]
    monkeypatch.setattr(l3_shadow, "compute_and_save", lambda m=500: (_ for _ in ()).throw(RuntimeError("db locked")))
    with patch.object(tc, "logger") as log:
        assert tc.calibrate() == {"A": 0.6}
    assert any("db locked" in c[0][0] for c in log.warning.call_args_list)


def test_startup_catch_up_computes_the_shadow_week(monkeypatch):
    from backend import scheduler
    monkeypatch.setattr("backend.ticker_threshold_calibration.was_calibrated_this_week", lambda: True)
    calls = []
    monkeypatch.setattr(l3_shadow, "ensure_this_week", lambda: calls.append(1))
    scheduler._check_missed_calibration()
    assert calls == [1]
    monkeypatch.setattr(l3_shadow, "ensure_this_week", lambda: (_ for _ in ()).throw(RuntimeError("no table")))
    with patch.object(scheduler, "logger") as log:
        scheduler._check_missed_calibration()
    assert "no table" in log.warning.call_args[0][0]


def test_the_ops_endpoint_returns_the_summary(monkeypatch):
    from backend.routers import signals_router
    monkeypatch.setattr(l3_shadow, "summary", lambda days=7: {"days": days})
    assert signals_router.get_l3_shadow(3) == {"days": 3}
