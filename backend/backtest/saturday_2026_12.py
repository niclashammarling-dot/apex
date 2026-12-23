"""Demo's form of Saturday 2026-12-26 as a whole book, on either list of names, with whatever an arm changes in it.

    from backend.backtest import saturday_2026_12 as sa
    for window in sa.each_window(outdir, high, s30, index, stored):          # our own list's six, then the index's two, each prepared in turn
        rows = list(_map(job, jobs, workers))                                # job: sa.book(draw, keys=…, scale=…, sold=…)
        sa.as_m2s(rows, plateau, window)                                     # the reference must be the book M2 read

The books are plateau_2026_12's (M2): 10,000 dollars, S30's order with the weights production buys by, half a position under SPY's average.
`high` holds the tables with the days of a high VIX (old_rules_2026_12 --high).
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path

import pandas as pd

from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_forms_2026_12 as df
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

TODAY = "as on Saturday"
OURS, INDEX = "our own list", "the index as it was"
WINDOWS = {OURS: tuple(wh.RUNS), INDEX: tuple(f"{ht.INDEX}_{w}" for w in wd.WINDOWS)}
SOLD = "SOLD_OUT"                            # the exit's name when a day sells everything

_SHARED: dict = {}


def draws(window: str) -> list[int]:
    return list(range(1, ht.INDEX_DRAWS + 1)) if window.startswith(ht.INDEX) else rb.DRAWS


@contextmanager
def sold_out(days: set[str]):
    """engine_fast's exits with everything held sold at the open of each of `days`, for this block: known the evening before, so nothing
    else happens to the trade that day. The sale slips as an intraday stop does. A name without an open that day goes on as it was."""
    from backend.backtest import engine_fast as ef
    from backend.backtest.exit_rules import STOP_SLIP_INTRADAY_PCT
    plain = ef._check_exits_fast

    def record(t: dict, day: str, fill: float, calendar: bool) -> dict:
        pnl = fill / t["entry_price"] - 1
        return {"_trade": t, "record": ef.TradeRecord(ticker=t["ticker"], sector=t["sector"], entry_date=t["entry_date"], exit_date=day, entry_price=t["entry_price"],
                                                      exit_price=round(fill, 4), shares=t["shares"], amount=t["amount"], pnl=round(t["amount"] * pnl, 2), pnl_pct=round(pnl, 4),
                                                      outcome="WIN" if pnl >= 0 else "LOSS", exit_reason=SOLD, signal_score=t["signal_score"],
                                                      days_held=ef._trading_days_count(t["entry_date"], day, calendar))}

    def checked(open_trades, price_cache, today, today_str, *a, **kw):
        if today_str not in days:
            return plain(open_trades, price_cache, today, today_str, *a, **kw)
        bars, calendar = kw.get("ohlc_cache") or {}, kw.get("session_calendar", True)
        sold = {id(t): bar.open for t in open_trades if (bar := bars.get((t["ticker"], today_str))) is not None and bar.open}
        rest = [t for t in open_trades if id(t) not in sold]
        return [record(t, today_str, sold[id(t)] * (1 - STOP_SLIP_INTRADAY_PCT), calendar) for t in open_trades if id(t) in sold] + \
            (plain(rest, price_cache, today, today_str, *a, **kw) if rest else [])
    ef._check_exits_fast = checked
    try:
        yield
    finally:
        ef._check_exits_fast = plain


def book(draw: int, keys: dict | None = None, scale: dict[str, float] | None = None, sold: set[str] | None = None) -> dict:
    """The form on the list and window _SHARED holds. `keys`: values in demo's file. `scale`: a day's share of a position, 0 for no purchase.
    `sold`: days that begin with everything held being sold."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s = _SHARED
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    if s["window"].startswith(ht.INDEX):
        cfg, names, chance = pk.values((pk.BAR,), "IS", s["demo"]), wd.asked(s["order"]), wd.OTHER_LOCKS
    else:
        _, parts, _, chance = df.ARMS[df.NEW]
        cfg = pk.values(parts, s["window"], s["demo"])
        names = pk.ordered_by(s["order"], cfg) if s["order"] is not None else nullcontext()
    with only_open(*opened), names, sold_out(sold) if sold else nullcontext():
        return rb.one_run(s["pre"], s["closed"], {**cfg, **(keys or {})}, (regime, True, way), chance, draw, begin=ht.ACCOUNT, add="down", scale=scale, start=s["start"],
                          engine={"l2_risk_overflow_step": math.inf})


def kept(got: dict) -> dict:
    """What is stored of a book."""
    return {**{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "invested": float(got["book"]["invested"].mean())}


def orders(high: Path, s30: Path) -> tuple[dict[tuple[str, str], float], dict[str, list[dict]]]:
    """Our own names' places and the index's lists, day by day, by the weights S30 fitted on the years before each window."""
    weights = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    d, _ = dr.table(high / "s30", unfinished=True)
    e = d.assign(new=ia.order_place(d, weights)).dropna(subset=["new"])
    return (dict(zip(zip(e["ticker"], e["date"]), e.groupby("date")["new"].rank(pct=True).astype(float))),
            wd.the_days_order(wd.everybody(high / "s30", high / "index")[0], {w: b for w, b in weights.items() if w >= "2015"}))


def each_window(outdir: Path, high: Path, s30: Path, index: Path, stored: Callable[[str], bool]) -> Iterator[str]:
    """Every window that is not `stored`, prepared in turn for `book`; its name is given."""
    demo = rb.files()[0]
    ours, others = orders(high, s30)
    for w, (a, b) in wh.RUNS.items():
        if not stored(w):
            pre = rb._prepare(w, outdir)
            _SHARED.clear()
            _SHARED.update(pre=pre, closed=co.closed_market_days(pre), window=w, demo=demo, start=None, order={k: v for k, v in ours.items() if a <= k[1] <= b} or None,
                           days=[d.isoformat() for d in pre["trading_days"]])
            yield w
    bars, of = pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    first = min(others)
    for w in wd.WINDOWS:
        if not stored(name := f"{ht.INDEX}_{w}"):
            pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
            start = max(first, pre["trading_days"][0].isoformat())
            _SHARED.clear()
            _SHARED.update(pre=pre, closed=co.closed_market_days(pre), window=name, demo=demo, start=start, order=others, days=[d.isoformat() for d in pre["trading_days"] if d.isoformat() >= start])
            yield name


def as_m2s(rows: list[dict], plateau: Path, window: str) -> int:
    """The control: the form as on Saturday is M2's own book in every draw both have; anything else stops the run."""
    there = {b["draw"]: b["returns"] for b in json.loads((plateau / f"plateau_{window}.json").read_text())["books"] if b["arm"] == TODAY}
    mine = [b for b in rows if b["arm"] == TODAY and b["draw"] in there]
    apart = [b["draw"] for b in mine if b["returns"] != there[b["draw"]]]
    if apart or not mine:
        raise RuntimeError(f"{window}: the form as on Saturday is not M2's book in draws {apart or 'at all'}")
    return len(mine)


def stored_books(outdir: Path, name: str, windows: tuple[str, ...]) -> tuple[dict[str, list[dict]], str]:
    """{window: books} of one run and the commit it was made on; windows from different commits are refused."""
    raw = {w: json.loads((outdir / f"{name}_{w}.json").read_text()) for w in windows}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    return {w: x["books"] for w, x in raw.items()}, commits.pop()
