"""Universe expansion candidates, 2026-12: a descriptive table per tradable sector (Niclas 2026-12-02: "en lista").

Each tradable APEX sector (get_sectors() minus EXCLUDED_SECTORS) gets the S&P 500 and S&P 400 members its GICS
classification maps to, plus the names already in it. Columns: 3-year CAGR, 12-1 momentum, volatility, max drawdown,
median dollar volume, correlation to the sector ETF, and whether the name is already in the universe. Sorted by CAGR,
as asked. This is a description, not a selection rule. Whether trailing CAGR predicts the next months' return within a
sector is a separate, pre-registered test on point-in-time membership (vault scope, M5's lists), so nothing here
ranks a name for the universe.

GICS → APEX sector: sub-industry first (Semiconductors, Aerospace & Defense, Homebuilding, the Transportation
industry group), then the GICS sector. APEX's own placements differ from GICS in places (NVDA, AMD, AVGO and QCOM sit
in Technology; BA and GE in Industrials), so a name already in the universe keeps the sector it trades in and the
GICS sub-industry is shown beside it. A GICS sector or sub-industry no rule names is reported, never dropped.

Sources: Wikipedia's constituent tables (raw HTML read from OUTDIR/raw, sha256 into the producer block) and Alpaca daily
bars (SIP, adjustment=all, so splits and dividends are in every return). Reads no DB; writes only OUTDIR.

Usage: python -m backend.backtest.universe_candidates_2026_12 OUTDIR [--as-of YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backend.backtest import unread

REPO = Path(__file__).resolve().parents[2]

# GICS sub-industry → APEX sector, read before the GICS sector (the Transportation industry group's sub-industries,
# GICS 2023 names; the four absent from today's two lists are kept so a later list maps them too).
GICS_SUB_TO_APEX = {
    "Semiconductors": "Semiconductors",
    "Semiconductor Materials & Equipment": "Semiconductors",
    "Aerospace & Defense": "Defense",
    "Homebuilding": "Homebuilders",
    "Air Freight & Logistics": "Transportation",
    "Passenger Airlines": "Transportation",
    "Marine Transportation": "Transportation",
    "Rail Transportation": "Transportation",
    "Cargo Ground Transportation": "Transportation",
    "Passenger Ground Transportation": "Transportation",
    "Airport Services": "Transportation",
    "Highways & Railtracks": "Transportation",
    "Marine Ports & Services": "Transportation",
}
GICS_SECTOR_TO_APEX = {
    "Information Technology": "Technology",
    "Health Care": "Healthcare",
    "Energy": "Energy",
    "Industrials": "Industrials",
    "Consumer Discretionary": "ConsumerDisc",
    "Communication Services": "Communication",
    "Real Estate": "RealEstate",
    "Financials": "Financials",
    "Consumer Staples": "ConsumerStaples",
    "Utilities": "Utilities",
    "Materials": "Materials",
}
SOURCES = {"500": "sp500.html", "400": "sp400.html"}
SESSIONS_YEAR = 252
SESSIONS_MONTH = 21
DOLLAR_VOLUME_SESSIONS = 63


def map_sector(gics_sector: str, gics_sub: str) -> str | None:
    """APEX sector for a GICS pair, sub-industry first; None when no rule names the pair."""
    return GICS_SUB_TO_APEX.get(gics_sub) or GICS_SECTOR_TO_APEX.get(gics_sector)


def parse_constituents(html: str, index_label: str) -> list[dict]:
    """The first table on a Wikipedia constituents page that carries Symbol and both GICS columns."""
    for t in pd.read_html(StringIO(html)):
        cols = [str(c) for c in t.columns]
        if {"Symbol", "GICS Sector", "GICS Sub-Industry"} <= set(cols):
            return [{"symbol": str(r["Symbol"]).strip(), "security": str(r.get("Security", "")).strip(),
                     "gics_sector": str(r["GICS Sector"]).strip(), "gics_sub": str(r["GICS Sub-Industry"]).strip(),
                     "index": index_label} for _, r in t.iterrows()]
    raise ValueError(f"no constituents table (Symbol, GICS Sector, GICS Sub-Industry) in the S&P {index_label} page")


def universe_map(sectors: dict) -> dict[str, str]:
    """ticker → the APEX sector it trades in."""
    return {t: s for s, v in sectors.items() for t in v["tickers"]}


def cagr_3y(close: pd.Series, as_of: date) -> float | None:
    """(P[as_of] / P[last session on or before as_of − 3 years]) ** (1/3) − 1; None when history is shorter."""
    c = close[close.index <= pd.Timestamp(as_of)]
    if c.empty:
        return None
    anchor = pd.Timestamp(as_of) - pd.DateOffset(years=3)
    before = c[c.index <= anchor]
    if before.empty or (anchor - before.index[-1]).days > 7:
        return None
    return float((c.iloc[-1] / before.iloc[-1]) ** (1 / 3) - 1)


def momentum_12_1(close: pd.Series) -> float | None:
    """P[t − 21 sessions] / P[t − 252 sessions] − 1 (the most recent month left out)."""
    if len(close) < SESSIONS_YEAR + 1:
        return None
    return float(close.iloc[-1 - SESSIONS_MONTH] / close.iloc[-1 - SESSIONS_YEAR] - 1)


def volatility(close: pd.Series) -> float | None:
    """Annualised standard deviation of the last 252 daily log returns."""
    if len(close) < SESSIONS_YEAR + 1:
        return None
    r = np.log(close.iloc[-SESSIONS_YEAR - 1:]).diff().dropna()
    return float(r.std(ddof=1) * math.sqrt(SESSIONS_YEAR))


def max_drawdown(close: pd.Series) -> float | None:
    """Largest peak-to-trough fall over the series given, as a negative fraction."""
    if len(close) < 2:
        return None
    return float((close / close.cummax() - 1).min())


def median_dollar_volume(close: pd.Series, volume: pd.Series) -> float | None:
    """Median of close × volume over the last 63 sessions."""
    if len(close) < DOLLAR_VOLUME_SESSIONS:
        return None
    return float((close * volume).iloc[-DOLLAR_VOLUME_SESSIONS:].median())


def etf_correlation(close: pd.Series, etf_close: pd.Series | None) -> float | None:
    """Pearson correlation of daily returns with the sector ETF over the last 252 sessions both have."""
    if etf_close is None:
        return None
    both = pd.concat([close.pct_change(), etf_close.pct_change()], axis=1, join="inner").dropna().iloc[-SESSIONS_YEAR:]
    if len(both) < 200:
        return None
    return float(both.iloc[:, 0].corr(both.iloc[:, 1]))


def row_metrics(bars: pd.DataFrame | None, etf_close: pd.Series | None, as_of: date) -> dict:
    """All metrics for one name's daily bars (index: session date; columns close, volume) up to as_of."""
    empty = {"cagr_3y": None, "mom_12_1": None, "vol": None, "max_dd": None, "med_dollar_vol": None,
             "corr_etf": None, "first_bar": None, "last_bar": None, "bars": 0, "flag": "no bars"}
    if bars is None or bars.empty:
        return empty
    b = bars[bars.index <= pd.Timestamp(as_of)]
    if b.empty:
        return empty
    close, vol = b["close"], b["volume"]
    window = close[close.index >= pd.Timestamp(as_of) - pd.DateOffset(years=3)]
    cagr = cagr_3y(close, as_of)
    flags = []
    if cagr is None:
        flags.append("history < 3y")
    if b.index[-1].date() < as_of:
        flags.append(f"stale: last bar {b.index[-1].date()}")
    if len(close) > 30 and close.iloc[-10:].nunique() == 1:
        flags.append("flat last 10 sessions")          # the TPH signature (2026-06-14): a frozen series, not a missing one
    return {"cagr_3y": cagr, "mom_12_1": momentum_12_1(close), "vol": volatility(close),
            "max_dd": max_drawdown(window if len(window) > 1 else close),
            "med_dollar_vol": median_dollar_volume(close, vol), "corr_etf": etf_correlation(close, etf_close),
            "first_bar": str(b.index[0].date()), "last_bar": str(b.index[-1].date()), "bars": int(len(b)),
            "flag": "; ".join(flags)}


def last_completed_session(etf_bars: dict, today_ny: date) -> date:
    """The latest ETF bar dated before today in New York: a run during the session must not read today's forming bar
    as a close (get_prior_close's rule, 2026-09-14)."""
    ref = [d.date() for b in etf_bars.values() for d in b.index[b.index < pd.Timestamp(today_ny)][-1:]]
    if not ref:
        raise SystemExit("no sector ETF returned a bar before today, so there is no completed session to measure to")
    return max(ref)


def fetch_bars(client, symbols: list[str], start: datetime, end: datetime, chunk: int = 100) -> tuple[dict, list]:
    """Daily SIP bars, adjustment=all, per symbol (index: session date). A chunk that fails is retried one symbol at a
    time, so one bad symbol cannot hide a hundred; symbols with no bars come back in the second list."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    def one(syms):
        req = StockBarsRequest(symbol_or_symbols=syms, timeframe=TimeFrame.Day, start=start, end=end,
                               adjustment=Adjustment.ALL, feed=DataFeed.SIP)
        df = client.get_stock_bars(req).df
        out = {}
        if df is None or df.empty:
            return out
        for sym, g in df.groupby(level=0):
            g = g.droplevel(0)
            g.index = pd.to_datetime(g.index).tz_convert("America/New_York").normalize().tz_localize(None)
            out[sym] = g[["close", "volume"]].astype(float)
        return out

    got, failed = {}, []
    for i in range(0, len(symbols), chunk):
        part = symbols[i:i + chunk]
        try:
            got.update(one(part))
        except Exception:
            for s in part:
                try:
                    got.update(one([s]))
                except Exception as e:
                    failed.append(f"{s}: {type(e).__name__}: {str(e)[:120]}")
    missing = [s for s in symbols if s not in got and not any(f.startswith(f"{s}:") for f in failed)]
    return got, failed + [f"{s}: no bars returned" for s in missing]


def build_table(constituents: list[dict], bars: dict, sectors: dict, excluded, as_of: date) -> tuple[pd.DataFrame, list]:
    """One row per name in a tradable sector: candidates from the lists, plus every name already in the universe.
    Returns the table and the GICS pairs no rule mapped."""
    uni = universe_map(sectors)
    tradable = {s for s in sectors if s not in excluded}
    etf = {s: (bars.get(v["etf"])["close"] if bars.get(v["etf"]) is not None else None) for s, v in sectors.items()}
    rows, unmapped, seen = [], [], set()
    for c in constituents:
        if c["symbol"] in seen:
            continue
        seen.add(c["symbol"])
        mapped = map_sector(c["gics_sector"], c["gics_sub"])
        if mapped is None:
            unmapped.append(f'{c["symbol"]}: {c["gics_sector"]} / {c["gics_sub"]}')
            continue
        sector = uni.get(c["symbol"], mapped)
        if sector not in tradable:
            continue
        rows.append({"sector": sector, "ticker": c["symbol"], "security": c["security"], "index": c["index"],
                     "gics_sub": c["gics_sub"], "in_universe": c["symbol"] in uni,
                     **row_metrics(bars.get(c["symbol"]), etf.get(sector), as_of)})
    for t, s in uni.items():
        if t in seen or s not in tradable:
            continue
        rows.append({"sector": s, "ticker": t, "security": "", "index": "—", "gics_sub": "", "in_universe": True,
                     **row_metrics(bars.get(t), etf.get(s), as_of)})
    df = pd.DataFrame(rows)
    df = df.sort_values(["sector", "cagr_3y"], ascending=[True, False], na_position="last").reset_index(drop=True)
    return df, unmapped


def _pct(x):
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x * 100:.1f} %"


def _num(x, fmt):
    return "" if x is None or (isinstance(x, float) and math.isnan(x)) else format(x, fmt)


def to_markdown(df: pd.DataFrame, sectors: dict) -> str:
    """Per sector, every row sorted by CAGR (names without 3 years of history last)."""
    out = []
    for s, g in df.groupby("sector", sort=True):
        out.append(f"## {s} (ETF {sectors[s]['etf']}): {len(g)} names, {int(g['in_universe'].sum())} in the universe\n")
        out.append("| # | Ticker | Index | GICS sub-industry | CAGR 3y | Mom 12-1 | Vol | Max DD | Med $vol (M) | Corr ETF | In universe | Flag |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for i, r in enumerate(g.itertuples(index=False), 1):
            dv = None if r.med_dollar_vol is None or pd.isna(r.med_dollar_vol) else r.med_dollar_vol / 1e6
            out.append(f"| {i} | {r.ticker} | {r.index} | {r.gics_sub} | {_pct(r.cagr_3y)} | {_pct(r.mom_12_1)} | "
                       f"{_pct(r.vol)} | {_pct(r.max_dd)} | {_num(dv, ',.0f')} | {_num(r.corr_etf, '.2f')} | "
                       f"{'yes' if r.in_universe else ''} | {r.flag} |")
        out.append("")
    return "\n".join(out)


def producer_block(outdir: Path, as_of: date, argv: list[str]) -> dict:
    """Commit, a clean-tree check on this file, the raw pages' sha256 and the fetch settings."""
    rel = Path(__file__).resolve().relative_to(REPO)
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", str(rel)],
                           capture_output=True, text=True).stdout.strip()
    return {"producer": str(rel), "commit": head, "file_clean": dirty == "", "argv": argv, "as_of": str(as_of),
            "raw_sha256": {k: hashlib.sha256((outdir / "raw" / v).read_bytes()).hexdigest() for k, v in SOURCES.items()},
            "bars": "Alpaca daily, feed SIP, adjustment all", "generated_at": datetime.now(timezone.utc).isoformat()}


def main(argv: list[str] | None = None, client=None, sectors: dict | None = None, excluded=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("outdir")
    ap.add_argument("--as-of", help="last session to measure to (default: the last completed session, the latest ETF bar before today in New York)")
    a = ap.parse_args(argv)
    outdir = Path(a.outdir)
    if sectors is None:
        from backend.config import EXCLUDED_SECTORS
        from backend.ticker_config import get_sectors
        sectors, excluded = get_sectors(), EXCLUDED_SECTORS
    if client is None:
        from alpaca.data.historical import StockHistoricalDataClient

        from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY
        client = StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
    cons = [r for k, f in SOURCES.items() for r in parse_constituents((outdir / "raw" / f).read_text(), k)]
    symbols = sorted({c["symbol"] for c in cons} | set(universe_map(sectors)) | {v["etf"] for v in sectors.values()})
    now = datetime.now(timezone.utc)
    last = min(now - timedelta(minutes=16), datetime.fromisoformat(f"{unread.until()}T23:59:00+00:00"))      # which names to add is a choice too
    bars, failed = fetch_bars(client, symbols, now - timedelta(days=3 * 366 + 60), last)
    if a.as_of:
        as_of = date.fromisoformat(a.as_of)
    else:
        as_of = last_completed_session({v["etf"]: bars[v["etf"]] for v in sectors.values() if v["etf"] in bars},
                                       datetime.now(ZoneInfo("America/New_York")).date())
    df, unmapped = build_table(cons, bars, sectors, excluded, as_of)
    outdir.mkdir(parents=True, exist_ok=True)
    df.to_csv(outdir / "candidates.csv", index=False)
    meta = producer_block(outdir, as_of, argv)
    meta.update({"symbols_requested": len(symbols), "symbols_with_bars": len(bars), "fetch_failures": failed,
                 "gics_unmapped": unmapped, "rows": int(len(df)), "rows_in_universe": int(df["in_universe"].sum())})
    (outdir / "producer.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    (outdir / "candidates.md").write_text(f"# Universe candidates as of {as_of}\n\n" + to_markdown(df, sectors))
    print(f"as of {as_of}: {len(df)} rows ({meta['rows_in_universe']} in the universe), {len(bars)} of {len(symbols)} "
          f"symbols with bars, {len(failed)} fetch failures, {len(unmapped)} GICS pairs unmapped → {outdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
