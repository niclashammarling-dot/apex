"""backend/backtest/hold_for_all_2026_12.py (vault 2026-12-30-apex-the-hold-after-a-report-asked-of-those-who-left-…): a company that is gone
gets its number and its reports, everybody the books hold is asked, the stored books have to come out the same, and the answers follow the
note's table."""
import json
from contextlib import contextmanager
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import hold_for_all_2026_12 as ha

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=301)]
EIGHT_K = {"form": ["8-K", "8-K", "10-Q"], "items": ["2.02,9.01", "5.02", ""], "acceptanceDateTime": ["2017-02-01T21:30:00.000Z", "2017-03-01T12:00:00.000Z", "2017-02-02T12:00:00.000Z"]}


@pytest.fixture
def lists(tmp_path, monkeypatch):
    """The new list: NEW, and two companies in turn under the symbol X. The index's books: STAY (a member today), GONE, and OWN of our list."""
    new = pd.DataFrame([("NEW", "2017-01-04"), ("NEW", "2018-01-04"), ("X", "2017-01-04"), ("X", "2017-06-30"), ("X~2", "2019-01-04"), ("X~2", "2019-06-28"), ("ABROAD", "2017-01-04")], columns=["ticker", "date"])
    held = pd.DataFrame([("ST.Y", "2017-01-04", False), ("ST.Y", "2018-01-04", False), ("GONE", "2017-01-04", False), ("GONE", "2017-12-29", False), ("OWN", "2017-01-04", True), ("OWN", "2018-01-04", True)], columns=["ticker", "date", "ours"])
    forms = [("NEW", 1, "2017-05-01"), ("X", 2, "2017-02-01"), ("X", 3, "2019-02-01"), ("X", 3, "2019-03-01"), ("STY", 4, "2017-02-01"), ("GONE", 5, "2017-02-01"), ("GONE", 5, "2017-03-01"), ("GONE", 9, "2018-06-01"),
             ("GONE", 9, "2018-06-02"), ("GONE", 9, "2018-06-03"), ("OWN", 6, "2017-02-01")]
    (tmp_path / "2017q1.zip").write_bytes(b"")
    monkeypatch.setattr(ha.ia, "table", lambda folder, s30: (new, []))
    monkeypatch.setattr(ha.wd, "everybody", lambda s30, index: (held, {}))
    monkeypatch.setattr(ha.rl.ins, "forms", lambda path: pd.DataFrame(forms, columns=["symbol", "cik", "filed"]))
    now = {"ST.Y": 4, "OWN": 6, "ZZZ": 8}
    monkeypatch.setattr(ha.qu, "numbers", lambda index: now)
    return tmp_path, now


def test_everybody_the_books_hold_gets_a_number_and_a_symbol_used_twice_is_two_companies(lists):
    out, _ = lists
    got = ha.numbers(*[out] * 5)
    assert got[ha.oa.NEW] == {"NEW": 1, "X": 2, "X~2": 3} and got[ha.sa.INDEX] == {"ST.Y": 4, "GONE": 5, "OWN": 6}          # 9 took GONE's symbol after it had left
    assert got["stayed"] == ["ST.Y"] and got["ours"] == ["OWN"] and got["of those known, right by the forms"] == 1 and got["names"] == {ha.oa.NEW: 4, ha.sa.INDEX: 3}


def test_a_way_that_misses_what_is_known_is_not_used(lists):
    out, now = lists
    now["OWN"] = 7
    with pytest.raises(RuntimeError, match="50%"):
        ha.numbers(*[out] * 5)


def _asked(out, new=None, index=None, stayed=()):
    (out / "numbers.json").write_text(json.dumps({ha.oa.NEW: new or {}, ha.sa.INDEX: index or {}, "stayed": list(stayed)}))


def test_each_company_is_asked_for_once_and_one_that_is_stored_is_not(tmp_path):
    asked, page = [], {"name": "N", "filings": {"recent": EIGHT_K, "files": []}}
    numbers = {ha.oa.NEW: {"NEW": 1, "X": 2}, ha.sa.INDEX: {"GONE": 5, "ALSO": 1}}

    def get(url):
        asked.append(url)
        return page
    assert ha.fetch(tmp_path, numbers, lambda m: None, get) == 3 and len(asked) == 3 and ha.fetch(tmp_path, numbers, lambda m: None, get) == 0
    _asked(tmp_path, numbers[ha.oa.NEW], numbers[ha.sa.INDEX], ["ALSO"])
    got = ha.events(tmp_path, DAYS)
    assert got[ha.oa.NEW] == {"NEW": ["2017-02-02"], "X": ["2017-02-02"]}                  # received after the close: the next session answers
    assert set(got[ha.sa.INDEX]) == {"GONE", "ALSO"} and set(got[ha.STAYED]) == {"ALSO"}


def test_a_company_that_is_not_fetched_stops_the_run_and_one_without_the_form_has_no_day(tmp_path):
    _asked(tmp_path, {"NEW": 1})
    (tmp_path / "filings").mkdir()
    with pytest.raises(RuntimeError, match="1 companies are not fetched"):
        ha.events(tmp_path, DAYS)
    (tmp_path / "filings" / "1.json").write_text(json.dumps({"company": "abroad", "received": []}))
    assert ha.events(tmp_path, DAYS)[ha.oa.NEW] == {}


def _book(gain=0.0, seed=1):
    x = np.random.default_rng(seed).normal(0.0004, 0.01, len(DAYS) - 1) + gain
    return {"days": DAYS, "returns": x.tolist(), "trades": 9, "closed_fall": 0.1, "book": pd.DataFrame({"invested": [0.5]}), "log": [("d", "S", 0.02, 9), ("d", "S", -0.08, 11)]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The four windows with a book each; `gain`: (list, arm) -> what it earns more a day. The stored books lie in `stored`."""
    gain, asked, on = {}, [], []
    monkeypatch.setattr(ha.ns.od.wh, "DRAWS", 200)
    monkeypatch.setattr(ha.archive, "producer", lambda why: {"commit": "c"})
    placed = pd.DataFrame({"date": ["2016-12-30", "2017-01-03"], "ticker": "A", "sector": "S", "score": 0.5, "place": [0.1, 0.2]})
    monkeypatch.setattr(ha, "events", lambda out, days: {ha.oa.NEW: {"NEW": ["a"]}, ha.sa.INDEX: {"STAY": ["b"], "GONE": ["c"]}, ha.STAYED: {"STAY": ["b"]}})
    windows = {w: k for k in ha.LISTS for w in ha.oa.WINDOWS[k]}

    def each_list(outdir, new, high, s30, index, stored):
        assert stored("OOS")                                                                    # our own list is not asked here
        for w in windows:
            if not stored(w):
                monkeypatch.setattr(ha.sa, "_SHARED", {"name": w, "window": "index_x", "days": ["2017-01-03"], "pre": {"trading_days": [date.fromisoformat(d) for d in DAYS]}})
                yield w, placed
    monkeypatch.setattr(ha.oa, "each_list", each_list)

    @contextmanager
    def held_back(events, h, days, stop=True):
        assert (h, stop, days[0]) == (20, True, DAYS[0])
        on.append(events)
        yield
        on.pop()
    monkeypatch.setattr(ha.sa, "held_back", held_back)

    def book(draw, keys=None):
        w = ha.sa._SHARED["name"]
        arm = ha.HIS if keys else ha.TODAY if not on else ha.STAYED if on[0] == {"STAY": ["b"]} else ha.RULED
        asked.append((w, arm, draw))
        return _book(gain.get((w[:3], arm), 0.0), draw)
    monkeypatch.setattr(ha.sa, "book", book)
    for w in windows:
        (tmp_path / f"again_{w}.json").write_text(json.dumps({"books": [ha.ns.as_kept(a, n, _book(0.0, n)) for a in (ha.TODAY, ha.HIS, "no stop loss, 15 sessions") for n in range(1, ha.oa.DRAWS[ha.oa.ORDER] + 1)]}))
    monkeypatch.setattr(ha, "singles", lambda *a: {"asked": True})
    (tmp_path / "numbers.json").write_text(json.dumps({**{k: {} for k in ha.LISTS}, "stayed": [], "ours": [], "names": {}, "wrong": [], "not found": [], "of those known, right by the forms": 1.0}))
    return tmp_path, gain, asked


def _run(out):
    ha.run_books(out, *[out] * 5, 1, lambda m: None)


def test_the_hold_is_run_for_everybody_and_on_the_index_for_those_who_stayed_too(world):
    out, gain, asked = world
    gain["new", ha.RULED], gain["ind", ha.RULED], gain["ind", ha.STAYED] = 0.002, 0.001, 0.0005
    _run(out)
    by = {w: {a for x, a, _ in asked if x == w} for w in {x for x, *_ in asked}}
    assert by["new_IS"] == {ha.RULED, ha.TODAY, ha.HIS} and by["index_IS"] == {ha.RULED, ha.STAYED, ha.TODAY, ha.HIS}
    assert sorted(n for w, a, n in asked if (w, a) == ("new_IS", ha.TODAY)) == [1, 2] and sum(a == ha.RULED for _, a, _ in asked) == 4 * 20
    got = ha.read(out, *[out] * 4)
    assert got["the answer"] == "it goes into demo on 2027-01-12 as ruled" and got["his form"] == "nothing" and got["trade by trade"] == {"asked": True}
    apart = got["the index, the hold on those who stayed"]
    assert apart["the hold as ruled less it"]["the same at an equal swing"] > 90 and set(got["the hold as ruled less today's form"]) == set(ha.LISTS)
    before = len(asked)
    _run(out)
    assert len(asked) == before                                                                 # a stored window is not run again


def test_books_that_are_not_the_stored_ones_stop_the_run(world):
    out, gain, _ = world
    gain["new", ha.TODAY] = 0.0001
    with pytest.raises(RuntimeError, match="not the stored books: .*as on Saturday"):
        _run(out)
    with pytest.raises(RuntimeError, match="none made again"):
        ha.the_stored(out, "new_IS", [])


@pytest.mark.parametrize("new, index, both, deeper, said", [
    (50, 50, 80, 0.02, "as ruled"), (99, 99, 79, 0.0, "as probable and no more"), (49, 99, 95, 0.0, "put to Niclas"), (99, 49, 95, 0.0, "put to Niclas"), (99, 99, 99, 0.021, "put to Niclas")])
def test_each_line_of_the_table(new, index, both, deeper, said):
    ruled = {ha.oa.NEW: {"the same at an equal swing": new, "deeper by": 0.0}, ha.sa.INDEX: {"the same at an equal swing": index, "deeper by": deeper}}
    got = ha.answer(ruled, {"the same at an equal swing": both})
    assert said in got and got.endswith("as ruled") == (said == "as ruled")


@pytest.mark.parametrize("new, both, good", [(50, 80, True), (49, 99, False), (99, 79, False)])
def test_his_form_has_a_line_of_its_own(new, both, good):
    his = {ha.oa.NEW: {"the same at an equal swing": new}, ha.sa.INDEX: {"the same at an equal swing": 60}}
    assert ("put to him" in ha.his_form(his, {"the same at an equal swing": both})) == good


def test_trade_by_trade_the_index_is_read_apart_for_those_who_left(tmp_path, monkeypatch):
    bars = pd.DataFrame({"ticker": ["STAY", "GONE"], "date": DAYS[0], "Close": 1.0})
    bars.to_parquet(tmp_path / "bars.parquet")
    d = pd.DataFrame({"ticker": ["STAY", "STAY", "GONE"], "early": 0.1})
    monkeypatch.setattr(ha, "events", lambda out, days: {ha.oa.NEW: {}, ha.sa.INDEX: {}, ha.STAYED: {"STAY": ["b"]}})
    monkeypatch.setattr(ha.ht, "spy_closes", lambda out: pd.Series(dtype=float))
    monkeypatch.setattr(ha.ia, "table", lambda folder, s30: (pd.concat([d, d]), []))
    monkeypatch.setattr(ha.ar, "around", lambda t, e, days: d)
    monkeypatch.setattr(ha.ar, "with_reactions", lambda x, *a: x)
    monkeypatch.setattr(ha.pr, "of_list", lambda x, close, days: {"trades": len(x)})
    got = ha.singles(tmp_path, {ha.oa.NEW: (tmp_path, tmp_path), ha.sa.INDEX: (tmp_path, tmp_path)})
    assert {k: v["trades"] for k, v in got.items()} == {ha.oa.NEW: 3, ha.sa.INDEX: 3, "the index's members of today": 2, "those that have left it": 1}
    assert got["those that have left it"]["names"] == 1 and got[ha.oa.NEW]["of the list's names and days"] == 0.5


def test_what_a_step_needs_is_asked_for_and_the_results_go_through_the_writer(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        ha.main([str(tmp_path), "--books", "--new", str(tmp_path)])
    wrote = []
    monkeypatch.setattr(ha.archive, "write", lambda path, r, why: wrote.append((path.name, why == ha.WHY)))
    monkeypatch.setattr(ha, "numbers", lambda *a: {**{k: {} for k in ha.LISTS}, "names": {}, "of those known, right by the forms": 1.0, "wrong": [], "not found": []})
    monkeypatch.setattr(ha, "read", lambda *a: {})
    every = [x for n in ("new", "high", "s30", "index", "forms") for x in (f"--{n}", str(tmp_path))]
    assert ha.main([str(tmp_path), "--numbers", *every]) == 0 and ha.main([str(tmp_path), "--read", *every]) == 0
    assert wrote == [("numbers.json", True), ("hold_for_all.json", True)]
