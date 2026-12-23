"""S34 (vault 2026-12-23-apex-s34-which-names-and-how-much-of-each-preregistration.md): each read on a case with a known answer, and no list
that knows a day it could not have seen."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import names_2026_12 as nm

DAYS = list(pd.bdate_range("2016-01-04", "2019-12-31").strftime("%Y-%m-%d"))


def _moves(names: int = 12, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame(rng.normal(0, 0.01, (len(DAYS), names)), index=DAYS, columns=[f"N{k:02d}" for k in range(names)])


def test_the_four_answers_of_a_fallen_name(monkeypatch):
    m = _moves(4)
    m.loc[:, "N00"], m.loc[:, "N01"] = 0.001, -0.001                           # a slow rise, a slow fall
    m.loc[DAYS[395], "N02"] = -0.08
    more = nm.splits(m).set_index(["date", "ticker"])
    day = DAYS[400]
    assert more.loc[(day, "N00"), "long way"] == pytest.approx(231 * np.log1p(0.001)) and more.loc[(day, "N01"), "long way"] < 0
    assert more.loc[(day, "N02"), "worst day"] == pytest.approx(-0.08) and more.loc[(DAYS[420], "N02"), "worst day"] > -0.05      # out of the month
    d = pd.DataFrame([{"date": day, "ticker": t, "reason": why, "volatility": v, "last 21, less the sector": s, "pnl": 0.01, "hold": 5, "close": 1.0}
                      for t, why, v, s in (("N00", "TP", 0.01, 0.0), ("N01", "SL", 0.02, -0.06), ("N02", "TP", 0.09, -0.04), ("N03", "END", 0.5, 0.0))])
    monkeypatch.setattr(nm.ia, "under_a_running_trade", lambda x, sessions: x["ticker"] != "N00")
    got = nm.held_and_fallen(d, DAYS, more.reset_index()).set_index("ticker")
    assert list(got.index) == ["N01", "N02"]                                   # N00 has not fallen, N03 never closed
    assert not got.loc["N01", "up over the year"] and got.loc["N01", "fell by itself"] and not got.loc["N01", "fell in a day"]
    assert not got.loc["N02", "fell by itself"] and got.loc["N02", "fell in a day"] and got.loc["N02", "restless"] and not got.loc["N01", "restless"]


def _days_of(names: int, better: str | None, lead: float, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    d = pd.DataFrame([(x, f"N{k:02d}") for x in DAYS[300:] for k in range(names)], columns=["date", "ticker"])
    for s in nm.SPLITS:
        d[s] = rng.random(len(d)) < 0.5
    d["pnl"] = rng.normal(0, 0.03, len(d)) + (lead * d[better] if better else 0.0)
    return d


def test_a_planted_split_is_chosen_on_its_own_side_and_noise_is_not():
    assert nm.chosen_split(nm.fallen(_days_of(12, "fell in a day", 0.01))) == ("fell in a day", 1)
    assert nm.chosen_split(nm.fallen(_days_of(12, "restless", -0.01))) == ("restless", -1)
    r = nm.fallen(_days_of(12, None, 0.0))
    assert nm.chosen_split(r) is None and 0.4 < r["restless"]["part of the days"] < 0.6
    assert r["restless"]["of the looks taken together"] <= r["restless"]["odds of 100"]


def test_a_list_is_picked_from_the_close_before_the_quarter_and_from_members_only(monkeypatch):
    monkeypatch.setattr(nm, "LIST", 3)
    m = _moves()
    for t, drift in (("N05", 0.006), ("N06", 0.005), ("N07", 0.0045), ("N08", 0.004)):
        m[t] += drift
    trades = pd.DataFrame({"date": DAYS[:1], "ticker": ["N00"], "hold": [1], "pnl": [0.0]})
    rule = nm.known(m, m * 0 + 1.0, trades)["risen most in a year"]
    who = {d: set(m.columns) - {"N05"} for d in DAYS}
    got = nm.lists(rule, who, "2017-03-01")
    first = min(got)
    assert first == "2017-04-03" and len(got) == 11 and got[first] == {"N06", "N07", "N08"}        # N05 rose most and was not in the index
    after = m.copy()
    after.loc[after.index >= first] = 0.5 * after.loc[after.index >= first].to_numpy()[:, ::-1]
    assert nm.lists(nm.known(after, m * 0 + 1.0, trades)["risen most in a year"], who, "2017-03-01")[first] == got[first]        # what comes later moves nothing
    assert nm.lists(rule.iloc[:200], who, "2016-01-04") == {}                                          # no year behind anybody yet


def test_our_own_record_counts_only_trades_that_had_closed():
    m = _moves(3)
    early = pd.DataFrame({"date": DAYS[10:80], "ticker": "N00", "hold": 5, "pnl": 0.02})
    late = pd.DataFrame({"date": DAYS[80:81], "ticker": "N00", "hold": 40, "pnl": -5.0})
    r = nm.known(m, m * 0 + 1.0, pd.concat([early, late], ignore_index=True))["our own record"]["N00"]
    assert np.isnan(r[DAYS[60]]) and r[DAYS[119]] == pytest.approx(0.02) and r[DAYS[120]] < -0.04           # the long one closes on day 120
    assert r.index[r.notna()][0] == DAYS[10 + 5 + nm.OWN_TRADES - 1]


def test_the_other_four_rules_say_what_they_are_called():
    m = _moves(3)
    m["N01"] *= 3
    turnover = pd.DataFrame({"N00": 5.0, "N01": 9.0, "N02": 1.0}, index=DAYS)
    k = nm.known(m, turnover, pd.DataFrame({"date": [], "ticker": [], "hold": [], "pnl": []}))
    assert set(k) == {"risen most in a year", "risen most in three years", "largest", "calmest", "our own record"}
    assert k["largest"].iloc[-1].idxmax() == "N01" and k["calmest"].iloc[-1].idxmin() == "N01"
    three = k["risen most in three years"]["N00"]
    assert three.first_valid_index() == DAYS[756] and three.iloc[-1] == pytest.approx(np.log1p(m["N00"]).iloc[-756:-21].sum())


def test_the_lead_is_against_everybody_that_day_and_before_the_first_list_nobody_counts():
    d = _days_of(12, None, 0.0)
    d.loc[d["ticker"].isin(["N01", "N02", "N03"]), "pnl"] += 0.02
    start = DAYS[400]
    mine = nm.on_the_list(d, {start: {"N01", "N02", "N03"}})
    assert mine[d["date"] < start].isna().all() and mine[d["date"] >= start].sum() == 3 * len(set(d.loc[d["date"] >= start, "date"]))
    r = nm.against_all(d, mine, 5)
    assert r["mean"] == pytest.approx(0.015, abs=0.002) and r["odds of 100"] == 100 and r["years ahead"] == r["years"] == 3       # 3 of 12 are in the base


def test_the_roster_is_in_the_index_under_its_own_or_its_earlier_symbol():
    index = pd.DataFrame({"date": ["2018-01-02"], "ticker": ["XYZ"], "sector": ["Energy"], "pnl": [0.0], "hold": [1], "reason": ["TP"]})
    roster = pd.DataFrame({"date": ["2018-01-02"] * 4 + ["2016-05-02"], "ticker": ["META", "BRK-B", "ASML", "AAPL", "AAPL"], "sector": "Technology", "pnl": 0.0, "hold": 1, "reason": "TP"})
    both, was = nm.whole_index(index, roster, [("2010-01-01", frozenset({"FB", "BRK.B", "XYZ", "AAPL"}))])
    assert set(both["ticker"]) == {"XYZ", "META", "BRK-B", "AAPL"} and both.set_index("ticker")["ours"].to_dict() == {"XYZ": False, "META": True, "BRK-B": True, "AAPL": True}
    assert len(both) == 4 and "META" in was["2018-01-02"]                                              # nothing before the index read begins


def test_a_sector_worth_having_is_found_and_ours_are_read_beside_theirs():
    rng = np.random.default_rng(5)
    d = pd.DataFrame([(x, f"{s}{k}", s, k < 3) for x in DAYS[300:700] for s in ("Good", "Plain", "Other") for k in range(8)], columns=["date", "ticker", "sector", "ours"])
    d["pnl"] = rng.normal(0, 0.03, len(d)) + 0.01 * ((d["sector"] == "Good") & ~d["ours"]) + 0.02 * ((d["sector"] == "Plain") & d["ours"])
    r = nm.by_sector(d)
    assert r["Good"]["names"] == 5 and r["Good"]["outside"]["of the looks taken together"] >= 95 and r["Plain"]["outside"]["odds of 100"] < 50
    assert r["Plain"]["ours less theirs"]["odds of 100"] >= 99 and r["Good"]["ours less theirs"]["odds of 100"] <= 1


def test_caps_run_apart_are_not_read_as_one(tmp_path):
    for k, w in enumerate(nm.wh.RUNS):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": f"c{k > 2}"}, "books": []}))
    with pytest.raises(ValueError, match="more than one commit"):
        nm.caps(tmp_path, np.array([0.0]))
    assert nm.CAPS == [0.10, 0.12, 0.20, 0.25] and nm.rb.files()[0]["max_position_size"] not in nm.CAPS
