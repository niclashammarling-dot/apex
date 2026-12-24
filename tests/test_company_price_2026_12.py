"""S49 (backend/backtest/company_price_2026_12.py; vault 2026-12-24-apex-s49-…): what a company costs is its last told count of shares times the
day's price with the split since taken out, and nothing is known before the session after it was filed."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import company_price_2026_12 as cp

QUARTERS = [("2018-03-31", "2018-05-01"), ("2018-06-30", "2018-08-01"), ("2018-09-30", "2018-11-01"), ("2018-12-31", "2019-02-15"), ("2019-03-31", "2019-05-01"), ("2019-06-30", "2019-08-01")]


def _start(end, days):
    return (pd.Timestamp(end) - pd.Timedelta(days=days)).date().isoformat()


def _figures(split=1.0, bought_back=0.02):
    """A company that earns 100 a quarter, puts 20 of its 120 cash into plant, buys 2 % of its shares a year back and grows a tenth."""
    old = {"net income": [], "cash": [], "assets": []}
    new = {k: [] for k in cp.CONCEPTS}
    for k, (end, filed) in enumerate(QUARTERS):
        n = k % 4 + 1
        for name, v in (("net income", 100.0), ("cash", 120.0)):
            old[name].append([_start(end, 90 * n + n), end, v * n, filed])
        new[cp.PLANT].append([_start(end, 90 * n + n), end, 20.0 * n, filed])
        old["assets"].append([None, end, 1000.0 * 1.1 ** (k / 4), filed])
        new["diluted"].append([_start(end, 90), end, 50.0 * (1 - bought_back) ** (k / 4) * (split if filed >= "2019-04-01" else 1.0), filed])
    # last year's own twelve months, as the yearly report tells them
    for name, v in (("net income", 400.0), ("cash", 480.0)):
        old[name].append([_start("2017-12-31", 364), "2017-12-31", v, "2018-02-15"])
    new[cp.PLANT].append([_start("2017-12-31", 364), "2017-12-31", 80.0, "2018-02-15"])
    return old, new


def test_a_year_of_earnings_the_cash_left_and_the_shares_against_a_year_before():
    old, new = _figures()
    c = cp.of_company(old, new, pd.Series(1.0, index=["2016-01-04"])).set_index("end")
    whole = c.loc["2018-12-31"]
    assert whole["earned"] == 400 and whole["free"] == 400 and whole["count"] == pytest.approx(50 * 0.98 ** 0.75) and np.isnan(whole[cp.FEWER])
    later = c.loc["2019-03-31"]
    assert later[cp.FEWER] == pytest.approx(0.02) and later[cp.SLOW] == pytest.approx(-0.1) and later["filed"] == "2019-05-01"


def test_a_split_is_neither_new_shares_nor_a_cheaper_company():
    old, new = _figures(split=4.0)
    factor = pd.Series([4.0, 1.0], index=["2016-01-04", "2019-04-01"])                                # one share of before is four of today's
    c = cp.of_company(old, new, factor).set_index("end")
    assert c.loc["2019-03-31", cp.FEWER] == pytest.approx(0.02) and c.loc["2018-12-31", "count"] == pytest.approx(4 * 50 * 0.98 ** 0.75)
    price = pd.DataFrame({"date": ["2019-03-04", "2019-06-03"], "company": "A.B", "split": [10.0, 10.0], "paid": [40.0, 10.0]})
    d = cp.beside(pd.DataFrame({"date": ["2019-03-04", "2019-06-03"], "ticker": "A-B"}), {"A.B": c.reset_index()}, price)
    assert d[cp.EARNINGS].tolist() == pytest.approx([400 / (2000 * 0.98 ** 0.75), 400 / (4 * 49 * 10)]) and d[cp.FREE].notna().all()


def test_a_figure_is_known_the_session_after_it_was_filed_and_grows_old():
    old, new = _figures()
    c = cp.of_company(old, new, pd.Series(1.0, index=["2016-01-04"]))
    days = ["2019-08-01", "2019-08-02", "2020-01-17"]
    d = cp.beside(pd.DataFrame({"date": days, "ticker": "A"}), {"A": c}, pd.DataFrame({"date": days, "company": "A", "split": 10.0, "paid": 10.0}))
    assert d["end"].tolist() == ["2019-03-31", "2019-06-30", "2019-06-30"] and d[cp.FEWER].notna().tolist() == [True, True, False]
    odd = cp.beside(pd.DataFrame({"date": days[:1], "ticker": "A"}), {"A": c.assign(count=0.05)}, pd.DataFrame({"date": days, "company": "A", "split": 10.0, "paid": 10.0}))
    assert np.isnan(odd[cp.EARNINGS].iloc[0]) and odd[cp.FEWER].notna().all()                         # a count told in another unit: no price, the change stands


def test_each_period_is_kept_as_first_filed_and_nothing_filed_later():
    unit = [{"start": "2018-01-01", "end": "2018-03-31", "val": 10, "filed": "2018-05-01", "form": "10-Q"}, {"start": "2018-01-01", "end": "2018-03-31", "val": 40, "filed": "2019-05-01", "form": "10-Q"},
            {"start": "2026-07-01", "end": "2026-09-30", "val": 9, "filed": "2026-11-01", "form": "10-Q"}, {"start": "2018-01-01", "end": "2018-03-31", "val": 7, "filed": "2018-04-01", "form": "8-K"}]
    got = cp.kept({"facts": {"us-gaap": {"WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": unit}}}}})
    assert got["diluted"] == [["2018-01-01", "2018-03-31", 10, "2018-05-01"]] and got[cp.PLANT] == [] and set(got) == set(cp.CONCEPTS)


def test_the_closes_are_asked_for_twice_page_by_page_and_a_company_once(tmp_path):
    asked = []

    def page(names, adjustment, token, headers):
        asked.append((len(names), adjustment, token))
        return {"bars": {names[0]: [{"t": "2020-01-02T05:00:00Z", "c": 4.0 if adjustment == "raw" else 1.0}]}, "next_page_token": "n" if token is None and len(names) == 50 else None}
    got = cp.closes([f"N{n}" for n in range(60)], {}, page, 0, lambda m: None)
    assert asked == [(50, "raw", None), (50, "raw", "n"), (10, "raw", None), (50, "split", None), (50, "split", "n"), (10, "split", None)] and (got["paid"] / got["split"]).eq(4).all()
    seen = []
    for _ in range(2):
        cp.fetch(tmp_path, {"A": 1, "B": 2}, lambda url: seen.append(url) or {}, 0, lambda m: None)
    assert len(seen) == 2 and json.loads((tmp_path / "A.json").read_text())["diluted"] == []
    with pytest.raises(SystemExit):
        cp.main([str(tmp_path), "--index", str(tmp_path)])


def _names(effect, seed=3):
    rng = np.random.default_rng(seed)
    days = [d.date().isoformat() for d in pd.bdate_range("2017-01-04", periods=700)]
    d = pd.DataFrame([(x, f"N{n:02d}", f"S{n % 4}") for x in days for n in range(60)], columns=["date", "ticker", "sector"])
    looks = {k: rng.normal(0, 1, len(d)) for k in (*cp.FOUR, cp.SHORT, cp.SOUND)}
    d = d.assign(**looks)
    d[cp.ALL] = d.groupby("date")[list(looks)].rank(pct=True).mean(axis=1)
    price = {k: rng.normal(0, 1, len(d)) for k in (*cp.dr.LOOKS, "volatility")}
    return d.assign(pnl=rng.normal(0, 0.05, len(d)) + effect * (d[cp.ALL] - 0.5), **{f"next {cp.QUARTER}": rng.normal(0, 0.1, len(d))}, **price)


def test_what_is_planted_in_all_of_them_is_found_and_nothing_else():
    d = _names(0.08)
    r = cp.of_list(d, d)
    assert r["demo's trades"][cp.ALL]["odds of 100"] == 100 and r["beside: all of them, within the sector"]["odds of 100"] == 100 and r["beside: all of them, price's looks taken out"]["odds of 100"] == 100
    assert cp.answer(r, r) == "into the day's order beside S30's score, in whole books"
    n = cp.of_list(_names(0.0), _names(0.0))
    weak = json.loads(json.dumps(n))
    for where in ("demo's trades", "over a quarter"):
        for k in (*cp.FOUR, cp.ALL):
            weak[where][k]["of the looks taken together"] = 50
    assert cp.answer(weak, n).startswith("what is public and slow")
    weak["over a quarter"][cp.FEWER]["of the looks taken together"] = 95
    assert cp.answer(weak, weak).startswith("asked further") or n["over a quarter"][cp.FEWER]["odds of 100"] < 60


def test_six_places_make_one_when_four_are_known(monkeypatch):
    d = pd.DataFrame([("2017-05-02", t, *v) for t, v in {"A": (1, 1, 1, 1), "B": (2, 2, np.nan, np.nan), "C": (3, 3, 3, 3)}.items()], columns=["date", "ticker", *cp.FOUR]).astype(dict.fromkeys(cp.FOUR, float))
    season = pd.DataFrame({"A": [0.5], "B": [0.4], "C": [0.3]}, index=pd.Index(["2017-05-02"], name="date"))
    monkeypatch.setattr(cp.qu, "beside", lambda e, sound: e.assign(**{cp.qu.ALL: [0.1, np.nan, 0.9]}))
    e = cp.together(d, season, {}).set_index("ticker")
    assert np.isnan(e.loc["B", cp.ALL]) and e.loc["C", cp.ALL] == 1.0 and e.loc["A", cp.ALL] < 0.5
