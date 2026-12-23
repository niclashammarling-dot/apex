"""S39, part 2: the short sellers in the day's order, in demo's whole book.

    venv/bin/python -u -m backend.backtest.short_order_2026_12 OUTDIR --sales SALESDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR [--workers 3]
    venv/bin/python -m backend.backtest.short_order_2026_12 OUTDIR --read [--plateau PLATEAUDIR]                  # short_order.json
    venv/bin/python -m backend.backtest.short_order_2026_12 OUTDIR --sales SALESDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --first    # first_names.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s39-the-short-sellers-in-years-not-asked-and-in-the-
days-order-preregistration.md § Part 2. Demo's form of Saturday on 10,000 dollars, 2019-01-02 to 2026-10-16. A name's share sold short is S5's:
of the five sessions before the day, known the evening before (short_sellers_2026_12). Nothing is fitted.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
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
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import wide_2026_12 as wd

WHY = "raw/notes/2026-12/2026-12-23-apex-s39-the-short-sellers-in-years-not-asked-and-in-the-days-order-preregistration.md"
TODAY, BOTH, PASSED, ALONE = "as on Saturday", "both, as much each", "the most sold short passed over", "the short sellers alone"
ARMS = (TODAY, BOTH, PASSED, ALONE)
DECIDE = (BOTH, PASSED)
WINDOW = "IS"
MIDDLE = 0.5                                 # the place of a name whose share is not known that day
MOST = 0.8                                   # from this place on among the day's names: the fifth most sold short
DRAWS = 10
FIRST = [5, 15, 45]                          # what the book asks a day (1.15 purchases, one name in four let through), and three and nine times that
OURS, INDEX = "our own list", "the index as it was"

_SHARED: dict = {}


# ── the orders ────────────────────────────────────────────────────────────────

def orders(d: pd.DataFrame, weights: dict[str, dict[str, float]], share: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Arm -> date, ticker, sector and the name's place that day, from 0 to 1, the first to be asked the highest; none for one passed over."""
    e = d.assign(new=ia.order_place(d.reset_index(drop=True), weights).to_numpy(), name=s5.plain(d["ticker"]).to_numpy()).dropna(subset=["new"])
    e = e.merge(share[["date", "name", "share"]], on=["date", "name"], how="left").reset_index(drop=True)
    by = e.groupby("date")
    new, short = by["new"].rank(pct=True), by["share"].rank(pct=True)
    least = (1 - short + by["share"].transform(lambda x: 1 / max(x.notna().sum(), 1))).fillna(MIDDLE)          # the least sold short stands at 1
    out = {TODAY: new, BOTH: (new + least).round(9).groupby(e["date"]).rank(pct=True), ALONE: least.groupby(e["date"]).rank(pct=True), PASSED: new.where(~(short > MOST))}
    return {a: e[["date", "ticker", "sector"]].assign(place=p) for a, p in out.items()}


def lists(o: pd.DataFrame) -> dict[str, list[dict]]:
    """A day's first names, as the index's book asks for them (wide_2026_12)."""
    return wd._lists(o.dropna(subset=["place"]).sort_values(["date", "place"], ascending=[True, False]).groupby("date").head(wd.DEPTH), "place")


def places(o: pd.DataFrame) -> tuple[dict[tuple[str, str], float], set[tuple[str, str]]]:
    """(name, day) -> its place, and the names passed over, as our own list's book asks for them (package_2026_12, plateau_2026_12)."""
    out = o["place"].isna()
    return dict(zip(zip(o.loc[~out, "ticker"], o.loc[~out, "date"]), o.loc[~out, "place"].astype(float))), set(zip(o.loc[out, "ticker"], o.loc[out, "date"]))


# ── the books ─────────────────────────────────────────────────────────────────

def book(arm: str, draw: int) -> dict:
    from contextlib import nullcontext

    from backend.backtest.excluded_sectors_2026_12 import only_open
    s, order = _SHARED, _SHARED["orders"][arm]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    if s["list"] == INDEX:
        cfg, chance, names, passed = pk.values((pk.BAR,), WINDOW, s["demo"]), wd.OTHER_LOCKS, wd.asked(order), nullcontext()
    else:
        _, parts, _, chance = df.ARMS[df.NEW]
        cfg = pk.values(parts, WINDOW, s["demo"])
        names, passed = pk.ordered_by(order[0], cfg), pl.without(order[1])
    with only_open(*opened), names, passed:
        return rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), chance, draw, begin=ht.ACCOUNT, add="down", start=s["start"], engine={"l2_risk_overflow_step": math.inf})


def _job(job: tuple[str, int]) -> dict:
    got = book(*job)
    return {"arm": job[0], "draw": job[1], **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "invested": float(got["book"]["invested"].mean())}


def run_all(outdir: Path, sales: Path, high: Path, s30: Path, index: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, demo = archive.producer(WHY), rb.files()[0]
    share = s5.shares(sales, s5.sessions())
    weights = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    pre = rb._prepare(WINDOW, outdir)
    start = pre["trading_days"][0].isoformat()
    ours, _ = dr.table(high / "s30", unfinished=True)
    tables = {OURS: ours, INDEX: wd.everybody(high / "s30", high / "index")[0]}
    for name, d in tables.items():
        path = outdir / f"short_order_{'index' if name == INDEX else 'ours'}.json"
        if path.exists():
            continue
        mine = {a: (lists if name == INDEX else places)(o) for a, o in orders(d[d["date"] >= start], weights, share).items()}
        prepared = wd.with_the_others(pre, pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")) if name == INDEX else pre
        _SHARED = {"pre": prepared, "closed": co.closed_market_days(prepared), "list": name, "demo": demo, "orders": mine, "start": start}
        rows = list(_map(_job, [(a, n) for a in ARMS for n in range(1, DRAWS + 1)], workers))
        path.write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{name}: {len(rows)} books")


# ── the read ──────────────────────────────────────────────────────────────────

def years(books: list[dict], arm: str) -> dict[str, float]:
    """The arm's growth less the form's of Saturday, year by year, the mean of the draws."""
    got: dict[str, list[float]] = {}
    base = {b["draw"]: b for b in books if b["arm"] == TODAY}
    for b in books:
        if b["arm"] == arm:
            a, z = (pd.Series(x["returns"], index=x["days"][-len(x["returns"]):]) for x in (b, base[b["draw"]]))          # the first day has none
            for y in sorted(set(a.index.str[:4])):
                here = a.index.str[:4] == y
                got.setdefault(y, []).append(float(np.prod(1 + a[here]) - np.prod(1 + z[here])))
    return {y: float(np.mean(v)) for y, v in got.items()}


def of_list(books: list[dict]) -> dict:
    runs, out = {WINDOW: books}, {"a year": wd.growth({WINDOW: books}, TODAY)}
    for a in ARMS[1:]:
        o = od.of_books(runs, a, TODAY)
        fall = {x: float(np.mean([rb.figures(b, rb.FALLS)["fall"] for b in books if b["arm"] == x])) for x in (a, TODAY)}
        out[a] = {**o, "after the looks": max(0.0, 100 - (len(DECIDE) if a in DECIDE else 1) * (100 - o["odds of 100 a year is better"])), "the fall": fall[a], "deeper by": fall[a] - fall[TODAY], "by year": years(books, a),
                  "trades": float(np.mean([b["trades"] for b in books if b["arm"] == a]))}
    return out


def answer(ours: dict, index: dict) -> str:
    """The table's: 60 on our own list, 90 after two looks on the index, at most two points deeper on either."""
    good = [a for a in DECIDE if ours[a]["odds of 100 a year is better"] >= 60 and index[a]["after the looks"] >= 90 and max(ours[a]["deeper by"], index[a]["deeper by"]) <= 0.02]
    return f"put to him, if part 1 is not under 60: {max(good, key=lambda a: index[a]['the same at an equal swing'])}" if good else "the order stays"


def the_same_reference(books: list[dict], plateau: Path, window: str) -> int:
    """Demo's form of Saturday here and in M2's books, draw by draw, as far as M2 went."""
    there = {b["draw"]: b["returns"] for b in json.loads((plateau / f"plateau_{window}.json").read_text())["books"] if b["arm"] == TODAY}
    return sum(b["returns"] == there[b["draw"]] for b in books if b["arm"] == TODAY and b["draw"] in there)


def read(outdir: Path, plateau: Path | None) -> dict:
    raw = {k: json.loads((outdir / f"short_order_{k}.json").read_text()) for k in ("ours", "index")}
    if len({x["producer"]["commit"] for x in raw.values()}) != 1:
        raise ValueError("the two lists were run on different commits")
    got = {OURS: of_list(raw["ours"]["books"]), INDEX: of_list(raw["index"]["books"])}
    same = {OURS: the_same_reference(raw["ours"]["books"], plateau, WINDOW), INDEX: the_same_reference(raw["index"]["books"], plateau, f"{ht.INDEX}_{WINDOW}")} if plateau else None
    return {"run at commit": raw["ours"]["producer"]["commit"], "the answer": answer(got[OURS], got[INDEX]), "draws whose reference is M2's own": same, **got}


# ── asked after the read ──────────────────────────────────────────────────────

def first_names(found: dict[str, pd.DataFrame], trades: pd.DataFrame) -> dict:
    """Asked after the books (2026-12-23), registered nowhere: a book is one path of some 290 purchases a year, so it sees about one per cent
    a year. What the first names of each order earned sees more: the mean trade of a day's first FIRST names, less that of the order as it is,
    and less that of all the day's names."""
    pnl = trades[trades["reason"] != "END"].drop_duplicates(["date", "ticker"])[["date", "ticker", "pnl"]]
    out: dict = {}
    for n in FIRST:
        first, everyone = {}, None
        for a, d in found.items():
            e = d.dropna(subset=["place"]).merge(pnl, on=["date", "ticker"])
            everyone = e.groupby("date")["pnl"].mean() if a == TODAY else everyone
            first[a] = e.sort_values(["date", "place"], ascending=[True, False]).groupby("date").head(n).groupby("date")["pnl"].mean()
        out[f"the first {n}"] = {a: {"a trade": float(x.mean()), "over all the day's names": en.cell((x - everyone).dropna(), 1), **({} if a == TODAY else {"over the order as it is": en.cell((x - first[TODAY]).dropna(), len(DECIDE))})}
                                 for a, x in first.items()}
    return out


def run_first(sales: Path, high: Path, s30: Path) -> dict:
    share = s5.shares(sales, s5.sessions())
    weights = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    ours, others = dr.table(high / "s30")[0], ia.table(high / "index", high / "s30")[0]
    trades = pd.concat([ours, others], ignore_index=True)
    tables = {OURS: dr.table(high / "s30", unfinished=True)[0], INDEX: wd.everybody(high / "s30", high / "index")[0]}
    return {name: first_names(orders(d[d["date"] >= "2019-01-02"], weights, share), trades) for name, d in tables.items()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--sales", type=Path, help="S5's folder of the consolidated file")
    ap.add_argument("--high", type=Path, help="old_rules_2026_12's folder, its tables with the days of a high VIX")
    ap.add_argument("--s30", type=Path)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--first", action="store_true", help="what the first names of each order earned, trade by trade")
    ap.add_argument("--plateau", type=Path, help="M2's books, to hold the reference against")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    if not a.read and not (a.sales and a.high and a.s30 and a.index):
        ap.error("a run needs --sales, --high, --s30 and --index")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "short_order.json", read(a.outdir, a.plateau), why=WHY)
        log("short_order.json written")
    elif a.first:
        archive.write(a.outdir / "first_names.json", run_first(a.sales, a.high, a.s30), why=WHY)
        log("first_names.json written")
    else:
        run_all(a.outdir, a.sales, a.high, a.s30, a.index, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
