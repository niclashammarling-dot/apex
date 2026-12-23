"""S40: how far down the day's order do the other locks push the book, and what does it cost?

    venv/bin/python -u -m backend.backtest.depth_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR [--index INDEXDIR] [--workers 3]    # the books, our own list or the index
    venv/bin/python -m backend.backtest.depth_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --read                                # depth.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s40-how-far-down-the-order-do-the-other-locks-push-
the-book-preregistration.md. The books are M2's (plateau_2026_12), demo's form of Saturday, with the chance that the locks after the order let a
name through moved; the table is what a name earned by its place in the order, over the day's other names.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_forms_2026_12 as df
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import plateau_2026_12 as pl
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s40-how-far-down-the-order-do-the-other-locks-push-the-book-preregistration.md"
TODAY, EVERY = "as on Saturday", "every name"
ARMS = {"one in eight": 0.129, "as on Saturday": 0.258, "one in two": 0.5, "every name": 1.0}
PLACES = [[1, 1], [1, 2], [1, 3], [1, 5], [6, 10], [11, 20], [21, 40], [41, 80]]
TOP = 3                                      # the names that carry the order's worth
OURS, INDEX = "our own list", "the index as it was"
SINCE = {OURS: "2008-01-01", INDEX: "2017-01-01"}   # the first year each list has an order fitted on earlier years

_SHARED: dict = {}


# ── the books ─────────────────────────────────────────────────────────────────

def book(arm: str, draw: int) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s, order = _SHARED, _SHARED["order"]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    if s["window"].startswith(ht.INDEX):
        cfg, names = pk.values((pk.BAR,), "IS", s["demo"]), wd.asked(order)
    else:
        cfg = pk.values(df.ARMS[df.NEW][1], s["window"], s["demo"])
        names = pk.ordered_by(order, cfg) if order is not None else nullcontext()
    with only_open(*opened), names:
        return rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), ARMS[arm], draw, begin=ht.ACCOUNT, add="down", start=s["start"], engine={"l2_risk_overflow_step": math.inf})


def ranks(order) -> dict[tuple[str, str], int]:
    """(name, day) -> its place, the first 1, from either book's own form of the order."""
    if order is None:
        return {}
    if all(isinstance(v, list) for v in order.values()):
        return {(x["ticker"], day): k for day, names in order.items() for k, x in enumerate(names, 1)}
    d = pd.DataFrame([(t, day, p) for (t, day), p in order.items()], columns=["ticker", "date", "place"])
    return dict(zip(zip(d["ticker"], d["date"]), d.groupby("date")["place"].rank(ascending=False, method="first").astype(int)))


def _job(job: tuple[str, int]) -> dict:
    got = book(*job)
    at = [_SHARED["ranks"].get((n[0], t[0])) for n, t in zip(got["names"], got["log"])]
    known = [k for k in at if k is not None]
    return {"arm": job[0], "draw": job[1], **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "invested": float(got["book"]["invested"].mean()),
            "a trade": float(np.mean([t[2] for t in got["log"]])), "the middle place bought": float(np.median(known)) if known else None, "of the first three": float(np.mean([k <= TOP for k in known])) if known else None}


def _run(outdir: Path, window: str, started: dict, draws: list[int], workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    jobs = [(a, n) for a in ARMS for n in (draws if ARMS[a] < 1 else draws[:1])]                              # nothing is drawn where every name passes
    rows = list(_map(_job, jobs, workers))
    alone = next(r for r in rows if r["arm"] == EVERY)
    rows += [{**alone, "draw": n} for n in draws[1:]]
    (outdir / f"depth_{window}.json").write_text(json.dumps({"producer": started, "books": rows}))
    log(f"{window}: {len(jobs)} books")


def run_ours(outdir: Path, high: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    started, order = archive.producer(WHY), pl.our_orders(high, s30)[None]
    for w, (a, b) in wh.RUNS.items():
        if not (outdir / f"depth_{w}.json").exists():
            mine = {k: v for k, v in order.items() if a <= k[1] <= b} or None
            pre = rb._prepare(w, outdir)
            _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": rb.files()[0], "window": w, "order": mine, "ranks": ranks(mine), "start": None}
            _run(outdir, w, started, rb.DRAWS, workers, log)


def run_index(outdir: Path, high: Path, s30: Path, index: Path, workers: int, log) -> None:
    global _SHARED
    started = archive.producer(WHY)
    d, _ = wd.everybody(high / "s30", high / "index")
    order = wd.the_days_order(d, weights_of(s30, INDEX))
    bars, of = pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    for w in wd.WINDOWS:
        if not (outdir / f"depth_{ht.INDEX}_{w}.json").exists():
            pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
            _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": rb.files()[0], "window": f"{ht.INDEX}_{w}", "order": order, "ranks": ranks(order),
                       "start": max(d["date"].min(), pre["trading_days"][0].isoformat())}
            _run(outdir, f"{ht.INDEX}_{w}", started, list(range(1, ht.INDEX_DRAWS + 1)), workers, log)


def weights_of(s30: Path, name: str) -> dict[str, dict[str, float]]:
    w = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    return {k: v for k, v in w.items() if k >= "2015"} if name == INDEX else w


# ── the reads ─────────────────────────────────────────────────────────────────

def by_place(d: pd.DataFrame, weights: dict[str, dict[str, float]], trades: pd.DataFrame, since: str) -> dict:
    """What a name earned over the day's other names, by its place in the order."""
    pnl = trades[trades["reason"] != "END"].drop_duplicates(["date", "ticker"])[["date", "ticker", "pnl"]]
    e = d[d["date"] >= since].reset_index(drop=True)
    e = e.assign(new=ia.order_place(e, weights))[["date", "ticker", "new"]].dropna(subset=["new"]).merge(pnl, on=["date", "ticker"])
    e = e.sort_values(["date", "new"], ascending=[True, False]).reset_index(drop=True)
    day, place = e.groupby("date")["pnl"].mean(), e.groupby("date").cumcount() + 1
    out: dict = {"names a day": float(e.groupby("date").size().mean()), "a trade": float(day.mean()), "from": e["date"].min(), "to": e["date"].max()}
    for a, b in PLACES:
        x = (e[place.between(a, b)].groupby("date")["pnl"].mean() - day).dropna()
        out[f"places {a} to {b}"] = {**en.cell(x, 1, e.loc[place.between(a, b), "pnl"].to_numpy(float)), "by year": {y: float(v.mean()) for y, v in x.groupby(x.index.str[:4])}}
    return out


def of_list(runs: dict[str, list[dict]]) -> dict:
    out: dict = {"a year": {a: wd.growth(runs, a) for a in ARMS}}
    every = [r for rows in runs.values() for r in rows]
    for a in ARMS:
        mine = [r for r in every if r["arm"] == a]
        falls = [float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in runs.values()]
        known = [r for r in mine if r["the middle place bought"] is not None]
        out[a] = {"a trade": float(np.mean([r["a trade"] for r in mine])), "trades": float(np.mean([r["trades"] for r in mine])), "invested": float(np.mean([r["invested"] for r in mine])), "worst window's fall": max(falls),
                  "the middle place bought": float(np.mean([r["the middle place bought"] for r in known])), "of the first three": float(np.mean([r["of the first three"] for r in known])), **(od.of_books(runs, a, TODAY) if a != TODAY else {})}
    return out


def answer(ours: dict, index: dict) -> str:
    e = index[EVERY]["the same at an equal swing"]
    if e >= 90 and ours[EVERY]["odds of 100 a year is better"] >= 60:
        return "the locks have a price; a form where the first names are not stopped is put to him"
    return "the price is written beside the locks; January's read answers" if e >= 60 else "nothing changes"


def read(outdir: Path, high: Path, s30: Path) -> dict:
    def stored(windows: list[str]) -> tuple[dict[str, list[dict]], set[str]]:
        raw = {w: json.loads((outdir / f"depth_{w}.json").read_text()) for w in windows}
        return {w: x["books"] for w, x in raw.items()}, {x["producer"]["commit"] for x in raw.values()}
    (ours, a), (index, b) = stored(list(wh.RUNS)), stored([f"{ht.INDEX}_{w}" for w in wd.WINDOWS])
    if len(a | b) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(a | b)}")
    trades = pd.concat([dr.table(high / "s30")[0], ia.table(high / "index", high / "s30")[0]], ignore_index=True)
    tables = {OURS: dr.table(high / "s30", unfinished=True)[0], INDEX: wd.everybody(high / "s30", high / "index")[0]}
    out = {k: {"the books": of_list(r), "by place": by_place(tables[k], weights_of(s30, k), trades, SINCE[k])} for k, r in ((OURS, ours), (INDEX, index))}
    return {"run at commit": (a | b).pop(), "the answer": answer(out[OURS]["the books"], out[INDEX]["the books"]), **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, required=True, help="old_rules_2026_12's folder, its tables with the days of a high VIX")
    ap.add_argument("--s30", type=Path, required=True)
    ap.add_argument("--index", type=Path, help="the whole index as it was in place of our own list")
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "depth.json", read(a.outdir, a.high, a.s30), why=WHY)
        log("depth.json written")
    elif a.index:
        run_index(a.outdir, a.high, a.s30, a.index, a.workers, log)
    else:
        run_ours(a.outdir, a.high, a.s30, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
