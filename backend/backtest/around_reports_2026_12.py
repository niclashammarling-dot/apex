"""S3: the days before and after a company's report, as trades, on every name of the index.

    venv/bin/python -u -m backend.backtest.around_reports_2026_12 OUTDIR --ours S30DIR --index INDEXDIR --reports REPORTS.json --fetch
    venv/bin/python -m backend.backtest.around_reports_2026_12 OUTDIR --ours S30DIR --index INDEXDIR --reports REPORTS.json    # around_reports.json
    venv/bin/python -m backend.backtest.around_reports_2026_12 OUTDIR --ours S30DIR --index INDEXDIR --reports REPORTS.json --rules    # earnings_rules.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s3-the-days-around-a-report-as-trades-preregistration.md.
A report is an 8-K with item 2.02 by the minute the SEC received it (data.sec.gov, one question a company and one more where its list is
long); our own list's are those fetched for the earnings cell (REPORTS.json, vault 2026-11-28). What a buyer knows is last year's day moved
52 weeks. The trades are S30's and the index's with the days of a high VIX (old_rules_2026_12 --high).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from bisect import bisect_left, bisect_right
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s3-the-days-around-a-report-as-trades-preregistration.md"
FILINGS = "https://data.sec.gov/submissions/{}"
WHO = {"User-Agent": "apex-research-probe/1.0"}   # generic; data.sec.gov answers it (measured 2026-11-23)
SINCE = "2015-01-01"
LAST = "2026-10-16"                          # the last day the trades reach
FROM = "2016-01-04"                          # the first day a report of the year before is known
YEAR_DAYS = 364                              # 52 weeks: the same weekday a year on
BEFORE = [3, 14]                             # days ahead of the report, the earnings cell's
COVERED = 400                                # days back within which a name must have reported to be compared at all
AFTER = [1, 10]                              # sessions behind the reaction day
MOVED = 0.03                                 # past SPY's move that day
APART = 7                                    # days: a second filing this soon belongs to the first
LOOKS = 3                                    # before, after a rise, after a fall
PAUSE = 0.25                                 # seconds between two questions
CLOSES = 960                                 # minutes into the day in New York: four in the afternoon


# ── the reports ───────────────────────────────────────────────────────────────

def results(page: dict) -> list[str]:
    """When each 8-K with item 2.02 was received, from one page of a company's filings."""
    return [t for form, items, t in zip(page["form"], page["items"], page["acceptanceDateTime"]) if form == "8-K" and "2.02" in (items or "").split(",")]


def ask(url: str) -> dict:
    import requests
    r = requests.get(url, headers=WHO, timeout=(5, 30))
    r.raise_for_status()
    return r.json()


def fetch(folder: Path, numbers: dict[str, int], get, pause: float, log) -> int:
    """Every company not stored yet; its older pages as far back as SINCE."""
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for ticker, cik in sorted(numbers.items()):
        path = folder / f"{ticker}.json"
        if path.exists():
            continue
        d = get(FILINGS.format(f"CIK{cik:010d}.json"))
        got = results(d["filings"]["recent"])
        for f in d["filings"]["files"]:
            if f["filingTo"] >= SINCE:
                time.sleep(pause)
                got += results(get(FILINGS.format(f["name"])))
        path.write_text(json.dumps({"company": d["name"], "received": sorted(got)}))
        n += 1
        if n % 100 == 0:
            log(f"{ticker}: {n} companies")
        time.sleep(pause)
    return n


def reaction(received: str, days: list[str]) -> str | None:
    """The first session that could answer a filing: that day's before the close, the next one's after it."""
    t = pd.Timestamp(received).tz_convert("America/New_York")
    day, late = t.date().isoformat(), t.hour * 60 + t.minute >= CLOSES
    k = bisect_right(days, day) if late else bisect_left(days, day)
    return days[k] if k < len(days) else None


def apart(found: list[str]) -> list[str]:
    """The reaction days, a second one within APART days of the first left out."""
    out: list[str] = []
    for d in sorted(set(found)):
        if not out or (pd.Timestamp(d) - pd.Timestamp(out[-1])).days > APART:
            out.append(d)
    return out


def events_of(folder: Path, days: list[str]) -> dict[str, list[str]]:
    out = {}
    for f in sorted(folder.glob("*.json")):
        got = [reaction(t, days) for t in json.loads(f.read_text())["received"] if t >= SINCE]
        out[f.stem] = apart([d for d in got if d])
    return out


def ours_of(reports: Path, days: list[str]) -> dict[str, list[str]]:
    """The earnings cell's own reports: before the open that day's, after the close the next session's, untimed that day's."""
    out = {}
    for t, rows in json.loads(reports.read_text())["reports"].items():
        got = [bisect_right(days, r["day"]) if r["when"] == "amc" else bisect_left(days, r["day"]) for r in rows if r["day"] >= SINCE]
        out[t] = apart([days[k] for k in got if k < len(days)])
    return out


# ── what is known on a day ────────────────────────────────────────────────────

def sessions() -> list[str]:
    from backend.market_calendar import _nyse_year
    return [d.isoformat() for y in range(int(SINCE[:4]), int(LAST[:4]) + 1) for d in _nyse_year(y)]


def around(trades: pd.DataFrame, events: dict[str, list[str]], days: list[str]) -> pd.DataFrame:
    """The trades of names that have reported within COVERED days, with where each day stands between two reports."""
    at = {d: k for k, d in enumerate(days)}
    d = trades[(trades["reason"] != "END") & (trades["date"] >= FROM) & (trades["date"] <= LAST) & trades["ticker"].isin(events)].reset_index(drop=True)
    day = pd.to_datetime(d["date"]).to_numpy().astype("datetime64[D]").astype(int)
    k = d["date"].map(at).to_numpy(int)
    cols = {c: np.full(len(d), np.nan) for c in ("expected in", "real in", "since", "days since", "last", "next")}
    for t, rows in d.groupby("ticker", sort=False).indices.items():
        e = np.array(events[t], dtype="datetime64[D]").astype(int)
        i = np.array([at[x] for x in events[t]], int)
        if not len(e):
            continue
        nxt, coming = np.searchsorted(i, k[rows], side="right"), np.searchsorted(e + YEAR_DAYS, day[rows], side="left")
        for r, a, b in zip(rows, nxt, coming):
            if b < len(e):
                cols["expected in"][r] = e[b] + YEAR_DAYS - day[r]
            if a < len(e):
                cols["real in"][r], cols["next"][r] = e[a] - day[r], i[a]
            if a > 0:
                cols["since"][r], cols["days since"][r], cols["last"][r] = k[r] - i[a - 1], day[r] - e[a - 1], i[a - 1]
    d = d.assign(k=k, **cols)
    return d[d["days since"] <= COVERED].reset_index(drop=True)


def with_reactions(d: pd.DataFrame, close: pd.DataFrame, spy: pd.Series, days: list[str]) -> pd.DataFrame:
    """The name's move on its last reaction day less SPY's, and what the trade had made at the last close before the next one."""
    c = close.reindex(days).ffill()
    over = (c.pct_change(fill_method=None)).sub(spy.reindex(days).pct_change(fill_method=None), axis=0)
    col = {t: j for j, t in enumerate(c.columns)}
    j = d["ticker"].map(col)
    known = j.notna().to_numpy()
    jj, last, k, nxt = (x.fillna(0).to_numpy(int) for x in (j, d["last"], d["k"], d["next"]))
    v, o = c.to_numpy(float), over.to_numpy(float)
    held = known & d["next"].notna().to_numpy() & (d["k"] + d["hold"] >= d["next"]).to_numpy()               # open at the close before the reaction day
    return d.assign(reaction=np.where(known & d["last"].notna(), o[last, jj], np.nan), early=np.where(held, v[np.maximum(nxt - 1, 0), jj] / v[k, jj] - 1, np.nan))


# ── the reads ─────────────────────────────────────────────────────────────────

def near(d: pd.DataFrame, by: str) -> pd.Series:
    return d[by].between(*BEFORE)


def against(d: pd.DataFrame, chosen: pd.Series, other: pd.Series, looks: int) -> dict:
    f = en.one_side(d, chosen, other)
    return {**en.cell(f, looks, d.loc[chosen, "pnl"].to_numpy(float)), "names and days": int(chosen.sum()), "by year": {y: float(x.mean()) for y, x in f.groupby(f.index.str[:4])}}


def without_price(d: pd.DataFrame, chosen: pd.Series) -> dict:
    price = [*dr.LOOKS, "volatility"]
    e, days, out = d.assign(chosen=chosen).dropna(subset=price), [], []
    for day, g in e.groupby("date"):
        x = np.column_stack([np.ones(len(g)), g["chosen"].to_numpy(float), g[price].rank(pct=True).to_numpy(float) - 0.5])
        if len(g) >= 2 * x.shape[1] and en.FEWEST <= x[:, 1].sum() <= len(g) - en.FEWEST:
            days.append(day)
            out.append(float(np.linalg.lstsq(x, g["pnl"].to_numpy(float), rcond=None)[0][1]))
    r = co._daily(pd.Series(out, index=days))
    return {**r, **od.of_trades(r, 1)}


def sold_before(d: pd.DataFrame) -> dict:
    """Of the trades open at the last close before the reaction day: sold there, less as they went."""
    e = d.dropna(subset=["early"])
    f = (e["early"] - e["pnl"]).groupby(e["date"]).mean()
    return {**en.cell(f, 1), "trades": len(e), "as they went": {"a trade": float(e["pnl"].mean()), **od.tail(e["pnl"].to_numpy(float))}, "sold before": {"a trade": float(e["early"].mean()), **od.tail(e["early"].to_numpy(float))},
            "of all trades": float(len(e) / len(d)), "by year": {y: float(x.mean()) for y, x in f.groupby(f.index.str[:4])}}


def of_list(d: pd.DataFrame) -> dict:
    soon, fresh = near(d, "expected in"), d["since"].between(*AFTER)
    rose, fell = fresh & (d["reaction"] >= MOVED), fresh & (d["reaction"] <= -MOVED)
    off = (d["expected in"] - d["real in"])[soon & d["real in"].between(-1, 40)].abs()
    return {"names and days": len(d), "names": int(d["ticker"].nunique()), "from": d["date"].min(), "to": d["date"].max(), "a trade": float(d["pnl"].mean()),
            "before: expected in 3 to 14 days": against(d, soon, ~soon, LOOKS), "after a rise": against(d, rose, ~fresh, LOOKS), "after a fall": against(d, fell, ~fresh, LOOKS),
            "sold before the report": sold_before(d), "beside: before the real day": against(d, near(d, "real in"), ~near(d, "real in"), 1),
            "beside: before, price's looks taken out": without_price(d, soon), "how far off the expected day is, in days": {"the middle": float(off.median()), "nine of ten within": float(off.quantile(0.9))}}


def the_rules(d: pd.DataFrame) -> dict:
    """Asked after the read (2026-12-23): the two rules both books record and stop nothing by. The blackout, nothing bought in the last two
    sessions before the reaction; the penalty, three to fourteen days before the report. Against the names that stand in neither."""
    ahead = d["next"] - d["k"]
    last, soon = ahead.between(1, 2), near(d, "real in")
    free = ~last & ~soon
    return {"names and days": len(d), "bought in the last two sessions before": against(d, last, free, 2), "bought 3 to 14 days before": against(d, soon & ~last, free, 2),
            "the others": {"a trade": float(d.loc[free, "pnl"].mean()), **od.tail(d.loc[free, "pnl"].to_numpy(float))}}


def closes_of(moves: pd.DataFrame) -> pd.DataFrame:
    return (1 + moves.fillna(0)).cumprod().where(moves.notna())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--ours", type=Path, required=True, help="S30's folder, with the days of a high VIX")
    ap.add_argument("--index", type=Path, required=True, help="the index's folder, with them")
    ap.add_argument("--reports", type=Path, required=True, help="the earnings cell's reports of our own list")
    ap.add_argument("--fetch", action="store_true", help="ask the SEC for the companies that are not stored")
    ap.add_argument("--rules", action="store_true", help="the blackout and the penalty both books keep in shadow")
    a = ap.parse_args(argv)
    days, index = sessions(), ia.table(a.index, a.ours)[0]
    if a.fetch:
        now = pd.read_csv(a.index / "current.csv").set_index("Symbol")["CIK"]
        asked = {t: int(now[t]) for t in sorted(set(index["ticker"])) if t in now.index}
        n = fetch(a.outdir / "filings", asked, ask, PAUSE, lambda m: print(m, flush=True))
        print(f"{n} companies fetched, {len(asked)} asked for, {index['ticker'].nunique() - len(asked)} names of the index without a number", flush=True)
        return 0
    spy = ht.spy_closes(a.outdir)
    bars = pd.read_parquet(a.index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    moves = dr.one_series([pd.read_parquet(a.ours / f"moves_{w}.parquet") for w in wh.RUNS])
    lists = {"the index outside our list": (index, events_of(a.outdir / "filings", days), bars), "our own list": (dr.table(a.ours)[0], ours_of(a.reports, days), closes_of(moves))}
    name, one = ("earnings_rules.json", the_rules) if a.rules else ("around_reports.json", of_list)
    archive.write(a.outdir / name, {k: one(with_reactions(around(t, e, days), c, spy, days)) for k, (t, e, c) in lists.items()}, why=WHY)
    print(f"{name} written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
