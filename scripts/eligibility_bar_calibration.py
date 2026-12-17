#!/usr/bin/env python3
"""Eligibility bar calibration (R201 a, step 1): does a sector's adjusted score carry information on its candidates'
forward excess return, where does that return cross zero, and is the relation a step or a ramp?

    venv/bin/python -u scripts/eligibility_bar_calibration.py OUT_DIR [--rows ROWS.jsonl]

Pre-registered before any read: vault raw/notes/2026-12/2026-12-17-apex-eligibility-bar-calibration-preregistration.md
(ruled 2026-12-17, R201 a, Niclas: "gör a. och vi gör den nu ... detta är viktigt"). Every constant below is that
note's; a change here is a change of the registered test and goes into the note first.

Data: the battery's windows (IS chooses, OOS confirms), engine_fast.precompute and build_regime_timeline with the
incumbent regime constants, today's list. Unit: (sector, session d), the regime read from d-1's EOD. Only sessions with
SPY's last close at or above its 50-close mean (M15's L1 rule). Candidates: the engine's own rule
(_get_candidates_from_cache) without the sector allocation filter. Y_h: candidates' equal-weight return from the open
of d to the close of d+h-1 minus the pool's (every non-excluded name).

Writes OUT_DIR/eligibility_bar_rows.jsonl (one line per unit) and OUT_DIR/eligibility_bar_calibration.json (the
read). --rows re-reads a rows file without the precompute. Reads only: the engine's caches (data/backtest_cache, which
precompute may fill, as every battery run does) and data/live_config.json; no production state.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PREREG = "vault raw/notes/2026-12/2026-12-17-apex-eligibility-bar-calibration-preregistration.md"
WINDOWS = {"IS": ("2019-01-02", "2026-10-16"), "OOS": ("2015-01-02", "2018-12-31")}   # battery_2026_10.WINDOWS
HORIZONS = (1, 5, 10)
PRIMARY_H = 5
BIN_W, BIN_LO, BIN_HI = 0.05, 0.10, 0.80
STEP_GRID = [round(0.20 + 0.01 * k, 2) for k in range(41)]                          # 0.20..0.60
RAMP_GRID = [round(0.10 + 0.02 * k, 2) for k in range(31)]                          # 0.10..0.70
RAMP_MIN_WIDTH = 0.04
BOOT_N, SEED = 1000, 20261217
BREADTH_GROUPS = ((0, 2), (3, 5), (6, 99))
BREADTH_MIN_SHIFT = 0.05
CURRENT_EXIT, CURRENT_ENTRY = 0.33, 0.37


# ── units ─────────────────────────────────────────────────────────────────────

def timeline_with_scores(pre: dict) -> dict:
    """engine_fast.build_regime_timeline, each day given the scores its allocation was decided on.

    The timeline keeps only the allocation; the scores are captured from RegimeBayes.step's results while it builds
    (result.date -> {sector: (aggregate, posterior, adjusted)}), and day d gets those of its regime_from session.
    Captured here, not stored by the engine: any byte of engine_fast.py enters _signal_code_hash and so the
    optimizer's objective hash, which would invalidate NOISE_FLOOR (found 2026-12-17, CI 500)."""
    from backend.backtest.engine_fast import build_regime_timeline
    from backend.regime.regime_bayes import RegimeBayes
    seen: dict[str, dict] = {}
    real = RegimeBayes.step

    def step(self, *a, **k):
        out = real(self, *a, **k)
        res = out[0]
        seen[res.date] = {e.sector: (e.aggregate_score, e.posterior, e.adjusted_score) for e in res.leaderboard}
        return out

    RegimeBayes.step = step
    try:
        tl = build_regime_timeline(pre)
    finally:
        RegimeBayes.step = real
    for day in tl["days"].values():
        day["scores"] = seen.get(day["regime_from"], {}) if day.get("regime_from") else {}
    return tl



def spy_above(closes, d: date) -> bool | None:
    """M15's L1 market rule on d: SPY's last close before d at or above the mean of the 50 closes ending at it."""
    from backend.gate.l1_eligibility import market_trend_from_closes
    v = market_trend_from_closes(closes, d)
    return None if v is None else v["close"] >= v["sma"]


def unit_rows(pre: dict, tl: dict, thr_min: float, floors: dict, excluded) -> tuple[list[dict], dict]:
    """One row per (sector, session) with x, dx, breadth and Y_h on candidates (cand) and on all names (all)."""
    import pandas as pd
    from backend.backtest.engine_fast import _regime_score
    days, raw, cache = pre["trading_days"], pre["raw_data"], pre["signal_cache"]
    ts = {t: s for t, s in pre["ticker_sector"].items() if s not in excluded}
    tickers = sorted(ts)
    stamps = [pd.Timestamp(d) for d in days]
    def field(name):
        cols = [raw[t][name].reindex(stamps).to_numpy(dtype=float) if t in raw.columns.get_level_values(0)
                else np.full(len(stamps), np.nan) for t in tickers]
        return np.column_stack(cols) if cols else np.zeros((len(stamps), 0))
    O, C = field("Open"), field("Close")
    col = {t: k for k, t in enumerate(tickers)}
    spy = raw["SPY"]["Close"].dropna()
    counts = {"sessions": len(days), "spy_below": 0, "spy_unreadable": 0, "no_scores": 0, "no_candidates": 0}
    rows: list[dict] = []
    prev_scores: dict | None = None
    for i, d in enumerate(days):
        ds = d.isoformat()
        day = tl["days"].get(ds) or {}
        scores = day.get("scores") or {}
        this_prev, prev_scores = prev_scores, scores or None
        if not scores:
            counts["no_scores"] += 1
            continue
        ok = spy_above(spy, d)
        if ok is None:
            counts["spy_unreadable"] += 1
            continue
        if not ok:
            counts["spy_below"] += 1
            continue
        rets, pool = {}, {}
        for h in HORIZONS:
            if i + h - 1 < len(days):
                r = C[i + h - 1] / O[i] - 1.0
                rets[h] = r
                pool[h] = float(np.nanmean(r)) if np.isfinite(r).any() else None
        breadth = sum(1 for a in day["allocation"].values() if a > 0)
        for s, (agg, post, adj) in sorted(scores.items()):
            if s in excluded:
                continue
            names = [t for t in tickers if ts[t] == s]
            bar = max(thr_min, floors.get(s, 0.0))
            cands = []
            for t in names:
                sig = cache.get((t, ds))
                if sig is not None and _regime_score(sig["components"], day["bucket"]) >= bar:
                    cands.append(t)
            if not cands:
                counts["no_candidates"] += 1
                continue
            row = {"date": ds, "sector": s, "x": float(adj), "agg": float(agg), "post": float(post),
                   "dx": (float(adj) - float(this_prev[s][2])) if this_prev and s in this_prev else None,
                   "breadth": breadth, "n_cand": len(cands), "n_all": len(names)}
            for h in HORIZONS:
                for key, group in (("cand", cands), ("all", names)):
                    v = None
                    if h in rets and pool[h] is not None:
                        g = rets[h][[col[t] for t in group]]
                        if np.isfinite(g).any():
                            v = float(np.nanmean(g)) - pool[h]
                    row[f"y{h}_{key}"] = v
            rows.append(row)
    return rows, counts


# ── statistics ────────────────────────────────────────────────────────────────

def _arrays(rows: list[dict], key: str):
    r = [w for w in rows if w.get(key) is not None]
    x = np.array([w["x"] for w in r])
    y = np.array([w[key] for w in r])
    sess = np.unique([w["date"] for w in r], return_inverse=True)[1] if r else np.array([], dtype=int)
    years = np.array([int(w["date"][:4]) for w in r])
    return r, x, y, sess, years


def boot_weights(sess: np.ndarray, n: int = BOOT_N, seed: int = SEED) -> np.ndarray:
    """Row weights for n session-clustered resamples: each row weighs as often as its session was drawn."""
    rng = np.random.default_rng(seed)
    k = int(sess.max()) + 1 if sess.size else 0
    draws = rng.integers(0, k, size=(n, k)) if k else np.zeros((n, 0), dtype=int)
    counts = np.stack([np.bincount(dr, minlength=k) for dr in draws]) if k else np.zeros((n, 0))
    return counts[:, sess] if k else np.zeros((n, 0))


def wmean(y: np.ndarray, w: np.ndarray) -> float:
    s = w.sum()
    return float((w * y).sum() / s) if s > 0 else float("nan")


def ci(vals) -> list[float]:
    v = np.asarray([a for a in vals if np.isfinite(a)])
    return [round(float(np.percentile(v, 2.5)), 6), round(float(np.percentile(v, 97.5)), 6)] if v.size else [None, None]


def curve(x, y, W) -> list[dict]:
    edges = [-np.inf] + [round(BIN_LO + BIN_W * k, 2) for k in range(int(round((BIN_HI - BIN_LO) / BIN_W)) + 1)] + [np.inf]
    out = []
    for lo, hi in zip(edges, edges[1:]):
        m = (x >= lo) & (x < hi)
        if not m.any():
            continue
        out.append({"lo": None if lo == -np.inf else lo, "hi": None if hi == np.inf else hi, "n": int(m.sum()),
                    "mean": round(float(y[m].mean()), 6), "ci": ci([wmean(y[m], w[m]) for w in W])})
    return out


def _ols(f, y):
    v = f.var()
    if v <= 0:
        return None
    b = float(((f - f.mean()) * (y - y.mean())).mean() / v)
    a = float(y.mean() - b * f.mean())
    return a, b, float(((y - a - b * f) ** 2).sum())


def ramp_f(x, L, U):
    return np.clip((x - L) / (U - L), 0.0, 1.0)


def fit_step(x, y) -> dict | None:
    best = None
    for c in STEP_GRID:
        r = _ols((x >= c).astype(float), y)
        if r and (best is None or r[2] < best["sse"]):
            best = {"shape": "step", "c": c, "a": r[0], "b": r[1], "sse": r[2]}
    return best


def fit_ramp(x, y) -> dict | None:
    best = None
    for L in RAMP_GRID:
        for U in RAMP_GRID:
            if U - L < RAMP_MIN_WIDTH - 1e-9:
                continue
            r = _ols(ramp_f(x, L, U), y)
            if r and (best is None or r[2] < best["sse"]):
                best = {"shape": "ramp", "L": L, "U": U, "a": r[0], "b": r[1], "sse": r[2]}
    return best


def predict(m: dict, x):
    f = (x >= m["c"]).astype(float) if m["shape"] == "step" else ramp_f(x, m["L"], m["U"])
    return m["a"] + m["b"] * f


def cv_mse(x, y, years, fit) -> float | None:
    """Calendar-year-blocked: each year held out once, the shape refitted on the rest; pooled held-out MSE."""
    sse, n = 0.0, 0
    for yr in np.unique(years):
        tr, te = years != yr, years == yr
        m = fit(x[tr], y[tr])
        if m is None:
            return None
        sse += float(((y[te] - predict(m, x[te])) ** 2).sum())
        n += int(te.sum())
    return sse / n if n else None


def crossing(m: dict) -> dict:
    """Where the fitted Y crosses 0, and whether higher scores are the better side."""
    a, b = m["a"], m["b"]
    rising = b > 0
    if m["shape"] == "step":
        cross = m["c"] if (a < 0 < a + b) or (a > 0 > a + b) else None
        return {"bar": cross, "rising": rising, "below": a, "above": a + b}
    if b == 0:
        return {"bar": None, "rising": False}
    f = -a / b
    bar = round(m["L"] + f * (m["U"] - m["L"]), 4) if 0 <= f <= 1 else None
    return {"bar": bar, "rising": rising, "full_weight_at": m["U"], "at_L": a, "at_U": a + b}


def spearman(a, b) -> float:
    ra, rb = a.argsort().argsort().astype(float), b.argsort().argsort().astype(float)
    if ra.std() == 0 or rb.std() == 0:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])


def wspearman_boot(fit_vals, y, sess, n=BOOT_N, seed=SEED) -> list:
    rng = np.random.default_rng(seed)
    k = int(sess.max()) + 1
    by = [np.flatnonzero(sess == s) for s in range(k)]
    out = []
    for _ in range(n):
        idx = np.concatenate([by[s] for s in rng.integers(0, k, size=k)])
        out.append(spearman(fit_vals[idx], y[idx]))
    return out


def diff_boot(y, mask_a, mask_b, W) -> tuple[float, list]:
    point = float(y[mask_a].mean() - y[mask_b].mean()) if mask_a.any() and mask_b.any() else float("nan")
    return point, ci([wmean(y[mask_a], w[mask_a]) - wmean(y[mask_b], w[mask_b]) for w in W])


def excludes_zero(iv) -> bool:
    return iv[0] is not None and (iv[0] > 0 or iv[1] < 0)


# ── the read ──────────────────────────────────────────────────────────────────

def read(rows_by_w: dict[str, list[dict]]) -> dict:
    key = f"y{PRIMARY_H}_cand"
    out: dict = {"prereg": PREREG, "primary": key, "windows": {}}
    data = {}
    for w, rows in rows_by_w.items():
        r, x, y, sess, years = _arrays(rows, key)
        W = boot_weights(sess)
        data[w] = (r, x, y, sess, years, W)
        out["windows"][w] = {
            "units": len(r), "sessions": int(sess.max()) + 1 if sess.size else 0,
            "curve": curve(x, y, W),
            "current_rule": {name: {"n": int(m.sum()), "mean": round(float(y[m].mean()), 6) if m.any() else None,
                                    "ci": ci([wmean(y[m], wt[m]) for wt in W]) if m.any() else [None, None]}
                             for name, m in (("below_0.33", x < CURRENT_EXIT),
                                             ("band_0.33_0.37", (x >= CURRENT_EXIT) & (x < CURRENT_ENTRY)),
                                             ("at_or_above_0.37", x >= CURRENT_ENTRY))},
            "secondary_curves": {k2: curve(*_arrays(rows, k2)[1:3], boot_weights(_arrays(rows, k2)[3]))
                                 for k2 in (f"y{h}_{g}" for h in HORIZONS for g in ("cand", "all")) if k2 != key},
        }
    r, x, y, sess, years, W = data["IS"]
    step, ramp = fit_step(x, y), fit_ramp(x, y)
    cv = {"step": cv_mse(x, y, years, fit_step), "ramp": cv_mse(x, y, years, fit_ramp)}
    chosen = step if (cv["step"] is not None and cv["ramp"] is not None and cv["step"] < cv["ramp"]) else ramp
    cr = crossing(chosen)
    out["IS_fit"] = {"step": step, "ramp": ramp, "cv_mse": cv, "chosen": chosen["shape"], "model": chosen,
                     "crossing": cr}
    # OOS confirmation, IS parameters unchanged
    ro, xo, yo, so, yro, Wo = data["OOS"]
    conf: dict = {"bar": cr["bar"]}
    if cr["bar"] is None or not cr["rising"]:
        conf.update({"confirmed": False, "why": "no rising zero crossing in IS: no bar to confirm"})
    else:
        fo = predict(chosen, xo)
        rho = spearman(fo, yo)
        rho_ci = ci(wspearman_boot(fo, yo, so))
        d_pt, d_ci = diff_boot(yo, xo >= cr["bar"], xo < cr["bar"], Wo)
        conf.update({"spearman": round(rho, 6), "spearman_ci": rho_ci, "above_minus_below": round(d_pt, 6),
                     "above_minus_below_ci": d_ci,
                     "confirmed": bool(rho > 0 and excludes_zero(rho_ci) and rho_ci[0] > 0
                                       and d_pt > 0 and excludes_zero(d_ci) and d_ci[0] > 0)})
    out["OOS_confirmation"] = conf
    # Direction among units at or above the IS bar (or the current entry when IS gives no bar)
    ref = cr["bar"] if cr["bar"] is not None else CURRENT_ENTRY
    dirn = {"reference_bar": ref}
    for w in ("IS", "OOS"):
        rr, xx, yy, ss, _, WW = data[w]
        dx = np.array([np.nan if q["dx"] is None else q["dx"] for q in rr])
        top = xx >= ref
        pt, iv = diff_boot(yy, top & (dx < 0), top & (dx >= 0), WW)
        dirn[w] = {"falling_minus_rising": round(pt, 6), "ci": iv,
                   "n_falling": int((top & (dx < 0)).sum()), "n_rising": int((top & (dx >= 0)).sum())}
    dirn["proposed"] = bool(dirn["IS"]["falling_minus_rising"] < 0 and excludes_zero(dirn["IS"]["ci"])
                            and dirn["OOS"]["falling_minus_rising"] < 0 and excludes_zero(dirn["OOS"]["ci"]))
    out["direction"] = dirn
    # Breadth: the chosen shape refitted per group
    fit = fit_step if chosen["shape"] == "step" else fit_ramp
    br = {}
    for w in ("IS", "OOS"):
        rr, xx, yy = data[w][0], data[w][1], data[w][2]
        b = np.array([q["breadth"] for q in rr])
        br[w] = {}
        for lo, hi in BREADTH_GROUPS:
            m = (b >= lo) & (b <= hi)
            mod = fit(xx[m], yy[m]) if m.sum() > 10 else None
            br[w][f"{lo}-{hi}"] = {"n": int(m.sum()), "crossing": crossing(mod)["bar"] if mod else None}
    lo_g, hi_g = f"{BREADTH_GROUPS[0][0]}-{BREADTH_GROUPS[0][1]}", f"{BREADTH_GROUPS[-1][0]}-{BREADTH_GROUPS[-1][1]}"
    ci_lo, ci_hi = br["IS"][lo_g]["crossing"], br["IS"][hi_g]["crossing"]
    co_lo, co_hi = br["OOS"][lo_g]["crossing"], br["OOS"][hi_g]["crossing"]
    br["proposed"] = bool(None not in (ci_lo, ci_hi, co_lo, co_hi) and abs(ci_lo - ci_hi) >= BREADTH_MIN_SHIFT
                          and np.sign(ci_lo - ci_hi) == np.sign(co_lo - co_hi))
    out["breadth"] = br
    return out


# ── run ───────────────────────────────────────────────────────────────────────

def _git(*a) -> str:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def build_rows(window: str, config_path: Path = ROOT / "data/live_config.json") -> tuple[list[dict], dict]:
    from backend.backtest.engine_fast import precompute
    from backend.config import EXCLUDED_SECTORS, SECTOR_THRESHOLD_FLOORS
    a, b = WINDOWS[window]
    t0 = time.time()
    pre = precompute(a, b)
    tl = timeline_with_scores(pre)
    thr = float(json.loads(Path(config_path).read_text())["l3_score_threshold_min"])
    rows, counts = unit_rows(pre, tl, thr, SECTOR_THRESHOLD_FLOORS, EXCLUDED_SECTORS)
    counts.update({"window": [a, b], "l3_score_threshold_min": thr, "seconds": round(time.time() - t0)})
    print(f"[{window}] {len(rows)} units, {counts}", flush=True)
    for r in rows:
        r["window"] = window
    return rows, counts


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--rows", help="re-read a rows file instead of building it")
    args = ap.parse_args(argv)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = {"commit": _git("rev-parse", "--short", "HEAD"), "dirty": bool(_git("status", "--porcelain", "--",
            "scripts/eligibility_bar_calibration.py", "backend/")), "run_at": time.strftime("%Y-%m-%d %H:%M:%S %Z")}
    if args.rows:
        rows = [json.loads(l) for l in Path(args.rows).read_text().splitlines() if l.strip()]
        meta["rows_from"] = args.rows
    else:
        rows, meta["counts"] = [], {}
        for w in ("IS", "OOS"):
            r, c = build_rows(w)
            rows += r
            meta["counts"][w] = c
        with (out / "eligibility_bar_rows.jsonl").open("w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
    by_w = {w: [r for r in rows if r["window"] == w] for w in ("IS", "OOS")}
    res = {"meta": meta, **read(by_w)}
    (out / "eligibility_bar_calibration.json").write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({"IS_fit": {k: res["IS_fit"][k] for k in ("chosen", "cv_mse", "crossing")},
                      "OOS": res["OOS_confirmation"], "direction_proposed": res["direction"]["proposed"],
                      "breadth_proposed": res["breadth"]["proposed"]}, indent=1, default=float), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
