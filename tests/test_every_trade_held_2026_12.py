"""backend/backtest/every_trade_held_2026_12.py (vault 2026-12-30-apex-the-hold-after-a-report-…, part 4): a trade held 20 sessions is followed
on its real path with the stop loss alone, the new companies are asked for as the company the symbol was, the stored books have to come out the
same, and the answer follows the note's table."""
import io
import json
from contextlib import contextmanager
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import engine_fast as ef
from backend.backtest import every_trade_held_2026_12 as et
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import target_path_2026_12 as tp

REAL = tp.sessions()
D0 = REAL[10]


def _bars(closes, trade):
    """A trade's five-minute bars from the day of its purchase, flat within each session."""
    return [(trade, f"{REAL[10 + k]} {9 + (5 * b + 30) // 60:02d}:{(5 * b + 30) % 60:02d}", *[c] * 4) for k, c in enumerate(closes) for b in range(78)]


@pytest.fixture
def paths(tmp_path):
    """Four trades of each list: one that rises by a per cent a day, one that falls through the stop, one that stands still, one that ends past the time."""
    walks = [100 * 1.01 ** np.arange(27), 100 * 0.985 ** np.arange(27), np.full(27, 100.0), np.r_[np.full(23, 100.0), np.full(4, 107.0)]]
    out = {}
    for name in (et.oa.NEW, tp.INDEX):
        f = tmp_path / name.replace(" ", "")
        f.mkdir()
        pd.DataFrame({"ticker": list("ABCD"), "date": D0, "sector": "S", "list": name}).to_parquet(f / "picks.parquet", index=False)
        pd.DataFrame({"trade": range(4), "form": tp.SATURDAY, "pnl": [0.06, -0.08, 0.0, 0.0], "reason": ["TP", "SL", "TIME", "TIME"], "hold": 3}).to_parquet(f / "model.parquet", index=False)
        pd.DataFrame([r for n, w in enumerate(walks) for r in _bars(w, n)], columns=["trade", "at", "open", "high", "low", "close"]).to_parquet(f / "bars_000.parquet", index=False)
        out[name] = f
    return out


def test_on_real_prices_nothing_but_the_stop_sells_for_twenty_sessions(paths):
    got = et.on_real_prices(list(paths.values()), lambda m: None)
    r = got[et.oa.NEW]
    assert set(got) == {et.oa.NEW, tp.INDEX} and r["trades"] == 4
    up, flat = 1.01 ** 20 - 1, 0.0
    assert r["best trade"] == pytest.approx(up, abs=1e-6)
    stopped = 4 * r["a trade"] - up - flat - flat                                                    # the fourth has not risen by the 20th session
    assert -0.10 < stopped < -0.079
    books = r["beside: as the books run it"]                                                         # nothing would have sold the third and the fourth in 20 sessions: they go on as today
    assert 4 * books["a trade"] == pytest.approx(up + stopped + flat + 0.06, abs=0.011) and books["sessions held"] > r["sessions held"]
    assert r["a trade, Saturday's"] < r["a trade"] and r["beside: the daily model's trades of today's form, all drawn"] == pytest.approx(-0.005)


def test_his_form_keeps_the_falling_one_and_lets_go_after_ten_sessions(paths, monkeypatch):
    got = et.his_on_real_prices(paths[et.oa.NEW], lambda m: None)
    r = got[et.oa.NEW]
    assert r["trades"] == 4 and r["worst trade"] == pytest.approx(0.985 ** 10 - 1, abs=0.004) and -0.10 < r["worst trade, demo's form"] < -0.079
    assert 4 * r["a trade"] == pytest.approx(0.06 + 0.985 ** 10 - 1, abs=0.012) and r["a trade, Saturday's"] > r["a trade"] and r["sessions held"] < 10.1
    for odds, said in ((80, "real prices agree"), (79, "probable by the books"), (49, "was the daily model's")):
        monkeypatch.setattr(et.eg, "lead", lambda *a, odds=odds: {"odds of 100": odds})
        assert said in et.his_on_real_prices(paths[et.oa.NEW], lambda m: None)["the answer"]


def test_a_trade_nobody_would_have_sold_goes_on_as_today():
    pnl, held = np.array([[0.30, 0.06], [0.01, -0.02]]), np.array([[20, 4], [20, 25]])
    x, h = et.as_in_the_books(pnl, held, 0, 1)
    assert x.tolist() == [0.30, -0.02] and h.tolist() == [20, 25]


def test_the_new_companies_are_drawn_from_the_days_first_names_without_the_closed_sectors(tmp_path, monkeypatch):
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"w": 1}}}))
    d = pd.DataFrame({"ticker": ["A", "SHUT"] * 5, "date": [f"2020-01-{n:02d}" for n in range(1, 11)], "pnl": np.arange(10) / 100, "reason": "TP", "hold": 2})
    monkeypatch.setattr(et.ia, "table", lambda new, s30: (d, []))
    monkeypatch.setattr(et.ia, "sectors", lambda path: {"A": "Open", "SHUT": "Closed"})
    monkeypatch.setattr(et.oa, "_closed", lambda: {"Closed"})
    monkeypatch.setattr(et.tp, "first_names", lambda e, w: e)
    monkeypatch.setattr(et, "TRADES", 3)
    picks, model = et.draw(tmp_path, tmp_path)
    assert len(picks) == 3 and set(picks["ticker"]) == {"A"} and set(picks["list"]) == {et.oa.NEW}
    own = d.set_index("date")["pnl"]
    assert model["trade"].tolist() == [0, 1, 2] and [own[x] for x in picks["date"]] == model["pnl"].tolist() and set(model["form"]) == {tp.SATURDAY}


def test_a_symbol_is_asked_for_as_the_company_it_was(monkeypatch):
    asked = []

    def page(symbol, start, end, token, headers, pace, **more):
        asked.append((symbol, start[:10], more))
        return {"bars": [], "next_page_token": None}
    tp.bars_of({"ticker": "X~2", "date": D0}, REAL, {}, None, page, as_it_was=True)
    tp.bars_of({"ticker": "BRK-B", "date": D0}, REAL, {}, None, page)
    assert asked == [("X", D0, {"asof": D0}), ("BRK.B", D0, {})]
    urls = []

    @contextmanager
    def urlopen(request, timeout):
        urls.append(request.full_url)
        yield io.StringIO('{"bars": []}')
    monkeypatch.setattr(lp.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(lp.unread, "refuse", lambda *a: None)
    pace = type("P", (), {"wait": lambda self: None})()
    lp._page("X", "a", "b", None, {}, pace, asof=D0)
    lp._page("X", "a", "b", None, {}, pace)
    assert f"asof={D0}" in urls[0] and "asof" not in urls[1]


def _book(seed=1, gain=0.0):
    days = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=301)]
    x = np.random.default_rng(seed).normal(0.0004, 0.01, 300) + gain
    return {"days": days, "returns": x.tolist(), "trades": 2, "closed_fall": 0.1, "book": pd.DataFrame({"invested": [0.5]}), "log": [("d", "S", 0.02, 9), ("d", "S", -0.08, 11)]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Both lists' windows with a book each that closes one trade by the engine's exits; every trade held earns more where `gain` says so."""
    gain, on, ran = {}, [], []
    monkeypatch.setattr(et.ns.od.wh, "DRAWS", 200)
    monkeypatch.setattr(et.archive, "producer", lambda why: {"commit": "c"})
    placed = pd.DataFrame({"date": ["2016-12-30", "2017-01-03"], "ticker": "A", "sector": "S", "score": 0.5, "place": [0.1, 0.2]})

    def shared(w):
        monkeypatch.setattr(et.sa, "_SHARED", {"name": w, "days": ["2017-01-03"], "pre": {"trading_days": [date(2017, 1, 3)]}})
        return w
    monkeypatch.setattr(et.oa, "each_list", lambda *a: ((shared(w), placed) for w in et.WINDOWS[et.oa.NEW] if not a[-1](w)))
    monkeypatch.setattr(et.sa, "each_window", lambda *a: (shared(w) for w in et.WINDOWS[et.sa.OURS] if not a[-1](w)))

    @contextmanager
    def as_the_form(arm, events, days):
        assert events == {} and days == ["2017-01-03"]
        on.append(arm)
        yield
        on.pop()
    monkeypatch.setattr(et.ha, "as_the_form", as_the_form)
    monkeypatch.setattr(ef, "_check_exits_fast", lambda *a, **k: [{"record": ef.TradeRecord(ticker="GONE" if on[-1] == et.EVERY else "HERE", sector="S", entry_date="2017-01-03", exit_date="2017-02-01", entry_price=1, exit_price=2, shares=1,
                                                                                         amount=1, pnl=1, pnl_pct=1.0, outcome="WIN", exit_reason="TP", signal_score=0.5, days_held=20)}])

    def book(draw):
        ef._check_exits_fast([], {}, None, "")
        w = et.sa._SHARED["name"]
        ran.append((w, on[-1], draw))
        return _book(draw, gain.get(("new" if w.startswith("new") else "ours", on[-1]), 0.0))
    monkeypatch.setattr(et.sa, "book", book)
    for k, name in ((et.oa.NEW, "why"), (et.sa.OURS, "no_stop")):
        for w in et.WINDOWS[k]:
            (tmp_path / f"{name}_{w}.json").write_text(json.dumps({"books": [{"arm": et.TODAY, "draw": n, "returns": _book(n)["returns"]} for n in range(1, 6)]}))
    pd.DataFrame({"ticker": ["GONE", "HERE"], "date": ["2019-01-02", "2026-08-31"]}).to_parquet(tmp_path / "bars.parquet", index=False)
    return tmp_path, gain, ran


def _run(out):
    et.run_books(out, *[out] * 6, 1, lambda m: None)


def test_the_books_are_run_on_both_lists_with_their_trades_and_read_by_the_table(world):
    out, gain, ran = world
    gain["new", et.EVERY], gain["ours", et.EVERY] = 0.002, 0.001
    _run(out)
    assert len(ran) == 2 * 20 * (len(et.WINDOWS[et.oa.NEW]) + len(et.WINDOWS[et.sa.OURS]))
    _run(out)
    assert len(ran) == 2 * 20 * 8                                                                   # a stored window is not run again
    (out / "real_prices.json").write_text(json.dumps({et.oa.NEW: {"odds of 100": 95}, tp.INDEX: {"odds of 100": 55}, tp.OURS: {"odds of 100": 10}}))
    got = et.read(out, out)
    assert got["the answer"] == "put to Niclas for demo as probable" and got["the odds it goes by"]["C, books, our own list"] > 90
    hangs = got["what it hangs on, the new companies"]
    assert hangs[et.EVERY]["companies that are gone"]["trades"] == 40 and hangs[et.TODAY]["companies that are gone"]["trades"] == 0
    assert hangs[et.EVERY]["the best"] == [["GONE", "2017-01-03", "2017-02-01", 1.0, 40]] and hangs[et.EVERY]["over 50 % of a thousand"] == 1000
    assert set(got["by year"][et.oa.NEW][et.EVERY]) == {"2017", "2018"}


def test_books_that_are_not_the_stored_ones_stop_the_run(world):
    out, gain, _ = world
    gain["ours", et.TODAY] = 0.001
    with pytest.raises(RuntimeError, match="not the stored books"):
        _run(out)
    (out / "none.json").write_text(json.dumps({"books": []}))
    with pytest.raises(RuntimeError, match="none to hold them against"):
        et.the_same([{"arm": et.TODAY, "draw": 1, "returns": []}], out / "none.json")


@pytest.mark.parametrize("new, index, ours, said", [(90, 50, 50, "put to Niclas for demo"), (90, 49, 99, "a question about smaller companies"), (90, 99, 49, "a question about smaller companies"), (89, 99, 99, "the find was the model's")])
def test_the_answer_follows_the_table(new, index, ours, said):
    assert said in et.answer(new, index, ours)


def test_the_best_of_a_hundred_are_taken_away():
    assert et.without_the_best(np.r_[np.zeros(199), 5.0]) == 0.0 and et.without_the_best(np.array([0.1, 0.3])) == pytest.approx(0.1)


def test_each_step_asks_for_what_it_needs_and_writes_through_the_writer(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        et.main([str(tmp_path), "--books", "--new", str(tmp_path)])
    wrote, ran = {}, []
    monkeypatch.setattr(et.archive, "write", lambda path, r, why: wrote.update({path.name: why}))
    monkeypatch.setattr(et, "on_real_prices", lambda folders, log: ran.append(folders) or {})
    monkeypatch.setattr(et, "his_on_real_prices", lambda folder, log: ran.append(folder.name) or {})
    monkeypatch.setattr(et, "read", lambda out, new: {})
    monkeypatch.setattr(et, "run_books", lambda *a: ran.append("books"))
    monkeypatch.setattr(et.tp, "run_fetch", lambda folder, threads, log, as_it_was: ran.append((folder.name, as_it_was)))
    monkeypatch.setattr(et, "draw", lambda new, s30: (pd.DataFrame({"ticker": ["A"]}), pd.DataFrame({"trade": [0]})))
    f = [str(tmp_path)]
    assert all(et.main([*f, *a]) == 0 for a in (["--draw", "--new", "n", "--s30", "s"], ["--fetch"], ["--real", "--paths", "p"], ["--his"], ["--read", "--new", "n"],
                                                ["--books", *(x for k in ("new", "high", "s30", "index", "why", "stored") for x in (f"--{k}", "f"))]))
    assert wrote == {"real_prices.json": et.WHY, "his_form_real.json": et.ns.WHY, "every_trade_held.json": et.WHY}
    assert ran == [("real", True), [et.Path("p"), tmp_path / "real"], "real", "books"]
    assert (tmp_path / "real" / "picks.parquet").exists() and (tmp_path / "real" / "model.parquet").exists()
