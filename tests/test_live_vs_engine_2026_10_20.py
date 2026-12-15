"""live_vs_engine_2026_10_20: the per-set reading and the trade's own bracket."""
import numpy as np
import pandas as pd

import backend.backtest.live_vs_engine_2026_10_20 as lv


def test_cfg_reads_the_trades_own_bracket():
    t = {"entry_price": 100.0, "tp_price": 106.0, "sl_price": 94.0}
    assert lv._cfg(t) == {"tp": 0.06, "sl": 0.06, "pl": [0.04, 0.01], "tdays": 25}


def test_read_counts_divergence_and_ranks_against_the_draws():
    D = pd.DataFrame({"live": [0.02, -0.03, 0.01, 0.04], "eng": [-0.01, -0.02, 0.02, 0.05]})
    R = np.array([[-0.01] * 4, [-0.02] * 4, [0.01] * 4, [-0.01] * 4])      # trades x draws
    r = lv._read(D, R)
    assert (r["live_wr"], r["eng_wr"]) == (0.75, 0.5)
    assert (r["live_win_eng_loss"], r["live_loss_eng_win"]) == (1, 0)
    assert r["rnd_wr"] == 0.25 and r["p_live_wr"] == 0.0                    # every draw wins 1 of 4
    assert r["sign_agreement"] == 0.75


def test_peak_measurement_reads_live_peak_against_highs_and_closes():
    days = ["2026-01-05", "2026-01-06", "2026-01-07"]
    P = {"days": days, "tickers": ["X"],
         "high": pd.DataFrame({"X": [101.0, 105.0, 103.0]}, index=days),
         "close": pd.DataFrame({"X": [100.0, 102.0, 101.0]}, index=days)}
    t = {"ticker": "X", "timestamp": "2026-01-05T15:00:00+00:00", "exited_at": "2026-01-07T15:00:00+00:00",
         "entry_price": 100.0, "peak_price": 104.5}
    r = lv.peak_measurement(P, [t])
    assert r["n"] == 1
    assert abs(r["live_peak_minus_max_close_median"] - 0.025) < 1e-12        # 104.5 vs the best close before exit, 102
    assert abs(r["max_high_minus_live_peak_median"] - 0.005) < 1e-12         # 105 vs 104.5
    assert r["share_reaching_4pct_trigger"] == {"live_peak": 1.0, "max_high": 1.0, "max_close": 0.0}


def test_compare_runs_the_peak_model_it_names(monkeypatch):
    # Found 2026-10-20: patching ef._check_exits_fast was overridden by ladder._simulate's explicit
    # **PEAK, so the "pre-R9" pass ran R9. The pass must reach the simulator's own peak model.
    import backend.backtest.ladder_2026_10 as ld
    seen = []
    monkeypatch.setattr(ld, "_simulate", lambda P, pre, i, j, cfg: seen.append(dict(ld.PEAK)) or {"pnl": 0.01, "reason": "TP"})
    days, tick = ["2026-01-05"], ["X", "Y"]
    P = {"days": days, "tickers": tick, "atr": pd.DataFrame({"X": [0.02], "Y": [0.02]}, index=days),
         "mask": pd.DataFrame({"X": [True], "Y": [True]}, index=days)}
    t = {"id": 1, "ticker": "X", "timestamp": "2026-01-05T15:00:00+00:00", "notional": 100.0, "pnl": 1.0,
         "signal_class": "in_session", "entry_price": 100.0, "tp_price": 106.0, "sl_price": 94.0}
    monkeypatch.setattr(lv, "N_RND", 2)
    monkeypatch.setattr(ld, "quintile", lambda a, m: pd.DataFrame({"X": [0], "Y": [0]}, index=days))
    for flag, want in ((False, ld.PEAK_MODELS["close"]), (True, ld.PEAK_MODELS["high"])):
        seen.clear()
        before = dict(ld.PEAK)
        lv.compare(P, {}, [t], flag, np.random.default_rng(0))
        assert seen and all(s == want for s in seen)
        assert ld.PEAK == before                                  # restored after the pass


# ── T7 S half (2026-12-15): live's time stop per entry from config_changes ──────────────────────────────────────────

def _changes_db(rows):
    import sqlite3
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE config_changes (id INTEGER PRIMARY KEY, ts TEXT, file TEXT, source TEXT, key TEXT, "
                "old TEXT, new TEXT)")
    con.executemany("INSERT INTO config_changes (ts, file, source, key, old, new) VALUES (?, ?, 's', ?, ?, ?)", rows)
    return con


# The production rows (config_changes ids 3 and 4, read 2026-12-15); the demo row (id 5) must not be read.
_REAL = [("2026-11-24T19:39:59.632172+00:00", "live_config.json", "max_hold_days", "25", "30"),
         ("2026-12-11T12:36:28.688807+00:00", "live_config.json", "max_hold_days", "30", "25"),
         ("2026-12-11T12:36:28.955555+00:00", "demo_config.json", "max_hold_days", "30", "25")]


def test_schedule_starts_each_value_at_the_first_session_that_opens_after_the_change():
    sched = lv.time_stop_schedule(_changes_db(_REAL), current=25)
    # 11-24 14:39 ET is inside the session: the tracker's checks that day had already run under 25 -> from 11-25;
    # 12-11 07:36 ET is before the open -> from 12-11
    assert sched == [("", 25), ("2026-11-25", 30), ("2026-12-11", 25)]


def test_schedule_with_no_change_on_record_is_the_current_value():
    assert lv.time_stop_schedule(_changes_db([]), current=27) == [("", 27)]


def _sessions(start, n):
    return [d.date().isoformat() for d in pd.bdate_range(start, periods=n)]


def test_tdays_one_trade_each_side_of_the_change_and_one_across_both():
    sched = [("", 25), ("2026-11-25", 30), ("2026-12-11", 25)]
    days = _sessions("2026-09-01", 120)
    # entered 09-01: session 25 falls in October, under 25
    assert lv.tdays_for(sched, days, days.index("2026-09-01")) == 25
    # entered 11-02: session 25 is 12-07, under 30, so it runs on; session 28 is 12-10 (still 30), and on 12-11
    # (session 29) the value is back to 25 and 29 >= 25: the stop fires at 29, neither 25 nor 30
    i = days.index("2026-11-02")
    assert days[i + 25] == "2026-12-07" and days[i + 29] == "2026-12-11"
    assert lv.tdays_for(sched, days, i) == 29
    # entered 11-25: session 25 is 12-30, under 25 again
    assert lv.tdays_for(sched, days, days.index("2026-11-25")) == 25


def test_tdays_past_the_windows_end_keeps_the_last_value():
    days = _sessions("2026-12-01", 10)
    assert lv.tdays_for([("", 25)], days, 0) == 25


def test_compare_gives_the_trade_and_its_random_entries_the_same_time_stop(monkeypatch):
    import backend.backtest.ladder_2026_10 as ld
    seen = []
    monkeypatch.setattr(ld, "_simulate", lambda P, pre, i, j, cfg: seen.append(cfg["tdays"]) or {"pnl": 0.0, "reason": "TIME"})
    days, tick = ["2026-01-05"], ["X", "Y"]
    P = {"days": days, "tickers": tick, "atr": pd.DataFrame({"X": [0.02], "Y": [0.02]}, index=days),
         "mask": pd.DataFrame({"X": [True], "Y": [True]}, index=days)}
    t = {"id": 1, "ticker": "X", "timestamp": "2026-01-05T15:00:00+00:00", "notional": 100.0, "pnl": 1.0,
         "signal_class": "in_session", "entry_price": 100.0, "tp_price": 106.0, "sl_price": 94.0}
    monkeypatch.setattr(lv, "N_RND", 3)
    monkeypatch.setattr(ld, "quintile", lambda a, m: pd.DataFrame({"X": [0], "Y": [0]}, index=days))
    res = lv.compare(P, {}, [t], True, np.random.default_rng(0), tdays_of=lambda i: 29)
    assert seen == [29, 29, 29, 29] and res["rows"][0]["tdays"] == 29
    seen.clear()
    lv.compare(P, {}, [t], True, np.random.default_rng(0))
    assert set(seen) == {25}                                  # without a schedule: the archived reads' 25
