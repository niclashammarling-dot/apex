"""S39, part 1: the short sellers in the years they have not been asked (vault 2026-12-23-apex-s39-the-short-sellers-in-years-not-asked-
and-in-the-days-order-preregistration.md; backend/backtest/short_years_2026_12.py)."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import short_years_2026_12 as y

HEAD = "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market\n"


def _file(day, rows):
    d = day.replace("-", "")
    return HEAD + "".join(f"{d}|{n}|{a}|0|{b}|Q\n" for n, a, b in rows) + f"{len(rows)}\n"


# ── the short sales ───────────────────────────────────────────────────────────

def test_the_facilities_are_added_and_nothing_stands_without_nasdaqs():
    day = "2012-01-03"
    d = y.summed({"FNSQ": _file(day, [("A", 10, 40), ("B", 1, 2)]), "FNYX": _file(day, [("A", 5, 10)]), "FNRA": HEAD + "0\n"}, day)
    assert d.loc["A"].tolist() == [15.0, 50.0] and d.loc["B"].tolist() == [1.0, 2.0]
    assert y.summed({"FNSQ": _file(day, [("A", 10, 40)]), "FNYX": None, "FNRA": HEAD}, day).loc["A"].tolist() == [10.0, 40.0]
    assert y.summed({"FNSQ": None, "FNYX": _file(day, [("A", 5, 10)])}, day) is None


def test_a_file_without_its_first_line_is_read_by_its_columns():
    old = "20101122|A|10|40|Q\r\n20101122|B|1|2|Q\r\n1\r\n"                                       # its count is one short, as the real one's
    d = y.summed({"FNSQ": old, "FNYX": _file("2010-11-22", [("A", 5, 10)])}, "2010-11-22")
    assert d.loc["A"].tolist() == [15.0, 50.0] and d.loc["B"].tolist() == [1.0, 2.0] and y.with_head(HEAD) == HEAD and y.with_head("<html>") == "<html>"
    with pytest.raises(ValueError, match="another day"):
        y.summed({"FNSQ": old}, "2010-11-23")
    with pytest.raises(ValueError, match="2 rows where the file tells of 7"):
        y.summed({"FNSQ": old.replace("\n1\r", "\n7\r")}, "2010-11-22")


def test_finras_own_facility_is_asked_only_while_it_had_files(tmp_path):
    asked = []

    def get(url):
        asked.append(url.rsplit("/", 1)[1])
        day = url[-12:-4]
        return None if day == "20140103" else _file(f"{day[:4]}-{day[4:6]}-{day[6:]}", [("A", 1, 2), ("NOT", 1, 2)])
    assert y.fetch(tmp_path / "sales", ["2013-12-31", "2014-01-02", "2014-01-03"], {"A"}, get, 0, print) == (2, 1)
    assert asked == ["FNSQshvol20131231.txt", "FNYXshvol20131231.txt", "FNRAshvol20131231.txt", "FNSQshvol20140102.txt", "FNYXshvol20140102.txt", "FNSQshvol20140103.txt", "FNYXshvol20140103.txt"]
    assert (tmp_path / "sales" / "2013-12-31.csv").read_text() == "name,short,traded\nA,3.0,6.0\n" and (tmp_path / "sales" / "2014-01-03.none").exists()
    assert y.fetch(tmp_path / "sales", ["2013-12-31", "2014-01-03"], {"A"}, get, 0, print) == (0, 0) and len(asked) == 7


def test_a_faulty_file_is_told_and_passed_by_and_many_stop_the_run(tmp_path, monkeypatch):
    twice = _file("2010-12-13", [("A", 1, 2)]).strip() + "\n" + _file("2010-12-13", [("A", 1, 2)])
    told = []
    assert y.fetch(tmp_path / "sales", ["2010-12-13"], {"A"}, lambda url: twice, 0, told.append) == (0, 1)
    assert "where the file tells of 1" in told[0] and (tmp_path / "sales" / "2010-12-13.none").read_text() == told[0]
    monkeypatch.setattr(y, "FAULTY", 1)
    with pytest.raises(RuntimeError, match="more than 1 faulty"):
        y.fetch(tmp_path / "sales", ["2010-12-14"], {"A"}, lambda url: "x|y\nz", 0, told.append)


def test_the_years_end_where_the_consolidated_file_begins_and_the_control_runs_past_it(tmp_path):
    days = y.sessions()
    assert (days[0], days[-y.BOTH - 1], days[-y.BOTH]) == ("2009-08-03", "2018-07-31", "2018-08-01") and len(days) == 2265 + y.BOTH
    for f in ("parts", "whole"):
        (tmp_path / f).mkdir()
        for d in days[-y.BOTH:]:
            (tmp_path / f / f"{d}.csv").write_text("name,short,traded\nA,3.0,6.0\nB,1.0,2.0\n")
    assert y.the_control(tmp_path / "parts", tmp_path / "whole", days) == 2 * y.BOTH
    (tmp_path / "parts" / f"{days[-1]}.csv").write_text("name,short,traded\nA,3.0,9.0\nB,1.0,2.0\n")
    with pytest.raises(RuntimeError, match="do not add up"):
        y.the_control(tmp_path / "parts", tmp_path / "whole", days)


# ── the trades ────────────────────────────────────────────────────────────────

def test_todays_index_is_asked_for_in_turns_and_by_yahoos_names(monkeypatch):
    import yfinance as yf
    asked = []
    index = pd.DatetimeIndex(["2009-01-02", "2009-01-05"])

    def download(tickers, **k):
        asked.append((tickers, k["start"], k["end"]))
        parts = {t: pd.DataFrame({"Open": [1.0, 2.0], "High": 1.0, "Low": 1.0, "Close": [1.0, np.nan], "Volume": 5}, index=index) for t in tickers if t != "NONE"}
        return pd.concat(parts, axis=1) if parts else pd.DataFrame(columns=pd.MultiIndex.from_tuples([("NONE", "Close")]))
    monkeypatch.setattr(yf, "download", download)
    names = [*(f"N{k:02d}" for k in range(40)), "BRK.B", "NONE"]
    b = y.prices(names, lambda m: None)
    assert [len(a[0]) for a in asked] == [40, 2] and "BRK-B" in asked[1][0] and asked[0][1:] == tuple(y.PRICES)
    assert set(b["ticker"]) == set(names) - {"NONE"} and len(b) == 41 and list(b) == ["Open", "High", "Low", "Close", "Volume", "ticker", "date"] and b["date"].unique().tolist() == ["2009-01-02"]
    with pytest.raises(RuntimeError, match="answered for 0 of 1"):
        y.prices(["NONE", "BRK.B"][:1], lambda m: None)


def test_the_trades_are_made_for_the_names_that_are_not_ours(monkeypatch, tmp_path):
    from backend.backtest import excluded_sectors_2026_12 as ex
    (tmp_path / "s30").mkdir()
    (tmp_path / "ix").mkdir()
    (tmp_path / "s30" / "runs_IS.json").write_text(json.dumps({"ticker_sector": {"AAPL": "Technology", "BF-B": "ConsumerStaples"}, "sector_etf": {"Technology": "XLK"}}))
    (tmp_path / "ix" / "current.csv").write_text("Symbol,GICS Sector,GICS Sub-Industry\nAAPL,Information Technology,x\nBF.B,Consumer Staples,x\nGOOG,Communication Services,x\nMMM,Industrials,x\n")
    seen = []
    monkeypatch.setattr(y, "prices", lambda names, log: seen.append(names) or pd.DataFrame({"ticker": names, "date": "2012-01-03", "Close": 1.0}))
    days = [d.date() for d in pd.bdate_range("2009-07-01", "2017-02-01")]
    market = pd.concat({"SPY": pd.DataFrame({"Close": [1.0]}, index=pd.DatetimeIndex(["2012-01-03"])), "XLK": pd.DataFrame({"Close": [1.0]}, index=pd.DatetimeIndex(["2012-01-03"]))}, axis=1)
    monkeypatch.setattr(y.rb, "_prepare", lambda w, outdir: {"raw_data": market, "trading_days": days, "vix_cache": {}})
    monkeypatch.setattr(y.rb, "files", lambda: ({"take_profit_pct": 0.06, "stop_loss_pct": 0.08, "profit_lock_trigger_pct": 0.04, "profit_lock_trail_pct": 0.01, "max_hold_days": 25}, {}))
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [job(j) for j in jobs])
    monkeypatch.setattr(y.ia, "_chunk_job", lambda names: [(n, y.ia._SHARED["days"][0].isoformat(), *[0.5] * (len(y.ia.COLUMNS) - 2)) for n in names])
    y.make_trades(tmp_path, tmp_path / "s30", tmp_path / "ix", 1, lambda m: None)
    assert seen == [["MMM"]] and [pd.read_parquet(tmp_path / f"trades_{w}.parquet")["date"].tolist() for w in y.OLD] == [["2009-08-03"], ["2012-01-03"], ["2015-01-02"]]
    assert y.ia._SHARED["vix_max"] > 1e9 and y.ia._SHARED["exits"] == {"tp": 0.06, "sl": 0.08, "pl": [0.04, 0.01], "tdays": 25}


# ── the read ──────────────────────────────────────────────────────────────────

def _trades(days, names, gain, seed=1):
    rng = np.random.default_rng(seed)
    t = pd.DataFrame([(d, n, rng.uniform(0.2, 0.7)) for d in days for n in names], columns=["date", "ticker", "share"])
    t["pnl"] = rng.normal(0.004, 0.03, len(t)) - gain * (t["share"] - 0.45) / 0.25
    return t.assign(reason="TP")


def test_only_the_nine_years_are_read_and_each_list_by_itself():
    days = [d.date().isoformat() for d in pd.bdate_range("2009-01-02", "2019-06-01")][::8]
    names = [f"N{k:02d}" for k in range(30)]
    outside, ours = _trades(days, names, 0.01), _trades(days, [f"O{k:02d}" for k in range(30)], 0.0, 2)
    share = pd.concat([outside, ours]).assign(name=lambda x: x["ticker"])[["date", "name", "share"]]
    r = y.read(outside.drop(columns="share"), ours.drop(columns="share"), share)
    one = r["1, outside our list"]
    assert one["from"] >= y.FROM and one["to"] <= y.TO and one["the least sold short less the most"]["gain a trade"] == pytest.approx(0.016, abs=0.004) and one["the least sold short less the most"]["odds of 100"] >= 99
    assert abs(r["2, our own list"]["the least sold short less the most"]["gain a trade"]) < 0.004 and r["beside: of it from 2017 on, those that left with them"]["from"] >= "2017-01-03"


def test_the_three_commands(tmp_path, monkeypatch, capsys):
    (tmp_path / "ix").mkdir()
    (tmp_path / "ix" / "current.csv").write_text("Symbol\nMMM\nBRK.B\n")
    t = _trades(["2017-06-01"], ["AAPL"], 0.0)
    monkeypatch.setattr(y.ia, "table", lambda a, b: (t, []))
    monkeypatch.setattr(y.dr, "table", lambda a: (t, {}))
    seen = []
    monkeypatch.setattr(y, "fetch", lambda folder, days, names, get, pause, log: seen.append((len(days), names)) or (1, 0))
    monkeypatch.setattr(y, "make_trades", lambda *a: seen.append("trades"))
    common = [str(tmp_path), "--ours", "o", "--index", str(tmp_path / "ix")]
    assert y.main([*common, "--sales"]) == 0 and seen == [(2270, {"MMM", "BRKB", "AAPL"})] and y.main([*common, "--trades"]) == 0 and seen[1] == "trades"
    with pytest.raises(SystemExit):
        y.main(common)
    monkeypatch.setattr(y, "the_control", lambda *a: 7)
    monkeypatch.setattr(y.s5, "shares", lambda *a: None)
    monkeypatch.setattr(y.pd, "read_parquet", lambda f: t)
    monkeypatch.setattr(y, "read", lambda outside, ours, share: {"rows": len(outside)})
    monkeypatch.setattr(y.archive, "producer", lambda *a, **k: {"commit": "x"})
    assert y.main([*common, "--whole", "w"]) == 0
    r = json.loads((tmp_path / "short_years.json").read_text())
    assert r["names and days the control held on"] == 7 and r["rows"] == 4                                                  # three windows from Yahoo and the index's own from 2017
