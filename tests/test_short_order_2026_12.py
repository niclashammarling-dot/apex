"""S39, part 2: the short sellers in the day's order (vault 2026-12-23-apex-s39-the-short-sellers-in-years-not-asked-and-in-the-days-
order-preregistration.md § Part 2; backend/backtest/short_order_2026_12.py)."""
import json
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest

from backend.backtest import short_order_2026_12 as o

DAYS = [d.date().isoformat() for d in pd.bdate_range("2019-01-02", periods=504)]


def _day(monkeypatch, shares):
    d = pd.DataFrame({"date": "2020-03-02", "ticker": [f"N{k}" for k in range(len(shares))], "sector": "Energy"})
    monkeypatch.setattr(o.ia, "order_place", lambda t, w: pd.Series(np.arange(len(t), dtype=float)))             # N0 last by the order as it is
    share = pd.DataFrame({"date": "2020-03-02", "name": d["ticker"], "share": shares}).dropna()
    return {a: x.set_index("ticker")["place"] for a, x in o.orders(d, {}, share).items()}


# ── the orders ────────────────────────────────────────────────────────────────

def test_the_least_sold_short_stands_first_and_both_weigh_the_same(monkeypatch):
    p = _day(monkeypatch, [0.1, 0.2, 0.3, 0.4, 0.5])
    assert p[o.TODAY].tolist() == [0.2, 0.4, 0.6, 0.8, 1.0] and p[o.ALONE].tolist() == [1.0, 0.8, 0.6, 0.4, 0.2]
    assert p[o.BOTH].nunique() == 1                                                                              # one order the other's reverse: nothing between them
    q = _day(monkeypatch, [0.5, 0.4, 0.3, 0.2, 0.1])
    assert q[o.BOTH].tolist() == q[o.TODAY].tolist() == q[o.ALONE].tolist()
    assert p[o.PASSED].isna().tolist() == [False, False, False, False, True] and q[o.PASSED].isna().tolist() == [True, False, False, False, False]


def test_a_name_without_a_share_stands_in_the_middle_and_is_never_passed_over(monkeypatch):
    p = _day(monkeypatch, [np.nan, 0.2, 0.3, 0.4, 0.9])
    assert not np.isnan(p[o.PASSED]["N0"]) and np.isnan(p[o.PASSED]["N4"]) and p[o.ALONE]["N1"] == 1.0 and p[o.ALONE]["N4"] < p[o.ALONE]["N0"] < p[o.ALONE]["N2"]


def test_each_list_gets_its_order_in_its_books_own_form():
    d = pd.DataFrame({"date": ["d1", "d1", "d1"], "ticker": ["A", "B", "C"], "sector": "Energy", "place": [0.5, np.nan, 1.0]})
    assert o.places(d) == ({("A", "d1"): 0.5, ("C", "d1"): 1.0}, {("B", "d1")})
    assert [(x["ticker"], x["signal_score"]) for x in o.lists(d)["d1"]] == [("C", 1.0), ("A", 0.5)]


# ── the books ─────────────────────────────────────────────────────────────────

def test_a_book_differs_in_its_order_alone(monkeypatch):
    seen, used = [], []

    @contextmanager
    def named(kind, x):
        used.append((kind, x))
        yield
    monkeypatch.setattr(o.wd, "asked", lambda x: named("asked", x))
    monkeypatch.setattr(o.pk, "ordered_by", lambda x, cfg: named("ordered", x))
    monkeypatch.setattr(o.pl, "without", lambda x: named("without", x))
    monkeypatch.setattr(o.rb, "one_run", lambda pre, closed, cfg, arm, chance, draw, **k: seen.append((cfg, arm, chance, draw, k)) or {})
    demo = {"l3_score_threshold_min": 0.6}
    for name in (o.OURS, o.INDEX):
        monkeypatch.setattr(o, "_SHARED", {"pre": {}, "closed": set(), "list": name, "demo": demo, "start": "2019-01-02", "orders": {a: (a, "passed") if name == o.OURS else a for a in o.ARMS}})
        for a in o.ARMS:
            o.book(a, 3)
    assert used == [x for a in o.ARMS for x in (("ordered", a), ("without", "passed"))] + [("asked", a) for a in o.ARMS]
    assert all(s[0]["l3_score_threshold_min"] == 0.0 and s[3] == 3 and s[4]["add"] == "down" and s[4]["begin"] == 10_000.0 for s in seen) and len({json.dumps(s[4]["start"]) for s in seen}) == 1


def test_both_lists_are_run_once_with_every_arm(monkeypatch, tmp_path):
    from backend.backtest import excluded_sectors_2026_12 as ex
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {}}}))
    d = pd.DataFrame({"date": ["2018-12-31", "2019-01-02"], "ticker": ["A", "A"], "sector": "Energy"})
    got = []
    monkeypatch.setattr(o.archive, "producer", lambda *a, **k: {"commit": "a"})
    monkeypatch.setattr(o.rb, "files", lambda: ({}, {}))
    monkeypatch.setattr(o.s5, "shares", lambda *a: None)
    monkeypatch.setattr(o.rb, "_prepare", lambda w, outdir: {"trading_days": [pd.Timestamp("2019-01-02").date()]})
    monkeypatch.setattr(o.dr, "table", lambda folder, unfinished: (d, {}))
    monkeypatch.setattr(o.wd, "everybody", lambda *a: (d, {}))
    monkeypatch.setattr(o.wd, "with_the_others", lambda pre, bars, of: pre)
    monkeypatch.setattr(o.pd, "read_parquet", lambda f: None)
    monkeypatch.setattr(o.ia, "sectors", lambda f: {})
    monkeypatch.setattr(o.co, "closed_market_days", lambda pre: set())
    monkeypatch.setattr(o, "orders", lambda t, w, s: got.append(t["date"].tolist()) or {a: pd.DataFrame({"date": ["d"], "ticker": ["A"], "sector": ["E"], "place": [1.0]}) for a in o.ARMS})
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [{"arm": a, "draw": n} for a, n in jobs])
    o.run_all(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, 1, lambda m: None)
    o.run_all(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, 1, lambda m: None)
    assert got == [["2019-01-02"], ["2019-01-02"]] and all(len(json.loads((tmp_path / f"short_order_{k}.json").read_text())["books"]) == 4 * o.DRAWS for k in ("ours", "index"))


# ── the read ──────────────────────────────────────────────────────────────────

def _books(gain, seed=1):
    rows = []
    for n in range(1, 5):
        base = np.random.default_rng([seed, n]).normal(0.0004, 0.01, 504)
        rows += [{"arm": a, "draw": n, "days": DAYS, "returns": (base + (gain if a == o.BOTH else 0.0)).tolist()[1:], "trades": 5} for a in o.ARMS]
    return rows


def test_the_tables_answer_needs_both_lists_and_a_fall_that_holds():
    good, none = o.of_list(_books(0.0006)), o.of_list(_books(0.0))
    assert good[o.BOTH]["gain a year"] > 0.1 and good[o.BOTH]["by year"]["2020"] > 0.05 and good[o.BOTH]["after the looks"] >= 90
    assert o.answer(good, good) == f"put to him, if part 1 is not under 60: {o.BOTH}" and o.answer(none, good) == o.answer(good, none) == "the order stays"
    assert o.answer({**good, o.BOTH: {**good[o.BOTH], "deeper by": 0.03}}, good) == "the order stays"


def test_the_first_names_of_each_order_are_laid_beside_the_day_and_the_order_as_it_is(monkeypatch, tmp_path):
    rng = np.random.default_rng(3)
    e = pd.DataFrame([(d, f"N{k:02d}") for d in DAYS for k in range(60)], columns=["date", "ticker"])
    e["worth"] = rng.uniform(0, 1, len(e))
    trades = e.assign(pnl=rng.normal(0, 0.02, len(e)) + 0.02 * e["worth"], reason="TP")
    found = {a: e[["date", "ticker"]].assign(sector="Energy", place=e["worth"] if a == o.BOTH else rng.uniform(0, 1, len(e))) for a in o.ARMS}
    r = o.first_names(found, pd.concat([trades, trades]))["the first 15"]                          # a name in both tables counts once
    assert r[o.BOTH]["over the order as it is"]["gain a trade"] == pytest.approx(0.0075, abs=0.002) and r[o.BOTH]["over all the day's names"]["odds of 100"] >= 99
    assert abs(r[o.ALONE]["over the order as it is"]["gain a trade"]) < 0.002 and "over the order as it is" not in r[o.TODAY]
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {}}}))
    monkeypatch.setattr(o.s5, "shares", lambda *a: None)
    monkeypatch.setattr(o.dr, "table", lambda folder, unfinished=False: (trades, {}))
    monkeypatch.setattr(o.ia, "table", lambda *a: (trades, []))
    monkeypatch.setattr(o.wd, "everybody", lambda *a: (trades, {}))
    monkeypatch.setattr(o, "orders", lambda d, w, s: found)
    monkeypatch.setattr(o.archive, "producer", lambda *a, **k: {"commit": "x"})
    assert o.main([str(tmp_path), "--first", "--sales", "s", "--high", str(tmp_path), "--s30", str(tmp_path), "--index", "i"]) == 0
    assert set(json.loads((tmp_path / "first_names.json").read_text())) == {"producer", o.OURS, o.INDEX}


def test_the_whole_is_read_beside_m2s_own_books(tmp_path, monkeypatch):
    for k in ("ours", "index"):
        (tmp_path / f"short_order_{k}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": _books(0.0006)}))
    today = [{**b, "arm": o.pl.TODAY} for b in _books(0.0006) if b["arm"] == o.TODAY]
    (tmp_path / "plateau_IS.json").write_text(json.dumps({"books": today[:2]}))
    (tmp_path / "plateau_index_IS.json").write_text(json.dumps({"books": [today[0], {**today[1], "returns": [0.0]}]}))
    monkeypatch.setattr(o.archive, "producer", lambda *a, **k: {"commit": "x"})
    assert o.main([str(tmp_path), "--read", "--plateau", str(tmp_path)]) == 0
    r = json.loads((tmp_path / "short_order.json").read_text())
    assert r["draws whose reference is M2's own"] == {o.OURS: 2, o.INDEX: 1} and r["the answer"].endswith(o.BOTH)
    f = tmp_path / "short_order_index.json"
    f.write_text(f.read_text().replace('"commit": "a"', '"commit": "b"'))
    with pytest.raises(ValueError, match="different commits"):
        o.read(tmp_path, None)
    with pytest.raises(SystemExit):
        o.main([str(tmp_path)])
