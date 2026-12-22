"""The test book as full as the real one (vault 2026-12-22-apex-a-test-book-as-full-as-the-real-one-preregistration.md): each
step on a case with a known answer. No engine run."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import real_book_2026_12 as rb

wh = rb.wh


def test_a_candidate_draws_the_same_number_in_every_arm(monkeypatch):
    from backend.backtest import engine_fast as ef
    names = [{"ticker": f"T{k}"} for k in range(4000)]
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **kw: list(names))
    plain = ef._get_candidates_from_cache

    def ask(chance, draw, day, weekly=False):
        with rb.turns_away(chance, draw, weekly):
            return [c["ticker"] for c in ef._get_candidates_from_cache({}, {}, {}, {}, day, 0.6, 0.0, None)]
    a = ask(0.25, 1, "2024-01-02")
    assert a == ask(0.25, 1, "2024-01-02") and 0.22 < len(a) / 4000 < 0.28
    assert set(a) < set(ask(0.50, 1, "2024-01-02"))                                # a higher chance lets the same through and more
    assert a != ask(0.25, 2, "2024-01-02") and a != ask(0.25, 1, "2024-01-03")
    assert ask(0.25, 1, "2024-01-02", weekly=True) == ask(0.25, 1, "2024-01-05", weekly=True) != ask(0.25, 1, "2024-01-08", weekly=True)
    assert ef._get_candidates_from_cache is plain


def test_the_ways_of_meeting_a_weak_market():
    days, vix = ["a", "b", "c"], {"a": 12.0, "b": 32.0, "c": 20.0}
    fear, share = rb.by_day("stop", days, {"b"}, vix)
    assert fear == {"a": 12.0, "b": 1000.0, "c": 20.0} and share is None and vix["b"] == 32.0
    assert rb.by_day("full", days, {"b"}, vix) == (vix, None)
    assert rb.by_day("half", days, {"b"}, vix)[1] == {"a": 1.0, "b": 0.5, "c": 1.0}
    assert rb.by_day("vix", days, {"b"}, vix)[1] == {"a": 1.0, "b": 0.5, "c": 0.8}
    with pytest.raises(ValueError, match="unknown way"):
        rb.by_day("closed", days, set(), vix)
    assert {way for *_, way in rb.ARMS.values()} == set(rb.WAYS)


def _trade(a, b, pnl=100.0, amount=1000.0, why="TP"):
    return {"entry_date": a, "exit_date": b, "amount": amount, "pnl": pnl, "exit_reason": why}


def test_what_is_held_and_invested_at_each_close():
    days = ["d1", "d2", "d3", "d4"]
    book = rb.held([_trade("d1", "d3"), _trade("d2", "d4", why="END_OF_BACKTEST")], days, pd.Series([10_000.0, 10_000.0, 5_000.0, 5_000.0], index=days))
    assert list(book["positions"]) == [1, 2, 1, 1]                                 # sold on d3: not held at its close; the last one to the end
    assert list(book["invested"].round(3)) == [0.1, 0.2, 0.2, 0.2]


def test_the_fall_of_closed_trades_is_l0s():
    from backend.gate.l0_portfolio import realised_drawdown
    log = [_trade("d1", "2024-01-05", 500.0), _trade("d1", "2024-01-09", -900.0), _trade("d1", "2024-01-08", -300.0), _trade("d1", "2024-02-01", 50.0),
           _trade("d1", "2024-03-01", -5000.0, why="END_OF_BACKTEST")]
    got = rb.closed_fall(log, 10_000.0)
    rows = [{"exit_price": 1.0, "exited_at": t["exit_date"], "pnl": t["pnl"]} for t in sorted(log[:4], key=lambda t: t["exit_date"])[:3]]
    assert got == pytest.approx(1200 / 10_500) == pytest.approx(realised_drawdown(rows, 10_000.0)["drawdown"])
    assert rb.closed_fall([_trade("d1", "2024-01-05", -700.0)], 10_000.0) == pytest.approx(0.07)       # the start is the first peak
    assert rb.closed_fall([], 10_000.0) == 0.0


def test_the_chance_lies_between_the_two_tried_beside_it():
    t = pd.DataFrame({"chance": [0.1, 0.1, 0.2, 0.2], "positions": [3.0, 5.0, 5.0, 7.0]})
    assert rb.chance_for(t, 5.0) == pytest.approx(0.15)
    with pytest.raises(ValueError, match="outside what was tried"):
        rb.chance_for(t, 7.0)


def test_both_books_read_the_same_bar_and_live_keeps_its_own_file():
    demo, live = rb.files()
    assert live["l3_score_threshold_min"] == demo["l3_score_threshold_min"]
    file = json.loads((wh.Path(__file__).resolve().parents[1] / "data/live_config.json").read_text())
    assert {k: v for k, v in live.items() if k != "l3_score_threshold_min"} == {k: v for k, v in file.items() if k != "l3_score_threshold_min"}


def _runs(tmp_path, gain):
    rng = np.random.default_rng(1)
    for k, w in enumerate(wh.RUNS):
        rows = []
        for name, _, draw, weekly in rb.jobs():
            x = 0.0003 + 0.008 * np.random.default_rng([k, draw]).standard_normal(600)          # the same market for every arm of a draw
            r = x + (gain if name in ("no regime layer", "size by VIX") else 0.0)
            log = [["2019-01-02", "S", 0.01 if a else 0.02, 5, bool(a)] for a in rng.integers(0, 2, 40)]
            rows.append({"arm": name, "draw": draw, "weekly": weekly, "days": [], "returns": [float(v) for v in r], "trades": 40, "closed_fall": 0.12, "positions": 5.0,
                         "invested": 0.4, "highest": 0.7, "at_limit": 0.02, "hold": 7.0, "log": log})
        (tmp_path / f"runs_{w}.json").write_text(json.dumps(rows))
    (tmp_path / "chance.json").write_text(json.dumps({"chance": 0.24}))


def test_the_read_pairs_the_arms_by_window_and_draw(tmp_path):
    _runs(tmp_path, 0.0004)
    r = rb.read(tmp_path, [0.16, 0.10])
    x = r["arms, against today"]
    assert x["no regime layer"]["ahead"]["cagr"] == 6 and x["no regime layer"]["passes"] and not x["no lock"]["passes"]
    assert x["no lock"]["cagr"]["mean"] == 0.0 and "live from Saturday" not in x
    assert r["how much to invest, against the stop"]["size by VIX"]["cagr"]["mean"] == 0.0         # the same gain on both sides
    assert not r["how much to invest, against the stop"]["half size under the average"]["passes"]
    yearly = r["demo against live"]["yearly"]["cagr"]["mean"]
    assert yearly == pytest.approx(0.0004 * 252, rel=0.25)
    p = r["demo against live"]["periods"]
    assert p["3 months"]["ahead"] == 1.0 and p["3 months"]["mean"] < p["12 months"]["mean"]
    assert r["closed trades fall past"]["today"] == {"6%": 1.0, "10%": 1.0, "16%": 0.0, "20%": 0.0}
    m = r["marked inside demo"]
    assert m["allowed_less_stopped"] == pytest.approx(-0.01) and m["right_sign_after_a_year"] == 1.0


def test_a_new_accepted_fall_is_a_new_reading_of_the_same_runs(tmp_path):
    _runs(tmp_path, 0.0)
    a, b = rb.read(tmp_path, [0.16])["arms"]["today"], rb.read(tmp_path, [0.08])["arms"]["today"]
    assert a["cagr"] == b["cagr"] and a["scale at 16%"] > b["scale at 8%"]


def test_the_second_road_keeps_one_place_a_name_and_the_waits():
    d = pd.bdate_range("2024-01-01", periods=20).strftime("%Y-%m-%d")
    rows = pd.DataFrame({"date": d, "ticker": "A", "score": 0.7, "pnl_base": 0.05, "exit_base": list(d[3:]) + [d[-1]] * 3})
    one = rb.simple_book(rows, 1.1, 1, 5)
    assert one["trades_a_year"] * 20 / 252 == pytest.approx(3)                     # in on the 1st, 11th and 23rd: three days held, a week's wait after a win
    assert one["a_year"] * 20 / 252 == pytest.approx(3 * rb.SECOND_SIZE * 0.05)
    many = pd.concat([rows.assign(ticker=t) for t in "ABCDEFGH"])
    two, eight = (round(rb.simple_book(many, 1.1, 1, k)["trades_a_year"] * 20 / 252) for k in (2, 8))
    assert 14 <= two <= 16 < eight == 24                            # two places turned over every third day; with room, three each
    assert rb.simple_book(rows, 0.0, 1, 5)["trades_a_year"] == 0
