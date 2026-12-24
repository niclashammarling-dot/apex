"""S46: what pays over a quarter, on names nobody picked: the first question of a hold of months.

    venv/bin/python -m backend.backtest.quarter_2026_12 OUTDIR --high HIGHDIR --index INDEXDIR --early S39DIR --sales SALESDIR --facts FACTS --filings FILINGS --reports REPORTS.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s46-what-pays-over-a-quarter-on-names-nobody-picked-
preregistration.md. HIGHDIR holds both lists' names and days, S39DIR and SALESDIR the short sales, FACTS the SEC's figures by company
(quality_2026_12), FILINGS and REPORTS.json the reports (around_reports_2026_12). Writes quarter.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import quality_2026_12 as qu
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import short_years_2026_12 as sy
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s46-what-pays-over-a-quarter-on-names-nobody-picked-preregistration.md"
QUARTER = 63                                 # sessions
BESIDE = [21, 126]                           # sessions look 6 is read over too
FRESH = 63                                   # sessions the market's answer to a report is kept
AT_LEAST = 3                                 # of the five looks
LOOKS = 5
FROM = "2010-01-04"                          # our own list: from here all five can be known
NEAR, FAR, SHORT, SOUND, ANSWER = "1, two to six months", "2, seven to twelve months", "3, the least sold short", "4, quality", "5, the answer to the last report"
FIVE = (NEAR, FAR, SHORT, SOUND, ANSWER)
ALL = "6, all of them"
OURS, INDEX = "our own list", "the index outside our list"


def ahead(close: pd.DataFrame, h: int) -> pd.DataFrame:
    """Each name's own move over the next `h` sessions. One that leaves the market earns to its last close and nothing after it; one whose
    trading was stopped is worth nothing. A window that the data's own end cuts is not told."""
    last = close.apply(lambda s: s.last_valid_index())
    held = close.ffill()
    for t in ia.STOPPED & set(close.columns):
        held.loc[held.index > last[t], t] = wd.NOTHING
    return (held.shift(-h) / close - 1).where(close.notna())


def long(x: pd.DataFrame, name: str) -> pd.DataFrame:
    out = x.stack().rename(name)
    out.index.names = ["date", "ticker"]
    return out.reset_index()


def known(d: pd.DataFrame, season: pd.DataFrame, companies: dict[str, pd.DataFrame], events: dict[str, list[str]], close: pd.DataFrame, spy: pd.Series, days: list[str]) -> pd.DataFrame:
    """Name and day with the five looks, each turned so that the higher is the good side, and the mean of its places in them."""
    e = d.assign(reason="held", **{NEAR: d["2 to 6 months"], FAR: d["7 to 12 months"]})
    e = e.assign(name=s5.plain(e["ticker"]).to_numpy()).merge(su.long(-season, SHORT), on=["date", "name"], how="left")
    sound = qu.beside(e, companies)[["date", "ticker", qu.ALL]].rename(columns={qu.ALL: SOUND})
    told = ar.with_reactions(ar.around(e, events, days), close, spy, days)
    answer = told.assign(**{ANSWER: told["reaction"].where(told["since"] <= FRESH)})[["date", "ticker", ANSWER]]
    e = e.merge(sound, on=["date", "ticker"], how="left").merge(answer, on=["date", "ticker"], how="left")
    place = e.groupby("date")[list(FIVE)].rank(pct=True)
    return e.assign(**{ALL: place.mean(axis=1).where(place.notna().sum(axis=1) >= AT_LEAST)})


def cell(e: pd.DataFrame, look: str, h: int, looks: int) -> dict:
    """The highest fifth of the day less the lowest over the next `h` sessions, whole quarters drawn."""
    f = dr.fifths(e, look, f"next {h}")
    r = wh.mean_ci(f.to_numpy(float), su.quarter(pd.Series(f.index)).to_numpy(str))
    x = e.dropna(subset=[look, f"next {h}"])
    place = x.groupby("date")[look].rank(pct=True)
    best = float(x[place > 1 - dr.FIFTH].groupby("date")[f"next {h}"].mean().mean())
    return {**od.of_trades(r, looks), "ci95": r["ci95"], "sees": r["sees"], "days": len(f), "quarters": int(su.quarter(pd.Series(f.index)).nunique()), "names": int(x["ticker"].nunique()),
            "the best fifth": best, "a day held": best / h, "any name": float(x.groupby("date")[f"next {h}"].mean().mean()), "by year": {y: float(v.mean()) for y, v in f.groupby(f.index.str[:4])}}


def of_list(e: pd.DataFrame) -> dict:
    return {"names and days": len(e), "from": e["date"].min(), "to": e["date"].max(), **{k: cell(e, k, QUARTER, LOOKS) for k in FIVE}, ALL: cell(e, ALL, QUARTER, 1),
            **{f"beside: all of them, {h} sessions": cell(e, ALL, h, 1) for h in BESIDE}}


def answer(index: dict, ours: dict) -> str:
    if index[ALL]["odds of 100"] >= 90 and ours[ALL]["odds of 100"] >= 60:
        return "a hold of 63 sessions in that order goes into books"
    one = [k for k in FIVE if index[k]["of the looks taken together"] >= 90 and ours[k]["odds of 100"] >= 60]
    return f"a hold of 63 sessions by {one} goes into books" if one else "no hold of months is built"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("high", "index", "early", "sales", "facts", "filings", "reports"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    days, spy = ar.sessions(), ht.spy_closes(a.outdir)
    season = su.share(*su.daily([(a.early / "sales", sy.sessions()[:-sy.BOTH]), (a.sales, s5.sessions())]), su.SEASON)
    companies = {f.stem: qu.of_company(json.loads(f.read_text())) for f in sorted(a.facts.glob("*.json"))}
    bars = pd.read_parquet(a.index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    closes = ar.closes_of(dr.one_series([pd.read_parquet(a.high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS]))
    ours = dr.table(a.high / "s30", unfinished=True)[0]
    lists = {INDEX: (ia.table(a.high / "index", a.high / "s30")[0], bars[bars.index <= ar.LAST], ar.events_of(a.filings, days)),
             OURS: (ours[ours["date"] >= FROM], closes, ar.ours_of(a.reports, days))}
    out = {}
    for name, (d, close, events) in lists.items():
        e = known(d.drop(columns=[c for c in d if c.startswith("next ")]).reset_index(drop=True), season, companies, events, close, spy, days)
        for h in (QUARTER, *BESIDE):
            e = e.merge(long(ahead(close, h), f"next {h}"), on=["date", "ticker"], how="left")
        out[name] = of_list(e)
    archive.write(a.outdir / "quarter.json", {"the answer": answer(out[INDEX], out[OURS]), **out}, why=WHY)
    print("quarter.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
