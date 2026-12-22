"""R219 (Niclas 2026-12-22: "Gör ett test på materials och är det över neutralt så använder vi demo som experiment"):
does an excluded sector's own entry earn above neutral (profit factor 1.00) on today's score and exits?

    venv/bin/python -u -m backend.backtest.excluded_sectors_2026_12 OUTDIR [--windows IS,OOS] [--workers 3]
    venv/bin/python -u -m backend.backtest.excluded_sectors_2026_12 OUTDIR --book     # the whole-book arms, 20 starts
    venv/bin/python -m backend.backtest.excluded_sectors_2026_12 OUTDIR --read        # the rule on the stored rows

Pre-registered before any run: vault raw/notes/2026-12/2026-12-22-apex-r219-materials-and-financials-cell-preregistration.md.
Every constant below is that note's; a change here is a change of the registered test and goes into the note first.

A sector is opened in this process only: config.EXCLUDED_SECTORS is one dict object that the engine, the regime layer and
the panels all read, so `only_open` empties or restores it in place and no file changes. The signal cache is keyed on the
exclusions, so the caches production-shaped runs use are not touched; the coverage census CHECK 106 reads is redirected
to OUTDIR.

Writes OUTDIR/sessions_<window>.csv (one row per session and name: conditions, score per regime, isolated outcome),
OUTDIR/book_<window>.json and OUTDIR/read.json.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest.battery_2026_10 import N_STARTS, WINDOWS

PREREG = "vault raw/notes/2026-12/2026-12-22-apex-r219-materials-and-financials-cell-preregistration.md"
# The two books' configurations as registered; tests/test_excluded_sectors_2026_12.py holds them to the files' values.
CONFIGS = {"demo": {"thr": 0.60, "tp": 0.06, "sl": 0.07, "pl": [0.04, 0.01], "tdays": 25},
           "live": {"thr": 0.65, "tp": 0.06, "sl": 0.06, "pl": [0.04, 0.01], "tdays": 25}}
DECIDES = "demo"
WAIT_DAYS = {"loss": 1, "win": 7}      # calendar days after an exit, both books
VIX_MAX = 30.0
COMMODITY = ("NEM", "FCX")
# cell -> (the sector opened, names left out of it)
CELLS = {"Materials": ("Materials", ()), "Materials ex NEM FCX": ("Materials", COMMODITY),
         "Financials": ("Financials", ()), "Utilities": ("Utilities", ()), "ConsumerStaples": ("ConsumerStaples", ())}
SWEEP = [0.55, 0.60, 0.65, 0.70, 0.75, 0.80]
NEUTRAL_PF = 1.0
MIN_ENTRIES = 30
MEANINGFUL = 0.01                      # +1 % a trade: the width reading's upper mark
BOOT_N, SEED = 1000, 20261222
# demo's book on the engine's keywords. Its position size (0.20) is not modelled: the engine caps at 0.15.
DEMO_SHAPE = {"l3_score_threshold_min": 0.60, "stop_loss_pct": 0.07, "l2_risk_max_positions_count": 10,
              "l2_risk_sector_cap_max": 0.40, "l2_risk_etf_penalty": None}

_SHARED: dict = {}


@contextmanager
def only_open(*sectors: str, all_open: bool = False):
    """config.EXCLUDED_SECTORS without `sectors` (or empty), in place, restored on the way out."""
    from backend.config import EXCLUDED_SECTORS as X
    saved = dict(X)
    unknown = [s for s in sectors if s not in saved]
    if unknown:
        raise ValueError(f"not excluded today, nothing to open: {unknown}")
    try:
        kept = {} if all_open else {s: why for s, why in saved.items() if s not in sectors}
        X.clear()
        X.update(kept)
        yield
    finally:
        X.clear()
        X.update(saved)


def _map(fn, jobs: list, workers: int):
    """fn over the jobs, each result as it is ready: forked workers, or in this process with one."""
    if workers <= 1:
        yield from map(fn, jobs)
        return
    with mp.get_context("fork").Pool(workers) as pool:
        yield from pool.imap_unordered(fn, jobs)


def without(pre: dict, names: tuple[str, ...]) -> dict:
    """The precompute with `names` out of the universe (their caches stay, nothing reads them)."""
    return {**pre, "ticker_sector": {t: s for t, s in pre["ticker_sector"].items() if t not in names}}


# ── one window's rows ─────────────────────────────────────────────────────────

def _timeline_job(cell: str | None) -> tuple[str | None, dict]:
    """Per day: the bucket and which sectors have an allocation, with that cell's sector open (None: today's list)."""
    from backend.backtest.engine_fast import build_regime_timeline
    pre = _SHARED["pre"]
    sector, out = CELLS[cell] if cell else (None, ())
    with only_open(*([sector] if sector else [])):
        tl = build_regime_timeline(without(pre, out))
    return cell, tl


@contextmanager
def polled_peak():
    """The simulator's peak model as live polls it, for this block only: ladder_2026_10 holds it as a module value, and a
    run in this process that left it changed reddened CI 537 (test_ladder_2026_10 read the wrong model)."""
    from backend.backtest import ladder_2026_10 as ld
    old, ld.PEAK = ld.PEAK, ld.PEAK_MODELS["polled"]
    try:
        yield ld
    finally:
        ld.PEAK = old


def _outcome_job(chunk: list[tuple[int, int]]) -> list[tuple[int, int, str, float, str, int]]:
    P, pre = _SHARED["P"], _SHARED["pre"]
    out = []
    with polled_peak() as ld:
        for i, j in chunk:
            for name, c in CONFIGS.items():
                r = ld._simulate(P, pre, i, j, {k: c[k] for k in ("tp", "sl", "pl", "tdays")})
                out.append((i, j, name, float(r["pnl"]), r["reason"], int(r["exit_idx"])))
    return out


def session_rows(pre: dict, P: dict, timelines: dict, outcomes: dict, excluded: list[str]) -> pd.DataFrame:
    """One row per (cell, session, name) that has a signal. Active sectors are read on today's list (cell 'active')."""
    from backend.backtest.engine_fast import _regime_score
    from backend.gate.l1_eligibility import market_trend_from_closes
    days, tickers, vix = P["days"], P["tickers"], pre["vix_cache"]
    spy = pre["raw_data"]["SPY"]["Close"].dropna()
    spy_ok = []
    for d in pre["trading_days"]:
        t = market_trend_from_closes(spy, d)
        spy_ok.append(t is not None and t["close"] >= t["sma"])
    views = [("active", None, ())] + [(c, s, out) for c, (s, out) in CELLS.items()]
    rows = []
    for cell, sector, out in views:
        tl = timelines[None if cell == "active" else cell]["days"]
        for j, t in enumerate(tickers):
            s = P["sector"][t]
            if (cell == "active" and s in excluded) or (sector and s != sector) or t in out:
                continue
            for i, ds in enumerate(days):
                sig = pre["signal_cache"].get((t, ds))
                if sig is None or i == len(days) - 1 or (i, j) not in outcomes:
                    continue
                day = tl[ds]
                row = {"cell": cell, "date": ds, "ticker": t, "sector": s,
                       "score": _regime_score(sig["components"], day["bucket"]),
                       "allocated": day["allocation"].get(s, 0.0) > 0,
                       "market_ok": bool(spy_ok[i]) and vix.get(ds, 0.0) < VIX_MAX}
                for name, (pnl, reason, k) in outcomes[(i, j)].items():
                    row.update({f"pnl_{name}": pnl, f"reason_{name}": reason, f"exit_{name}": days[k]})
                rows.append(row)
    return pd.DataFrame(rows)


# ── reading ───────────────────────────────────────────────────────────────────

def trades(df: pd.DataFrame, cfg: str, thr: float | None = None, regime: bool = True) -> pd.DataFrame:
    """The entries a book would hold one at a time per name: conditions, score at the threshold, the wait after an exit."""
    thr = CONFIGS[cfg]["thr"] if thr is None else thr
    ok = df[(df["score"] >= thr) & df["market_ok"] & (df["allocated"] | (not regime))]
    keep = []
    for _, g in ok.sort_values("date").groupby("ticker"):
        free = date.min
        for r in g.itertuples():
            if date.fromisoformat(r.date) < free:
                continue
            keep.append(r.Index)
            won = getattr(r, f"pnl_{cfg}") > 0
            free = date.fromisoformat(getattr(r, f"exit_{cfg}")) + timedelta(days=WAIT_DAYS["win" if won else "loss"])
    t = ok.loc[sorted(keep)]
    return t[t[f"reason_{cfg}"] != "END"]          # still open at the window's end: no outcome


def profit_factor(x: np.ndarray) -> float | None:
    """Gains over losses; infinite with gains and no loss, None when nothing moved."""
    gain, loss = float(x[x > 0].sum()), float(-x[x <= 0].sum())
    return gain / loss if loss > 0 else (float("inf") if gain > 0 else None)


def _month_draws(months: np.ndarray, n: int = BOOT_N) -> tuple[np.ndarray, np.ndarray]:
    codes = np.unique(months, return_inverse=True)[1]
    k = int(codes.max()) + 1
    rng = np.random.default_rng(SEED)
    return codes, np.stack([np.bincount(rng.integers(0, k, k), minlength=k) for _ in range(n)])


def stats(x: np.ndarray, dates) -> dict:
    """n, mean, profit factor and win rate, with the month bootstrap's intervals and the two readings."""
    x = np.asarray(x, float)
    if len(x) < 2:
        return {"n": len(x)}
    codes, W = _month_draws(np.array([d[:7] for d in dates]))
    w = W[:, codes]
    n = w.sum(axis=1)
    ok = n > 0
    mean = (w @ x)[ok] / n[ok]
    gain, loss = w @ np.where(x > 0, x, 0.0), w @ np.where(x <= 0, -x, 0.0)
    pf = gain[loss > 0] / loss[loss > 0]
    lo, hi = np.percentile(mean, [2.5, 97.5])
    low1 = float(np.percentile(mean, 5))
    return {"n": len(x), "months": int(codes.max()) + 1, "mean": float(x.mean()), "ci95": [float(lo), float(hi)],
            "lower95_one_sided": low1, "profit_factor": profit_factor(x),
            "pf_ci95": [float(a) for a in np.percentile(pf, [2.5, 97.5])] if len(pf) else None,
            "win_rate": float((x > 0).mean()), "evidence": low1 > 0, "too_wide": bool(lo < 0 and hi > MEANINGFUL)}


def score_adds(df: pd.DataFrame, cfg: str) -> dict:
    """Mean outcome of sessions with the score at the threshold less the sessions under it, in the same names and
    conditions (every session, overlapping in both groups), with the month bootstrap's interval."""
    d = df[df["market_ok"] & df["allocated"] & (df[f"reason_{cfg}"] != "END")]
    hit = (d["score"] >= CONFIGS[cfg]["thr"]).to_numpy()
    x = d[f"pnl_{cfg}"].to_numpy(float)
    if hit.sum() < 2 or (~hit).sum() < 2:
        return {"n_at": int(hit.sum()), "n_under": int((~hit).sum())}
    codes, W = _month_draws(np.array([s[:7] for s in d["date"]]))
    w = W[:, codes]
    a, b = w @ hit, w @ ~hit
    ok = (a > 0) & (b > 0)
    diff = (w @ (x * hit))[ok] / a[ok] - (w @ (x * ~hit))[ok] / b[ok]
    return {"n_at": int(hit.sum()), "n_under": int((~hit).sum()), "mean_at": float(x[hit].mean()),
            "mean_under": float(x[~hit].mean()), "adds": float(x[hit].mean() - x[~hit].mean()),
            "ci95": [float(v) for v in np.percentile(diff, [2.5, 97.5])]}


def verdict(is_: dict, oos: dict, is_free: dict, oos_free: dict) -> dict:
    """The decision table's row for one basket. Under MIN_ENTRIES in IS the read without the regime condition decides."""
    thin = is_["n"] < MIN_ENTRIES
    a, b = (is_free, oos_free) if thin else (is_, oos)
    pf = a.get("profit_factor")
    above = pf is not None and pf > NEUTRAL_PF
    veto = bool(b.get("pf_ci95") and b["pf_ci95"][1] < NEUTRAL_PF)
    return {"read_on": "without the regime condition" if thin else "with the regime condition",
            "IS_profit_factor": pf, "above_neutral": above, "OOS_veto": veto, "opens": above and not veto}


def read(frames: dict[str, pd.DataFrame]) -> dict:
    out: dict = {"prereg": PREREG, "decides": DECIDES, "cells": {}, "sectors": {}}

    def one(df: pd.DataFrame, cfg: str, **kw) -> dict:
        t = trades(df, cfg, **kw)
        return stats(t[f"pnl_{cfg}"].to_numpy(float), t["date"].tolist())

    for cell in CELLS:
        c: dict = {}
        for cfg in CONFIGS:
            c[cfg] = {w: {"with_regime": one(f[f["cell"] == cell], cfg),
                          "without_regime": one(f[f["cell"] == cell], cfg, regime=False)} for w, f in frames.items()}
        c["sweep"] = {w: {str(t): {k: one(f[f["cell"] == cell], DECIDES, thr=t).get(k) for k in ("n", "profit_factor")}
                          for t in SWEEP} for w, f in frames.items()}
        c["by_ticker"] = {w: {t: one(g, DECIDES) for t, g in f[f["cell"] == cell].groupby("ticker")} for w, f in frames.items()}
        out["cells"][cell] = c
    pair = {w: one(f[(f["cell"] == "Materials") & f["ticker"].isin(COMMODITY)], DECIDES) for w, f in frames.items()}
    out["NEM_FCX_alone"] = pair
    for w, f in frames.items():
        full = f[(f["cell"] == "active") | f["cell"].isin([c for c, (s, o) in CELLS.items() if not o])]
        out["sectors"][w] = {s: {"trades": one(g, DECIDES), "score": score_adds(g, DECIDES)} for s, g in full.groupby("sector")}
        out["sectors"][w]["ALL ACTIVE"] = {"trades": one(f[f["cell"] == "active"], DECIDES),
                                           "score": score_adds(f[f["cell"] == "active"], DECIDES)}
    if set(frames) == set(WINDOWS):
        out["verdict"] = {c: verdict(*(out["cells"][c][DECIDES][w][k] for k in ("with_regime", "without_regime") for w in ("IS", "OOS")))
                          for c in CELLS}
        five, three = out["verdict"]["Materials"], out["verdict"]["Materials ex NEM FCX"]
        p = pair["IS"].get("profit_factor")
        drop = three["above_neutral"] and p is not None and p < NEUTRAL_PF
        pick = "Materials ex NEM FCX" if drop else "Materials"
        out["decision"] = {"demo_opens_materials": bool((three if drop else five)["opens"]), "basket": pick}
    return out


# ── the whole book ────────────────────────────────────────────────────────────

BOOK_CELLS = (None, "Materials", "Materials ex NEM FCX", "Financials")


def _book_job(job: tuple) -> dict:
    from backend.backtest import profit_metrics as pm
    from backend.backtest.engine_fast import run
    cell, shape, start = job
    pre, sector, out = _SHARED["pre"], *(CELLS[cell] if cell else (None, ()))
    days = pre["trading_days"][start:]
    kw = {**_SHARED["incumbent"], "regime_layer": True, **(DEMO_SHAPE if shape == "demo" else {})}
    with only_open(*([sector] if sector else [])):
        res = run(days[0].isoformat(), days[-1].isoformat(), initial_balance=10_000.0,
                  precomputed={**without(pre, out), "regime_timeline": _SHARED["timelines"][cell]}, **kw)
    r = pm.daily_returns(res["equity_curve"])
    closed = [t for t in res["trade_log"] if t.get("pnl") is not None]
    own = [t for t in closed if t["sector"] == sector]
    return {"cell": cell or "closed", "shape": shape, "start": start, "calmar": pm.calmar(r), "cagr": pm.cagr(r),
            "max_drawdown": pm.max_drawdown(r), **pm.capital_days(res["trade_log"], res["equity_curve"]),
            "trades": len(closed), "own_trades": len(own), "own_pnl_usd": float(sum(t["pnl"] for t in own))}


def read_book(rows: list[dict]) -> dict:
    """Per shape and cell: the paired difference over the starts against the closed book, beside the closed book's own
    noise floor 2*sqrt(2)*sd (the battery's readable single-run difference)."""
    df = pd.DataFrame(rows)
    out: dict = {}
    for shape, g in df.groupby("shape"):
        base = g[g["cell"] == "closed"].set_index("start")
        out[shape] = {"closed": {k: float(base[k].mean()) for k in ("calmar", "max_drawdown", "profit_per_capital_day_252", "trades")},
                      "floor_calmar": float(2 * np.sqrt(2) * base["calmar"].std(ddof=1))}
        for cell, a in g[g["cell"] != "closed"].groupby("cell"):
            a = a.set_index("start")
            d = a["calmar"] - base["calmar"]
            out[shape][cell] = {"calmar_diff": float(d.mean()), "ahead_in": int((d > 0).sum()), "n": len(d),
                                "max_drawdown": float(a["max_drawdown"].mean()),
                                "profit_per_capital_day_252_diff": float((a["profit_per_capital_day_252"] - base["profit_per_capital_day_252"]).mean()),
                                "own_trades": float(a["own_trades"].mean()), "own_pnl_usd": float(a["own_pnl_usd"].mean())}
    return out


# ── run ───────────────────────────────────────────────────────────────────────

def _prepare(w: str, outdir: Path, workers: int, log, cells) -> tuple[dict, list[str]]:
    """The window's precompute with every sector open, and the regime timeline per cell (None: today's list)."""
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest.engine_fast import precompute
    from backend.config import EXCLUDED_SECTORS
    excluded = sorted(EXCLUDED_SECTORS)
    coverage.CENSUS_DIR = outdir / "coverage"
    with only_open(all_open=True):
        pre = precompute(*WINDOWS[w])
    log(f"{w}: precompute, {len(pre['trading_days'])} sessions, {len(pre['signal_cache'])} signals")
    _SHARED = {"pre": pre}
    _SHARED["timelines"] = dict(_map(_timeline_job, list(cells), workers))
    log(f"{w}: {len(_SHARED['timelines'])} regime timelines")
    return pre, excluded


def run_window(w: str, outdir: Path, workers: int, log) -> None:
    from backend.backtest import ladder_2026_10 as ld
    pre, excluded = _prepare(w, outdir, workers, log, [None, *CELLS])
    with only_open(all_open=True):
        P = _SHARED["P"] = ld.panels(pre)
    jobs = [(i, j) for j, t in enumerate(P["tickers"]) for i, ds in enumerate(P["days"][:-1])
            if (t, ds) in pre["signal_cache"] and np.isfinite(P["close"].iat[i, j])]
    chunks = [jobs[k:k + 2000] for k in range(0, len(jobs), 2000)]
    outcomes: dict = {}
    for part in _map(_outcome_job, chunks, workers):
        for i, j, name, *rest in part:
            outcomes.setdefault((i, j), {})[name] = tuple(rest)
    log(f"{w}: {len(outcomes)} sessions simulated in {len(CONFIGS)} configurations")
    df = session_rows(pre, P, _SHARED["timelines"], outcomes, excluded)
    df.to_csv(outdir / f"sessions_{w}.csv", index=False)
    log(f"{w}: {len(df)} rows saved")


def run_book(w: str, outdir: Path, workers: int, log) -> None:
    from backend.backtest.profit_read_2026_10 import incumbent_from_live
    _prepare(w, outdir, workers, log, BOOK_CELLS)
    _SHARED["incumbent"] = incumbent_from_live()
    jobs = [(c, s, k) for k in range(N_STARTS) for s in ("live", "demo") for c in BOOK_CELLS]
    rows: list[dict] = []
    for n, r in enumerate(_map(_book_job, jobs, workers), 1):
        rows.append(r)
        if n % 20 == 0 or n == len(jobs):
            (outdir / f"book_{w}.json").write_text(json.dumps(rows, indent=1))
            log(f"{w}: book {n}/{len(jobs)}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--windows", default="IS,OOS")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--book", action="store_true")
    ap.add_argument("--read", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:6.0f}s] {msg}", flush=True)

    ws = a.windows.split(",")
    if not a.read:
        for w in ws:
            (run_book if a.book else run_window)(w, a.outdir, a.workers, log)
        return 0
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    out = read({w: pd.read_csv(a.outdir / f"sessions_{w}.csv") for w in ws})
    out["read_at_commit"] = commit
    out["book"] = {w: read_book(json.loads(p.read_text())) for w in ws if (p := a.outdir / f"book_{w}.json").exists()}
    (a.outdir / "read.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out.get(k) for k in ("verdict", "decision")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
