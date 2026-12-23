"""S6: quality: does a sound company make a better trade?

    venv/bin/python -u -m backend.backtest.quality_2026_12 OUTDIR --high HIGHDIR --index INDEXDIR --fetch      # one question a company, the SEC's own facts
    venv/bin/python -m backend.backtest.quality_2026_12 OUTDIR --high HIGHDIR --index INDEXDIR                 # quality.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s6-quality-does-a-sound-company-make-a-better-trade-
preregistration.md. The figures are data.sec.gov's companyfacts, each as it was first filed and known from the session after; four quarters
are the last year, plus this year so far, less the year before's so far. The trades are those with the days of a high VIX.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import short_sellers_2026_12 as s5

WHY = "raw/notes/2026-12/2026-12-24-apex-s6-quality-does-a-sound-company-make-a-better-trade-preregistration.md"
FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
LAST = "2026-10-16"                          # the last day the trades reach; nothing filed later is kept
# figure -> the names it goes by, the first that tells of a period taken
CONCEPTS = {"operating income": ("OperatingIncomeLoss",), "net income": ("NetIncomeLoss", "ProfitLoss"),
            "cash": ("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"), "gross profit": ("GrossProfit",),
            "assets": ("Assets",), "equity": ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")}
FLOWS = ("operating income", "net income", "cash", "gross profit")
A_YEAR = [350, 380]                          # days a year's figure spans
SO_FAR = [80, 290]                           # and one of the year so far
NEAR = 10                                    # days two dates may differ and be the same quarter's
LATE = 120                                   # days after its end a period is first told of, or it is an old one told again
OLD = 200                                    # days after its end a figure is no longer what is known
AT_LEAST = 2                                 # of the three
LOOKS = 4
SECTOR_NAMES = 5                             # names a sector needs on a day to be read by itself
PAUSE = 0.3                                  # seconds between two questions
EARNS, OWNERS, CASH, ALL = "operating income over assets", "net income over equity", "cash behind the earnings", "all three"
THREE = (EARNS, OWNERS, CASH)
GROSS, CHANGE = "gross profit over assets", "the change of operating income over assets in a year"
OURS, INDEX = "our own list", "the index outside our list"


# ── the figures ───────────────────────────────────────────────────────────────

def kept(facts: dict) -> dict[str, list[list]]:
    """[start, end, value, filed] of every figure in dollars, the company's quarterly and yearly reports alone, each period as first filed."""
    out = {}
    for figure, names in CONCEPTS.items():
        rows: dict[tuple[str | None, str], list] = {}
        for name in names:
            first: dict[tuple[str | None, str], list] = {}
            for f in facts.get("facts", {}).get("us-gaap", {}).get(name, {}).get("units", {}).get("USD", ()):
                if f["form"].split("/")[0] in ("10-Q", "10-K") and f["filed"] <= LAST:
                    k = (f.get("start"), f["end"])
                    if k not in first or f["filed"] < first[k][3]:
                        first[k] = [f.get("start"), f["end"], f["val"], f["filed"]]
            rows = {**first, **rows}
        out[figure] = sorted(rows.values(), key=lambda r: (r[1], r[0] or ""))
    return out


def numbers(index: Path) -> dict[str, int]:
    now = pd.read_csv(index / "current.csv").set_index("Symbol")["CIK"]
    return {t: int(n) for t, n in now.items()}


def fetch(folder: Path, asked: dict[str, int], get, pause: float, log) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for t, cik in sorted(asked.items()):
        path = folder / f"{t}.json"
        if path.exists():
            continue
        path.write_text(json.dumps(kept(get(FACTS.format(cik)))))
        n += 1
        if n % 100 == 0:
            log(f"{t}: {n} companies")
        time.sleep(pause)
    return n


def _day(s: str) -> int:
    return int(np.datetime64(s, "D").astype(int))


def four_quarters(rows: list[list], end: str, by: str) -> float | None:
    """The twelve months to `end`, as known on `by`: the year's own figure, or last year's plus this year so far less the same of last year."""
    e = _day(end)
    known = [(None if r[0] is None else _day(r[0]), _day(r[1]), r[2]) for r in rows if r[0] is not None and r[3] <= by]
    whole = [v for a, b, v in known if b == e and A_YEAR[0] <= b - a <= A_YEAR[1]]
    if whole:
        return float(whole[0])
    now = max(((b - a, a, v) for a, b, v in known if b == e and SO_FAR[0] <= b - a <= SO_FAR[1]), default=None)
    if now is None:
        return None
    span, start, value = now
    year = next((v for a, b, v in known if abs(b - (start - 1)) <= NEAR and A_YEAR[0] <= b - a <= A_YEAR[1]), None)
    before = next((v for a, b, v in known if abs(b - (e - 365)) <= NEAR and abs(b - a - span) <= NEAR), None)
    return None if year is None or before is None else float(year + value - before)


def of_company(f: dict[str, list[list]]) -> pd.DataFrame:
    """One row a quarter: when it was first filed, the day it ends, and the measures that could be told then."""
    rows = []
    equity = {r[1]: r for r in f["equity"]}
    for _, end, assets, filed in f["assets"]:
        if _day(filed) - _day(end) > LATE or not assets or assets <= 0:
            continue
        q = {k: four_quarters(f[k], end, filed) for k in FLOWS}                # what that same report, and those before it, told
        own = equity.get(end)
        rows.append({"filed": filed, "end": end, EARNS: None if q["operating income"] is None else q["operating income"] / assets,
                     OWNERS: None if q["net income"] is None or own is None or own[2] <= 0 else q["net income"] / own[2],
                     CASH: None if q["cash"] is None or q["net income"] is None else (q["cash"] - q["net income"]) / assets, GROSS: None if q["gross profit"] is None else q["gross profit"] / assets})
    d = pd.DataFrame(rows, columns=["filed", "end", *THREE, GROSS]).astype(dict.fromkeys((*THREE, GROSS), float)).drop_duplicates("end").sort_values("end").reset_index(drop=True)
    if len(d):
        e = d["end"].map(_day).to_numpy(int)
        then = [next((i for i in range(k) if abs(e[k] - 365 - e[i]) <= NEAR), None) for k in range(len(d))]
        d[CHANGE] = [np.nan if i is None else d[EARNS].iloc[k] - d[EARNS].iloc[i] for k, i in enumerate(then)]
    else:
        d[CHANGE] = pd.Series(dtype=float)
    return d


def beside(trades: pd.DataFrame, companies: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Each trade with the newest quarter filed before its day, unless that ended more than OLD days ago."""
    told = pd.concat([d.assign(company=t) for t, d in companies.items() if len(d)], ignore_index=True)
    told = told.assign(at=pd.to_datetime(told["filed"])).sort_values(["at", "end"])
    d = trades[trades["reason"] != "END"].assign(company=lambda x: x["ticker"].str.replace("-", "."), at=lambda x: pd.to_datetime(x["date"])).sort_values("at")
    e = pd.merge_asof(d, told, on="at", by="company", allow_exact_matches=False)
    old = (pd.to_datetime(e["date"]) - pd.to_datetime(e["end"])).dt.days > OLD
    cols = [*THREE, GROSS, CHANGE]
    e.loc[old.fillna(True), cols] = np.nan
    e = e.dropna(subset=cols, how="all").sort_values(["date", "ticker"]).reset_index(drop=True)
    place = e.groupby("date")[list(THREE)].rank(pct=True)
    return e.assign(**{ALL: place.mean(axis=1).where(place.notna().sum(axis=1) >= AT_LEAST)})


# ── the reads ─────────────────────────────────────────────────────────────────

def cell(d: pd.DataFrame, by: str, looks: int) -> dict:
    f = dr.fifths(d, by)
    e = d.dropna(subset=[by])
    return {**en.cell(f, looks), "names and days": len(e), "names": int(e["ticker"].nunique()), "by year": {y: float(x.mean()) for y, x in f.groupby(f.index.str[:4])}}


def within_sector(d: pd.DataFrame, by: str) -> pd.Series:
    g = d.groupby(["date", "sector"])[by]
    return g.rank(pct=True).where(g.transform("count") >= SECTOR_NAMES)


def of_list(d: pd.DataFrame) -> dict:
    return {"from": d["date"].min(), "to": d["date"].max(), "a trade": float(d["pnl"].mean()), **{f"{k + 1}, {m}": cell(d, m, LOOKS) for k, m in enumerate((*THREE, ALL))},
            "beside: gross profit over assets": cell(d, GROSS, 1), "beside: all three, within the sector": cell(d.assign(own=within_sector(d, ALL)), "own", 1),
            "beside: all three, price's looks taken out": s5.without_price(d.assign(turned=-d[ALL]), "turned"), "beside: the change in a year": cell(d, CHANGE, 1)}


def answer(index: dict, ours: dict) -> str:
    def holds(k: str) -> bool:
        return index[k]["of the looks taken together"] >= 90 and ours[k]["odds of 100"] >= 60
    names = [f"{k + 1}, {m}" for k, m in enumerate((*THREE, ALL))]
    if holds(names[-1]):
        return "asked in the day's order, in books"
    one = [k for k in names[:-1] if holds(k)]
    return f"asked in the day's order, in books: {one}" if one else "discarded for trades of weeks"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, required=True, help="the tables with the days of a high VIX")
    ap.add_argument("--index", type=Path, required=True, help="the index's folder, for the companies' numbers and sectors")
    ap.add_argument("--fetch", action="store_true")
    a = ap.parse_args(argv)
    asked = numbers(a.index)
    if a.fetch:
        n = fetch(a.outdir / "facts", asked, ar.ask, PAUSE, lambda m: print(m, flush=True))
        print(f"{n} companies fetched, {len(asked)} asked for", flush=True)
        return 0
    companies = {t: of_company(json.loads((a.outdir / "facts" / f"{t}.json").read_text())) for t in asked}
    of = ia.sectors(a.index / "current.csv")
    index, ours = ia.table(a.high / "index", a.high / "s30")[0], dr.table(a.high / "s30")[0]
    lists = {INDEX: beside(index.assign(sector=index["ticker"].map(of)), companies), OURS: beside(ours, companies)}
    r = {k: of_list(d) for k, d in lists.items()}
    lacking = {INDEX: int(index["ticker"].nunique() - lists[INDEX]["ticker"].nunique()), OURS: int(ours["ticker"].nunique() - lists[OURS]["ticker"].nunique())}
    archive.write(a.outdir / "quality.json", {"the answer": answer(r[INDEX], r[OURS]), "names without a figure": lacking, "quarters told of": int(sum(len(d) for d in companies.values())), **r}, why=WHY)
    print("quality.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
