"""Daily bars from Alpaca, many names in one question, and the sessions another source leaves out put back.

Why (2026-12-23, vault 2026-12-23-apex-where-the-prices-come-from-when-the-list-grows-scope.md): the poll asks Yahoo once a name, so a list
five times as long asks five times as often from the address live lives on; and Yahoo's daily series at times has no close for the session
before, on every name at once, which yfinance drops without a word. Alpaca answers for some 400 names in a few requests and has the day.

`whole` is what every reader of a daily series runs it through, in both books: a finished session the series has no close for is laid in from
Alpaca. The first series that lacks one asks for every polled name at once, and the answer serves the rest of the day. When the question
fails the series stay as they came, the cause is logged, and it is asked again after RETRY_S.

Prices are adjusted for splits and dividends, as yfinance's auto_adjust gives them. Symbols are Yahoo's (BRK-B); Alpaca writes BRK.B.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from typing import NamedTuple
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from loguru import logger

from backend.brokers.limits import limited

COLUMNS = {"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"}
NY = "America/New_York"
DELAY = timedelta(minutes=16)               # the free plan refuses a question that ends within the last fifteen minutes (observed 2026-09-14)
OPENS, OVER = clock(9, 30), clock(16, 16)   # New York: a session has a bar from the first, and its whole bar may be asked for from the second
FIRST_OUT = clock(9, 31, 15)                # New York: the session's bar is out. Asked at 09:30:50 there was none of 107 names (2026-12-29, 30, 31), at 09:31:06 all but one or two (12-24, 28)
BACK = timedelta(days=10)                   # how far before the first lacking session a question begins, to a session both sources hold
RETRY_S = 600                               # after a failed question, how long before the next one

_lock = threading.Lock()                    # L5 reads several names at once
_kept: dict = {}                            # on, start, asked, frames: the day's one question and its answer
_failed: dict = {}                          # at, cause


class BarsUnavailable(RuntimeError):
    """Alpaca did not answer, now or within the last RETRY_S."""


class Whole(NamedTuple):
    bars: pd.DataFrame
    put_back: int                           # finished sessions laid in from Alpaca
    lacking: int                            # finished sessions still without a close


def _client():
    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY
    return limited(StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, raw_data=True))       # the poll of both books waits on its answer


def bars(symbols: Iterable[str], start: date, end: datetime | None = None, client=None, dividends: bool = True) -> dict[str, pd.DataFrame]:
    """Symbol -> its sessions from `start`, shaped as yfinance's history(): Open, High, Low, Close, Volume by midnight in New York. Today's
    forming bar is the last where the session has begun. A symbol Alpaca has no bar of is not in it. Raises when the question fails.
    dividends=False: adjusted for splits alone, the prices as they stood on the day."""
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


def last_finished(now: datetime | None = None) -> date:
    """The newest NYSE session that is over and whose own bar Alpaca may show."""
    from backend.market_calendar import _nyse_year
    t = (now or datetime.now(UTC)).astimezone(ZoneInfo(NY))
    day = t.date() if t.time() >= OVER else t.date() - timedelta(days=1)
    return max(d for y in (day.year - 1, day.year) for d in _nyse_year(y) if d <= day)


def newest_due(now: datetime | None = None) -> date:
    """The session a series' last bar should be of: today's once it has opened, else the last finished one."""
    from backend.market_calendar import _nyse_year
    t = (now or datetime.now(UTC)).astimezone(ZoneInfo(NY))
    return t.date() if t.date() in _nyse_year(t.year) and t.time() >= OPENS else last_finished(now)


def await_first(now: datetime | None = None) -> float:
    """Between the open and FIRST_OUT: wait until the session's bar is out. The seconds waited, 0 at any other time."""
    t = (now or datetime.now(UTC)).astimezone(ZoneInfo(NY))
    if newest_due(t) != t.date() or t.time() >= FIRST_OUT:
        return 0.0
    left = (datetime.combine(t.date(), FIRST_OUT, t.tzinfo) - t).total_seconds()
    time.sleep(left)
    return left


def forget() -> None:
    """Drop the day's answer and the last failure (tests)."""
    _kept.clear()
    _failed.clear()


def _polled() -> set[str]:
    from backend.config import SPY_TICKER
    from backend.ticker_config import polled_sectors
    s = polled_sectors()
    return {SPY_TICKER, *(c["etf"] for c in s.values()), *(t for c in s.values() for t in c["tickers"])}


def _theirs(symbol: str, first: date) -> pd.DataFrame | None:
    """Alpaca's bars of `symbol` from BACK before `first`: from the day's answer, else asked for with every polled name beside it."""
    with _lock:
        today, start = last_finished(), first - BACK
        same = _kept.get("on") == today
        if same and _kept["start"] <= start and symbol in _kept["asked"]:
            return _kept["frames"].get(symbol)
        if _failed and time.monotonic() - _failed["at"] < RETRY_S:
            raise BarsUnavailable(_failed["cause"])
        try:
            asked = {symbol, *_polled(), *(_kept["asked"] if same else ())}
            start = min(start, _kept["start"]) if same else start
            frames = bars(asked, start)
        except Exception as e:
            _failed.update(at=time.monotonic(), cause=f"{type(e).__name__}: {e}")
            logger.warning(f"daily bars: {symbol} has no close for {first} and Alpaca did not answer, so it is left out of every series: {_failed['cause']}")
            raise BarsUnavailable(_failed["cause"]) from e
        _failed.clear()
        _kept.update(on=today, start=start, asked=asked, frames=frames)
        logger.warning(f"daily bars: {symbol} has no close for {first} at its source; Alpaca gave {len(frames)} of {len(asked)} names from {start}")
        return frames.get(symbol)


def whole(df: pd.DataFrame, symbol: str, through: date | None = None) -> Whole:
    """`df` with every finished session to `through` (the last finished one) that it has no close for, where Alpaca has it. A series without
    dates, or one that lacks nothing, comes back as it is."""
    if df.empty or not isinstance(df.index, pd.DatetimeIndex) or "Close" not in df or not df.columns.is_unique:
        return Whole(df, 0, 0)
    through = min(through, last_finished()) if through else last_finished()
    gone = lacking(df, through)
    if not gone:
        return Whole(df, 0, 0)
    try:
        other = _theirs(symbol, gone[0])
    except BarsUnavailable:
        return Whole(df, 0, len(gone))
    got = df if other is None else put_back(df, other, gone)
    left = len(lacking(got, through))
    return Whole(got, len(gone) - left, left)


def whole_closes(closes: pd.DataFrame, through: date | None = None) -> tuple[pd.DataFrame, list[str]]:
    """A table of closes, one column a name, each made whole; and the names that still lack a session."""
    got = {t: whole(closes[[t]].rename(columns={t: "Close"}).dropna(), t, through) for t in closes}
    left = [t for t, w in got.items() if w.lacking]
    if not any(w.put_back for w in got.values()):
        return closes, left
    return pd.DataFrame({t: w.bars["Close"] for t, w in got.items()}).sort_index().reindex(columns=closes.columns), left


def whole_download(raw: pd.DataFrame, through: date | None = None) -> tuple[pd.DataFrame, list[str]]:
    """yf.download's table for many names (group_by="ticker"), each name's series made whole; and the names that still lack a session."""
    if not isinstance(raw.columns, pd.MultiIndex):
        return raw, []
    got = {t: whole(raw[t].dropna(how="all"), t, through) for t in raw.columns.get_level_values(0).unique()}
    left = [t for t, w in got.items() if w.lacking]
    if not any(w.put_back for w in got.values()):
        return raw, left
    return pd.concat({t: w.bars for t, w in got.items()}, axis=1).sort_index(), left
