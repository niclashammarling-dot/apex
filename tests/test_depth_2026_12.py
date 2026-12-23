"""S40: how far down the order the other locks push the book (vault 2026-12-23-apex-s40-how-far-down-the-order-do-the-other-locks-push-
the-book-preregistration.md; backend/backtest/depth_2026_12.py)."""
import json
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest

from backend.backtest import depth_2026_12 as p

DAYS = [d.date().isoformat() for d in pd.bdate_range("2019-01-02", periods=504)]


# ── the books ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("window", ["IS", "index_IS"])
def test_an_arm_moves_the_chance_and_nothing_else(monkeypatch, window):
    seen = []

    @contextmanager
    def named(*a):
        yield
    monkeypatch.setattr(p.wd, "asked", named)
    monkeypatch.setattr(p.pk, "ordered_by", named)
    monkeypatch.setattr(p.rb, "one_run", lambda pre, closed, cfg, arm, chance, draw, **k: seen.append((chance, json.dumps(cfg, sort_keys=True), arm, draw, k["begin"], k["add"], k["start"])) or {})
    monkeypatch.setattr(p, "_SHARED", {"pre": {}, "closed": set(), "demo": {"l3_score_threshold_min": 0.6}, "window": window, "order": {}, "start": None})
    for a in p.ARMS:
        p.book(a, 2)
    assert [s[0] for s in seen] == [0.129, 0.258, 0.5, 1.0] and len({s[1:] for s in seen}) == 1 and json.loads(seen[0][1])["l3_score_threshold_min"] == 0.0
    assert p.wd.OTHER_LOCKS == p.df.ARMS[p.df.NEW][3] == p.ARMS[p.TODAY]                                          # the reference is the other reads' own


def test_a_names_place_is_told_from_either_books_order():
    assert p.ranks({"d1": [{"ticker": "A"}, {"ticker": "B"}]}) == {("A", "d1"): 1, ("B", "d1"): 2}
    assert p.ranks({("A", "d1"): 0.5, ("B", "d1"): 1.0, ("A", "d2"): 0.3}) == {("A", "d1"): 2, ("B", "d1"): 1, ("A", "d2"): 1} and p.ranks(None) == {}


def test_what_was_bought_is_laid_beside_its_place(monkeypatch):
    monkeypatch.setattr(p, "_SHARED", {"ranks": {("A", "d1"): 1, ("B", "d1"): 9}})
    got = {"names": [("A", 1, 1), ("B", 1, 1), ("C", 1, 1)], "log": [("d1", "Energy", 0.02, 3), ("d1", "Energy", -0.01, 3), ("d1", "Energy", 0.02, 3)], "days": [], "returns": [], "trades": 3, "closed_fall": 0.1,
           "book": pd.DataFrame({"invested": [0.5]})}
    monkeypatch.setattr(p, "book", lambda arm, draw: got)
    r = p._job((p.TODAY, 1))
    assert (r["the middle place bought"], r["of the first three"], r["a trade"]) == (5.0, 0.5, pytest.approx(0.01))


def test_every_name_let_through_is_run_once_and_stands_for_each_draw(monkeypatch, tmp_path):
    from backend.backtest import excluded_sectors_2026_12 as ex
    ran = []
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: ran.extend(jobs) or [{"arm": a, "draw": n} for a, n in jobs])
    p._run(tmp_path, "IS", {"commit": "a"}, [1, 2, 3], 1, lambda m: None)
    rows = json.loads((tmp_path / "depth_IS.json").read_text())["books"]
    assert len(ran) == 10 and len(rows) == 12 and sorted(r["draw"] for r in rows if r["arm"] == p.EVERY) == [1, 2, 3]


def test_both_lists_are_run_window_by_window(monkeypatch, tmp_path):
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"2015-2018": {}, "2008-2011": {}}}}))
    ran = []
    monkeypatch.setattr(p.archive, "producer", lambda *a, **k: {"commit": "a"})
    monkeypatch.setattr(p.pl, "our_orders", lambda *a: {None: {("A", "2019-03-04"): 0.5}})
    monkeypatch.setattr(p.rb, "_prepare", lambda w, outdir: {"trading_days": [pd.Timestamp("2019-01-02").date()]})
    monkeypatch.setattr(p.rb, "files", lambda: ({}, {}))
    monkeypatch.setattr(p.co, "closed_market_days", lambda pre: set())
    monkeypatch.setattr(p, "_run", lambda outdir, window, started, draws, workers, log: ran.append((window, len(draws), p._SHARED["ranks"])))
    p.run_ours(tmp_path, tmp_path, tmp_path, 1, print)
    assert [r[0] for r in ran] == list(p.wh.RUNS) and ran[-1][2] == {("A", "2019-03-04"): 1} and ran[0][2] == {}
    ran.clear()
    monkeypatch.setattr(p.wd, "everybody", lambda *a: (pd.DataFrame({"date": ["2017-01-04"]}), {}))
    monkeypatch.setattr(p.wd, "the_days_order", lambda d, w: {"2019-01-02": [{"ticker": x} for x in w]})
    monkeypatch.setattr(p.wd, "with_the_others", lambda pre, bars, of: pre)
    monkeypatch.setattr(p.pd, "read_parquet", lambda f: None)
    monkeypatch.setattr(p.ia, "sectors", lambda f: {})
    p.run_index(tmp_path, tmp_path, tmp_path, tmp_path, 1, print)
    assert [r[:2] for r in ran] == [("index_OOS", p.ht.INDEX_DRAWS), ("index_IS", p.ht.INDEX_DRAWS)] and ran[0][2] == {("2015-2018", "2019-01-02"): 1}


# ── the reads ─────────────────────────────────────────────────────────────────

def _trades(monkeypatch, top=0.02):
    rng = np.random.default_rng(1)
    d = pd.DataFrame([(day, f"N{k:03d}") for day in DAYS for k in range(100)], columns=["date", "ticker"])
    d["worth"] = np.tile(np.arange(100, 0, -1.0), len(DAYS))                                       # N000 is always the first
    monkeypatch.setattr(p.ia, "order_place", lambda e, w: e["worth"])
    return d, d.assign(pnl=rng.normal(0, 0.02, len(d)) + np.where(d["ticker"] == "N000", top, 0.0), reason="TP")


def test_the_worth_of_the_first_place_is_seen_there_and_shared_out_further_down(monkeypatch):
    d, trades = _trades(monkeypatch)
    r = p.by_place(d, {}, pd.concat([trades, trades]), "2019-06-01")
    assert r["from"] >= "2019-06-01" and r["names a day"] == 100 and r["places 1 to 1"]["gain a trade"] == pytest.approx(0.0198, abs=0.002) and r["places 1 to 1"]["odds of 100"] >= 99
    assert r["places 1 to 5"]["gain a trade"] == pytest.approx(0.004, abs=0.001) and abs(r["places 6 to 10"]["gain a trade"]) < 0.001 and set(r["places 1 to 1"]["by year"]) == {"2019", "2020"}


def _runs(gain, seed=1):
    rows = []
    for n in range(1, 5):
        base = np.random.default_rng([seed, n]).normal(0.0004, 0.01, 504)
        rows += [{"arm": a, "draw": n, "days": DAYS, "returns": (base + (gain if a == p.EVERY else 0.0)).tolist(), "trades": 5, "invested": 0.7, "a trade": 0.004, "the middle place bought": 4.0, "of the first three": 0.4} for a in p.ARMS]
    return rows


def test_the_whole_is_read_and_the_tables_answer_given(tmp_path, monkeypatch):
    d, trades = _trades(monkeypatch)
    for w in [*p.wh.RUNS, *(f"{p.ht.INDEX}_{x}" for x in p.wd.WINDOWS)]:
        (tmp_path / f"depth_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": _runs(0.0006)}))
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {}}}))
    monkeypatch.setattr(p.dr, "table", lambda folder, unfinished=False: (trades, {}))
    monkeypatch.setattr(p.ia, "table", lambda *a: (trades, []))
    monkeypatch.setattr(p.wd, "everybody", lambda *a: (d, {}))
    monkeypatch.setattr(p.archive, "producer", lambda *a, **k: {"commit": "x"})
    common = [str(tmp_path), "--high", str(tmp_path), "--s30", str(tmp_path)]
    assert p.main([*common, "--read"]) == 0
    r = json.loads((tmp_path / "depth.json").read_text())
    assert r["the answer"].startswith("the locks have a price") and r[p.INDEX]["the books"][p.EVERY]["gain a year"] > 0.1 and r[p.OURS]["the books"][p.TODAY]["the middle place bought"] == 4.0
    e = {"the same at an equal swing": 70, "odds of 100 a year is better": 70}
    assert p.answer({p.EVERY: e}, {p.EVERY: e}).startswith("the price is written") and p.answer({p.EVERY: e}, {p.EVERY: {**e, "the same at an equal swing": 40}}) == "nothing changes"
    f = tmp_path / "depth_IS.json"
    f.write_text(f.read_text().replace('"commit": "a"', '"commit": "b"'))
    with pytest.raises(ValueError, match="more than one commit"):
        p.read(tmp_path, tmp_path, tmp_path)
    called = []
    monkeypatch.setattr(p, "run_index", lambda *a: called.append("index"))
    monkeypatch.setattr(p, "run_ours", lambda *a: called.append("ours"))
    assert p.main(common) == 0 and p.main([*common, "--index", "i"]) == 0 and called == ["ours", "index"]
