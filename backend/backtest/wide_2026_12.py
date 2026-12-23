"""S35: demo's book over the whole index as it was, the day's order choosing, against a list of a hundred names (Niclas 2026-12-23: "Är
detta något vi bör faktorera in i valen kring att expandera sektorer och namn?"; "sedan fortsätter vi testa fler perspektiv").

    venv/bin/python -u -m backend.backtest.wide_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --s34 S34DIR [--workers 3]     # five arms, two windows, five draws
    venv/bin/python -m backend.backtest.wide_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --s34 S34DIR --read               # wide.json
    … --step [--read]                                                       # the first step: three whole sectors beside a hundred names (step.json)

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s35-a-wide-list-with-the-days-order-
preregistration.md. S30DIR holds the roster's names and days, INDEXDIR every other member's bars and scores, S34DIR the roster's turnover.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import names_2026_12 as nm
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s35-a-wide-list-with-the-days-order-preregistration.md"
WHOLE, CHANCE_100, LARGEST_100, OURS, MONDAY = "the whole index", "a hundred by chance", "the hundred largest", "today's roster", "the whole index, demo from Monday"
ARMS = (WHOLE, CHANCE_100, LARGEST_100, OURS, MONDAY)
AGAINST = ((WHOLE, CHANCE_100), (LARGEST_100, CHANCE_100), (WHOLE, LARGEST_100), (WHOLE, MONDAY), (OURS, WHOLE))
THREE_MORE = "a hundred by chance and three whole sectors"                 # vault 2026-12-23-apex-demo-widened-by-whole-sectors-of-the-index-scope.md
FIRST = ("Utilities", "Defense", "Industrials")
STEP = (CHANCE_100, THREE_MORE, WHOLE)
STEP_AGAINST = ((THREE_MORE, CHANCE_100), (WHOLE, THREE_MORE), (WHOLE, CHANCE_100))
WINDOWS = ("OOS", "IS")
OTHER_LOCKS = 0.258                          # price_group_2026_12: 0.239 over the names over the bar that L5's price group lets through
DEPTH = 150                                  # how far down a day's order a book can come: 150 names at 0.258 fill fourteen places nearly three times
NOTHING = 0.01                               # what a bank whose trading was stopped is sold at

_SHARED: dict = {}


# ── who may be bought, and in what order ──────────────────────────────────────

def everybody(s30: Path, index: Path) -> tuple[pd.DataFrame, dict[str, set[str]]]:
    """Every member's name and day in the sectors demo opens on Monday, with its score and what the order reads; and who was in, each day."""
    from backend.config import EXCLUDED_SECTORS
    cols = ["date", "ticker", "sector", "score", *dr.KNOWN]
    of = ia.sectors(index / "current.csv")
    d, _ = ia.table(index, s30)
    r, _ = dr.table(s30, unfinished=True)
    r = r[r["date"] >= d["date"].min()]                                     # the first day the others have a year behind them, 2017-01-04
    rows, names, was = ia.members(index / "members.csv"), set(r["ticker"]), {}
    for day in sorted(set(d["date"]) | set(r["date"])):
        m = ia.on(rows, day)
        was[day] = set(m) | {t for t in names if t.replace("-", ".") in m or nm.ALSO.get(t) in m}
    r = r[[t in was[x] for t, x in zip(r["ticker"], r["date"])]]
    both = pd.concat([d.assign(sector=d["ticker"].map(of))[cols].assign(ours=False), r[cols].assign(ours=True)], ignore_index=True)
    closed = set(EXCLUDED_SECTORS) - set(ds.ARMS[ds.MONDAY][3])
    return both[~both["sector"].isin(closed)].sort_values(["date", "ticker"]).reset_index(drop=True), was


def by_chance(d: pd.DataFrame, draw: int) -> dict[str, set[str]]:
    """Quarter's first session -> LIST of the names that could be bought that day, drawn anew each quarter."""
    out, rng = {}, np.random.default_rng([wh.SEED, draw])
    for _, g in d.groupby(d["date"].str[:4] + ((d["date"].str[5:7].astype(int) - 1) // 3).astype(str)):
        first = g["date"].min()
        out[first] = set(rng.choice(np.sort(g.loc[g["date"] == first, "ticker"].to_numpy(str)), nm.LIST, replace=False).tolist())
    return out


def the_days_order(d: pd.DataFrame, weights: dict[str, dict[str, float]]) -> dict[str, list[dict]]:
    """Day -> its first DEPTH names by the chosen score, each figure's place taken among the names of `d` itself."""
    e = d.assign(new=ia.order_place(d.reset_index(drop=True), weights).to_numpy()).dropna(subset=["new"])
    e = e.assign(place=e.groupby("date")["new"].rank(pct=True)).sort_values(["date", "place"], ascending=[True, False])
    return _lists(e.groupby("date").head(DEPTH), "place")


def over_the_bar(d: pd.DataFrame, bar: float) -> dict[str, list[dict]]:
    return _lists(d[d["score"] >= bar], "score")


def _lists(d: pd.DataFrame, by: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for day, t, s, v in zip(d["date"], d["ticker"], d["sector"], d[by]):
        out.setdefault(day, []).append({"ticker": t, "sector": s, "signal_score": float(v), "kelly_size": 0.0, "atr_pct": 0.0})
    return out


@contextmanager
def asked(by_day: dict[str, list[dict]]):
    """engine_fast's candidates taken from `by_day` and from nowhere else, for this block."""
    from backend.backtest import engine_fast as ef
    plain = ef._get_candidates_from_cache

    def ours(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw):
        return [dict(c) for c in by_day.get(today_str, ())]
    ef._get_candidates_from_cache = ours
    try:
        yield
    finally:
        ef._get_candidates_from_cache = plain


# ── the prices ────────────────────────────────────────────────────────────────

def with_the_others(pre: dict, bars: pd.DataFrame, of: dict[str, str]) -> dict:
    """The window's prepared prices with every other member's beside them. A name that has left the market keeps its last close, so its
    trade ends there by the time stop; one whose trading was stopped is worth NOTHING from the day after."""
    from backend.backtest.engine_fast import _build_price_cache
    from backend.backtest.exit_rules import build_ohlc_cache
    days = pre["trading_days"]
    b = bars[bars["date"] <= days[-1].isoformat()]
    wide = b.pivot(index="date", columns="ticker", values=list(ia.FIELDS.values())).swaplevel(axis=1).sort_index(axis=1)
    wide.index = pd.DatetimeIndex(wide.index)
    names = sorted(set(b["ticker"]))
    price = _build_price_cache(wide, names, days)
    for t in ia.STOPPED & set(names):
        last = b.loc[b["ticker"] == t, "date"].max()
        price.update({(t, d.isoformat()): NOTHING for d in days if d.isoformat() > last})
    window = wide[wide.index >= pd.Timestamp(days[0])]
    return {**pre, "price_cache": {**pre["price_cache"], **price}, "ohlc_cache": {**pre["ohlc_cache"], **build_ohlc_cache(window, names)},
            "ticker_sector": {**{t: of[t] for t in names if t in of}, **pre["ticker_sector"]}}


# ── the books ─────────────────────────────────────────────────────────────────

def _book_job(job: tuple[str, int]) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import only_open
    arm, draw = job
    s = _SHARED
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    cfg = dict(s["demo"]) if arm == MONDAY else pk.values((pk.BAR,), "IS", s["demo"])
    with only_open(*opened), asked(s["asked"][arm, draw] if (arm, draw) in s["asked"] else s["asked"][arm, 0]):
        got = rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), OTHER_LOCKS, draw, begin=ds.DEMO_DOLLARS, add="down", start=s["start"],
                         engine={"l2_risk_overflow_step": math.inf})
    b = got["book"]
    return {"arm": arm, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "ours": float(np.mean([t in s["roster"] for t, *_ in got["names"]])), "names": len({t for t, *_ in got["names"]}),
            "trade": [[round(float(p), 5), int(h)] for (*_, p, h), (*_, why) in zip(got["log"], got["exits"]) if why != "END_OF_BACKTEST"]}


def run_all(outdir: Path, s30: Path, index: Path, s34: Path, workers: int, log, step: bool = False) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    d, was = everybody(s30, index)
    log(f"{d['ticker'].nunique()} names, {d.groupby('date').size().mean():.0f} a day, {len(d)} names and days")
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    bars, of = pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    can = {day: set(g) for day, g in d.groupby("date")["ticker"]}
    lists = {(CHANCE_100, n): by_chance(d, n) for n in rb.DRAWS}
    on = {k: nm.on_the_list(d, v).fillna(False).astype(bool) for k, v in lists.items()}
    if step:
        on.update({(THREE_MORE, n): on[CHANCE_100, n] | d["sector"].isin(FIRST) for n in rb.DRAWS})
        ask = {(WHOLE, 0): the_days_order(d, weights)}
    else:
        largest = nm.lists(turnover(bars, s34), {x: was.get(x, set()) & can.get(x, set()) for x in sorted(set(bars["date"]) | set(can))}, ia.FROM)
        on[LARGEST_100, 0] = nm.on_the_list(d, largest).fillna(False).astype(bool)
        ask = {(WHOLE, 0): the_days_order(d, weights), (OURS, 0): the_days_order(d[d["ours"]], weights), (MONDAY, 0): over_the_bar(d, demo["l3_score_threshold_min"])}
    ask.update({k: the_days_order(d[mine], weights) for k, mine in on.items()})
    log("the order of every arm and day")
    for w in WINDOWS:
        path = outdir / f"{'step' if step else 'runs'}_{w}.json"
        if path.exists():
            continue
        pre = with_the_others(rb._prepare(w, outdir), bars, of)
        first = max(d["date"].min(), pre["trading_days"][0].isoformat())
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "asked": ask, "start": first, "roster": set(d.loc[d["ours"], "ticker"])}
        rows = list(_map(_book_job, [(a, n) for a in (STEP if step else ARMS) for n in rb.DRAWS], workers))
        path.write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books from {first}")


def turnover(bars: pd.DataFrame, s34: Path) -> pd.DataFrame:
    """Sessions x names: dollars traded a day over SEASON sessions, every member's."""
    wide = {c: bars.pivot(index="date", columns="ticker", values=c) for c in ("Close", "Volume")}
    ours = pd.concat([pd.read_parquet(s34 / f"turnover_{w}.parquet") for w in WINDOWS])
    ours = ours[~ours.index.duplicated(keep="first")].sort_index()
    both = (wide["Close"] * wide["Volume"]).join(ours, how="outer").loc[bars["date"].min():]
    return both.rolling(nm.SEASON, min_periods=nm.SEASON // 2).mean()


# ── the read ──────────────────────────────────────────────────────────────────

def read(outdir: Path, step: bool = False) -> dict:
    raw = {w: json.loads((outdir / f"{'step' if step else 'runs'}_{w}.json").read_text()) for w in WINDOWS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    runs = {w: x["books"] for w, x in raw.items()}
    b = pd.DataFrame([{**{k: r[k] for k in ("arm", "positions", "invested", "trades", "ours", "names", "closed_fall")}, **rb.figures(r, rb.FALLS), "window": w}
                      for w, rows in runs.items() for r in rows])
    show = ["cagr", "fall", "positions", "invested", "trades", "ours", "names", "closed_fall"]
    arms = {a: {"by window": {w: {c: float(v) for c, v in x[show].mean().items()} for w, x in g.groupby("window")},
                "a year, both windows": growth(runs, a), **pk.shape([r for rows in runs.values() for r in rows if r["arm"] == a])} for a, g in b.groupby("arm")}
    return {"run at commit": commits.pop(), "arms": arms,
            "against": {f"{a} over {c}": {**od.of_books(runs, a, c), "lead at an equal swing by window": pk.lead_at_even_swing(runs, a, c)} for a, c in (STEP_AGAINST if step else AGAINST)}}


def growth(runs: dict[str, list[dict]], arm: str) -> float:
    """The arm's growth a year over both windows, the mean of its draws."""
    logs = [np.log1p(np.asarray(r["returns"], float)) for rows in runs.values() for r in rows if r["arm"] == arm]
    return float(np.expm1(sum(x.sum() for x in logs) / sum(len(x) for x in logs) * od.YEAR))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names, moves and weights")
    ap.add_argument("--index", type=Path, required=True, help="the index read's members, bars and trades")
    ap.add_argument("--s34", type=Path, required=True, help="S34's stored turnover of the roster")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    ap.add_argument("--step", action="store_true", help="the first step of the widening in place of S35's five arms")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if not a.read:
        run_all(a.outdir, a.s30, a.index, a.s34, a.workers, log, a.step)
        return 0
    name = "step.json" if a.step else "wide.json"
    archive.write(a.outdir / name, read(a.outdir, a.step), why=WHY)
    log(f"{name} written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
