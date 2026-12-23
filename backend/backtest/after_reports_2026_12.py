"""S45: after a company's report: how long a trade held through it is to be kept, whether the answer goes on, and a report inside the trade's life.

    venv/bin/python -m backend.backtest.after_reports_2026_12 OUTDIR --ours S30DIR --index INDEXDIR --reports REPORTS.json --filings FILINGS     # after_reports.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-
preregistration.md. The reports and the days between them are around_reports_2026_12's (S3): FILINGS the SEC's 8-Ks by company, REPORTS.json
our own list's; both tables of trades with the days of a high VIX.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-preregistration.md"
SOLD_AFTER = [0, 1, 3, 5, 10]                # sessions after the day the market answers
ON = [21, 63]                                # sessions the answer is followed
INSIDE = [1, 25]                             # days ahead of the report, as last year's day tells it
OURS, INDEX = "our own list", "the index outside our list"


def held_through(d: pd.DataFrame, close: pd.DataFrame, days: list[str]) -> dict:
    """The trades open at the last close before a report: sold so many sessions after the market's answer, unless they had ended by then,
    less as they went."""
    c = close.reindex(days).ffill()
    col = {t: j for j, t in enumerate(c.columns)}
    e = d[d["early"].notna()]
    j, k, nxt = e["ticker"].map(col).to_numpy(int), e["k"].to_numpy(int), e["next"].to_numpy(int)
    v, over = c.to_numpy(float), e["pnl"].to_numpy(float)
    out = {"trades": len(e), "of all trades": float(len(e) / len(d)), "as they went": {"a trade": float(over.mean()), **od.tail(over)}}
    for h in SOLD_AFTER:
        at = np.minimum(nxt + h, len(days) - 1)
        there = np.where(k + e["hold"].to_numpy(int) <= at, over, v[at, j] / v[k, j] - 1)
        f = pd.Series(there - over, index=e.index).groupby(e["date"]).mean()
        out[f"sold {h} sessions after"] = {**en.cell(f, len(SOLD_AFTER)), "still held then": float((k + e["hold"].to_numpy(int) > at).mean()), "a trade": float(there.mean()), "worst twentieth": od.tail(there)["worst twentieth"]}
    return out


def goes_on(events: dict[str, list[str]], close: pd.DataFrame, spy: pd.Series, days: list[str], names: set[tuple[str, str]]) -> dict:
    """The names that rose MOVED beyond SPY on the day the market answered less those that fell as much, from the close of the day after.
    `names`: (name, day) that may be read, the members' own."""
    c = close.reindex(days).ffill()
    over = c.pct_change(fill_method=None).sub(spy.reindex(days).pct_change(fill_method=None), axis=0)
    at, col, rows = {d: k for k, d in enumerate(days)}, {t: j for j, t in enumerate(c.columns)}, []
    v, o = c.to_numpy(float), over.to_numpy(float)
    for t, found in events.items():
        if t not in col:
            continue
        for d in found:
            k = at[d] + 1
            if k < len(days) and (t, days[k]) in names and abs(o[k - 1, col[t]]) >= ar.MOVED:
                rows.append((days[k], t, o[k - 1, col[t]] > 0, *(v[k + h, col[t]] / v[k, col[t]] - 1 if k + h < len(days) else np.nan for h in ON)))
    e = pd.DataFrame(rows, columns=["date", "ticker", "rose", *(f"next {h}" for h in ON)])
    out: dict = {"reports": len(e), "of them rises": float(e["rose"].mean())}
    for h in ON:
        x = e.dropna(subset=[f"next {h}"])
        out[f"{h} sessions"] = {**en.cell(en.one_side(x, x["rose"], value=f"next {h}"), len(ON)), "after a rise": float(x.loc[x["rose"], f"next {h}"].mean()), "after a fall": float(x.loc[~x["rose"], f"next {h}"].mean())}
    return out


def of_list(d: pd.DataFrame, events: dict[str, list[str]], close: pd.DataFrame, spy: pd.Series, days: list[str]) -> dict:
    soon = d["expected in"].between(*INSIDE)
    return {"names and days": len(d), "names": int(d["ticker"].nunique()), "from": d["date"].min(), "to": d["date"].max(), "1, held through": held_through(d, close, days),
            "2, the answer goes on": goes_on(events, close, spy, days, set(zip(d["ticker"], d["date"]))), "3, a report inside the trade's life": ar.against(d, soon, ~soon, 1)}


def answer(index: dict, ours: dict) -> dict[str, str]:
    def holds(i: dict, o: dict) -> bool:
        return i["of the looks taken together"] >= 90 and o["odds of 100"] >= 60
    a = [h for h in SOLD_AFTER if holds(index["1, held through"][f"sold {h} sessions after"], ours["1, held through"][f"sold {h} sessions after"])]
    far = f"{ON[-1]} sessions"
    drift = index["2, the answer goes on"][far]["of the looks taken together"] >= 90 and ours["2, the answer goes on"][far]["mean"] > 0
    three = "3, a report inside the trade's life"
    return {"1": f"an exit in a book: {a} sessions after" if a else "held as now, until its own exits", "2": "goes with the longer hold" if drift else "discarded", "3": "into the order, in books" if holds(index[three], ours[three]) else "discarded"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--ours", type=Path, required=True, help="S30's folder, with the days of a high VIX")
    ap.add_argument("--index", type=Path, required=True, help="the index's folder, with them")
    ap.add_argument("--reports", type=Path, required=True, help="our own list's reports")
    ap.add_argument("--filings", type=Path, required=True, help="the index's, by company")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    days, spy = ar.sessions(), ht.spy_closes(a.outdir)
    bars = pd.read_parquet(a.index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    moves = dr.one_series([pd.read_parquet(a.ours / f"moves_{w}.parquet") for w in wh.RUNS])
    lists = {INDEX: (ia.table(a.index, a.ours)[0], ar.events_of(a.filings, days), bars), OURS: (dr.table(a.ours)[0], ar.ours_of(a.reports, days), ar.closes_of(moves))}
    r = {k: of_list(ar.with_reactions(ar.around(t, e, days), c, spy, days), e, c, spy, days) for k, (t, e, c) in lists.items()}
    archive.write(a.outdir / "after_reports.json", {"the answers": answer(r[INDEX], r[OURS]), **r}, why=WHY)
    print("after_reports.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
