"""S42, part 2: how long and how deep the sector's fund has fallen, and what a name bought then goes on to earn.

    venv/bin/python -m backend.backtest.fund_depth_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR          # fund_depth.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s42-part-2-how-long-and-how-deep-the-sectors-fund-has-
fallen-preregistration.md. The trades are fund_turns_2026_12's (S42): bought at the day's close, sold by demo's exits.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s42-part-2-how-long-and-how-deep-the-sectors-fund-has-fallen-preregistration.md"
AVERAGE = 50                                 # closes, the market lock's own
YEAR = 252                                   # sessions the highest close is looked for in
NEAR = 0.05                                  # within this of its highest the fund has not fallen
UNDER_FOR = {"1 to 5 sessions": [1, 5], "6 to 20 sessions": [6, 20], "21 to 60 sessions": [21, 60], "more than 60 sessions": [61, 10000]}
DEEP = {"5 to 10 % under its highest": [0.05, 0.10], "10 to 20 % under": [0.10, 0.20], "more than 20 % under": [0.20, 1.0]}
LOOKS = 7
OURS, INDEX = "our own list", "the index as it was"


def standing(moves: pd.DataFrame) -> pd.DataFrame:
    """Session and fund: how many closes in a row it has stood under its average, and how far under its highest of the year."""
    level = (1 + moves.fillna(0)).cumprod().where(moves.notna())
    mean = level.rolling(AVERAGE).mean()
    under = level < mean
    run = under.astype(int).apply(lambda s: s.groupby((s == 0).cumsum()).cumsum())
    down = 1 - level / level.rolling(YEAR, min_periods=YEAR * 2 // 3).max()
    parts = [x.where(mean.notna()).stack().rename(n) for x, n in ((run, "under for"), (down, "under its highest"))]
    out = pd.concat(parts, axis=1).dropna(how="all")
    out.index.names = ["date", "fund"]
    return out.reset_index()


def of_list(d: pd.DataFrame, told: pd.DataFrame, etf: dict[str, str]) -> dict:
    e = d.assign(fund=d["sector"].map(etf)).merge(told, on=["date", "fund"], how="inner").dropna(subset=["under for", "under its highest"]).reset_index(drop=True)
    over, near = e["under for"] == 0, e["under its highest"] < NEAR
    looks = {f"under its average for {k}": (e["under for"].between(*v), over) for k, v in UNDER_FOR.items()}
    looks |= {k: ((e["under its highest"] >= a) & (e["under its highest"] < b), near) for k, (a, b) in DEEP.items()}
    out = {}
    for k, (chosen, other) in looks.items():
        out[k] = {**en.cell(en.one_side(e, chosen, other), LOOKS), "names and days": int(chosen.sum()), "a trade": float(e.loc[chosen, "pnl"].mean()) if chosen.any() else None}
    return {"names and days": len(e), "from": e["date"].min(), "to": e["date"].max(), "a trade": float(e["pnl"].mean()), "a trade, the fund over its average": float(e.loc[over, "pnl"].mean()), "looks": out}


def answer(index: dict, ours: dict) -> dict[str, str]:
    """90 of 100 after seven looks on the index and 60 the same way on our own list, whichever way it points."""
    out = {}
    for k, i in index["looks"].items():
        o = ours["looks"][k]
        if not i.get("days") or not o.get("days"):
            out[k] = "too few days"
        elif i["of the looks taken together"] >= 90 and o["odds of 100"] >= 60:
            out[k] = "first in the order: a book"
        elif 100 - LOOKS * i["odds of 100"] >= 90 and o["odds of 100"] <= 40:
            out[k] = "staying out: a book"
        else:
            out[k] = "neither stay away nor wait"
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, required=True, help="the tables with the days of a high VIX")
    ap.add_argument("--s30", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    etf = json.loads((a.s30 / "runs_IS.json").read_text())["sector_etf"]
    moves = dr.one_series([pd.read_parquet(a.s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    told = standing(moves[[f for f in sorted(set(etf.values()) - {None}) if f in moves]])
    others = ia.table(a.high / "index", a.high / "s30")[0].query("reason != 'END'")
    lists = {OURS: dr.table(a.high / "s30")[0], INDEX: others.assign(sector=others["ticker"].map(ia.sectors(a.index / "current.csv")))}
    r = {k: of_list(d, told, etf) for k, d in lists.items()}
    archive.write(a.outdir / "fund_depth.json", {"the answers": answer(r[INDEX], r[OURS]), **r}, why=WHY)
    print("fund_depth.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
