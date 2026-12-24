"""S52 (backend/backtest/cash_and_shares_2026_12.py; vault 2026-12-24-apex-s52-…): the two looks that held twice, on other companies, as a book of their
own and in demo's list."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import cash_and_shares_2026_12 as cs

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=800)]
PAGE = """<table><tr><th>Symbol</th><th>Security</th><th>GICS Sector</th><th>GICS Sub-Industry</th><th>SEC filings</th></tr>
<tr><td><a>AAA</a></td><td>Alpha Tools</td><td>Industrials</td><td>Machinery</td><td><a href="https://www.sec.gov/cgi-bin/browse-edgar?CIK=11&amp;x">reports</a></td></tr>
<tr><td><a>BBB</a></td><td>Beta &amp; Sons Company</td><td>Industrials</td><td>Machinery</td><td><a href="https://www.sec.gov/cgi-bin/browse-edgar?CIK=BBB&amp;x">reports</a></td></tr>
<tr><td><a>CCC</a></td><td>Gamma Group</td><td>Industrials</td><td>Machinery</td><td><a href="https://www.sec.gov/cgi-bin/browse-edgar?CIK=CCC&amp;x">reports</a></td></tr></table>"""


def test_a_number_is_the_pages_own_or_shown_by_the_companys_own_symbols_and_never_guessed():
    asked = []

    def get(url):
        if url == cs.FRAME:
            return {"data": [{"cik": 21, "entityName": "BETA AND SONS, INC."}, {"cik": 22, "entityName": "Beta Oil Corp"}, {"cik": 31, "entityName": "GAMMA GROUP LTD"}, {"cik": 32, "entityName": "Delta"}]}
        asked.append(int(url.split("CIK")[1][:10]))
        return {"tickers": {21: ["BBB", "BBB-A"], 22: ["BBO"], 31: ["GAM"]}[asked[-1]]}
    assert cs.numbers(PAGE, get, 0) == {"AAA": 11, "BBB": 21} and asked == [21, 31]                  # Gamma's symbol is another: left out
    assert cs.words("Beta & Sons Company") == ["beta", "sons"] and cs.candidates("Nobody", {1: ["beta"]}) == []


def test_the_figures_are_fetched_once_with_both_sets(tmp_path):
    seen = []
    for _ in range(2):
        cs.fetch(tmp_path, {"A": 1, "B": 2}, lambda url: seen.append(url) or {}, 0, lambda m: None)
    assert len(seen) == 2 and set(json.loads((tmp_path / "A.json").read_text())) == {"old", "new"}


def _world(effect, names=60, seed=1):
    """Names whose look tells their daily rise by `effect`."""
    rng = np.random.default_rng(seed)
    good = rng.random(names)
    moves = rng.normal(0.0004, 0.01, (800, 1)) + rng.normal(0, 0.005, (800, names)) + effect * (good - 0.5)             # most of a day is everybody's
    close = pd.DataFrame(100 * np.cumprod(1 + moves, axis=0), index=pd.Index(DAYS, name="date"), columns=[f"N{n:02d}" for n in range(names)])
    look = pd.DataFrame([(d, f"N{n:02d}", good[n]) for d in DAYS[60:] for n in range(names)], columns=["date", "ticker", cs.BOTH])
    return look, close


def test_a_book_of_the_look_is_bought_anew_each_quarter_and_pays_for_what_it_moves():
    look, close = _world(0.0, 10)
    close.iloc[:, :] = 100.0
    r = cs.a_book(look, close, 0.2)
    firsts = [d for d in cs.first_days(DAYS) if d >= DAYS[60]]
    assert len(r) == len(DAYS) - DAYS.index(firsts[0]) - 1 and r.sum() == pytest.approx(-cs.COST) and r.ne(0).sum() == 1                  # the same two names every quarter: bought once
    turned = look.assign(**{cs.BOTH: np.where(look["date"] >= firsts[3], 1 - look[cs.BOTH], look[cs.BOTH])})
    assert cs.a_book(turned, close, 0.2).sum() == pytest.approx(-3 * cs.COST)                         # then all of it sold and two others bought


def test_a_planted_lead_is_found_and_none_is_not():
    good, none = (cs.as_books(*_world(e)) for e in (0.0012, 0.0))
    assert good["the same at an equal swing"] == 100 and good["a year"][0] > good["a year"][1] and none["the same at an equal swing"] < 95 and set(good["by year"]) == {"2017", "2018", "2019", "2020"}


def test_the_third_that_stood_lowest_on_the_quarters_first_session_is_out_for_the_quarter():
    look, _ = _world(0.0, 9)
    names = pd.concat([look[["date", "ticker"]], pd.DataFrame({"date": DAYS[60:], "ticker": "X"})])                          # X has no figures: it stays
    gone = cs.left_out(look, names)
    q = cs.su.quarter(pd.Series(DAYS[60:]))
    low = set(look[look["date"] == DAYS[60]].nsmallest(3, cs.BOTH)["ticker"])
    assert {t for t, _ in gone} == low and len(gone) == 3 * len(DAYS[60:]) and q.nunique() > 8


def test_each_window_is_run_and_a_control_that_differs_stops_it(tmp_path, monkeypatch):
    monkeypatch.setattr(cs.archive, "producer", lambda why: {"commit": "c"})
    pd.DataFrame({"date": DAYS[:2], "company": "A", "paid": 2.0, "split": 1.0}).to_parquet(tmp_path / "closes.parquet", index=False)
    (tmp_path / "facts").mkdir()
    for d in (tmp_path, tmp_path / "facts"):
        (d / "A.json").write_text("{}")
    look, _ = _world(0.0, 9)
    monkeypatch.setattr(cs.cp, "of_company", lambda *a: None)
    monkeypatch.setattr(cs, "looked", lambda *a: look)
    monkeypatch.setattr(cs.wd, "everybody", lambda *a: (look, {}))
    monkeypatch.setattr(cs.sa, "as_m2s", lambda *a: 1)
    order = {DAYS[60]: [{"ticker": f"N{n:02d}"} for n in range(9)]}

    def windows(outdir, high, s30, index, stored):
        for w in ("IS", *cs.WINDOWS):
            if not stored(w):
                monkeypatch.setattr(cs.sa, "_SHARED", {"window": w, "order": order})
                yield w
    monkeypatch.setattr(cs.sa, "each_window", windows)
    monkeypatch.setattr(cs.sa, "book", lambda draw: {"days": DAYS[:3], "returns": [0.0, float(len(cs.sa._SHARED["order"][DAYS[60]]))], "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]})})
    a = [tmp_path] * 7
    cs.run_books(*a, 1, lambda m: None)
    rows = json.loads((tmp_path / f"list_{cs.WINDOWS[0]}.json").read_text())["books"]
    assert {r["arm"]: r["returns"][1] for r in rows} == {cs.sa.TODAY: 9.0, cs.WITHOUT: 6.0} and not (tmp_path / "list_IS.json").exists()
    for f in tmp_path.glob("list_*"):
        f.unlink()
    n = iter(range(10 ** 6))
    monkeypatch.setattr(cs.sa, "book", lambda draw: {"days": DAYS[:3], "returns": [0.0, next(n)], "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]})})
    with pytest.raises(RuntimeError, match="is not the reference"):
        cs.run_books(*a, 1, lambda m: None)


def test_the_read_and_what_it_leads_to(tmp_path, monkeypatch):
    look, close = _world(0.0012)
    long = close.stack().rename("whole").reset_index().set_axis(["date", "company", "whole"], axis=1)
    long.assign(split=long["whole"], splits=0.0).to_parquet(tmp_path / "prices.parquet", index=False)
    (tmp_path / "facts").mkdir()
    for t in close.columns[:50]:
        (tmp_path / "facts" / f"{t}.json").write_text(json.dumps({"old": 1, "new": 2}))
    seen = []
    monkeypatch.setattr(cs.cp, "of_company", lambda old, new, f: seen.append((old, new)) or None)
    monkeypatch.setattr(cs, "looked", lambda names, companies, price: look.assign(**{cs.cp.FREE: look[cs.BOTH], cs.cp.FEWER: look[cs.BOTH]}))
    rng = np.random.default_rng(2)
    base = rng.normal(0.0004, 0.01, 799)
    runs = {w: [{"arm": a, "draw": n, "days": DAYS, "returns": (base + (0.0003 if a == cs.WITHOUT else 0)).tolist()} for a in (cs.sa.TODAY, cs.WITHOUT) for n in (1, 2)] for w in cs.WINDOWS}
    monkeypatch.setattr(cs.sa, "stored_books", lambda d, name, w: (runs, "c"))
    r = cs.read(tmp_path)
    assert len(seen) == 50 and r["1, other companies"][cs.BOTH]["odds of 100"] == 100
    assert r["the answers"] == {"1 and 2": "a second book that holds for a quarter is scoped and put to him", "3": "put to him: demo's new names are chosen by the look"}
    weak = {"odds of 100": 95}, {"the same at an equal swing": 70}, {"the same at an equal swing": 65, "deeper by": 0.0}
    assert cs.answers(*weak) == {"1 and 2": "a fact of the names without a use of its own", "3": "the lot stands, asked again of the unread quarter"}
    assert cs.answers({"odds of 100": 40}, *weak[1:])["1 and 2"].startswith("struck") and cs.answers({"odds of 100": 75}, *weak[1:])["1 and 2"].startswith("leaning")
    monkeypatch.setattr(cs.archive, "write", lambda path, x, why: None)
    assert cs.main([str(tmp_path), "--read"]) == 0
    with pytest.raises(SystemExit):
        cs.main([str(tmp_path), "--books"])
