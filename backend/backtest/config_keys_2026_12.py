"""R218 (Niclas 2026-12-22: "Alla ska testas och efter varje test så ska en ändring ske såvida resultatet uttryckligen visar
att nuvarande demo config är bättre"): five of the keys where demo and live differ, each varied alone on demo's config.

    venv/bin/python -u -m backend.backtest.config_keys_2026_12 OUTDIR --windows IS [--workers 2]
    venv/bin/python -m backend.backtest.config_keys_2026_12 OUTDIR --read

Pre-registered before any run: vault raw/notes/2026-12/2026-12-22-apex-r218-config-keys-cells-preregistration.md, cell A.
Every constant below is that note's; a change here is a change of the registered test and goes into the note first.

The base is data/demo_config.json as the file stands (read as JSON: backend.demo_config writes a last-good copy on every
read). Position size is `size_fixed`, since demo's entries sit on the key's value; the engine's HISTORICAL_DEMO_MAX_POSITION_SIZE caps
the Bayesian scaling, so it is patched to the same value. Known gap: both books test each sector against its own calibrated
score threshold, the engine tests one threshold for all (the config's fallback).

Writes OUTDIR/runs_<window>.jsonl (one line per run, a killed run resumes) and OUTDIR/read.json.
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest.battery_2026_10 import N_STARTS, WINDOWS
from backend.backtest.excluded_sectors_2026_12 import _map, only_open

PREREG = "vault raw/notes/2026-12/2026-12-22-apex-r218-config-keys-cells-preregistration.md"
DEMO_CONFIG = Path(__file__).resolve().parents[2] / "data" / "demo_config.json"
# config key -> the values run beside demo's own, live's first; in the order of what each key has decided for demo
ARMS = {"stop_loss_pct": [0.06, 0.05, 0.08, 0.10], "max_position_size": [0.15, 0.10, 0.25],
        "l2_risk_max_positions_count": [9, 6, 14], "l2_risk_etf_penalty": [0.15, 0.30],
        "l2_risk_sector_cap_max": [0.30, 0.25, 0.50]}
DRAWDOWN_MARGIN = 0.02
ALPHA = 0.05

_SHARED: dict = {}


def demo_kwargs(cfg: dict) -> dict:
    """Demo's config on the engine's keywords (profit_read_2026_10.incumbent_from_live's mapping, demo's file)."""
    return dict(                                                                        # noqa: C408
        l3_score_threshold_min=cfg["l3_score_threshold_min"], take_profit_pct=cfg["take_profit_pct"],
        stop_loss_pct=cfg["stop_loss_pct"], profit_lock_trigger_pct=cfg["profit_lock_trigger_pct"],
        profit_lock_trail_pct=cfg["profit_lock_trail_pct"], l2_risk_max_positions_count=cfg["l2_risk_max_positions_count"],
        time_stop_days=cfg["max_hold_days"], l1_eligibility_vix_max=cfg["l1_eligibility_vix_max"],
        l2_risk_sector_cap_max=cfg["l2_risk_sector_cap_max"],
        sl_cooldown_days=math.ceil(cfg["l1_eligibility_exit_cooloff_hours"] / 24),
        tp_cooldown_days=math.ceil(cfg["l1_eligibility_exit_cooloff_win_hours"] / 24),
        l1_eligibility_macro_pre_event_penalty=cfg["l1_eligibility_macro_pre_event_penalty"],
        l2_risk_etf_penalty=cfg["l2_risk_etf_penalty"] or None, l2_risk_etf_floor=cfg["l2_risk_etf_floor"],
        size_fixed=cfg["max_position_size"], regime_layer=True)


@contextmanager
def size_cap(value: float):
    """The engine's cap on a scaled position, for one run."""
    from backend.backtest import engine_fast as ef
    old, ef.HISTORICAL_DEMO_MAX_POSITION_SIZE = ef.HISTORICAL_DEMO_MAX_POSITION_SIZE, value
    try:
        yield
    finally:
        ef.HISTORICAL_DEMO_MAX_POSITION_SIZE = old


def jobs(cfg: dict) -> list[tuple]:
    """(key, value, start), the base (None, None) first, then the keys in order."""
    for k, vals in ARMS.items():
        if cfg[k] in vals:
            raise ValueError(f"{k}: demo's own value {cfg[k]} is among the others {vals}; the registered cell does not fit the file")
    return [(k, v, s) for k, v in [(None, None), *((k, v) for k, vals in ARMS.items() for v in vals)] for s in range(N_STARTS)]


def run_one(job: tuple) -> dict:
    from backend.backtest import profit_metrics as pm
    from backend.backtest.engine_fast import run
    key, value, start = job
    pre, cfg = _SHARED["pre"], {**_SHARED["cfg"], **({key: value} if key else {})}
    days = pre["trading_days"][start:]
    with size_cap(cfg["max_position_size"]):
        res = run(days[0].isoformat(), days[-1].isoformat(), initial_balance=10_000.0, precomputed=pre, **demo_kwargs(cfg))
    r = pm.daily_returns(res["equity_curve"])
    closed = [t for t in res["trade_log"] if t.get("pnl") is not None]
    return {"key": key, "value": value, "start": start, "calmar": pm.calmar(r), "cagr": pm.cagr(r), "max_drawdown": pm.max_drawdown(r),
            **pm.capital_days(res["trade_log"], res["equity_curve"]), "trades": len(closed),
            "win_rate": float(np.mean([t["pnl"] > 0 for t in closed])) if closed else None,
            "returns": {d.date().isoformat(): float(x) for d, x in r.items()} if start == 0 else None}


def prepare(w: str, outdir: Path, log) -> dict:
    """The window's precompute and today's regime timeline (kept in OUTDIR: it takes longer to build than the runs)."""
    from backend.backtest import coverage
    from backend.backtest.engine_fast import build_regime_timeline, precompute
    coverage.CENSUS_DIR = outdir / "coverage"
    with only_open(all_open=True):          # the R219 cell's signal cache: a superset of the active sectors' signals
        pre = precompute(*WINDOWS[w])
    path = outdir / f"timeline_{w}.pkl"
    if not path.exists():
        path.write_bytes(pickle.dumps(build_regime_timeline(pre)))
    pre["regime_timeline"] = pickle.loads(path.read_bytes())
    log(f"{w}: precompute and timeline, {len(pre['trading_days'])} sessions")
    return pre


def run_window(w: str, outdir: Path, workers: int, log) -> None:
    global _SHARED
    cfg = json.loads(DEMO_CONFIG.read_text())
    todo = jobs(cfg)
    _SHARED = {"pre": prepare(w, outdir, log), "cfg": cfg}
    path = outdir / f"runs_{w}.jsonl"
    have = {(r["key"], r["value"], r["start"]) for r in map(json.loads, path.read_text().splitlines())} if path.exists() else set()
    todo = [j for j in todo if j not in have]
    (outdir / f"demo_config_{w}.json").write_text(json.dumps(cfg, indent=1))
    with path.open("a") as f:
        for n, r in enumerate(_map(run_one, todo, workers), 1):
            f.write(json.dumps(r) + "\n")
            f.flush()
            if n % N_STARTS == 0 or n == len(todo):
                log(f"{w}: {n}/{len(todo)}")


# ── reading ───────────────────────────────────────────────────────────────────

def _boot(a: dict, b: dict) -> dict:
    """One-sided bootstrap of Calmar(a) - Calmar(b) on the start-0 returns: the battery's two block lengths."""
    from backend.backtest.battery_2026_10 import bootstrap_two_lengths
    ra, rb = (pd.Series({pd.Timestamp(d): x for d, x in r["returns"].items()}) for r in (a, b))
    r = bootstrap_two_lengths(ra, rb)
    return {"p": r["pw_abs_r"]["p_le0"], "p_fixed": r["fixed"]["p_le0"], "lo95_one_sided": r["pw_abs_r"]["lo95_one_sided"],
            "passes": not r["undecided"] and r["pw_abs_r"]["p_le0"] <= ALPHA}


def read_key(key: str, rows: dict[str, pd.DataFrame], demo_value, boot=_boot) -> dict:
    """One key against the registered rule. `rows`: per window, one row per run (columns of run_one)."""
    def arm(w, v):
        d = rows[w]
        return d[d["key"].isna() if v is None else (d["key"] == key) & (d["value"] == v)].set_index("start").sort_index()
    base = {w: arm(w, None) for w in rows}
    floor = {w: float(2 * math.sqrt(2) * base[w]["calmar"].std(ddof=1)) for w in rows}
    cols = ("calmar", "cagr", "max_drawdown", "profit_per_capital_day_252", "trades", "win_rate")
    out = {"demo": demo_value, "live": ARMS[key][0], "floor": floor,
           "demo_means": {w: {c: float(base[w][c].mean()) for c in cols} for w in rows}, "values": {}}
    for v in ARMS[key]:
        a = {w: arm(w, v) for w in rows}
        d = {w: a[w]["calmar"] - base[w]["calmar"] for w in rows}
        deeper = float(a["IS"]["max_drawdown"].mean() - base["IS"]["max_drawdown"].mean())
        why = [t for t, bad in ((f"OOS {d['OOS'].mean():+.2f} under demo's by more than the floor", d["OOS"].mean() < -floor["OOS"]),
                                (f"drawdown {deeper * 100:+.1f} points deeper", deeper > DRAWDOWN_MARGIN)) if bad]
        out["values"][str(v)] = {"diff": {w: float(d[w].mean()) for w in rows}, "ahead_in": {w: int((d[w] > 0).sum()) for w in rows},
                                 "means": {w: {c: float(a[w][c].mean()) for c in cols} for w in rows}, "out": why}
    left = {v: r for v, r in out["values"].items() if not r["out"]}
    if not left:
        return {**out, "best": None, "action": "keep", "why": "every other value is out"}
    best = max(left, key=lambda v: left[v]["diff"]["IS"])
    d = left[best]["diff"]
    a0, b0 = (arm("IS", x).loc[0] for x in (type(ARMS[key][0])(float(best)), None))
    demo_boot, best_boot = boot(b0, a0), boot(a0, b0)
    demo_better = -d["IS"] > floor["IS"] and demo_boot["passes"] and not d["OOS"] > floor["OOS"]
    evidence = d["IS"] > floor["IS"] and best_boot["passes"] and not d["OOS"] < 0 - floor["OOS"]
    return {**out, "best": best, "boot_demo_over_best": demo_boot, "boot_best_over_demo": best_boot,
            "demo_expressly_better": bool(demo_better), "best_expressly_better": bool(evidence),
            "action": "keep, to Niclas for live" if demo_better else "change",
            "to_live_value": None if demo_better else float(best) == float(ARMS[key][0])}


def read(outdir: Path) -> dict:
    rows = {w: pd.DataFrame(map(json.loads, (outdir / f"runs_{w}.jsonl").read_text().splitlines())) for w in WINDOWS}
    cfg = json.loads((outdir / "demo_config_IS.json").read_text())
    want = len(jobs(cfg))
    short = {w: len(d) for w, d in rows.items() if len(d) != want}
    if short:
        raise ValueError(f"runs missing: {short} of {want}")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    return {"prereg": PREREG, "read_at_commit": commit, "keys": {k: read_key(k, rows, cfg[k]) for k in ARMS}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--windows", default="IS,OOS")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--read", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:6.0f}s] {msg}", flush=True)

    if a.read:
        out = read(a.outdir)
        (a.outdir / "read.json").write_text(json.dumps(out, indent=1))
        for k, r in out["keys"].items():
            print(f"{k}: demo {r['demo']}, live {r['live']} -> {r['action']}" + (f" to {r['best']}" if r["action"] == "change" else ""))
        return 0
    for w in a.windows.split(","):
        run_window(w, a.outdir, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
