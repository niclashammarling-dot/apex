"""R218's cells (backend/backtest/config_keys_2026_12.py, config_keys_rows_2026_12.py): demo's config on the engine, the
registered rule per key, and what each rule lets through from the stored rows."""
import json
import pickle
import sqlite3

import numpy as np
import pandas as pd
import pytest

import backend.backtest.config_keys_2026_12 as k
import backend.backtest.config_keys_rows_2026_12 as r
import backend.backtest.engine_fast as ef
import backend.backtest.ladder_2026_10 as ld
from tests.test_engine_flag_off_parity import END, START, synthetic_precomputed

CFG = {"l3_score_threshold_min": 0.45, "take_profit_pct": 0.06, "stop_loss_pct": 0.07, "profit_lock_trigger_pct": 0.04,
       "profit_lock_trail_pct": 0.01, "l2_risk_max_positions_count": 10, "max_hold_days": 25, "l1_eligibility_vix_max": 30,
       "l2_risk_sector_cap_max": 0.4, "l1_eligibility_exit_cooloff_hours": 24, "l1_eligibility_exit_cooloff_win_hours": 168,
       "l1_eligibility_macro_pre_event_penalty": 0.05, "l2_risk_etf_penalty": 0, "l2_risk_etf_floor": -1, "max_position_size": 0.2}


# ── cell A ────────────────────────────────────────────────────────────────────

def test_demos_file_maps_to_the_engine_and_live_is_first_among_the_others():
    kw = k.demo_kwargs(CFG)
    assert kw["l2_risk_etf_penalty"] is None and kw["size_fixed"] == 0.2 and kw["regime_layer"] is True
    assert (kw["sl_cooldown_days"], kw["tp_cooldown_days"]) == (1, 7)
    live = json.loads((k.DEMO_CONFIG.parent / "live_config.json").read_text())
    differences = json.loads((k.DEMO_CONFIG.parent / "config_book_differences.json").read_text())["differences"]
    for key, others in k.ARMS.items():
        assert key in kw or key == "max_position_size", key
        if key in differences:                     # still a difference: the first other value is live's
            assert others[0] == live[key]


def test_a_value_demo_already_holds_refuses_the_cell():
    assert len(k.jobs(CFG)) == (1 + sum(map(len, k.ARMS.values()))) * k.N_STARTS
    with pytest.raises(ValueError, match="does not fit"):
        k.jobs({**CFG, "stop_loss_pct": 0.06})


def test_the_size_cap_is_one_runs_own():
    before = ef.HISTORICAL_DEMO_MAX_POSITION_SIZE
    with pytest.raises(RuntimeError), k.size_cap(0.25):
        assert ef.HISTORICAL_DEMO_MAX_POSITION_SIZE == 0.25
        raise RuntimeError
    assert before == ef.HISTORICAL_DEMO_MAX_POSITION_SIZE


def _rows(diffs, oos=None, deeper=None, key="l2_risk_etf_penalty", sd=0.05):
    """Runs for one key: demo's Calmar 0.5 with spread, each other value `diffs[v]` away."""
    out = {}
    for w in ("IS", "OOS"):
        rec = []
        for s in range(20):
            base = 0.5 + sd * (-1) ** s
            for v, d in [(None, 0.0), *((oos or diffs) if w == "OOS" else diffs).items()]:
                rec.append({"key": None if v is None else key, "value": v, "start": s, "calmar": base + d, "cagr": 0.1,
                            "max_drawdown": 0.10 + (deeper or {}).get(v, 0.0), "profit_per_capital_day_252": 0.2, "trades": 9,
                            "win_rate": 0.6, "returns": None})
        out[w] = pd.DataFrame(rec)
    return out


def YES(a, b):
    return {"passes": True}


def NO(a, b):
    return {"passes": False}


@pytest.mark.parametrize("rows,boot,action,best", [
    (_rows({0.15: 0.02, 0.30: 0.01}), NO, "change", "0.15"),                                # inside the floor: change anyway
    (_rows({0.15: -0.01, 0.30: -0.02}), YES, "change", "0.15"),                             # demo ahead, not by the floor
    (_rows({0.15: -0.5, 0.30: -0.6}, oos={0.15: 0.0, 0.30: 0.0}), NO, "change", "0.15"),    # by the floor, not in the bootstrap
    (_rows({0.15: -0.5, 0.30: -0.6}, oos={0.15: 0.0, 0.30: 0.0}), YES, "keep, to Niclas for live", "0.15"),
    (_rows({0.15: 0.3, 0.30: 0.2}, deeper={0.15: 0.03}), NO, "change", "0.3"),              # the best one is out on drawdown
    (_rows({0.15: 0.3, 0.30: 0.2}, oos={0.15: -0.5, 0.30: -0.5}), YES, "keep", None)])      # every other value out OOS
def test_the_registered_rule(rows, boot, action, best):
    got = k.read_key("l2_risk_etf_penalty", rows, 0, boot)
    assert (got["action"], got["best"]) == (action, best)
    if action == "change":
        assert got["to_live_value"] is (best == "0.15")


def test_the_bootstrap_separates_a_real_lead_from_noise():
    days = [d.date().isoformat() for d in pd.bdate_range("2019-01-02", periods=600)]
    noise = np.random.default_rng(1).normal(0, 0.01, 600)
    good, flat = ({"returns": dict(zip(days, x, strict=True))} for x in (noise + 0.003, noise))
    assert k._boot(good, flat)["passes"] and not k._boot(flat, good)["passes"]


def test_one_window_runs_resumes_and_reads(monkeypatch, tmp_path, capsys):
    pre = synthetic_precomputed()
    pre["trading_days"], pre["raw_data"] = pre["trading_days"][-20:], pre["raw_data"].iloc[-112:]
    monkeypatch.setattr(ef, "precompute", lambda a, b: dict(pre))
    monkeypatch.setattr("backend.backtest.coverage.CENSUS_DIR", tmp_path / "never")
    monkeypatch.setattr(k, "WINDOWS", {w: (START.isoformat(), END.isoformat()) for w in ("IS", "OOS")})
    monkeypatch.setattr(k, "ARMS", {"stop_loss_pct": [0.06, 0.01]})
    monkeypatch.setattr(k, "N_STARTS", 2)
    monkeypatch.setattr(k, "DEMO_CONFIG", tmp_path / "demo_config.json")
    k.DEMO_CONFIG.write_text(json.dumps(CFG))
    built, real = [], ef.build_regime_timeline
    timeline = real(pre)
    monkeypatch.setattr(ef, "build_regime_timeline", lambda p: built.append(1) or timeline)
    monkeypatch.setattr(k, "read_key", lambda key, rows, demo: {"demo": demo, "live": 0.06, "action": "change", "best": "0.06"})
    (tmp_path / "timeline_OOS.pkl").write_bytes(pickle.dumps(timeline))
    args = [str(tmp_path), "--workers", "1"]
    assert k.main(args) == 0 and built == [1]                        # OOS's timeline was kept from before
    first = (tmp_path / "runs_IS.jsonl").read_text()
    assert len(first.splitlines()) == 6
    (tmp_path / "runs_IS.jsonl").write_text("".join(first.splitlines(keepends=True)[:4]))
    assert k.main([*args, "--windows", "IS"]) == 0
    again = [json.loads(x) for x in (tmp_path / "runs_IS.jsonl").read_text().splitlines()]
    assert again == [json.loads(x) for x in first.splitlines()]       # the two missing runs, the same results
    assert k.main([*args, "--read"]) == 0 and "stop_loss_pct: demo 0.07, live 0.06 -> change to 0.06" in capsys.readouterr().out
    (tmp_path / "runs_OOS.jsonl").write_text("".join((tmp_path / "runs_OOS.jsonl").read_text().splitlines(keepends=True)[:5]))
    with pytest.raises(ValueError, match="runs missing"):
        k.read(tmp_path)


# ── cell B ────────────────────────────────────────────────────────────────────

def _checks(pc, own, rs=True, va=False, uc=False, mode="per_ticker_p25", error=False):
    return json.dumps({"relative_strength": {"pass": rs, **({"error": True} if error else {})}, "volume_accumulation": {"pass": va},
                       "unusual_calls": {"pass": uc}, "put_call_ratio": {"pass": pc < own, "pc_ratio": pc, "threshold": own, "threshold_mode": mode}})


def test_both_pcr_rules_from_one_stored_row():
    at = "2026-10-01T14:00:00+00:00"
    d = r.pcr_days([("AAA", at, _checks(0.70, 0.60)),              # live's rule only
                    ("BBB", at, _checks(1.10, 1.30)),              # demo's rule only
                    ("CCC", at, _checks(0.70, 0.60, uc=True)),     # both, by the call volume
                    ("DDD", at, _checks(0.10, 0.60, rs=False)),    # neither: the price group fails
                    ("EEE", at, _checks(0.10, 0.60, error=True)),  # neither: a data error in it
                    ("AAA", "2026-10-01T15:00:00+00:00", _checks(0.50, 0.60)),              # later the same day: demo's too
                    ("FFF", at, _checks(0.50, 0.85, mode="pooled_scalar_fallback"))]).set_index("ticker")
    assert d[["own", "pooled"]].to_dict("index") == {
        "AAA": {"own": True, "pooled": True}, "BBB": {"own": True, "pooled": False}, "CCC": {"own": True, "pooled": True},
        "DDD": {"own": False, "pooled": False}, "EEE": {"own": False, "pooled": False}}


def test_grok_reads_the_days_highest_score_and_the_early_look_is_between_the_two_cooloffs():
    g = r.grok_days([("AAA", "2026-10-01T14:00:00+00:00", 0.05), ("AAA", "2026-10-01T18:00:00+00:00", 0.15), ("AAA", "2026-10-02T14:00:00+00:00", -0.2)])
    assert g["grok"].tolist() == [0.15, -0.2]
    stop, buy = "FILTERED_L4_SENTIMENT_GROK", "TRADE_EXECUTED"
    looks = r.early_looks([("AAA", "2026-10-01T14:00:00+00:00", stop), ("AAA", "2026-10-01T18:30:00+00:00", buy),
                           ("BBB", "2026-10-01T14:00:00+00:00", stop), ("BBB", "2026-10-01T19:30:00+00:00", buy),
                           ("CCC", "2026-10-01T18:30:00+00:00", buy), ("DDD", "2026-10-01T14:00:00+00:00", None)])
    assert [x["ticker"] for x in looks] == ["AAA"] and looks[0]["hours_after_the_stop"] == 4.5


COLS = ["ticker", "date", "grok", "score", "market_ok", "allocated", "pnl_demo", "reason_demo", "exit_demo"]


def _days(pnls, ticker="AAA", grok=0.5):
    dates = [d.date().isoformat() for d in pd.bdate_range("2026-07-06", periods=len(pnls) * 10)[::10]] if pnls else []
    return pd.DataFrame([[ticker, d, grok, 1.0, True, True, p, "TP" if p > 0 else "SL", d] for d, p in zip(dates, pnls, strict=True)], columns=COLS)


def test_compare_needs_a_sum_above_zero_and_its_lower_bound_too():
    good, none = _days([0.05] * 10), _days([])
    assert r.compare(good, none)["demo_expressly_better"] is True
    assert r.compare(none, good)["demo_expressly_better"] is False and r.compare(none, good)["sum"] == pytest.approx(-0.5)
    assert r.compare(_days([0.06, -0.05] * 5), none)["demo_expressly_better"] is False      # ahead, not beyond the noise
    assert r.compare(none, none)["demo_expressly_better"] is False


def test_grok_picks_the_best_of_the_others_per_scored_day():
    df = pd.concat([_days([0.05] * 6, "AAA", 0.9), _days([-0.05] * 6, "BBB", 0.25), _days([0.04] * 6, "CCC", 0.12)], ignore_index=True)
    got = r.read_grok(df)
    assert got["best_other"] == 0.3 and got["scored_ticker_days"] == 18
    assert got["demo_against_best"]["only_demo"]["sum"] == pytest.approx(-0.30) and not got["demo_against_best"]["demo_expressly_better"]
    assert r.read_grok(df.iloc[:0])["best_other"] is None


def test_the_rows_cell_end_to_end(monkeypatch, tmp_path):
    pre = synthetic_precomputed()
    day = [d.isoformat() for d in pre["trading_days"]]
    db = tmp_path / "rows.db"
    c = sqlite3.connect(db)
    for book in ("demo", "live"):
        c.execute(f"CREATE TABLE {book}_gate_history (id INTEGER PRIMARY KEY, ticker, timestamp, l5_positioning_checks, l4_sentiment_score, stop_code)")
        for n, t in ((5, "AAA"), (20, "BBA"), (40, "CCA"), (len(day) - 1, "AAB")):
            c.execute(f"INSERT INTO {book}_gate_history (ticker, timestamp, l5_positioning_checks, l4_sentiment_score, stop_code) VALUES (?,?,?,?,?)",
                      (t, day[n] + "T15:00:00+00:00", _checks(0.7, 0.6), 0.4, "FILTERED_L4_SENTIMENT_GROK"))
    c.commit()
    c.close()
    monkeypatch.setattr(ef, "precompute", lambda a, b: pre)
    monkeypatch.setattr("backend.backtest.coverage.CENSUS_DIR", tmp_path / "never")
    for name, v in (("DB", db), ("PCR_SINCE", "2000"), ("GROK_SINCE", "2000")):
        monkeypatch.setattr(r, name, v)
    peak = ld.PEAK
    assert r.main([str(tmp_path / "rows.json")]) == 0
    assert ld.PEAK is peak and peak is not ld.PEAK_MODELS["polled"]      # left as found (CI 537)
    out = json.loads((tmp_path / "rows.json").read_text())
    assert out["pcr_mode"]["ticker_days"] == 3 and out["pcr_mode"]["only_other"]["ticker_days"] == 3     # the last session has no exit
    assert out["grok_min"]["live"]["scored_ticker_days"] == 3 and out["cooloff"]["live_entries_between_4_and_5_h"] == []
