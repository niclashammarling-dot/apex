"""S29's entries in a book whose L5 price group stands, as it does in production: the package test had no L5 (Niclas 2026-12-23: "Testa
först, visa ärliga odds och risk, sedan fatta beslut").

    venv/bin/python -u -m backend.backtest.price_group_2026_12 OUTDIR --s30 S30DIR [--workers 3]     # four arms, six windows, five draws
    venv/bin/python -m backend.backtest.price_group_2026_12 OUTDIR --s30 S30DIR --read               # price_group.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s29-the-entries-with-l5s-price-group-standing-
preregistration.md. The group: a name ahead of its sector's fund over eight closes, or with 1.2 times as much volume on the days it rose
as on the days it fell over twenty (gate/l5_positioning.py); tests/test_price_group_2026_12.py holds it to the lock's own two checks.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh
from backend.gate.l5_positioning import VOL_ACCUM_THRESHOLD, VOL_ACCUM_WINDOW

WHY = "raw/notes/2026-12/2026-12-23-apex-s29-the-entries-with-l5s-price-group-standing-preregistration.md"
CLOSES = 8                                                                 # _check_relative_strength asks for period="8d"
FIRST = 5                                                                  # the day's first names, one round of the runner's questions
THREE = (pk.BAR, pk.ORDER, pk.ADD)
DEMO, ENTRIES, GONE, DEMO_GONE = "demo from Monday", "the three entries", "the three entries, the group gone", "demo from Monday, the group gone"
ARMS = {DEMO: ((), True), ENTRIES: (THREE, True), GONE: (THREE, False), DEMO_GONE: ((), False)}     # arm -> (the package's parts, the group stands)
AGAINST = ((ENTRIES, DEMO), (GONE, DEMO), (GONE, ENTRIES), (DEMO_GONE, DEMO))

_SHARED: dict = {}


# ── the group ─────────────────────────────────────────────────────────────────

def through(raw: pd.DataFrame, ticker_sector: dict[str, str], sector_etf: dict[str, str]) -> pd.DataFrame:
    """Sessions x names: whether L5's price group lets the name through at that close. Where a sector had no fund yet, the mean of its
    names stands for it."""
    held = raw.columns.get_level_values(0)
    names = [t for t in ticker_sector if t in held]
    close = pd.DataFrame({t: raw[t]["Close"] for t in names})
    volume = pd.DataFrame({t: raw[t]["Volume"] for t in names})
    went = close / close.shift(CLOSES - 1) - 1
    fund = {}
    for s in {ticker_sector[t] for t in names}:
        own, etf = went[[t for t in names if ticker_sector[t] == s]].mean(axis=1), sector_etf.get(s)
        fund[s] = (raw[etf]["Close"] / raw[etf]["Close"].shift(CLOSES - 1) - 1).fillna(own) if etf in held else own
    ahead = pd.DataFrame({t: went[t] > fund[ticker_sector[t]] for t in names})
    step = close.diff()
    up, down = (volume.where(side, 0.0).rolling(VOL_ACCUM_WINDOW - 1).sum() for side in (step > 0, step < 0))
    bought = ((down == 0) | (up > VOL_ACCUM_THRESHOLD * down)) & (close.notna().rolling(VOL_ACCUM_WINDOW).sum() == VOL_ACCUM_WINDOW)
    out = ahead | bought
    out.index = pd.DatetimeIndex(out.index).strftime("%Y-%m-%d")
    return out


@contextmanager
def stands(let: set[tuple[str, str]]):
    """engine_fast's candidates without the names the group refuses that day, for this block."""
    from backend.backtest import engine_fast as ef
    plain = ef._get_candidates_from_cache

    def kept(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw):
        return [c for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw) if (c["ticker"], today_str) in let]
    ef._get_candidates_from_cache = kept
    try:
        yield
    finally:
        ef._get_candidates_from_cache = plain


# ── who gets through ──────────────────────────────────────────────────────────

def name_days(s30: Path, outdir: Path) -> pd.DataFrame:
    """S30's names and days in the sectors demo opens on Monday, with the new order's score and the group's answer."""
    from backend.config import EXCLUDED_SECTORS
    d, _ = dr.table(s30, unfinished=True)
    new, _ = dr.chosen_scores(d[d["reason"] != "END"], d)
    d = d.assign(new=new)
    d = d[~d["sector"].isin(set(EXCLUDED_SECTORS) - set(ds.ARMS[ds.MONDAY][3]))]
    let = []
    for w, (a, b) in wh.RUNS.items():
        g = pd.read_parquet(outdir / f"group_{w}.parquet")
        g = g.loc[(g.index >= a) & (g.index <= b)].stack().rename("through").rename_axis(["date", "ticker"]).reset_index()
        let.append(g.assign(window=w))
    return d.merge(pd.concat(let, ignore_index=True), on=["date", "ticker"], how="inner")


def shares(d: pd.DataFrame, bar: float) -> dict:
    """The part of names and days the group lets through, a window and in all, for each kind of name."""
    ranked = d.dropna(subset=["new"]).sort_values(["date", "new"], ascending=[True, False])
    kinds = {"over the bar": d[d["score"] >= bar], "under the bar": d[d["score"] < bar], "the new order's first five": ranked.groupby("date").head(FIRST),
             "the first five under the bar": ranked[ranked["score"] < bar].groupby("date").head(FIRST)}
    return {k: {"all": float(x["through"].mean()), "names and days": len(x), **{w: float(g.mean()) for w, g in x.groupby("window")["through"]}} for k, x in kinds.items()}


# ── the books ─────────────────────────────────────────────────────────────────

def _book_job(job: tuple[str, int]) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import only_open
    arm, draw = job
    s, (parts, group) = _SHARED, ARMS[arm]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    cfg = pk.values(parts, s["window"], s["demo"])
    ordered = pk.ORDER in parts and s["place"] is not None
    with only_open(*opened), pk.ordered_by(s["place"], cfg) if ordered else nullcontext(), stands(s["let"]) if group else nullcontext():
        got = rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), s["chance"], draw, begin=ds.DEMO_DOLLARS, add="down" if pk.ADD in parts else None,
                         engine={"l2_risk_overflow_step": math.inf})
    b = got["book"]
    return {"arm": arm, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "trade": [[round(float(p), 5), int(h)] for (*_, p, h), (*_, why) in zip(got["log"], got["exits"]) if why != "END_OF_BACKTEST"]}


def run_all(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    for w in wh.RUNS:
        if not (outdir / f"group_{w}.parquet").exists():
            pre = rb._prepare(w, outdir)
            through(pre["raw_data"], pre["ticker_sector"], pre["sector_etf"]).to_parquet(outdir / f"group_{w}.parquet")
            log(f"{w}: the group's answer for every name and day")
    over = shares(name_days(s30, outdir), demo["l3_score_threshold_min"])["over the bar"]["all"]
    chance = ds.CHANCE / over
    log(f"the group lets {over:.1%} of the names over the bar through, so {chance:.3f} pass the other locks")
    place = pk.order_scores(s30)
    for w, (a, b) in wh.RUNS.items():
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        g = pd.read_parquet(outdir / f"group_{w}.parquet").stack()
        here = {k: v for k, v in place.items() if a <= k[1] <= b}
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "window": w, "place": here or None, "chance": chance,
                   "let": {(t, d) for d, t in g[g].index}}
        rows = list(_map(_book_job, [(arm, n) for arm in ARMS for n in rb.DRAWS], workers))
        path.write_text(json.dumps({"producer": started, "chance": chance, "books": rows}))
        log(f"{w}: {len(rows)} books")


# ── the read ──────────────────────────────────────────────────────────────────

def read(outdir: Path, s30: Path) -> dict:
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits, chance = {x["producer"]["commit"] for x in raw.values()}, {x["chance"] for x in raw.values()}
    if len(commits) != 1 or len(chance) != 1:
        raise ValueError(f"the windows were not run as one: commits {sorted(commits)}, chances {sorted(chance)}")
    runs = {w: x["books"] for w, x in raw.items()}
    demo, _ = rb.files()
    books = pd.DataFrame([{**{k: r[k] for k in ("arm", "positions", "invested", "trades")}, **rb.figures(r, rb.FALLS), "window": w} for w, rows in runs.items() for r in rows])
    show = ["cagr", "fall", "positions", "invested", "trades"]
    figures = {a: {c: float(v) for c, v in g.groupby("window")[show].mean().mean().items()} for a, g in books.groupby("arm")}
    return {"run at commit": commits.pop(), "chance": chance.pop(), "through the group": shares(name_days(s30, outdir), demo["l3_score_threshold_min"]),
            "arms": {a: {**figures[a], **pk.shape([r for rows in runs.values() for r in rows if r["arm"] == a])} for a in ARMS},
            "against": {f"{a} over {b}": {**od.of_books(runs, a, b), "lead at an equal swing by window": pk.lead_at_even_swing(runs, a, b)} for a, b in AGAINST}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names and moves")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if not a.read:
        run_all(a.outdir, a.s30, a.workers, log)
        return 0
    archive.write(a.outdir / "price_group.json", read(a.outdir, a.s30), why=WHY)
    log("price_group.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
