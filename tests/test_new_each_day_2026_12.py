"""S53 and S54 (backend/backtest/new_each_day_2026_12.py; vault 2026-12-24-apex-s53-…): what is new of a company on a day. Planted throughout (synthetic)."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import new_each_day_2026_12 as nd

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=260)]


def _changes(rows):
    return pd.DataFrame(rows, columns=["ticker", "date", "firm", "action", "now", "was"])


def test_a_change_is_known_from_the_session_after_it_and_for_thirty_days():
    d = nd.in_the_month(_changes([("A", "2017-02-01", "x", "main", 11, 10), ("A", "2017-02-04", "y", "main", 9, 10)]), DAYS)
    first, second = (d.loc[d["firm"] == f, "day"] for f in "xy")
    assert (first.min(), first.max(), second.min()) == ("2017-02-02", "2017-03-03", "2017-02-06") and first.is_unique


def test_the_three_of_the_analysts():
    close = pd.DataFrame({t: 100.0 for t in "ABC"}, index=pd.Index(DAYS, name="date"))
    close.loc["2017-02-01":, "A"] = 104.0
    d = _changes([("A", "2017-02-10", "x", "main", 90, 100), ("A", "2017-02-13", "x", "up", 110, 100), ("A", "2017-02-13", "y", "main", 120, 100),            # x first lowered, then raised: the newest counts
                  ("B", "2017-02-13", "x", "down", 90, 100), ("B", "2017-02-13", "z", "main", 25, 100),                                                  # z's is a split, so one change is left: no share is told
                  ("C", "2016-06-01", "x", "main", 110, 100)])
    e = nd.of_analysts(d, DAYS, close).set_index(["date", "ticker"])
    a, b = e.loc["2017-02-15", "A"], e.loc["2017-02-15", "B"]
    assert a[nd.TARGETS] == 1.0 and a[nd.BEYOND] == pytest.approx(0.15 - 0.04) and a[nd.RATING] == 1.0
    assert np.isnan(b[nd.TARGETS]) and np.isnan(b[nd.BEYOND]) and b[nd.RATING] == -1.0
    assert e.loc[("2017-04-20", "A"), nd.RATING] == 0.0 and np.isnan(e.loc[("2017-04-20", "A"), nd.TARGETS])                                    # known, and nothing changed in the month
    c = e.xs("C", level="ticker").index
    assert c.min() == DAYS[0] and c.max() <= "2017-06-01"                                                                                     # its analysts have been silent for more than a year


def test_a_report_speaks_from_the_session_that_could_answer_it_until_the_next_one():
    rows = pd.DataFrame({"ticker": ["A", "A", "A", "B"], "day": [DAYS[10], DAYS[10], DAYS[40], DAYS[100]], "x": [1.0, 2.0, 3.0, 4.0]})
    e = nd.of_reports(rows, ["x"], DAYS)
    a, b = e[e["ticker"] == "A"].set_index("date")["x"], e[e["ticker"] == "B"]
    assert a.index.min() == DAYS[10] and a[DAYS[39]] == 2.0 and a[DAYS[40]] == 3.0 and a.index.is_unique and a.index.max() == DAYS[40 + nd.FRESH - 1] and len(b) == nd.FRESH
    assert nd.answered("2017-01-05", 6 * 60, DAYS) == "2017-01-05" and nd.answered("2017-01-05", 16 * 60, DAYS) == nd.answered("2017-01-05", 0, DAYS) == "2017-01-06"
    assert nd.answered("2099-01-01", 1, DAYS) is None


def test_the_names_meet_whatever_their_symbols_look_like():
    close = pd.DataFrame({"BRK.B": 100.0}, index=pd.Index(DAYS, name="date"))
    e = nd.known(["BRK.B"], DAYS, close, _changes([("BRK-B", "2017-02-01", "x", "up", 0, 0)]), pd.DataFrame({"ticker": ["BRK-B", "BRK-B"], "date": ["2016-11-01", "2017-02-01"], "minute": [400, 1000], "surprise": [9.0, 5.0]}),
                 pd.DataFrame({"ticker": ["BRK.B"], "received": ["2017-02-01T21:30:00.000Z"], "guidance": [1], "tone": [0.2], "alike": [np.nan]})).set_index("date")
    r = e.loc["2017-02-02"]
    assert (r["ticker"], r[nd.SURPRISE], r[nd.GUIDANCE], r[nd.TONE], r[nd.RATING]) == ("BRK.B", 5.0, 1, 0.2, 1.0) and np.isnan(r[nd.ALIKE])
    assert "2017-02-01" not in e.index or np.isnan(e.loc["2017-02-01", nd.SURPRISE])                                                        # a report of before the first day is not one of its own


def _world(effect, seed=1):
    rng = np.random.default_rng(seed)
    e = pd.DataFrame([(d, f"N{n:02d}") for d in DAYS for n in range(40)], columns=["date", "ticker"])
    for k in nd.FIFTHS:
        e[k] = rng.normal(size=len(e))
    for k in nd.SIDES:
        e[k] = rng.choice([-1, 0, 1], len(e))
    v = rng.normal(0, 0.05, len(e)) + effect * (e[nd.SURPRISE] + e[nd.GUIDANCE])
    return e.assign(pnl=v, **{f"next {nd.ins.HOLD}": v, f"next {nd.ins.QUARTER}": v})


def test_a_planted_look_is_found_and_the_others_are_not():
    e = _world(0.004)
    price = pd.concat([e[["date", "ticker"]], pd.DataFrame(np.random.default_rng(2).normal(size=(len(e), len(nd.dr.LOOKS) + 1)), columns=[*nd.dr.LOOKS, "volatility"])], axis=1)
    index, before = nd.of_list(e, e, price), nd.of_list(None, e, None)
    got = nd.answers(index, before)
    assert {k for k, v in got.items() if v.startswith("into the day's order")} == {nd.SURPRISE, nd.GUIDANCE}
    assert index[nd.TRADES][nd.SURPRISE]["gain a trade"] > 0.005 and index["beside: price taken out"][nd.GUIDANCE]["odds of 100"] >= 95 and nd.TRADES not in before
    turned = {**index, "beside: price taken out": {k: {"odds of 100": 50} for k in nd.SEVEN}, nd.QUARTER: {k: {"days": 0} for k in nd.SEVEN}}                       # gone with price taken out, and nothing over a quarter
    assert nd.answers(turned, before)[nd.SURPRISE] == "asked again of the unread quarter, once"


def test_yahoo_is_asked_once_a_name_and_the_run_stops_when_it_has_stopped_answering(tmp_path):
    class Name:
        def __init__(self, t):
            asked.append(t)
            self.t = t

        @property
        def upgrades_downgrades(self):
            if self.t.startswith("X"):
                raise OSError("429")
            return pd.DataFrame({"Firm": ["f"], "Action": ["up"], "currentPriceTarget": [11.0], "priorPriceTarget": [10.0]}, index=pd.DatetimeIndex(["2017-02-01 12:00"]))

        def get_earnings_dates(self, limit):
            return pd.DataFrame({"Surprise(%)": [3.0, np.nan]}, index=pd.DatetimeIndex(["2017-02-01 16:30", "2027-02-01 16:30"], tz="America/New_York"))
    asked, said = [], []
    for _ in range(2):
        nd.fetch(tmp_path, ["A", "X1", "B"], Name, 0, said.append)
    assert asked == ["A", "X1", "B", "X1"] and json.loads((tmp_path / "A.json").read_text()) == {"changes": [["2017-02-01", "f", "up", 11.0, 10.0]], "results": [["2017-02-01", 990, 3.0]]}
    changes, results = nd.joined(tmp_path, ["A", "B"])
    assert len(changes) == len(results) == 2
    with pytest.raises(RuntimeError, match="2 of 3"):
        nd.joined(tmp_path, ["A", "B", "X1"])
    with pytest.raises(RuntimeError, match="stopped answering"):
        nd.fetch(tmp_path, [f"X{k}" for k in range(9)], Name, 0, said.append)
