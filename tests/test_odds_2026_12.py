"""The odds and the risk of a change (Niclas 2026-12-23), each on runs with a known answer."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import odds_2026_12 as od

DAYS = list(pd.bdate_range("2004-01-01", periods=1000).strftime("%Y-%m-%d"))


def _runs(lead: float, noise: float = 0.0, swing: float = 1.0) -> dict:
    out = {}
    for k, w in enumerate(("A", "B")):
        rows = []
        for draw in (1, 2):
            rng = np.random.default_rng(10 * k + draw)
            base = rng.normal(0.0004, 0.01, len(DAYS) - 1)
            rows += [{"arm": "without", "draw": draw, "days": DAYS, "returns": base},
                     {"arm": "with it", "draw": draw, "days": DAYS, "returns": base * swing + lead + rng.normal(0, noise, len(base)) if noise else base * swing + lead}]
        out[w] = rows
    return out


def test_a_change_that_leads_every_day_leads_always_and_one_that_does_nothing_never_leads():
    r = od.of_books(_runs(0.0002), "with it", "without")
    assert r["odds of 100 a year is better"] == 100 and r["windows ahead"] == 2 and r["gain a year"] == pytest.approx(0.0002 * 252, rel=0.05)
    assert r["leads after"] == {"6 months": 100, "12 months": 100, "36 months": 100} and r["lower end a year"] > 0.04
    same = od.of_books(_runs(0.0), "with it", "without")
    assert same["gain a year"] == 0.0 and same["odds of 100 a year is better"] == 0 and same["worst month against it"] == 0.0


def test_noise_without_a_lead_is_near_a_coin_and_more_swing_alone_is_no_lead():
    odds = od.of_books(_runs(0.0, noise=0.004), "with it", "without")["odds of 100 a year is better"]
    assert 5 <= odds <= 95
    twice = od.of_books(_runs(0.0, swing=2.0), "with it", "without")
    assert twice["gain a year at an equal swing"] == pytest.approx(0.0, abs=1e-9)
    assert twice["swing, with and without"][0] == pytest.approx(2 * twice["swing, with and without"][1])
    assert twice["fall, with and without"][0] > twice["fall, with and without"][1]


def test_the_draws_are_paired():
    runs = _runs(0.0)
    runs["B"] = [r for r in runs["B"] if r["arm"] == "without"]
    with pytest.raises(ValueError, match="B: no draw holds both"):
        od.of_books(runs, "with it", "without")


def test_the_odds_of_a_trade_fall_with_the_looks_taken():
    cell = {"p_better": 0.045, "mean": 0.0015, "se": 0.0009, "n": 1000}
    r = od.of_trades(cell, looked_at=2)
    assert (r["odds of 100"], r["of the looks taken together"]) == (96, 91) and r["lower end"] == pytest.approx(0.0015 - 1.645 * 0.0009)
    assert od.of_trades({**cell, "p_better": 0.6}, 3)["of the looks taken together"] == 0


def test_the_losing_side():
    r = od.tail(np.r_[np.full(60, 0.05), np.full(35, -0.04), np.full(5, -0.10)])
    assert r == {"n": 100, "losers of 100": 40, "a loser": pytest.approx((35 * -0.04 + 5 * -0.10) / 40), "worst twentieth": pytest.approx(-0.10)}
