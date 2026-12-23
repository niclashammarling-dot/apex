"""S42: the sector's fund falls: stay away, or wait until it turns?

    venv/bin/python -m backend.backtest.fund_turns_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR          # fund_turns.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s42-the-sectors-fund-falls-stay-away-or-wait-until-it-
turns-preregistration.md. The trades are S30's and the index's with the days of a high VIX (old_rules_2026_12 --high): bought at the day's
close, sold by demo's exits.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s42-the-sectors-fund-falls-stay-away-or-wait-until-it-turns-preregistration.md"
FELL = -0.01                                 # the fund's day, as the penalty counted it
TWICE = -0.02
QUIET = 5                                    # sessions without such a day before the first is a signal
UP_WITHIN = 5                                # sessions a wait for an up day lasts
BACK_WITHIN = 10                             # and a wait for the close before the fall
LOOKS = 3
OURS, INDEX = "our own list", "the index as it was"


def first_falls(moves: pd.DataFrame) -> pd.DataFrame:
    """Sessions x funds: a fall of FELL or more with none in the QUIET sessions before."""
    fell = moves <= FELL
    return fell & ~(fell.astype(float).rolling(QUIET, min_periods=1).max().shift(1).fillna(0.0) > 0)


def answers(moves: pd.DataFrame) -> dict[str, dict[tuple[str, str], str | None]]:
    """{way of waiting: {(session, fund): the session it is answered, None when it is not}} for every first fall."""
    level = (1 + moves.fillna(0)).cumprod()
    first, days = first_falls(moves), list(moves.index)
    out: dict[str, dict[tuple[str, str], str | None]] = {"the first up day": {}, "back at the close before the fall": {}}
    for f in moves:
        m, v = moves[f].to_numpy(float), level[f].to_numpy(float)
        for k in np.flatnonzero(first[f].to_numpy()):
            if k == 0 or k + BACK_WITHIN >= len(days):
                continue                                                     # the fall's own past or future is cut
            up = next((j for j in range(k + 1, k + UP_WITHIN + 1) if m[j] > 0), None)
            back = next((j for j in range(k + 1, k + BACK_WITHIN + 1) if v[j] >= v[k - 1]), None)
            out["the first up day"][days[k], f] = days[up] if up else None
            out["back at the close before the fall"][days[k], f] = days[back] if back else None
    return out


def with_fund(d: pd.DataFrame, moves: pd.DataFrame, spy: pd.Series, etf: dict[str, str]) -> pd.DataFrame:
    """Each trade with its sector's fund, the fund's move that day and what of it was not the market's."""
    known = moves.stack().rename("move").reset_index().set_axis(["date", "fund", "move"], axis=1)
    e = d.assign(fund=d["sector"].map(etf)).merge(known, on=["date", "fund"], how="inner")
    return e.assign(own=e["move"] - e["date"].map(spy)).dropna(subset=["own"]).reset_index(drop=True)


def waited(e: pd.DataFrame, answered: dict[tuple[str, str], str | None]) -> dict:
    """Of every name on the day its fund first fell: bought when the wait was over, less bought at once; one never answered earns nothing."""
    s = e[[k in answered for k in zip(e["date"], e["fund"])]][["date", "ticker", "fund", "pnl"]].copy()
    s["then"] = [answered[k] for k in zip(s["date"], s["fund"])]
    later = e[["date", "ticker", "pnl"]].rename(columns={"date": "then", "pnl": "after"})
    s = s.merge(later, on=["then", "ticker"], how="left")
    never = s["then"].isna()
    s = s[never | s["after"].notna()].assign(after=lambda x: x["after"].fillna(0.0))
    gone = s["then"].isna()
    day = (s["after"] - s["pnl"]).groupby(s["date"]).mean()
    met = s[~gone]
    return {**en.cell(day, LOOKS), "signals": len(s), "never answered": float(gone.mean()), "bought at once": float(s["pnl"].mean()), "bought after the wait, those answered": float(met["after"].mean()),
            "of those answered, after less at once": en.cell((met["after"] - met["pnl"]).groupby(met["date"]).mean(), 1), "at once, those never answered": float(s.loc[gone, "pnl"].mean()) if gone.any() else None}


def of_list(d: pd.DataFrame, moves: pd.DataFrame, spy: pd.Series, etf: dict[str, str]) -> dict:
    e = with_fund(d, moves, spy, etf)
    funds = moves[sorted(set(e["fund"]))]
    got = answers(funds)
    fell = e["move"] <= FELL
    return {"names and days": len(e), "from": e["date"].min(), "to": e["date"].max(), "a trade": float(e["pnl"].mean()), "a trade bought on a day the fund fell": float(e.loc[fell, "pnl"].mean()),
            "1, the sector's own fall": en.cell(en.one_side(e, e["own"] <= FELL, e["own"] > FELL), LOOKS), "2, waiting for the first up day": waited(e, got["the first up day"]),
            "3, waiting until the fund is back": waited(e, got["back at the close before the fall"]), "beside: the sector's own fall, twice as deep": en.cell(en.one_side(e, e["own"] <= TWICE, e["own"] > TWICE), 1),
            "beside: the fund's whole fall": en.cell(en.one_side(e, fell, ~fell), 1)}


def answer(r: dict) -> dict[str, str]:
    """The table's, for each look: 90 after three looks on the index and 60 on our own list, whichever way it points."""
    out = {}
    for k in ("1, the sector's own fall", "2, waiting for the first up day", "3, waiting until the fund is back"):
        i, o = r[INDEX][k], r[OURS][k]
        up = i["of the looks taken together"] >= 90 and o["odds of 100"] >= 60
        down = 100 - LOOKS * i["odds of 100"] >= 90 and o["odds of 100"] <= 40
        out[k] = "a book of its own" if up or (down and k.startswith("1")) else "discarded"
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
    moves = moves[[f for f in sorted(set(etf.values()) - {None}) if f in moves]]
    spy = ht.spy_closes(a.outdir).pct_change()
    others = ia.table(a.high / "index", a.high / "s30")[0].query("reason != 'END'")
    lists = {OURS: dr.table(a.high / "s30")[0], INDEX: others.assign(sector=others["ticker"].map(ia.sectors(a.index / "current.csv")))}
    r = {k: of_list(d, moves, spy, etf) for k, d in lists.items()}
    archive.write(a.outdir / "fund_turns.json", {"the answers": answer(r), **r}, why=WHY)
    print("fund_turns.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
