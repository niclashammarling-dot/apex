"""S46: what pays over a quarter (backend/backtest/quarter_2026_12.py; vault 2026-12-24-apex-s46-…)."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import quarter_2026_12 as qt

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=700)]


def test_a_name_that_leaves_earns_to_its_last_close_and_one_that_is_stopped_loses_all():
    c = pd.DataFrame({"A": [100.0, 101, 102, 103, 104], "GONE": [50.0, 55, np.nan, np.nan, np.nan], "SIVB": [200.0, 180, np.nan, np.nan, np.nan]}, index=DAYS[:5])
    a = qt.ahead(c, 2)
    assert a["A"].tolist()[:3] == pytest.approx([0.02, 103 / 101 - 1, 104 / 102 - 1]) and a["A"].iloc[3:].isna().all()                       # the data's own end cuts the last two
    assert a["GONE"].tolist()[:2] == pytest.approx([0.10, 0.0]) and a["GONE"].iloc[2:].isna().all() and a["SIVB"].iloc[0] < -0.99
    assert qt.long(a, "x").columns.tolist() == ["date", "ticker", "x"]


def _world(effect):
    rng = np.random.default_rng(1)
    names = [f"N{k:02d}" for k in range(50)]
    r = rng.normal(0.0004, 0.01, (700, 50)) + effect * (np.arange(50) >= 40) / 63
    close = pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=DAYS, columns=names)
    d = pd.DataFrame([(day, n, k / 50, k / 50 + rng.normal(0, 0.01)) for day in DAYS[80:] for k, n in enumerate(names)], columns=["date", "ticker", "2 to 6 months", "7 to 12 months"]).assign(hold=5, pnl=0.0, reason="TP")
    season = pd.DataFrame(np.tile(1 - np.arange(50) / 50, (700, 1)), index=DAYS, columns=names)
    return d, season, close, pd.Series(np.linspace(100, 110, 700), index=DAYS), names


def test_the_five_are_turned_the_good_way_and_three_of_them_must_be_known(monkeypatch):
    d, season, close, spy, _names = _world(0.0)
    sound = d[["date", "ticker"]].assign(**{qt.qu.ALL: 0.5})
    monkeypatch.setattr(qt.qu, "beside", lambda e, companies: sound[sound["ticker"] < "N30"])
    monkeypatch.setattr(qt.ar, "around", lambda e, events, days: e)
    monkeypatch.setattr(qt.ar, "with_reactions", lambda e, c, s, days: e.assign(reaction=0.03, since=np.where(e["ticker"] < "N10", 10, 200)))
    e = qt.known(d, season, {}, {}, close, spy, DAYS)
    last, first = e[e["ticker"] == "N49"].iloc[0], e[e["ticker"] == "N00"].iloc[0]
    assert last[qt.SHORT] > first[qt.SHORT] and last[qt.ALL] > 0.95 and first[qt.ANSWER] == 0.03 and np.isnan(last[qt.ANSWER]) and np.isnan(last[qt.SOUND])        # an answer older than a quarter is not kept
    none = qt.known(d, season.iloc[:, :0], {}, {}, close, spy, DAYS)
    assert none.loc[none["ticker"] >= "N30", qt.ALL].isna().all()                                       # two looks are too few


def test_a_planted_quarter_is_found_with_quarters_drawn_and_the_table_answers():
    d, _season, close, _spy, _names = _world(0.05)
    e = d.assign(**{k: d["2 to 6 months"] for k in (*qt.FIVE, qt.ALL)})
    for h in (63, 21, 126):
        e = e.merge(qt.long(qt.ahead(close, h), f"next {h}"), on=["date", "ticker"], how="left")
    r = qt.of_list(e)
    assert r[qt.ALL]["gain a trade"] == pytest.approx(0.05, abs=0.02) and r[qt.ALL]["odds of 100"] >= 99 and 8 <= r[qt.ALL]["quarters"] <= 10 and r[qt.ALL]["a day held"] == pytest.approx(r[qt.ALL]["the best fifth"] / 63)
    assert r["beside: all of them, 126 sessions"]["gain a trade"] > r[qt.ALL]["gain a trade"] and qt.answer(r, r) == "a hold of 63 sessions in that order goes into books"
    low = {"odds of 100": 70, "of the looks taken together": 0}
    assert qt.answer({**dict.fromkeys(qt.FIVE, low), qt.ALL: low}, r) == "no hold of months is built"
    assert qt.answer({**dict.fromkeys(qt.FIVE, low), qt.SHORT: {"odds of 100": 99, "of the looks taken together": 95}, qt.ALL: low}, r) == f"a hold of 63 sessions by ['{qt.SHORT}'] goes into books"
