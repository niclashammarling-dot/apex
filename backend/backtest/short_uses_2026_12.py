"""S44: what the short sellers' find can be used for: at the top of the order, in the choice of a list, and for how long it holds.

    venv/bin/python -m backend.backtest.short_uses_2026_12 OUTDIR --early S39DIR --sales SALESDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR     # short_uses.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s44-what-the-short-sellers-find-can-be-used-for-
preregistration.md. S39DIR holds the trades, prices and short sales of 2009 to 2018 (short_years_2026_12), SALESDIR the short sales since
(short_sellers_2026_12), HIGHDIR the tables of trades with the days of a high VIX.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import short_order_2026_12 as so
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_years_2026_12 as sy
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s44-what-the-short-sellers-find-can-be-used-for-preregistration.md"
WEEK = 5                                     # sessions of the share S5 read
FIRST = 15                                   # names at the top of the day's order
SEASON = 60                                  # sessions a list is chosen on
THIRD = 3                                    # the third least and the third most
SECTOR_NAMES = 6                             # names a sector needs to be parted by itself
AHEAD = [5, 10, 25, 63]                      # sessions
LOOKS = 2
OURS, INDEX = "our own list", "the index outside our list"


# ── what was sold short ───────────────────────────────────────────────────────

def daily(folders: list[tuple[Path, list[str]]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Sessions x names: shares sold short, shares traded, from one folder after the other, each with its own days."""
    parts = [pd.read_csv(folder / f"{d}.csv", keep_default_na=False).assign(date=d) for folder, days in folders for d in days if (folder / f"{d}.csv").exists()]
    every = pd.concat(parts)
    days = sorted({d for _, x in folders for d in x})
    return tuple(every.pivot(index="date", columns="name", values=k).reindex(days).astype(float) for k in ("short", "traded"))  # type: ignore[return-value]


def share(short: pd.DataFrame, traded: pd.DataFrame, back: int) -> pd.DataFrame:
    """The share sold short of the `back` sessions before each day; two thirds of them must be there."""
    s, t = (x.rolling(back, min_periods=max(1, back * 2 // 3)).sum().shift(1) for x in (short, traded))
    return s / t.where(t > 0)


def long(x: pd.DataFrame, name: str) -> pd.DataFrame:
    out = x.stack().rename(name)
    out.index.names = ["date", "name"]
    return out.reset_index()


# ── the reads ─────────────────────────────────────────────────────────────────

def at_the_top(order: pd.DataFrame, trades: pd.DataFrame, s: pd.DataFrame) -> dict:
    """Among the day's first FIRST names of the order, the half least sold short less the half most."""
    pnl = trades[trades["reason"] != "END"].drop_duplicates(["date", "ticker"])[["date", "ticker", "pnl"]]
    e = order.dropna(subset=["place"]).sort_values(["date", "place"], ascending=[True, False]).groupby("date").head(FIRST)
    e = e.assign(name=s5.plain(e["ticker"]).to_numpy()).merge(pnl, on=["date", "ticker"]).merge(s, on=["date", "name"]).reset_index(drop=True)
    least = e.groupby("date")["share"].rank(pct=True) <= 0.5
    f = en.one_side(e, least)
    return {**en.cell(f, LOOKS), "names and days": len(e), "from": e["date"].min(), "a trade there": float(e["pnl"].mean()), "by year": {y: float(x.mean()) for y, x in f.groupby(f.index.str[:4])}}


def quarter(day: pd.Series) -> pd.Series:
    return day.str[:4] + " q" + ((day.str[5:7].astype(int) + 2) // 3).astype(str)


def parted(d: pd.DataFrame, season: pd.DataFrame, within: bool) -> pd.DataFrame:
    """The trades of the names that stood in the third least (True) or the third most (False) sold short on their quarter's first session."""
    e = d.assign(q=quarter(d["date"]))
    first = e.groupby("q")["date"].min()
    names = e.drop_duplicates(["q", "name"])[["q", "name", "sector"]].assign(date=lambda x: x["q"].map(first)).merge(long(season, "season"), on=["date", "name"])
    by = ["q", "sector"] if within else ["q"]
    if within:
        names = names[names.groupby(by)["name"].transform("size") >= SECTOR_NAMES]
    place = names.groupby(by)["season"].rank(pct=True)
    names = names.assign(least=np.where(place <= 1 / THIRD, True, np.where(place > 1 - 1 / THIRD, False, None))).dropna(subset=["least"])
    return e.merge(names[["q", "name", "least"]], on=["q", "name"]).reset_index(drop=True)


def in_the_list(d: pd.DataFrame, season: pd.DataFrame) -> dict:
    """What a quarter's trades earned by how much their names had been sold short in the season before it."""
    d = d[d["reason"] != "END"].assign(name=lambda x: s5.plain(x["ticker"]))
    out = {}
    for name, within in (("over all names", False), ("within the sector", True)):
        e = parted(d, season, within)
        least = e["least"].astype(bool)
        f = en.one_side(e, least, ~least)
        out[name] = {**en.cell(f, LOOKS), "names": int(e["ticker"].nunique()), "a trade, the least": float(e.loc[least, "pnl"].mean()), "a trade, the most": float(e.loc[~least, "pnl"].mean()), "by year": {y: float(x.mean()) for y, x in f.groupby(f.index.str[:4])}}
    e = parted(d, season, False)
    now = e.drop_duplicates(["q", "name"]).assign(k=lambda x: x["q"].rank(method="dense").astype(int))
    nxt = now.assign(k=now["k"] - 1)[["k", "name", "least"]]
    both = now.merge(nxt, on=["k", "name"], suffixes=("", " next"))
    return {**out, "of the third least, still there the quarter after": float((both.loc[both["least"].astype(bool), "least next"].astype(bool)).mean()) if len(both) else None}


def how_long(moves: list[pd.DataFrame], s: pd.DataFrame) -> dict:
    """The names' own moves over the sessions that follow, the fifth least sold short less the fifth most, each table of daily moves by itself."""
    out = {}
    for h in AHEAD:
        got = []
        for m in moves:
            level = np.log1p(m).fillna(0.0).cumsum().where(m.notna())
            ahead = np.expm1(level.shift(-h) - level)
            ahead.columns = s5.plain(pd.Series([str(c) for c in ahead.columns])).to_numpy()
            ahead = ahead.loc[:, ~ahead.columns.duplicated()]
            ahead.index.name = "date"
            e = long(ahead, "next").merge(s, on=["date", "name"])
            got.append(dr.fifths(e.assign(look=-e["share"]), "look", "next"))
        f = pd.concat(got).sort_index()
        r = co._daily(f[~f.index.duplicated()])
        out[f"{h} sessions"] = {k: r[k] for k in ("mean", "ci95", "windows")}
    return out


def answer(top: dict, lists: dict) -> dict[str, str]:
    def holds(i: dict, o: dict) -> bool:
        return i["of the looks taken together"] >= 90 and o["odds of 100"] >= 60
    return {"1, at the top": "sizes in books" if holds(top[INDEX], top[OURS]) else "no use at the top", "2, in the list": "put to him for the next groups" if holds(lists[INDEX]["over all names"], lists[OURS]["over all names"]) else "no use in the list"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("early", "sales", "high", "s30", "index"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    short, traded = daily([(a.early / "sales", sy.sessions()[:-sy.BOTH]), (a.sales, s5.sessions())])
    s, season = long(share(short, traded, WEEK), "share"), share(short, traded, SEASON)
    weights = json.loads((a.s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    of, ours = ia.sectors(a.index / "current.csv"), dr.table(a.high / "s30")[0]
    left = ia.table(a.high / "index", a.high / "s30")[0]
    early = pd.concat([pd.read_parquet(a.early / f"trades_{w}.parquet") for w in sy.OLD], ignore_index=True)
    outside = pd.concat([early, left[left["date"] > sy.OLD["OOS"][1]]], ignore_index=True)
    outside = outside.assign(sector=outside["ticker"].map(of)).dropna(subset=["sector"])
    everyone = {OURS: dr.table(a.high / "s30", unfinished=True)[0], INDEX: wd.everybody(a.high / "s30", a.high / "index")[0]}
    trades = pd.concat([ours, left], ignore_index=True)
    top = {k: at_the_top(so.orders(d, weights, s)[so.TODAY], trades, s) for k, d in everyone.items()}
    lists = {k: in_the_list(d[d["date"] >= sy.FROM], season) for k, d in ((OURS, ours), (INDEX, outside))}
    raw = json.loads((a.s30 / "runs_IS.json").read_text())
    own = dr.one_series([pd.read_parquet(a.s30 / f"moves_{w}.parquet") for w in wh.RUNS])[lambda x: [t for t in raw["ticker_sector"] if t in x.columns]]
    closes = [pd.read_parquet(p / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close").pct_change(fill_method=None) for p in (a.early, a.index)]
    closes[0] = closes[0][closes[0].index <= sy.OLD["OOS"][1]]
    closes[1] = closes[1][closes[1].index > sy.OLD["OOS"][1]]
    archive.write(a.outdir / "short_uses.json", {"the answers": answer(top, lists), "1, at the top": top, "2, in the list": lists, "3, for how long": {OURS: how_long([own], s), INDEX: how_long(closes, s)}}, why=WHY)
    print("short_uses.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
