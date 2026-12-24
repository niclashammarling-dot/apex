"""M15 (backend/backtest/market_average_2026_12.py; vault 2026-12-24-apex-m15-is-the-rule-…): nothing, half or a whole position while SPY stands under
its average. The books here are planted (synthetic)."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import market_average_2026_12 as ma
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=700)]


def test_each_arm_buys_its_share_on_the_days_under_and_as_ever_on_the_others(monkeypatch):
    seen = {}
    monkeypatch.setattr(sa, "_SHARED", {"closed": {DAYS[1]}, "days": DAYS[:3]})
    monkeypatch.setattr(sa, "book", lambda draw, scale: seen.update({"scale": scale}) or {"days": [], "returns": [], "trades": 0, "closed_fall": 0, "book": pd.DataFrame({"invested": [0.0]})})
    for arm, share in ((ma.NONE, 0.0), (ma.HALF, 1.0), (ma.WHOLE, 2.0)):
        ma._demo_job((arm, 1))
        assert seen["scale"] == {DAYS[0]: 1.0, DAYS[1]: share, DAYS[2]: 1.0}
    way = ds.ARMS[ds.MONDAY][2]
    assert rb.by_day(way, DAYS[:3], {DAYS[1]}, {})[1][DAYS[1]] * ma.DEMO[ma.WHOLE] == 1.0                    # demo's own half, twice, is a whole one
    assert {ma.LIVE[a] for a in ma.LIVE} <= set(rb.WAYS) and ds.ARMS[ds.LIVE][2] == ma.LIVE[ma.NONE]


def test_a_book_that_is_not_the_stored_one_stops_the_run():
    rows = [{"arm": ma.HALF, "draw": 1, "returns": [0.1]}, {"arm": ma.NONE, "draw": 1, "returns": [0.2]}]
    assert ma.the_same(rows, ma.HALF, [{"arm": "x", "draw": 1, "returns": [0.1]}], "x", "w") == 1
    for there in ([{"arm": "x", "draw": 1, "returns": [0.2]}], [{"arm": "x", "draw": 2, "returns": [0.1]}]):
        with pytest.raises(RuntimeError, match="is not the stored"):
            ma.the_same(rows, ma.HALF, there, "x", "w")


def _runs(gain, seed=1):
    """Books whose days under the average (every third month) hold nothing, half and whole of a move that earns `gain` a day."""
    rng, out = np.random.default_rng(seed), []
    under = np.array([(k // 21) % 3 == 0 for k in range(len(DAYS) - 1)])
    move = rng.normal(0.0004, 0.008, len(DAYS) - 1) + np.where(under, gain, 0.0)
    for draw in (1, 2):
        own = move + rng.normal(0, 0.001, len(move))
        out += [{"arm": a, "draw": draw, "days": DAYS, "returns": np.where(under, own * s, own).tolist(), "invested": 0.5, "trades": 1, "closed_fall": 0.0} for a, s in ((ma.NONE, 0.0), (ma.HALF, 0.5), (ma.WHOLE, 1.0))]
    return {"w": out}, {DAYS[k + 1] for k in np.flatnonzero(under)}


def test_what_the_days_under_earn_decides():
    found = [{"high": DAYS[10], "low": DAYS[40], "depth": 0.2}, {"high": "2001-01-02", "low": "2001-02-01", "depth": 0.2}]
    good, bad = (ma.of_books(_runs(g)[0], found) for g in (0.002, -0.002))
    assert good["half over none"]["odds of 100 a year is better"] >= 99 and good["a year"][ma.WHOLE] > good["a year"][ma.HALF] > good["a year"][ma.NONE]
    assert bad["half over none"]["odds of 100 a year is better"] <= 1 and bad["half over none"]["deeper in the worst window"] > ma.DEEPER
    assert len(good["from high to low"]) == 1 and good["from high to low"][0]["SPY fell"] == 0.2                                   # a fall before the books began is none of theirs
    r = _runs(0.002)[0]["w"][2]
    assert good["from high to low"][0][ma.WHOLE] == pytest.approx(np.mean([np.prod(1 + np.array(x["returns"][10:40])) - 1 for x in _runs(0.002)[0]["w"] if x["arm"] == r["arm"]]))


def test_a_fall_is_followed_from_one_window_into_the_next():
    """Found at the first read 2026-12-24: the falls of 2000 and 2007, each over two windows, were left out, and they were asked for."""
    def w(days, r):
        return [{"arm": a, "draw": 1, "days": days, "returns": [r] * (len(days) - 1)} for a in ma.DEMO]
    runs = {"b": w(DAYS[10:21], -0.02), "a": w(DAYS[:11], -0.01)}
    got = ma.in_the_falls(runs, [{"high": DAYS[5], "low": DAYS[15], "depth": 0.3}])
    assert got[0][ma.NONE] == pytest.approx(0.99 ** 5 * 0.98 ** 5 - 1)


def test_trades_bought_under_it_are_held_against_those_bought_over_it():
    rng = np.random.default_rng(3)
    under = _runs(0.0)[1]
    d = pd.DataFrame([(day, rng.normal(0.004 + (0.01 if day in under else 0), 0.05)) for day in DAYS for _ in range(20)], columns=["date", "pnl"])
    got = ma.of_trades(d, under)
    assert got["odds of 100 that one under earns more"] >= 99 and got["a trade under"] > got["a trade over"] and got["under it"] == pytest.approx(len(under) / len(DAYS))


def test_the_answers_follow_the_table():
    def b(half=95, whole=95, deeper=0.0):
        return {"half over none": {"odds of 100 a year is better": half, "deeper in the worst window": deeper},
                "whole over half": {"the same at an equal swing": whole, "the same at an equal swing, after the looks": max(0, 100 - 2 * (100 - whole)), "deeper in the worst window": deeper}}
    assert ma.answers(b(), b(70, 70), b(70)) == {"the stop": "the stop has no case left: live at half too is put to him", "the half": "no rule at all in demo is put to him"}
    assert ma.answers(b(whole=94), b(), b())["the half"] == "half stands" and ma.answers(b(), b(deeper=0.03), b())["the stop"].startswith("as ruled")
    assert ma.answers(b(), b(), b(50))["the stop"].startswith("as ruled") and ma.answers(b(80), b(), b())["the stop"].startswith("as ruled")
    assert ma.answers(b(55), b(), b())["the stop"].startswith("the stop's cost was our own list's")
