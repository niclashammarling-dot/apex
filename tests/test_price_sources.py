"""scripts/price_sources.py: do the sources agree, and how often was the session before left out (vault
2026-12-23-apex-where-the-prices-come-from-when-the-list-grows-scope.md)."""
import importlib.util
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tests.book_cfg import demo_cfg

spec = importlib.util.spec_from_file_location("price_sources", Path(__file__).resolve().parents[1] / "scripts" / "price_sources.py")
ps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ps)


def _closes(n=60, names=("AAA", "BBB", "CCC")):
    rng = np.random.default_rng(3)
    days = [d.date().isoformat() for d in pd.bdate_range("2026-08-03", periods=n)]
    return pd.DataFrame({t: 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n))) for t in names}, index=days)


def _row(c, day, t, gone, ts="x"):
    i = list(c.index).index(day)
    x, price = c[t].to_numpy(), float(c[t].iloc[i]) * 1.01
    before = [*x[i - 20:i - 1]] if gone else [*x[i - 19:i]]
    return {"day": day, "ts": ts, "ticker": t, "price": price, "ma20": float(np.mean([*before, price]))}


def test_a_stored_average_says_whether_it_held_the_session_before():
    c = _closes()
    rows = pd.DataFrame([_row(c, c.index[k], t, gone) for k in (30, 40, 50) for t in c for gone in (False, True)])
    told = ps.told_apart(rows, c)
    assert len(told) >= 12 and (told["whole"] ^ told["lacks"]).all()
    asked = rows.assign(gone=[False, True] * 9).set_index(["day", "ticker"])
    for r in told.itertuples():
        assert r.whole or r.lacks
    assert told["whole"].sum() == told["lacks"].sum() and set(asked["gone"]) == {False, True}


def test_a_day_without_enough_before_it_and_an_unknown_name_are_left_out():
    c = _closes()
    rows = pd.DataFrame([{**_row(c, c.index[30], "AAA", True), "day": c.index[5]}, {**_row(c, c.index[30], "AAA", True), "ticker": "ZZZ"}])
    assert ps.told_apart(rows, c).empty


def test_the_days_polls_are_counted_from_the_stored_rows(tmp_path, monkeypatch):
    from backend.data import daily_bars
    c, out = _closes(), []
    con = sqlite3.connect(tmp_path / "a.db")
    con.execute("CREATE TABLE signals (timestamp TEXT, ticker TEXT, price REAL, ma20 REAL)")
    for k, gone in ((40, True), (41, False)):
        for t in c:
            r = _row(c, c.index[k], t, gone)
            con.execute("INSERT INTO signals VALUES (?,?,?,?)", (f"{c.index[k]}T15:00:00+00:00", t, r["price"], r["ma20"]))
    con.execute("INSERT INTO signals VALUES (?,?,?,?)", (f"{c.index[41]}T11:00:00+00:00", "AAA", 1.0, 1.0))      # before the open: not a session's row
    con.commit()
    con.close()
    frames = {t: pd.DataFrame({"Close": c[t].to_numpy()}, index=pd.DatetimeIndex([pd.Timestamp(d) for d in c.index]).tz_localize("America/New_York")) for t in c}
    asked = {}
    monkeypatch.setattr(daily_bars, "bars", lambda s, first, **k: asked.update(k, names=s) or frames)
    assert ps.missing(tmp_path / "a.db", log=out.append) == 0
    assert asked["dividends"] is False and asked["names"] == ["AAA", "BBB", "CCC"]
    assert out[0].startswith("2 polls on 2 days") and "1 lacked the session before, on 1 days" in out[0] and out[1] == f"  {c.index[40]}: 1 of 1 polls"
    con = sqlite3.connect(tmp_path / "b.db")
    con.execute("CREATE TABLE signals (timestamp TEXT, ticker TEXT, price REAL, ma20 REAL)")
    con.close()
    assert ps.missing(tmp_path / "b.db", log=out.append) == 1


def _frames(names, funds, n=300, seed=1):
    rng, i = np.random.default_rng(seed), pd.DatetimeIndex(pd.bdate_range("2025-10-01", periods=n)).tz_localize("America/New_York")
    out = {}
    for t in [*names, *funds]:
        c = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, n)))
        out[t] = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": rng.uniform(1e6, 2e6, n)}, index=i)
    return out


def test_two_sources_with_the_same_bars_agree_and_a_lacking_session_moves_the_order():
    from backend.config import SPY_TICKER
    names = [f"N{k}" for k in range(20)]
    sectors = {"Technology": {"etf": "XLK", "tickers": names[:10]}, "Energy": {"etf": "XLE", "tickers": names[10:]}}
    f = _frames(names, ["XLK", "XLE", SPY_TICKER])
    year = pd.DataFrame({t: v["Close"].to_numpy() for t, v in f.items()}, index=[str(d) for d in range(300)])
    p = ps.parts(f, sectors)
    pl = ps.places(p, year, sectors)
    same = ps.beside(p, p, pl, pl)
    assert same["names"] == len(p) >= 15 and same["signal_score"][:2] == (0.0, 0.0) and same["same among the first"][5] == 5 and same["volume"] == 1.0
    g = {t: v.drop(v.index[-2]) for t, v in f.items()}
    q = ps.parts(g, sectors)
    moved = ps.beside(q, p, ps.places(q, year.drop(index="298"), sectors), pl)
    assert moved["rs_score"][1] > 0 and moved["price"][1] == 0.0


def test_the_one_question_sets_the_last_bar_alone():
    f = _frames(["N0"], [])["N0"]
    got = ps.with_quote(f, {"regularMarketOpen": 1, "regularMarketDayHigh": 3, "regularMarketDayLow": 0.5, "regularMarketPrice": 2, "regularMarketVolume": 7})
    assert got.iloc[-1].tolist() == [1, 3, 0.5, 2, 7] and got.iloc[:-1].equals(f.iloc[:-1]) and f.iloc[-1]["Close"] != 2


def test_the_command_names_what_it_does(monkeypatch, capsys):
    monkeypatch.setattr(ps, "compare", lambda: 0)
    assert ps.main(["compare"]) == 0 and "PRICE-SOURCES: compare at" in capsys.readouterr().out
    monkeypatch.setattr(ps, "missing", lambda db: 0 if db.name == "x.db" else 1)
    assert ps.main(["missing", "--db", "x.db"]) == 0
    with pytest.raises(SystemExit):
        ps.main([])


def test_the_same_minute_from_both_with_the_session_yahoo_left_out_named(monkeypatch):
    """compare(): Yahoo without the session before beside Alpaca with it, both through the real scoring and the real order."""
    import yfinance as yf
    import yfinance.data as yd

    from backend import demo_config, ticker_config
    from backend.config import SPY_TICKER
    from backend.data import daily_bars
    from backend.market_calendar import _nyse_year
    names = [f"N{k}" for k in range(20)]
    sectors = {"Technology": {"etf": "XLK", "tickers": names[:10]}, "Energy": {"etf": "XLE", "tickers": names[10:]}}
    days = [d for y in (2025, 2026) for d in _nyse_year(y) if str(d) <= "2026-12-23"][-290:]
    full = _frames(names, ["XLK", "XLE", SPY_TICKER], n=len(days))
    for df in full.values():
        df.index = pd.DatetimeIndex([pd.Timestamp(d) for d in days]).tz_localize("America/New_York")
    asked, out = [], []

    class T:
        def __init__(self, t):
            self.t = t

        def history(self, period, **k):
            asked.append(self.t)
            df = full[self.t]
            return df.drop(df.index[-2]).iloc[-int(period[:-1]):]

    class Data:
        def get_raw_json(self, url, params):
            keys = ("regularMarketOpen", "regularMarketDayHigh", "regularMarketDayLow", "regularMarketPrice", "regularMarketVolume")
            return {"quoteResponse": {"result": [{"symbol": t, **dict(zip(keys, full[t].iloc[-1].tolist()))} for t in params["symbols"].split(",")]}}
    monkeypatch.setattr(yf, "Ticker", T)
    monkeypatch.setattr(yd, "YfData", Data)
    monkeypatch.setattr(ticker_config, "get_sectors", lambda: sectors)
    monkeypatch.setattr(demo_config, "get_demo_config", lambda: demo_cfg(sectors_opened=[]))
    monkeypatch.setattr(daily_bars, "bars", lambda every, start: {t: full[t] for t in every})
    assert ps.compare(log=out.append) == 0
    assert sorted(asked) == sorted([*names, "XLK", "XLE", SPY_TICKER]) and "Yahoo, 23 questions" in out[0] and "Alpaca, a year of every name" in out[0]
    assert out[1] == "sessions Yahoo has no close for: 2026-12-22 on 23 of 23"
    raw, alpaca, one = out[2:]
    assert raw.startswith("Yahoo as it answers beside") and "rs_score 0.0000 (worst 0.0000" not in raw
    for line in (alpaca, one):
        assert "price 0.0000 (worst 0.0000" in line and "rs_score 0.0000 (worst 0.0000" in line and "5: 5, 14: 14" in line
    monkeypatch.setattr(daily_bars, "bars", lambda every, start: {})
    assert ps.compare(log=out.append) == 1 and out[-1] == "PRICE-SOURCES: a source gave nothing"

