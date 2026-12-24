"""S45, part 2: a trade held past its own exit after a company's report: at least so many sessions?

    venv/bin/python -m backend.backtest.past_reports_2026_12 OUTDIR --ours S30DIR --index INDEXDIR --reports REPORTS.json --filings FILINGS     # past_reports.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-
preregistration.md § Part 2. The trades, the reports and the days are after_reports_2026_12's (S45). A trade that ends by its target, its lock
or its time so soon after the market's answer is held to the close of that session instead, with the stop loss alone in force.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import after_reports_2026_12 as af
from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-preregistration.md"
AT_LEAST = [5, 10, 20]                       # sessions after the day the market answers
STOP = 0.08                                  # demo's stop loss
OURS, INDEX = af.OURS, af.INDEX


def longer(e: pd.DataFrame, v: np.ndarray, j: np.ndarray, h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(what each trade makes, how long it lasts, whether it was held longer) with at least `h` sessions after the answer. `v`: closes,
    sessions x names; `j`: each trade's column."""
    k, end = e["k"].to_numpy(int), (e["k"] + e["hold"]).to_numpy(int)
    at = e["next"].to_numpy(int) + h
    held = (end <= at) & (at < len(v)) & (e["reason"] != "SL").to_numpy()
    pnl, hold = e["pnl"].to_numpy(float).copy(), e["hold"].to_numpy(int).copy()
    for n in np.flatnonzero(held):
        path = v[end[n]:at[n] + 1, j[n]] / v[k[n], j[n]] - 1
        stopped = np.flatnonzero(path <= -STOP)
        m = int(stopped[0]) if len(stopped) else len(path) - 1
        if np.isnan(path[m]):
            held[n] = False
            continue
        pnl[n], hold[n] = path[m], end[n] + m - k[n]
    return pnl, hold, held


def a_day_more(pnl: np.ndarray, was: np.ndarray, hold: np.ndarray, lasted: np.ndarray, held: np.ndarray) -> pd.DataFrame:
    """What the sessions past a trade's own exit earned, and how many they were."""
    return pd.DataFrame({"earned": (pnl - was)[held], "sessions": (hold - lasted)[held]})


def beside_the_others(after: pd.DataFrame, others: pd.DataFrame) -> dict:
    """What a session past the exit earns after a report and without one, whole months drawn; `month` in both."""
    codes = np.unique(np.r_[after["month"], others["month"]], return_inverse=True)[1]
    W, n = wh.month_draws(codes)[1], len(after)
    k = W.shape[1]

    def rate(d: pd.DataFrame, c: np.ndarray, w: np.ndarray) -> np.ndarray:
        return (w @ np.bincount(c, d["earned"], k)) / np.maximum(w @ np.bincount(c, d["sessions"], k), 1)
    one = np.ones((1, k))
    drawn = rate(after, codes[:n], W) - rate(others, codes[n:], W)
    return {"after a report": float(rate(after, codes[:n], one)[0]), "without one": float(rate(others, codes[n:], one)[0]), "trades without one": len(others),
            "odds of 100 the report's is more": round(100 * float((drawn > 0).mean())), "ci95": [float(v) for v in np.percentile(drawn, [2.5, 97.5])]}


def without_a_report(d: pd.DataFrame, v: np.ndarray, col: dict[str, int], more: int) -> pd.DataFrame:
    """The trades with no report from the purchase to `more` sessions past their own exit, held those sessions longer the same way."""
    end = d["k"] + d["hold"]
    e = d[(d["reason"] != "END") & (d["next"].isna() | (d["next"] > end + more)) & d["ticker"].isin(col)].reset_index(drop=True)
    e = e.assign(next=(e["k"] + e["hold"]).astype(float))
    pnl, hold, held = longer(e, v, e["ticker"].map(col).to_numpy(int), more)
    return a_day_more(pnl, e["pnl"].to_numpy(float), hold, e["hold"].to_numpy(int), held).assign(month=e["date"].str[:7].to_numpy()[held])


def of_list(d: pd.DataFrame, close: pd.DataFrame, days: list[str]) -> dict:
    c = close.reindex(days).ffill()
    col = {t: n for n, t in enumerate(c.columns)}
    e = d[d["early"].notna() & (d["reason"] != "END")].reset_index(drop=True)
    j, v, was, lasted = e["ticker"].map(col).to_numpy(int), c.to_numpy(float), e["pnl"].to_numpy(float), e["hold"].to_numpy(float)
    out = {"trades": len(e), "as they went": {"a trade": float(was.mean()), "sessions held": float(lasted.mean()), "a day held": float(was.sum() / lasted.sum()), "worst twentieth": od.tail(was)["worst twentieth"]}}
    for h in AT_LEAST:
        pnl, hold, held = longer(e, v, j, h)
        f = pd.Series(pnl - was).groupby(e["date"]).mean()
        after = a_day_more(pnl, was, hold, lasted, held).assign(month=e["date"].str[:7].to_numpy()[held])
        more = max(1, round(float(after["sessions"].mean()))) if len(after) else 1
        out[f"at least {h} sessions after"] = {**en.cell(f, len(AT_LEAST)), "held longer, of all": float(held.mean()), "a trade": float(pnl.mean()), "sessions held": float(hold.mean()), "a day held": float(pnl.sum() / hold.sum()),
                                               "of those held longer, more a trade": float((pnl - was)[held].mean()) if held.any() else None, "worst twentieth": od.tail(pnl)["worst twentieth"],
                                               f"beside: a session past the exit, against {more} more of trades without a report": beside_the_others(after, without_a_report(d, v, col, more)) if len(after) else None}
    return out


def answer(index: dict, ours: dict) -> str:
    good = [h for h in AT_LEAST if index[f"at least {h} sessions after"]["of the looks taken together"] >= 90 and ours[f"at least {h} sessions after"]["odds of 100"] >= 60]
    return f"the exits are held back {good} sessions after a report, in a book of its own" if good else "the trade's own exit decides, on both sides of it: neither sooner nor later"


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
    lists = {INDEX: (ia.table(a.index, a.ours)[0], ar.events_of(a.filings, days), bars[bars.index <= ar.LAST]), OURS: (dr.table(a.ours)[0], ar.ours_of(a.reports, days), ar.closes_of(moves))}
    r = {k: of_list(ar.with_reactions(ar.around(t, e, days), c, spy, days), c, days) for k, (t, e, c) in lists.items()}
    archive.write(a.outdir / "past_reports.json", {"the answer": answer(r[INDEX], r[OURS]), **r}, why=WHY)
    print("past_reports.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
