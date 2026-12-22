"""The same trades over 26 years (Niclas 2026-12-22: "testa tidigare fönster än bara 2015-2018", "jag kan tänka mig fler
testfönster här med för att se hur vi ska modifiera regimen", "Vilka fler sektorer eller sub-grupper har potential?").

    venv/bin/python -u -m backend.backtest.wider_history_2026_12 OUTDIR --rows [--windows OLD1,...] [--workers 3]
    venv/bin/python -u -m backend.backtest.wider_history_2026_12 OUTDIR --peaks             # the lock under three peak models
    venv/bin/python -u -m backend.backtest.wider_history_2026_12 OUTDIR --book              # its whole book, for the drawdown
    venv/bin/python -u -m backend.backtest.wider_history_2026_12 OUTDIR --groups GICS_DIR [--workers 3]
    venv/bin/python -m backend.backtest.wider_history_2026_12 OUTDIR --read
    venv/bin/python -m backend.backtest.wider_history_2026_12 OUTDIR --control      # synthetic arms, before the seal

Pre-registered before any run: vault raw/notes/2026-12/2026-12-22-apex-test-power-and-wider-history-preregistration.md.
Every constant below is that note's; a change here is a change of the registered test and goes into the note first.

One row per session and name: demo's exits on that session's close, SPY over the same hold, and each entry condition as it
stood. The questions are read from the rows, each at the level of the single trade (the ladder: a question is asked at the
lowest level that can answer it):
  A  exits:    the same entries under another exit, the difference per trade
  B  filters:  what a condition lets through less what it stops
  C  sectors:  each sector's trades less SPY over the same days, and whether a window's order holds in the next
  D  groups:   the same for GICS sub-industries in today's S&P 500 and 400
No file of the running system is written: caches for the new windows go to OUTDIR.
"""
from __future__ import annotations

import argparse
import json
import pickle
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest.battery_2026_10 import WINDOWS
from backend.backtest.excluded_sectors_2026_12 import _map, only_open, polled_peak

PREREG = "vault raw/notes/2026-12/2026-12-22-apex-test-power-and-wider-history-preregistration.md"
# The runs' windows: four new ones, and the two the battery holds (their caches are reused).
OLD = {"OLD1": ("2000-07-03", "2003-12-31"), "OLD2": ("2004-01-02", "2007-12-31"),
       "OLD3": ("2008-01-02", "2011-12-30"), "OLD4": ("2012-01-03", "2014-12-31")}
RUNS = {**OLD, "OOS": WINDOWS["OOS"], "IS": WINDOWS["IS"]}
# The reading's windows, cut by the calendar (four years each, the ends as the data allow), not by any result.
READ = {"2000-2003": ("2000", "2003"), "2004-2007": ("2004", "2007"), "2008-2011": ("2008", "2011"), "2012-2014": ("2012", "2014"),
        "2015-2018": ("2015", "2018"), "2019-2022": ("2019", "2022"), "2023-2026": ("2023", "2026")}
NONE = 10.0                                # a leg that never fires (ladder_2026_10.NONE)
BASE = {"tp": 0.06, "sl": 0.08, "pl": [0.04, 0.01], "tdays": 25}         # demo from 2026-12-22 16:26
ARMS = {"stop 5 %": {"sl": 0.05}, "stop 6 %": {"sl": 0.06}, "stop 7 %": {"sl": 0.07}, "stop 10 %": {"sl": 0.10}, "no stop": {"sl": NONE},
        "target 4 %": {"tp": 0.04}, "target 8 %": {"tp": 0.08}, "target 12 %": {"tp": 0.12}, "no target": {"tp": NONE},
        "no lock": {"pl": None}, "lock 4/2 %": {"pl": [0.04, 0.02]}, "lock 6/2 %": {"pl": [0.06, 0.02]},
        "10 days": {"tdays": 10}, "40 days": {"tdays": 40}}
# Arms that hold a falling or open position longer than the base. Today's roster holds names that came back, so the old
# windows favour these: a lead is a direction until a list with the departed names has read it.
FAVOURED = ("stop 10 %", "no stop", "no target", "target 8 %", "target 12 %", "no lock", "lock 4/2 %", "lock 6/2 %", "40 days")
THR = 0.60
VIX_MAX = 30.0
ETF_FLOOR = -1.0
ALPHA = 0.05
SIGN_WINDOWS = 5                           # of the seven: a verdict needs the sign in at least this many
DRAWS, SEED = 4000, 20261222
MIN_N = 30                                 # trades in a window for a sector or group to be ranked there
GROUP_MIN_NAMES = 8                        # names in today's S&P 500 and 400 for a sub-industry to be a group
CHUNK_NAMES = 90
PERMS = 2000
PEAKS = ("close", "polled", "high")        # ladder_2026_10.PEAK_MODELS: when in a day's bar the peak is seen

_SHARED: dict = {}


# ── rows ──────────────────────────────────────────────────────────────────────

@contextmanager
def caches_in(path: Path | None):
    """The engine's price and signal caches in `path` for this block (None: the battery's own)."""
    from backend.backtest import engine_fast as ef
    old = ef._SIGNAL_CACHE_DIR
    if path is not None:
        path.mkdir(parents=True, exist_ok=True)
        ef._SIGNAL_CACHE_DIR = path
    try:
        yield
    finally:
        ef._SIGNAL_CACHE_DIR = old


@contextmanager
def roster(sectors: dict | None):
    """precompute's roster for this block: {name: {"tickers": [...], "etf": ...}}; None leaves the file's."""
    from backend import ticker_config as tc
    old = tc.get_sectors
    if sectors is not None:
        tc.get_sectors = lambda: sectors
    try:
        yield
    finally:
        tc.get_sectors = old


def exits(cfg: dict) -> dict:
    return {**BASE, **cfg}


def _sim_job(job: tuple[str, list[tuple[int, int]]]) -> tuple[str, list[tuple[int, int, float, str, int, int]]]:
    arm, cells = job
    P, pre = _SHARED["P"], _SHARED["pre"]
    cfg = exits(ARMS.get(arm, {}))
    out = []
    with polled_peak() as ld:
        for i, j in cells:
            r = ld._simulate(P, pre, i, j, cfg)
            out.append((i, j, float(r["pnl"]), r["reason"], int(r["exit_idx"]), int(r["hold"])))
    return arm, out


def _simulate(arm: str, cells: list, workers: int) -> dict:
    jobs = [(arm, cells[k:k + 2000]) for k in range(0, len(cells), 2000)]
    return {(i, j): tuple(rest) for _, part in _map(_sim_job, jobs, workers) for i, j, *rest in part}


def condition_rows(pre: dict, P: dict, timeline: dict | None) -> pd.DataFrame:
    """Every session with a signal and a next session: score and the entry conditions as they stood at the close."""
    from backend.backtest.engine_fast import _regime_score
    from backend.gate.l1_eligibility import market_trend_from_closes
    days = P["days"]
    spy = pre["raw_data"]["SPY"]["Close"].dropna()
    trend = []
    for d in pre["trading_days"]:
        t = market_trend_from_closes(spy, d)
        trend.append(t is not None and t["close"] >= t["sma"])
    etf5 = {e: pre["raw_data"][e]["Close"].dropna().pct_change(5).mul(100) for e in set(pre["sector_etf"].values())
            if e in pre["raw_data"].columns.get_level_values(0)}
    etf5 = {e: s.reindex(pd.DatetimeIndex(days), method="ffill").to_numpy() if len(s) else np.full(len(days), np.nan) for e, s in etf5.items()}
    rows = []
    for j, t in enumerate(P["tickers"]):
        s = P["sector"][t]
        e5 = etf5.get(pre["sector_etf"].get(s))
        for i, ds in enumerate(days[:-1]):
            sig = pre["signal_cache"].get((t, ds))
            if sig is None or not np.isfinite(P["close"].iat[i, j]):
                continue
            day = timeline[ds] if timeline else None
            rows.append((i, j, ds, t, s, _regime_score(sig["components"], day["bucket"] if day else "neutral"),
                         bool(day["allocation"].get(s, 0.0) > 0) if day else None, bool(trend[i]), pre["vix_cache"].get(ds, np.nan),
                         bool(pre["rs_cache"].get((t, ds), True)), float(e5[i]) if e5 is not None else np.nan))
    return pd.DataFrame(rows, columns=["i", "j", "date", "ticker", "sector", "score", "allocated", "trend", "vix", "rs", "etf5"])


def with_outcomes(df: pd.DataFrame, P: dict, sims: dict, prefix: str) -> pd.DataFrame:
    """The arm's outcome on each row, and SPY's return from the entry's close to the exit day's close."""
    got = [sims.get(k) for k in zip(df["i"], df["j"])]
    spy = P["spy"].to_numpy(float)
    df[f"pnl_{prefix}"] = [g[0] if g else np.nan for g in got]
    df[f"reason_{prefix}"] = [g[1] if g else None for g in got]
    df[f"exit_{prefix}"] = [P["days"][g[2]] if g else None for g in got]
    df[f"hold_{prefix}"] = [g[3] if g else np.nan for g in got]
    df[f"spy_{prefix}"] = [spy[g[2]] / spy[i] - 1 if g else np.nan for g, i in zip(got, df["i"])]
    return df


def one_at_a_time(df: pd.DataFrame) -> pd.Series:
    """Entries a book would take, one position per name, with the base exits and demo's waits: a mask on df's index."""
    from backend.backtest.excluded_sectors_2026_12 import WAIT_DAYS
    keep = []
    for _, g in df.sort_values("date").groupby("ticker"):
        free = np.datetime64("1900-01-01")
        for idx, d, pnl, ex in zip(g.index, g["date"].to_numpy("datetime64[D]"), g["pnl_base"], g["exit_base"].to_numpy("datetime64[D]")):
            if d < free:
                continue
            keep.append(idx)
            free = ex + np.timedelta64(WAIT_DAYS["win" if pnl > 0 else "loss"], "D")
    return df.index.isin(keep)


def market_ok(df: pd.DataFrame) -> pd.Series:
    return df["trend"] & (df["vix"] < VIX_MAX)


def _timeline(w: str, pre: dict, outdir: Path) -> dict:
    from backend.backtest.engine_fast import build_regime_timeline
    path = outdir / f"timeline_{w}.pkl"
    if not path.exists():
        path.write_bytes(pickle.dumps(build_regime_timeline(pre)))
    return pickle.loads(path.read_bytes())["days"]


def run_rows(w: str, outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.engine_fast import precompute
    coverage.CENSUS_DIR = outdir / "coverage"
    with caches_in(outdir / "cache" if w in OLD else None):
        with only_open(all_open=True):
            pre = precompute(*RUNS[w])
            P = ld.panels(pre)
        log(f"{w}: precompute, {len(pre['trading_days'])} sessions, {len(P['tickers'])} names, {len(pre['signal_cache'])} signals")
        timeline = _timeline(w, pre, outdir)          # today's exclusions, as production's layer runs
    log(f"{w}: regime timeline")
    _SHARED = {"pre": pre, "P": P}
    df = condition_rows(pre, P, timeline)
    df = with_outcomes(df, P, _simulate("base", list(zip(df["i"], df["j"])), workers), "base")
    log(f"{w}: {len(df)} sessions, base exits")
    ok = df[(df["score"] >= THR) & market_ok(df)]
    df["entry"] = False
    df.loc[ok.index[one_at_a_time(ok)], "entry"] = True
    in_regime = ok[ok["allocated"]]
    df["entry_regime"] = False
    df.loc[in_regime.index[one_at_a_time(in_regime)], "entry_regime"] = True
    ent = df[df["entry"] | df["entry_regime"]]
    cells = list(zip(ent["i"], ent["j"]))
    for arm in ARMS:
        df = with_outcomes(df, P, _simulate(arm, cells, workers), arm)
    log(f"{w}: {len(cells)} entries under {len(ARMS)} other exits")
    df.drop(columns=["i", "j"]).to_parquet(outdir / f"rows_{w}.parquet", index=False)
    log(f"{w}: rows saved")


def run_peaks(w: str, outdir: Path, workers: int, log) -> None:
    """The base and the arm without a lock on the stored entries under the simulator's three peak models. Added after the
    read of 2026-12-22 (the note's amendment): on daily bars the lock's outcome rests on when in the day the peak came, and
    the profit-lock card of 2026-11-05 counts a verdict only when all three models agree."""
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.engine_fast import precompute
    coverage.CENSUS_DIR = outdir / "coverage"
    with caches_in(outdir / "cache" if w in OLD else None), only_open(all_open=True):
        pre = precompute(*RUNS[w])
        P = ld.panels(pre)
    _SHARED = {"pre": pre, "P": P}
    df = pd.read_parquet(outdir / f"rows_{w}.parquet", columns=["date", "ticker", "sector", "entry", "entry_regime", "pnl_base", "reason_base"])
    df = df[df["entry"] | df["entry_regime"]].reset_index(drop=True)
    di, dj = {d: i for i, d in enumerate(P["days"])}, {t: j for j, t in enumerate(P["tickers"])}
    cells = [(di[d], dj[t]) for d, t in zip(df["date"], df["ticker"])]
    for model in PEAKS:
        for arm in ("base", "no lock"):
            jobs = [(arm, model, cells[k:k + 2000]) for k in range(0, len(cells), 2000)]
            got = {(i, j): (pnl, reason) for part in _map(_peak_job, jobs, workers) for i, j, pnl, reason in part}
            df[f"{arm}|{model}"] = [got[c][0] for c in cells]
            df[f"{arm}|{model}|reason"] = [got[c][1] for c in cells]
    same = float((df["base|polled"] - df["pnl_base"]).abs().max())
    if same > 1e-9:
        raise ValueError(f"{w}: the polled model does not reproduce the stored base (largest difference {same})")
    df.to_parquet(outdir / f"peaks_{w}.parquet", index=False)
    log(f"{w}: {len(df)} entries under {len(PEAKS)} peak models; polled reproduces the stored base")


def _peak_job(job: tuple[str, str, list[tuple[int, int]]]) -> list[tuple[int, int, float, str]]:
    from backend.backtest import ladder_2026_10 as ld
    arm, model, cells = job
    old, ld.PEAK = ld.PEAK, ld.PEAK_MODELS[model]
    try:
        return [(i, j, float(r["pnl"]), r["reason"]) for i, j in cells
                for r in [ld._simulate(_SHARED["P"], _SHARED["pre"], i, j, exits(ARMS.get(arm, {})))]]
    finally:
        ld.PEAK = old


def _book_job(job: tuple[str, int]) -> dict:
    from backend.backtest import profit_metrics as pm
    from backend.backtest.config_keys_2026_12 import demo_kwargs, size_cap
    from backend.backtest.engine_fast import run
    arm, start = job
    pre, cfg = _SHARED["pre"], _SHARED["cfg"]
    kw = {**demo_kwargs(cfg), **({"profit_lock_trigger_pct": None, "profit_lock_trail_pct": None} if arm == "no lock" else {})}
    days = pre["trading_days"][start:]
    with size_cap(cfg["max_position_size"]):
        res = run(days[0].isoformat(), days[-1].isoformat(), initial_balance=10_000.0, precomputed=pre, **kw)
    r = pm.daily_returns(res["equity_curve"])
    closed = [t for t in res["trade_log"] if t.get("pnl") is not None]
    return {"arm": arm, "start": start, "calmar": pm.calmar(r), "cagr": pm.cagr(r), "max_drawdown": pm.max_drawdown(r), "trades": len(closed),
            "win_rate": float(np.mean([t["pnl"] > 0 for t in closed]))}


def run_book(w: str, outdir: Path, workers: int, log) -> None:
    """Safety only: demo's whole book as its file stands, with and without the lock, 20 starting days. It answers whether the
    drawdown grows, not whether the lock pays (part 1: a book sees 3 to 5 % a year)."""
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest.battery_2026_10 import N_STARTS
    from backend.backtest.config_keys_2026_12 import DEMO_CONFIG
    from backend.backtest.engine_fast import precompute
    coverage.CENSUS_DIR = outdir / "coverage"
    with only_open(all_open=True):
        pre = precompute(*RUNS[w])
    pre["regime_timeline"] = pickle.loads((outdir / f"timeline_{w}.pkl").read_bytes())
    _SHARED = {"pre": pre, "cfg": json.loads(DEMO_CONFIG.read_text())}
    rows = list(_map(_book_job, [(a, s) for a in ("base", "no lock") for s in range(N_STARTS)], workers))
    (outdir / f"book_{w}.json").write_text(json.dumps(rows, indent=1))
    log(f"{w}: whole book, {len(rows)} runs")


def read_book(outdir: Path) -> dict:
    out = {}
    for w in ("IS", "OOS"):
        d = pd.DataFrame(json.loads((outdir / f"book_{w}.json").read_text()))
        a, b = (d[d["arm"] == x].set_index("start").sort_index() for x in ("no lock", "base"))
        out[w] = {k: {"no_lock": float(a[k].mean()), "base": float(b[k].mean()), "higher_in": int((a[k] > b[k]).sum())}
                  for k in ("calmar", "cagr", "max_drawdown", "trades", "win_rate")}
    return out


def read_peaks(outdir: Path) -> dict:
    df = pd.concat([pd.read_parquet(outdir / f"peaks_{w}.parquet") for w in RUNS], ignore_index=True)
    out = {}
    for mask in ("entry", "entry_regime"):
        for model in PEAKS:
            e = df[df[mask] & (df[f"base|{model}|reason"] != "END") & (df[f"no lock|{model}|reason"] != "END")]
            d = e[f"no lock|{model}"] - e[f"base|{model}"]
            r = mean_ci(d.to_numpy(float), e["date"].str[:7].to_numpy())
            r["windows"] = {w: float(d[in_window(e, w).index].mean()) for w in READ if len(in_window(e, w))}
            r["base_win_rate"], r["no_lock_win_rate"] = float((e[f"base|{model}"] > 0).mean()), float((e[f"no lock|{model}"] > 0).mean())
            out[f"{mask}|{model}"] = r
    return out


# ── groups of today's index members ───────────────────────────────────────────

def gics_groups(gics_dir: Path) -> dict[str, dict]:
    """{sub-industry: {"tickers", "etf"}} for sub-industries with GROUP_MIN_NAMES or more names in the stored tables."""
    from backend.backtest.universe_candidates_2026_12 import SOURCES, parse_constituents
    from backend.ticker_config import get_sectors
    etf = {"Information Technology": "XLK", "Health Care": "XLV", "Energy": "XLE", "Industrials": "XLI", "Financials": "XLF",
           "Consumer Discretionary": "XLY", "Consumer Staples": "XLP", "Communication Services": "XLC", "Utilities": "XLU",
           "Materials": "XLB", "Real Estate": "XLRE"}
    assert set(etf.values()) <= {c["etf"] for c in get_sectors().values()}
    out: dict[str, dict] = {}
    for label, f in SOURCES.items():
        for r in parse_constituents((gics_dir / f).read_text(encoding="utf-8"), label):
            g = out.setdefault(r["gics_sub"], {"tickers": [], "etf": etf[r["gics_sector"]]})
            g["tickers"].append(r["symbol"].replace(".", "-"))
    return {g: c for g, c in sorted(out.items()) if len(c["tickers"]) >= GROUP_MIN_NAMES}


def chunks(groups: dict[str, dict]) -> list[dict]:
    out: list[dict] = [{}]
    for g, c in groups.items():
        if out[-1] and sum(len(x["tickers"]) for x in out[-1].values()) + len(c["tickers"]) > CHUNK_NAMES:
            out.append({})
        out[-1][g] = c
    return out


def _group_job(job: tuple[str, int, dict, Path]) -> str:
    """One window and one chunk of groups, in its own process: entries at the score and market conditions, base exits."""
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.engine_fast import precompute
    w, n, groups, outdir = job
    path = outdir / f"groups_{w}_{n:02d}.parquet"
    if path.exists():
        return f"{path.name} kept"
    coverage.CENSUS_DIR = outdir / "coverage"
    cache = outdir / "cache_groups" / f"{w}_{n:02d}"
    with caches_in(cache), roster(groups), only_open(all_open=True):
        pre = precompute(*RUNS[w])
        P = ld.panels(pre)
    _SHARED = {"pre": pre, "P": P}
    df = condition_rows(pre, P, None)
    df = df[(df["score"] >= THR) & market_ok(df)].reset_index(drop=True)
    df = with_outcomes(df, P, _simulate("base", list(zip(df["i"], df["j"])), 1), "base")
    df = df[one_at_a_time(df)].drop(columns=["i", "j", "allocated"])
    df.to_parquet(path, index=False)
    for f in cache.glob("sig_*.pkl"):            # 20 MB each and rebuilt from the prices beside them; the rows are kept
        f.unlink()
    asked = sum(len(c["tickers"]) for c in groups.values())
    seen = len({t for t, _ in pre["signal_cache"]})
    return f"{path.name}: {len(df)} entries, signals for {seen} of {asked} names"


# ── statistics ────────────────────────────────────────────────────────────────

def month_draws(months: np.ndarray, draws: int = DRAWS) -> tuple[np.ndarray, np.ndarray]:
    """Month code per row, and how often each month is drawn (draws x months), whole months with replacement."""
    codes = np.unique(months, return_inverse=True)[1]
    k = int(codes.max()) + 1
    rng = np.random.default_rng(SEED)
    return codes, rng.multinomial(k, np.full(k, 1 / k), size=draws)


def mean_ci(x: np.ndarray, months: np.ndarray) -> dict:
    """A mean per trade with the month draws' interval, one-sided p each way and smallest visible size."""
    codes, W = month_draws(months)
    s, n = np.bincount(codes, x), np.bincount(codes)
    m = (W @ s) / np.maximum(W @ n, 1)
    return _summary(float(x.mean()), m, len(x))


def _summary(value: float, draws: np.ndarray, n: int) -> dict:
    se = float(draws.std(ddof=1))
    return {"n": int(n), "mean": value, "se": se, "sees": 2.487 * se, "ci95": [float(a) for a in np.percentile(draws, [2.5, 97.5])],
            "p_better": float((1 + (draws <= 0).sum()) / (1 + len(draws))), "p_worse": float((1 + (draws >= 0).sum()) / (1 + len(draws)))}


def split_ci(x: np.ndarray, kept: np.ndarray, months: np.ndarray) -> dict:
    """Mean of the kept rows less the mean of the stopped rows, months drawn jointly."""
    codes, W = month_draws(months)
    k = int(codes.max()) + 1

    def part(m):
        return np.bincount(codes[m], x[m], k), np.bincount(codes[m], minlength=k)
    (sa, na), (sb, nb) = part(kept), part(~kept)
    A, B = W @ na, W @ nb
    ok = (A > 0) & (B > 0)
    d = (W @ sa)[ok] / A[ok] - (W @ sb)[ok] / B[ok]
    out = _summary(float(x[kept].mean() - x[~kept].mean()), d, len(x))
    return {**out, "kept": {"n": int(kept.sum()), "mean": float(x[kept].mean())}, "stopped": {"n": int((~kept).sum()), "mean": float(x[~kept].mean())}}


def holm(ps: dict[str, float]) -> dict[str, float]:
    out, top = {}, 0.0
    for r, (k, p) in enumerate(sorted(ps.items(), key=lambda kv: kv[1])):
        top = max(top, min(1.0, p * (len(ps) - r)))
        out[k] = top
    return out


def in_window(df: pd.DataFrame, w: str) -> pd.DataFrame:
    a, b = READ[w]
    y = df["date"].str[:4]
    return df[(y >= a) & (y <= b)]


def verdict(p_better: float, p_worse: float, signs: list[float]) -> str:
    """better / worse: the adjusted one-sided p under ALPHA and the sign in SIGN_WINDOWS of the seven; else undecided."""
    up, down = sum(s > 0 for s in signs), sum(s < 0 for s in signs)
    if p_better <= ALPHA and up >= SIGN_WINDOWS:
        return "better"
    if p_worse <= ALPHA and down >= SIGN_WINDOWS:
        return "worse"
    return "undecided"


def read_exits(df: pd.DataFrame, mask: str) -> dict:
    ent = df[df[mask]]
    out: dict = {}
    for arm in ARMS:
        e = ent[(ent[f"reason_{arm}"] != "END") & (ent["reason_base"] != "END") & ent[f"pnl_{arm}"].notna()]
        d = (e[f"pnl_{arm}"] - e["pnl_base"]).to_numpy(float)
        r = mean_ci(d, e["date"].str[:7].to_numpy())
        r["windows"] = {w: float((g[f"pnl_{arm}"] - g["pnl_base"]).mean()) for w in READ if len(g := in_window(e, w))}
        r["per_day_held"] = {"arm": float(e[f"pnl_{arm}"].sum() / e[f"hold_{arm}"].sum()), "base": float(e["pnl_base"].sum() / e["hold_base"].sum())}
        r["hold"] = float(e[f"hold_{arm}"].mean())
        r["worst_5pct"] = {"arm": _tail(e[f"pnl_{arm}"]), "base": _tail(e["pnl_base"])}
        out[arm] = r
    better, worse = holm({a: r["p_better"] for a, r in out.items()}), holm({a: r["p_worse"] for a, r in out.items()})
    for a, r in out.items():
        r["verdict"] = verdict(better[a], worse[a], list(r["windows"].values()))
        if r["verdict"] == "better" and a in FAVOURED:
            r["verdict"] = "better, a direction (the roster favours it)"
    return out


def _tail(x: pd.Series) -> float:
    v = np.sort(x.to_numpy(float))
    return float(v[:max(1, len(v) // 20)].mean())


def filters(df: pd.DataFrame) -> dict[str, pd.Series]:
    return {"sector regime": df["allocated"].astype(bool), "market trend": df["trend"], "VIX under 30": df["vix"] < VIX_MAX,
            "stock ahead of its sector": df["rs"], "sector fund above -1 % in 5 days": ~(df["etf5"] < ETF_FLOOR)}


def read_filters(df: pd.DataFrame, excess: bool = False) -> dict:
    """Each condition alone, on every session with the score at demo's bar; and the score itself on the sessions the
    market conditions let through."""
    d = df[(df["reason_base"] != "END") & df["pnl_base"].notna()]
    x_all = d["pnl_base"] - (d["spy_base"] if excess else 0.0)
    out = {}
    pop = d["score"] >= THR
    cells = {k: (pop, m) for k, m in filters(d).items()}
    cells["score at 0.60"] = (market_ok(d), d["score"] >= THR)
    for k, (p, m) in cells.items():
        g, x, kept = d[p], x_all[p].to_numpy(float), m[p].to_numpy(bool)
        r = split_ci(x, kept, g["date"].str[:7].to_numpy())
        r["windows"] = {}
        for w in READ:
            sel = g.index.isin(in_window(g, w).index)
            if kept[sel].any() and (~kept[sel]).any():
                r["windows"][w] = float(x[sel & kept].mean() - x[sel & ~kept].mean())
        out[k] = r
    better, worse = holm({a: r["p_better"] for a, r in out.items()}), holm({a: r["p_worse"] for a, r in out.items()})
    for a, r in out.items():
        r["verdict"] = {"better": "earns", "worse": "costs"}.get(verdict(better[a], worse[a], list(r["windows"].values())), "undecided")
    return out


def shrink(means: np.ndarray, ses: np.ndarray) -> tuple[np.ndarray, float]:
    """Each mean drawn toward the common one by how much of the spread its own error explains; and the true spread (sd)."""
    w = 1 / ses ** 2
    centre = float((w * means).sum() / w.sum())
    tau2 = max(0.0, float(((means - centre) ** 2).mean() - (ses ** 2).mean()))
    return centre + (tau2 / (tau2 + ses ** 2)) * (means - centre), float(np.sqrt(tau2))


def persistence(table: pd.DataFrame) -> dict:
    """Does a window's order hold in the next? Mean rank correlation over neighbouring windows (columns), against the same
    with each window's values dealt at random over its names."""
    cols, A = list(table.columns), table.to_numpy(float)
    has = ~np.isnan(A)
    both = {k: has[:, k] & has[:, k + 1] for k in range(len(cols) - 1) if (has[:, k] & has[:, k + 1]).sum() >= 5}

    def pair(M: np.ndarray, k: int) -> float:
        a, b = (M[both[k], c].argsort().argsort() for c in (k, k + 1))
        return float(np.corrcoef(a, b)[0, 1])
    if not both:
        return {"mean_rank_corr": None, "p": None, "pairs": {}}
    pairs = {f"{cols[k]} -> {cols[k + 1]}": pair(A, k) for k in both}
    real = float(np.mean(list(pairs.values())))
    rng = np.random.default_rng(SEED)
    ahead = 0
    for _ in range(PERMS):
        M = A.copy()
        for k in range(len(cols)):
            M[has[:, k], k] = rng.permutation(A[has[:, k], k])
        ahead += np.mean([pair(M, k) for k in both]) >= real
    return {"mean_rank_corr": real, "p": float((1 + ahead) / (1 + PERMS)), "pairs": pairs}


def read_baskets(e: pd.DataFrame) -> dict:
    """Per sector or group: excess over SPY per trade, per window and pooled, drawn toward the common mean; and persistence."""
    e = e[(e["reason_base"] != "END") & e["pnl_base"].notna()].copy()
    e["x"] = e["pnl_base"] - e["spy_base"]
    rows, table = {}, {}
    for s, g in e.groupby("sector"):
        by = {w: v for w in READ if len(v := in_window(g, w)) >= MIN_N}
        table[s] = {w: float(v["x"].mean()) for w, v in by.items()}
        if len(g) < 2 * MIN_N:
            continue
        r = mean_ci(g["x"].to_numpy(float), g["date"].str[:7].to_numpy())
        raw = mean_ci(g["pnl_base"].to_numpy(float), g["date"].str[:7].to_numpy())
        rows[s] = {**r, "raw_mean": raw["mean"], "raw_ci95": raw["ci95"], "windows": table[s], "names": int(g["ticker"].nunique())}
    est, spread = shrink(np.array([r["mean"] for r in rows.values()]), np.array([r["se"] for r in rows.values()]))
    for r, v in zip(rows.values(), est):
        r["shrunk"] = float(v)
    t = pd.DataFrame(table).T.reindex(columns=list(READ))
    t = t.dropna(axis=1, how="all")
    return {"baskets": dict(sorted(rows.items(), key=lambda kv: -kv[1]["shrunk"])), "true_spread": spread, "persistence": persistence(t)}


def _by_month(e: pd.DataFrame, value: str, how: str) -> pd.DataFrame:
    return e.pivot_table(index=e["date"].str[:7], columns="sector", values=value, aggfunc=how)


def _closed_trades(e: pd.DataFrame) -> pd.DataFrame:
    e = e[(e["reason_base"] != "END") & e["pnl_base"].notna()].copy()
    e["x"] = e["pnl_base"] - e["spy_base"]
    return e


def joint_spread(e: pd.DataFrame, draws: int = DRAWS) -> dict:
    """The spread between the baskets with the months drawn for all of them at once (added after D's read, 2026-12-22).
    `shrink` takes each basket's own error, in which a month that moves every basket counts as a difference between them:
    it takes away too much and can read 0.00 over a real spread. Here such a month moves the common mean and nothing else."""
    e = _closed_trades(e)
    S, N = (_by_month(e, "x", how).fillna(0) for how in ("sum", "count"))
    s, n, months = S.to_numpy(float), N.to_numpy(float), len(S)

    def off_mean(w: np.ndarray) -> np.ndarray:
        m = (w @ s) / np.maximum(w @ n, 1)
        return m - m.mean(axis=-1, keepdims=True)
    seen = off_mean(np.ones((1, months)))[0]
    drawn = off_mean(np.random.default_rng(SEED).multinomial(months, np.full(months, 1 / months), size=draws).astype(float))
    between = float((seen ** 2).sum() / (len(seen) - 1))
    noise = ((drawn - seen) ** 2).sum(axis=1) / (len(seen) - 1)
    p = (1 + (np.abs(drawn - seen) >= np.abs(seen)).sum(axis=0)) / (1 + draws)
    names = list(S.columns)
    adj = holm(dict(zip(names, p.astype(float))))
    return {"true_spread": float(np.sqrt(max(0.0, between - noise.mean()))), "p_no_spread": float((1 + (noise >= between).sum()) / (1 + draws)),
            "off_mean": {k: {"mean": float(v), "p_holm": float(adj[k])} for k, v in zip(names, seen)}}


def beside_open(sectors: pd.DataFrame, groups: pd.DataFrame, closed: list[str]) -> dict:
    """What a candidate adds to the open sectors beside its own result (descriptive, added after D's read for R220): the
    correlation of its months with theirs, its trades a year, and the months of a book split evenly over the baskets."""
    C, D = _closed_trades(sectors), _closed_trades(groups)
    A, G = _by_month(C, "pnl_base", "mean"), _by_month(D, "pnl_base", "mean")
    opened = [s for s in A.columns if s not in closed]
    base, years = A[opened].mean(axis=1), len(A) / 12

    def row(series: pd.Series, e: pd.DataFrame) -> dict:
        return {"corr_with_open": float(series.corr(base)), "trades_a_year": len(e) / years, "names": int(e["ticker"].nunique()),
                "excess": float(e["x"].mean())}

    def months(frame: pd.DataFrame) -> dict:
        m = frame.mean(axis=1).reindex(base.index).dropna()
        return {"sd": float(m.std()), "worst_twentieth": float(m.quantile(ALPHA)), "months": len(m)}
    out = {"candidates": {**{s: row(A[s], C[C["sector"] == s]) for s in closed}, **{g: row(G[g], D[D["sector"] == g]) for g in G.columns}},
           "books": {"open": months(A[opened]), **{f"open + {s}": months(A[[*opened, s]]) for s in closed},
                     "open + all closed": months(A[[*opened, *closed]]), "open + all closed + groups": months(pd.concat([A[[*opened, *closed]], G], axis=1))}}
    out["books"].update({f"open + {a} + {b}": months(A[[*opened, a, b]]) for i, a in enumerate(closed) for b in closed[i + 1:]})
    return out


def load(outdir: Path) -> pd.DataFrame:
    fs = [outdir / f"rows_{w}.parquet" for w in RUNS]
    missing = [f.name for f in fs if not f.exists()]
    if missing:
        raise FileNotFoundError(f"the registered read takes all six runs; missing {missing}")
    return pd.concat([pd.read_parquet(f) for f in fs], ignore_index=True)


def read(outdir: Path) -> dict:
    from backend.config import EXCLUDED_SECTORS
    df = load(outdir)
    out: dict = {"prereg": PREREG, "base": BASE, "rows": len(df),
                 "A_exits": read_exits(df, "entry"), "A_exits_in_regime": read_exits(df, "entry_regime"),
                 "B_filters": read_filters(df), "B_filters_excess": read_filters(df, excess=True),
                 "C_sectors": read_baskets(df[df["entry"]]), "C_sectors_in_regime": read_baskets(df[df["entry_regime"]])}
    if all((outdir / f"peaks_{w}.parquet").exists() for w in RUNS):
        out["A_lock_by_peak_model"] = read_peaks(outdir)
    if (outdir / "book_OOS.json").exists():
        out["A_lock_whole_book"] = read_book(outdir)
    gs = sorted(outdir.glob("groups_*.parquet"))
    if gs:
        groups = pd.concat([pd.read_parquet(g) for g in gs], ignore_index=True)
        out["D_groups"] = read_baskets(groups)
        out["D_joint_spread"], out["C_joint_spread"] = joint_spread(groups), joint_spread(df[df["entry"]])
        out["D_beside_open"] = beside_open(df[df["entry"]], groups, sorted(EXCLUDED_SECTORS))
        out["D_files"] = [g.name for g in gs]
    return out


# ── the control before the seal ───────────────────────────────────────────────

def synthetic(effect: float, seed: int = 1, per_month: int = 45) -> pd.DataFrame:
    """Entries over the seven windows whose base outcome has the bracket's shape and a shared monthly shock; the arm
    'stop 5 %' is the base plus noise plus `effect`, every other arm the base plus noise."""
    rng = np.random.default_rng(seed)
    months = pd.period_range("2000-07", "2026-10", freq="M")
    n = len(months) * per_month
    m = np.repeat(np.arange(len(months)), per_month)
    base = np.where(rng.random(n) < 0.6, 0.045, -0.07) + 0.01 * rng.standard_normal(len(months))[m]
    df = pd.DataFrame({"date": [f"{months[k]}-15" for k in m], "ticker": "X", "sector": "S", "pnl_base": base, "reason_base": "TP",
                       "hold_base": 8, "entry": True})
    for arm in ARMS:
        df[f"pnl_{arm}"] = base + 0.02 * rng.standard_normal(n) + (effect if arm == "stop 5 %" else 0.0)
        df[f"reason_{arm}"], df[f"hold_{arm}"] = "TP", 8
    return df


def control(reps: int = 40) -> dict:
    """How often the exit verdict finds a planted +0.10 % and how often it calls anything on arms without an effect."""
    found = sum(read_exits(synthetic(0.001, s), "entry")["stop 5 %"]["verdict"] == "better" for s in range(reps))
    false = sum(any(r["verdict"] != "undecided" for r in read_exits(synthetic(0.0, 1000 + s), "entry").values()) for s in range(reps))
    return {"reps": reps, "planted_0.10pct_found": found / reps, "runs_with_any_false_verdict": false / reps}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--windows", default=",".join(RUNS))
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--rows", action="store_true")
    ap.add_argument("--peaks", action="store_true")
    ap.add_argument("--book", action="store_true")
    ap.add_argument("--groups", type=Path)
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--control", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:6.0f}s] {msg}", flush=True)

    ws = a.windows.split(",")
    if a.control:
        print(json.dumps(control(), indent=1))
    if a.rows:
        for w in ws:
            if (a.outdir / f"rows_{w}.parquet").exists():
                log(f"{w}: rows kept")
                continue
            run_rows(w, a.outdir, a.workers, log)
    if a.peaks:
        for w in ws:
            run_peaks(w, a.outdir, a.workers, log)
    if a.book:
        for w in ("IS", "OOS"):                          # the windows with a stored regime timeline of the battery's own
            if not (a.outdir / f"book_{w}.json").exists():
                run_book(w, a.outdir, a.workers, log)
    if a.groups:
        parts = chunks(gics_groups(a.groups))
        log(f"{sum(len(c) for c in parts)} groups in {len(parts)} parts")
        for msg in _map(_group_job, [(w, n, c, a.outdir) for w in ws for n, c in enumerate(parts)], a.workers):
            log(msg)
    if a.read:
        out = read(a.outdir)
        out["read_at_commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
        (a.outdir / "read.json").write_text(json.dumps(out, indent=1))
        log("read.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
