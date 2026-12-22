"""What the config-key and sector tests can see (Niclas 2026-12-22: "då måste vi analysera våra testmetoder för att kunna
identifiera resultat som ökar vinstmarginalen").

    venv/bin/python -m backend.backtest.power_2026_12 R218_DIR R219_DIR OUT.json

Reads stored rows only; runs no backtest. For each question it asks the same thing at two levels:
  the whole book  (R218's cells): one path per arm, the difference in Calmar and in yearly return against demo's own path;
  the same trades (R219's rows):  every entry under two exit rules, the difference per trade.
Each difference gets its standard error (blocks of days, or whole months, drawn with replacement) and the smallest true
improvement the test finds four times in five at a one-sided 5 % (MDE = 2.49 standard errors). A test whose MDE is larger
than any improvement worth having answers nothing, whatever it reads (the ladder's defect D4).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

MDE_Z = 1.645 + 0.842          # one-sided 5 %, power 80 %
BLOCK_DAYS = 21                # a trading month, as the month draws of the trade rows
DRAWS = 2000
SEED = 20261222
YEAR = 252


def _calmar(R: np.ndarray) -> np.ndarray:
    """Calmar per row of daily returns (draws x days)."""
    eq = np.cumprod(1 + R, axis=1)
    peak = np.maximum.accumulate(np.concatenate([np.ones((len(R), 1)), eq], axis=1), axis=1)[:, 1:]
    dd = (1 - eq / peak).max(axis=1)
    cagr = eq[:, -1] ** (YEAR / R.shape[1]) - 1
    return np.divide(cagr, dd, out=np.full(len(R), np.nan), where=dd > 0)


def day_blocks(n: int, draws: int = DRAWS, block: int = BLOCK_DAYS) -> np.ndarray:
    """Circular block draws of n day indices."""
    rng = np.random.default_rng(SEED)
    first = rng.integers(0, n, (draws, int(np.ceil(n / block))))
    return ((first[:, :, None] + np.arange(block)) % n).reshape(draws, -1)[:, :n]


def book_level(arm: pd.Series, base: pd.Series) -> dict:
    """One arm's path against demo's: Calmar and yearly return, each with its error and its smallest visible improvement."""
    df = pd.concat({"a": arm, "b": base}, axis=1, join="inner").dropna()
    a, b = df["a"].to_numpy(), df["b"].to_numpy()
    idx = day_blocks(len(df))
    cal = _calmar(a[idx]) - _calmar(b[idx])
    yearly = (a - b)[idx].mean(axis=1) * YEAR
    se_c, se_y = float(np.nanstd(cal, ddof=1)), float(yearly.std(ddof=1))
    return {"days": len(df), "calmar_diff": float(_calmar(a[None])[0] - _calmar(b[None])[0]), "calmar_se": se_c,
            "calmar_mde": MDE_Z * se_c, "yearly_diff": float((a - b).mean() * YEAR), "yearly_se": se_y,
            "yearly_mde": MDE_Z * se_y}


def months_draw(dates: pd.Series, x: np.ndarray, draws: int = DRAWS) -> np.ndarray:
    """Means of x with whole entry months drawn with replacement."""
    codes = np.unique(dates.str[:7].to_numpy(), return_inverse=True)[1]
    k = int(codes.max()) + 1
    rng = np.random.default_rng(SEED)
    s, n = np.bincount(codes, x, k), np.bincount(codes, minlength=k)
    pick = rng.integers(0, k, (draws, k))
    return s[pick].sum(axis=1) / n[pick].sum(axis=1)


def trade_level(dates: pd.Series, x: np.ndarray, years: float) -> dict:
    """A mean per trade with its error, its smallest visible size, and how many years of the same flow would see 0.10 %."""
    se = float(months_draw(dates, x).std(ddof=1))
    mde = MDE_Z * se
    return {"trades": len(x), "mean": float(x.mean()), "se": se, "mde": mde,
            "years_to_see_0.10pct": float(years * (mde / 0.001) ** 2)}


def read(r218: Path, r219: Path) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import trades
    out: dict = {"book": {}, "same_trades": {}, "sector_baskets": {}, "score": {}}
    for w in ("IS", "OOS"):
        rows = [json.loads(x) for x in (r218 / f"runs_{w}.jsonl").read_text().splitlines()]
        ret = {(r["key"], r["value"]): pd.Series(r["returns"]) for r in rows if r["start"] == 0}
        base = ret.pop((None, None))
        out["book"][w] = {f"{k}={v}": book_level(s, base) for (k, v), s in ret.items()}

        df = pd.read_csv(r219 / f"sessions_{w}.csv")
        years = df["date"].nunique() / YEAR
        act = df[df["cell"] == "active"]
        t = trades(act, "demo")
        t = t[t["reason_live"] != "END"]
        out["same_trades"][w] = {"stop 6 % less stop 7 %, demo's entries":
                                 trade_level(t["date"], (t["pnl_live"] - t["pnl_demo"]).to_numpy(float), years),
                                 "one arm alone, demo's entries": trade_level(t["date"], t["pnl_demo"].to_numpy(float), years)}
        wide = act[act["market_ok"] & (act["reason_live"] != "END") & (act["reason_demo"] != "END")]
        out["same_trades"][w]["stop 6 % less stop 7 %, every open session"] = trade_level(
            wide["date"], (wide["pnl_live"] - wide["pnl_demo"]).to_numpy(float), years)
        out["sector_baskets"][w] = {s: trade_level(g["date"], g["pnl_demo"].to_numpy(float), years)
                                    for s, g in t.groupby("sector") if len(g) >= 2}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("r218", type=Path)
    ap.add_argument("r219", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args(argv)
    out = read(a.r218, a.r219)
    out["read_at_commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    a.out.write_text(json.dumps(out, indent=1))
    for w in ("IS", "OOS"):
        print(w)
        for k, v in out["book"][w].items():
            print(f"  book  {k:36s} Calmar {v['calmar_diff']:+.2f} (sees {v['calmar_mde']:.2f})   yearly {100*v['yearly_diff']:+.2f} % (sees {100*v['yearly_mde']:.2f} %)")
        for k, v in out["same_trades"][w].items():
            print(f"  trade {k:44s} n {v['trades']:6d} mean {100*v['mean']:+.3f} % (sees {100*v['mde']:.3f} %)")
        for k, v in out["sector_baskets"][w].items():
            print(f"  sector {k:20s} n {v['trades']:5d} mean {100*v['mean']:+.2f} % (sees {100*v['mde']:.2f} %)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
