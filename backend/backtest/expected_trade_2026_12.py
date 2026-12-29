"""What a trade of demo's form gave when the tests sold it on real five-minute prices: the figures its own trades are read beside.

    venv/bin/python -u -m backend.backtest.expected_trade_2026_12 OUTDIR --paths PATHDIR     # expected_trade.json

Niclas 2026-12-29: "De nya affärerna observeras mot testernas hypotes." PATHDIR is target_path_2026_12's (5,912 of the tests' purchases, January 2017 to
August 2026, each with its five-minute bars), and the exits are the form demo has had since 2026-12-26 (exit_grid_2026_12.SATURDAY). A win is a trade that
ended over what was paid, whatever sold it, as db._trade_summary counts one. No price from 2026-12-28 on is read: the trades end before it.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import exit_grid_2026_12 as eg

WHY = "raw/notes/2026-12/2026-12-24-apex-m2-part-4-the-exits-on-real-prices-every-number-at-once-preregistration.md"


@contextmanager
def only_demos_form() -> Iterator[None]:
    """The exit grid with demo's four numbers and no others."""
    kept = {k: getattr(eg, k) for k in ("TARGETS", "STOPS", "LOCKS", "HOLDS")}
    eg.TARGETS, eg.STOPS, eg.LOCKS, eg.HOLDS = [eg.SATURDAY[0]], [eg.SATURDAY[1]], [eg.SATURDAY[2]], [eg.SATURDAY[3]]
    try:
        yield
    finally:
        for k, v in kept.items():
            setattr(eg, k, v)


def of(pnl: np.ndarray, held: np.ndarray) -> dict:
    """One group's trades: the share that ended in profit, what one gives before costs, and how long it was held."""
    x = np.asarray(pnl, dtype=float)
    won = x > 0
    return {"trades": len(x), "win_rate": round(float(won.mean()), 4), "a_trade": round(float(x.mean()), 5), "a_win": round(float(x[won].mean()), 5),
            "a_loss": round(float(x[~won].mean()), 5), "sessions": round(float(np.mean(held)), 1)}


def read(paths: Path, log) -> dict:
    with only_demos_form():
        picks, pnl, held = eg.follow(paths, log)
        mine = eg.forms().index(eg.SATURDAY)
    x, h = pnl[:, mine], held[:, mine]
    year = pd.Series(picks["date"].str[:4])
    return {"form": eg.label(eg.SATURDAY), "from": picks["date"].min(), "to": picks["date"].max(), "all": of(x, h),
            "by list": {n: of(x[m], h[m]) for n, names in eg.LISTS.items() if (m := (picks["list"] == names).to_numpy()).any()},
            "by year": {y: of(x[m], h[m]) for y in sorted(year.unique()) if (m := (year == y).to_numpy()).any()}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--paths", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    archive.producer(WHY)                                                      # a changed tree is refused before the trades are followed, not after
    result = read(a.paths, lambda m: print(m, flush=True))
    archive.write(a.outdir / "expected_trade.json", result, why=WHY)
    print(json.dumps({k: result[k] for k in ("form", "from", "to", "all", "by list")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
