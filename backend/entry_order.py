"""The order a book without a score bar buys in: the score whose weights were fitted on earlier years (S30 and S29's package,
2026-12-23; vault 2026-12-23-apex-demo-gets-the-packages-entries-scope.md, item 2).

Eleven figures a name, each as its place among the day's names, times a fixed weight: six looks back at its own closes (the last 5 and
21 sessions, each also less its sector's fund, two to six and seven to twelve months), 60 sessions' volatility, and the four parts of
today's score from the newest poll. The weights are data/entry_order_weights.json, written by
`python -m backend.backtest.direction_2026_12 S30DIR --weights`. tests/test_entry_order.py holds the figures to the test's own.

The closes are one download for every name and fund, at most once an hour, kept in data/entry_order_closes.parquet; a session Yahoo leaves
out is laid in from Alpaca (daily_bars), and one that more than a tenth of the names still lack makes the download a failed one. When it fails the
stored closes serve while they reach the last session but one; after that OrderUnavailable, and the runner buys nothing and says why.
"""
from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from loguru import logger

DATA = Path(__file__).resolve().parents[1] / "data"
WEIGHTS_PATH, CLOSES_PATH = DATA / "entry_order_weights.json", DATA / "entry_order_closes.parquet"
LOOKS = {"last 5": (5, 0, False), "last 5, less the sector": (5, 0, True), "last 21": (21, 0, False), "last 21, less the sector": (21, 0, True),
         "2 to 6 months": (126, 21, False), "7 to 12 months": (252, 126, False)}
VOLATILITY, VOL_DAYS, YEAR = "volatility", 60, 252
PARTS = {"momentum": "momentum_score", "volume": "volume_score", "trend": "trend_score", "relative strength": "rs_score"}
KNOWN = [*LOOKS, *PARTS, VOLATILITY]
HOUR = timedelta(hours=1)                   # how old the closes may be before they are fetched again
CALENDAR_DAYS = 400                         # a year of sessions and a month more
OLDEST_SESSIONS = 1                         # sessions the stored closes may lack when a fetch fails


class OrderUnavailable(RuntimeError):
    """No order can be given: the weights or the closes are missing."""


def weights(path: Path | None = None) -> dict[str, float]:
    try:
        w = json.loads((path or WEIGHTS_PATH).read_text(encoding="utf-8"))["weights"]
    except (OSError, ValueError, KeyError) as e:
        raise OrderUnavailable(f"weights unreadable ({type(e).__name__}: {e})") from e
    if set(w) != set(KNOWN):
        raise OrderUnavailable(f"weights for other figures: {sorted(set(w) ^ set(KNOWN))}")
    return {k: float(w[k]) for k in KNOWN}


def figures(closes: pd.DataFrame, ticker_sector: dict[str, str], sector_etf: dict[str, str]) -> pd.DataFrame:
    """Names x the looks and the volatility at the last close. A name needs a year of moves; where a sector has no fund in `closes`, the
    mean of its names stands for it."""
    moves = closes.pct_change(fill_method=None)
    names = [t for t in ticker_sector if t in moves]
    r = np.log1p(moves[names])
    enough = r.notna().rolling(YEAR).sum().iloc[-1] >= YEAR
    level = r.fillna(0.0).cumsum()
    out = {}
    for look, (a, b, less) in LOOKS.items():
        v = level.iloc[-1 - b] - level.iloc[-1 - a]
        if less:
            fund = {}
            for s in {ticker_sector[t] for t in names}:
                own = moves[[t for t in names if ticker_sector[t] == s]].mean(axis=1)
                etf = sector_etf.get(s)
                f = np.log1p(moves[etf].fillna(own) if etf in moves else own).fillna(0.0).cumsum()
                fund[s] = f.iloc[-1 - b] - f.iloc[-1 - a]
            v = v - pd.Series({t: fund[ticker_sector[t]] for t in names})
        out[look] = v
    out[VOLATILITY] = r.iloc[-VOL_DAYS:].std()
    return pd.DataFrame(out)[enough]


def places(known: pd.DataFrame, w: dict[str, float]) -> dict[str, float]:
    """Name -> its place from 0 to 1 by the weighted places of its figures; only names with every figure."""
    k = known[KNOWN].dropna()
    score = (k.rank(pct=True) - 0.5).to_numpy(float) @ np.array([w[c] for c in KNOWN], float)
    return pd.Series(score, index=k.index).rank(pct=True).astype(float).to_dict()


def _added(symbols: list[str]) -> list[str]:
    """Those of `symbols` no roster and no sector fund holds: a longer list's names (names_added_count), priced by Alpaca."""
    from backend.ticker_config import get_sectors
    ours = {t for c in get_sectors().values() for t in (*c["tickers"], c["etf"])}
    return [s for s in symbols if s not in ours]


def _added_closes(names: list[str], start: str) -> dict[str, pd.Series]:
    """Closes of the added names from Alpaca, in one question. None when it fails: they get no place in the order, and ours keep theirs."""
    from backend.data import daily_bars
    try:
        got = daily_bars.bars(names, date.fromisoformat(start))
    except Exception as e:  # noqa: BLE001 — any failure of the source is the same to the order: these names have no place, said with its cause
        logger.warning(f"entry order: no closes from Alpaca for {len(names)} added names, none has a place — {type(e).__name__}: {e}")
        return {}
    return {t: pd.Series(df["Close"].to_numpy(), index=[d.isoformat() for d in daily_bars.days(df)]) for t, df in got.items()}


def _download(symbols: list[str], start: str) -> pd.DataFrame:
    from yfinance.exceptions import YFException

    from backend.data import yahoo_bars
    try:
        got = yahoo_bars.download(symbols, start=start, timeout=30, bound_s=yahoo_bars.BOUND_MANY_S)
    except (YFException, TimeoutError) as e:
        raise ValueError(f"{type(e).__name__}: {e}") from e
    if got is None or got.empty:
        raise ValueError("the download gave no rows")
    from backend.data.daily_bars import whole_closes
    out, left = whole_closes(got["Close"].dropna(how="all"))
    if len(left) > len(symbols) // 10:
        raise ValueError(f"a finished session lacks its close for {len(left)} of {len(symbols)}: {left[:5]}")
    out.index = pd.DatetimeIndex(out.index).strftime("%Y-%m-%d")
    return out


def closes(symbols: list[str], now: datetime | None = None, fetch: bool = True) -> pd.DataFrame:
    """Daily closes of every symbol, today's forming bar included, fetched at most once an hour. fetch=False: the stored ones as they
    stand, for a reader that shows the order and buys nothing by it."""
    now = now or datetime.now(UTC)
    stored = None
    if CLOSES_PATH.exists():
        at = datetime.fromtimestamp(CLOSES_PATH.stat().st_mtime, UTC)
        try:
            stored = pd.read_parquet(CLOSES_PATH)
        except (OSError, ValueError) as e:                      # a broken file is no closes: they are fetched again and written over it
            logger.warning(f"entry order: the stored closes cannot be read — {type(e).__name__}: {e}")
        if stored is not None and now - at < HOUR and set(symbols) <= set(stored):
            return stored[symbols]
    if not fetch:
        if stored is None:
            raise OrderUnavailable("no stored closes: no cycle has fetched them yet")
        return stored.reindex(columns=symbols)
    try:
        start, added = (now - timedelta(days=CALENDAR_DAYS)).strftime("%Y-%m-%d"), _added(symbols)
        ours = [s for s in symbols if s not in set(added)]
        got = _download(ours, start)
        lacking = [s for s in ours if s not in got or got[s].dropna().empty]
        if len(lacking) > len(ours) // 10:
            raise ValueError(f"no closes for {len(lacking)} of {len(ours)}: {lacking[:5]}")
        if added:
            got = got.join(pd.DataFrame(_added_closes(added, start), dtype=float))
        got = got.reindex(columns=symbols)
        tmp = CLOSES_PATH.with_suffix(".tmp")
        got.to_parquet(tmp)
        os.replace(tmp, CLOSES_PATH)
        return got
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as e:   # the source failed: the stored closes serve a session more
        cause = f"{type(e).__name__}: {e}"
    from backend.market_calendar import trading_days_since
    if stored is None or not set(symbols) <= set(stored):
        raise OrderUnavailable(f"closes: {cause}; none stored for these names")
    late = trading_days_since(f"{stored.index[-1]}T21:00:00+00:00")
    if late > OLDEST_SESSIONS:
        raise OrderUnavailable(f"closes: {cause}; the stored ones end {stored.index[-1]}, {late} sessions ago")
    logger.warning(f"entry order: {cause}; the stored closes to {stored.index[-1]} serve")
    return stored[symbols]


def order(signals: list[dict], ticker_sector: dict[str, str], sector_etf: dict[str, str], now: datetime | None = None,
          fetch: bool = True) -> dict[str, float]:
    """Ticker -> its place in the order, 1 first, for the newest signals given. A name without a year of closes or without one of its
    parts is not in it; the caller puts it last."""
    w = weights()
    names = sorted({s["ticker"] for s in signals if s["ticker"] in ticker_sector})
    funds = sorted({sector_etf[ticker_sector[t]] for t in names if sector_etf.get(ticker_sector[t])})
    looks = figures(closes([*names, *funds], now, fetch), {t: ticker_sector[t] for t in names}, sector_etf)
    newest = {s["ticker"]: {k: s.get(c) for k, c in PARTS.items()} for s in signals}
    parts = pd.DataFrame.from_dict({t: newest[t] for t in looks.index}, orient="index", columns=list(PARTS)).astype(float)
    return places(looks.join(parts), w)
