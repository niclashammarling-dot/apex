"""M2: does demo's new form stand on a plateau, and on more than a few trades?

    venv/bin/python -u -m backend.backtest.plateau_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --reports REPORTS.json [--workers 4]                      # our own list
    venv/bin/python -u -m backend.backtest.plateau_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --filings FILINGS [--workers 4]     # the index as it was
    venv/bin/python -m backend.backtest.plateau_2026_12 OUTDIR --read                                                                              # plateau.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-m2-does-demos-new-form-stand-on-a-plateau-
preregistration.md. The books are halt_2026_12's, demo's form of Saturday on 10,000 dollars, with one number moved a step at a time; HIGHDIR
holds the tables with the days of a high VIX (old_rules_2026_12 --high), so that a higher limit has names to ask for.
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

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_forms_2026_12 as df
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-m2-does-demos-new-form-stand-on-a-plateau-preregistration.md"
TODAY, QUIET = "as on Saturday", "nothing bought in the last two sessions before a report"
EARLIER = "the weights the evening's earlier books had"
# number -> (what it is on Saturday, the step down, the step up)
STEPS = {"stop loss": [0.08, 0.07, 0.09], "target": [0.06, 0.05, 0.07], "lock begins at": [0.04, 0.03, 0.05], "longest hold": [25, 20, 30], "size under the average": [0.5, 0.35, 0.65],
         "the average's length": [50, 40, 60], "largest position": [0.15, 0.125, 0.175], "places": [14, 12, 16], "no purchase from a VIX of": [30, 25, 35]}
KEYS = {"stop loss": "stop_loss_pct", "target": "take_profit_pct", "lock begins at": "profit_lock_trigger_pct", "longest hold": "max_hold_days", "largest position": "max_position_size",
        "places": "l2_risk_max_positions_count", "no purchase from a VIX of": "l1_eligibility_vix_max"}
SHAKEN = "the order's weights"
SHAKES = [1, 2]
SHAKE = 0.5                                  # each weight moved by up to so much of itself, either way
ARMS = {TODAY: (None, None), **{f"{n} {v:g}": (n, v) for n, (_, *steps) in STEPS.items() for v in steps}, **{f"{SHAKEN}, shake {k}": (SHAKEN, k) for k in SHAKES}, QUIET: (QUIET, None), EARLIER: (EARLIER, "earlier")}
LOOKS = 20                                   # the steps, two a number
BEST = [0.01, 0.05]                          # the share of the trades that are taken out, the best first
PEAK = 10                                    # of 100 at an equal swing: a step under it is worse
BETTER = 90
LAST_TWO = 2                                 # sessions before the reaction day

_SHARED: dict = {}


# ── the arms ──────────────────────────────────────────────────────────────────

def under_average(pre: dict, length: int) -> set[str]:
    """Sessions whose last close of SPY stands under its average of `length` closes, or that cannot be told."""
    spy = pre["raw_data"]["SPY"]["Close"].dropna()
    low = (spy < spy.rolling(length).mean()) | spy.rolling(length).mean().isna()
    at = pd.DatetimeIndex(spy.index).strftime("%Y-%m-%d").to_numpy()
    out = set()
    for d in pre["trading_days"]:
        k = int(np.searchsorted(at, d.isoformat())) - 1                      # the last close before the day
        if k < 0 or bool(low.iloc[k]):
            out.add(d.isoformat())
    return out


def shaken(weights: dict[str, dict[str, float]], seed: int | None) -> dict[str, dict[str, float]]:
    if seed is None:
        return weights
    rng = np.random.default_rng([wh.SEED, seed])
    return {w: {k: v * float(rng.uniform(1 - SHAKE, 1 + SHAKE)) for k, v in b.items()} for w, b in weights.items()}


@contextmanager
def without(blocked: set[tuple[str, str]]):
    """engine_fast's candidates less the names blocked that day, for this block."""
    from backend.backtest import engine_fast as ef
    plain = ef._get_candidates_from_cache

    def left(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw):
        return [c for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw) if (c["ticker"], today_str) not in blocked]
    ef._get_candidates_from_cache = left
    try:
        yield
    finally:
        ef._get_candidates_from_cache = plain


def blocked(events: dict[str, list[str]], days: list[str]) -> set[tuple[str, str]]:
    """The last two sessions before each reaction day."""
    at = {d: k for k, d in enumerate(days)}
    return {(t, days[at[e] - n]) for t, es in events.items() for e in es for n in range(1, LAST_TWO + 1) if at[e] >= n}


def book(arm: str, draw: int) -> dict:
    """Demo's form of Saturday with one number moved."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s, (number, value) = _SHARED, ARMS[arm]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    order = s["orders"][value if number in (SHAKEN, EARLIER) else None]
    if s["window"].startswith(ht.INDEX):
        cfg, names, chance = pk.values((pk.BAR,), "IS", s["demo"]), wd.asked(order), wd.OTHER_LOCKS
    else:
        _, parts, _, chance = df.ARMS[df.NEW]
        cfg = pk.values(parts, s["window"], s["demo"])
        names = pk.ordered_by(order, cfg) if order is not None else nullcontext()
    if number in KEYS:
        cfg = {**cfg, KEYS[number]: value}
    closed = s["closed"][value if number == "the average's length" else STEPS["the average's length"][0]]
    scale = {d: value / rb.HALF if d in closed else 1.0 for d in s["days"]} if number == "size under the average" else None
    outside = lp.beyond_the_measured("M2 moves the number") if number in ("target", "lock begins at") else nullcontext()
    with only_open(*opened), names, without(s["blocked"]) if number == QUIET else nullcontext(), outside:
        return rb.one_run(s["pre"], closed, cfg, (regime, True, way), chance, draw, begin=ht.ACCOUNT, add="down", scale=scale, start=s["start"], engine={"l2_risk_overflow_step": math.inf})


def _job(job: tuple[str, int]) -> dict:
    got = book(*job)
    kept = {"trades made": [[t[0], x[1], n[0], t[1], p] for t, x, n, p in zip(got["log"], got["exits"], got["names"], got["pnl"])]} if job[0] == TODAY else {}
    return {"arm": job[0], "draw": job[1], **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "invested": float(got["book"]["invested"].mean()), **kept}


# ── the runs ──────────────────────────────────────────────────────────────────

def _run(outdir: Path, window: str, started: dict, draws: list[int], workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    if co.closed_market_days(_SHARED["pre"]) != _SHARED["closed"][STEPS["the average's length"][0]]:
        raise RuntimeError(f"{window}: this module's days under the average are not the gate's own")
    rows = list(_map(_job, [(a, n) for a in ARMS for n in draws], workers))
    (outdir / f"plateau_{window}.json").write_text(json.dumps({"producer": started, "books": rows}))
    log(f"{window}: {len(rows)} books")


def _prepared(w: str, outdir: Path) -> dict:
    pre = rb._prepare(w, outdir)
    return {"pre": pre, "closed": {n: under_average(pre, n) for n in STEPS["the average's length"]}, "demo": rb.files()[0]}


def earlier_order(s30: Path) -> dict[tuple[str, str], float]:
    """package_2026_12.order_scores as it was until this read: fitted on the unfinished table less its unfinished trades."""
    d, _ = dr.table(s30, unfinished=True)
    new, _ = dr.chosen_scores(d[d["reason"] != "END"], d)
    d = d.assign(new=new).dropna(subset=["new"])
    return dict(zip(zip(d["ticker"], d["date"]), d.groupby("date")["new"].rank(pct=True).astype(float)))


def our_orders(high: Path, s30: Path) -> dict[int | str | None, dict[tuple[str, str], float]]:
    """(name, day) -> its place: by the weights as S30 fitted them, which are production's (data/entry_order_weights.json holds the last of
    them), by each shake, and by those the evening's other books had. The last were fitted with 29 days at the
    windows' ends whose finished trades were a handful (found 2026-12-23 by this function's own control), so they are an arm here."""
    d, _ = dr.table(high / "s30", unfinished=True)
    weights = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    again = dr.chosen_scores(*[dr.table(s30)[0]] * 2)[1]
    apart = max(abs(float(again[w][k]) - v) for w, b in weights.items() for k, v in b.items())
    if apart > 1e-12:
        raise RuntimeError(f"S30's weights cannot be made again from its own table: {apart:.2e} apart")
    out: dict[int | str | None, dict[tuple[str, str], float]] = {}
    for seed in (None, *SHAKES):
        e = d.assign(new=ia.order_place(d, shaken(weights, seed))).dropna(subset=["new"])
        out[seed] = dict(zip(zip(e["ticker"], e["date"]), e.groupby("date")["new"].rank(pct=True).astype(float)))
    was = earlier_order(s30)
    out["earlier"] = {**{k: v for k, v in out[None].items() if k not in was}, **was}
    return out


def run_ours(outdir: Path, high: Path, s30: Path, reports: Path, workers: int, log) -> None:
    global _SHARED
    started, orders, all_days = archive.producer(WHY), our_orders(high, s30), ar.sessions()
    quiet = blocked(ar.ours_of(reports, all_days), all_days)
    for w, (a, b) in wh.RUNS.items():
        if not (outdir / f"plateau_{w}.json").exists():
            mine = {seed: {k: v for k, v in o.items() if a <= k[1] <= b} or None for seed, o in orders.items()}
            _SHARED = {**(p := _prepared(w, outdir)), "window": w, "orders": mine, "blocked": quiet, "start": None, "days": [d.isoformat() for d in p["pre"]["trading_days"]]}
            _run(outdir, w, started, rb.DRAWS, workers, log)


def run_index(outdir: Path, high: Path, s30: Path, index: Path, filings: Path, workers: int, log) -> None:
    global _SHARED
    started, all_days = archive.producer(WHY), ar.sessions()
    d, _ = wd.everybody(high / "s30", high / "index")
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    orders = {seed: wd.the_days_order(d, shaken(weights, seed)) for seed in (None, *SHAKES)}
    orders["earlier"] = orders[None]                                         # the index's books have had S30's own weights all along
    quiet = blocked(ar.events_of(filings, all_days), all_days)
    bars, of = pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    for w in wd.WINDOWS:
        if not (outdir / f"plateau_{ht.INDEX}_{w}.json").exists():
            p = _prepared(w, outdir)
            pre = wd.with_the_others(p["pre"], bars, of)
            start = max(d["date"].min(), pre["trading_days"][0].isoformat())
            _SHARED = {**p, "pre": pre, "window": f"{ht.INDEX}_{w}", "orders": orders, "blocked": quiet, "start": start, "days": [x.isoformat() for x in pre["trading_days"] if x.isoformat() >= start]}
            _run(outdir, f"{ht.INDEX}_{w}", started, list(range(1, ht.INDEX_DRAWS + 1)), workers, log)


# ── the reads ─────────────────────────────────────────────────────────────────

def steps(runs: dict[str, list[dict]]) -> dict:
    """Every arm against the form as on Saturday."""
    out = {}
    for a in ARMS:
        if a != TODAY:
            o = od.of_books(runs, a, TODAY)
            odds = o["odds of 100 a year is better"]
            out[a] = {**{k: o[k] for k in ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows")},
                      "after the looks": max(0.0, 100 - (1 if a in (QUIET, EARLIER) else LOOKS) * (100 - odds)), "fall, with and without": o["fall, with and without"]}
    return out


def judged(ours: dict, index: dict) -> dict[str, str]:
    """The table's answer for each number. A step that changes no trade reads 0 of 100 and is no worse: it must also lose."""
    out = {}
    for n in [*STEPS, SHAKEN]:
        mine = [a for a, (number, _) in ARMS.items() if number == n]
        if all(r[a]["the same at an equal swing"] < PEAK and r[a]["gain a year at an equal swing"] < 0 for r in (ours, index) for a in mine):
            out[n] = "a peak"
        else:
            better = [a for a in mine if all(r[a]["after the looks"] >= BETTER for r in (ours, index))]
            out[n] = f"better at {better}" if better else "a plateau"
    q = [r[QUIET]["odds of 100 a year is better"] for r in (ours, index)]
    return {**out, QUIET: "put to him" if q[1] >= 60 and q[0] >= 40 else "stops nothing"}


def shares(b: dict) -> pd.DataFrame:
    """Each trade of a book as a share of the account the day it was bought."""
    t = pd.DataFrame(b["trades made"], columns=["bought", "sold", "ticker", "sector", "pnl"])
    equity = pd.Series(ht.ACCOUNT * np.cumprod(1 + np.array(b["returns"])), index=b["days"][-len(b["returns"]):]).reindex(b["days"]).shift(1).fillna(ht.ACCOUNT)
    return t.assign(share=t["pnl"] / t["bought"].map(equity).to_numpy(float), year=t["sold"].fillna(b["days"][-1]).str[:4])


def grown(share: pd.Series, years: float) -> float:
    return float(np.exp(np.log1p(share).sum() / years) - 1)


def leans_on(runs: dict[str, list[dict]]) -> dict:
    """What a year is worth without the best trades, the best name, the best sector and the best year; every window weighted by its length."""
    rows: list[tuple[str, float, float]] = []
    carried: dict[str, list[float]] = {}
    for books in runs.values():
        for b in books:
            if b["arm"] != TODAY:
                continue
            t, years = shares(b), len(b["days"]) / 252
            s = t["share"].sort_values(ascending=False)
            cut = {"all of it": t["share"], **{f"without the best {f:.0%} of the trades": s.iloc[math.ceil(f * len(s)):] for f in BEST}, **{f"without the worst {f:.0%} of the trades": s.iloc[:len(s) - math.ceil(f * len(s))] for f in BEST}}
            for k, c in (("name", "ticker"), ("sector", "sector")):
                by = t.groupby(c)["share"].sum()
                cut[f"without the best {k}"] = t.loc[t[c] != by.idxmax(), "share"]
                carried.setdefault(f"the best {k}'s part of the sum", []).append(float(by.max() / by.sum()) if by.sum() > 0 else np.nan)
            rows += [(k, grown(x, years), years) for k, x in cut.items()]
            by_year = t.groupby("year")["share"].sum()
            rows.append(("without the best year", grown(t.loc[t["year"] != by_year.idxmax(), "share"], years - 1), years - 1))
    d = pd.DataFrame(rows, columns=["what", "growth", "years"])
    return {**{k: float(np.average(x["growth"], weights=x["years"])) for k, x in d.groupby("what", sort=False)}, **{k: float(np.nanmedian(v)) for k, v in carried.items()}}


def by_year(runs: dict[str, list[dict]]) -> dict[str, float]:
    """The form's own growth, year by year, the mean of the draws; a year that a window holds less than half of is left out."""
    got: dict[str, list[float]] = {}
    for books in runs.values():
        for b in books:
            if b["arm"] == TODAY:
                r = pd.Series(b["returns"], index=b["days"][-len(b["returns"]):])                                     # the first day has none
                for y, x in r.groupby(r.index.str[:4]):
                    if len(x) >= 126:
                        got.setdefault(y, []).append(float(np.prod(1 + x) - 1))
    return {y: float(np.mean(v)) for y, v in sorted(got.items())}


def read(outdir: Path) -> dict:
    def stored(windows: list[str]) -> tuple[dict[str, list[dict]], set[str]]:
        raw = {w: json.loads((outdir / f"plateau_{w}.json").read_text()) for w in windows}
        return {w: x["books"] for w, x in raw.items()}, {x["producer"]["commit"] for x in raw.values()}
    (ours, a), (index, b) = stored(list(wh.RUNS)), stored([f"{ht.INDEX}_{w}" for w in wd.WINDOWS])
    if len(a | b) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(a | b)}")
    out = {k: {"a year": wd.growth(r, TODAY), "steps": steps(r), "what it leans on": leans_on(r), "by year": by_year(r)} for k, r in (("our own list", ours), ("the index as it was", index))}
    return {"run at commit": (a | b).pop(), "the answers": judged(out["our own list"]["steps"], out["the index as it was"]["steps"]), **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, help="old_rules_2026_12's folder, its tables with the days of a high VIX")
    ap.add_argument("--s30", type=Path)
    ap.add_argument("--index", type=Path, help="the whole index as it was in place of our own list")
    ap.add_argument("--reports", type=Path, help="our own list's reports")
    ap.add_argument("--filings", type=Path, help="the index's")
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    if not a.read and not (a.high and a.s30 and (a.filings if a.index else a.reports)):
        ap.error("a run needs --high, --s30, and --reports or --index with --filings")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "plateau.json", read(a.outdir), why=WHY)
        log("plateau.json written")
    elif a.index:
        run_index(a.outdir, a.high, a.s30, a.index, a.filings, a.workers, log)
    else:
        run_ours(a.outdir, a.high, a.s30, a.reports, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
