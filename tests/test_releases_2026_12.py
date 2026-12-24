"""S54's material (backend/backtest/releases_2026_12.py; vault 2026-12-24-apex-s53-…): a company's own release, found in the filing and measured by words."""
import gzip
import json
import time
from collections import Counter

import pandas as pd
import pytest

from backend.backtest import releases_2026_12 as rl

BODY = "Alpha &amp; Sons raised its full-year 2024 guidance. " + "word " * 220


def _filing(*docs):
    return "<SEC-HEADER>x</SEC-HEADER>" + "".join(f"<DOCUMENT>\n<TYPE>{t}\n<TEXT><html><style>p {{ x }}</style><p>{b}</p><table><tr><td>Net</td><td>5</td></tr></table></TEXT>\n</DOCUMENT>\n" for t, b in docs)


def test_the_release_is_exhibit_99_1_as_plain_text():
    got = rl.release(_filing(("8-K", "cover"), ("EX-99.2", "slides " * 300), ("EX-99.1", BODY)))
    assert got.startswith("Alpha & Sons raised its full-year 2024 guidance.") and got.endswith("\nNet 5") and "x }" not in got and "slides" not in got
    assert rl.release(_filing(("8-K", "cover"), ("EX-99.3", BODY))).startswith("Alpha") and rl.release(_filing(("8-K", BODY))) is None and rl.release(_filing(("EX-99.1", "short"))) is None


@pytest.mark.parametrize("text, said", [
    ("The company raised its full-year 2024 guidance.", 1), ("Raises fiscal year outlook", 1), ("Its outlook for the year has been increased.", 1), ("We are increasing our adjusted earnings guidance", 1),
    ("The company lowered its outlook.", -1), ("Given the pandemic we are withdrawing our full-year guidance.", -1), ("Guidance for 2020 was suspended.", -1),
    ("Revenue increased 5%, and guidance was reaffirmed.", 0), ("The outlook assumes lower fuel costs.", 0), ("We raised prices. Our guidance is unchanged.", 0), ("Raised revenue guidance.\nLowered margin guidance.", 0),
    ("Risks include customers who cut their forecasts.", 0), ("Demand could lead us to lower our guidance.", 0)])
def test_guidance_is_told_by_the_companys_own_words(text, said):
    assert rl.guidance(text) == said


def test_a_tone_is_held_against_the_companys_own_last_four_and_the_text_against_the_one_a_year_before():
    days = pd.date_range("2015-01-20", periods=6, freq="91D")
    rows = [{"received": f"{d.date()}T12:00:00.000Z", "text": "strong growth weak " + ("alpha " if k % 2 else "beta ") * 20} for k, d in enumerate(days)]
    rows[5]["text"] = "strong growth record " + "alpha " * 20
    got = rl.measured(rows[::-1])                                                       # in whatever order they come
    assert got["tone"].isna().tolist() == [True] * 4 + [False, False] and got["tone"].iloc[4] == pytest.approx(0.0) and got["tone"].iloc[5] == pytest.approx(1 - 1 / 3)
    assert got["alike"].isna().tolist() == [True] * 4 + [False, False] and got["alike"].iloc[4] == pytest.approx(1.0) and 0.98 < got["alike"].iloc[5] < 1
    assert rl.tone(Counter({"alpha": 3})) is None and not rl.GOOD & rl.BAD


def test_reports_are_the_filings_of_a_result_on_every_page():
    def page(**kw):
        return {"form": ["8-K", "8-K", "10-Q", "8-K"], "items": ["2.02,9.01", "5.02", "", "2.02"], "accessionNumber": [f"{kw['n']}-{k}" for k in range(4)], "acceptanceDateTime": [f"{kw['y']}-0{k + 1}-01T10:00:00.000Z" for k in range(4)]}
    pages = {"CIK0000000007.json": {"filings": {"recent": page(n="a", y=2020), "files": [{"name": "old.json", "filingTo": "2012-01-01"}, {"name": "older.json", "filingTo": "2005-01-01"}]}}, "old.json": page(n="b", y=2011)}
    got = rl.reports(7, lambda url: json.dumps(pages[url.rsplit("/", 1)[1]]))
    assert [a for _, a in got] == ["b-0", "b-3", "a-0", "a-3"]


def test_a_company_is_stored_whole_or_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "reports", lambda cik, page: [("2020-01-01T10:00:00.000Z", f"{cik}-1"), ("2020-04-01T10:00:00.000Z", f"{cik}-2")])
    said, falls = [], {8}

    def filing(url):
        cik = int(url.split("/data/")[1].split("/")[0])
        if cik in falls and url.endswith("-2.txt"):
            raise OSError("closed")
        return _filing(("EX-99.1", BODY)) if url.endswith("-1.txt") else "nothing"
    assert rl.fetch(tmp_path, [7, 8], None, filing, said.append) == {"companies": 1, "reports": 2, "with a release": 1, "companies that fell": 1}
    assert any("8: OSError closed" in x for x in said) and [p.name for p in tmp_path.iterdir()] == ["7.json.gz"]
    falls.clear()
    assert rl.fetch(tmp_path, [7, 8], None, filing, said.append)["companies"] == 1 and len(rl.stored(tmp_path, 8)) == 1 and rl.stored(tmp_path, 9) == []
    assert len(json.loads(gzip.decompress((tmp_path / "7.json.gz").read_bytes()))) == 2


def test_no_more_questions_a_second_than_asked_for_and_one_that_falls_is_asked_again(monkeypatch):
    get, t0, tries = rl.paced(50), time.monotonic(), []
    assert [get(lambda u: u, "x") for _ in range(6)] == ["x"] * 6 and time.monotonic() - t0 >= 0.095
    monkeypatch.setattr(rl.time, "sleep", lambda s: None)

    def falls(url):
        tries.append(url)
        raise OSError("no")
    with pytest.raises(OSError):
        get(falls, "y")
    assert len(tries) == rl.TRIES


def test_a_name_that_has_left_gets_the_number_its_forms_carried(monkeypatch, tmp_path):
    (tmp_path / "2010q1.zip").write_bytes(b"")
    d = pd.DataFrame({"ticker": ["AAA", "OLD", "OLD", "NIL"], "date": ["2017-01-04", "2017-01-04", "2018-01-04", "2017-01-04"]})
    monkeypatch.setattr(rl.ia, "table", lambda *a: (d, []))
    monkeypatch.setattr(rl.dr, "table", lambda *a, **k: (d.iloc[:1], []))
    monkeypatch.setattr(rl.qu, "numbers", lambda index: {"AAA": 1})
    monkeypatch.setattr(rl.ins, "forms", lambda path: pd.DataFrame({"symbol": ["OLD", "OLD", "OLD", "OLD", "OLD", "OLD"], "cik": [5, 5, 9, 6, 6, 6], "filed": ["2017-02-01", "2017-03-01", "2017-04-01", "2022-01-01", "2022-01-02", "2022-01-03"]}))
    assert rl.numbers(tmp_path, tmp_path, tmp_path) == {"AAA": 1, "OLD": 5}                       # 6 has the symbol after OLD had left
