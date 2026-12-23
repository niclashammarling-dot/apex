"""Daily bars from Alpaca, many names in one question, and the sessions another source leaves out put back.

Why (2026-12-23, vault 2026-12-23-apex-where-the-prices-come-from-when-the-list-grows-scope.md): the poll asks Yahoo once a name, so a list
five times as long asks five times as often from the address live lives on; and Yahoo's daily series at times has no close for the session
before, on every name at once, which yfinance drops without a word. Alpaca answers for some 400 names in a few requests and has the day.

Prices are adjusted for splits and dividends, as yfinance's auto_adjust gives them. Symbols are Yahoo's (BRK-B); Alpaca writes BRK.B.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

import pandas as pd

COLUMNS = {"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"}
NY = "America/New_York"
DELAY = timedelta(minutes=16)               # the free plan refuses a question that ends within the last fifteen minutes (observed 2026-09-14)


def _client():
    from alpaca.data.historical import StockHistoricalDataClient

    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY
    return StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, raw_data=True)


def bars(symbols: Iterable[str], start: date, end: datetime | None = None, client=None, dividends: bool = True) -> dict[str, pd.DataFrame]:
    """Symbol -> its sessions from `start`, shaped as yfinance's history(): Open, High, Low, Close, Volume by midnight in New York. Today's
    forming bar is the last where the session has begun. A symbol Alpaca has no bar of is not in it. Raises when the question fails.
    dividends=False: adjusted for splits alone, the prices as they stood on the day."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    names = {s.replace("-", "."): s for s in symbols}
    if not names:
        return {}
    raw = (client or _client()).get_stock_bars(StockBarsRequest(
        symbol_or_symbols=sorted(names), timeframe=TimeFrame.Day, start=datetime(start.year, start.month, start.day, tzinfo=UTC),
        end=end or datetime.now(UTC) - DELAY, adjustment=Adjustment.ALL if dividends else Adjustment.SPLIT, feed=DataFeed.SIP))
    out = {}
    for theirs, rows in raw.items():
        if rows and theirs in names:
            df = pd.DataFrame(rows).rename(columns=COLUMNS)
            df.index = pd.DatetimeIndex(pd.to_datetime(df["t"], utc=True)).tz_convert(NY).normalize()
            out[names[theirs]] = df[list(COLUMNS.values())].astype(float)
    return out


def days(df: pd.DataFrame) -> list[date]:
    """The New York date of each row."""
    i = pd.DatetimeIndex(df.index)
    return list((i.tz_convert(NY) if i.tz is not None else i).date)


def lacking(df: pd.DataFrame, through: date) -> list[date]:
    """The NYSE sessions from the series' first bar to `through` that it has no close for."""
    from backend.market_calendar import _nyse_year
    if df.empty:
        return []
    have = {d for d, c in zip(days(df), df["Close"]) if pd.notna(c)}
    first = min(days(df))
    return [d for y in range(first.year, through.year + 1) for d in _nyse_year(y) if first <= d <= through and d not in have]


def put_back(df: pd.DataFrame, other: pd.DataFrame, wanted: list[date]) -> pd.DataFrame:
    """`df` with the `wanted` sessions taken from `other`, its prices laid at `df`'s level by the last session before them that both hold (a
    dividend since then is counted differently by the two). A session `other` lacks too stays out."""
    mine, theirs = pd.Series(range(len(df)), index=days(df)), pd.Series(range(len(other)), index=days(other))
    rows = []
    for d in wanted:
        if d not in theirs.index:
            continue
        both = [x for x in mine.index if x < d and x in theirs.index and pd.notna(df["Close"].iloc[mine[x]])]
        row = other.iloc[theirs[d]][list(COLUMNS.values())].astype(float).copy()
        if both:
            row[["Open", "High", "Low", "Close"]] *= df["Close"].iloc[mine[both[-1]]] / other["Close"].iloc[theirs[both[-1]]]
        rows.append((d, row))
    if not rows:
        return df
    new = pd.DataFrame([r for _, r in rows], index=pd.DatetimeIndex([pd.Timestamp(d) for d, _ in rows]))
    new.index = new.index.tz_localize(NY) if pd.DatetimeIndex(df.index).tz is not None else new.index
    taken = {d for d, _ in rows}
    kept = df[[d not in taken for d in days(df)]]
    return pd.concat([kept, new.reindex(columns=df.columns)]).sort_index()
