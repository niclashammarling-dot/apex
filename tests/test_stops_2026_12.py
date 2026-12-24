"""M4 (backend/backtest/stops_2026_12.py; vault 2026-12-24-apex-m4-the-days-cap-…): a cap closes the days its own book has lost, and the rule after
forty trades is asked how often it halts a form that works and one that has lost its edge."""
import json
from itertools import pairwise

import numpy as np
import pandas as pd
import pytest

from backend.backtest import stops_2026_12 as st

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=400)]


def _book(share, moves):
    """A book that is wholly in the market on the days after one it bought on."""
    out = np.array([m * share[DAYS[k]] for k, m in enumerate(moves)])
    return {"days": DAYS[:len(moves) + 1], "returns": out.tolist()}


def test_a_cap_closes_the_days_its_own_book_has_lost():
    moves = [0.0] * 20
    moves[4], moves[5], moves[9] = -0.03, -0.03, -0.021
    never = _book(dict.fromkeys(DAYS, 1.0), moves)
    got, closed = st.settled(lambda share: _book(share, moves), never, 0.02)
    assert st.lost(never, 0.02) == {d: 0.0 if k in (5, 6, 10) else 1.0 for k, d in enumerate(DAYS[:21])}
    assert closed == 2 and got["returns"][4] == -0.03 and got["returns"][5] == 0.0 and got["returns"][9] == -0.021                     # out after the first loss, the second never comes
    assert st.settled(lambda share: _book(share, moves), never, 0.05) == (never, 0)


def test_what_lies_still_is_the_account_less_what_the_positions_cost():
    got = {"days": DAYS[:4], "returns": [0.0, 0.01, 0.0], "exits": [(DAYS[0], DAYS[2], "TP"), (DAYS[1], DAYS[3], "END_OF_BACKTEST")], "pnl": [100.0, 50.0],
           "log": [(DAYS[0], "S", 0.05, 2), (DAYS[1], "S", 0.02, 2)], "book": pd.DataFrame({"invested": [0.2, 0.4, 0.2, 0.2]})}
    assert st.still(got) == [0.8, 0.6, 0.8, 0.8] and st.in_order(got) == [[2, 0.05]]


def _trades(mean, sd, n, seed, sessions=2000):
    x = np.random.default_rng(seed).normal(mean, sd, n)
    return {"arm": st.NO_CAP, "draw": 1, "days": [None] * sessions, "closed": [[int(k * sessions / n), float(v)] for k, v in enumerate(x)]}


def test_a_lucky_reference_halts_a_form_that_works_and_the_tests_own_bound_does_not():
    runs = {f"w{k}": [_trades(0.005, 0.045, 1200, 10 * k + n) for n in range(5)] for k in range(4)}
    b = st.rule_b(runs, st.LIVES_NOW)
    fine, worse = b["halted"]["the form as it is"], b["halted"]["each trade earns 1.0% less"]
    assert b["a trade"] == pytest.approx(0.005, abs=0.001) and b["runs"] > 1000
    assert fine[st.AS_IT_IS]["40"] <= fine[st.AS_IT_IS]["80"] <= fine[st.AS_IT_IS]["120"] and fine[st.THREE_TIMES]["40"] == pytest.approx(0.05, abs=0.01)
    assert worse[st.BY_TESTS]["120"] > 2 * fine[st.BY_TESTS]["120"] and fine[st.THREE_TIMES]["120"] <= fine[st.BY_TESTS]["120"]
    assert set(fine) == {st.AS_IT_IS, st.BY_TESTS, st.THREE_TIMES, f"beside: {st.BY_TESTS}, the bound made of the other windows", "beside: with the bound it has today"}
    assert b["beside: the trades left to the fortieth earn what they must"]["trades"] == 11 and 0 <= b["beside: the trades left to the fortieth earn what they must"]["of all so many in a row"] < 0.2
    assert b["beside: so many in a row earn as its reference"]["of all so many in a row"] < 0.1
    assert fine["beside: with the bound it has today"]["40"] > 0.5                                         # a bound over what the form earns halts it more often than not
    assert st.answer_b({"halted": {"the form as it is": {st.AS_IT_IS: {"120": 0.21}}}}).startswith("another") and st.answer_b({"halted": {"the form as it is": {st.AS_IT_IS: {"120": 0.2}}}}).startswith("it stays")


def test_past_the_120th_trade_the_newest_120_are_read():
    fine = {"days": [None] * 2000, "closed": [[4 * k, 0.01] for k in range(400)]}
    late = {"days": [None] * 2000, "closed": [[4 * k, 0.01 if k < 34 + 140 else -0.01] for k in range(400)]}
    bound = np.zeros(120)
    r = st.on_the_newest([{**late, "days": [None] * 21}], bound)                                       # one start: good for 140 trades, bad after them
    assert r["runs"] == 1 and r["halted by"] == {"120": 0.0, "160": 0.0, "200": 0.0, "240": 1.0}                    # at 200 half of the newest 120 are good
    assert st.on_the_newest([fine], bound)["halted by"]["240"] == 0.0


def test_the_last_stop_is_counted_from_the_start_and_from_the_highest():
    up, down = [0.001] * 400, [-0.002] * 130
    b = [{"returns": up + down + [0.0] * 400}]
    r = st.last_stop(b)
    assert r["the deepest fall from the highest"] == pytest.approx(1 - 0.998 ** 130) and r["starts within three years"] == len(range(0, 931 - 756, 21))
    m = r["met, of the starts"]
    assert m["20% under the highest, within 3 years"] == 1.0 and m["20% under the start, within 3 years"] == 0.0 and m["25% under the highest, within 3 years"] == 0.0
    seldom = {"met, of the starts": {"20% under the highest, within 3 years": 0.05, "25% under the highest, within 3 years": 0.0}}
    assert st.answer_c({"a": seldom}) == "20% under the highest is recommended" and st.answer_c({"a": r}) == "25% under the highest is recommended"


def test_a_run_is_halted_from_the_first_read_it_stands_under():
    means = np.full((2, 120), 0.01)
    means[0, 60:70] = -0.01                                                                            # under for a while, between two of the three reads
    bound = np.zeros(120)
    assert st.halted(means, bound, 0.0, list(range(40, 121))) == {"40": 0.0, "80": 0.5, "120": 0.5} and st.halted(means, bound, 0.0, st.READS) == {"40": 0.0, "80": 0.0, "120": 0.0}
    assert st.halted(means, np.array([[0.02], [0.0]]), 0.0, [40]) == {"40": 0.5, "80": 0.5, "120": 0.5}


def test_only_starts_with_a_reference_and_the_whole_run_after_it_are_asked():
    r = _trades(0, 1, 200, 1, 400)
    s = st.starts(r["closed"], 400, 120)
    assert s[0] == 0 and max(s) + 34 + 120 <= 200 and all(b - a in (10, 11) for a, b in pairwise(s))
    assert st.starts(r["closed"][:100], 400, 120) == []


def test_the_read_tells_each_cap_and_the_answer(tmp_path, monkeypatch):
    rng = np.random.default_rng(3)
    days = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=1500)]

    def rows(gain):
        base = rng.normal(0.0005, 0.01, 1499)
        t = _trades(0.005, 0.045, 1000, 5, 1500)["closed"]
        return [{"arm": a, "draw": n, "days": days, "returns": (base + (gain if a == st.capped(0.02) else 0.0)).tolist(), "closed": t, "days closed": 30 * (a != st.NO_CAP)} for a in (st.NO_CAP, *(st.capped(c) for c in st.CAPS)) for n in (1, 2)]
    for name, windows in (("demo", st.sa.WINDOWS[st.sa.OURS]), ("live", tuple(st.wh.RUNS))):
        for w in windows:
            (tmp_path / f"{name}_{w}.json").write_text(json.dumps({"producer": {"commit": "c"}, "books": rows(0.0002)}))
    r = st.read(tmp_path)
    live = r["A, the cap on a day's loss"][st.LIVES]
    assert r["run at commit"] == "c" and live[st.capped(0.02)]["odds of 100 a year is better"] == 100 and live[st.capped(0.05)]["gain a year"] == 0
    assert live["its own days"]["one in a hundred"] == pytest.approx(-0.0228, abs=0.002) and live["its own days"]["days in ten years"]["5%"] == 0
    assert live[st.capped(0.02)]["days closed in ten years"] == pytest.approx(30 / 1499 * 2520) and r["A, the answer"].startswith(("5 % stays", "put to him"))
    assert set(r["B, the rule after forty trades"][st.LIVES]["the bound by the tests at"]) == {str(n) for n in range(40, 121, 10)} and "C, the last stop" not in r
    long = [{"arm": a, "draw": 1, "returns": [0.0005] * 900} for a in (st.fa.halting(st.fa.FIVE, 0.16), "never halted")]
    monkeypatch.setattr(st.sa, "stored_books", lambda d, name, w: ({x: long for x in w}, "c"))
    c = st.read_c(tmp_path)
    assert c["the answer"] == "20% under the highest is recommended" and len(c) == 4 and c[f"{st.LIVES}, {st.sa.OURS}"]["books"] == 6
    monkeypatch.setattr(st, "read", lambda outdir, falls: {})
    monkeypatch.setattr(st.archive, "write", lambda path, r, why: None)
    assert st.main([str(tmp_path), "--read"]) == 0
    with pytest.raises(SystemExit):
        st.main([str(tmp_path)])


def test_the_books_are_run_without_a_cap_and_with_three_and_the_index_with_none(tmp_path, monkeypatch):
    asked = []

    def one(name):
        def run(draw, scale=None):
            asked.append((name, draw, scale is None))
            share = scale or dict.fromkeys(DAYS, 1.0)
            b = _book(share, [0.0, -0.03, 0.0, -0.06, 0.0])
            return {**b, "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5] * 6}), "exits": [(DAYS[0], DAYS[3], "TP")], "pnl": [1.0], "log": [(DAYS[0], "S", 0.01, 3)]}
        return run
    monkeypatch.setattr(st.sa, "book", one("demo"))
    monkeypatch.setattr(st.fa, "lives_book", one("live"))
    monkeypatch.setattr(st.archive, "producer", lambda why: {"commit": "c"})
    monkeypatch.setattr(st.rb, "files", lambda: ({}, {}))
    monkeypatch.setattr(st.rb, "_prepare", lambda w, o: {"trading_days": []})
    monkeypatch.setattr(st.co, "closed_market_days", lambda pre: set())
    monkeypatch.setattr(st.sa, "as_m2s", lambda rows, plateau, w: sum(r["arm"] == st.sa.TODAY for r in rows))

    def windows(outdir, high, s30, index, stored):
        for w in ("OLD1", "index_IS"):
            if not stored(w):
                st.sa._SHARED.clear()
                st.sa._SHARED.update(window=w)
                yield w
    monkeypatch.setattr(st.sa, "each_window", windows)
    st.run_all(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, 1, lambda m: None)
    ours, index = (json.loads((tmp_path / f"demo_{w}.json").read_text())["books"] for w in ("OLD1", "index_IS"))
    assert {r["arm"] for r in ours} == {st.NO_CAP, *(st.capped(c) for c in st.CAPS)} and {r["arm"] for r in index} == {st.NO_CAP} and len(index) == 10
    assert len(ours[0]["still"]) == 6 and ours[0]["closed"] == [[3, 0.01]] and [r["days closed"] for r in ours[:4]] == [0, 2, 2, 1]
    assert len(list(tmp_path.glob("live_*.json"))) == len(st.wh.RUNS)
    n = len(asked)
    st.run_all(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, 1, lambda m: None)
    assert len(asked) == n                                                                             # what is stored is not run again
