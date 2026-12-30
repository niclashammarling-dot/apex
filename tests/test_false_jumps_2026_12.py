"""Overnight jumps no holder met (backend/backtest/false_jumps_2026_12.py): which nights are taken out, and what the prices are after. No network."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import false_jumps_2026_12 as fj


def _bars(name, closes, opens=None, volumes=None, first="2020-01-01", wide=1.01):
    """Sessions of a name whose days are a hundredth wide."""
    c = np.array(closes, float)
    o = c if opens is None else np.array(opens, float)
    d = pd.DataFrame({"ticker": name, "date": pd.bdate_range(first, periods=len(c)).strftime("%Y-%m-%d"), "Open": o, "High": np.maximum(o, c) * wide, "Low": np.minimum(o, c), "Close": c})
    return d.assign(Volume=np.full(len(c), 100) if volumes is None else volumes)


def _night(over, raw=None, calm=0.05, crowd=5.0, rested=False):
    return {"ticker": "A", "date": "2020-02-03", "before": "2020-01-31", "over": over, "raw": over if raw is None else raw, "calm": calm, "crowd": crowd, "rested": rested}


@pytest.mark.parametrize("night, why", [
    (_night(0.107, raw=0.856, calm=0.02, crowd=17), "adjusted the wrong way"),               # CNX 2017-11-29, its coal split off
    (_night(0.467, calm=0.06, crowd=6), "a fall and then a calm day"),                       # Wyndham 2018-06-01, its hotels split off
    (_night(0.107, calm=0.04, crowd=27), "a fall and then a calm day"),                      # U-Haul 2022-11-10, nine shares of another class for each
    (_night(0.744, calm=0.144, crowd=21), ""),                                               # Kraft Heinz 2019-02-22, news
    (_night(0.359, calm=0.13, crowd=10.3), ""),                                              # Fate 2023-01-06, news
    (_night(0.18, calm=0.088, crowd=536), ""),                                               # QXO 2024-07-30, news on a still day
    (_night(0.362, calm=0.143, crowd=np.nan), ""),                                           # Novavax 2019-02-28, no usual volume known
    (_night(2.021, calm=0.05, crowd=0.5), "a rise and then an ordinary day"),                # AstraZeneca 2026-02-02, one share for two receipts
    (_night(2.715, calm=0.004, crowd=50), ""),                                               # Aimmune 2020-08-31, a bid
    (_night(0.5, raw=0.1, calm=0.5, crowd=20), ""),                                          # adjusted the right way: less of a move than unadjusted
    (_night(3.6, rested=True, calm=0.9), "the symbol had rested"),
])
def test_a_night_is_told_from_news_by_what_the_day_after_it_was(night, why):
    assert fj.false_ones(pd.DataFrame([night])).tolist() == [why]


def test_a_night_named_by_hand_goes_out_whatever_its_day_was():
    night = _night(0.505, calm=0.29, crowd=6.1)
    j = pd.DataFrame([{**night, "ticker": "CFX", "date": "2022-04-05"}, {**night, "ticker": "CFX", "date": "2022-04-06"}, {**night, "date": "2022-04-05"}])
    assert list(fj.false_ones(j)) == ["a company split off, seen by eye", "", ""]


def test_a_night_is_looked_at_from_a_third_up_and_carries_the_day_and_the_volume():
    b = pd.concat([_bars("A", [10.0] * 8 + [5.0] * 2, volumes=[100] * 8 + [700, 100]), _bars("B", [10.0] * 8 + [12.0] * 2)])
    j = fj.jumps(b)
    assert j["ticker"].tolist() == ["A"] and j["over"].iloc[0] == 0.5 and j["crowd"].iloc[0] == 7 and not j["rested"].iloc[0]
    assert j["calm"].iloc[0] == pytest.approx(np.log(1.01) / np.log(2)) and (j["before"].iloc[0], j["date"].iloc[0]) == tuple(sorted(b["date"].unique())[7:9])


def test_a_symbol_that_was_not_traded_has_rested():
    gone = pd.concat([_bars("A", [10.0] * 6), _bars("A", [30.0] * 6, first="2021-01-01")])
    silent = _bars("B", [10.0] * 6 + [30.0] * 6, volumes=[100] * 4 + [0] * 2 + [100] * 6)
    assert fj.jumps(pd.concat([gone, silent]))["rested"].tolist() == [True, True]


def test_the_unadjusted_move_is_asked_a_month_at_a_time_and_another_companys_is_not_heard():
    j = pd.DataFrame([{"ticker": t, "date": "2020-02-03", "before": "2020-01-31", "over": 0.1, "range": 1.01, "rested": r} for t, r in (("A~2", False), ("B", False), ("C", False), ("D", True))])
    asked = []

    def ask(symbols, start, end, asof, form, headers, pace):
        asked.append((symbols, start, end, form))
        day = {"t": "2020-02-03T05:00:00Z", "o": 8.0, "c": 8.0, "l": 8.0}
        before = {"t": "2020-01-31T05:00:00Z", "o": 10.0, "c": 10.0, "h": 10.0, "l": 10.0}
        return {"A": [before, {**day, "h": 8.08}], "B": [before, {**day, "h": 9.0}]}
    got = fj.unadjusted(j, {}, None, ask)
    assert asked == [(["A", "B", "C"], "2020-01-30", "2020-02-03", "raw")] and got[0] == pytest.approx(0.8) and got[1:].isna().all()


def test_the_mended_prices_open_where_they_closed_and_keep_every_other_move():
    b = pd.concat([_bars("A", [100.0, 110.0, 11.0, 12.1, 24.2]), _bars("B", [5.0, 6.0])])
    out = fj.mended(b, pd.DataFrame([{"ticker": "A", "date": sorted(b["date"].unique())[2], "over": 0.1}, {"ticker": "A", "date": sorted(b["date"].unique())[4], "over": 2.0}]))
    a, was = out[out["ticker"] == "A"], b[b["ticker"] == "A"]
    assert a["Close"].pct_change().tolist()[1:] == pytest.approx([0.1, 0.0, 0.1, 0.0]) and a["Close"].iloc[-1] == 24.2
    assert (a["High"] / a["Low"]).tolist() == pytest.approx((was["High"] / was["Low"]).tolist()) and a["Volume"].tolist() == was["Volume"].tolist()
    assert out[out["ticker"] == "B"]["Close"].tolist() == [5.0, 6.0]


def test_a_low_no_neighbour_knows_is_the_days_own_and_a_real_fall_within_the_day_stands():
    b = pd.concat([_bars("UBS", [14.5] * 10), _bars("HTZ", [14.5] * 10, volumes=[100] * 9 + [900]), _bars("BBBY", [35.0] * 10)], ignore_index=True)
    last = b.groupby("ticker").tail(1).set_index("ticker")["date"].iloc[0]
    b.loc[(b["date"] == last) & (b["ticker"] != "BBBY"), "Low"] = 0.84
    b.loc[(b["date"] == last) & (b["ticker"] == "BBBY"), "High"] = 108.0
    out, days = fj.wrong_ends(b)
    end = out[out["date"] == last].set_index("ticker")
    assert (end.at["UBS", "Low"], end.at["HTZ", "Low"], end.at["BBBY", "High"]) == (14.5, 0.84, 35.0) and days == [("BBBY", last), ("UBS", last)]


def test_the_folder_is_whole_and_says_what_was_taken_out(tmp_path, monkeypatch):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    apart = _bars("JWN", [37.0, 51.0, 38.0]).assign(date=["2018-03-23", "2018-03-26", "2018-03-27"])
    pd.concat([_bars("A", [10.0] * 8 + [4.0] * 2), _bars("B", [10.0] * 10), _bars("XON", [10.0] * 10), apart]).to_parquet(old / "bars.parquet")
    (old / "members.csv").write_text("date,tickers\n")
    monkeypatch.setattr(fj.archive, "producer", lambda *a, **k: {"commit": "c"})
    monkeypatch.setattr(fj.lp, "_keys", dict)
    monkeypatch.setattr(fj, "unadjusted", lambda j, headers, pace: pd.Series(np.nan, index=j.index))
    fj.main([str(new), "--of", str(old)])
    said = json.loads((new / "false_jumps.json").read_text())
    assert said["taken out"] == {"a fall and then a calm day": 1} and said["nights"][0]["raw"] is None and (new / "members.csv").exists() and not (new / "current.csv").exists()
    assert set(pd.read_parquet(new / "bars.parquet")["ticker"]) == {"A", "B", "JWN"} and "XON" in said["left out"]
    assert list(pd.read_parquet(new / "bars.parquet").query("ticker == 'JWN'")["Close"]) == [37.0, 38.0] and said["days left out"][0][:2] == ["JWN", "2018-03-26"]
    assert set(pd.read_parquet(new / "bars.parquet").query("ticker == 'A'")["Close"]) == {4.0} and set(pd.read_parquet(old / "bars.parquet").query("ticker == 'A'")["Close"]) == {10.0, 4.0}
    with pytest.raises(ValueError, match="stand on the fetched"):
        fj.main([str(old), "--of", str(old)])
