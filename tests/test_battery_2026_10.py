"""The rerun battery's own logic (2026-10-19): unit identity and sharing, start shifts on a
shared regime timeline, regime-constant patches, the H-V1 scaler, re-entry classing, the
readers' rules, and the run guard. Synthetic OHLCV from tests/test_engine_flag_off_parity.py;
the engine and metrics have their own tests. Nothing here runs the battery."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import backend.backtest.battery_2026_10 as bt
import backend.backtest.engine_fast as ef
import backend.regime.regime_bayes as rbm
from backend.config import LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX
from tests.test_engine_flag_off_parity import RUN_KW, synthetic_precomputed


# ── Units ─────────────────────────────────────────────────────────────────────

def test_a_unit_shared_by_cells_runs_once():
    cells = bt.build_cells()
    r2 = bt.unit("IS", bt.R2).key()
    holders = [c.name for c in cells.values() if any(u.key() == r2 for u in c.units)]
    assert {"profit_read", "noise_floor", "regime_recovery", "vix_scaler_hv1"} <= set(holders)
    allu = [u for c in cells.values() for u in c.units]
    assert len(bt.ordered(allu)) == len({u.key() for u in allu})
    # the 3B baseline and the cap 0.30 point are the same run as plain R2 only when the
    # override equals the incumbent; they are their own units otherwise, never merged by name
    assert bt.unit("IS", bt.R2, l2_risk_sector_cap_max=0.30).key() != r2


def test_keys_separate_everything_that_changes_a_run():
    base = bt.unit("IS", bt.R2)
    variants = [bt.unit("OOS", bt.R2), bt.unit("IS", bt.R2, 1), bt.unit("IS", bt.R1),
                bt.unit("IS", bt.R2, regime={"POSTERIOR_CLAMP_FLOOR": 0.10}),
                bt.unit("IS", bt.R2, vix9d_kelly=True), bt.unit("IS", bt.R2, row2_neutral=True)]
    keys = {base.key()} | {v.key() for v in variants}
    assert len(keys) == 1 + len(variants)
    rnd = bt.rnd_units(base)
    assert len({u.key() for u in rnd}) == len(bt.RND_SEEDS)
    assert bt.rnd_units(bt.unit("IS", bt.R1))[0].key() != rnd[0].key()      # the reference is in the key


def test_rnd_units_come_after_their_reference():
    ref = bt.unit("IS", bt.R2)
    order = bt.ordered(bt.rnd_units(ref)[:3])                  # the reference is pulled in
    assert order[0].key() == ref.key() and all(u.rnd_ref is not None for u in order[1:])


def test_blocked_cells_say_why_and_have_no_units():
    cells = bt.build_cells()
    for name in ("check80_counterfactual", "earnings_on_off"):
        assert cells[name].blocked and not cells[name].units


# ── Runner on synthetic data ──────────────────────────────────────────────────

@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    pre = synthetic_precomputed()
    days = pre["trading_days"]
    spy = pre["raw_data"]["SPY"]["Close"].dropna()
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    r = bt.Runner(bt.Store(tmp_path_factory.mktemp("battery")), "deadbeef")
    r.pre["IS"] = pre
    r.market["IS"] = {"spy": spy, "rf": pd.Series(0.0, index=idx),
                      "vix9d": pd.Series(np.linspace(12, 30, len(idx)), index=idx)}
    r.inc = dict(RUN_KW)
    return r


def test_start_shift_slices_the_days_and_shares_one_timeline(runner):
    days = runner.pre["IS"]["trading_days"]
    a = runner.run(bt.unit("IS", bt.R2, 0))
    b = runner.run(bt.unit("IS", bt.R2, 5))
    assert a["first_day"] == days[0].isoformat() and b["first_day"] == days[5].isoformat()
    assert b["trading_days"] == [d.isoformat() for d in days[5:]]
    assert all(t["entry_date"] >= days[5].isoformat() for t in b["trade_log"])
    # built once, on the full window; other tests sharing the module runner may add patched timelines first
    # (ci_local runs node ids in its own order, 2026-12-17)
    assert [k for k in runner.timelines if k[0] == "IS" and k[1] == ()] == [("IS", ())]
    assert sorted(b["regime_days"]) == [d.isoformat() for d in days]
    assert a["commit"] == "deadbeef" and isinstance(a["gaps"], list) and a["gaps"]
    assert set(a["spy_em"]) == {"cash0", "tbill"} and "spy_em" not in b


def test_regime_patch_builds_its_own_timeline_and_restores(runner, monkeypatch):
    seen = []
    real = ef.build_regime_timeline
    monkeypatch.setattr(ef, "build_regime_timeline", lambda p: (seen.append(rbm.POSTERIOR_CLAMP_FLOOR), real(p))[1])
    runner.run(bt.unit("IS", bt.R2, regime={"POSTERIOR_CLAMP_FLOOR": 0.10}))
    assert seen == [0.10]
    assert rbm.POSTERIOR_CLAMP_FLOOR == 0.05
    assert ("IS", (("POSTERIOR_CLAMP_FLOOR", 0.10),)) in runner.timelines


def test_rnd_unit_copies_its_reference_counts(runner):
    ref = bt.unit("IS", bt.R2)
    runner.store.put(ref, runner.run(ref))
    u = bt.rnd_units(ref)[0]
    rec = runner.run(u)
    assert rec["seed"] == 1 and {"alpha_tbill", "spy_em_calmar", "calmar", "expectancy"} <= set(rec)


def test_every_unit_carries_the_gap_line_and_its_key_ignores_the_gap_file(runner, tmp_path, monkeypatch):
    """Niclas 2026-11-23: the Runner attaches gap_bounds.describe() to every unit it runs, as metadata outside
    what is hashed, so a PRODUCTION_GAP.md change never invalidates a stored unit. Positive control: the line on
    the result does follow the file."""
    import backend.backtest.gap_bounds as gb
    u = bt.unit("IS", bt.R2)
    key, path = u.key(), runner.store.path(u)
    real = runner.run(u)
    # 2026-12-04: the line is the unit's window's (a defect row bounded `before D` is left out of a window starting
    # on or after D, PRODUCTION_GAP row 35)
    assert real["gap_bounds"] == gb.describe(u.regime_layer, first_day=real["first_day"])
    assert real["gap_bounds"].startswith(f"{len(real['gaps'])} PRODUCTION_GAP")
    runner.store.put(u, real)            # its reference, whichever tests ran before this one (the selected run found it missing, 2026-12-23)
    rnd = runner.run(bt.rnd_units(u)[0])
    assert rnd["gap_bounds"] == real["gap_bounds"]                    # RND units carry it too
    table = tmp_path / "PRODUCTION_GAP.md"
    table.write_text("| # | Component | Where | Status |\n|---|---|---|---|\n| 99 | Synthetic | x | **no** |\n")
    monkeypatch.setattr(gb, "GAP_FILE", table)
    moved = runner.run(u)
    assert moved["gap_bounds"] == "1 PRODUCTION_GAP rows not modelled: 99", "control: the line reads the file"
    assert u.key() == key and runner.store.path(u) == path and bt.unit("IS", bt.R2).key() == key
    assert moved["trade_log"] == real["trade_log"] and moved["unit"] == real["unit"]


def test_ladder_l3_arm_is_the_runners_engine_and_carries_the_gap_line(runner, monkeypatch):
    """2026-11-24: ladder._engine (T5/T6 and the cards exits_l3_m4, exits_atr, exits_capped_stop, S14 R1) copied the
    engine call and its results had no bound line. It now runs Runner.engine: same trades as Runner.run, plus the
    line; an `over` reaches the engine."""
    import backend.backtest.ladder_2026_10 as ld
    monkeypatch.setattr(ld, "_R", runner)
    l3 = ld._engine("IS", bt.R2, 0, {})
    ref = runner.run(bt.unit("IS", bt.R2, 0))
    assert l3["trade_log"] == ref["trade_log"] and l3["days"] == ref["trading_days"]
    assert l3["gap_bounds"] == ref["gap_bounds"]
    seen, real_engine = [], runner.engine
    monkeypatch.setattr(runner, "engine", lambda u, over=None, extra=None: (seen.append((over, extra)),
                                                                             real_engine(u, over, extra))[1])
    ld._engine("IS", bt.R2, 0, {"l2_risk_max_positions_count": 1}, random_entries=None)
    assert seen == [({"l2_risk_max_positions_count": 1}, None)]
    _, kw = real_engine(bt.unit("IS", bt.R2), {"l2_risk_max_positions_count": 1})
    assert kw["l2_risk_max_positions_count"] == 1 != {**runner.incumbent(), **bt.unit("IS", bt.R2).kwargs}.get(
        "l2_risk_max_positions_count")


def test_row2_neutral_scores_l2_with_neutral_weights(runner, monkeypatch):
    seen = set()
    real = ef._get_candidates_from_cache

    def spy(*a, **kw):
        seen.add(kw.get("regime_state"))
        return real(*a, **kw)
    monkeypatch.setattr(ef, "_get_candidates_from_cache", spy)
    pre = {**runner.pre["IS"], "regime_timeline": runner._timeline("IS", ())}
    ef.run("2025-03-03", "2025-06-27", precomputed=pre, **RUN_KW, regime_layer=True, row2_neutral=True)
    assert seen == {"neutral"}
    buckets = {v["bucket"] for v in pre["regime_timeline"]["days"].values()}
    seen.clear()
    ef.run("2025-03-03", "2025-06-27", precomputed=pre, **RUN_KW, regime_layer=True)
    assert seen == buckets


# ── H-V1 scaler ───────────────────────────────────────────────────────────────

def test_vix9d_factor_maps_the_63_session_rank_to_075_025():
    idx = pd.bdate_range("2025-01-01", periods=70)
    up = pd.Series(np.arange(70, dtype=float), index=idx)         # every day the window's highest
    days = [d.date().isoformat() for d in idx[62:]] + ["2099-01-01"]
    k, missing = bt.vix9d_kelly_factor(up, days)
    assert missing == 1 and all(v == pytest.approx(0.25) for v in k.values())
    k, _ = bt.vix9d_kelly_factor(-up, days)                         # every day the lowest
    assert all(v == pytest.approx(0.75) for v in k.values())
    flat = pd.Series(5.0, index=idx)
    k, _ = bt.vix9d_kelly_factor(flat, days)                        # ties sit at the mid-rank
    assert all(v == pytest.approx(0.5) for v in k.values())


# ── Re-entry classes (cooloff mechanism) ──────────────────────────────────────

def _t(ticker, entry, exit_, reason, pnl, pct=1.0):
    return {"ticker": ticker, "entry_date": entry, "exit_date": exit_, "exit_reason": reason,
            "pnl": pnl, "pnl_pct": pct}


def test_reentry_classes_by_last_exit_and_sessions_since():
    days = [f"2025-01-{d:02d}" for d in range(1, 32)] + [f"2025-02-{d:02d}" for d in range(1, 29)]
    trades = [
        _t("A", days[0], days[2], "TP", 10),       # win exit day 2
        _t("A", days[4], days[4], "SL", -5),       # re-entry 2 sessions later; own same-day exit not prior
        _t("A", days[4], days[9], "TIME", -1),     # same day as the SL exit: the 0 bin, after a loss
        _t("B", days[0], days[1], "TSL", -2),      # TSL with a loss is a loss
        _t("B", days[40], days[41], "TP", 3),      # 39 sessions after: fresh
        _t("C", days[10], days[12], "TIME", -1),
        _t("C", days[20], days[22], "TP", 1),      # 8 sessions after a time stop
    ]
    cls = bt._reentry_classes(trades, days)
    names = {k: [(t["ticker"], t["entry_date"]) for t in v] for k, v in cls.items()}
    assert names["win_1-3"] == [("A", days[4])]
    assert names["loss_0"] == [("A", days[4])]
    assert names["TIME_8-14"] == [("C", days[20])]
    assert ("B", days[40]) in names["fresh"] and ("A", days[0]) in names["fresh"]


def test_welch_and_bootstrap_zero_on_identical_inputs():
    w = bt.welch([1.0, 2.0, 3.0], [1.0, 2.0, 3.0])
    assert w["diff"] == 0 and w["ci95"][0] < 0 < w["ci95"][1]
    r = pd.Series(np.random.default_rng(1).normal(0.0005, 0.01, 300), index=pd.bdate_range("2020-01-01", periods=300))
    bs = bt.block_bootstrap_calmar_diff(r, r, draws=50)
    assert bs["ci95"] == [0.0, 0.0]


# ── Readers ───────────────────────────────────────────────────────────────────

class FakeStore(bt.Store):
    def __init__(self):
        self.recs: dict[str, dict] = {}

    def has(self, u):
        return u.key() in self.recs

    def get(self, u):
        if u.key() not in self.recs:
            raise bt.MissingUnit(u)
        return self.recs[u.key()]

    def put(self, u, rec):
        self.recs[u.key()] = rec


def _rec(calmar, years=None, folds=None):
    return {"summary": {"calmar": calmar}, "years": {y: {"calmar": c} for y, c in (years or {}).items()},
            "folds": {f: {"calmar": c, "max_drawdown": 0.1} for f, c in (folds or {}).items()}}


def test_3b_reader_needs_six_of_eight_years_in_sample():
    s = FakeStore()
    ys = [str(y) for y in range(2019, 2027)]
    s.put(bt.unit("IS", bt.R2, row2_neutral=False), _rec(1.0, dict(zip(ys, [2, 2, 2, 2, 2, 0, 0, 0]))))
    s.put(bt.unit("IS", bt.R2, row2_neutral=True), _rec(0.9, dict.fromkeys(ys, 1)))
    oys = ["2015", "2016", "2017", "2018"]
    s.put(bt.unit("OOS", bt.R2, row2_neutral=False), _rec(0.5, dict(zip(oys, [2, 2, 0, 0]))))
    s.put(bt.unit("OOS", bt.R2, row2_neutral=True), _rec(0.4, dict.fromkeys(oys, 1)))
    v = bt.read_3b(s)
    assert v["IS"]["rules"][0]["passed"] is False and v["IS"]["rules"][0]["years"] == "5/8"
    assert v["OOS"]["rules"][0]["verdict"] == "switch-off stands, weak"


def test_cap_reader_neighbours_exclude_030_and_need_four_folds():
    s = FakeStore()
    win = dict.fromkeys(bt.CAP_FOLDS, 2.0)
    for b in (bt.R2, bt.R1):
        for c in bt.CAP_GRID:
            good = c in (0.25, 0.26, 0.29, 0.35)
            s.put(bt.unit("IS", b, l2_risk_sector_cap_max=c),
                  _rec(1.2 if good else 0.8, folds=win if good else dict.fromkeys(bt.CAP_FOLDS, 0.0)))
        s.recs[bt.unit("IS", b, l2_risk_sector_cap_max=0.30).key()] = _rec(1.0, folds=dict.fromkeys(bt.CAP_FOLDS, 1.0))
    for c in (0.25, 0.30):
        s.put(bt.unit("OOS", bt.R2, l2_risk_sector_cap_max=c), _rec(0.1, {"2015": 1}))
        s.put(bt.unit("OOS", bt.R1, l2_risk_sector_cap_max=c), _rec(0.1, {"2015": 1}))
    g = bt.read_sector_cap(s)["IS_R2"]["grid"]
    assert g["0.29"]["passes"] is False                   # neighbours 0.28 (bad) and 0.35
    assert g["0.25"]["passes"] is False                   # neighbour 0.20 is bad
    assert g["0.26"]["passes"] is False and g["0.26"]["neighbours_beat_030"] is False
    assert g["0.35"]["neighbours_beat_030"] is False      # 0.29 good, 0.40 bad


def test_a_reader_with_missing_units_reports_incomplete_never_a_pass(tmp_path):
    v = bt.read_all(bt.build_cells(), bt.Store(tmp_path), tmp_path)
    assert v.pop("_flips") == []                          # nothing read, nothing flipped
    assert v.pop("_family")["m"] == 0
    for name, verdict in v.items():
        assert ("blocked" in verdict) != ("incomplete" in verdict), name
    assert (tmp_path / "verdicts" / "profit_read.json").exists()


def test_every_verdict_names_its_producer_for_the_vault_gate(tmp_path):
    import json
    from backend.backtest.battery_2026_10 import SCRIPT
    bt.read_all(bt.build_cells(), bt.Store(tmp_path), tmp_path, "abc123", ["out", "--read"])
    repo = Path(__file__).resolve().parent.parent
    assert (repo / SCRIPT).exists()
    for f in (tmp_path / "verdicts").iterdir():
        if f.name in ("_flips.json", "_family.json"):
            continue
        p = json.loads(f.read_text())["producer"]
        assert p["repo"] == "apex" and p["commit"] == "abc123" and p["script"] == SCRIPT
        assert p["run"].endswith("out --read") and p["why"].startswith("raw/notes/2026-") and " " not in p["why"]


# ── Run guard ─────────────────────────────────────────────────────────────────

def test_run_is_refused_without_a_ruling_and_on_a_dirty_tree(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(bt.Runner, "run", lambda self, u: ran.append(u))
    assert bt.main([str(tmp_path), "--cells", "regime_weights_3b", "--run"]) == 2
    monkeypatch.setattr(bt, "git_state", lambda: ("abc", True))
    assert bt.main([str(tmp_path), "--cells", "regime_weights_3b", "--run", "--ruling", "ja"]) == 2
    assert ran == [] and not (tmp_path / "manifest.json").exists()


def test_plan_counts_without_running(tmp_path, capsys):
    assert bt.main([str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert '"unique_units"' in out and not list(Path(tmp_path, "units").iterdir())


# ── engine_fast.run honours its window on a precompute (2026-10-19) ───────────

def test_run_on_a_precompute_slices_to_its_window_and_refuses_outside(runner):
    pre = synthetic_precomputed()
    days = pre["trading_days"]
    a, b = days[10], days[40]
    res = ef.run(a.isoformat(), b.isoformat(), precomputed=pre, **RUN_KW)
    assert res["equity_curve"][0]["date"] == a.isoformat()
    assert all(a.isoformat() <= t["entry_date"] <= b.isoformat() for t in res["trade_log"])
    assert max(p["date"] for p in res["equity_curve"]) <= b.isoformat()
    sliced = ef.run(a.isoformat(), b.isoformat(),
                    precomputed={**pre, "trading_days": [d for d in days if a <= d <= b]}, **RUN_KW)
    assert res["trade_log"] == sliced["trade_log"]               # the same as slicing by hand
    with pytest.raises(ValueError, match="outside the precompute"):
        ef.run(a.isoformat(), "2099-01-01", precomputed=pre, **RUN_KW)
    with pytest.raises(ValueError, match="outside the precompute"):
        ef.run("2025-03-03", b.isoformat(), precomputed={**pre, "window": (a.isoformat(), b.isoformat())}, **RUN_KW)


def test_engine_sharpe_slices_the_same_way():
    from backend.backtest import engine_sharpe as es
    pre = synthetic_precomputed()
    days = pre["trading_days"]
    a, b = days[10], days[40]
    res = es.run(a.isoformat(), b.isoformat(), precomputed=pre)
    assert all(a.isoformat() <= t["entry_date"] <= b.isoformat() for t in res["trade_log"])
    with pytest.raises(ValueError, match="outside the precompute"):
        es.run(a.isoformat(), "2099-01-01", precomputed=pre)


# ── Fix reverts (7C attribution; 2026-10-19) ──────────────────────────────────

from tests.test_engine_flag_off_parity import GOLDEN, END, START, _summary, matches_golden   # noqa: E402


def _ef(pre, **kw):
    return ef.run(START.isoformat(), END.isoformat(), precomputed=pre, **{**RUN_KW, **kw})


def test_every_fix_reverted_is_the_parent_engine():
    # Positive control for the attribution set: with all seven reverts the engine reproduces
    # the cf3db17 golden, without the macro monkeypatch the golden test needs.
    import json
    revert = {k: v for _, kw in bt.FIXES.values() for k, v in kw.items()}
    assert matches_golden(_summary(_ef(synthetic_precomputed(), **revert)), json.loads(GOLDEN.read_text())) == []


def test_macro_revert_enters_on_hard_block_days():
    from backend.macro_calendar import macro_status
    pre = synthetic_precomputed()
    hard = {d.isoformat() for d in pre["trading_days"] if macro_status(d)[0] == "hard_block"}
    assert not {t["entry_date"] for t in _ef(pre)["trade_log"]} & hard
    assert {t["entry_date"] for t in _ef(pre, macro_blackout=False)["trade_log"]} & hard


def test_vix_revert_lets_the_threshold_day_through():
    pre = synthetic_precomputed()
    pre = {**pre, "vix_cache": {d.isoformat(): 30.0 for d in pre["trading_days"]}}
    assert _ef(pre, l1_eligibility_vix_max=30.0)["total_trades"] == 0
    assert _ef(pre, l1_eligibility_vix_max=30.0, vix_block_inclusive=False)["total_trades"] > 0


def _reentries_after(trades, reason, days):
    out = 0
    for t in trades:
        if t.get("exit_reason") != reason or not t.get("exit_date"):
            continue
        x = pd.Timestamp(t["exit_date"])
        out += sum(1 for u in trades if u["ticker"] == t["ticker"]
                   and x < pd.Timestamp(u["entry_date"]) < x + pd.Timedelta(days=days))   # day x+N is open
    return out


def test_cooloff_revert_sets_no_window_after_a_time_exit():
    pre = synthetic_precomputed()
    kw = dict(time_stop_days=3, sl_cooldown_days=20, tp_cooldown_days=0)
    fixed, old = _ef(pre, **kw)["trade_log"], _ef(pre, cooloff_per_exit=False, **kw)["trade_log"]
    assert any(t["exit_reason"] == "TIME" for t in fixed)
    assert _reentries_after(fixed, "TIME", 20) == 0
    assert _reentries_after(old, "TIME", 20) > 0


# ── RND keeps the reference's slots, not row 14's score bar (1C) ──────────────

def test_rnd_fills_the_reference_slots_above_the_roof_without_the_score_bar():
    pre = synthetic_precomputed()
    days = [d.isoformat() for d in pre["trading_days"]]
    rnd = {"seed": 3, "per_day": dict.fromkeys(days, 5), "open_cap": dict.fromkeys(days, 3)}
    # lock1 0.99: row 14's bar above the roof cannot be met by any score, so a score bar
    # would hold RND at one position; the reference's 3 slots are what it gets instead.
    res = _ef(pre, l2_risk_max_positions_count=1, l3_score_threshold_min=0.99, l2_risk_overflow_step=None, random_entries=rnd)
    opened = bt.open_after_entries(res["trade_log"], days)
    assert max(opened.values()) == 3


def test_open_after_entries_counts_exits_before_entries():
    days = ["2025-01-01", "2025-01-02", "2025-01-03"]
    log = [{"entry_date": days[0], "exit_date": days[1]}, {"entry_date": days[1], "exit_date": None},
           {"entry_date": days[1], "exit_date": days[2]}]
    assert bt.open_after_entries(log, days) == {days[0]: 1, days[1]: 2, days[2]: 1}


# ── 1C and 6C readers ─────────────────────────────────────────────────────────

def _erec(e):
    return {"summary": {"expectancy": {"usd": {"mean": e}}}}


def test_signal_edge_needs_four_of_five_starts():
    s = FakeStore()
    for st in bt.RND_STARTS:
        ref = bt.unit("IS", bt.R2, st)
        s.put(ref, _erec(10.0 if st != 16 else 0.0))              # above at 4 of 5
        for u in bt.rnd_units(ref):
            s.put(u, {"seed": u.seed, "expectancy": {"usd": {"mean": u.seed / 200 * 5}}})
    r = bt._signal_edge(s, "IS", "R2", bt.R2)
    assert r["passed"] is True and r["starts_above"] == "4/5" and r["start0_as_preregistered"] is True
    s.put(bt.unit("IS", bt.R2, 12), _erec(0.0))
    assert bt._signal_edge(s, "IS", "R2", bt.R2)["passed"] is False


def test_etf_reader_needs_start0_and_eleven_of_twenty():
    s = FakeStore()
    e = lambda pf: {"engine": {"profit_factor": pf, "cagr": 0.05, "max_drawdown": 0.1}, "summary": {"max_drawdown": 0.1}}
    for st in bt.starts():
        s.put(bt.unit("IS", bt.R2, st, l2_risk_etf_penalty=None), e(1.0))
        for r in bt.ETF_RATES:
            for f in bt.ETF_FLOORS:
                good = (r == 0.15 and st < 11) or (r == 0.20 and 0 < st <= 15)
                s.put(bt.unit("IS", bt.R2, st, l2_risk_etf_penalty=r, l2_risk_etf_floor=f), e(1.05 if good else 1.0))
    v = bt.read_etf(s)
    assert v["grid"]["0.15"]["floors"]["-1.0"]["meets_starts"] == "11/20" and v["rules"][0]["passed"] is True
    assert v["grid"]["0.2"]["floors"]["-1.0"]["passes"] is False            # 15/20 but not at start 0
    assert "engine_fast" in v["read"] and "engine.py" in v["read"]


def test_etf_reader_reads_the_one_drawdown_definition():
    # PRODUCTION_GAP row 38 (2026-12-07): the ETF card reads profit_metrics' drawdown (the unit's summary), as every
    # other cell, not the engine's. Fails on the parent: a CAGR arm whose summary drawdown is 3 points worse passes there.
    s = FakeStore()
    e = lambda cagr, dd: {"engine": {"profit_factor": 1.0, "cagr": cagr, "max_drawdown": 0.10},
                          "summary": {"max_drawdown": dd}}
    for st in bt.starts():
        s.put(bt.unit("IS", bt.R2, st, l2_risk_etf_penalty=None), e(0.05, 0.10))
        for r in bt.ETF_RATES:
            for f in bt.ETF_FLOORS:
                s.put(bt.unit("IS", bt.R2, st, l2_risk_etf_penalty=r, l2_risk_etf_floor=f), e(0.06, 0.13))
    v = bt.read_etf(s)
    assert v["grid"]["0.15"]["floors"]["-1.0"]["max_drawdown"] == 0.13 and v["rules"][0]["passed"] is False


# ── Flips and their attribution (7C) ──────────────────────────────────────────

class AnyStore(FakeStore):
    """A plausible record for every unit, so every reader runs end to end."""
    def get(self, u):
        if u.key() in self.recs:
            return self.recs[u.key()]
        if u.seed is not None:
            return {"seed": u.seed, "expectancy": {"usd": {"mean": 0.0}}, "alpha_tbill": 0.0,
                    "calmar": 0.5, "spy_em_calmar": 1.0}
        idx = pd.bdate_range("2019-01-02", periods=300)
        walk = np.cumprod(1 + np.random.default_rng(0).normal(0.0004, 0.01, len(idx)))
        eq = [{"date": d.date().isoformat(), "balance": 10_000 * w} for d, w in zip(idx, walk)]
        yrs = {str(y): {"calmar": 1.0, "max_drawdown": 0.1, "total_return": 0.1} for y in range(2015, 2027)}
        folds = {f: {"calmar": 1.0, "max_drawdown": 0.1, "total_return": 0.1}
                 for w in bt.EVENT_FOLDS.values() for f in w}
        return {"summary": {"calmar": 1.0, "expectancy": {"usd": {"mean": 1.0}}, "total_return": 0.1, "max_drawdown": 0.1,
                            "vs_spy_tbill": {"alpha_annual": 0.0, "t_alpha": 0.0}},
                "spy_em": {"tbill": {"calmar": 2.0}}, "years": yrs, "folds": folds, "equity_curve": eq,
                "engine": {"profit_factor": 1.0, "cagr": 0.05, "max_drawdown": 0.1, "total_trades": 1}, "trade_log": [],
                "trading_days": [], "regime_days": {}, "kwargs": {}}


def test_every_archived_rule_resolves_on_its_reader(tmp_path):
    v = bt.read_all(bt.build_cells(), AnyStore(), tmp_path)
    for cell, what, get, then, commit, src in bt.ARCHIVED:
        assert "incomplete" not in v[cell], cell
        now = bt._archived_value(get, v[cell])                    # KeyError = a renamed rule id
        assert isinstance(now, (bool, str)), (cell, what)
        assert src.startswith(bt.VAULT_NOTES)
    flipped = {(f["cell"], f["rule"]) for f in v["_flips"]}
    assert ("profit_read", "IS signal edge R2") in flipped        # R 1.0 above RND 0.0: archived fail flips
    assert all(f["use"] is False and f["status"].startswith("unexplained") for f in v["_flips"])


def _toy_cell(rule_value):
    """A cell whose one rule is `rule_value(record)` on its start-0 unit."""
    u = bt.unit("IS", bt.R2)
    return bt.Cell("toy", bt.VAULT_NOTES + "toy.md", [u],
                   lambda st: {"rules": [bt._rule("toy", rule_value(st.get(u)), rid="t")]})


def test_explain_names_the_one_fix_whose_revert_restores_the_archive(monkeypatch):
    monkeypatch.setattr(bt, "ARCHIVED", [("toy", "toy rule", "t", False, None, bt.VAULT_NOTES + "toy.md")])
    monkeypatch.setattr(bt, "FIXES", {"A": ("a", {"fa": False}), "B": ("b", {"fb": False})})
    s = FakeStore()
    u = bt.unit("IS", bt.R2)
    t = lambda n: [{"ticker": f"T{i}", "entry_date": "2025-01-01", "exit_date": "2025-01-05", "exit_reason": "TP"}
                   for i in range(n)]
    s.put(u, {"v": True, "trade_log": t(3)})
    s.put(bt._ablate(u, {"fa": False}), {"v": False, "trade_log": t(2)})     # A restores, logs differ
    s.put(bt._ablate(u, {"fb": False}), {"v": True, "trade_log": t(3)})
    cell = _toy_cell(lambda r: r["v"])
    verdict = cell.read(s)
    assert bt.flips({"toy": verdict})[0]["use"] is False
    res = bt.explain(cell, s, verdict, lambda a, b: False)
    e = res["toy:toy rule"]
    assert e["status"] == "explained" and e["fix"] == "A"
    assert e["tried"]["A"]["diff"][u.key()]["only_fixed"] == 1
    assert bt.flips({"toy": verdict}, res)[0]["use"] is True
    assert bt.flips({"toy": verdict}, res)[0]["attribution_source"] is None
    src = {"toy:toy rule": {**res["toy:toy rule"], "source": "ablation x.json"}}
    assert bt.flips({"toy": verdict}, src)[0]["attribution_source"] == "ablation x.json"
    # B also restoring makes it ambiguous; a fix already in the archive commit is not tried
    s.put(bt._ablate(u, {"fb": False}), {"v": False, "trade_log": t(1)})
    assert bt.explain(cell, s, verdict, lambda a, b: False)["toy:toy rule"]["status"].startswith("unexplained: several")
    monkeypatch.setattr(bt, "ARCHIVED", [("toy", "toy rule", "t", False, "arch", bt.VAULT_NOTES + "toy.md")])
    only_a = bt.explain(cell, s, verdict, lambda fix, arch: fix == "b")["toy:toy rule"]
    assert only_a["status"] == "explained" and set(only_a["tried"]) == {"A"}


def test_explain_needs_the_trade_logs_to_move(monkeypatch):
    monkeypatch.setattr(bt, "ARCHIVED", [("toy", "toy rule", "t", False, None, bt.VAULT_NOTES + "toy.md")])
    monkeypatch.setattr(bt, "FIXES", {"A": ("a", {"fa": False})})
    s = FakeStore()
    u = bt.unit("IS", bt.R2)
    log = [{"ticker": "T", "entry_date": "2025-01-01", "exit_date": "2025-01-05", "exit_reason": "TP"}]
    s.put(u, {"v": True, "trade_log": log})
    s.put(bt._ablate(u, {"fa": False}), {"v": False, "trade_log": log})       # outcome back, same trades
    cell = _toy_cell(lambda r: r["v"])
    e = bt.explain(cell, s, cell.read(s), lambda a, b: False)["toy:toy rule"]
    assert e["status"].startswith("unexplained: no single fix")


def test_the_etf_cell_does_not_try_its_own_penalty_as_an_attribution():
    cell = bt.build_cells()["etf_penalty"]
    fx = bt.applicable_fixes(cell, None, lambda a, b: False)
    assert "etf_penalty_row11 (6e22f5a)" not in fx and len(fx) == len(bt.FIXES) - 1


def test_fix_commits_are_in_this_branch_and_after_the_archive():
    for name, (c, _) in bt.FIXES.items():
        assert bt.git_is_ancestor(c, "HEAD"), name
        assert not bt.git_is_ancestor(c, "824150a"), name


# ── Block length (Politis & White 2004, corrected 2009) ───────────────────────

def test_pw_block_length_recovers_the_papers_ar1_optimum():
    # Patton, Politis & White (2009) Table 1: AR(1) rho 0.7, N 800 -> b_opt,CB 20.83; Table 3:
    # the estimate's mean ratio to it is 0.951. 200 draws here; the mean ratio sits in 0.8..1.1.
    rng = np.random.default_rng(7)
    ratios = []
    for _ in range(200):
        z = rng.normal(size=1000)
        x = np.zeros(1000)
        for t in range(1, 1000):
            x[t] = 0.7 * x[t - 1] + z[t]
        ratios.append(bt.pw_block_length(x[200:])["circular"] / 20.83)
    assert 0.8 < float(np.mean(ratios)) < 1.1
    white = bt.pw_block_length(rng.normal(size=1950))      # no dependence: a short block
    assert white["circular"] < 5 and white["b_max"] == 133


def test_portfolio_kelly_is_excess_mean_over_variance():
    idx = pd.bdate_range("2020-01-01", periods=2520)
    r = pd.Series(np.random.default_rng(3).normal(0.10 / 252, 0.20 / np.sqrt(252), len(idx)), index=idx)
    k = bt.portfolio_kelly(r, pd.Series(0.02 / 252, index=idx))
    assert k["kelly_rf"] == pytest.approx((k["m"] - 0.02) / k["s"] ** 2)
    assert k["r"] == pytest.approx(0.02) and abs(k["s"] - 0.20) < 0.01


def test_macro_gate_needs_sixteen_paired_starts_and_the_oos_sign():
    s = FakeStore()
    rec = lambda c: {"summary": {"calmar": c}, "engine": {"total_trades": 1}, "years": {"2020": {"calmar": c}}}
    for w in bt.WINDOWS:
        for b in (bt.R2, bt.R1):
            for st in bt.starts():
                s.put(bt.unit(w, b, st), rec(1.0))
                s.put(bt.unit(w, b, st, **bt.MACRO_OFF), rec(1.1 if (w == "OOS" or st < 16) else 0.9))
    v = bt.read_macro_gate(s)
    assert v["R2"]["IS"]["off_over_on_starts"] == 16 and v["rules"][0]["passed"] is True
    assert v["rules"][1]["passed"] is False
    s.put(bt.unit("IS", bt.R2, 15, **bt.MACRO_OFF), rec(0.9))           # 15/20: no longer robust
    assert bt.read_macro_gate(s)["rules"][0]["passed"] is False


# ── Size cell (ruled 2026-10-19) ──────────────────────────────────────────────

def test_kelly_general_uses_the_realised_loss_not_the_stop():
    log = [{"pnl_pct": 0.08}] * 55 + [{"pnl_pct": -0.05}] * 40 + [{"pnl_pct": -0.20}] * 5
    k = bt.kelly_general(log)
    a = (40 * 0.05 + 5 * 0.20) / 45
    assert k["a"] == pytest.approx(a) and k["loss_max"] == pytest.approx(0.20)
    assert k["f_star"] == pytest.approx((0.08 * 0.55 - a * 0.45) / (a * 0.08))
    assert k["gambler_f_star"] == pytest.approx(k["f_star"] * a)          # the 1/a gap, exactly


def test_book_factor_is_walk_forward_and_zero_without_edge():
    idx = pd.bdate_range("2019-01-01", periods=800)
    rng = np.random.default_rng(5)
    good = pd.Series(rng.normal(0.30 / 252, 0.05 / np.sqrt(252), len(idx)), index=idx)
    rf = pd.Series(0.0, index=idx)
    k = bt.book_exposure_factor(good, rf, 0.5, 252)
    days = [d.date().isoformat() for d in idx]
    assert all(k[d] == 0.0 for d in days[:252]) and k[days[-1]] > 0
    # day t uses returns before t only: changing day t's return leaves k(t) unchanged
    bumped = good.copy(); bumped.iloc[500] = 0.5
    assert bt.book_exposure_factor(bumped, rf, 0.5, 252)[days[500]] == k[days[500]]
    flat = pd.Series(rng.normal(0.0, 0.05 / np.sqrt(252), len(idx)), index=idx)
    assert float(np.median(list(bt.book_exposure_factor(flat, rf, 0.5, 252).values()))) == 0.0


def test_engine_size_fixed_and_exposure_factor():
    pre = synthetic_precomputed()
    days = [d.isoformat() for d in pre["trading_days"]]
    fixed = _ef(pre, size_fixed=0.05)["trade_log"]
    assert fixed and all(abs(t["amount"] / 10_000 - 0.05) < 0.03 for t in fixed[:1])
    none = _ef(pre, size_fixed=0.10, exposure_factor=dict.fromkeys(days, 0.0))
    assert none["total_trades"] == 0                                       # multiplier 0: T-bill only


def test_existing_unit_keys_unchanged_by_the_book_fields():
    assert bt.unit("IS", bt.R2).key() == bt.Unit("IS", 0, bt._frozen(bt.R2)).key()
    b = bt.book_unit("IS", 0, 0.5, 252)
    assert b.key() != b.book_ref.key() and bt.ordered([b])[0].key() == b.book_ref.key()


def test_engine_losses_counts_sl_exits_beyond_the_stop():
    rec = {"kwargs": {"stop_loss_pct": 0.05}, "trade_log": [
        {"pnl_pct": -0.172, "exit_reason": "SL"}, {"pnl_pct": -0.051, "exit_reason": "SL"},
        {"pnl_pct": -0.03, "exit_reason": "SL"}, {"pnl_pct": 0.04, "exit_reason": "TP"},
        {"pnl_pct": -0.09, "exit_reason": "TIME"}]}
    e = bt.engine_losses(rec)
    assert e["sl_n"] == 3 and e["sl_gap_over_0_5pp"] == 1 and e["sl_slip_0_to_0_5pp"] == 1 and e["sl_within_stop"] == 1
    assert e["sl_gap_over_2pp"] == 1 and e["loss_max"] == pytest.approx(0.172) and e["losses"] == 4


# ── Family, primary edge, block length, parallel runner (ruled 2026-10-19) ────

def test_holm_reproduces_harvey_liu_zhu_table_4():
    # HLZ (2014) Table 4 panel B: ten p-values (%), Holm at 5 % rejects exactly tests 8, 7, 4, 9.
    p = dict(zip(range(1, 11), [4.66, 0.85, 2.71, 0.05, 3.00, 0.84, 0.00, 0.00, 0.60, 1.28]))
    rej = bt.holm({k: v / 100 for k, v in p.items()}, 0.05)
    assert {k for k, r in rej.items() if r} == {8, 7, 4, 9}


def test_family_read_applies_holm_to_family_rules_only():
    v = {"a": {"rules": [bt._rule("x", True, rid="x", kind="family", p=0.001),
                         bt._rule("y", True, rid="y", kind="family", p=0.06),
                         bt._rule("z", True, rid="z", kind="robustness"),
                         bt._rule("e", True, rid="e", kind="primary", p=0.001)]},
         "b": {"IS": {"rules": [bt._rule("u", None, rid="u", kind="family", p=None)]}}}
    f = bt.family_read(v)
    assert f["m"] == 2 and f["members"]["a:x"]["family_test_passes"] and not f["members"]["a:y"]["holm_rejects"]
    assert f["undecided_or_no_p"] == ["b:IS.u"]


def test_family_test_passes_is_not_the_hypothesis_verdict():
    # V1a 2026-10-19: (b) rejected under Holm, (c) failed on the 2022 drawdown. The member must say
    # which other rules of the arm failed, and must not carry a field that reads as "supported".
    v = {"h": {"V1a": {"rules": [bt._rule("a", True, rid="a"),
                                 bt._rule("b", True, rid="b", kind="family", p=0.012),
                                 bt._rule("c", False, rid="c"),
                                 bt._rule("r", None, rid="r", kind="reading")]},
               "V1b": {"rules": [bt._rule("b", True, rid="b", kind="family", p=0.001),
                                 bt._rule("c", True, rid="c")]}}}
    m = bt.family_read(v)["members"]
    assert m["h:V1a.b"]["family_test_passes"] and m["h:V1a.b"]["other_rules_failed"] == ["c"]
    assert m["h:V1b.b"]["other_rules_failed"] == []
    assert not {"counts", "own_conditions"} & set(m["h:V1a.b"])


def test_bootstrap_circular_p_and_block_length_split():
    idx = pd.bdate_range("2020-01-01", periods=600)
    rng = np.random.default_rng(2)
    b = pd.Series(rng.normal(0.0004, 0.01, len(idx)), index=idx)
    a = b + 0.002                                                        # a dominates every day
    r = bt.bootstrap_two_lengths(a, b, draws=200)
    assert not r["undecided"] and r["p"] <= 1 / 201 + 1e-12 and r["fixed"]["block"] == bt.BLOCK_FIXED
    same = bt.bootstrap_two_lengths(b, b, draws=200)
    assert same["pw_abs_r"]["ci95"] == [0.0, 0.0] and same["p"] == 1.0


def test_parallel_runner_writes_what_serial_writes(runner, tmp_path):
    import json
    units = [bt.unit("IS", bt.R2, 0), bt.unit("IS", bt.R1, 2)]
    units += bt.rnd_units(units[0])[:3]
    stores = []
    for i, w in enumerate((1, 2)):
        r = bt.Runner(bt.Store(tmp_path / str(i)), "deadbeef")
        r.pre, r.market, r.inc = runner.pre, runner.market, runner.inc
        bt.run_units(r, bt.ordered(units), workers=w, log=lambda m: None)
        stores.append(r.store)
    for u in bt.ordered(units):
        assert json.dumps(stores[0].get(u), sort_keys=True, default=str) == json.dumps(stores[1].get(u), sort_keys=True, default=str)


def test_a_frozen_runner_never_builds_a_precompute(runner):
    r = bt.Runner(runner.store, "x")
    r.frozen = True
    with pytest.raises(RuntimeError, match="not precomputed"):
        r._window("OOS")


def test_run_reads_with_the_head_it_started_on(tmp_path, monkeypatch):
    import json
    heads = iter([("start1", False), ("end2", False)])
    monkeypatch.setattr(bt, "git_state", lambda: next(heads))
    monkeypatch.setattr(bt, "run_units", lambda *a, **k: None)
    monkeypatch.setattr(bt.Runner, "incumbent", lambda self: {})
    monkeypatch.setattr("backend.backtest.gap_bounds.describe", lambda **k: "")
    assert bt.main([str(tmp_path), "--cells", "regime_weights_3b", "--run", "--ruling", "ja"]) == 0
    assert json.loads((tmp_path / "verdicts" / "regime_weights_3b.json").read_text())["producer"]["commit"] == "start1"


def test_every_cell_reports_risk_capital_and_the_m4_line_per_arm(tmp_path):
    # Niclas 2026-12-20: Calmar and profit per capital-day in every test; M4 visible, the engine counts, not halts.
    idx = pd.bdate_range("2019-01-02", periods=4)
    eq = [{"date": d.date().isoformat(), "balance": b} for d, b in zip(idx, (10000, 11000, 9100, 9200))]
    rec = {"summary": {"calmar": 0.5, "max_drawdown": 0.173, "cagr": 0.1}, "equity_curve": eq,
           "trade_log": [{"amount": 1000.0, "pnl": 40.0, "days_held": 2}]}
    s = FakeStore()
    cell = bt.Cell("t", "note", [bt.unit("IS", bt.R2, 0), bt.unit("IS", bt.R2, 1), bt.unit("IS", bt.R1, 0)]
                   + bt.rnd_units(bt.unit("IS", bt.R2, 0))[:2])
    s.put(bt.unit("IS", bt.R2, 0), rec)
    s.put(bt.unit("IS", bt.R2, 1), rec)
    out = bt.risk_and_capital(cell, s)
    assert len(out) == 2                                          # two arms; RND units left out
    r2 = next(v for k, v in out.items() if '"regime_layer": true' in k)
    assert r2["starts_read"] == 2 and r2["starts_halted"] == 2 and r2["m4_threshold"] == LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX
    assert r2["by_start"][0]["m4"]["first_halt"] == idx[2].date().isoformat()
    assert r2["median"]["profit_per_capital_day_252"] == 40.0 / 2000.0 * 252
    r1 = next(v for k, v in out.items() if '"regime_layer": false' in k)
    assert (r1["units"], r1["missing"], r1["starts_read"]) == (1, 1, 0)   # not run: counted, not skipped


def _r211_store(is_diff, oos_diff, arm_drift=0.0012, base_drift=0.0002, n_days=500):
    """IS and OOS, R2 and R1, 20 starts with given Calmars; start 0 carries equity curves for the bootstrap."""
    rng = np.random.default_rng(7)
    s = FakeStore()
    noise = rng.normal(0, 0.01, n_days)
    for w in ("IS", "OOS"):
        idx = pd.bdate_range("2019-01-02" if w == "IS" else "2015-01-02", periods=n_days)
        diff = is_diff if w == "IS" else oos_diff
        for st in range(bt.N_STARTS):
            jit = 0.01 * ((st % 5) - 2)
            for b, cal, drift in ((bt.R2, 0.5 + diff + jit, arm_drift), (bt.R1, 0.5 + jit, base_drift)):
                bal = 10000 * np.cumprod(1 + drift + noise)
                eq = [{"date": d.date().isoformat(), "balance": float(x)} for d, x in zip(idx, bal)]
                s.put(bt.unit(w, b, st), {"summary": {"calmar": cal}, "equity_curve": eq})
    return s


def test_r211_evidence_needs_the_floor_the_bootstrap_and_no_oos_veto():
    """R211 a (vault, 2026-12-20): fixed before the read. A clear IS lead above the floor with a bootstrap above 0 is
    evidence; the same lead below the floor is not; an OOS sign the other way beyond its floor vetoes, unless the
    test pre-registered why OOS should go the other way; an OOS sign the other way inside its floor does not."""
    floors = {"IS": 0.2, "OOS": 0.3}
    v = bt.r211_evidence(_r211_store(0.35, 0.05), bt.R2, bt.R1, floors, draws=300)
    assert v["evidence"] and v["IS"]["above_floor"] and v["bootstrap_start0"]["passes"], v["read"]
    assert v["same_sign_IS_OOS"] and v["bootstrap_start0"]["lo95_one_sided"] > 0
    v = bt.r211_evidence(_r211_store(0.15, 0.05), bt.R2, bt.R1, floors, draws=300)
    assert not v["evidence"] and "not above the floor" in v["read"]
    v = bt.r211_evidence(_r211_store(0.35, -0.04), bt.R2, bt.R1, floors, draws=300)
    assert v["evidence"] and not v["same_sign_IS_OOS"] and not v["OOS"]["veto"]          # inside its floor
    v = bt.r211_evidence(_r211_store(0.35, -0.40), bt.R2, bt.R1, floors, draws=300)
    assert not v["evidence"] and v["OOS"]["veto"] and "beyond its floor" in v["read"]
    v = bt.r211_evidence(_r211_store(0.35, -0.40), bt.R2, bt.R1, floors, draws=300, expected_oos_opposite="crisis rule")
    assert v["evidence"] and not v["OOS"]["veto"]
    v = bt.r211_evidence(_r211_store(0.35, 0.05, arm_drift=0.0002), bt.R2, bt.R1, floors, draws=300)
    assert not v["evidence"] and not v["bootstrap_start0"]["passes"]                    # no lead in the paths


def test_r211_evidence_reads_a_subset_of_starts():
    """The members-only cell has five starts (RND_STARTS): R211 a reads the paired difference over those."""
    v = bt.r211_evidence(_r211_store(0.35, 0.05), bt.R2, bt.R1, {"IS": 0.2, "OOS": 0.3}, draws=200, starts_=[0, 4, 8])
    assert v["IS"]["n"] == 3 and v["OOS"]["n"] == 3 and v["IS"]["above_floor"]

