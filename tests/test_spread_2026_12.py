"""S36 (vault 2026-12-23-apex-s36-how-soon-again-and-how-many-names-preregistration.md): the arms, what they change, and which of them the
index may be asked about."""
import json

import numpy as np
import pytest

from backend.backtest import spread_2026_12 as sp

DEMO = {"l3_score_threshold_min": 0.6, sp.WAIT: 168, sp.PLACES: 14, sp.SIZE: 0.15, "stop_loss_pct": 0.08}


def test_an_arm_changes_its_own_value_and_the_bar_and_nothing_else():
    assert sp.values(sp.TODAY, sp.OWN, DEMO) == {**DEMO, "l3_score_threshold_min": 0.0}
    assert sp.values("3 days", sp.OWN, DEMO) == {**DEMO, "l3_score_threshold_min": 0.0, sp.WAIT: 72}
    assert sp.values("28 names of 7.5 %", sp.LARGE, DEMO) == {**DEMO, "l3_score_threshold_min": 0.0, sp.PLACES: 28, sp.SIZE: 0.075}
    demo, _ = sp.rb.files()
    assert (demo[sp.WAIT], demo[sp.PLACES], demo[sp.SIZE]) == (168, 14, 0.15)                 # what "as today" means


def test_the_same_money_is_out_when_every_place_is_taken():
    full = {n: 1 - (1 - v[sp.SIZE]) ** v[sp.PLACES] for n, v in {**sp.SPREADS, sp.TODAY: DEMO}.items()}
    assert all(0.87 < x < 0.90 for x in full.values()), full


def test_each_family_has_today_s_book_beside_it_and_only_the_chosen_go_on():
    assert len(sp.jobs()) == 2 * 4 * 5 and {(a, acc) for a, acc, _ in sp.jobs() if a == sp.TODAY} == {(sp.TODAY, sp.OWN), (sp.TODAY, sp.LARGE)}
    assert sorted({(acc, a) for a, acc, _ in sp.jobs({sp.LARGE: ["20 names of 10 %"]})}) == [(sp.LARGE, "20 names of 10 %"), (sp.LARGE, sp.TODAY)]


def _book(arm, account, draw, w, extra=0.0, swing=1.0):
    rng = np.random.default_rng([draw, list(sp.wh.RUNS).index(w)])
    y = rng.normal(0.0004, 0.008, 700)
    days = [str(np.datetime64("2001-01-01") + k) for k in range(700)]
    return {"arm": arm, "account": account, "draw": draw, "days": days, "returns": (swing * y + extra / 252).tolist(), "trades": 10, "closed_fall": 0.1, "positions": 5.0,
            "invested": 0.5, "trade": [[0.01, 5], [-0.02, 9]]}


@pytest.fixture
def stored(tmp_path):
    def put(**leads):
        for w in sp.wh.RUNS:
            rows = [_book(a, acc, n, w, **leads.get(a, {})) for a, acc, n in sp.jobs() if n < 3]
            (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": "c"}, "books": rows}))
        return tmp_path
    return put


def test_a_sure_wait_and_a_calmer_spread_are_let_through_and_a_mere_larger_swing_is_not(stored):
    out = sp.read(stored(**{"1 day": {"extra": 0.10}, "20 names of 10 %": {"extra": 0.02, "swing": 0.8}, "10 names of 20 %": {"swing": 1.5}}))
    assert out["let through"] == {sp.OWN: ["1 day"], sp.LARGE: ["20 names of 10 %"]} and "the index, read once" not in out
    larger = out["the roster"][sp.LARGE]["against today"]["10 names of 20 %"]
    assert larger["odds of 100 a year is better"] > 80 and larger["the same at an equal swing"] <= 100 and larger["gain a year at an equal swing"] == pytest.approx(0.0, abs=1e-9)
    one = out["the roster"][sp.OWN]["against today"]["1 day"]
    assert one["after the looks"]["odds of 100 a year is better"] == round(100 - 3 * (100 - one["odds of 100 a year is better"]))


def test_nothing_let_through_leaves_the_index_unread(stored, capsys):
    where = stored()
    assert sp.read(where)["let through"] == {}
    assert sp.main([str(where), "--confirm"]) == 1 and "the index is not read" in capsys.readouterr().out


def test_a_wait_that_falls_too_deep_is_held_back():
    r = {"odds": 99}
    x = {"after the looks": {"odds of 100 a year is better": 97, "the same at an equal swing": 97}, "the window it deepened most": {"with": 0.20, "without": 0.16}}
    empty = {"against today": {}}
    assert r and sp.let_through({sp.OWN: {"against today": {"1 day": x}}, sp.LARGE: empty}) == {}
    x["the window it deepened most"]["with"] = 0.18
    assert sp.let_through({sp.OWN: {"against today": {"1 day": x}}, sp.LARGE: empty}) == {sp.OWN: ["1 day"]}


def test_two_commits_are_not_read_as_one(tmp_path):
    for k, w in enumerate(sp.wh.RUNS):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": f"c{k > 2}"}, "books": []}))
    with pytest.raises(ValueError, match="more than one commit"):
        sp.read(tmp_path)
