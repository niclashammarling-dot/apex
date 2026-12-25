"""S55 (backend/backtest/talk_2026_12.py; vault 2026-12-25-apex-s55-… preregistration): who reads about a company, who writes, and how."""
import io
import json
import urllib.error
import zipfile

import numpy as np
import pandas as pd
import pytest

from backend.backtest import talk_2026_12 as tk

ROW = '|{{{{NyseSymbol|{0}}}}}\n|[[{1}|shown so]] || Industrials\n'


def _wiki(rows, leads):
    """An encyclopedia with one state of the list and pages that lead to others."""
    def get(url):
        if "prop=revisions" in url:
            page = "".join(ROW.format(s, t) for s, t in rows.items())
            return json.dumps({"query": {"pages": [{"revisions": [{"slots": {"main": {"content": page}}}]}]}}).encode()
        return json.dumps({"query": {"redirects": [{"from": a, "to": b} for a, b in leads.items()]}}).encode()
    return get


def test_a_name_has_the_titles_it_had_and_the_one_they_lead_to_now(monkeypatch):
    monkeypatch.setattr(tk, "THEN", [None])
    many = {f"X{chr(65 + k % 26)}{chr(65 + k // 26)}": f"Company {k}" for k in range(400)}
    got = tk.pages_of(_wiki({**many, "FB": "Facebook", "PODD": "Insulin pump", "MMM": "3M Corp"}, {"Facebook": "Meta Platforms", "3M Corp": "3M"}), lambda s: None)
    assert got["FB"] == ["Meta Platforms", "Facebook"] and got["PODD"] == [] and got["MMM"] == ["3M"] and got["ASML"] == ["ASML Holding"]
    with pytest.raises(RuntimeError, match="gave 1 rows"):
        tk.pages_of(_wiki({"FB": "Facebook"}, {}), lambda s: None)


def test_a_company_is_searched_for_as_it_is_written_of():
    assert [tk.spoken(t) for t in ("Nike, Inc.", "The Walt Disney Company", "Eli Lilly and Company", "Target Corporation", "Merck & Co.", "Anthem (company)", "KKR & Co.")] == \
        ["Nike", "Walt Disney", "Eli Lilly", "Target Corporation", "Merck", "Anthem", "KKR"]
    assert tk.names_of(["Gap Inc.", "Gap"]) == ["Gap Inc."] and tk.names_of(["Truist Financial", "BB&T"]) == ["Truist Financial", "BB&T"]
    orgs = tk.orgs_of({"MCD": ["McDonald's"], "TGT": ["Target Corporation"], "FOX": ["Fox Corporation"], "FOXA": ["Fox Corporation"], "UBER": ["Uber"]}, ["MCD", "TGT", "FOX", "FOXA", "UBER"])
    assert [tk.whose(o, orgs) for o in ("mcdonald", "mcdonald corp", "uber technologies inc", "uber to grant medical center", "target corporation", "target", "fox corporation", "nobody we know")] == \
        [["MCD"], ["MCD"], ["UBER"], [], ["TGT"], [], ["FOX", "FOXA"], []]


def _file(rows):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("20170103.gkg.csv", "DATE\tNUMARTS\tCOUNTS\tTHEMES\tLOCATIONS\tPERSONS\tORGANIZATIONS\tTONE\tX\n" + "".join(f"20170103\t{n}\t\t\t\t\t{o}\t{t},1,2\t\n" for n, o, t in rows) + "torn line\n")
    return out.getvalue()


def test_a_days_file_is_counted_by_company_with_its_tone():
    orgs = tk.orgs_of({"NKE": ["Nike, Inc."], "DUK": ["Duke Energy"]}, ["NKE", "DUK"])
    got = tk.a_day(_file([(3, "nike inc;duke energy", 2.0), (1, "nike;nike inc", -4.0), (5, "", 9.0), (1, "reuters", 1.0)]), orgs)
    assert got == {"all": 10, "of": {"DUK": [3, 6.0], "NKE": [4, 2.0]}}                                    # one article that names it twice is one


def test_a_refusal_is_waited_out_and_a_page_that_is_not_there_is_not():
    calls, rests = [], []

    def get(url):
        calls.append(url)
        if len(calls) < 3:
            raise urllib.error.HTTPError(url, 429, "slow down", None, None)
        return b"ok"
    assert tk.patient("u", get, rests.append) == b"ok" and rests == [tk.REFUSED, 2 * tk.REFUSED]

    def gone(url):
        raise urllib.error.HTTPError(url, 404, "not found", None, None)
    with pytest.raises(urllib.error.HTTPError):
        tk.patient("u", gone, rests.append)
    assert len(rests) == 2 and tk.readers_of(["Nobody"], gone, lambda s: None) == {"Nobody": {}}
    page = json.dumps({"items": [{"timestamp": "2016010200", "views": 7}]}).encode()
    assert tk.readers_of(["Nike, Inc."], lambda u: page if "Nike%2C_Inc." in u else gone(u), lambda s: None) == {"Nike, Inc.": {"2016-01-02": 7}}


def test_what_is_stored_is_not_asked_for_again_and_what_falls_is_told(tmp_path):
    said, asked = [], []

    def one(t):
        asked.append(t)
        if t == "B":
            raise ValueError("no such name")
        return {"x": 1}
    assert tk.fetch(tmp_path / "r", ["A", "B"], one, said.append) == 1 and tk.fetch(tmp_path / "r", ["A"], one, said.append) == 0
    assert asked == ["A", "B"] and any(m.startswith("B: ValueError") for m in said)


def test_every_weekday_is_fetched_once_newest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(tk, "SINCE", {"readers": "2015-07-01", "written": "2026-10-09"})
    asked = []

    def ask(url):
        asked.append(url[-20:-12])
        return b"no zip" if url[-20:-12] == "20261013" else _file([(2, "nike inc", 1.0)])
    monkeypatch.setattr(tk, "ask", ask)
    said = []
    assert tk.fetch_days(tmp_path, {"nike": ["NKE"]}, 1, said.append) == 1
    assert asked == ["20261016", "20261015", "20261014", "20261013", "20261012", "20261009"] and "2026-10-13: BadZipFile" in said[-1]
    n, share, tone = tk.written_each_day(tmp_path)
    assert n.loc["2026-10-14", "NKE"] == 2 and share.loc["2026-10-14", "NKE"] == 1e6 and tone.loc["2026-10-14", "NKE"] == 1.0 and np.isnan(n.loc["2026-10-13", "NKE"])


def test_now_is_held_against_the_weeks_before_and_the_day_itself_is_not_known():
    days = pd.date_range("2016-01-01", periods=500).strftime("%Y-%m-%d")
    x = pd.DataFrame({"A": 100.0, "B": 100.0}, index=days)
    x.loc[days[400:405], "A"] = 400.0
    u = tk.against_usual(x, 0.0, tk.USUAL["readers"])
    assert u.loc[days[404], "A"] == pytest.approx(np.log(4)) and u.loc[days[404], "B"] == 0 and np.isnan(u.loc[days[30], "A"])
    seen = tk.the_day_before(u, [days[404], days[405]], "look").set_index(["date", "symbol"])["look"]
    assert seen[days[405], "A"] == pytest.approx(np.log(4)) and seen[days[404], "A"] < np.log(4)              # that day's readers are counted when it is over
    x.loc[days[430]:, "B"] = 200.0
    assert tk.against_a_year_ago(x, 0.0).loc[days[470], "B"] == pytest.approx(np.log(2)) and tk.against_a_year_ago(x, 0.0).loc[days[300]].isna().all()
    moved = pd.DataFrame({"A": np.where(np.arange(500) < 400, 2.0, 800.0), "B": np.where(np.arange(500) < 400, 800.0, 2.0), "C": 800.0, "D": np.where((np.arange(500) >= 400) & (np.arange(500) < 405), 80000.0, 800.0)}, index=days)
    known = tk.its_own_title(moved)                                                                      # A's article got its title on day 400, B's lost its, C is read as ever
    assert not known.loc[days[405], "A"] and known.loc[days[440], "A"] and known.loc[days[399], "B"] and not known.loc[days[410], "B"] and known["C"].iloc[60:].all() and known.loc[days[404], "D"]
    assert not tk.its_own_title(moved, tk.A_YEAR).loc[days[450], "A"] and tk.its_own_title(moved, tk.A_YEAR).loc[days[450], "C"]
    n = pd.DataFrame(2.0, index=days, columns=["A"])
    tone = pd.DataFrame({"A": np.where(np.arange(500) // 5 % 2, 1.0, -1.0)}, index=days)
    tone.loc[days[450:455], "A"] = 5.0
    better = tk.better_words(n, tone, tk.USUAL["written"])["A"]
    assert better[days[454]] > 4 and abs(better[days[440]]) < 2


def _names(gain, look):
    """Sixty names over two years; the trades of the fifth highest on `look` make `gain` more."""
    rng = np.random.default_rng(4)
    days = [d.date().isoformat() for d in pd.bdate_range("2020-12-01", periods=520)]
    e = pd.DataFrame([(d, f"N{n:02d}") for d in days for n in range(60)], columns=["date", "ticker"])
    for c in ("volatility", "last 5", *tk.dr.LOOKS):
        e[c] = rng.normal(0, 1, len(e))
    e[look] = rng.normal(0, 1, len(e))
    top = e.groupby("date")[look].rank(pct=True) > 0.8
    e["pnl"], e["next 63"], e["reason"] = rng.normal(0, 0.05, len(e)) + gain * top, rng.normal(0, 0.1, len(e)), np.where(rng.random(len(e)) < 0.2, "SL", "TP")
    return e


def test_a_planted_answer_is_found_and_nothing_is_not():
    up, none = (tk.of_list(_names(g, tk.MORE), (tk.MORE,)) for g in (0.02, 0.0))
    assert tk.answers(up, up, (tk.MORE,)) == {tk.MORE: "into the day's order, in whole books"} and tk.answers(up, none, (tk.MORE,))[tk.MORE] != "into the day's order, in whole books"
    assert tk.answers(none, none, (tk.MORE,)) == {tk.MORE: "struck"}
    assert up[tk.TRADES][tk.MORE]["gain a trade"] == pytest.approx(0.02, abs=0.003) and up[tk.LOT][tk.TRADES][tk.MORE]["odds of 100"] == 100


def test_the_guard_is_good_where_it_is_under_nought():
    e = _names(0.0, tk.WRITTEN)
    rng = np.random.default_rng(9)
    worst = rng.random(len(e)) < 0.1
    e[tk.GUARD] = np.where(worst, 1.0, -1.0)
    e.loc[worst, "pnl"] -= 0.03
    e.loc[worst, "reason"] = "SL"
    r = tk.of_list(e, (tk.GUARD,))
    assert tk.answers(r, r, (tk.GUARD,)) == {tk.GUARD: "the lock is kept to stop the clearly bad, in demo first"}
    assert r["look 7's trades"]["the worst words"]["at the stop loss, of 100"] == 100 and r["look 7's trades"]["the others"]["at the stop loss, of 100"] < 25
    assert tk.by_lot(e.assign(**{tk.GUARD: np.nan}), (tk.GUARD,), "pnl", lots=5)[tk.GUARD] == {"lots": 0}


def test_both_sources_are_laid_beside_the_trades(tmp_path, monkeypatch):
    rng = np.random.default_rng(6)
    days = [d.date().isoformat() for d in pd.bdate_range("2017-01-02", periods=300)]
    names = [f"N{n:02d}" for n in range(40)]
    monkeypatch.setattr(tk, "LAST", days[-1])
    monkeypatch.setattr(tk, "SINCE", {"readers": "2016-01-01", "written": "2016-08-01"})
    (tmp_path / "readers").mkdir()
    (tmp_path / "written").mkdir()
    for t in names:
        (tmp_path / "readers" / f"{t}.json").write_text(json.dumps({"now": {d: int(v) for d, v in zip(pd.date_range("2016-01-01", days[-1]).strftime("%Y-%m-%d"), rng.poisson(300, 900))}, "then": {}}))
    for d in pd.bdate_range("2016-08-01", days[-1]).strftime("%Y-%m-%d"):
        (tmp_path / "written" / f"{d}.json").write_text(json.dumps({"all": 100000, "of": {t: [int(n), float(n * rng.normal())] for t, n in zip(names, rng.poisson(4, 40)) if n}}))
    e = pd.DataFrame([(d, t) for d in days for t in names], columns=["date", "ticker"]).assign(reason="TP")
    for c in ("volatility", "pnl", "next 63", *tk.dr.LOOKS):
        e[c] = rng.normal(0, 0.05, len(e))
    monkeypatch.setattr(tk.ia, "table", lambda *a: (e, {}))
    monkeypatch.setattr(tk.dr, "table", lambda *a, **k: (e, {}))
    monkeypatch.setattr(tk.ht, "spy_closes", lambda o: pd.Series(100.0, index=days))
    monkeypatch.setattr(tk.nd, "LOTS", 5)
    monkeypatch.setattr(tk.by_lot, "__defaults__", (5,))
    got = {}
    monkeypatch.setattr(tk.archive, "write", lambda path, r, why: got.update({path.name: (r, why)}))
    for source, looks in tk.LOOKS.items():
        assert tk.main([str(tmp_path), "--high", str(tmp_path), "--read", source]) == 0
        r, why = got[f"talk_{source}.json"]
        assert why == tk.WHY and set(r["the answers"]) == set(looks) and all(v > 0.5 for v in r[tk.INDEX]["known, of the names and days"].values())
        assert r[tk.INDEX][tk.TRADES][looks[0]]["days"] > 150
    sides = tk.with_written(tk.tables(tmp_path)[tk.INDEX], tmp_path / "written", days, pd.Series(0.0, index=days))
    assert set(sides[tk.GUARD].dropna()) == {1.0, -1.0} and sides.groupby("date")[tk.GUARD].apply(lambda x: (x > 0).sum()).max() == 1 and set(sides[tk.BOTH].dropna()) == {1.0, 0.0, -1.0}


def test_the_command_ties_names_to_pages_and_fetches_what_is_missing(tmp_path, monkeypatch):
    e = pd.DataFrame({"symbol": ["NKE", "BRK.B"]})
    monkeypatch.setattr(tk, "tables", lambda high: {tk.INDEX: e})
    monkeypatch.setattr(tk, "pages_of", lambda get, rest: {"NKE": ["Nike, Inc."]})
    assert tk.main([str(tmp_path), "--high", "h", "--pages"]) == 0 and json.loads((tmp_path / "pages.json").read_text()) == {"NKE": ["Nike, Inc."]}
    monkeypatch.setattr(tk, "readers_of", lambda titles, get, rest: {titles[0]: {"2016-01-01": 3}})
    assert tk.main([str(tmp_path), "--high", "h", "--readers"]) == 0 and (tmp_path / "readers" / "NKE.json").exists()
    monkeypatch.setattr(tk, "fetch_days", lambda folder, orgs, workers, log: len(orgs))
    assert tk.main([str(tmp_path), "--high", "h", "--written"]) == 1 and tk.symbol("BRK-B") == "BRK.B"
    assert tk.ask.__code__.co_argcount == 1
