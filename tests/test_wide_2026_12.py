"""S35 (vault 2026-12-23-apex-s35-a-wide-list-with-the-days-order-preregistration.md): the wide book's names, order and prices on cases
with a known answer."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import wide_2026_12 as wd

KNOWN = wd.dr.KNOWN


def _names(days, tickers, sector="Technology", **kw):
    d = pd.DataFrame([(x, t) for x in days for t in tickers], columns=["date", "ticker"]).assign(sector=sector, score=0.5, ours=False, **kw)
    for k in KNOWN:
        d[k] = d["ticker"].map({t: float(i) for i, t in enumerate(tickers)})
    return d


def test_the_order_is_taken_among_the_arm_s_own_names(monkeypatch):
    monkeypatch.setattr(wd, "DEPTH", 3)
    d = _names(["2020-01-02", "2020-01-03"], [f"N{k}" for k in range(8)])
    weights = {"2019-2022": dict.fromkeys(KNOWN, 1.0)}
    got = wd.the_days_order(d, weights)
    assert [c["ticker"] for c in got["2020-01-03"]] == ["N7", "N6", "N5"] and got["2020-01-03"][0]["signal_score"] == 1.0
    few = wd.the_days_order(d[d["ticker"].isin(["N1", "N2", "N3", "N4"])], weights)["2020-01-02"]
    assert [(c["ticker"], c["signal_score"]) for c in few] == [("N4", 1.0), ("N3", 0.75), ("N2", 0.5)]
    assert wd.the_days_order(d, {"2023-2026": dict.fromkeys(KNOWN, 1.0)}) == {}                  # no weights for the year, no order


def test_monday_s_book_takes_the_names_over_the_bar_by_today_s_score():
    d = _names(["2020-01-02"], ["A", "B", "C"])
    d["score"] = [0.59, 0.60, 0.80]
    assert [(c["ticker"], c["signal_score"]) for c in wd.over_the_bar(d, 0.60)["2020-01-02"]] == [("B", 0.60), ("C", 0.80)]


def test_a_hundred_by_chance_is_another_hundred_each_quarter_and_each_draw_and_the_same_when_asked_again(monkeypatch):
    monkeypatch.setattr(wd.nm, "LIST", 5)
    d = _names(["2020-01-02", "2020-02-03", "2020-04-01"], [f"N{k:02d}" for k in range(40)])
    d = d[~((d["ticker"] == "N39") & (d["date"] == "2020-01-02"))]                                 # comes in later in the quarter
    one, again, two = wd.by_chance(d, 1), wd.by_chance(d, 1), wd.by_chance(d, 2)
    assert sorted(one) == ["2020-01-02", "2020-04-01"] and all(len(v) == 5 for v in one.values()) and one == again
    assert one["2020-01-02"] != one["2020-04-01"] and one != two and "N39" not in one["2020-01-02"]


def test_the_book_is_asked_from_the_lists_and_from_nowhere_else(monkeypatch):
    ef = pytest.importorskip("backend.backtest.engine_fast")
    plain = ef._get_candidates_from_cache
    by_day = wd.over_the_bar(_names(["2020-01-02"], ["A"]), 0.0)
    with wd.asked(by_day):
        got = ef._get_candidates_from_cache({}, {}, {}, {}, "2020-01-02", 0.0, 0.0, None)
        got[0]["signal_score"] = 9.0
        assert ef._get_candidates_from_cache({}, {}, {}, {}, "2020-01-02", 0.0, 0.0, None)[0]["signal_score"] == 0.5      # a copy each time
        assert ef._get_candidates_from_cache({}, {}, {}, {}, "2020-01-03", 0.0, 0.0, None) == []
    assert ef._get_candidates_from_cache is plain


def test_a_name_that_left_keeps_its_last_price_and_a_stopped_bank_is_worth_nothing():
    days = [d.date() for d in pd.bdate_range("2023-03-06", "2023-03-17")]
    rows = [(t, d.isoformat(), 10.0, 11.0, 9.0, 10.0 + i, 1000) for t, n in (("SIVB", 4), ("MERGED", 5), ("STAYS", 10)) for i, d in enumerate(days[:n])]
    bars = pd.DataFrame(rows, columns=["ticker", "date", "Open", "High", "Low", "Close", "Volume"])
    pre = {"trading_days": days, "price_cache": {("SPY", "2023-03-06"): 400.0}, "ohlc_cache": {}, "ticker_sector": {"STAYS": "Technology"}}
    got = wd.with_the_others(pre, bars, {"SIVB": "Financials", "MERGED": "Energy", "STAYS": "Other"})
    p = got["price_cache"]
    assert p["SIVB", "2023-03-09"] == 13.0 and p["SIVB", "2023-03-10"] == p["SIVB", "2023-03-17"] == wd.NOTHING
    assert p["MERGED", "2023-03-10"] == 14.0 == p["MERGED", "2023-03-17"] and p["SPY", "2023-03-06"] == 400.0
    assert ("MERGED", "2023-03-13") not in got["ohlc_cache"] and ("STAYS", "2023-03-17") in got["ohlc_cache"]
    assert got["ticker_sector"] == {"SIVB": "Financials", "MERGED": "Energy", "STAYS": "Technology"} and list(pre["price_cache"]) == [("SPY", "2023-03-06")]


def test_everybody_is_a_member_that_day_in_a_sector_demo_opens(monkeypatch, tmp_path):
    outside = _names(["2018-01-02"], ["XOM2", "BANK", "SOAP"]).drop(columns=["sector", "ours"])
    roster = _names(["2016-06-01", "2018-01-01", "2018-01-02"], ["META", "ASML"]).drop(columns="ours")     # there before the others are
    monkeypatch.setattr(wd.ia, "table", lambda index, s30: (outside, []))
    monkeypatch.setattr(wd.dr, "table", lambda s30, unfinished=False: (roster, {}))
    monkeypatch.setattr(wd.ia, "members", lambda p: [("2010-01-01", frozenset({"XOM2", "BANK", "SOAP", "FB"}))])
    monkeypatch.setattr(wd.ia, "sectors", lambda p: {"XOM2": "Energy", "BANK": "Financials", "SOAP": "ConsumerStaples"})
    d, was = wd.everybody(tmp_path, tmp_path)
    assert dict(zip(d["ticker"], d["ours"])) == {"XOM2": False, "SOAP": False, "META": True} and set(d["date"]) == {"2018-01-02"}
    assert "META" in was["2018-01-02"] and "ASML" not in was["2018-01-02"]


def test_the_first_step_adds_three_whole_sectors_to_each_draw_s_hundred(monkeypatch, tmp_path):
    days = ["2020-01-02", "2020-01-03"]
    d = pd.concat([_names(days, [f"T{k}" for k in range(8)]), _names(days, ["U0", "U1"], sector="Utilities"), _names(days, ["E0"], sector="Energy")], ignore_index=True)
    monkeypatch.setattr(wd.nm, "LIST", 4)
    monkeypatch.setattr(wd, "everybody", lambda s30, index: (d, {}))
    monkeypatch.setattr(wd, "WINDOWS", ())
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"2019-2022": dict.fromkeys(KNOWN, 1.0)}}}))
    monkeypatch.setattr(wd.pd, "read_parquet", lambda *a, **k: pd.DataFrame({"date": days}))
    monkeypatch.setattr(wd.ia, "sectors", lambda p: {})
    monkeypatch.setattr(wd.archive, "producer", lambda why: {})
    seen = {}
    plain = wd.the_days_order
    monkeypatch.setattr(wd, "the_days_order", lambda x, w: seen.setdefault(len(seen), set(x["ticker"])) and plain(x, w))
    wd.run_all(tmp_path, tmp_path, tmp_path, tmp_path, 1, lambda m: None, step=True)
    lists = list(seen.values())
    assert lists[0] == set(d["ticker"]) and len(lists) == 1 + 2 * len(wd.rb.DRAWS)
    for hundred, more in zip(lists[1:6], lists[6:]):
        assert len(hundred) == 4 and more == hundred | {"U0", "U1"}
    assert wd.STEP_AGAINST[0] == (wd.THREE_MORE, wd.CHANCE_100)


def test_growth_is_a_year_s_and_books_run_apart_are_not_read_as_one(tmp_path):
    runs = {"OOS": [{"arm": "x", "returns": [0.001] * 252}], "IS": [{"arm": "x", "returns": [0.0] * 252}, {"arm": "y", "returns": [0.5]}]}
    assert wd.growth(runs, "x") == pytest.approx(np.expm1(np.log1p(0.001) * 126))
    for w, c in zip(wd.WINDOWS, "ab"):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": c}, "books": []}))
    with pytest.raises(ValueError, match="more than one commit"):
        wd.read(tmp_path)
    assert wd.ARMS == ("the whole index", "a hundred by chance", "the hundred largest", "today's roster", "the whole index, demo from Monday") and date(2017, 1, 3).isoformat() == wd.ia.FROM
