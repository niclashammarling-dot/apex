"""
EOD regime catch-up: the missed-date arithmetic, the as_of= plumbing and the
provenance column. Background 2026-09-16: the old catch-up computed `expected`
and then discarded it, calling run_eod_regime() with no date — the row was
stamped with the restart date, and INSERT OR IGNORE then dropped the genuine
16:15 write for that date. Weekday arithmetic also fired for Labor Day.
"""
from datetime import date, datetime, time
from unittest.mock import patch

import pandas as pd
import pytest
from loguru import logger

import backend.db as db
import backend.scheduler as sched
from backend.scheduler import NY, _last_eod_due, _nyse_sessions_between


# ── missed-date arithmetic ────────────────────────────────────────────────────

@pytest.mark.parametrize("now, expected", [
    (datetime(2026, 9, 3, 11, 20, tzinfo=NY), date(2026, 9, 2)),   # Thu before close → Wed
    (datetime(2026, 9, 3, 16, 20, tzinfo=NY), date(2026, 9, 3)),   # Thu after 16:15 → Thu
    (datetime(2026, 9, 8, 10, 45, tzinfo=NY), date(2026, 9, 4)),   # Tue after Labor Day → Fri, not Mon
    (datetime(2026, 9, 7, 18,  0, tzinfo=NY), date(2026, 9, 4)),   # Labor Day evening → Fri
    (datetime(2026, 9, 13, 9,  0, tzinfo=NY), date(2026, 9, 11)),  # Sunday → Fri
])
def test_last_eod_due_uses_exchange_calendar(now, expected):
    assert _last_eod_due(now) == expected


def test_sessions_between_skips_holiday_and_weekend():
    assert _nyse_sessions_between(date(2026, 9, 1), date(2026, 9, 8)) == [
        date(2026, 9, 2), date(2026, 9, 3), date(2026, 9, 4), date(2026, 9, 8),
    ]


# ── catch-up passes the missed date and fills the whole range in order ───────

def _seed_history(last_date: str):
    db.init_db()
    conn = db.get_db()
    conn.execute("DELETE FROM sector_posterior_history")
    conn.execute(
        "INSERT INTO sector_posterior_history (date, sector, posterior) VALUES (?, 'Technology', 0.5)",
        (last_date,),
    )
    conn.commit()
    conn.close()


def test_catchup_runs_each_missed_session_as_of_that_date():
    _seed_history("2026-09-01")
    calls = []
    fake_now = datetime(2026, 9, 8, 10, 45, tzinfo=NY)   # Tue morning after Labor Day
    with patch.object(sched, "run_eod_regime", side_effect=lambda as_of=None: calls.append(as_of) or "ok"), \
         patch.object(sched, "datetime") as dt:
        dt.now.return_value = fake_now
        dt.combine = datetime.combine
        dt.fromisoformat = datetime.fromisoformat
        sched._check_missed_eod_regime()
    assert calls == [date(2026, 9, 2), date(2026, 9, 3), date(2026, 9, 4)]


def test_catchup_noop_when_history_current():
    _seed_history("2026-09-04")
    calls = []
    with patch.object(sched, "run_eod_regime", side_effect=lambda as_of=None: calls.append(as_of) or "ok"), \
         patch.object(sched, "datetime") as dt:
        dt.now.return_value = datetime(2026, 9, 8, 10, 45, tzinfo=NY)
        dt.fromisoformat = datetime.fromisoformat
        sched._check_missed_eod_regime()
    assert calls == []


# ── as_of plumbing: the row is stamped with the target date, inputs read as-of ─

def test_run_eod_regime_as_of_stamps_target_and_truncates_inputs():
    target = date(2026, 9, 2)
    idx = pd.date_range("2026-08-01", "2026-09-04", freq="B")
    frame = pd.DataFrame({"Close": range(len(idx))}, index=idx)
    seen = {}

    class FakeRB:
        def update(self, today, raw_data, snapshots, ipo_shares):
            seen["today"] = today
            seen["max_bar"] = raw_data.index.max().date()
            seen["snap_as_of"] = snapshots
            class R: leader = "Technology"; qualifiers = []
            return R()

    class FakeIpo:
        def __init__(self, *_): pass
        def compute(self, reference_date=None):
            seen["ipo_ref"] = reference_date
            class R: ipo_shares = {}; total_ipos = 0; risk_off = False
            return R()

    with patch("backend.data.yahoo_bars.download", return_value=frame) as dl, \
         patch.object(sched, "_get_regime_bayes", return_value=FakeRB()), \
         patch("backend.regime.ipo_sentiment.IpoSentiment", FakeIpo), \
         patch("backend.db.get_latest_sector_scores", side_effect=lambda as_of=None: {"as_of": as_of}), \
         patch("backend.ticker_config.get_sectors", return_value={"Technology": {"tickers": ["AAPL"], "etf": "XLK"}}):
        sched.run_eod_regime(as_of=target)

    assert seen["today"] == target
    assert seen["max_bar"] <= target                      # _compute_rank_lrs reads iloc[-1]; must not see 09-03/04
    assert seen["ipo_ref"] == target
    assert seen["snap_as_of"]["as_of"] == sched._eod_cutoff_utc(target)
    assert "end" in dl.call_args.kwargs and "period" not in dl.call_args.kwargs


def test_insert_history_stamps_written_at():
    db.init_db()
    conn = db.get_db(); conn.execute("DELETE FROM sector_posterior_history"); conn.commit(); conn.close()
    db.insert_sector_posterior_history("2026-09-02", {"Technology": 0.5})
    conn = db.get_db()
    wa = conn.execute("SELECT written_at FROM sector_posterior_history WHERE date='2026-09-02'").fetchone()[0]
    conn.close()
    assert wa and datetime.fromisoformat(wa).tzinfo is not None


def test_run_eod_regime_refuses_as_of_before_close():
    with patch.object(sched, "_get_regime_bayes") as rb, patch("backend.data.yahoo_bars.download") as dl:
        sched.run_eod_regime(as_of=date(2099, 1, 2))
    rb.assert_not_called(); dl.assert_not_called()


# ── the manual (as_of=None) path resolves a session, not the wall-clock date ──
#
# 2026-09-25: this path's only caller is POST /sectors/regime-bayes/run?persist=true
# (since 09-22 the 08:30 cron registers _check_missed_eod_regime, which always passes
# as_of). It used to take datetime.now(NY).date(), so a press on a non-session day
# stamped a row with that date — the 16:15 guard passes trivially on a Sunday. A full
# 11-sector row dated Sunday 2026-08-23 is in the trace, and it was bridging CHECK 65's
# pin streak over the two missing weekday sessions before it.

def _clear_history():
    db.init_db()
    conn = db.get_db(); conn.execute("DELETE FROM sector_posterior_history"); conn.commit(); conn.close()


def _live_target(fake_now):
    """Target session run_eod_regime picks for a manual press at fake_now."""
    seen = {}

    def _record(target, live):
        seen["target"] = target
        return None                      # abort before any fetch; status is "no_inputs"

    with patch.object(sched, "_eod_inputs", side_effect=_record):
        sched.run_eod_regime(now_ny=fake_now)
    return seen.get("target")


@pytest.mark.parametrize("fake_now, expected", [
    (datetime(2026, 9, 26, 17, 0, tzinfo=NY), date(2026, 9, 25)),   # Sat evening → Fri
    (datetime(2026, 8, 23, 20, 0, tzinfo=NY), date(2026, 8, 21)),   # the Sunday that produced the bad row
    (datetime(2026, 9, 23, 17, 0, tzinfo=NY), date(2026, 9, 23)),   # weekday after 16:15 → same session
    (datetime(2026, 9, 23, 16, 14, tzinfo=NY), date(2026, 9, 22)),  # one minute before the cutoff → previous
    (datetime(2026, 9, 8, 9, 0, tzinfo=NY), date(2026, 9, 4)),      # morning after Labor Day → Fri
])
def test_manual_run_targets_a_session_never_the_wall_clock_date(fake_now, expected):
    _clear_history()
    assert _live_target(fake_now) == expected


def test_manual_run_before_close_now_computes_the_previous_session():
    """Deliberate behaviour change (2026-09-25).

    A press between 00:00 and 16:15 ET used to resolve to today and be refused as
    intraday; it now resolves to the previous session — the same thing the 08:30 cron
    does. In practice the cron has usually already written that session, so the press
    lands on the refused_exists guard below rather than recomputing it.
    """
    _clear_history()
    assert _live_target(datetime(2026, 9, 15, 11, 51, tzinfo=NY)) == date(2026, 9, 14)


def test_manual_run_refuses_a_session_that_already_has_posteriors():
    """history is INSERT OR IGNORE, but sector_posteriors and the result cache are not.

    A re-run therefore cannot change the history row while it does replace the live
    posterior state — the next session's decayed prior — and the cached allocation,
    from inputs fetched now, decayed from a state that already includes the session.
    The press is refused; there is no override.
    """
    _clear_history()
    db.insert_sector_posterior_history("2026-09-14", {"Technology": 0.5})
    fake_now = datetime(2026, 9, 15, 11, 51, tzinfo=NY)
    with patch.object(sched, "_eod_inputs") as inputs, patch.object(sched, "_get_regime_bayes") as rb:
        status = sched.run_eod_regime(now_ny=fake_now)
    assert status == "refused_exists"
    inputs.assert_not_called(); rb.assert_not_called()


def test_no_overwrite_escape_exists():
    """Removed 2026-09-26: re-running a persisted session decays from live state that
    already includes it — double-counted into sector_posteriors and the cache, and from
    there into the next session's history row. The only recompute path is
    scripts/replay_eod_regime.py, which resets to the previous session first."""
    with pytest.raises(TypeError):
        sched.run_eod_regime(overwrite=True)


def test_endpoint_ignores_stale_overwrite_and_refuses():
    from fastapi.testclient import TestClient

    from backend.main import app
    _clear_history()
    target = sched._last_eod_due(datetime.now(NY))
    db.insert_sector_posterior_history(target.isoformat(), {"Technology": 0.5})
    with patch.object(sched, "_eod_inputs") as inputs, patch.object(sched, "_get_regime_bayes") as rb:
        r = TestClient(app).post("/api/sectors/regime-bayes/run?persist=true&overwrite=true",
                               headers={"X-APEX-Client": "dashboard"})   # Finding 3 header (2026-10-31)
    assert r.json()["result"] == "refused_exists"
    inputs.assert_not_called()
    rb.assert_not_called()


def test_catchup_path_is_unaffected_by_the_exists_guard():
    """_check_missed_eod_regime only ever targets sessions with no row, by construction,
    so the guard must not change what it fills."""
    _seed_history("2026-09-01")
    calls = []
    with patch.object(sched, "run_eod_regime", side_effect=lambda as_of=None: calls.append(as_of) or "ok"), \
         patch.object(sched, "datetime") as dt:
        dt.now.return_value = datetime(2026, 9, 8, 10, 45, tzinfo=NY)
        dt.combine = datetime.combine
        dt.fromisoformat = datetime.fromisoformat
        sched._check_missed_eod_regime()
    assert calls == [date(2026, 9, 2), date(2026, 9, 3), date(2026, 9, 4)]


def test_preview_persists_nothing():
    """preview_eod_regime returns a result and leaves DB, result cache and singleton untouched."""
    import backend.regime.regime_bayes as rbm
    db.init_db()
    conn = db.get_db()
    conn.execute("DELETE FROM sector_posterior_history")
    conn.execute("DELETE FROM sector_posteriors")
    conn.commit()
    conn.close()
    idx = pd.date_range("2026-08-01", "2026-09-15", freq="B")
    frame = pd.DataFrame({"Close": range(len(idx))}, index=idx)
    saved = []
    with patch.object(sched, "_eod_inputs", return_value=(frame, {"Technology": 0.5}, {"Technology": 1.0})), \
         patch.object(sched, "_get_regime_bayes") as singleton, \
         patch("backend.ticker_config.get_sectors", return_value={"Technology": {"tickers": ["AAPL"], "etf": "XLK"}}), \
         patch.object(rbm, "write_json_atomic", side_effect=lambda *a, **k: saved.append(a)), \
         patch.object(rbm.RegimeBayes, "update", autospec=True,
                      side_effect=lambda self, *a, **k: (self._save_session_posteriors("2026-09-15", {"Technology": 0.5}, restore={}), self._save_result(None), "R")[-1]):
        out = sched.preview_eod_regime()
    assert out == "R"
    assert saved == []
    conn = db.get_db()
    assert conn.execute("SELECT COUNT(*) FROM sector_posterior_history").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM sector_posteriors").fetchone()[0] == 0
    conn.close()
    singleton.assert_not_called()   # preview never touches the scheduler singleton


# ── a failed session stops the catch-up; a retry is scheduled before the open (2026-10-16) ──
# The loop ignored run_eod_regime's status: with D1 failing (no_inputs) and D2 succeeding,
# D2's row moved MAX(date) past D1 and D1 was never due again — a permanent hole in a
# sequential posterior. And a failure got no retry the same day, so the session traded on
# the previous posterior (Niclas 2026-10-16).

def _run_catchup(now, statuses):
    calls = []
    it = iter(statuses)
    with patch.object(sched, "run_eod_regime", side_effect=lambda as_of=None: calls.append(as_of) or next(it)), \
         patch.object(sched.scheduler, "add_job") as add_job, \
         patch.object(sched, "datetime") as dt:
        dt.now.return_value = now
        dt.combine = datetime.combine
        dt.fromisoformat = datetime.fromisoformat
        sched._check_missed_eod_regime()
    return calls, add_job


def test_failed_session_stops_the_catchup_so_no_hole_is_written():
    _seed_history("2026-09-01")
    calls, _ = _run_catchup(datetime(2026, 9, 8, 8, 30, tzinfo=NY), ["no_inputs", "ok", "ok"])
    assert calls == [date(2026, 9, 2)], "later sessions must wait for the failed one"


def test_failure_before_the_open_schedules_a_retry_ten_minutes_later():
    _seed_history("2026-09-01")
    _, add_job = _run_catchup(datetime(2026, 9, 8, 8, 30, tzinfo=NY), ["failed"])
    add_job.assert_called_once()
    args, kw = add_job.call_args
    assert args[0] is sched._check_missed_eod_regime and args[1] == "date"
    assert kw["run_date"] == datetime(2026, 9, 8, 8, 40, tzinfo=NY)
    assert kw["id"] == "eod_regime_retry" and kw["replace_existing"] is True


def test_no_retry_when_it_would_land_after_the_limit():
    _seed_history("2026-09-01")
    _, add_job = _run_catchup(datetime(2026, 9, 8, 9, 20, tzinfo=NY), ["no_inputs"])
    add_job.assert_not_called()


def test_complete_catchup_schedules_no_retry():
    _seed_history("2026-09-01")
    calls, add_job = _run_catchup(datetime(2026, 9, 8, 8, 30, tzinfo=NY), ["ok", "ok", "ok"])
    assert len(calls) == 3
    add_job.assert_not_called()


def test_last_retry_slot_lands_exactly_at_the_limit():
    with patch.object(sched.scheduler, "add_job") as add_job:
        assert sched._schedule_eod_retry(datetime(2026, 9, 8, 9, 15, tzinfo=NY)) == \
            datetime(2026, 9, 8, 9, 25, tzinfo=NY)
        assert sched._schedule_eod_retry(datetime(2026, 9, 8, 9, 16, tzinfo=NY)) is None
    assert add_job.call_count == 1


# ── the catch-up line is a WARNING only past the session's slot (2026-10-28) ──
# The 08:20 ET launch ran the catch-up ten minutes before the 08:30 cron, so "EOD regime
# missed" was a WARNING on every normal morning (8 of 8 sessions 10-16..10-27) and a real
# miss read the same. Slot = 08:30 ET on the next NYSE session; one minute late is the
# cron's own run.

def _catchup_levels(last_row, now):
    _seed_history(last_row)
    seen = []
    sink = logger.add(lambda m: seen.append((m.record["level"].name, m.record["message"])))
    try:
        _run_catchup(now, ["ok"] * 10)
    finally:
        logger.remove(sink)
    return [(lvl, msg) for lvl, msg in seen if msg.startswith("EOD regime")]


@pytest.mark.parametrize("last_row, now", [
    ("2026-10-23", datetime(2026, 10, 27, 8, 20, tzinfo=NY)),   # the 08:20 launch, Monday's row
    ("2026-10-23", datetime(2026, 10, 27, 8, 30, tzinfo=NY)),   # the cron's own run at its slot
    ("2026-10-23", datetime(2026, 10, 26, 17, 0, tzinfo=NY)),   # the session's own evening
    ("2026-09-03", datetime(2026, 9, 8, 8, 20, tzinfo=NY)),     # after Labor Day: Friday's slot is Tuesday
])
def test_catchup_ahead_of_its_slot_is_info(last_row, now):
    lines = _catchup_levels(last_row, now)
    assert [lvl for lvl, _ in lines] == ["INFO"], lines
    assert "due ahead of the 08:30 ET slot" in lines[0][1]


def test_catchup_after_the_slot_is_a_warning():
    lines = _catchup_levels("2026-10-23", datetime(2026, 10, 27, 9, 10, tzinfo=NY))   # late start
    assert [lvl for lvl, _ in lines] == ["WARNING"], lines
    assert "missed for 1 session(s) 2026-10-26..2026-10-26 past their 08:30 ET slot" in lines[0][1]


def test_warning_names_only_the_overdue_sessions():
    # Thursday's row missing at Tuesday's launch: Friday's slot (Monday 08:30) has passed,
    # Monday's (Tuesday 08:30) has not; both are run.
    lines = _catchup_levels("2026-10-22", datetime(2026, 10, 27, 8, 20, tzinfo=NY))
    assert [lvl for lvl, _ in lines] == ["WARNING"], lines
    assert "missed for 1 session(s) 2026-10-23..2026-10-23" in lines[0][1]
    assert lines[0][1].endswith("running 2 now")


def test_eod_slot_is_the_cron_slot():
    from pathlib import Path
    from tests.test_schedule_window import cron_jobs
    job = next(j for j in cron_jobs(Path(sched.__file__).read_text()) if j["id"] == "eod_regime")
    assert (job["hour"], job["minute"]) == (sched.EOD_SLOT.hour, sched.EOD_SLOT.minute)
