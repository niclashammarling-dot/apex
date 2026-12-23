"""S6: quality (backend/backtest/quality_2026_12.py; vault 2026-12-24-apex-s6-…): four quarters made from what a report tells, nothing known
before the day after it was filed, and a mended figure left where it was first."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import quality_2026_12 as q


def _f(start, end, val, filed, form="10-Q"):
    return {**({"start": start} if start else {}), "end": end, "val": val, "filed": filed, "form": form}


# A company whose year is the calendar's: 400 in 2019, then 90, 200 and 330 so far in 2020; 80, 170 and 280 so far in 2019.
FLOW = [_f("2019-01-01", "2019-03-31", 80, "2019-05-01"), _f("2019-01-01", "2019-06-30", 170, "2019-08-01"), _f("2019-01-01", "2019-12-31", 400, "2020-02-20", "10-K"),
        _f("2020-01-01", "2020-03-31", 90, "2020-05-01"), _f("2020-04-01", "2020-06-30", 110, "2020-08-01"), _f("2020-01-01", "2020-06-30", 200, "2020-08-01"),
        _f("2019-01-01", "2019-06-30", 999, "2020-08-01"), _f("2019-01-01", "2019-12-31", 401, "2021-02-20", "10-K"), _f("2020-01-01", "2020-03-31", 5, "2020-04-01", "8-K")]
STOCK = [_f(None, "2019-12-31", 1000, "2020-02-20", "10-K"), _f(None, "2020-03-31", 1100, "2020-05-01"), _f(None, "2020-06-30", 1000, "2020-08-01"), _f(None, "2018-12-31", 700, "2020-02-20", "10-K")]


def _facts(**more):
    return {"facts": {"us-gaap": {k: {"units": {"USD": v}} for k, v in {"OperatingIncomeLoss": FLOW, "ProfitLoss": FLOW, "Assets": STOCK, "StockholdersEquity": STOCK[:2], **more}.items()}}}


def test_each_period_is_kept_as_it_was_first_filed_and_only_from_the_companys_reports():
    k = q.kept(_facts())
    assert ["2019-01-01", "2019-06-30", 170, "2019-08-01"] in k["operating income"] and not any(r[2] in (999, 401, 5) for r in k["operating income"])
    assert k["net income"] == k["operating income"] and k["gross profit"] == [] and k["assets"][0] == [None, "2018-12-31", 700, "2020-02-20"]                   # the second name stands in for the first
    late = q.kept(_facts(GrossProfit=[_f("2026-07-01", "2026-09-30", 1, "2026-10-29")]))
    assert late["gross profit"] == []                                                                       # filed after the last day the trades reach


def test_four_quarters_are_the_year_and_what_has_been_added_since():
    rows = q.kept(_facts())["operating income"]
    assert q.four_quarters(rows, "2019-12-31", "2020-02-20") == 400 and q.four_quarters(rows, "2020-03-31", "2020-05-01") == 400 + 90 - 80 and q.four_quarters(rows, "2020-06-30", "2020-08-01") == 400 + 200 - 170
    assert q.four_quarters(rows, "2020-06-30", "2020-07-31") is None and q.four_quarters(rows, "2019-03-31", "2020-02-20") is None                               # not filed yet; no year behind it


def test_a_quarter_gives_its_measures_and_an_old_one_told_again_none():
    d = q.of_company(q.kept(_facts(NetCashProvidedByUsedInOperatingActivities=[{**r, "val": 2 * r["val"]} for r in FLOW])))
    assert d["end"].tolist() == ["2019-12-31", "2020-03-31", "2020-06-30"] and d["filed"].tolist() == ["2020-02-20", "2020-05-01", "2020-08-01"]                  # 2018's was told a year late
    assert d[q.EARNS].tolist() == pytest.approx([0.4, 410 / 1100, 0.43]) and d[q.CASH].iloc[0] == pytest.approx(0.4) and np.isnan(d[q.OWNERS].iloc[2])            # no equity told that quarter
    assert d[q.GROSS].isna().all() and d[q.CHANGE].isna().all() and q.of_company({k: [] for k in q.CONCEPTS}).empty


def test_a_trade_knows_what_was_filed_before_its_day_and_nothing_too_old():
    c = q.of_company(q.kept(_facts()))
    t = pd.DataFrame({"date": ["2020-05-01", "2020-05-04", "2020-08-03", "2021-01-19", "2021-03-01"], "ticker": "BRK-B", "pnl": 0.0, "reason": "TP"})
    d = q.beside(t, {"BRK.B": c, "NONE": c.iloc[:0]})
    assert d["date"].tolist() == ["2020-05-01", "2020-05-04", "2020-08-03"] and d["end"].tolist() == ["2019-12-31", "2020-03-31", "2020-06-30"]                       # on the day itself the older one; after 200 days nothing
    assert d[q.ALL].tolist()[:2] == [1.0, 1.0] and np.isnan(d[q.ALL].iloc[2])                                     # one of three told is too few


def _trades(effect):
    rng = np.random.default_rng(1)
    days = [x.date().isoformat() for x in pd.bdate_range("2019-01-02", periods=400)]
    d = pd.DataFrame([(day, f"N{n:02d}", f"S{n % 5}", rng.normal(0.004 + effect * (n >= 40), 0.02)) for day in days for n in range(50)], columns=["date", "ticker", "sector", "pnl"])
    n = d["ticker"].str[1:].astype(int)
    return d.assign(**{m: n / 100 + 0.001 * k for k, m in enumerate((*q.THREE, q.ALL, q.GROSS))}, **{q.CHANGE: rng.normal(0, 1, len(d))}, **{x: rng.normal(0, 1, len(d)) for x in (*q.dr.LOOKS, "volatility")})


def test_a_planted_quality_is_found_and_the_table_answers():
    r = q.of_list(_trades(0.01))
    assert r["4, all three"]["mean"] == pytest.approx(0.01, abs=0.002) and r["4, all three"]["of the looks taken together"] >= 99 and r["beside: all three, price's looks taken out"]["odds of 100"] >= 99 and r["beside: the change in a year"]["odds of 100"] < 99
    none = q.of_list(_trades(0.0))
    assert q.answer(r, r) == "asked in the day's order, in books" and q.answer(none, r) == "discarded for trades of weeks"
    assert q.answer({**none, "2, net income over equity": r["2, net income over equity"]}, r) == "asked in the day's order, in books: ['2, net income over equity']"
    few = _trades(0.0)
    assert q.within_sector(few[few["ticker"] < "N10"], q.ALL).isna().all() and q.within_sector(few, q.ALL).max() == 1.0


def test_a_company_is_asked_for_once(tmp_path):
    (tmp_path / "current.csv").write_text("Symbol,CIK\nBRK.B,0001067983\nNEW,7\n")
    asked = []

    def get(url):
        asked.append(url)
        return _facts()
    n = q.numbers(tmp_path)
    assert n == {"BRK.B": 1067983, "NEW": 7} and q.fetch(tmp_path / "facts", n, get, 0, print) == 2 and q.fetch(tmp_path / "facts", n, get, 0, print) == 0
    assert asked[0].endswith("CIK0001067983.json") and json.loads((tmp_path / "facts" / "NEW.json").read_text())["assets"][0][2] == 700
