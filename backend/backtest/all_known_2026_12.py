"""S50: all that is known of a company together, over a quarter, on years nobody has looked at.

    A=backend.backtest.all_known_2026_12
    venv/bin/python -u -m $A OUTDIR --index INDEXDIR --high HIGHDIR --prices                    # 2008 on from Yahoo, with every split
    venv/bin/python -m $A OUTDIR --index INDEXDIR --high HIGHDIR --early S39DIR --sales SALESDIR --facts FACTS --company S49DIR --filings FILINGS     # all_known.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s50-all-that-is-known-together-over-a-quarter-on-years-nobody-
has-looked-at-preregistration.md. The names of 2010 to 2016 are today's members outside our own list, each on the days it stood in the index;
2017 to 2026 is the index as it was, shown beside. Nine things: S46's five (quarter_2026_12) and S49's four (company_price_2026_12).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import company_price_2026_12 as cp
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import quality_2026_12 as qu
from backend.backtest import quarter_2026_12 as qr
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import short_years_2026_12 as sy

WHY = "raw/notes/2026-12/2026-12-24-apex-s50-all-that-is-known-together-over-a-quarter-on-years-nobody-has-looked-at-preregistration.md"
PRICES_FROM = "2008-06-02"                   # a year and more before the first day read
UNREAD = ("2010-01-04", "2016-12-30")
SEEN = ("2017-01-04", "2026-10-15")
TICKERS = 40                                 # asked for at a time
QUARTER = 63                                 # sessions
FRESH = 63                                   # sessions the market's answer to a report is kept
AT_LEAST = 5                                 # of the nine
NEAR_BACK = [126, 21]                        # sessions back, from and to: two to six months
FAR_BACK = [252, 126]                        # seven to twelve
BACK = dict(zip((qr.NEAR, qr.FAR), (NEAR_BACK, FAR_BACK)))
ENOUGH = 0.005                               # a quarter
SURE = 90                                    # odds of 100
PERHAPS = 60                                 # over this the unread quarter is asked too
NINE = (*qr.FIVE, *cp.FOUR)
ALL = "all nine together"


# ── the prices ────────────────────────────────────────────────────────────────

def fetch_prices(names: list[str], log) -> pd.DataFrame:
    """Session and company with the close (splits taken out), the close with dividends in it, and the split of the day (0: none)."""
    import yfinance as yf
    unread.refuse(cp.LAST, "S50's prices")
    end, out = (pd.Timestamp(cp.LAST) + pd.Timedelta(days=1)).date().isoformat(), []
    for k in range(0, len(names), TICKERS):
        ask = {t.replace(".", "-"): t for t in names[k:k + TICKERS]}
        got = yf.download(list(ask), start=PRICES_FROM, end=end, auto_adjust=False, actions=True, progress=False, group_by="ticker", threads=False)
        for symbol, t in ask.items():
            if symbol in got.columns.get_level_values(0) and len(d := got[symbol].dropna(subset=["Close"])):
                out.append(pd.DataFrame({"date": pd.DatetimeIndex(d.index).strftime("%Y-%m-%d"), "company": t, "split": d["Close"].to_numpy(float), "whole": d["Adj Close"].to_numpy(float), "splits": d["Stock Splits"].fillna(0.0).to_numpy(float)}))
        log(f"{min(k + TICKERS, len(names))} of {len(names)} names asked for, {len(out)} answered")
    if len(out) < 0.8 * len(names):
        raise RuntimeError(f"Yahoo answered for {len(out)} of {len(names)} names")
    return pd.concat(out, ignore_index=True)


def factors(prices: pd.DataFrame) -> dict[str, pd.Series]:
    """{company: day -> how many of today's shares one share of that day has become}."""
    out = {}
    for t, g in prices.sort_values("date").groupby("company"):
        s = g["splits"].where(g["splits"] > 0, 1.0).to_numpy(float)
        after = np.r_[np.cumprod(s[::-1])[::-1][1:], 1.0]                     # a share of the day of the split is a new one already
        out[str(t)] = pd.Series(after, index=g["date"].to_numpy())
    return out


# ── what is known ─────────────────────────────────────────────────────────────

def then_members(rows: list[tuple[str, frozenset[str]]], names: list[str], days: list[str]) -> pd.DataFrame:
    """Name and day for every session the name stood in the index."""
    return pd.DataFrame([(d, t) for d in days for m in [ia.on(rows, d)] for t in names if t in m], columns=["date", "ticker"])


def events(folder: Path, days: list[str]) -> dict[str, list[str]]:
    """The sessions the market answered each company's reports, as far back as `days` go."""
    out = {}
    for f in sorted(folder.glob("*.json")):
        got = [ar.reaction(t, days) for t in json.loads(f.read_text())["received"] if t[:10] >= days[0]]
        out[f.stem] = ar.apart([d for d in got if d])
    return out


def answers(close: pd.DataFrame, spy: pd.Series, found: dict[str, list[str]]) -> pd.DataFrame:
    """Sessions x names: the name's move less SPY's on the day the market last answered a report, FRESH sessions long."""
    over = close.pct_change(fill_method=None).sub(spy.reindex(close.index).pct_change(fill_method=None), axis=0)
    told = pd.DataFrame(False, index=close.index, columns=close.columns)
    for t, es in found.items():
        if t in told:
            told.loc[told.index.isin(es), t] = True
    return over.where(told).ffill(limit=FRESH)


def looked(d: pd.DataFrame, close: pd.DataFrame, spy: pd.Series, found: dict[str, list[str]], season: pd.DataFrame, sound: dict[str, pd.DataFrame], companies: dict[str, pd.DataFrame], price: pd.DataFrame) -> pd.DataFrame:
    """Name and day with the nine, each turned so that the higher is the good side, the mean of its places in them, and its own next quarter."""
    e = d[["date", "ticker"]].copy()
    for look, (a, b) in BACK.items():
        e = e.merge(qr.long(close.shift(b) / close.shift(a) - 1, look), on=["date", "ticker"], how="left")
    e = e.merge(qr.long(answers(close, spy, found), qr.ANSWER), on=["date", "ticker"], how="left")
    e = e.assign(name=s5.plain(e["ticker"]).to_numpy(), reason="held").merge(su.long(-season, qr.SHORT), on=["date", "name"], how="left")
    s = qu.beside(e[["date", "ticker", "reason"]], sound)[["date", "ticker", qu.ALL]].rename(columns={qu.ALL: qr.SOUND})
    e = e.merge(s, on=["date", "ticker"], how="left")
    e = cp.beside(e, companies, price)
    place = e.groupby("date")[list(NINE)].rank(pct=True)
    e = e.assign(**{ALL: place.mean(axis=1).where(place.notna().sum(axis=1) >= AT_LEAST)})
    return e.merge(qr.long(qr.ahead(close, QUARTER), f"next {QUARTER}"), on=["date", "ticker"], how="left")


def of_years(e: pd.DataFrame) -> dict:
    return {"names and days": len(e), "names": int(e["ticker"].nunique()), "from": e["date"].min(), "to": e["date"].max(), "known, of the names and days": {k: float(e[k].notna().mean()) for k in (*NINE, ALL)},
            ALL: qr.cell(e, ALL, QUARTER, 1), "each beside it": {k: qr.cell(e, k, QUARTER, len(NINE)) for k in NINE if e[k].notna().any()}}


def answer(r: dict) -> str:
    c = r[ALL]
    if c["gain a trade"] >= ENOUGH and c["odds of 100"] >= SURE:
        return "a second book that holds for a quarter by this order is scoped"
    return "the unread quarter is asked too, before anything is built" if c["odds of 100"] > PERHAPS else "S46's answer stands on names nobody picked as well"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = ("early", "sales", "facts", "company", "filings")
    ap.add_argument("--index", type=Path, required=True, help="the index's folder: its members by day, the names and closes since 2016")
    ap.add_argument("--high", type=Path, required=True, help="the tables of trades, for the names of our own list and the index since 2017")
    for name in needs:
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--prices", action="store_true")
    a = ap.parse_args(argv)
    if not a.prices and not all(getattr(a, n) for n in needs):
        ap.error(f"the read needs {', '.join('--' + n for n in needs)}")
    a.outdir.mkdir(parents=True, exist_ok=True)
    asked = qu.numbers(a.index)
    ours = {str(x) for x in s5.plain(pd.Series(sorted(json.loads((a.high / "s30" / "runs_IS.json").read_text())["ticker_sector"])))}
    names = [t for t in sorted(asked) if str(s5.plain(pd.Series([t]))[0]) not in ours and t not in ia.SAME]
    if a.prices:
        fetch_prices(names, lambda m: print(m, flush=True)).to_parquet(a.outdir / "prices.parquet", index=False)
        return 0
    spy = ht.spy_closes(a.outdir)
    prices = pd.read_parquet(a.outdir / "prices.parquet")
    days = sorted(prices["date"].unique())
    old = {t: json.loads((a.facts / f"{t}.json").read_text()) for t in asked}
    new = {t: json.loads((a.company / "facts" / f"{t}.json").read_text()) for t in asked}
    sound = {t: qu.of_company(f) for t, f in old.items()}
    season = su.share(*su.daily([(a.early / "sales", sy.sessions()[:-sy.BOTH]), (a.sales, s5.sessions())]), su.SEASON)
    found, told = events(a.filings, days), {}
    of = factors(prices)
    then = then_members(ia.members(a.index / "members.csv"), names, [d for d in days if UNREAD[0] <= d <= UNREAD[1]])
    close = prices.pivot(index="date", columns="company", values="whole")
    told["2010 to 2016, unread"] = of_years(looked(then, close, spy, found, season, sound, {t: cp.of_company(old[t], new[t], f) for t, f in of.items() if t in old}, prices[["date", "company", "split"]]))
    paid = pd.read_parquet(a.company / "closes.parquet")
    since = {str(t): (g.set_index("date")["paid"] / g.set_index("date")["split"]).sort_index() for t, g in paid.groupby("company")}
    bars = pd.read_parquet(a.index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    now = ia.table(a.high / "index", a.high / "s30")[0]
    now = now[now["date"].between(*SEEN)]
    told["2017 to 2026, seen"] = of_years(looked(now, bars[bars.index <= cp.LAST], spy, found, season, sound, {t: cp.of_company(old[t], new[t], since[t]) for t in asked if t in since}, paid[["date", "company", "split"]]))
    archive.write(a.outdir / "all_known.json", {"the answer": answer(told["2010 to 2016, unread"]), **told}, why=WHY)
    print("all_known.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
