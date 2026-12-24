"""S51 (backend/backtest/insiders_2026_12.py; vault 2026-12-24-apex-s51-…): the insiders' own purchases. The files here are planted (synthetic)."""
import io
import zipfile

import numpy as np
import pandas as pd
import pytest

from backend.backtest import insiders_2026_12 as ins

SUB = [("a1", "04-JAN-2010", "4", 11, "AAA"), ("a2", "05-JAN-2010", "4/A", 11, "AAA"), ("a3", "05-JAN-2010", "4", 12, "BRK/B"), ("a4", "06-JAN-2010", "4", 99, "OLD"),
       ("a5", "06-JAN-2010", "4", 11, "AAA"), ("a6", "06-JAN-2010", "4", 11, "AAA"), ("a7", "07-JAN-2010", "4", 11, "AAA"), ("a8", "07-JAN-2010", "4", 11, "AAA")]
OWN = [("a1", "p1", "Director"), ("a1", "p9", "Officer"), ("a2", "p2", "Director"), ("a3", "p3", "Officer,TenPercentOwner"), ("a4", "p4", "Director"), ("a5", "p5", "TenPercentOwner"),
       ("a6", "p6", "Officer"), ("a7", "p7", "Officer"), ("a8", "p8", "Director")]
TRANS = [("a1", 'Common Stock, "$0.01 par', "04-JAN-2010", "P", "1000", "6", "A"), ("a1", "Common Stock", "04-JAN-2010", "P", "1000", "5", "A"), ("a2", "Common Stock", "01-DEC-2009", "P", "9000", "9", "A"),
         ("a3", "Class B Common", "04-JAN-2010", "P", "100", "3000", "A"), ("a4", "Common Stock", "05-JAN-2010", "P", "5000", "20", "A"), ("a5", "Common Stock", "05-JAN-2010", "P", "5000", "20", "A"),
         ("a6", "Series A Preferred Stock", "05-JAN-2010", "P", "5000", "20", "A"), ("a7", "Common Stock", "05-JAN-2010", "P", "600", "10", "A"), ("a7", "Common Stock", "06-JAN-2010", "P", "600", "10", "A"),
         ("a8", "Common Stock", "05-JAN-2010", "S", "5000", "20", "D"), ("a8", "Common Stock", "05-JAN-2010", "A", "5000", "0", "A")]


def _zip(without=()):
    got = io.BytesIO()
    with zipfile.ZipFile(got, "w") as z:
        for f, rows in (("SUBMISSION.tsv", SUB), ("REPORTINGOWNER.tsv", OWN), ("NONDERIV_TRANS.tsv", TRANS)):
            if f not in without:
                z.writestr(f, "\n".join("\t".join(map(str, r)) for r in [[*ins.COLUMNS[f], "MORE"], *[(*r, "x") for r in rows]]))
    return got.getvalue()


def test_what_counts_as_a_purchase(tmp_path):
    (tmp_path / "q.zip").write_bytes(_zip())
    told = ins.forms(tmp_path / "q.zip")
    assert len(told) == len(SUB) - 1 and "2010-01-05" not in set(told.loc[told["cik"] == 11, "filed"])                      # a correction is no form of its day
    d = ins.bought(tmp_path / "q.zip", told)
    # a2 is a correction, a5 no officer or director, a6 no common share, a7 under 10,000 dollars on each of its days, a8 a sale and a grant
    assert d[["cik", "symbol", "filed", "person", "dollars"]].values.tolist() == [[11, "AAA", "2010-01-04", "p1", 11000.0], [12, "BRKB", "2010-01-05", "p3", 300000.0], [99, "OLD", "2010-01-06", "p4", 100000.0]]


def test_a_purchase_goes_to_every_class_of_the_companys_shares_and_a_name_that_has_left_by_its_symbol():
    d = pd.DataFrame({"cik": [12, 99, 11], "symbol": ["BRKB", "OLD", "OLD"], "filed": "2010-01-05", "person": ["p3", "p4", "p1"], "dollars": 1.0})
    got = ins.of_names(d, {"BRK.A": 12, "BRK.B": 12, "AAA": 11}, ["BRK-A", "BRK-B", "OLD", "ZZZ"])
    assert list(got) == ["ticker", "filed", "person", "dollars"]
    assert sorted(got[["ticker", "person"]].values.tolist()) == [["BRK-A", "p3"], ["BRK-B", "p3"], ["OLD", "p4"]]             # p1's form carries OLD's symbol and AAA's number: AAA's


def test_a_purchase_is_known_from_the_session_after_it_was_filed_and_for_thirty_days():
    days = [d.date().isoformat() for d in pd.bdate_range("2010-01-04", "2010-02-26")]
    d = pd.DataFrame({"ticker": "AAA", "filed": ["2010-01-08", "2010-01-20", "2010-01-20"], "person": ["p1", "p1", "p2"], "dollars": 1.0})
    got = ins.buyers(d, days).set_index("date")["buyers"]
    assert got.index.min() == "2010-01-11" and got["2010-01-20"] == 1 and got["2010-01-21"] == 2                              # the day of the form is not one of them
    assert got["2010-02-19"] == 2 and got.index.max() == "2010-02-19"                                                    # p1's two forms are one person, and 30 days after 01-20 the last


def test_a_name_whose_forms_are_not_found_stands_on_neither_side():
    """Found 2026-12-24 on purchases nobody made, given to today's members alone: the names that had left the index filled the other side,
    and chance read as +0.12 points a trade, 98 of 100 after two looks."""
    days = [d.date().isoformat() for d in pd.bdate_range("2010-01-04", "2011-12-30")]
    d = pd.DataFrame({"ticker": ["AAA", "AAA", "BBB"], "filed": ["2010-02-01", "2010-12-01", "2009-06-01"]})
    got = ins.told(d, days).groupby("ticker")["date"].agg(["min", "max"])
    assert got.loc["AAA"].tolist() == ["2010-02-02", "2011-12-01"] and got.loc["BBB"].tolist() == ["2010-01-04", "2010-06-01"] and "CCC" not in got.index
    assert ins.told(d.iloc[:0], days).empty


def test_the_files_are_those_the_page_links_to_and_the_first_must_be_there(tmp_path):
    page = "".join(f'<a href="/files/x/{q}_form345.zip">{q}</a>' for q in ("2008q4", "2009q1", "2009q2"))
    asked = []

    def get(url):
        asked.append(url)
        return page.encode() if url == ins.PAGE else _zip()
    assert ins.fetch(tmp_path, get, 0, lambda m: None) == 2 and sorted(f.name for f in tmp_path.glob("*")) == ["2009q1.zip", "2009q2.zip"]
    assert asked[1:] == ["https://www.sec.gov/files/x/2009q1_form345.zip", "https://www.sec.gov/files/x/2009q2_form345.zip"]
    assert ins.fetch(tmp_path, get, 0, lambda m: None) == 0                                                          # stored: asked for once
    with pytest.raises(RuntimeError, match="2009q1 is not there"):
        ins.fetch(tmp_path / "b", lambda url: b"nothing", 0, lambda m: None)
    with pytest.raises(RuntimeError, match="lacks .'NONDERIV_TRANS.tsv'"):
        ins.fetch(tmp_path / "c", lambda url: page.encode() if url == ins.PAGE else _zip(without=("NONDERIV_TRANS.tsv",)), 0, lambda m: None)
    assert not list((tmp_path / "c").glob("*"))


def test_nothing_is_asked_without_the_address_made_for_it(monkeypatch):
    for held in (None, "", "no address"):
        monkeypatch.delenv("SEC_CONTACT", raising=False) if held is None else monkeypatch.setenv("SEC_CONTACT", held)
        with pytest.raises(SystemExit, match="R240 b"):
            ins.who()
    monkeypatch.setenv("SEC_CONTACT", " apex@example.org ")
    assert ins.who() == {"User-Agent": "apex-research apex@example.org"}


def _world(effect, seed=1):
    """40 names a day, eight of them bought in by one person and four by two; those go on `effect` better a person."""
    rng = np.random.default_rng(seed)
    days = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=900)]
    rows = [(d, f"N{n:02d}", b) for k, d in enumerate(days) for n, b in enumerate(np.roll([1] * 8 + [2] * 4 + [0] * 28, k // 21))]
    e = pd.DataFrame(rows, columns=["date", "ticker", "buyers"])
    moves = rng.normal(0, 0.05, len(e)) + effect * e["buyers"]
    return e.assign(pnl=moves, **{f"next {ins.HOLD}": moves, f"next {ins.QUARTER}": moves})


def test_a_planted_lead_is_found_and_none_is_not():
    good, none = (_world(x) for x in (0.004, 0.0))
    a, b = (ins.of_list(x, x) for x in (good, none))
    assert all(a["demo's trades"][k]["of the looks taken together"] >= 95 and a["over a quarter"][k]["of the looks taken together"] >= 95 for k in ins.LOOKS)
    assert a["demo's trades"][ins.TWO]["gain a trade"] > a["demo's trades"][ins.ONE]["gain a trade"] and a["demo's trades"][ins.TWO]["names and days"] == 4 * 900
    assert all(b["demo's trades"][k]["of the looks taken together"] < 90 for k in ins.LOOKS) and set(b["over a quarter"][ins.ONE]["by year"]) == {"2017", "2018", "2019", "2020"}
    before = ins.of_list(None, good)
    assert "demo's trades" not in before and before["over ten sessions"][ins.ONE]["days"] == 900


def test_purchases_by_chance_are_read_as_chance(monkeypatch):
    e = _world(0.0).drop(columns="buyers")
    monkeypatch.setattr(ins, "_SHARED", {ins.INDEX: (e[["date", "ticker", "pnl"]], e.drop(columns="pnl")), ins.BEFORE: (None, e.drop(columns="pnl"))})
    rows = [x for seed in range(12) for x in ins.by_chance(seed)]
    got = {(x["list"], x["part"], x["look"]): x for x in ins.of_chance(rows)}
    assert {k[1] for k in got if k[0] == ins.INDEX} == {"demo's trades", "over a quarter"} and {k[1] for k in got if k[0] == ins.BEFORE} == {"over ten sessions", "over a quarter"}
    one = got[ins.INDEX, "demo's trades", ins.ONE]
    assert one["runs"] == 12 and one["read as 90 or more, of 100"] <= 34 and 0.6 < one["the error told over the true"] < 1.7


def test_the_answer_follows_the_table():
    def r(short, long, was=70):
        def look(x):
            return {k: {"of the looks taken together": x, "odds of 100": x} for k in ins.LOOKS}
        return {ins.INDEX: {"demo's trades": look(short), "over a quarter": look(long)}, ins.BEFORE: {"over ten sessions": look(was), "over a quarter": look(was)}}
    assert ins.answer(r(92, 10)).startswith("into the day's order") and ins.answer(r(80, 95)).startswith("with S50's hold")
    assert ins.answer(r(92, 95, was=50)).startswith("the forms are not fetched") and ins.answer(r(80, 80)).startswith("the forms are not fetched")
    none = r(92, 95)
    none[ins.INDEX]["demo's trades"] = {k: {"days": 0} for k in ins.LOOKS}                                             # too few names on every day
    assert ins.answer(none).startswith("with S50's hold")
