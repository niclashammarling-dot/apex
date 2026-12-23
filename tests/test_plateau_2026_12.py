"""M2: whether demo's new form stands on a plateau (vault 2026-12-23-apex-m2-does-demos-new-form-stand-on-a-plateau-preregistration.md;
backend/backtest/plateau_2026_12.py): each arm moves its own number and nothing else, and each read on books whose answer is known."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import engine_fast as ef
from backend.backtest import plateau_2026_12 as p

DAYS = [d.date().isoformat() for d in pd.bdate_range("2019-01-02", periods=504)]
DEMO = {"l3_score_threshold_min": 0.6, "stop_loss_pct": 0.08, "take_profit_pct": 0.06, "profit_lock_trigger_pct": 0.04, "max_hold_days": 25, "max_position_size": 0.15,
        "l2_risk_max_positions_count": 14, "l1_eligibility_vix_max": 30, "l1_eligibility_macro_event_days": 1, "l1_eligibility_macro_pre_event_penalty": 0.05}


# ── the arms ──────────────────────────────────────────────────────────────────

def _spy(seed=1, n=300):
    days = pd.bdate_range("2019-01-02", periods=n)
    close = pd.Series(100 * np.cumprod(1 + np.random.default_rng(seed).normal(0, 0.01, n)), index=days)
    return {"raw_data": {"SPY": pd.DataFrame({"Close": close})}, "trading_days": [d.date() for d in days[10:]]}


def test_the_days_under_the_average_are_the_gates_own_at_fifty_sessions():
    pre = _spy()
    fifty = p.under_average(pre, 50)
    assert fifty == p.co.closed_market_days(pre) and 0 < len(fifty) < 290 and p.under_average(pre, 40) != fifty


def test_a_shake_moves_every_weight_by_half_of_itself_at_the_most():
    w = {"IS": {"last 5": 1.0, "volatility": -2.0}}
    a, b = p.shaken(w, 1), p.shaken(w, 2)
    assert p.shaken(w, None) is w and a == p.shaken(w, 1) and a != b
    assert all(0.5 <= x["IS"]["last 5"] <= 1.5 and -3.0 <= x["IS"]["volatility"] <= -1.0 for x in (a, b))


def test_the_last_two_sessions_before_a_report_are_blocked_and_no_other(monkeypatch):
    b = p.blocked({"RTX": [DAYS[10]], "NEW": [DAYS[0]]}, DAYS)
    assert b == {("RTX", DAYS[9]), ("RTX", DAYS[8])}
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **k: [{"ticker": "RTX"}, {"ticker": "GD"}])
    plain = ef._get_candidates_from_cache
    with p.without(b):
        assert ef._get_candidates_from_cache(1, 2, 3, 4, DAYS[9]) == [{"ticker": "GD"}] and len(ef._get_candidates_from_cache(1, 2, 3, 4, DAYS[10])) == 2
    assert ef._get_candidates_from_cache is plain


@pytest.mark.parametrize("window", ["IS", "index_IS"])
def test_each_arm_moves_its_own_number_and_nothing_else(monkeypatch, window):
    seen = {}
    monkeypatch.setattr(p.rb, "one_run", lambda pre, closed, cfg, arm, chance, draw, **k: seen.update({name: (cfg, closed, k["scale"], k["begin"], k["add"], order[-1], [c["ticker"] for c in ef._get_candidates_from_cache(1, 2, 3, 4, DAYS[1])])}) or {})
    order = []
    from contextlib import contextmanager

    @contextmanager
    def ordered(o, *a):
        order.append(o)
        yield
    monkeypatch.setattr(p.pk, "ordered_by", ordered)
    monkeypatch.setattr(p.wd, "asked", ordered)
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **k: [{"ticker": "RTX"}])
    monkeypatch.setattr(p, "_SHARED", {"pre": {}, "closed": {50: {DAYS[0]}, 40: {DAYS[1]}, 60: {DAYS[2]}}, "demo": DEMO, "window": window, "orders": {None: "fitted", 1: "one", 2: "two", "earlier": "earlier"},
                                       "blocked": {("RTX", DAYS[1])}, "start": None, "days": DAYS[:3]})
    for name in p.ARMS:
        p.book(name, 1)
    base = seen[p.TODAY]
    assert base[0]["l3_score_threshold_min"] == 0.0 and base[1] == {DAYS[0]} and base[2] is None and base[3] == 10_000.0 and base[4] == "down" and base[5] == "fitted" and base[6] == ["RTX"]
    moved = {a: ({k: v for k, v in x[0].items() if base[0][k] != v}, x[1] != base[1], x[2] is not None, x[5] != "fitted", x[6] == []) for a, x in seen.items() if a != p.TODAY}
    assert moved["stop loss 0.07"] == ({"stop_loss_pct": 0.07}, False, False, False, False) and moved["no purchase from a VIX of 35"] == ({"l1_eligibility_vix_max": 35}, False, False, False, False)
    assert moved["the average's length 40"] == ({}, True, False, False, False) and moved["the order's weights, shake 2"] == ({}, False, False, True, False) and moved[p.QUIET] == ({}, False, False, False, True)
    assert seen["size under the average 0.35"][2] == {DAYS[0]: pytest.approx(0.7), DAYS[1]: 1.0, DAYS[2]: 1.0} and all(sum([bool(m[0]), *m[1:]]) == 1 for m in moved.values()) and len(seen) == 23
    assert seen[p.EARLIER][5] == "earlier"


def test_a_run_stops_where_the_days_under_the_average_are_not_the_gates(monkeypatch, tmp_path):
    from backend.backtest import excluded_sectors_2026_12 as ex
    pre = _spy()
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [{"arm": a, "draw": n} for a, n in jobs])
    monkeypatch.setattr(p, "_SHARED", {"pre": pre, "closed": {50: p.under_average(pre, 50)}})
    p._run(tmp_path, "IS", {"commit": "a"}, [1, 2], 1, lambda m: None)
    assert len(json.loads((tmp_path / "plateau_IS.json").read_text())["books"]) == 2 * len(p.ARMS)
    monkeypatch.setattr(p, "_SHARED", {"pre": pre, "closed": {50: set()}})
    with pytest.raises(RuntimeError, match="not the gate's own"):
        p._run(tmp_path, "OOS", {}, [1], 1, lambda m: None)


def test_the_weights_must_be_made_again_and_the_earlier_books_order_is_an_arm(monkeypatch, tmp_path):
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"IS": {"last 5": 0.5}}}}))
    d = pd.DataFrame({"date": ["2020-03-02"] * 2, "ticker": ["A", "B"]})
    monkeypatch.setattr(p.dr, "table", lambda folder, unfinished=False: (d, {}))
    monkeypatch.setattr(p.dr, "chosen_scores", lambda done, t: (None, {"IS": {"last 5": 0.5}}))
    monkeypatch.setattr(p.ia, "order_place", lambda t, w: pd.Series([0.1, 0.2]))
    monkeypatch.setattr(p, "earlier_order", lambda s30: {("A", "2020-03-02"): 0.7})
    o = p.our_orders(tmp_path, tmp_path)
    assert set(o) == {None, 1, 2, "earlier"} and o[None] == {("A", "2020-03-02"): 0.5, ("B", "2020-03-02"): 1.0} and o["earlier"] == {("A", "2020-03-02"): 0.7, ("B", "2020-03-02"): 1.0}
    monkeypatch.setattr(p.dr, "chosen_scores", lambda done, t: (None, {"IS": {"last 5": 0.6}}))
    with pytest.raises(RuntimeError, match="cannot be made again"):
        p.our_orders(tmp_path, tmp_path)


def test_the_earlier_books_were_fitted_on_the_days_a_window_cut_too(monkeypatch):
    whole = pd.DataFrame({"date": ["2020-03-02"] * 2 + ["2020-12-31"] * 2, "ticker": ["A", "B"] * 2, "reason": ["TP", "SL", "TP", "END"]})
    fitted = []
    monkeypatch.setattr(p.dr, "table", lambda s30, unfinished=False: (whole if unfinished else whole.iloc[:2], {}))
    monkeypatch.setattr(p.dr, "chosen_scores", lambda done, d: (fitted.append(len(done)) or pd.Series([1.0, 2.0, 4.0, 3.0]), {}))
    assert p.earlier_order(None) == p.pk.order_scores(None) == {("A", "2020-03-02"): 0.5, ("B", "2020-03-02"): 1.0, ("A", "2020-12-31"): 1.0, ("B", "2020-12-31"): 0.5}
    assert fitted == [3, 2]                                                                       # the last day's one finished trade no longer weighs


def test_every_window_is_run_once_on_each_list(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(p.archive, "producer", lambda *a, **k: {"commit": "a"})
    monkeypatch.setattr(p, "our_orders", lambda *a: {k: {("A", "2019-03-04"): 0.5} for k in (None, 1, 2, "earlier")})
    monkeypatch.setattr(p.ar, "ours_of", lambda *a: {})
    monkeypatch.setattr(p.ar, "events_of", lambda *a: {})
    monkeypatch.setattr(p, "_prepared", lambda w, outdir: {"pre": _spy(), "closed": {}, "demo": DEMO})
    monkeypatch.setattr(p, "_run", lambda outdir, window, started, draws, workers, log: ran.append((window, len(draws), p._SHARED["orders"][None] is None, p._SHARED["start"])))
    p.run_ours(tmp_path, tmp_path, tmp_path, tmp_path, 1, print)
    assert [r[0] for r in ran] == list(p.wh.RUNS) and [r[2] for r in ran] == [True] * 5 + [False] and ran[0][1] == len(p.rb.DRAWS)
    ran.clear()
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"2015-2018": {}, "2004-2007": {}}}}))
    monkeypatch.setattr(p.wd, "everybody", lambda *a: (pd.DataFrame({"date": ["2019-02-01"]}), {}))
    monkeypatch.setattr(p.wd, "the_days_order", lambda d, w: {"d": list(w)})
    monkeypatch.setattr(p.wd, "with_the_others", lambda pre, bars, of: pre)
    monkeypatch.setattr(p.pd, "read_parquet", lambda f: None)
    monkeypatch.setattr(p.ia, "sectors", lambda f: {})
    p.run_index(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, 1, print)
    assert ran == [("index_OOS", p.ht.INDEX_DRAWS, False, "2019-02-01"), ("index_IS", p.ht.INDEX_DRAWS, False, "2019-02-01")] and p._SHARED["orders"][None] == {"d": ["2015-2018"]} and p._SHARED["orders"]["earlier"] is p._SHARED["orders"][None]


# ── the reads ─────────────────────────────────────────────────────────────────

def test_the_tables_answers():
    def r(**x):
        return {a: {"the same at an equal swing": 50, "gain a year at an equal swing": -0.01, "after the looks": 0, "odds of 100 a year is better": 50, **x.get(a.replace(" ", "_").replace(".", "_"), {})} for a in p.ARMS if a != p.TODAY}
    low, high = {"the same at an equal swing": 5}, {"after the looks": 95}
    a = p.judged(r(stop_loss_0_07=low, stop_loss_0_09=low, target_0_07=high, places_12=low), r(stop_loss_0_07=low, stop_loss_0_09=low, target_0_07=high, places_12=low))
    assert a["stop loss"] == "a peak" and a["target"] == "better at ['target 0.07']" and a["places"] == "a plateau" and a[p.SHAKEN] == "a plateau" and a[p.QUIET] == "stops nothing"
    same = {"the same at an equal swing": 0, "gain a year at an equal swing": 0.0}
    assert p.judged(r(stop_loss_0_07=same, stop_loss_0_09=same), r(stop_loss_0_07=same, stop_loss_0_09=same))["stop loss"] == "a plateau"          # a step that changes nothing
    one = p.judged(r(stop_loss_0_07=low, stop_loss_0_09=low), r())
    assert one["stop loss"] == "a plateau"                                                       # on one list alone it is the list's
    q = {p.QUIET: {"odds of 100 a year is better": 70, "the same at an equal swing": 60, "after the looks": 70}}
    assert p.judged({**r(), **q}, {**r(), **q})[p.QUIET] == "put to him"


def _book(draw=1, seed=1):
    """Two hundred small trades and one great one, in one name, sector and year."""
    rng = np.random.default_rng([seed, draw])
    pnl = [*rng.normal(5, 60, 200), 3000.0]
    trades = [[DAYS[2 * k], DAYS[2 * k + 4], f"N{k % 20:02d}", "Energy" if k % 2 else "Technology", x] for k, x in enumerate(pnl[:-1])] + [[DAYS[300], DAYS[304], "GREAT", "Defense", 3000.0]]
    by = pd.Series(0.0, index=DAYS)
    for t in trades:
        by[t[1]] += t[4]
    equity = 10_000 + by.cumsum()
    return {"arm": p.TODAY, "draw": draw, "days": DAYS, "returns": (equity / equity.shift(1).fillna(10_000) - 1).tolist()[1:], "trades made": trades, "trades": 201, "invested": 0.7}


def test_a_book_that_leans_on_one_trade_is_told():
    r = p.leans_on({"IS": [_book()]})
    b = _book()
    whole = float(np.prod(1 + np.array(b["returns"])) ** 0.5 - 1)
    assert r["all of it"] == pytest.approx(whole, abs=0.005) and r["without the best 1% of the trades"] < r["all of it"] - 0.08 and r["without the best name"] < r["all of it"] - 0.08
    assert r["without the best sector"] == pytest.approx(r["without the best name"], abs=1e-9) and r["the best name's part of the sum"] > 0.5 and r["without the worst 1% of the trades"] > r["all of it"]
    assert p.by_year({"IS": [b, _book(2)]})["2019"] < p.by_year({"IS": [b, _book(2)]})["2020"] and list(p.by_year({"IS": [b]})) == ["2019", "2020"]


def test_the_whole_is_read_and_books_of_two_commits_are_not(tmp_path, monkeypatch):
    for k, w in enumerate([*p.wh.RUNS, *(f"{p.ht.INDEX}_{x}" for x in p.wd.WINDOWS)]):
        rows = []
        for n in (1, 2):
            b = _book(n, k)
            rows += [b, *({**b, "arm": a, "returns": (np.array(b["returns"]) + (0.0004 if a == "target 0.07" else 0.0)).tolist()} for a in p.ARMS if a != p.TODAY)]
        (tmp_path / f"plateau_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": rows}))
    monkeypatch.setattr(p.archive, "producer", lambda *a, **k: {"commit": "x"})
    assert p.main([str(tmp_path), "--read"]) == 0
    r = json.loads((tmp_path / "plateau.json").read_text())
    assert r["the answers"]["target"].startswith("better") and r["the answers"]["stop loss"] == "a plateau" and r["our own list"]["steps"]["target 0.07"]["gain a year"] > 0.08
    f = tmp_path / "plateau_IS.json"
    f.write_text(f.read_text().replace('"commit": "a"', '"commit": "b"'))
    with pytest.raises(ValueError, match="more than one commit"):
        p.read(tmp_path)
    with pytest.raises(SystemExit):
        p.main([str(tmp_path), "--s30", "x"])
