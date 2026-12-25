"""Where the prices come from: do the sources agree, and how often has Yahoo left out the session before?

    venv/bin/python scripts/price_sources.py compare                 # the same minute from Yahoo and Alpaca, demo's own names; asks both
    venv/bin/python scripts/price_sources.py missing --db PATH       # every stored poll row: does its 20-day average hold the session before?
    venv/bin/python scripts/price_sources.py beside [--since DAY]    # R235's two limits and R233's week, from the row each poll leaves

Read only: nothing is stored. `compare` asks Yahoo once a name, as one poll does. `missing` takes the closes from Alpaca and sets each stored
20-day average beside the two it could be, with the session before and without. Vault
2026-12-23-apex-where-the-prices-come-from-when-the-list-grows-scope.md. exit 0; 1 when a source gave nothing.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

NEAR = 0.0003                                # a stored average this near a reading, as a share of the price, is that reading
APART = 0.0008                               # the two readings must lie this far apart to be told from each other
FIRST = (5, 14, 30)                          # how many of the order's first names are counted as the same
QUOTE = "https://query1.finance.yahoo.com/v7/finance/quote?"


def parts(frames: dict[str, pd.DataFrame], sectors: dict) -> pd.DataFrame:
    """Name x price, the four parts and the score, as the poll scores a name (its sector fund's drop and SPY's return included)."""
    from backend.config import SPY_TICKER
    from backend.regime.regime_bayes import load_regime_state
    from backend.signals import aggregator, momentum, relative_strength, trend, volume
    spy = frames[SPY_TICKER]["Close"]
    market, state, out = float(spy.iloc[-1] / spy.iloc[-20] - 1), load_regime_state(), {}
    for cfg in sectors.values():
        fund = frames[cfg["etf"]]["Close"]
        drop = 1.0 if fund.iloc[-1] >= fund.iloc[-20:].mean() else 0.85
        for t in cfg["tickers"]:
            if t not in frames:
                continue
            m, v, r, s = momentum.compute(frames[t]), volume.compute(frames[t]), trend.compute(frames[t]), relative_strength.compute(frames[t], market)
            four = (m.get("momentum_score"), v["volume_score"], r["trend_score"], s["rs_score"])
            if None in four:
                continue
            out[t] = dict(zip(("momentum_score", "volume_score", "trend_score", "rs_score"), four), price=m["price"], volume=v["volume"],
                          signal_score=min(max(aggregator.compute(*four, regime_state=state) * drop, 0.0), 1.0))
    return pd.DataFrame.from_dict(out, orient="index")


def places(p: pd.DataFrame, year: pd.DataFrame, sectors: dict) -> dict[str, float]:
    """Name -> its place in the day's order, from a year of closes whose last row is set to the prices of `p`."""
    from backend import entry_order as eo
    y = year.copy()
    y.loc[y.index[-1], p.index] = p["price"]
    looks = eo.figures(y, {t: s for s, c in sectors.items() for t in c["tickers"] if t in p.index}, {s: c["etf"] for s, c in sectors.items()})
    return eo.places(looks.join(p[list(eo.PARTS.values())].rename(columns={c: k for k, c in eo.PARTS.items()})), eo.weights())


def beside(a: pd.DataFrame, b: pd.DataFrame, pa: dict, pb: dict) -> dict:
    """How far `a` stands from `b`: the middle and the worst name for each figure, and how many of the order's first are the same."""
    both = a.index.intersection(b.index)
    out = {"names": len(both)}
    for c in ("price", "signal_score", "momentum_score", "volume_score", "trend_score", "rs_score"):
        e = (a.loc[both, c] - b.loc[both, c]).abs() / (b.loc[both, "price"] if c == "price" else 1)
        out[c] = (float(e.median()), float(e.max()), str(e.idxmax()))
    out["volume"] = float((a.loc[both, "volume"] / b.loc[both, "volume"]).median())
    first = {n: [set(sorted(p, key=p.get, reverse=True)[:n]) for p in (pa, pb)] for n in FIRST}
    out["same among the first"] = {n: len(x & y) for n, (x, y) in first.items()}
    return out


def with_quote(df: pd.DataFrame, q: dict) -> pd.DataFrame:
    """`df` with its last bar as Yahoo's one question for many names gives it."""
    out = df.copy()
    out.loc[out.index[-1], ["Open", "High", "Low", "Close", "Volume"]] = [float(q[k]) for k in (
        "regularMarketOpen", "regularMarketDayHigh", "regularMarketDayLow", "regularMarketPrice", "regularMarketVolume")]
    return out


def compare(log=print) -> int:
    import yfinance as yf
    from yfinance.data import YfData

    from backend import ticker_config
    from backend.config import SPY_TICKER
    from backend.data import daily_bars as bars
    from backend.demo_config import get_demo_config
    opened = set(get_demo_config().get("sectors_opened") or []) | {"Utilities", "ConsumerStaples"}
    sectors = {s: c for s, c in ticker_config.get_sectors().items() if s in ticker_config.tradable_sectors() or s in opened}
    every = [*(t for c in sectors.values() for t in c["tickers"]), *sorted({c["etf"] for c in sectors.values()} | {SPY_TICKER})]
    took = {}

    def ask(name, fn):
        t = time.monotonic()
        got = fn()
        took[name] = time.monotonic() - t
        return got
    yahoo = ask(f"Yahoo, {len(every)} questions", lambda: {t: yf.Ticker(t).history(period="90d", auto_adjust=True)[["Open", "High", "Low", "Close", "Volume"]] for t in every})
    quote = ask("Yahoo, 1 question", lambda: {q["symbol"]: q for q in YfData().get_raw_json(QUOTE, params={"symbols": ",".join(every), "formatted": "false"})["quoteResponse"]["result"]})
    alpaca = ask("Alpaca, a year of every name", lambda: bars.bars(every, datetime.now(UTC).date() - timedelta(days=400)))
    if not yahoo or not alpaca:
        log("PRICE-SOURCES: a source gave nothing")
        return 1
    log("; ".join(f"{k}: {v:.1f} s" for k, v in took.items()))
    through = max(bars.days(alpaca[SPY_TICKER]))
    lack = {t: bars.lacking(df, through) for t, df in yahoo.items()}
    days = sorted({d for v in lack.values() for d in v})
    log(f"sessions Yahoo has no close for: {', '.join(f'{d} on {sum(d in v for v in lack.values())} of {len(every)}' for d in days) or 'none'}")
    whole = {t: bars.put_back(df, alpaca[t], lack[t]) for t, df in yahoo.items()}
    year = pd.DataFrame({t: pd.Series(alpaca[t]["Close"].to_numpy(), index=[d.isoformat() for d in bars.days(alpaca[t])]) for t in every}).sort_index()
    books = {"Yahoo as it answers": (yahoo, year.drop(index=[d.isoformat() for d in days if d.isoformat() in year.index])), "Yahoo, the sessions put back": (whole, year),
             "Alpaca": ({t: df.iloc[-90:] for t, df in alpaca.items()}, year), "Yahoo, one question for today's bar": ({t: with_quote(df, quote[t]) for t, df in whole.items()}, year)}
    got = {k: parts(f, sectors) for k, (f, _) in books.items()}
    place = {k: places(got[k], y, sectors) for k, (_, y) in books.items()}
    base = "Yahoo, the sessions put back"
    for k in books:
        if k != base:
            b = beside(got[k], got[base], place[k], place[base])
            log(f"{k} beside {base}, {b['names']} names: " + "; ".join(f"{c} {b[c][0]:.4f} (worst {b[c][1]:.4f} {b[c][2]})" for c in ("price", "signal_score", "volume_score", "rs_score"))
                + f"; volume {b['volume']:.3f}; the same among the first " + ", ".join(f"{n}: {v}" for n, v in b["same among the first"].items()))
    return 0


def told_apart(rows: pd.DataFrame, closes: pd.DataFrame) -> pd.DataFrame:
    """Stored rows (day, ts, ticker, price, ma20) -> those whose average can be told: does it hold the session before (`whole`) or not (`lacks`)?"""
    at, out = {d: i for i, d in enumerate(closes.index)}, []
    for r in rows.itertuples():
        i = at.get(r.day)
        if i is None or i < 21 or r.ticker not in closes:
            continue
        x = closes[r.ticker].to_numpy(float)
        whole, lacks = np.mean([*x[i - 19:i], r.price]), np.mean([*x[i - 20:i - 1], r.price])
        if not abs(whole - lacks) / r.price >= APART:
            continue
        a, b = abs(r.ma20 - whole) / r.price, abs(r.ma20 - lacks) / r.price
        out.append((r.day, r.ts, r.ticker, a < NEAR and a < b, b < NEAR and b < a))
    return pd.DataFrame(out, columns=["day", "ts", "ticker", "whole", "lacks"])


def missing(db: Path, log=print, client=None) -> int:
    from backend.data import daily_bars as bars
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    s = pd.read_sql("SELECT timestamp AS ts, ticker, price, ma20 FROM signals WHERE ma20 IS NOT NULL AND price IS NOT NULL", c)
    c.close()
    t = pd.to_datetime(s["ts"], utc=True, format="ISO8601").dt.tz_convert(bars.NY)
    s["day"], clock = t.dt.strftime("%Y-%m-%d"), t.dt.strftime("%H:%M")
    s = s[(clock >= "09:30") & (clock <= "16:20")]
    if s.empty:
        log("PRICE-SOURCES: no stored row in a session")
        return 1
    first = date.fromisoformat(s["day"].min()) - timedelta(days=60)
    got = bars.bars(sorted(s["ticker"].unique()), first, client=client, dividends=False)        # the averages were taken before later dividends
    closes = pd.DataFrame({k: pd.Series(v["Close"].to_numpy(), index=[d.isoformat() for d in bars.days(v)]) for k, v in got.items()}).sort_index()
    told = told_apart(s, closes)
    polls = told.groupby(["day", "ts"])[["whole", "lacks"]].sum().reset_index()
    polls = polls[polls["whole"] + polls["lacks"] >= 2]
    polls["gone"] = polls["lacks"] > polls["whole"]
    by = polls.groupby("day")["gone"].agg(["size", "sum"])
    log(f"{len(polls)} polls on {len(by)} days, {polls['day'].min()} to {polls['day'].max()}: {int(by['sum'].sum())} lacked the session before, on {int((by['sum'] > 0).sum())} days")
    for d, r in by[by["sum"] > 0].iterrows():
        log(f"  {d}: {int(r['sum'])} of {int(r['size'])} polls")
    return 0


def beside_since(since: date | None, log=print) -> int:
    from backend.data import two_sources as ts
    a, w = ts.agree(since), ts.came()
    if not a["polls"]:
        log("PRICE-SOURCES: no poll laid side by side yet")
        return 1
    verdict = "no poll with demo's order in it yet, so no verdict" if not a["ordered"] else "within the limits" if a["agree"] else "not within the limits"
    log(f"since {a['since']}, {a['sessions']} sessions, {a['polls']} polls: the first {ts.FIRST} the same but for one in {a['same']} of {a['ordered']} ({ts.AGREE_POLLS:.0%} asked for), "
        f"{a['other_side']} of {a['names']} names on the other side of their bar ({ts.AGREE_NAMES:.0%} allowed): {verdict}")
    log(f"added names, last {w['sessions']} sessions: {w['scored']} of {w['asked']} prices came; the list may {'' if w['may grow'] else 'not '}grow")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("compare", help="the same minute from both sources")
    b = sub.add_parser("beside", help="the two sources side by side, from price_polls")
    b.add_argument("--since", type=date.fromisoformat, default=None)
    m = sub.add_parser("missing", help="how often the session before was left out")
    m.add_argument("--db", type=Path, default=ROOT / "data" / "apex.db")
    a = ap.parse_args(argv)
    print(f"PRICE-SOURCES: {a.what} at {datetime.now(UTC).isoformat(timespec='seconds')}")
    return compare() if a.what == "compare" else beside_since(a.since) if a.what == "beside" else missing(a.db)


if __name__ == "__main__":
    raise SystemExit(main())
