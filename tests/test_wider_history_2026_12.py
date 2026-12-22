"""The wider-history cells (vault 2026-12-22-apex-test-power-and-wider-history-preregistration.md): the parts a wrong answer
would come from, each against a case with a known answer. No engine run and no download."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import wider_history_2026_12 as wh


def _rows(n=6, **kw):
    d = pd.date_range("2024-01-02", periods=n, freq="B").strftime("%Y-%m-%d")
    return pd.DataFrame({"date": d, "ticker": "A", "sector": "S", "pnl_base": 0.01, "exit_base": d, "reason_base": "TP", **kw})


def test_the_read_windows_cover_the_runs_without_overlap():
    years = [y for a, b in wh.READ.values() for y in range(int(a), int(b) + 1)]
    assert years == list(range(2000, 2027))
    ends = [v for w in ("OLD1", "OLD2", "OLD3", "OLD4", "OOS", "IS") for v in wh.RUNS[w]]
    assert ends == sorted(ends)                                     # the runs follow each other: no session read twice


def test_each_arm_changes_the_base_and_only_what_it_names():
    for arm, over in wh.ARMS.items():
        got = wh.exits(over)
        assert {k for k in got if got[k] != wh.BASE[k]} == set(over), arm
    assert set(wh.FAVOURED) < set(wh.ARMS)


def test_the_base_is_demos_file():
    import json
    cfg = json.loads((wh.Path(__file__).resolve().parents[1] / "data/demo_config.json").read_text())
    assert (cfg["take_profit_pct"], cfg["max_hold_days"]) == (wh.BASE["tp"], wh.BASE["tdays"])
    assert [cfg["profit_lock_trigger_pct"], cfg["profit_lock_trail_pct"]] == wh.BASE["pl"]


def test_one_position_a_name_and_the_waits():
    d = pd.date_range("2024-01-01", periods=30).strftime("%Y-%m-%d")
    ex = (pd.date_range("2024-01-01", periods=30) + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
    df = pd.DataFrame({"date": d, "ticker": "A", "pnl_base": 0.05, "exit_base": ex}, index=range(100, 130))
    assert list(df["date"][wh.one_at_a_time(df)]) == ["2024-01-01", "2024-01-11", "2024-01-21"]       # 3 held, 7 waited
    df["pnl_base"] = -0.05
    assert list(df["date"][wh.one_at_a_time(df)])[:3] == ["2024-01-01", "2024-01-05", "2024-01-09"]    # 3 held, 1 waited


def test_a_planted_effect_is_found_and_nothing_is_called_without_one():
    found = wh.read_exits(wh.synthetic(0.002, 3), "entry")
    assert found["stop 5 %"]["verdict"] == "better" and found["stop 5 %"]["mean"] == pytest.approx(0.002, abs=0.0006)
    worse = wh.read_exits(wh.synthetic(-0.002, 3), "entry")
    assert worse["stop 5 %"]["verdict"] == "worse"
    assert {r["verdict"] for r in wh.read_exits(wh.synthetic(0.0, 4), "entry").values()} == {"undecided"}


def test_an_arm_the_roster_favours_is_a_direction_only(monkeypatch):
    monkeypatch.setattr(wh, "FAVOURED", ("stop 5 %",))
    assert "direction" in wh.read_exits(wh.synthetic(0.002, 3), "entry")["stop 5 %"]["verdict"]


def test_a_verdict_needs_the_sign_in_five_windows():
    assert wh.verdict(0.001, 1.0, [1, 1, 1, 1, 1, -1, -1]) == "better"
    assert wh.verdict(0.001, 1.0, [1, 1, 1, 1, -1, -1, -1]) == "undecided"
    assert wh.verdict(1.0, 0.001, [-1] * 5 + [1, 1]) == "worse"


def test_holm_is_the_stepwise_form():
    assert wh.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})


def test_split_reads_kept_less_stopped():
    rng = np.random.default_rng(0)
    months = np.repeat([f"{y}-{m:02d}" for y in range(2010, 2020) for m in range(1, 13)], 40)
    kept = rng.random(len(months)) < 0.5
    x = 0.05 * rng.standard_normal(len(months)) + np.where(kept, 0.01, 0.0)
    r = wh.split_ci(x, kept, months)
    assert r["mean"] == pytest.approx(0.01, abs=0.004) and r["ci95"][0] > 0
    assert r["kept"]["n"] + r["stopped"]["n"] == len(x)
    assert abs(wh.split_ci(0.05 * rng.standard_normal(len(months)), kept, months)["mean"]) < 0.004


def test_shrinking_pulls_noise_together_and_leaves_a_real_spread():
    rng = np.random.default_rng(1)
    noise = 0.01 * rng.standard_normal(40)
    est, spread = wh.shrink(noise, np.full(40, 0.01))
    assert spread < 0.005 and est.std() < 0.5 * noise.std()
    real = np.linspace(-0.05, 0.05, 40)
    est, spread = wh.shrink(real, np.full(40, 0.002))
    assert spread > 0.02 and np.allclose(est, real, atol=0.002)


def _baskets(level: dict, common=0.0, own=0.01, months=120, a_month=6, seed=3):
    """Baskets of trades over ten years: a level each, a shock every month that all share, and noise of their own."""
    rng = np.random.default_rng(seed)
    m = pd.date_range("2010-01-05", periods=months, freq="MS").strftime("%Y-%m-15")
    shock = rng.normal(0, common, months)
    return pd.concat([pd.DataFrame({"date": np.repeat(m, a_month), "ticker": f"{s}1", "sector": s, "reason_base": "TP", "spy_base": 0.0,
                                    "pnl_base": v + np.repeat(shock, a_month) + rng.normal(0, own, months * a_month)})
                      for s, v in level.items()], ignore_index=True)


def test_the_joint_spread_is_not_hidden_by_months_all_baskets_share():
    names = [f"S{k:02d}" for k in range(20)]
    apart = _baskets({s: 0.002 * (-1) ** k for k, s in enumerate(names)}, common=0.05)
    r = wh.joint_spread(apart, draws=500)
    assert r["true_spread"] == pytest.approx(0.002, abs=0.0005) and r["p_no_spread"] < 0.01
    assert wh.read_baskets(apart)["true_spread"] == 0.0             # the fault it repairs: the shared months read as noise between them
    alike = wh.joint_spread(_baskets(dict.fromkeys(names, 0.002), common=0.05), draws=500)
    assert alike["true_spread"] < 0.0005 and alike["p_no_spread"] > 0.05
    assert min(v["p_holm"] for v in alike["off_mean"].values()) > 0.05


def test_what_a_candidate_adds_is_read_against_the_open_sectors_alone():
    s = _baskets({"Open1": 0.0, "Open2": 0.0, "Twin": 0.0}, common=0.02, own=0.001)
    alone = _baskets({"Alone": 0.01}, common=0.02, own=0.001, seed=9)
    g = _baskets({"Group": 0.0}, common=0.02, own=0.001, seed=11)
    r = wh.beside_open(pd.concat([s, alone], ignore_index=True), g, ["Alone", "Twin"])
    c = r["candidates"]
    assert set(c) == {"Alone", "Twin", "Group"}
    assert c["Twin"]["corr_with_open"] > 0.95 and abs(c["Alone"]["corr_with_open"]) < 0.3
    assert c["Twin"]["trades_a_year"] == 72 and c["Alone"]["excess"] == pytest.approx(0.01, abs=0.005)
    b = r["books"]
    assert b["open + Alone"]["sd"] < b["open"]["sd"] and b["open + Twin"]["sd"] == pytest.approx(b["open"]["sd"], rel=0.05)
    assert "open + Alone + Twin" in b and b["open"]["months"] == 120


def test_persistence_sees_an_order_that_holds_and_none_in_noise():
    rng = np.random.default_rng(2)
    cols = list(wh.READ)
    base = np.linspace(-1, 1, 15)
    held = pd.DataFrame({c: base + 0.2 * rng.standard_normal(15) for c in cols})
    r = wh.persistence(held)
    assert r["mean_rank_corr"] > 0.8 and r["p"] < 0.01
    noise = wh.persistence(pd.DataFrame({c: rng.standard_normal(15) for c in cols}))
    assert noise["p"] > 0.05


def test_groups_come_from_the_stored_tables_whole_and_in_parts():
    groups = {f"g{i}": {"tickers": [f"T{i}_{k}" for k in range(20)], "etf": "XLK"} for i in range(10)}
    parts = wh.chunks(groups)
    assert [g for p in parts for g in p] == list(groups)
    assert max(sum(len(c["tickers"]) for c in p.values()) for p in parts) <= wh.CHUNK_NAMES


def test_the_roster_and_the_caches_are_put_back():
    from backend import ticker_config as tc
    from backend.backtest import engine_fast as ef
    before, where = tc.get_sectors, ef._SIGNAL_CACHE_DIR
    with pytest.raises(RuntimeError), wh.roster({"g": {"tickers": [], "etf": "XLK"}}), wh.caches_in(wh.Path("/tmp")):
        assert tc.get_sectors() == {"g": {"tickers": [], "etf": "XLK"}} and str(ef._SIGNAL_CACHE_DIR) == "/tmp"
        raise RuntimeError
    assert tc.get_sectors is before and ef._SIGNAL_CACHE_DIR == where


def test_a_read_without_every_run_is_refused(tmp_path):
    _rows().to_parquet(tmp_path / "rows_IS.parquet")
    with pytest.raises(FileNotFoundError, match="rows_OLD1"):
        wh.load(tmp_path)


def _peaks(tmp_path, gain):
    n = 1200
    days = [f"{y}-{m:02d}-15" for y in range(2001, 2026) for m in (1, 4, 7, 10)] * 12
    base = np.where(np.arange(n) % 3 == 0, -0.08, 0.03)
    row = {"date": days, "ticker": "A", "sector": "S", "entry": True, "entry_regime": np.arange(n) % 2 == 0}
    for m in wh.PEAKS:
        row.update({f"base|{m}": base, f"base|{m}|reason": "TSL", f"no lock|{m}": base + gain[m], f"no lock|{m}|reason": "TP"})
    df = pd.DataFrame(row)
    for w in wh.RUNS:
        df.iloc[0:0 if w != "IS" else None].to_parquet(tmp_path / f"peaks_{w}.parquet", index=False)


def test_the_lock_is_read_under_each_peak_model_by_itself(tmp_path):
    _peaks(tmp_path, {"close": 0.001, "polled": 0.002, "high": -0.003})
    r = wh.read_peaks(tmp_path)
    assert [round(r[f"entry|{m}"]["mean"], 6) for m in wh.PEAKS] == [0.001, 0.002, -0.003]
    assert r["entry_regime|close"]["n"] == 600 and len(r["entry|close"]["windows"]) == 7


def test_the_whole_book_is_compared_start_by_start(tmp_path):
    import json
    rows = [{"arm": a, "start": s, "calmar": c + s / 10, "cagr": .1, "max_drawdown": .15, "trades": 5, "win_rate": .6}
            for a, c in (("no lock", 1.0), ("base", 0.95)) for s in range(3)]
    for w in ("IS", "OOS"):
        (tmp_path / f"book_{w}.json").write_text(json.dumps(rows))
    c = wh.read_book(tmp_path)["IS"]["calmar"]
    assert c["higher_in"] == 3 and c["no_lock"] - c["base"] == pytest.approx(0.05)
