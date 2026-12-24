"""M15: is the rule about SPY's 50-day average worth having: nothing, half or a whole position bought while SPY stands under it.

    A=backend.backtest.market_average_2026_12
    venv/bin/python -u -m $A OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --plateau PLATEAUDIR --stops STOPSDIR [--workers 3]
    venv/bin/python -m $A OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --read                       # market_average.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-m15-is-the-rule-about-spys-average-worth-having-
preregistration.md. Demo's form of Saturday on both lists (saturday_2026_12) and live's on our own (falls_2026_12). The controls: demo's half
is M2's own book, and live's none the book stops_2026_12 stored.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import falls_2026_12 as fa
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import stops_2026_12 as st
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-m15-is-the-rule-about-spys-average-worth-having-preregistration.md"
NONE, HALF, WHOLE = "nothing bought under the average", "half a position under it", "a whole position under it"
OF_HALF = [0.0, 1.0, 2.0]                    # of the half position demo's form buys under the average
DEMO = dict(zip((NONE, HALF, WHOLE), OF_HALF))
LIVE = {NONE: "stop", HALF: "half", WHOLE: "full"}                                        # real_book_2026_12.by_day's ways
DEMOS, LIVES = "demo's form", "live's form"
PAIRS = {"half over none": (HALF, NONE), "whole over none": (WHOLE, NONE), "whole over half": (WHOLE, HALF)}
LOOKS = 2
SURE = 90                                    # odds of 100
SAME_WAY = 60                                # odds of 100 the other books have to show the same way
DEEPER = 0.02                                # points the worst window's fall may grow
_SHARED: dict = {}


# ── the books ─────────────────────────────────────────────────────────────────

def _demo_job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s = sa._SHARED
    return {"arm": arm, "draw": draw, **sa.kept(sa.book(draw, scale={d: DEMO[arm] if d in s["closed"] else 1.0 for d in s["days"]}))}


def _live_job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s, regime = _SHARED, ds.ARMS[ds.LIVE][1]
    return {"arm": arm, "draw": draw, **sa.kept(rb.one_run(s["pre"], s["closed"], s["cfg"], (regime, True, LIVE[arm]), ds.CHANCE, draw, begin=ht.ACCOUNT))}


def the_same(rows: list[dict], arm: str, there: list[dict], of: str, window: str) -> int:
    """The control: `arm` is a book another run has stored, day for day, in every draw both have."""
    was = {b["draw"]: b["returns"] for b in there if b["arm"] == of}
    mine = [r for r in rows if r["arm"] == arm and r["draw"] in was]
    if not mine or any(r["returns"] != was[r["draw"]] for r in mine):
        raise RuntimeError(f"{window}: {arm!r} is not the stored {of!r}")
    return len(mine)


def run_all(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, stops: Path, workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, live = archive.producer(WHY), {**rb.files()[1], "stop_loss_pct": fa.LIVES_STOP}

    def books(path: Path) -> list[dict]:
        return json.loads(path.read_text())["books"]
    for w in sa.each_window(outdir, high, s30, index, lambda w: (outdir / f"demo_{w}.json").exists()):
        rows = list(_map(_demo_job, [(a, n) for a in DEMO for n in sa.draws(w)], workers))
        same = the_same(rows, HALF, books(plateau / f"plateau_{w}.json"), sa.TODAY, w)
        (outdir / f"demo_{w}.json").write_text(json.dumps({"producer": started, "under": sorted(sa._SHARED["closed"]), "books": rows}))
        log(f"{DEMOS}, {w}: {len(rows)} books, half is M2's in {same} draws")
    for w in wh.RUNS:
        if (outdir / f"live_{w}.json").exists():
            continue
        pre = rb._prepare(w, outdir)
        _SHARED.update(pre=pre, closed=co.closed_market_days(pre), cfg=live)
        rows = list(_map(_live_job, [(a, n) for a in LIVE for n in rb.DRAWS], workers))
        same = the_same(rows, NONE, books(stops / f"live_{w}.json"), st.NO_CAP, w)
        (outdir / f"live_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{LIVES}, {w}: {len(rows)} books, none is M4's in {same} draws")


# ── the reads ─────────────────────────────────────────────────────────────────

def worst(runs: dict[str, list[dict]], arm: str) -> float:
    """The deepest fall of a window, the mean of its draws."""
    return max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == arm])) for rows in runs.values())


def pair(runs: dict[str, list[dict]], arm: str, base: str) -> dict:
    o = od.of_books(runs, arm, base)
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows", "swing, with and without")
    return {**{k: o[k] for k in keep}, **{f"{k}, after the looks": max(0, 100 - LOOKS * (100 - o[k])) for k in keep[:2]}, "deeper in the worst window": worst(runs, arm) - worst(runs, base)}


def in_the_falls(runs: dict[str, list[dict]], found: list[dict]) -> list[dict]:
    """What each book made from a fall's high to its low, the mean of the draws. A fall that runs over from one window into the next is
    followed through both, the book of the second opened empty; one that began before the first window is left out."""
    windows = sorted(runs.values(), key=lambda rows: rows[0]["days"][0])
    first, last, out = windows[0][0]["days"][0], windows[-1][0]["days"][-1], []
    for f in found:
        if first <= f["high"] and f["low"] <= last:
            made: dict[str, dict[int, float]] = {a: {} for a in DEMO}
            for r in (r for rows in windows for r in rows):
                x = [1 + v for d, v in zip(r["days"][1:], r["returns"]) if f["high"] < d <= f["low"]]
                made[r["arm"]][r["draw"]] = made[r["arm"]].get(r["draw"], 1.0) * float(np.prod(x))
            out.append({"high": f["high"], "low": f["low"], "SPY fell": f["depth"], **{a: float(np.mean(list(x.values()))) - 1 for a, x in made.items()}})
    return out


def of_books(runs: dict[str, list[dict]], found: list[dict]) -> dict:
    return {"a year": {a: wd.growth(runs, a) for a in DEMO}, "worst window's fall": {a: worst(runs, a) for a in DEMO}, "invested": {a: float(np.mean([r["invested"] for w in runs.values() for r in w if r["arm"] == a])) for a in DEMO},
            **{k: pair(runs, *p) for k, p in PAIRS.items()}, "from high to low": in_the_falls(runs, found)}


def of_trades(d: pd.DataFrame, under: set[str]) -> dict:
    """Beside: the trades bought on days under the average less those bought over it, the days' own means, whole months drawn."""
    day = d.groupby("date")["pnl"].mean()
    at = day.index.isin(under)
    r = wh.split_ci(day.to_numpy(float), at, day.index.str[:7].to_numpy())
    return {"days": len(day), "under it": float(at.mean()), "a trade under": float(day[at].mean()), "a trade over": float(day[~at].mean()), "odds of 100 that one under earns more": round(100 * (1 - r["p_better"])), "ci95": r["ci95"]}


def answers(index: dict, ours: dict, live: dict) -> dict[str, str]:
    def deep(k: str, *books: dict) -> bool:
        return max(b[k]["deeper in the worst window"] for b in books) > DEEPER
    odds, level = "odds of 100 a year is better", "the same at an equal swing"
    first = "as ruled: demo half, live the stop until it follows demo"
    k = "half over none"
    if index[k][odds] >= SURE and min(ours[k][odds], live[k][odds]) >= SAME_WAY and not deep(k, index, ours, live):
        first = "the stop has no case left: live at half too is put to him"
    elif index[k][odds] < SAME_WAY:
        first = "the stop's cost was our own list's: demo's half is put to him again"
    k = "whole over half"
    no_rule = index[k][f"{level}, after the looks"] >= SURE and ours[k][level] >= SAME_WAY and not deep(k, index, ours)
    return {"the stop": first, "the half": "no rule at all in demo is put to him" if no_rule else "half stands"}


def read(outdir: Path, high: Path, s30: Path, index: Path) -> dict:
    ours, a = sa.stored_books(outdir, "demo", sa.WINDOWS[sa.OURS])
    others, b = sa.stored_books(outdir, "demo", sa.WINDOWS[sa.INDEX])
    live, c = sa.stored_books(outdir, "live", tuple(wh.RUNS))
    if len({a, b, c}) != 1:
        raise ValueError(f"the books were run at {a}, {b} and {c}")
    under = {d for f in outdir.glob("demo_*.json") for d in json.loads(f.read_text())["under"]}
    found = fa.falls(ht.spy_closes(outdir))
    out = {f"{DEMOS}, {sa.INDEX}": of_books(others, found), f"{DEMOS}, {sa.OURS}": of_books(ours, found), f"{LIVES}, {sa.OURS}": of_books(live, found)}
    now, mine = ia.table(high / "index", high / "s30")[0], dr.table(high / "s30")[0]
    return {"run at commit": a, "the answers": answers(*out.values()), **out, "beside, trade by trade": {sa.INDEX: of_trades(now[now["reason"] != "END"], under), sa.OURS: of_trades(mine, under)}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("high", "s30", "index"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    for name in ("plateau", "stops"):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true")
    a = ap.parse_args(argv)
    if not a.read and not (a.plateau and a.stops):
        ap.error("a run needs --plateau and --stops, the books it is held against")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "market_average.json", read(a.outdir, a.high, a.s30, a.index), why=WHY)
        log("market_average.json written")
    else:
        run_all(a.outdir, a.high, a.s30, a.index, a.plateau, a.stops, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
