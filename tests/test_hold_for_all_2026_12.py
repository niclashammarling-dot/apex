"""backend/backtest/hold_for_all_2026_12.py (vault 2026-12-30-apex-the-hold-after-a-report-asked-of-those-who-left-…): a company that is gone
gets its number and its reports, everybody the books hold is asked, the stored books have to come out the same, and the answers follow the
note's table."""
import json
from contextlib import contextmanager
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import engine_fast as ef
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
    return {"days": DAYS, "returns": x.tolist(), "trades": 9, "closed_fall": 0.1, "book": pd.DataFrame({"invested": [0.5]}), "log": [("d", "S", 0.02, 9), ("d", "S", -0.08, 11)], "names": [], "exits": []}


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
    assert got["the answer"] == "it goes into demo as ruled" and got["his form"] == "nothing" and got["trade by trade"] == {"asked": True}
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
        ha.the_stored(out / "again_new_IS.json", (ha.TODAY,), [])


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


# ── part 2 ────────────────────────────────────────────────────────────────────

def test_a_reports_day_is_moved_to_the_middle_of_the_quarter_and_one_past_the_last_session_goes_out():
    got = ha.moved({"A": [DAYS[0], DAYS[63], DAYS[290], "1999-01-04"]}, DAYS)
    assert got == {"A": [DAYS[31], DAYS[94]]}


def _held(arm, prices, reports, entry=0):
    """The session and the reason a trade bought at 100 on `entry` is sold under `arm`, on closes alone, with demo's exits."""
    t = {"ticker": "A", "sector": "S", "entry_date": DAYS[entry], "entry_price": 100.0, "peak_price": 100.0, "shares": 1.0, "amount": 100.0, "signal_score": 0.5, "tp": 0.06, "sl": 0.08}
    cache, told = {("A", d): p for d, p in zip(DAYS, prices)}, {"A": [DAYS[k] for k in reports]}
    with ha.as_the_form(arm, {ha.RULED: told, ha.MOVED: ha.moved(told, DAYS)}, DAYS):
        for k in range(entry + 1, len(prices)):
            got = ef._check_exits_fast([t], cache, date.fromisoformat(DAYS[k]), DAYS[k], 0.06, 0.08, 25, None, 0.04, 0.01)
            if got:
                return k, got[0]["record"]["exit_reason"]
    return None


def test_every_trade_is_held_twenty_sessions_and_the_stop_loss_still_sells():
    up = [100, 107] + [104] * 40
    assert _held(ha.TODAY, up, []) == (1, "TP") and _held(ha.EVERY, up, []) == (20, "TP") and _held(ha.EVERY, [0, 0, 100, 107] + [104] * 40, [], entry=2) == (22, "TP")
    assert _held(ha.EVERY, [100, 107, 104, 91] + [104] * 40, []) == (3, "SL")
    assert _held(ha.RULED, up, [1]) == (21, "TP")                                               # sold on the 20th session after the answer
    assert _held(ha.MOVED, up, [1]) == (1, "TP") and _held(ha.MOVED, [100] * 31 + [100, 107] + [104] * 40, [1], entry=30) == (52, "TP")


def test_a_stop_on_purchases_goes_by_the_reports_with_the_hold_in_force(monkeypatch):
    seen = []

    @contextmanager
    def not_bought(shut):
        seen.append(sorted(shut))
        yield
    monkeypatch.setattr(ha.br, "not_bought", not_bought)
    for arm in ha.br.LAST:
        assert _held(arm, [100, 107] + [104] * 40, [10]) == (1, "TP")
        with ha.as_the_form(arm, {ha.RULED: {"A": [DAYS[10]]}}, DAYS):
            pass
    assert [len(s) for s in seen] == [1, 1, 2, 2, 5, 5] and seen[0] == [("A", DAYS[9])]


def test_part_two_runs_its_five_forms_beside_part_ones_books(world, monkeypatch):
    out, *_ = world
    _run(out)
    forms = []

    @contextmanager
    def as_the_form(arm, events, days):
        forms.append(arm)
        yield
    monkeypatch.setattr(ha, "as_the_form", as_the_form)
    monkeypatch.setattr(ha.sa, "book", lambda draw, keys=None: _book({ha.MOVED: -0.001, ha.EVERY: 0.002}.get(forms[-1], 0.0), draw))
    ha.run_why(out, *[out] * 4, 1, lambda m: None)
    assert {f: forms.count(f) for f in set(forms)} == {**{a: 80 for a in ha.PART_2}, ha.TODAY: 8, ha.RULED: 8}
    got = ha.read_why(out)
    assert got["why it pays"].startswith("it is the report") and got["every trade held as long"].startswith("put to Niclas") and got["purchases before a report"].startswith("bought to the last day")
    assert set(got[f"{ha.EVERY}, less {ha.RULED}"]) == {*ha.LISTS, "the two lists together"}
    wrote = {}
    monkeypatch.setattr(ha.archive, "write", lambda path, r, why: wrote.update({path.name: r["why it pays"]}))
    assert ha.main([str(out), "--read-why"]) == 0 and wrote == {"why_it_pays.json": got["why it pays"]}


@pytest.mark.parametrize("ruled, moved, said", [(80, 99, "it is the report"), (79, 80, "what pays is to hold on"), (79, 79, "not told apart")])
def test_why_it_pays_follows_table_a(ruled, moved, said):
    assert said in ha.why_it_pays(ruled, moved)


def _pair(both, alone=60, deeper=0.0):
    return {k: {"the same at an equal swing": alone, "deeper by": deeper} for k in ha.LISTS}, {"the same at an equal swing": both}


@pytest.mark.parametrize("both, alone, deeper, looks, good", [(95, 50, 0.02, 2, True), (94, 50, 0.0, 2, False), (99, 49, 0.0, 2, False), (99, 60, 0.021, 2, False), (96, 60, 0.0, 3, False), (97, 60, 0.0, 3, True)])
def test_what_is_put_to_him_counts_the_looks(both, alone, deeper, looks, good):
    assert ha.better(*_pair(both, alone, deeper), looks) == good


@pytest.mark.parametrize("odds, said", [((97, 10, 10), "put to Niclas: a"), ((50, 40, 10), "struck as planned"), ((51, 40, 10), "asked once more")])
def test_purchases_before_a_report_follow_table_b(odds, said):
    assert said in ha.bought_when(dict(zip("abc", (_pair(o) for o in odds))))


def test_a_book_that_sold_a_kept_trade_is_not_stored(world, monkeypatch):
    """The control is read from the finished book: the fault of 2026-12-30 was in none of the pieces, only in how they lay over each other."""
    told = {ha.RULED: {"A": [DAYS[5]]}, ha.MOVED: {"A": [DAYS[40]]}}

    def early(arm, *trades):
        return ha.out_of_the_hold(arm, {"names": [("A", 1.0, 1.0)] * len(trades), "exits": [(DAYS[a], DAYS[b], why) for a, b, why in trades]}, told, DAYS)
    assert early(ha.RULED, (0, 24, "TSL")) == 1 and early(ha.RULED, (0, 25, "TSL"), (0, 7, "SL"), (0, 4, "TP"), (5, 8, "TP"), (0, 300, "TIME")) == 0
    assert early(ha.MOVED, (0, 24, "TSL")) == 0 and early(ha.MOVED, (30, 45, "TP")) == 1 and early(next(iter(ha.br.LAST)), (0, 24, "TSL")) == 1
    assert early(ha.EVERY, (0, 19, "TP"), (0, 20, "TP"), (0, 3, "SL")) == 1 and early(ha.TODAY, (0, 2, "TP")) == 0 and early(ha.HIS, (0, 6, "TP")) == 0
    out, *_ = world
    monkeypatch.setattr(ha, "out_of_the_hold", lambda arm, *a: int(arm == ha.RULED))
    with pytest.raises(RuntimeError, match="1 of 0 trades were sold out of the hold"):
        _run(out)


# ── part 3 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("a_day, said", [(0.002, "the rule stands on real prices too"), (0.0001, "asked once more of the unread quarter"), (-0.001, "put to Niclas: the books rest on a daily model")])
def test_real_prices_are_asked_with_those_that_left_too(tmp_path, monkeypatch, a_day, said):
    names = ["STAY", "GONE", "OWN"]
    close = pd.DataFrame({t: 100 * (1 + a_day) ** np.arange(len(DAYS)) for t in names}, index=DAYS)
    close.stack().rename("Close").reset_index().set_axis(["date", "ticker", "Close"], axis=1).to_parquet(tmp_path / "bars.parquet", index=False)
    (tmp_path / "s30").mkdir()
    for w in ha.wh.RUNS:
        close.pct_change().to_parquet(tmp_path / "s30" / f"moves_{w}.parquet")
    told = {t: [DAYS[k] for k in range(5, 290, 60)] for t in names}
    trades = pd.DataFrame([{"ticker": t, "date": DAYS[k], "list": ha.pr.OURS if t == "OWN" else ha.pr.INDEX, "sector": "S", "pnl": (1 + a_day) ** 5 - 1, "reason": "TP", "hold": 5} for t in names for k in range(63, 280, 60)])
    monkeypatch.setattr(ha.ar, "sessions", lambda: DAYS)
    monkeypatch.setattr(ha.ht, "spy_closes", lambda out: pd.Series(1.0, index=DAYS))
    monkeypatch.setattr(ha.ar, "ours_of", lambda reports, days: {"OWN": told["OWN"]})
    monkeypatch.setattr(ha, "events", lambda out, days: {ha.sa.INDEX: {t: told[t] for t in ("STAY", "GONE")}, ha.STAYED: {"STAY": told["STAY"]}})
    monkeypatch.setattr(ha.pr, "real_trades", lambda paths: trades)
    monkeypatch.setattr(ha.pr.wh, "DRAWS", 200)
    got = ha.real_prices(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path)
    assert got["the answer"] == said and got["the index's trades open at a report"] == {"of members of today": 4, "of those that have left": 4}
    assert got[ha.pr.INDEX]["trades"] == 8 and got[ha.pr.OURS]["trades"] == 4
    wrote = {}
    monkeypatch.setattr(ha.archive, "write", lambda path, r, why: wrote.update({path.name: r["the answer"]}))
    assert ha.main([str(tmp_path), "--real", *(x for k in ("high", "index", "reports", "paths") for x in (f"--{k}", str(tmp_path)))]) == 0 and wrote == {"real_prices.json": said}
