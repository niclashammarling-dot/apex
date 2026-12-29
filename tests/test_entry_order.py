"""backend/entry_order.py: the figures a book without a score bar is ordered by are the ones the test read (S30, S29's package), and
an order that cannot be given stops the buying with its cause."""
import json
import os
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from backend import entry_order as eo
from backend.backtest import direction_2026_12 as dr

OF = {"A": "Tech", "B": "Tech", "C": "Energy", "D": "Energy", "E": "Health"}
FUND = {"Tech": "XT", "Energy": "XE"}                                              # Health has no fund
W = {k: float(i) for i, k in enumerate(eo.KNOWN, 1)}


def _closes(sessions: int = 300, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end="2026-12-23", periods=sessions).strftime("%Y-%m-%d")
    c = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.015, (sessions, 7)), axis=0)), index=days, columns=[*OF, "XT", "XE"])
    c.iloc[: sessions - 100, 3] = np.nan                                           # D was listed a hundred sessions ago
    return c


def test_the_figures_are_the_test_s_own_to_the_last_decimal():
    c = _closes()
    mine = eo.figures(c, OF, FUND)
    theirs = dr.known_at(c.pct_change(fill_method=None), OF, FUND)
    theirs = theirs[theirs["date"] == c.index[-1]].dropna(subset=["volatility"]).set_index("ticker")
    assert set(mine.index) == set(theirs.index) == {"A", "B", "C", "E"}            # D has no year behind it
    pd.testing.assert_frame_equal(mine.sort_index(), theirs[mine.columns].sort_index(), check_names=False)
    assert {**eo.LOOKS} == dr.LOOKS and [*eo.PARTS] == [*dr.PARTS] and eo.KNOWN == dr.KNOWN and (eo.YEAR, eo.VOL_DAYS) == (dr.YEAR, dr.VOL_DAYS)


def test_the_place_is_the_weighted_sum_of_places():
    known = pd.DataFrame({k: [1.0, 2.0, 3.0] for k in eo.KNOWN}, index=["LOW", "MID", "HIGH"])
    assert eo.places(known, W) == {"LOW": pytest.approx(1 / 3), "MID": pytest.approx(2 / 3), "HIGH": 1.0}
    assert eo.places(known, {k: -v for k, v in W.items()})["LOW"] == 1.0
    known.loc["MID", "last 5"] = np.nan
    assert set(eo.places(known, W)) == {"LOW", "HIGH"}


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    monkeypatch.setattr(eo, "CLOSES_PATH", tmp_path / "closes.parquet")
    monkeypatch.setattr(eo, "WEIGHTS_PATH", tmp_path / "weights.json")
    (tmp_path / "weights.json").write_text(json.dumps({"weights": W}))
    asked = []

    def source(symbols, start):
        asked.append(sorted(symbols))
        return _closes()[symbols]
    monkeypatch.setattr(eo, "_download", source)
    monkeypatch.setattr(eo, "_added", lambda symbols: [])                          # these letters are our own names (the added ones: tests/test_demo_widened.py)
    return tmp_path, asked


def _signals(names="ABCDE") -> list[dict]:
    return [{"ticker": t, "momentum_score": 0.1 * i, "volume_score": 0.5, "trend_score": 0.5, "rs_score": 0.5} for i, t in enumerate(names)]


def test_the_order_is_fetched_once_an_hour_and_leaves_out_what_it_cannot_place(shelf):
    _path, asked = shelf
    now = datetime.now(UTC)
    first = eo.order(_signals(), OF, FUND, now)
    assert set(first) == {"A", "B", "C", "E"} and asked == [["A", "B", "C", "D", "E", "XE", "XT"]]
    assert eo.order(_signals(), OF, FUND, now + timedelta(minutes=30)) == first and len(asked) == 1
    eo.order(_signals(), OF, FUND, now + timedelta(minutes=90))
    assert len(asked) == 2


def test_a_failed_fetch_uses_the_stored_closes_one_session_and_then_stops(shelf, monkeypatch):
    _path, _ = shelf
    now = datetime.now(UTC)
    eo.order(_signals(), OF, FUND, now)
    monkeypatch.setattr(eo, "_download", lambda *a: (_ for _ in ()).throw(ValueError("the download gave no rows")))
    old = (now - timedelta(hours=3)).timestamp()
    os.utime(eo.CLOSES_PATH, (old, old))
    monkeypatch.setattr("backend.market_calendar.trading_days_since", lambda ts: 1)
    assert eo.order(_signals(), OF, FUND, now)
    monkeypatch.setattr("backend.market_calendar.trading_days_since", lambda ts: 2)
    with pytest.raises(eo.OrderUnavailable, match="the download gave no rows; the stored ones end 2026-12-23, 2 sessions ago"):
        eo.order(_signals(), OF, FUND, now)
    eo.CLOSES_PATH.unlink()
    with pytest.raises(eo.OrderUnavailable, match="none stored"):
        eo.order(_signals(), OF, FUND, now)


def test_a_download_with_holes_is_a_failure(shelf, monkeypatch):
    c = _closes()
    c[["A", "B", "C"]] = np.nan
    monkeypatch.setattr(eo, "_download", lambda symbols, start: c[symbols])
    with pytest.raises(eo.OrderUnavailable, match="no closes for 3 of 7"):
        eo.order(_signals(), OF, FUND)


def test_weights_for_other_figures_give_no_order(shelf):
    path, _ = shelf
    (path / "weights.json").write_text(json.dumps({"weights": {**W, "a new look": 1.0}}))
    with pytest.raises(eo.OrderUnavailable, match="a new look"):
        eo.order(_signals(), OF, FUND)
    (path / "weights.json").unlink()
    with pytest.raises(eo.OrderUnavailable, match="weights unreadable"):
        eo.order(_signals(), OF, FUND)


def test_the_book_s_weights_are_every_window_s_formula_over_all_the_trades():
    rng = np.random.default_rng(5)
    days = list(pd.bdate_range("2010-01-04", periods=40).strftime("%Y-%m-%d"))
    d = pd.DataFrame({"date": np.repeat(days, 50), "ticker": np.tile([f"N{k}" for k in range(50)], 40), **{k: rng.normal(size=2000) for k in dr.KNOWN}})
    d["pnl"] = 0.02 * (d.groupby("date")["7 to 12 months"].rank(pct=True) - 0.5) + rng.normal(0, 0.001, 2000)
    r = dr.for_the_book(d)
    assert r["weights"]["7 to 12 months"] == pytest.approx(0.02, abs=0.001) and abs(r["weights"]["last 5"]) < 0.001
    assert set(r["weights"]) == set(eo.KNOWN) and (r["from"], r["to"], r["days"]) == (days[0], days[-1], 40)


def test_the_download_gives_closes_by_day_and_its_failures_are_the_fetch_s(monkeypatch):
    import yfinance as yf

    from backend.data import yahoo_bars
    days = pd.DatetimeIndex(["2026-12-21", "2026-12-22", "2026-12-23"])
    raw = pd.concat({"Close": pd.DataFrame({"A": [1.0, 2.0, np.nan], "XT": [5.0, 6.0, np.nan]}, index=days), "Volume": pd.DataFrame({"A": [1, 1, 1], "XT": [1, 1, 1]}, index=days)}, axis=1)
    asked = {}
    from backend.data import daily_bars
    monkeypatch.setattr(daily_bars, "last_finished", lambda now=None: date(2026, 12, 22))                                        # 12-23 is not over yet
    monkeypatch.setattr(yahoo_bars, "download", lambda symbols, **kw: asked.update(kw, symbols=symbols) or raw)
    got = eo._download(["A", "XT"], "2025-11-01")
    assert list(got.index) == ["2026-12-21", "2026-12-22"] and got.loc["2026-12-22"].to_dict() == {"A": 2.0, "XT": 6.0}       # a day without any close is none
    assert asked["symbols"] == ["A", "XT"] and asked["start"] == "2025-11-01" and asked["timeout"] == 30 and asked["bound_s"] == yahoo_bars.BOUND_MANY_S
    monkeypatch.setattr(daily_bars, "last_finished", lambda now=None: date(2026, 12, 23))
    monkeypatch.setattr(daily_bars, "bars", lambda *a, **kw: {})
    daily_bars.forget()
    with pytest.raises(ValueError, match="a finished session lacks its close for 2 of 2"):                                         # and once it is, a close that nobody has is told
        eo._download(["A", "XT"], "2025-11-01")
    monkeypatch.setattr(yahoo_bars, "download", lambda *a, **kw: pd.DataFrame())
    with pytest.raises(ValueError, match="no rows"):
        eo._download(["A"], "2025-11-01")

    def limited(*a, **kw):
        raise yf.exceptions.YFRateLimitError()
    monkeypatch.setattr(yahoo_bars, "download", limited)
    with pytest.raises(ValueError, match="YFRateLimitError"):
        eo._download(["A"], "2025-11-01")

    def silent(*a, **kw):
        raise TimeoutError("Yahoo gave no answer")
    monkeypatch.setattr(yahoo_bars, "download", silent)
    with pytest.raises(ValueError, match="TimeoutError: Yahoo gave no answer"):
        eo._download(["A"], "2025-11-01")


def test_closes_that_cannot_be_read_are_fetched_and_written_over(shelf):
    """A half-written file ended every cycle until somebody took it away (2026-12-27)."""
    eo.CLOSES_PATH.write_bytes(b"PAR1 and then nothing")
    assert set(eo.closes(["A", "B"])) == {"A", "B"} and shelf[1] == [["A", "B"]]
    assert set(eo.closes(["A", "B"])) == {"A", "B"} and len(shelf[1]) == 1                  # and what was written can be read
    eo.CLOSES_PATH.write_bytes(b"PAR1 and then nothing")
    with pytest.raises(eo.OrderUnavailable):
        eo.closes(["A", "B"], fetch=False)
