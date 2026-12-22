"""R218's keys the engine cannot replay, read on the gate's stored rows: PCR mode, Grok minimum, the sentiment/Claude cooloff.

    venv/bin/python -u -m backend.backtest.config_keys_rows_2026_12 OUT.json [--end 2026-12-21]

Pre-registered before the run: vault raw/notes/2026-12/2026-12-22-apex-r218-config-keys-cells-preregistration.md, cell B.
Each ticker-day a rule lets through is entered at that day's close and left by demo's exits (the engine's own exit
function, ladder_2026_10._simulate), one position per name, with the books' wait after an exit. Reads apex.db mode=ro.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest.excluded_sectors_2026_12 import CONFIGS, trades
from backend.gate.l5_positioning import PCR_THRESHOLD  # live's pooled limit

DB = Path(__file__).resolve().parents[2] / "data" / "apex.db"
WINDOW_START = "2026-06-01"            # prices before the first row; the signal panels need no more
PCR_SINCE, GROK_SINCE = "2026-09-17", "2026-07-07"
GROK_DEMO, GROK_OTHERS = 0.2, [0.1, 0.3, 0.55]     # live's first
COOLOFF_LIVE_H, COOLOFF_DEMO_H = 4, 5
BOOT_N, SEED = 1000, 20261222


# ── what each rule lets through ───────────────────────────────────────────────

def l5_passes(checks: dict, pcr_pass: bool) -> bool:
    """L5's verdict from a stored row's checks, with the put/call check's verdict given (l5_positioning.evaluate)."""
    price = [checks.get("relative_strength") or {}, checks.get("volume_accumulation") or {}]
    if any(c.get("error") for c in price) or not any(c.get("pass") for c in price):
        return False
    return pcr_pass or bool((checks.get("unusual_calls") or {}).get("pass"))


def pcr_days(rows) -> pd.DataFrame:
    """rows: (ticker, timestamp, l5_positioning_checks JSON) of demo's gate. Per ticker-day: does each rule let it through
    on any evaluation. Only rows that carry the name's own limit count (both rules are then known)."""
    out: dict[tuple[str, str], dict] = {}
    for ticker, ts, raw in rows:
        checks = json.loads(raw)
        p = checks.get("put_call_ratio") or {}
        if p.get("threshold_mode") != "per_ticker_p25" or p.get("pc_ratio") is None:
            continue
        d = out.setdefault((ticker, ts[:10]), {"own": False, "pooled": False})
        d["own"] |= l5_passes(checks, bool(p["pass"]))
        d["pooled"] |= l5_passes(checks, p["pc_ratio"] < PCR_THRESHOLD)
    return pd.DataFrame([{"ticker": t, "date": d, **v} for (t, d), v in sorted(out.items())], columns=["ticker", "date", "own", "pooled"])


def grok_days(rows) -> pd.DataFrame:
    """rows: (ticker, timestamp, l4_sentiment_score). The day's highest score per name: a book looks again every cycle."""
    df = pd.DataFrame(rows, columns=["ticker", "ts", "grok"])
    df["date"] = df["ts"].str[:10]
    return df.groupby(["ticker", "date"], as_index=False)["grok"].max()


def early_looks(rows) -> list[dict]:
    """rows: (ticker, timestamp, stop_code) of live's gate. Entries between live's and demo's cooloff after the last stop
    at sentiment or Claude."""
    last: dict[str, datetime] = {}
    out = []
    for ticker, ts, stop in rows:
        t, stop = datetime.fromisoformat(ts), stop or ""
        if stop.startswith(("FILTERED_L4", "FILTERED_L6")):
            last[ticker] = t
        elif stop == "TRADE_EXECUTED" and ticker in last:
            h = (t - last.pop(ticker)).total_seconds() / 3600
            if COOLOFF_LIVE_H <= h < COOLOFF_DEMO_H:
                out.append({"ticker": ticker, "entered": ts, "hours_after_the_stop": round(h, 2)})
    return out


# ── outcomes ──────────────────────────────────────────────────────────────────

def with_outcomes(days: pd.DataFrame, P: dict, pre: dict) -> pd.DataFrame:
    """The ticker-days with prices, each with its outcome under demo's exits, in the shape `trades` reads."""
    from backend.backtest import ladder_2026_10 as ld
    ld.PEAK = ld.PEAK_MODELS["polled"]
    c = CONFIGS["demo"]
    di, ti = {d: k for k, d in enumerate(P["days"])}, {t: k for k, t in enumerate(P["tickers"])}
    rows = []
    for r in days.to_dict("records"):
        i, j = di.get(r["date"]), ti.get(r["ticker"])
        if i is None or j is None or i == len(P["days"]) - 1 or not np.isfinite(P["close"].iat[i, j]):
            continue
        s = ld._simulate(P, pre, i, j, {k: c[k] for k in ("tp", "sl", "pl", "tdays")})
        rows.append({**r, "score": 1.0, "market_ok": True, "allocated": True, "pnl_demo": float(s["pnl"]),
                     "reason_demo": s["reason"], "exit_demo": P["days"][s["exit_idx"]]})
    return pd.DataFrame(rows, columns=[*days.columns, "score", "market_ok", "allocated", "pnl_demo", "reason_demo", "exit_demo"])


def held(df: pd.DataFrame) -> pd.DataFrame:
    """One position per name, closed ones only (excluded_sectors_2026_12.trades with every condition already met)."""
    return trades(df, "demo", thr=0.0)


def total(df: pd.DataFrame) -> dict:
    x = held(df)["pnl_demo"].to_numpy(float)
    return {"ticker_days": len(df), "trades": len(x), "sum": float(x.sum()), "mean": float(x.mean()) if len(x) else None,
            "win_rate": float((x > 0).mean()) if len(x) else None}


def compare(only_demo: pd.DataFrame, only_other: pd.DataFrame) -> dict:
    """The registered statistic: what only demo's rule lets through less what only the other does, with a bootstrap over
    ISO weeks. `demo_expressly_better`: the sum is above 0 and so is its one-sided 95 % lower bound."""
    signed = pd.concat([held(only_demo).assign(w=1.0), held(only_other).assign(w=-1.0)], ignore_index=True)
    out = {"only_demo": total(only_demo), "only_other": total(only_other), "sum": float((signed["pnl_demo"] * signed["w"]).sum())}
    if len(signed) < 2:
        return {**out, "lower95": None, "upper95": None, "demo_expressly_better": False}
    week = pd.to_datetime(signed["date"]).dt.strftime("%G-%V")
    by = (signed["pnl_demo"] * signed["w"]).groupby(week).sum().to_numpy()
    rng = np.random.default_rng(SEED)
    boot = np.array([by[rng.integers(0, len(by), len(by))].sum() for _ in range(BOOT_N)])
    lo, hi = np.percentile(boot, [5, 95])
    return {**out, "weeks": len(by), "lower95": float(lo), "upper95": float(hi), "demo_expressly_better": bool(out["sum"] > 0 and lo > 0)}


def read_grok(df: pd.DataFrame) -> dict:
    """Every threshold's total per scored ticker-day; demo's 0.2 against the best of the others."""
    value = {t: total(df[df["grok"] >= t]) for t in [GROK_DEMO, *GROK_OTHERS]}
    per = {t: v["sum"] / len(df) for t, v in value.items()} if len(df) else {}
    best = max(GROK_OTHERS, key=lambda t: per[t]) if per else None
    out = {"scored_ticker_days": len(df), "thresholds": {str(t): {**v, "per_scored_day": per.get(t)} for t, v in value.items()}, "best_other": best}
    lo = [-1.01, 0.0, 0.1, 0.2, 0.3, 0.55, 1.01]
    out["bands"] = {f"{a:g}..{b:g}": total(df[(df["grok"] >= a) & (df["grok"] < b)]) for a, b in itertools.pairwise(lo)}
    if best is not None:
        out["demo_against_best"] = compare(df[(df["grok"] >= GROK_DEMO) & (df["grok"] < best)], df[(df["grok"] < GROK_DEMO) & (df["grok"] >= best)])
    return out


def main(argv: list[str] | None = None) -> int:
    from backend.backtest import coverage
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.engine_fast import precompute
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--end", default="2026-12-21")
    a = ap.parse_args(argv)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    coverage.CENSUS_DIR = a.out.parent / "coverage"
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    q = {"pcr": conn.execute("SELECT ticker, timestamp, l5_positioning_checks FROM demo_gate_history WHERE timestamp >= ? AND "
                             "l5_positioning_checks IS NOT NULL ORDER BY id", (PCR_SINCE,)).fetchall()}
    for book in ("demo", "live"):
        q[book] = conn.execute(f"SELECT ticker, timestamp, l4_sentiment_score FROM {book}_gate_history WHERE timestamp >= ? AND "
                               "l4_sentiment_score IS NOT NULL ORDER BY id", (GROK_SINCE,)).fetchall()
    looks = early_looks(conn.execute("SELECT ticker, timestamp, stop_code FROM live_gate_history WHERE timestamp >= ? ORDER BY id", (GROK_SINCE,)).fetchall())
    pre = precompute(WINDOW_START, a.end)
    P = ld.panels(pre)
    pcr = with_outcomes(pcr_days(q["pcr"]), P, pre)
    out = {"end": a.end, "commit": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip(),
           "pcr_mode": {"ticker_days": len(pcr), "own": total(pcr[pcr["own"]]), "pooled": total(pcr[pcr["pooled"]]), "neither": total(pcr[~pcr["own"] & ~pcr["pooled"]]),
                        **compare(pcr[pcr["own"] & ~pcr["pooled"]], pcr[pcr["pooled"] & ~pcr["own"]])},
           "grok_min": {b: read_grok(with_outcomes(grok_days(q[b]), P, pre)) for b in ("demo", "live")},
           "cooloff": {"live_entries_between_4_and_5_h": looks}}
    a.out.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
