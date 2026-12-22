"""The regime layer's alternatives, the score's parts, the package of exits and the book at 10 % (cells R, F, S and B, vault
2026-12-22-apex-improvement-and-noise-defined-five-cells-preregistration.md): each step on a case with a known answer. No engine run."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import conditions_2026_12 as co

wh = co.wh


def _leaders(days=8):
    d = pd.bdate_range("2024-01-02", periods=days).strftime("%Y-%m-%d")
    rows = [(day, s, 0.5 + 0.05 * n, 0.1 * n + 0.01 * k * (1 if n else -1), 0.1 * n, 0.2 if n == 4 else 0.0)
            for k, day in enumerate(d) for n, s in enumerate("ABCDE")]
    return pd.DataFrame(rows, columns=["date", "sector", "aggregate", "posterior", "adjusted", "allocation"])


def _rules(days=8):
    lead = _leaders(days)
    idx = sorted(lead["date"].unique())
    fund = {s: f"X{s}" for s in "ABCDE"}
    above = pd.DataFrame({"XA": True, "XB": False, "XC": True, "XD": False}, index=idx)           # E's fund does not exist yet
    look = pd.DataFrame({"XA": 0.1, "XB": 0.2, "XC": 0.3, "XD": 0.4}, index=idx)
    return co.rules(lead, above, look, fund), idx


def test_each_rule_opens_the_sectors_it_names():
    r, idx = _rules()
    day = idx[-1]

    def opened(k):
        return {s for s in "ABCDE" if r[k].loc[day, s] is True or r[k].loc[day, s] == True}
    assert opened("today's layer") == {"E"}
    assert opened("looser floor") == {"D", "E"} and opened("tighter floor") == set()
    assert opened("the three highest") == {"C", "D", "E"} and opened("the three lowest") == {"A", "B", "C"}
    assert opened("posterior, upper half") == {"D", "E"} and opened("sector score, upper half") == {"D", "E"}
    assert opened("posterior rising") == {"B", "C", "D", "E"}                                     # A's falls each day
    assert opened("fund over its own average") == {"A", "C"} and opened("fund's half year, upper half") == {"C", "D"}
    assert len(r) == 10


def test_a_rule_without_an_opinion_says_none():
    r, idx = _rules()
    assert r["fund over its own average"].loc[idx[0], "E"] is None or pd.isna(r["fund over its own average"].loc[idx[0], "E"])
    assert pd.isna(r["posterior rising"].loc[idx[0], "A"])
    e = pd.DataFrame({"date": [idx[0], idx[0]], "sector": ["A", "E"]}, index=[7, 9])
    got = co.open_on(e, r["fund over its own average"])
    assert got.loc[7] is True or got.loc[7] == True
    assert pd.isna(got.loc[9])


def test_same_day_compares_inside_the_day_only():
    e = pd.DataFrame({"date": ["d1"] * 3 + ["d2"] * 2 + ["d3"], "pnl_base": [0.03, 0.01, 0.01, 0.10, 0.08, 0.50]})
    o = pd.Series([True, False, False, True, False, True])
    d = co.same_day(e, o)
    assert dict(d.round(4)) == {"d1": 0.02, "d2": 0.02}                                           # d3 has nothing to compare with


def test_the_fifths_and_a_part_with_two_values():
    e = pd.DataFrame({"date": "2024-01-02", "p": np.arange(20.0), "pnl_base": np.where(np.arange(20) >= 16, 0.05, np.where(np.arange(20) < 4, 0.01, 9.0))})
    assert float(co.fifths(e, "p").iloc[0]) == pytest.approx(0.04)
    e["two"] = np.where(np.arange(20) < 10, 0.85, 1.0)
    e["pnl_base"] = np.where(np.arange(20) < 10, 0.02, 0.05)
    assert float(co.fifths(e, "two").iloc[0]) == pytest.approx(0.03)
    assert co.fifths(e.head(9), "p").empty                                                        # too few names for fifths


def test_planted_effects_are_found_with_the_right_sign_and_size():
    e = co.synthetic_days(0.01, 1, days=1500)
    s, o = co._daily(co.fifths(e, "part")), co.other_days(co.own_places(e, ["part"]), "part")
    assert s["mean"] == pytest.approx(0.008, abs=0.0015) and o["mean"] == pytest.approx(0.005, abs=0.0015)
    assert s["p_better"] < 0.01 and o["p_better"] < 0.01
    turned = co._daily(co.fifths(e.assign(part=1 - e["part"]), "part"))
    assert turned["p_worse"] < 0.01


def test_on_random_walks_the_registered_form_sees_what_is_not_there():
    walks = [co.random_walks(s, days=1000, names=60) for s in range(12)]
    registered, repaired = (float(np.mean([f(e, "part")["mean"] for e in walks])) for f in (co.other_days_registered, co.other_days))
    assert registered < -0.0010 and abs(repaired) < abs(registered) / 2


def test_a_names_place_is_what_was_known_that_day():
    p = pd.DataFrame({"date": pd.bdate_range("2020-01-01", periods=300).strftime("%Y-%m-%d"), "ticker": "A", "x": np.arange(300.0)})
    placed = co.own_places(p, ["x"])["x|place"]
    assert placed.iloc[:125].isna().all() and (placed.iloc[125:] == 1.0).all()                    # each day the highest so far
    later = p.assign(x=np.r_[np.arange(200.0), np.full(100, 1e6)])
    assert co.own_places(later, ["x"])["x|place"].iloc[:200].equals(placed.iloc[:200])            # what comes after changes nothing


def test_the_four_answers():
    def cell(mean, pb, pw, ups):
        return {"mean": mean, "p_better": pb, "p_worse": pw, "windows": {k: (1 if k < ups else -1) for k in range(7)}}
    got = co.judge({"a": cell(1, 0.001, 1, 7), "b": cell(1, 0.2, 0.8, 5), "c": cell(1, 0.3, 0.7, 4), "d": cell(-1, 1, 0.001, 1)})
    assert {k: r["answer"] for k, r in got.items()} == {"a": "sure", "b": "probable", "c": "not seen", "d": "worse"}


def _entries():
    rows = []
    for w, (a, _) in wh.READ.items():
        for k in range(10):
            rows.append({"date": f"{a}-07-{k + 10}", "ticker": f"{w}{k}", "pnl_base": 0.01, "reason_base": "TP"})
    e = pd.DataFrame(rows)
    for arms in co.KEYS.values():
        for n, arm in enumerate(arms):
            e[f"pnl_{arm}"], e[f"reason_{arm}"] = 0.01 - 0.001 * (n + 1), "TP"
    e["pnl_no lock"] = 0.02
    e["pnl_stop 10 %"] = np.where(e["date"].str[:4] == "2000", 0.30, 0.005)                      # good in one window only
    return e


def test_the_package_is_chosen_without_the_window_it_is_read_on():
    e = _entries()
    assert co.choose(e, "2000-2003") == {"lock": "no lock"}                                       # the stop's good window is the one left out
    assert co.choose(e, "2015-2018") == {"lock": "no lock", "stop": "stop 10 %"}
    assert co.package_cfg({"lock": "no lock", "stop": "stop 10 %"}) == {**wh.BASE, "pl": None, "sl": 0.10}


def test_the_package_keys_are_the_stored_arms():
    for arms in co.KEYS.values():
        for arm, over in arms.items():
            assert wh.ARMS[arm] == over, arm


def test_the_package_is_read_against_the_sum_of_its_parts(tmp_path):
    e = _entries().assign(entry=True, hold_base=10)
    chosen = {w: {"lock": "no lock"} for w in wh.READ}
    (tmp_path / "package_chosen.json").write_text(json.dumps(chosen))
    pk = e[["date", "ticker"]].assign(window=[t[:9] for t in e["ticker"]], pnl_package=0.025, reason_package="TP", hold_package=20)
    for w in wh.RUNS:
        (pk if w == "IS" else pk.iloc[:0]).to_parquet(tmp_path / f"package_{w}.parquet", index=False)
    r = co.read_package(e, tmp_path)
    assert r["per_trade"]["mean"] == pytest.approx(0.015) and r["sum_of_single_gains"] == pytest.approx(0.01)
    assert r["per_day_held"]["package"] == pytest.approx(0.00125) and r["per_day_held"]["base"] == pytest.approx(0.001)
    assert r["largest_single"] == "lock"


def test_the_return_at_a_ten_percent_fall():
    r = pd.Series([0.10, -0.20, 0.15, 0.10] * 5 + [0.05] * 5)
    got = co.at_fall(r)
    from backend.backtest import profit_metrics as pm
    assert pm.max_drawdown(got["scale"] * r) == pytest.approx(0.10, abs=1e-6)
    calm = co.at_fall(r * 0.1)
    assert calm["scale"] == pytest.approx(10 * got["scale"], rel=1e-6) and calm["cagr"] == pytest.approx(got["cagr"], rel=1e-6)


def test_the_market_lock_closes_the_days_l1_closes():
    d = pd.bdate_range("2024-01-02", periods=80)
    close = pd.Series(np.r_[np.linspace(100, 120, 60), np.linspace(105, 100, 20)], index=d)
    pre = {"raw_data": pd.concat({"SPY": close.to_frame("Close")}, axis=1), "trading_days": [x.date() for x in d]}
    closed = co.closed_market_days(pre)
    assert {x.strftime("%Y-%m-%d") for x in d[:50]} <= closed                                     # under fifty closes: unreadable, closed
    assert d[59].strftime("%Y-%m-%d") not in closed
    assert d[60].strftime("%Y-%m-%d") not in closed and d[61].strftime("%Y-%m-%d") in closed      # the fall is known the day after


def test_the_books_switches_change_what_they_name():
    from tests.book_cfg import demo_cfg
    cfg = demo_cfg()
    full, bare = co.book_kwargs(cfg, True, True), co.book_kwargs(cfg, False, False)
    assert {k for k in full if full[k] != bare[k]} == {"regime_layer", "profit_lock_trigger_pct", "profit_lock_trail_pct"}
    assert bare["profit_lock_trigger_pct"] is None and bare["regime_layer"] is False


def test_the_book_is_read_against_today_by_window_and_start(tmp_path):
    arms = [(g, k, m, s) for m in (True, False) for g in (True, False) for k in (True, False) for s in co.STARTS]
    for n, w in enumerate(wh.RUNS):
        rows = [{"regime": g, "lock": k, "market": m, "start": s, "cagr": 0.05 + 0.01 * (not k), "max_drawdown": 0.10 + 0.05 * (not g), "calmar": 0.5,
                 "cagr_at_10": 0.05 + (0.01 if not k and n < 4 else -0.001 if not k else 0) - 0.02 * (not g), "scale_at_10": 1.0, "trades": 10, "win_rate": 0.6}
                for g, k, m, s in arms]
        (tmp_path / f"book_{w}.json").write_text(json.dumps(rows))
    r = co.read_book(tmp_path)
    assert r["runs"] == len(arms) * 6 and len(r["arms"]) == 8
    no_lock, no_regime = r["against_today"]["regime on, lock off, market on"], r["against_today"]["regime off, lock on, market on"]
    assert no_lock["ahead_at_10"] == 4 and no_lock["may_go_to_demo"] and no_lock["cagr"]["mean"] == pytest.approx(0.01)
    assert not no_regime["may_go_to_demo"] and no_regime["max_drawdown"]["mean"] == pytest.approx(0.05)
    for w in wh.RUNS:
        rows = [{**r, "cagr": 0.07, "cagr_at_10": 0.07} for r in json.loads((tmp_path / f"book_{w}.json").read_text()) if r["lock"]]
        (tmp_path / f"book_same_day_{w}.json").write_text(json.dumps(rows))
    real = co.read_book(tmp_path, "same day")
    assert real["arms"]["regime on, lock on, market on"]["mean"]["cagr"] == pytest.approx(0.07) and real["runs"] == r["runs"]
    assert real["against_today"]["regime on, lock off, market on"]["cagr"]["mean"] == pytest.approx(-0.01)


def test_the_funds_are_chained_over_windows_fetched_at_different_levels(tmp_path):
    d = pd.bdate_range("2003-01-01", periods=400)
    level = pd.Series(np.linspace(100, 200, 400), index=d)
    empty = pd.DataFrame({"XLK": pd.Series(dtype=float)}, index=pd.DatetimeIndex([]))
    for w in wh.RUNS:
        part = {"OLD1": level.iloc[:250] * 0.5, "OLD2": level.iloc[200:]}.get(w)
        (part.to_frame("XLK") if part is not None else empty).to_parquet(tmp_path / f"funds_{w}.parquet")
    above, look = co.fund_tables(tmp_path)
    assert bool(above["XLK"].iloc[-1]) and look["XLK"].iloc[-1] == pytest.approx(level.iloc[-2] / level.iloc[-2 - co.LONG_LOOK] - 1, rel=1e-6)
    assert above["XLK"].iloc[:49].isna().all()


def test_the_parts_are_read_beside_the_trades_and_the_markets_trend_is_not_the_scores(tmp_path):
    rng = np.random.default_rng(5)
    days, names = pd.bdate_range("2019-01-02", periods=500).strftime("%Y-%m-%d"), [f"N{k}" for k in range(20)]
    grid = pd.MultiIndex.from_product([days, names], names=["date", "ticker"]).to_frame(index=False)
    n = len(grid)
    parts = grid.assign(**{p: rng.random(n) for p in co.PARTS[:4]}, **{"fund factor": np.where(rng.random(n) < 0.3, 0.85, 1.0), "last five sessions": rng.normal(size=n)})
    pnl = 0.05 * rng.standard_normal(n) + 0.03 * (parts["trend"] - 0.5)
    rows = grid.assign(sector="S", score=parts["momentum"], pnl_base=pnl, reason_base="TP", trend=True, vix=15.0)
    for w in wh.RUNS:
        (parts if w == "IS" else parts.iloc[:0]).to_parquet(tmp_path / f"parts_{w}.parquet", index=False)
    r = co.read_parts(rows, tmp_path)
    assert r["rows"] == n and r["rank_correlation"]["momentum"]["score"] == 1.0
    assert r["parts"]["trend, same day"]["mean"] == pytest.approx(0.024, abs=0.006) and r["parts"]["trend, other days"]["p_better_holm"] < 0.01
    assert r["parts"]["volume, same day"]["p_better_holm"] > 0.05
    with pytest.raises(ValueError, match="without the score's parts"):
        co.read_parts(pd.concat([rows, rows.head(1).assign(ticker="Z")]), tmp_path)


def test_the_rules_are_read_against_the_stored_trades(tmp_path, monkeypatch):
    lead = _leaders(60)
    days = sorted(lead["date"].unique())
    rows = [{"date": d, "ticker": f"{s}{k}", "sector": s, "score": 0.7, "pnl_base": 0.03 if s == "E" else 0.01, "spy_base": 0.005, "reason_base": "TP",
             "trend": True, "vix": 15.0} for d in days for s in "ABCDE" for k in range(3)]
    for w in wh.RUNS:
        (lead if w == "IS" else lead.iloc[:0]).to_parquet(tmp_path / f"leaders_{w}.parquet", index=False)
    none = pd.DataFrame({f"X{s}": np.nan for s in "ABCDE"}, index=days)
    monkeypatch.setattr(co, "fund_tables", lambda _: (none.astype(object), none))
    monkeypatch.setattr("backend.ticker_config.get_sectors", lambda: {s: {"etf": f"X{s}", "tickers": []} for s in "ABCDE"})
    monkeypatch.setattr(co, "_daily", lambda d: {"mean": float(d.mean()), "p_better": 1.0, "p_worse": 1.0, "windows": {}, "n": len(d)})
    r = co.read_rules(pd.DataFrame(rows), tmp_path)
    assert r["today's layer"]["mean"] == pytest.approx(0.02) and r["today's layer"]["lets_through"]["share"] == pytest.approx(0.2)
    assert r["today's layer"]["lets_through"]["less_spy"] == pytest.approx(0.025) and r["the three lowest"]["mean"] == pytest.approx(-0.01)


def test_the_stop_and_the_size_are_read_against_todays_with_the_same_layers(tmp_path):
    rows = [{"layers": g, "stop": k, "size": z, "start": s, "cagr": 0.04 + (0.02 if k == 0.10 else 0) - (0.01 if z == 0.10 else 0) + (0.0 if g else 0.03),
             "max_drawdown": 0.8 * z, "cagr_at_10": 0.05, "halts_a_year": 1.0 if k == 0.06 else 0.2, "halted": 0.1}
            for g in (True, False) for k in co.STOPS for z in co.SIZES for s in co.STARTS]
    for w in wh.RUNS:
        (tmp_path / f"stop_{w}.json").write_text(json.dumps(rows))
    r = co.read_stop(tmp_path)
    assert len(r) == 8 and r["today, stop 6%, size 15%"]["windows_ahead"] == 0
    new = r["today, stop 10%, size 10%"]
    assert new["windows_ahead"] == 6 and new["cagr"] == pytest.approx(0.05) and new["halts_a_year"] == pytest.approx(0.2)
    assert r["without the two layers, stop 10%, size 10%"]["cagr"] == pytest.approx(0.08)
