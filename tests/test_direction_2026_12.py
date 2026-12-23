"""S30, which way by how far back we look (vault 2026-12-23-apex-s30-which-way-by-how-far-back-we-look-preregistration.md): each
step on a case with a known answer. No engine run."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import direction_2026_12 as dn

wh = dn.wh


def _moves(n=700, names=("A", "B", "C"), seed=1) -> pd.DataFrame:
    days = pd.bdate_range("2001-01-02", periods=n).strftime("%Y-%m-%d")
    rng = np.random.default_rng(seed)
    return pd.DataFrame({t: rng.normal(0.0003, 0.02, n) for t in (*names, "XT")}, index=days)


def test_a_look_is_the_move_between_its_two_days_and_the_sectors_is_taken_away():
    m = _moves()
    got = dn.known_at(m, {"A": "Tech", "B": "Tech", "C": "Energy"}, {"Tech": "XT", "Energy": "XE"}).set_index(["date", "ticker"])
    k = 500
    day = m.index[k]

    def moved(t, a, b):
        return np.log1p(m[t].iloc[k - a + 1:k - b + 1]).sum()
    assert got.loc[(day, "A"), "last 5"] == pytest.approx(moved("A", 5, 0)) and got.loc[(day, "A"), "last 21"] == pytest.approx(moved("A", 21, 0))
    assert got.loc[(day, "A"), "2 to 6 months"] == pytest.approx(moved("A", 126, 21)) and got.loc[(day, "A"), "7 to 12 months"] == pytest.approx(moved("A", 252, 126))
    assert got.loc[(day, "A"), "last 5, less the sector"] == pytest.approx(moved("A", 5, 0) - moved("XT", 5, 0))
    assert got.loc[(day, "C"), "last 5, less the sector"] == pytest.approx(0.0)                    # no fund yet: its sector is its names, here itself
    assert got.loc[(day, "B"), "next 10"] == pytest.approx(np.prod(1 + m["B"].iloc[k + 1:k + 11]) - 1)
    assert got.loc[(day, "A"), "volatility"] == pytest.approx(np.log1p(m["A"]).iloc[k - 59:k + 1].std())


def test_nothing_known_at_a_close_moves_with_what_comes_after_and_a_year_is_needed():
    m = _moves()
    m.iloc[:100, 1] = np.nan                                                                        # B is listed on day 100
    plan = ({"A": "Tech", "B": "Tech", "C": "Energy"}, {"Tech": "XT", "Energy": "XE"})
    later = m.copy()
    later.iloc[501:] = 0.5
    a, b = (dn.known_at(x, *plan).set_index(["date", "ticker"])[dn.KNOWN[:6] + ["volatility"]] for x in (m, later))
    upto = [d for d in a.index if d[0] <= m.index[500]]
    pd.testing.assert_frame_equal(a.loc[upto], b.loc[upto])
    seen = a.dropna()
    assert seen.xs("A", level="ticker").index.min() == m.index[252] and seen.xs("B", level="ticker").index.min() == m.index[352]


def test_a_session_in_two_windows_is_taken_once():
    a, b = _moves(10), _moves(10, seed=2)
    b.index = pd.bdate_range("2001-01-10", periods=10).strftime("%Y-%m-%d")
    got = dn.one_series([a, b])
    assert got.index.is_unique and got.index.is_monotonic_increasing and len(got) == 16
    assert got.loc["2001-01-10", "A"] == a.loc["2001-01-10", "A"]


def _days(slope: dict[str, float], seed: int = 5, noise: float = 0.03) -> pd.DataFrame:
    """Every tenth session of 2001 to 2026, 50 names, the trade a sum of `slope` times the names' places, and noise."""
    rng = np.random.default_rng(seed)
    out = []
    for d in pd.bdate_range("2001-08-01", "2026-06-30")[::10].strftime("%Y-%m-%d"):
        x = pd.DataFrame(rng.random((50, len(dn.KNOWN))), columns=dn.KNOWN)
        place = x.rank(pct=True) - 0.5
        pnl = sum(v * place[k] for k, v in slope.items()) + rng.normal(0, noise, 50)
        nxt = {f"next {h}": pnl for h in dn.AHEAD}
        out.append(x.assign(date=d, ticker=[f"T{i}" for i in range(50)], score=x["momentum"], pnl=pnl, **nxt))
    return pd.concat(out, ignore_index=True)


def test_the_looks_are_read_with_their_sign():
    got = dn.looks(_days({"last 5": -0.02, "7 to 12 months": 0.02}))
    assert got["last 5"]["answer"] == "worse" and got["7 to 12 months"]["answer"] == "sure" and got["last 21"]["answer"] != "sure"
    assert got["7 to 12 months"]["mean"] == pytest.approx(0.02 * 0.8, abs=0.003)                     # the mean places of the two outer fifths are 0.8 apart
    assert set(got["last 5"]["next"]) == {"10 sessions", "25 sessions", "63 sessions"}


def test_the_score_chosen_beforehand_finds_what_is_there_and_nothing_in_noise():
    d = _days({"last 5": -0.02, "volatility": 0.01})
    r = dn.walk_forward(d)
    assert r["the new score"]["answer"] == "sure" and r["the new score"]["mean"] > r["today's score"]["mean"] + 0.01
    assert set(r["weights"]) == {"2008-2011", "2012-2014", "2015-2018", "2019-2022", "2023-2026"}
    assert all(w["last 5"] == pytest.approx(-0.02, abs=0.004) and w["volatility"] == pytest.approx(0.01, abs=0.004) for w in r["weights"].values())
    answers = [dn.walk_forward(_days({}, seed=s))["the new score"]["answer"] for s in range(4)]
    assert answers.count("sure") <= 1, answers


def test_a_windows_weights_never_read_the_window():
    d = _days({"last 5": -0.02})
    turned = d.assign(pnl=np.where(d["date"] >= "2012", -d["pnl"], d["pnl"]))
    a, b = dn.walk_forward(d)["weights"], dn.walk_forward(turned)["weights"]
    assert a["2008-2011"] == b["2008-2011"] and a["2012-2014"] == b["2012-2014"] and a["2015-2018"] != b["2015-2018"]


def test_the_bar_on_the_trades():
    d = _days({"momentum": 0.03})
    r = dn.over_the_bar(d)
    assert r["over less under"]["mean"] == pytest.approx(0.03 * 0.5, abs=0.003)                      # places over 0.6 mean 0.3 over the middle, under it 0.2 under
    assert r["0.50 to 0.60, less over the bar"]["mean"] < 0 and r["0.00 to 0.40, less over the bar"]["mean"] < r["0.40 to 0.50, less over the bar"]["mean"]


def test_the_names_and_days_that_are_read():
    days = ["2024-01-02", "2024-01-03", "2024-01-04"]
    sig = {"signal_score": 0.7, "components": (0.1, 0.2, 0.3, 0.4, 1.0)}
    pre = {"signal_cache": {("A", d): sig for d in days} | {("B", days[0]): sig}, "vix_cache": {days[1]: 30.0}}
    P = {"tickers": ["A", "B"], "days": days, "sector": {"A": "Tech", "B": "Energy"}, "close": pd.DataFrame({"A": [1.0, 1.0, 1.0], "B": [np.nan, 1.0, 1.0]}, index=days)}
    got = dn.name_days(pre, P, 30)
    assert [(r.date, r.ticker) for r in got.itertuples()] == [("2024-01-02", "A")]                    # VIX at 30, no close, the last session
    assert list(got.loc[0, list(dn.PARTS)]) == [0.1, 0.2, 0.3, 0.4]


def test_the_windows_moves_come_from_their_own_prices():
    idx = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    raw = pd.DataFrame({("A", "Close"): [10.0, 11.0, np.nan], ("XT", "Close"): [1.0, 1.0, 2.0]}, index=idx)
    raw.columns = pd.MultiIndex.from_tuples(raw.columns)
    got = dn.moves({"raw_data": raw, "ticker_sector": {"A": "Tech", "GONE": "Tech"}, "sector_etf": {"Tech": "XT", "Energy": None}, "trading_days": [date(2024, 1, 3)]})
    assert list(got.columns) == ["A", "XT"] and got.loc["2024-01-03", "A"] == pytest.approx(0.1) and got.loc["2024-01-04", "XT"] == pytest.approx(1.0)


def test_the_bars_brake_and_the_commit(tmp_path):
    rng = np.random.default_rng(2)
    raw = {}
    for k, w in enumerate(wh.RUNS):
        rows = [{"arm": a, "draw": n, "returns": list(rng.normal(0.0004 - 0.0006 * (a == "no bar"), 0.004, 500)), "trades": 10, "closed_fall": 0.1, "positions": 5.0, "invested": 0.5, "at_limit": 0.0}
                for a in dn.BARS for n in (1, 2, 3)]
        raw[w] = {"books": rows, "producer": {"commit": "a" if k else "b"}}
        (tmp_path / f"runs_{w}.json").write_text(json.dumps(raw[w]))
    got = dn.books(raw)
    assert got["the brake stops"]["no bar"] and set(got["the brake stops"]) == set(dn.BARS) - {"bar 0.60"}
    with pytest.raises(ValueError, match="more than one commit"):
        dn.table(tmp_path)
