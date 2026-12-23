"""S5: do the short sellers know something? (vault 2026-12-23-apex-s5-do-the-short-sellers-know-something-preregistration.md;
backend/backtest/short_sellers_2026_12.py): the files, what is known on a day, and each read against an answer that is known."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import short_sellers_2026_12 as s

NAMES = [f"N{k:02d}" for k in range(30)]


def _sales(day, rows, told=None):
    d = day.replace("-", "")
    return "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\r\n" + "".join(f"{d}|{n}|{a}|0|{b}|B,Q,N\r\n" for n, a, b in rows) + f"{len(rows) if told is None else told}\r\n"


def _interest(day, rows):
    head = '"accountingYearMonthNumber"|"symbolCode"|"currentShortPositionQuantity"|"averageDailyVolumeQuantity"|"daysToCoverQuantity"|"settlementDate"\n'
    return head + "".join(f'{day.replace("-", "")}|{n}|{a}|{b}|1.0|{day}\n' for n, a, b in rows)


# ── the files ─────────────────────────────────────────────────────────────────

def test_a_days_file_is_read_whole_or_refused():
    d = s.sales(_sales("2026-12-22", [("BF/B", 10.5, 20.5), ("AAPL", 3, 9)]), "2026-12-22")
    assert d.loc["BFB"].tolist() == [10.5, 20.5] and d.loc["AAPL"].tolist() == [3.0, 9.0]
    with pytest.raises(ValueError, match="1 rows where the file tells of 2"):
        s.sales(_sales("2026-12-22", [("AAPL", 3, 9)], told=2), "2026-12-22")
    with pytest.raises(ValueError, match="another day"):
        s.sales(_sales("2026-12-21", [("AAPL", 3, 9)]), "2026-12-22")
    with pytest.raises(ValueError, match="the answer began"):
        s.sales("<html>busy</html>", "2026-12-22")


def test_the_days_to_cover_are_reckoned_from_the_file_and_a_name_that_does_not_trade_has_none():
    d = s.interest(_interest("2026-11-30", [("BRK.B", 100, 50), ("ZZZ", 5, 0)]), "2026-11-30")
    assert d.loc["BRKB", "cover"] == 2.0 and np.isnan(d.loc["ZZZ", "cover"])
    with pytest.raises(ValueError, match="another day"):
        s.interest(_interest("2026-11-13", [("A", 1, 1)]), "2026-11-30")


def test_a_quote_in_a_companys_name_swallows_no_row():
    text = "symbolCode|issueName|currentShortPositionQuantity|averageDailyVolumeQuantity|daysToCoverQuantity|settlementDate\n" \
           "A|\"Quoted Co|10|5|2|2018-03-15\nB|Plain|9|3|3|2018-03-15\nC|Ends\" here|8|2|4|2018-03-15\n"
    assert s.interest(text, "2018-03-15")["cover"].tolist() == [2.0, 3.0, 4.0]
    with pytest.raises(ValueError, match="1 rows of another width"):
        s.interest(text + "D|a|b|1|1|1|2018-03-15\n", "2018-03-15")


def test_the_fetch_marks_a_day_without_a_file_and_never_asks_twice(tmp_path):
    asked = []

    def get(url):
        asked.append(url[-12:-4])
        return None if url.endswith("20260105.txt") else _sales(f"2026-{url[-8:-6]}-{url[-6:-4]}", [("AAPL", 3, 9), ("NOT", 1, 2)])
    days = ["2026-01-02", "2026-01-05", "2026-01-06"]
    assert s.fetch(tmp_path / "sales", days, s.SALES, s.sales, {"AAPL"}, get, 0, print) == (2, 1)
    assert s.fetch(tmp_path / "sales", days, s.SALES, s.sales, {"AAPL"}, get, 0, print) == (0, 0) and asked == ["20260102", "20260105", "20260106"]
    assert (tmp_path / "sales" / "2026-01-02.csv").read_text() == "name,short,traded\nAAPL,3.0,9.0\n" and (tmp_path / "sales" / "2026-01-05.none").exists()


def test_no_file_is_told_from_a_fault(monkeypatch):
    import requests

    class Page:
        def __init__(self, code):
            self.status_code, self.text = code, "x"

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(str(self.status_code))
    codes = iter([200, 403, 503])
    monkeypatch.setattr(requests, "get", lambda url, timeout: Page(next(codes)))
    assert s.the_file("u") == "x" and s.the_file("u") is None
    with pytest.raises(requests.HTTPError):
        s.the_file("u")


def test_the_settlement_dates_are_finras_own():
    d = s.settlements(s.sessions("2017-12-01"))
    assert {"2017-12-29", "2018-01-12", "2018-07-31", "2019-01-15", "2020-01-15", "2021-05-28", "2021-06-15"} <= set(d) and d[-1] == "2026-10-15" and "2026-10-16" not in d
    assert s.sessions()[0] == s.FIRST and s.sessions()[-1] == s.LAST


# ── what is known on a day ────────────────────────────────────────────────────

def test_the_share_ends_the_session_before_the_day(tmp_path):
    days = s.sessions()[:40]
    for k, d in enumerate(days):
        if k == 12:
            (tmp_path / f"{d}.none").touch()
        else:
            (tmp_path / f"{d}.csv").write_text(f"name,short,traded\nAAPL,{90 if k == 30 else 40},100\n")
    x = s.shares(tmp_path, days).set_index("date")
    assert x.loc[days[30], "share"] == pytest.approx(0.4) and x.loc[days[31], "share"] == pytest.approx(0.5) and x.loc[days[31], "usual share"] == pytest.approx(0.4)
    assert x.loc[days[14], "share"] == pytest.approx(0.4)                                                   # one day without a file: the other four stand
    (tmp_path / f"{days[20]}.csv").unlink()
    with pytest.raises(FileNotFoundError, match="1 sessions neither stored nor marked"):
        s.shares(tmp_path, days)


def test_a_short_interest_is_known_ten_sessions_after_its_date(tmp_path):
    days = s.sessions()[:60]
    for day, a in ((days[0], 100), (days[20], 150)):
        (tmp_path / f"{day}.csv").write_text(f"name,short,volume,cover\nAAPL,{a},50,{a / 50}\nZZZ,1,0,\n")
    x = s.covers(tmp_path, [days[0], days[20], days[40]], days)
    a = x[x["name"] == "AAPL"].set_index("date")
    assert a.index.min() == days[10] and a.loc[days[29], "cover"] == 2.0 and a.loc[days[30], "cover"] == 3.0 and a.loc[days[30], "change"] == pytest.approx(0.5) and np.isnan(a.loc[days[10], "change"])
    assert x.loc[x["name"] == "ZZZ", "cover"].isna().all()


# ── the reads ─────────────────────────────────────────────────────────────────

def _table(gain, seed=1):
    rng = np.random.default_rng(seed)
    days = [d for d in s.sessions() if d >= "2019-01-02"][::6]
    d = pd.DataFrame([(day, n) for day in days for n in NAMES], columns=["date", "ticker"])
    d["share"], d["usual share"], d["cover"], d["change"] = rng.uniform(0.2, 0.7, len(d)), 0.45, rng.uniform(1, 9, len(d)), rng.normal(0, 0.1, len(d))
    d["pnl"] = rng.normal(0.004, 0.03, len(d)) - gain * (d["share"] - 0.45) / 0.25
    for k in (*s.dr.LOOKS, "volatility"):
        d[k] = rng.normal(0, 1, len(d))
    return d


def test_names_little_sold_short_that_earn_more_are_seen_and_only_by_that_measure():
    r = s.of_list(_table(0.01))
    one, two = r["1, the least sold short of five sessions less the most"], r["2, the fewest days to cover less the most"]
    assert one["gain a trade"] == pytest.approx(0.016, abs=0.004) and one["odds of 100"] >= 99 and list(one["by year"])[-1] == "2026" and one["names"] == 30
    assert abs(two["gain a trade"]) < 0.004 and r["beside: under its own usual share less the others"]["gain a trade"] > 0.006
    assert r["beside: 1 with price's looks taken out"]["gain a trade"] == pytest.approx(0.02, abs=0.004) and abs(r["beside: 2 with price's looks taken out"]["gain a trade"]) < 0.004


def test_the_trades_meet_both_files_by_a_plain_name():
    t = pd.DataFrame({"ticker": ["BRK.B", "RTX", "RTX"], "date": ["2025-03-03", "2025-03-03", "2025-03-04"], "pnl": 0.01, "reason": ["TP", "TP", "END"]})
    share = pd.DataFrame({"date": ["2025-03-03"], "name": ["BRKB"], "share": 0.4, "usual share": 0.4})
    cover = pd.DataFrame({"date": ["2025-03-03"], "name": ["RTX"], "cover": 2.0, "change": 0.1})
    d = s.beside(t, share, cover)
    assert d["ticker"].tolist() == ["BRK.B", "RTX"] and np.isnan(d["cover"].tolist()[0]) and d["cover"].tolist()[1] == 2.0


def test_the_fetch_and_the_read_are_two_commands(tmp_path, monkeypatch, capsys):
    ours, index = _table(0.0), _table(0.0, 4)
    monkeypatch.setattr(s.dr, "table", lambda folder: (ours, {}))
    monkeypatch.setattr(s.ia, "table", lambda a, b: (index, []))
    seen = []
    monkeypatch.setattr(s, "fetch", lambda folder, days, url, read, names, get, pause, log: seen.append((folder.name, len(days), len(names))) or (len(days), 0))
    common = [str(tmp_path), "--ours", "a", "--index", "b"]
    assert s.main([*common, "--fetch"]) == 0 and "sales: " in capsys.readouterr().out
    assert [x[0] for x in seen] == ["interest", "sales"] and 205 < seen[0][1] < 215 and seen[1][1] == len(s.sessions()) and seen[0][2] == 30
    monkeypatch.setattr(s, "shares", lambda *a: None)
    monkeypatch.setattr(s, "covers", lambda *a: None)
    monkeypatch.setattr(s, "beside", lambda t, a, b: t)
    monkeypatch.setattr(s.archive, "producer", lambda *a, **k: {"commit": "x"})
    assert s.main(common) == 0 and set(json.loads((tmp_path / "short_sellers.json").read_text())) == {"producer", "days without a file", "the index as it was", "our own list"}
