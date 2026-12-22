"""Forty-nine US industries since 1963, departed companies included (Kenneth French's data library, CRSP): does the past say
which industry leads next, and does a wider universe help? Cell E of the pre-registration in vault
raw/notes/2026-12/2026-12-22-apex-test-power-and-wider-history-preregistration.md; every constant below is that note's.

    venv/bin/python -m backend.backtest.industries_2026_12 49_Industry_Portfolios_daily_CSV.zip OUT.json

  E1  persistence:  a four-year block's order of industries against the next block's
  E2  leaders:      the top third less the bottom third over the next 21 sessions, by the last 21, 63, 126 and 252
  E3  breadth:      the top three of eleven random industries against the top three and the top thirteen of all 49
Value-weighted daily returns, from the free file; nothing is fetched here.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest.wider_history_2026_12 import holm, mean_ci, persistence

START = "1963-07-01"
SPLIT = 2000                               # E2 reads 1963-1999 and 2000- apart; E3 the later part
BLOCK_YEARS = 4
FORMATION = [21, 63, 126, 252]
HOLD = 21
SUBSET = 11
PICK = 3
SUBSETS = 300
WIDE_PICK = 13                             # the same share of 49 as three of eleven
LEAD = 126                                 # E3's formation
YEAR = 252
SEED = 20261222


def load(path: Path) -> pd.DataFrame:
    """The file's first table (value-weighted daily returns) as fractions, missing (-99.99, -999) as NaN."""
    z = zipfile.ZipFile(path)
    lines = z.read(z.namelist()[0]).decode("latin1").splitlines()
    top = next(i for i, x in enumerate(lines) if "Average Value Weighted Returns -- Daily" in x) + 1
    end = next(i for i in range(top + 1, len(lines)) if not lines[i][:8].strip().isdigit())
    df = pd.read_csv(io.StringIO("\n".join(lines[top:end])), index_col=0)
    df.columns = [c.strip() for c in df.columns]
    df.index = pd.to_datetime(df.index.astype(str), format="%Y%m%d")
    df = df.astype(float)
    return df.where(df > -99).div(100).loc[START:]


def blocks(r: pd.DataFrame) -> pd.DataFrame:
    """Each industry's compound return per four-year block (columns), blocks of whole years from the first full one."""
    first = r.index[0].year + (1 if r.index[0].month > 1 else 0)
    out = {}
    for y in range(first, r.index[-1].year + 1, BLOCK_YEARS):
        part = r[(r.index.year >= y) & (r.index.year < y + BLOCK_YEARS)]
        if part.index.year.nunique() < 3:
            continue
        out[f"{y}-{min(y + BLOCK_YEARS - 1, r.index[-1].year)}"] = (1 + part).prod(min_count=len(part) - 5) - 1
    return pd.DataFrame(out)


def formations(r: pd.DataFrame, look: int) -> list[tuple[pd.Timestamp, np.ndarray, np.ndarray]]:
    """Every HOLD sessions: (the day, each industry's past return over `look` sessions, its next HOLD sessions' return), in the
    columns' order; an industry with a missing day in either span is NaN in both."""
    x = r.to_numpy(float)
    eq = np.cumprod(1 + np.nan_to_num(x), axis=0)
    gaps = np.vstack([np.zeros(x.shape[1]), np.cumsum(np.isnan(x), axis=0)])       # gaps[k]: missing days before row k
    out = []
    for i in range(max(FORMATION), len(r) - HOLD, HOLD):
        whole = gaps[i + HOLD + 1] == gaps[i - look + 1]
        out.append((r.index[i], np.where(whole, eq[i] / eq[i - look] - 1, np.nan), np.where(whole, eq[i + HOLD] / eq[i] - 1, np.nan)))
    return out


def leaders(r: pd.DataFrame) -> dict:
    out: dict = {}
    for name, sel in (("1963-1999", lambda d: d.year < SPLIT), ("2000-2026", lambda d: d.year >= SPLIT)):
        cell = {}
        for look in FORMATION:
            ds, x = [], []
            for d, past, nxt in formations(r, look):
                if not sel(d):
                    continue
                has = np.flatnonzero(~np.isnan(past))
                order, k = has[np.argsort(past[has])], len(has) // 3
                ds.append(f"{d:%Y-%m}")
                x.append(nxt[order[-k:]].mean() - nxt[order[:k]].mean())
            cell[str(look)] = mean_ci(np.array(x), np.array(ds))
        adj = holm({k: c["p_better"] for k, c in cell.items()})
        for k, c in cell.items():
            c["p_better_holm"], c["yearly"] = adj[k], c["mean"] * YEAR / HOLD
        out[name] = cell
    return out


def breadth(r: pd.DataFrame) -> dict:
    """Yearly return and volatility of the picks by the last LEAD sessions, from 2000: eleven at random against all 49."""
    f = [(d, p, n) for d, p, n in formations(r, LEAD) if d.year >= SPLIT]

    def year(x: list[float]) -> dict:
        v = np.array(x)
        return {"return": float((1 + v).prod() ** (YEAR / HOLD / len(v)) - 1), "volatility": float(v.std(ddof=1) * np.sqrt(YEAR / HOLD))}

    def picks(cols: np.ndarray, k: int) -> list[float]:
        got = []
        for _, past, nxt in f:
            c = cols[~np.isnan(past[cols])]
            got.append(float(nxt[c[np.argsort(past[c])[-k:]]].mean()))
        return got
    full = np.arange(r.shape[1])
    rng = np.random.default_rng(SEED)
    small = [year(picks(rng.choice(full, SUBSET, replace=False), PICK)) for _ in range(SUBSETS)]
    ret, vol = np.array([s["return"] for s in small]), np.array([s["volatility"] for s in small])
    every = year([float(np.nanmean(n)) for _, _, n in f])
    wide = {"top 3 of 49": year(picks(full, PICK)), "top 13 of 49": year(picks(full, WIDE_PICK)), "all 49": every}
    return {"top 3 of 11, median of 300": {"return": float(np.median(ret)), "volatility": float(np.median(vol)),
                                           "return_p5_p95": [float(a) for a in np.percentile(ret, [5, 95])]},
            **{k: {**v, "beats_share_of_300": float((v["return"] > ret).mean())} for k, v in wide.items()}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("zip", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args(argv)
    r = load(a.zip)
    b = blocks(r)
    out = {"source": {"file": a.zip.name, "sha256": hashlib.sha256(a.zip.read_bytes()).hexdigest(), "first": f"{r.index[0]:%Y-%m-%d}",
                      "last": f"{r.index[-1]:%Y-%m-%d}", "industries": r.shape[1]},
           "E1_persistence": {"blocks": list(b.columns), **persistence(b)}, "E2_leaders": leaders(r), "E3_breadth": breadth(r),
           "read_at_commit": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()}
    a.out.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
