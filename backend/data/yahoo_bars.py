"""Yahoo's bars for one or more names with a clock over the whole question, in the frame yf.download gives.

Why not yf.download (2026-12-29, yfinance 1.2.2, induced on a stand-in that never answers): it holds one lock for the whole process
(yfinance.shared._LOCK) and waits for its threads without an end. A call that hangs keeps the lock, so a clock of the caller's own frees
that caller alone: every later download in the process hangs behind it until the server starts again. It also gathers its answers in one
place for the process (shared._DFS), where the late answer of an abandoned call can lie down in the next one's.

Here each name is asked by Ticker.history, which takes no such lock, on daemon threads of the call's own, and the answers are gathered in
the call's own dict. When the clock runs out the names without an answer are left as yf.download leaves a name it failed on, an empty
column, and the log names them; when no name has answered it raises TimeoutError. A thread cannot be ended from outside: one that hangs
stays until its request lets go, and holds nothing that another call waits for.

Bars alone (Open, High, Low, Close, Volume, as adjusted): dividends and splits are left out, as yf.download leaves them out.
"""
from __future__ import annotations

import queue
import threading
import time
from collections.abc import Iterable

import pandas as pd
import yfinance as yf
from loguru import logger

BOUND_S = 30          # one name or a handful: three times yfinance's own 10 s a request
BOUND_MANY_S = 120    # every polled name in one question
AT_ONCE = 8           # yf.download's own number on this host: two a core


def _frame(got: pd.DataFrame | None, ignore_tz: bool) -> pd.DataFrame:
    """One name's bars as yf.download lays them: no exchange time zone on a day's bar, an empty frame for no answer."""
    if got is None or got.empty:
        return yf.utils.empty_df()
    return got.set_axis(got.index.tz_localize(None)) if ignore_tz and got.index.tz is not None else got


def download(tickers: str | Iterable[str], *, bound_s: float = BOUND_S, group_by: str = "column", interval: str = "1d",
             auto_adjust: bool = True, **asked) -> pd.DataFrame:
    """The bars of `tickers`, columns (field, name), or (name, field) with group_by="ticker". `asked`: period, or start and end."""
    names = list(dict.fromkeys(t.upper() for t in ([tickers] if isinstance(tickers, str) else tickers)))
    if not names:
        return pd.DataFrame()
    answers: dict[str, pd.DataFrame | BaseException] = {}
    waiting: queue.SimpleQueue = queue.SimpleQueue()
    done = threading.Semaphore(0)
    over = threading.Event()
    for n in names:
        waiting.put(n)

    def ask() -> None:
        while not over.is_set():
            try:
                name = waiting.get_nowait()
            except queue.Empty:
                return
            try:
                answers[name] = yf.Ticker(name).history(interval=interval, auto_adjust=auto_adjust, actions=False, **asked)
            except BaseException as e:  # noqa: BLE001 — given to the caller below; a thread that dies unheard is the wait without an end
                answers[name] = e
            done.release()

    until = time.monotonic() + bound_s
    for i in range(min(len(names), AT_ONCE)):
        threading.Thread(target=ask, name=f"yahoo-bars-{names[0]}-{i}", daemon=True).start()
    for _ in names:
        if not done.acquire(timeout=max(0.0, until - time.monotonic())):
            break
    over.set()
    got = dict(answers)                                       # what comes later goes nowhere
    late = [n for n in names if n not in got]
    failed = {n: a for n, a in got.items() if isinstance(a, BaseException)}
    for e in failed.values():
        if not isinstance(e, Exception):
            raise e
    if late:
        if len(late) == len(names):
            raise TimeoutError(f"Yahoo gave no answer for {', '.join(names[:5])}{' …' if len(names) > 5 else ''} within {bound_s:g} s")
        logger.warning(f"Yahoo bars: {len(late)} of {len(names)} names without an answer within {bound_s:g} s, left empty: {', '.join(late[:10])}")
    if failed:
        first = next(iter(failed.items()))
        logger.warning(f"Yahoo bars: {len(failed)} of {len(names)} names failed, left empty: {', '.join(list(failed)[:10])} "
                       f"({first[0]}: {type(first[1]).__name__}: {first[1]})")

    daily = interval[-1] not in "mh"
    frames = {n: _frame(None if n in late or n in failed else got[n], daily) for n in names}
    full = {n: f for n, f in frames.items() if not f.empty} or frames
    out = pd.concat(full.values(), axis=1, sort=True, keys=full.keys(), names=["Ticker", "Price"])
    for n in names:                                           # a name without bars keeps its columns, all of them empty
        if n not in full:
            for field in full[next(iter(full))].columns:
                out[(n, field)] = float("nan")
    out.index = pd.to_datetime(out.index, utc=not daily)
    if group_by == "column":
        out.columns = out.columns.swaplevel(0, 1)
        out = out.sort_index(level=0, axis=1)
    return out
