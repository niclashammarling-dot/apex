"""S38: puts and calls two years back, on every name of the index as it was: does S4's find hold where it was not found?

    venv/bin/python -u -m backend.backtest.puts_and_calls_2026_12 OUTDIR --fetch                          # one file a session from the clearing house
    venv/bin/python -m backend.backtest.puts_and_calls_2026_12 OUTDIR --ours S30DIR --index INDEXDIR      # puts_and_calls.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s38-puts-and-calls-two-years-back-on-the-whole-index-
preregistration.md. The contracts are the Options Clearing Corporation's volume by account type, the customers' side, which the house
offers to scripts; one question a session, a pause between, the sums a name kept and the file thrown away. The trades are S30's and the
index's, with the days of a high VIX (old_rules_2026_12 --high).
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od

WHY = "raw/notes/2026-12/2026-12-23-apex-s38-puts-and-calls-two-years-back-on-the-whole-index-preregistration.md"
PAGE = "https://marketdata.theocc.com/volume-query?reportDate={}&format=csv&volumeQueryType=O&symbolType=ALL&symbol=&reportType=D&accountType=C&productKind=ALL&porc=BOTH"
FIRST = "2024-12-24"                         # the earliest session the house gives, two years back
LAST = "2026-10-16"                          # the last day the trades reach
FOUND = "2026-05-21"                         # S4's first day: what lies before it is new
SUM = 5                                      # sessions the contracts are summed over
CONTRACTS = 500                              # contracts in them a name needs
BACK = 60                                    # sessions its usual level is taken from
LEAST = 20                                   # of them that must hold a ratio
PAUSE = 1.5                                  # seconds between two questions


# ── the contracts ─────────────────────────────────────────────────────────────

def sums(text: str, day: str) -> pd.DataFrame:
    """One session's file as name -> calls and puts; anything but that session's rows is refused."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or "porc" not in rows[0]:
        raise ValueError(f"{day}: no rows, the answer began {text[:80]!r}")
    other = {r["actdate"] for r in rows} - {date.fromisoformat(day).strftime("%m/%d/%Y")}
    if other:
        raise ValueError(f"{day}: rows of another day, {sorted(other)[:3]}")
    d = pd.DataFrame({"name": [r["underlying"] for r in rows], "side": [r["porc"] for r in rows], "n": [int(r["quantity"]) for r in rows]})
    d = d[d["side"].isin(["C", "P"])].pivot_table(index="name", columns="side", values="n", aggfunc="sum", fill_value=0)
    return d.reindex(columns=["C", "P"], fill_value=0).rename(columns={"C": "calls", "P": "puts"})


def the_file(day: str) -> str:
    import requests
    r = requests.get(PAGE.format(day.replace("-", "")), timeout=(5, 60))
    r.raise_for_status()
    return r.text


def fetch(outdir: Path, days: list[str], get, pause: float, log) -> int:
    """Every session not stored yet; stops at the first that fails, and goes on from there the next time."""
    folder = outdir / "days"
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for day in days:
        path = folder / f"{day}.csv"
        if path.exists():
            continue
        part = path.with_suffix(".part")
        sums(get(day), day).to_csv(part)
        part.rename(path)
        n += 1
        if n % 50 == 0:
            log(f"{day}: {n} sessions")
        time.sleep(pause)
    return n


def sessions() -> list[str]:
    from backend.market_calendar import _nyse_year
    return [d.isoformat() for y in range(int(FIRST[:4]), int(LAST[:4]) + 1) for d in _nyse_year(y) if FIRST <= d.isoformat() <= LAST]


# ── the ratio ─────────────────────────────────────────────────────────────────

def ratios(outdir: Path, days: list[str]) -> pd.DataFrame:
    """Session, name, the ratio of the five sessions before the day, that of the one before, and the usual level of the first. Everything
    is known before the day opens. A session without a file is a fault, not a gap."""
    parts = [pd.read_csv(outdir / "days" / f"{d}.csv", keep_default_na=False).assign(date=d) for d in days]
    calls, puts = (pd.concat(parts).pivot_table(index="date", columns="name", values=k, aggfunc="sum", fill_value=0).reindex(days) for k in ("calls", "puts"))

    def over(n: int) -> pd.DataFrame:
        c, p = (x.rolling(n).sum().shift(1) for x in (calls, puts))
        return (p / c.where(c > 0)).where(c + p >= CONTRACTS * n / SUM)
    five, one = over(SUM), over(1)
    usual, usual_one = (x.shift(1).rolling(BACK, min_periods=LEAST).median() for x in (five, one))
    out = pd.concat({"five": five.stack(), "usual": usual.stack(), "one": one.stack(), "usual one": usual_one.stack()}, axis=1)
    out.index.names = ["date", "name"]
    return out.reset_index()


def beside(trades: pd.DataFrame, r: pd.DataFrame) -> pd.DataFrame:
    """The trades of names and days that hold a ratio and a usual level."""
    d = trades[trades["reason"] != "END"].assign(name=lambda x: x["ticker"].str.replace("[.-]", "", regex=True))
    return d.merge(r, on=["date", "name"]).dropna(subset=["five", "usual"]).reset_index(drop=True)


# ── the reads ─────────────────────────────────────────────────────────────────

def lead(d: pd.DataFrame, looks: int = 1, ratio: str = "five", usual: str = "usual") -> dict:
    """Names under their usual level less the others of the day."""
    e = d.dropna(subset=[ratio, usual])
    under = e[ratio] < e[usual]
    r = en.cell(en.one_side(e, under), looks, e.loc[under, "pnl"].to_numpy(float))
    return {**r, "names and days": len(e), "names": int(e["ticker"].nunique()), "under": float(under.mean()) if len(e) else None}


def without_price(d: pd.DataFrame) -> dict:
    """Read 1's own slope a day with price's six looks and the volatility taken out, all as places."""
    price = [*dr.LOOKS, "volatility"]
    e, days, out = d.dropna(subset=price), [], []
    for day, g in e.groupby("date"):
        x = np.column_stack([np.ones(len(g)), (g["five"] < g["usual"]).to_numpy(float), g[price].rank(pct=True).to_numpy(float) - 0.5])
        if len(g) >= 2 * x.shape[1] and 0 < x[:, 1].sum() < len(g):
            days.append(day)
            out.append(float(np.linalg.lstsq(x, g["pnl"].to_numpy(float), rcond=None)[0][1]))
    r = co._daily(pd.Series(out, index=days))
    return {**r, **od.of_trades(r, 1)}


def read(ours: pd.DataFrame, index: pd.DataFrame) -> dict:
    new, seen = index[index["date"] < FOUND], index[index["date"] >= FOUND]
    far = new.assign(low=-(new["five"] / new["usual"]))
    return {"from": new["date"].min(), "to": index["date"].max(), "a trade": {"the index": float(new["pnl"].mean()), "our own list": float(ours["pnl"].mean())},
            "1, the index in months where it was not found": lead(new), "2, our own list in the same months": lead(ours[ours["date"] < FOUND]),
            "3, the index in the months it was found in": lead(seen), "beside: the last session alone": lead(new, 1, "one", "usual one"),
            "beside: the fifth furthest under less the fifth furthest over": en.cell(dr.fifths(far, "low"), 1), "beside: price's looks taken out": without_price(new),
            "beside: our own list in the months it was found in": lead(ours[ours["date"] >= FOUND]),
            "quarter by quarter, read 1's difference": {q: float(x.mean()) for q, x in en.one_side(new, new["five"] < new["usual"]).groupby(lambda d: f"{d[:4]} q{(int(d[5:7]) + 2) // 3}")}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--fetch", action="store_true", help="ask the clearing house for the sessions that are not stored")
    ap.add_argument("--ours", type=Path, help="S30's folder, with the days of a high VIX")
    ap.add_argument("--index", type=Path, help="the index's folder, with them")
    a = ap.parse_args(argv)
    days = sessions()
    if a.fetch:
        n = fetch(a.outdir, days, the_file, PAUSE, lambda m: print(m, flush=True))
        print(f"{n} sessions fetched, {len(list((a.outdir / 'days').glob('*.csv')))} of {len(days)} stored")
        return 0
    if not (a.ours and a.index):
        ap.error("the read needs --ours and --index")
    r = ratios(a.outdir, days)
    archive.write(a.outdir / "puts_and_calls.json", read(beside(dr.table(a.ours)[0], r), beside(ia.table(a.index, a.ours)[0], r)), why=WHY)
    print("puts_and_calls.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
