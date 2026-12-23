"""S31, when to buy a candidate (vault 2026-12-23-apex-s31-when-to-buy-a-candidate-preregistration.md): each family on a case with a
known answer."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import entries_2026_12 as en

DAYS = list(pd.bdate_range("2001-02-01", "2026-09-30").strftime("%Y-%m-%d"))[::10]


def _names(plant=None, seed: int = 1, n: int = 60) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    d = pd.DataFrame({"date": np.repeat(DAYS, n), "ticker": np.tile([f"N{k}" for k in range(n)], len(DAYS))})
    for c in ("last 21", "2 to 6 months", "7 to 12 months", "last 5, less the sector"):
        d[c] = rng.normal(0, 0.05, len(d))
    d["score"] = rng.uniform(0.2, 0.9, len(d))
    d["pnl"] = rng.normal(0.005, 0.05, len(d)) + (plant(d) if plant else 0.0)
    return d


def test_a_planted_dip_in_a_long_winner_is_found_and_its_opposite_is_not():
    def dip(d):
        year = (d["2 to 6 months"] + d["7 to 12 months"]).groupby(d["date"]).rank(pct=True)
        return 0.02 * ((year > 2 / 3) & (d["last 21"].groupby(d["date"]).rank(pct=True) <= 1 / 3))
    r = en.long_and_short(_names(dip))
    fell, rose = r["the long winner that has just fallen"], r["the long winner that has just risen"]
    assert fell["mean"] == pytest.approx(0.02, abs=0.004) and fell["of the looks taken together"] == 100 and rose["mean"] < 0.004
    assert set(fell["windows"]) == set(en.wh.READ) and fell["the trades"]["n"] > 4_000


def test_the_sector_filter_reads_its_own_side():
    r = en.ahead_of_sector(_names(lambda d: -0.01 * (d["last 5, less the sector"] > 0)))
    assert r["mean"] == pytest.approx(-0.01, abs=0.003) and r["odds of 100"] == 0 and r["stopped"]["a trade"] > r["the trades"]["a trade"]


def test_a_rising_name_is_its_first_day_in_the_band_and_a_quiet_time_must_pass():
    s = pd.DataFrame({"A": [0.30] * 6 + [0.46, 0.50, 0.55, 0.61] + [0.30] * 12 + [0.47], "B": [0.50] * 23, "C": [0.30] * 6 + [0.70] * 17})
    up = en.rising(s)
    assert list(np.flatnonzero(up["A"])) == [6, 22] and not up["B"].any() and not up["C"].any()          # B never rose, C jumped past the band
    ahead = en.first_over(s)
    assert ahead["A"].iloc[6] == 3 and np.isnan(ahead["A"].iloc[10]) and ahead["C"].iloc[0] == 6


def test_the_early_trade_against_the_one_that_waits():
    days = DAYS[:80]
    d = pd.DataFrame({"date": days, "ticker": "A", "score": 0.30, "pnl": 0.0})
    d.loc[20, ["score", "pnl"]] = [0.50, 0.03]                                                           # rises, and crosses three sessions on
    d.loc[23, ["score", "pnl"]] = [0.65, 0.01]
    d.loc[50, ["score", "pnl"]] = [0.50, -0.04]                                                          # rises and never crosses
    r = en.early(d, days)
    assert r["signals"]["n"] == 2 and r["signals"]["crossed within ten sessions"] == 0.5
    assert r["early less waiting, the names that crossed"]["mean"] == pytest.approx(0.02)
    assert r["early less waiting, every signal"]["mean"] == pytest.approx((0.02 - 0.04) / 2)             # the one who waited held his money


def test_an_order_under_the_price_is_met_at_the_limit_or_at_a_lower_open():
    assert en.resting([(100.5, 99.5), (99.8, 98.7)], 99.0) == (1, 99.0)
    assert en.resting([(98.0, 97.0)], 99.0) == (0, 98.0)                                                 # opened under it
    assert en.resting([None, (100.0, 99.4)], 99.0) is None


def test_the_same_day_s_stop_and_the_next_open(monkeypatch):
    from types import SimpleNamespace as Bar
    days = ["2024-01-02", "2024-01-03", "2024-01-04"]
    P = {"days": days, "tickers": ["A"], "sector": {"A": "Tech"}, "close": pd.DataFrame({"A": [100.0, 100.0, 101.0]}, index=days)}
    bars = {("A", "2024-01-03"): Bar(open=99.5, high=100.0, low=90.0, close=100.0), ("A", "2024-01-04"): Bar(open=100.0, high=101.0, low=99.0, close=101.0)}
    monkeypatch.setattr(en, "_SHARED", {"P": P, "pre": {"ohlc_cache": bars, "price_cache": {}}, "exits": {"tp": 0.06, "sl": 0.08, "pl": None, "tdays": 25}})
    seen = []
    monkeypatch.setattr(en, "followed", lambda P, pre, i, j, entry, cfg, first: seen.append((i, entry, first)) or (0.01, "TP"))
    [row] = en._price_job([(0, 0)])
    assert seen == [(1, 99.5, 1)]                                                                        # bought at the open, that day's range counts
    assert row[4] == pytest.approx(0.92 * (1 - en.STOP_SLIP_INTRADAY_PCT) - 1) and row[5] == "SL"        # 99 filled, the low of 90 is under its stop
    assert en._price_job([(2, 0)]) == [(2, 0, None, None, None, None, None, None)]                       # no session left


def _bar(day: str, hh: str, o: float, c: float) -> dict:
    return {"t": f"{day}T{hh}:00-0{4 if '04' <= day[5:7] <= '10' else 5}:00", "o": o, "h": max(o, c), "l": min(o, c), "c": c}


def test_the_hour_is_read_against_the_day_s_mean_and_a_day_with_a_hole_is_left_out():
    half = [f"{h:02d}:{m:02d}" for h in range(9, 16) for m in (0, 30)][1:]
    whole = [_bar("2024-01-03", t, 101.0 if t == "10:00" else 100.0, 100.0) for t in half] + [_bar("2024-01-03", "08:00", 1, 1)]
    r = en.hours_of(whole + [_bar("2024-01-04", t, 100.0, 100.0) for t in half[:-1]])
    assert len(r) == 1 and r[0]["date"] == "2024-01-03" and r[0]["10:00"] > 0.009 and r[0]["11:00"] < 0 and r[0]["the close"] < 0


def test_the_fetch_reads_every_page_of_a_name_and_nothing_twice(tmp_path, monkeypatch):
    import json
    (tmp_path / "runs_IS.json").write_text(json.dumps({"ticker_sector": {"BRK-B": "Financials", "CAT": "Industrials", "DIS": "Communication", "NEW": "Technology"}}))
    monkeypatch.setattr(en.archive, "producer", lambda why: {"commit": "x"})
    monkeypatch.setattr(en.lp, "_keys", dict)
    half, asked = [f"{h:02d}:{m:02d}" for h in range(9, 16) for m in (0, 30)][1:], []

    def get(symbol, token, headers, pace):
        asked.append((symbol, token))
        if symbol == "NEW":
            return {"bars": None, "next_page_token": None}
        part = half[:6] if token is None else half[6:]
        return {"bars": [_bar("2016-01-05", t, 100.0, 100.0) for t in part], "next_page_token": "2" if token is None else None}
    en.run_fetch(tmp_path, tmp_path, 1, lambda m: None, get)
    assert asked == [("BRK.B", None), ("BRK.B", "2"), ("NEW", None)]
    assert list(pd.read_parquet(tmp_path / "hours_BRK-B.parquet")["ticker"]) == ["BRK-B"] and len(pd.read_parquet(tmp_path / "hours_NEW.parquet")) == 0
    en.run_fetch(tmp_path, tmp_path, 1, lambda m: None, get)
    assert len(asked) == 3


def test_the_fallen_winners_come_first_and_each_half_keeps_its_order():
    d = pd.DataFrame({"date": "2010-01-04", "ticker": list("ABCDEF"), "2 to 6 months": [0.5, 0.4, 0.3, 0.2, 0.1, 0.0], "7 to 12 months": 0.0,
                      "last 21": [-0.1, 0.2, 0.1, 0.0, -0.2, 0.3], "score": [0.3, 0.9, 0.8, 0.7, 0.6, 0.5]})
    place = en.fallen_first(d, {})                                                                       # A is a long winner in the month's lowest third; E fell but is no winner
    order = sorted("ABCDEF", key=lambda t: place[t, "2010-01-04"], reverse=True)
    assert order == ["A", "B", "C", "D", "E", "F"] and place["A", "2010-01-04"] > 0.5 >= place["B", "2010-01-04"]
    chosen = {(t, "2010-01-04"): v for t, v in zip("ABCDEF", (0.2, 0.1, 0.3, 0.4, 0.5, 0.6))}
    assert sorted("ABCDEF", key=lambda t: en.fallen_first(d, chosen)[t, "2010-01-04"], reverse=True) == ["A", "F", "E", "D", "C", "B"]


def test_the_arms_are_the_corrected_three_and_only_one_has_the_filter(monkeypatch):
    assert list(en.BOOKS) == ["with the sector filter", "the fallen winner first", "the entries, the fallen winner first"]
    seen = []

    def one_run(pre, closed, cfg, arm, chance, draw, begin, add, engine):
        seen.append((cfg["l3_score_threshold_min"], add, engine["use_leading_rs"], draw))
        return {"book": pd.DataFrame({"positions": [1.0], "invested": [0.1]}), "days": [], "returns": [], "trades": 0, "closed_fall": 0.0, "log": [], "exits": []}
    monkeypatch.setattr(en.rb, "one_run", one_run)
    demo = {"l3_score_threshold_min": 0.6, "l1_eligibility_macro_event_days": 1, "l1_eligibility_macro_pre_event_penalty": 0.05}
    monkeypatch.setattr(en, "_SHARED", {"pre": {}, "closed": set(), "demo": demo, "window": "IS", "place": {key: {} for key in en.BOOKS}})
    for arm in en.BOOKS:
        en._book_job((arm, 3))
    assert seen == [(0.6, None, True, 3), (0.6, None, False, 3), (0.0, "down", False, 3)]
