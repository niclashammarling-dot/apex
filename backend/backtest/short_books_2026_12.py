"""S44, part 2: the two uses of the short sellers' find in demo's whole book: smaller positions in the most sold short, and a list without them.

    venv/bin/python -u -m backend.backtest.short_books_2026_12 OUTDIR --early S39DIR --sales SALESDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --plateau PLATEAUDIR [--workers 3]
    venv/bin/python -m backend.backtest.short_books_2026_12 OUTDIR --read                                                    # short_books.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s44-what-the-short-sellers-find-can-be-used-for-
preregistration.md § Part 2. The books are saturday_2026_12's, over the windows that have short sales.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import odds_2026_12 as od
from backend.backtest import plateau_2026_12 as pl
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import short_years_2026_12 as sy
from backend.backtest import wide_2026_12 as wd

WHY = "raw/notes/2026-12/2026-12-24-apex-s44-what-the-short-sellers-find-can-be-used-for-preregistration.md"
LESS, LIST, SECTOR = "less in the most sold short", "the list without its most sold short", "the same within each sector"
TOLD = "every size told"                     # the control: full positions, told name by name, must be the reference
ARMS = (LESS, LIST, SECTOR)
FULL = 0.15                                  # demo's position
SMALLER = 0.09                               # three fifths of it
LOOKS = 3
DEEPER = 0.02
WINDOWS = {sa.OURS: ("OLD3", "OLD4", "OOS", "IS"), sa.INDEX: sa.WINDOWS[sa.INDEX]}

_SHARED: dict = {}


# ── who is left out, and who is bought smaller ────────────────────────────────

def smaller(d: pd.DataFrame, week: pd.DataFrame) -> dict[tuple[str, str], float]:
    """(name, day) -> the share of the account a purchase takes: SMALLER in the half of the day's names most sold short; one whose share is
    not known gets FULL by not being here."""
    e = d[["date", "ticker"]].assign(name=s5.plain(d["ticker"]).to_numpy()).merge(week, on=["date", "name"])
    most = e.groupby("date")["share"].rank(pct=True) > 0.5
    return {(t, day): SMALLER for t, day in zip(e.loc[most, "ticker"], e.loc[most, "date"])}


def left_out(d: pd.DataFrame, season: pd.DataFrame, within: bool) -> set[tuple[str, str]]:
    """The days of each quarter for the names that stood in the third most sold short on its first session."""
    e = su.parted(d[["date", "ticker", "sector"]].assign(name=s5.plain(d["ticker"]).to_numpy()), season, within)
    out = e[~e["least"].astype(bool)]
    return set(zip(out["ticker"], out["date"]))


@contextmanager
def sizes(by: dict[tuple[str, str], float]):
    """engine_fast's candidates told their own size, for this block: the engine then reads the candidate's in place of the file's."""
    from backend.backtest import engine_fast as ef
    plain, kwargs = ef._get_candidates_from_cache, co.book_kwargs

    def told(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw):
        return [{**c, "kelly_size": by.get((c["ticker"], today_str), FULL)} for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw)]
    ef._get_candidates_from_cache = told
    co.book_kwargs = lambda *a, **k: {**kwargs(*a, **k), "size_fixed": None}
    try:
        yield
    finally:
        ef._get_candidates_from_cache, co.book_kwargs = plain, kwargs


# ── the books ─────────────────────────────────────────────────────────────────

def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s, held = _SHARED, sa._SHARED["order"]
    on_index = sa._SHARED["window"].startswith(sa.ht.INDEX)
    by = {TOLD: {}, LESS: s["smaller"]}.get(arm)
    gone = s["out"].get(arm, set())
    if on_index:
        order = {day: [{**c, **({"kelly_size": by.get((c["ticker"], day), FULL)} if by is not None else {})} for c in names if (c["ticker"], day) not in gone] for day, names in held.items()}
        sa._SHARED["order"] = order
    try:
        with sizes(by) if by is not None else nullcontext(), pl.without(gone) if gone and not on_index else nullcontext():
            got = sa.book(draw)
    finally:
        sa._SHARED["order"] = held
    return {"arm": arm, "draw": draw, **sa.kept(got)}


def run_all(outdir: Path, early: Path, sales: Path, high: Path, s30: Path, index: Path, plateau: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started = archive.producer(WHY)
    short, traded = su.daily([(early / "sales", sy.sessions()[:-sy.BOTH]), (sales, s5.sessions())])
    week, season = su.long(su.share(short, traded, su.WEEK), "share"), su.share(short, traded, su.SEASON)
    tables = {sa.OURS: dr.table(high / "s30", unfinished=True)[0], sa.INDEX: wd.everybody(high / "s30", high / "index")[0]}
    steer = {k: {"smaller": smaller(d, week), "out": {LIST: left_out(d[d["date"] >= sy.FROM], season, False), SECTOR: left_out(d[d["date"] >= sy.FROM], season, True)}} for k, d in tables.items()}
    log("; ".join(f"{k}: {len(x['smaller'])} names and days smaller, {len(x['out'][LIST])} and {len(x['out'][SECTOR])} left out" for k, x in steer.items()))
    wanted = {w for ws in WINDOWS.values() for w in ws}
    for w in sa.each_window(outdir, high, s30, index, lambda w: w not in wanted or (outdir / f"short_books_{w}.json").exists()):
        _SHARED = steer[sa.INDEX if w.startswith(sa.ht.INDEX) else sa.OURS]
        rows = list(_map(_job, [(a, n) for a in (sa.TODAY, *ARMS) for n in sa.draws(w)] + [(TOLD, 1)], workers))
        same = sa.as_m2s(rows, plateau, w)
        one, told = (next(r["returns"] for r in rows if r["arm"] == a and r["draw"] == 1) for a in (sa.TODAY, TOLD))
        if one != told:
            raise RuntimeError(f"{w}: full positions told name by name are not the reference")
        (outdir / f"short_books_{w}.json").write_text(json.dumps({"producer": started, "books": [r for r in rows if r["arm"] != TOLD]}))
        log(f"{w}: {len(rows)} books, the reference is M2's in {same} draws, the control holds")


# ── the read ──────────────────────────────────────────────────────────────────

def of_list(runs: dict[str, list[dict]]) -> dict:
    def worst(a: str) -> float:
        return max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in runs.values())
    out: dict = {"a year as on Saturday": wd.growth(runs, sa.TODAY)}
    for a in ARMS:
        o = od.of_books(runs, a, sa.TODAY)
        out[a] = {**{k: o[k] for k in ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows", "swing, with and without")},
                  "after the looks": max(0.0, 100 - LOOKS * (100 - o["the same at an equal swing"])), "worst window's fall": worst(a), "deeper by": worst(a) - worst(sa.TODAY), "invested": float(np.mean([r["invested"] for rows in runs.values() for r in rows if r["arm"] == a]))}
    return out


def answer(ours: dict, index: dict) -> dict[str, str]:
    return {a: "put to him" if all(x[a]["the same at an equal swing"] >= 60 and x[a]["deeper by"] <= DEEPER for x in (ours, index)) else "no use in this book" for a in ARMS}


def read(outdir: Path) -> dict:
    ours, a = sa.stored_books(outdir, "short_books", WINDOWS[sa.OURS])
    index, b = sa.stored_books(outdir, "short_books", WINDOWS[sa.INDEX])
    if a != b:
        raise ValueError(f"our list was run at {a}, the index at {b}")
    r = {sa.OURS: of_list(ours), sa.INDEX: of_list(index)}
    return {"run at commit": a, "the answers": answer(r[sa.OURS], r[sa.INDEX]), **r}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = ("early", "sales", "high", "s30", "index", "plateau")
    for name in needs:
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true")
    a = ap.parse_args(argv)
    if not a.read and not all(getattr(a, n) for n in needs):
        ap.error(f"a run needs {', '.join('--' + n for n in needs)}")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "short_books.json", read(a.outdir), why=WHY)
        log("short_books.json written")
    else:
        run_all(a.outdir, a.early, a.sales, a.high, a.s30, a.index, a.plateau, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
