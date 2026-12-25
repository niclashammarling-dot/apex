"""S18: do new listings in a sector tell of its next months? The regime layer's fourth term, asked of 22 years.

    venv/bin/python -m backend.backtest.new_listings_2026_12 OUTDIR --inventory INVENTORY.json --high HIGHDIR          # new_listings.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-25-apex-s18-do-new-listings-in-a-sector-tell-of-its-next-months-
preregistration.md. INVENTORY.json is scripts/s18_ipo_inventory_2026_12.py's from 2001 (the SEC's final prospectuses, an issuer's first one; blank-
cheque companies apart, the sectors by live's own map). The sectors' moves are their funds', S30's stored ones; the trades demo's, HIGHDIR's.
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

WHY = "raw/notes/2026-12/2026-12-25-apex-s18-do-new-listings-in-a-sector-tell-of-its-next-months-preregistration.md"
SINCE, FIRST = "2001-01-01", "2004-01"       # the inventory's first day, and the first month with three years behind it
AS_LIVE, SHARE, YEAR = "1, as live had it", "2, the share against its own", "3, a year against its own"
LOOKS = (AS_LIVE, SHARE, YEAR)
MONTH, QUARTER, A_YEAR, THREE_YEARS = 30, 90, 365, 1095          # days
A_TENTH = 0.10                               # of the month's listings: the term's first step
THIRD = 1 / 3
AHEAD = {"1 month": 21, "3 months": 63, "6 months": 126, "12 months": 252}
TOGETHER = len(LOOKS) * len(AHEAD)
NEAREST = 12                                 # months a look is moved at least
LOTS = 2000
HALVES = {"2004 to 2014": ("2004", "2014"), "2015 to 2026": ("2015", "2026")}
SURE, SAME_WAY = 90, 60
INDEX, OURS = "the index outside our list", "our own list"


def listed(events: list[dict], sectors: list[str]) -> pd.DataFrame:
    """Every day since SINCE and how many companies of each sector were listed on it."""
    d = pd.DataFrame([(e["file_date"], e["sector"]) for e in events if e["kind"] == "ipo" and e["sector"] in sectors], columns=["day", "sector"])
    x = pd.crosstab(d["day"], d["sector"]) if len(d) else pd.DataFrame()
    end = max(d["day"].max() if len(d) else SINCE, "2026-10-31")
    return x.reindex(index=pd.date_range(SINCE, end).strftime("%Y-%m-%d"), columns=sectors).fillna(0.0)


def month_ends(days: list[str]) -> list[str]:
    s = pd.Series(days)
    return [d for d in s.groupby(s.str[:7]).max() if d[:7] >= FIRST]


def looks_at(x: pd.DataFrame, when: list[str]) -> dict[str, pd.DataFrame]:
    """Each look on the listings filed before the day."""
    def last(n: int, back: int = 0) -> pd.DataFrame:
        return x.rolling(n, min_periods=1).sum().shift(1 + back).reindex(when)
    m, q, y = last(MONTH), last(QUARTER), last(A_YEAR)
    all_m = m.sum(axis=1)
    live = pd.DataFrame(np.where(m.div(all_m, axis=0) >= A_TENTH, 1.0, np.where(m == 0, -1.0, 0.0)), index=m.index, columns=m.columns).where(all_m > 0)
    own = last(THREE_YEARS, QUARTER)
    share = q.div(q.sum(axis=1).replace(0, np.nan), axis=0) - own.div(own.sum(axis=1).replace(0, np.nan), axis=0)
    return {AS_LIVE: live, SHARE: share, YEAR: np.log((y + 1) / (last(THREE_YEARS, A_YEAR) / 3 + 1))}


def ahead(close: pd.DataFrame, when: list[str], n: int) -> pd.DataFrame:
    """What each fund does over the `n` sessions after the day, less the mean of all the funds there are."""
    r = (close.shift(-n) / close - 1).reindex(when)
    return r.sub(r.mean(axis=1), axis=0)


def spread(look: np.ndarray, value: np.ndarray, sides: bool) -> np.ndarray:
    """Month by month the sectors with the most less those with the least; a month without both is nothing."""
    a = np.where(np.isnan(value), np.nan, look)
    if sides:
        good, bad = a > 0, a < 0
    else:
        p = pd.DataFrame(a).rank(axis=1, pct=True).to_numpy()
        good, bad = p > 1 - THIRD, p <= THIRD
    k, m, v = good.sum(axis=1), bad.sum(axis=1), np.nan_to_num(value)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where((k > 0) & (m > 0), (v * good).sum(axis=1) / k - (v * bad).sum(axis=1) / m, np.nan)


def cell(look: pd.DataFrame, value: pd.DataFrame, sides: bool, lots: int = LOTS) -> dict:
    """The look's lead a month, held against itself moved in time and against the sectors' listings dealt out among them."""
    a, v = look.to_numpy(float), value.to_numpy(float)
    f = pd.Series(spread(a, v, sides), index=look.index)
    known = f.dropna()
    if len(known) < 2 * NEAREST:
        return {"months": len(known)}
    lead = float(known.mean())
    moved = np.array([np.nanmean(spread(np.roll(a, s, axis=0), v, sides)) for s in range(NEAREST, len(a) - NEAREST + 1)])
    rng = np.random.default_rng(LOTS)
    dealt = np.array([np.nanmean(spread(a[:, rng.permutation(a.shape[1])], v, sides)) for _ in range(lots)])
    odds = [100 * float(np.mean(x < lead)) for x in (moved, dealt)]
    both = min(odds) if lead > 0 else max(odds)                              # the lower of the two for a rise, the higher for a fall
    r = wh.mean_ci(known.to_numpy(float), known.index.str[:4].to_numpy(str))
    return {"months": len(known), "lead": lead, "ci95": r["ci95"], "sees": r["sees"], "odds of 100": round(both, 1), "after the looks": round(max(0.0, 100 - TOGETHER * (100 - both)) if lead > 0 else min(100.0, TOGETHER * both), 1),
            "moved in time": round(odds[0], 1), "dealt among the sectors": round(odds[1], 1), "in each half": {h: float(known[(known.index >= x) & (known.index < str(int(y) + 1))].mean()) for h, (x, y) in HALVES.items()}}


def on_trades(d: pd.DataFrame, look: pd.DataFrame) -> dict:
    """Demo's trades in the third of the sectors with the most against its own, less those in the third with the least; what stood at the
    month's end before the day."""
    p = look.rank(axis=1, pct=True)
    side = pd.DataFrame(np.where(p > 1 - THIRD, 1.0, np.where(p <= THIRD, -1.0, 0.0)), index=look.index, columns=look.columns).stack().rename("side").reset_index().set_axis(["month's end", "sector", "side"], axis=1)
    ends = np.array(sorted(look.index))
    e = d.dropna(subset=["sector"])
    k = np.searchsorted(ends, e["date"].to_numpy(str), side="left") - 1
    e = e[k >= 0].assign(**{"month's end": ends[k[k >= 0]]}).merge(side, on=["month's end", "sector"])
    f = en.one_side(e, e["side"] > 0, e["side"] < 0)
    return {**en.cell(f, 1), "names and days": len(e)}


def the_market(x: pd.DataFrame, spy: pd.Series, when: list[str]) -> dict:
    """Beside it: the whole market's listings over a quarter against its own three years, and what SPY did after."""
    n = x.sum(axis=1)
    heat = np.log((n.rolling(QUARTER).sum().shift(1) + 1) / (n.rolling(THREE_YEARS, min_periods=2 * A_YEAR).sum().shift(1 + QUARTER) * QUARTER / THREE_YEARS + 1)).reindex(when)
    out = {}
    for name in ("3 months", "12 months"):
        r = (spy.shift(-AHEAD[name]) / spy - 1).reindex(when)
        d = pd.DataFrame({"heat": heat, "after": r}).dropna()
        p = d["heat"].rank(pct=True)
        out[name] = {"months": len(d), "after the busiest third": float(d.loc[p > 1 - THIRD, "after"].mean()), "after the quietest third": float(d.loc[p <= THIRD, "after"].mean()), "rank correlation": float(p.corr(d["after"].rank()))}
    return out


def answer(cells: dict[str, dict[str, dict]], trades: dict[str, dict]) -> str:
    stands, alone = [], []
    for k, by in cells.items():
        for h, c in by.items():
            if "lead" not in c:
                continue
            up, half = c["lead"] > 0, list(c["in each half"].values())
            after, same = c["after the looks"], len({v > 0 for v in half}) == 1
            t = trades[INDEX].get("odds of 100", 50)
            if (after >= SURE if up else after <= 100 - SURE) and same and (t >= SAME_WAY if up else t <= 100 - SAME_WAY):
                stands.append(f"{k}, {h}, {'more is better' if up else 'more is worse'}")
            elif c["odds of 100"] >= SURE if up else c["odds of 100"] <= 100 - SURE:
                alone.append(f"{k}, {h}, {'more is better' if up else 'more is worse'}")
    return f"asked in whole books: {stands}" if stands else f"asked once of the unread quarter's months: {alone}" if alone else "discarded: the term stays at 1.0"


def read(outdir: Path, inventory: Path, high: Path) -> dict:
    s30 = high / "s30"
    fund = json.loads((s30 / "runs_IS.json").read_text())["sector_etf"]
    moves = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    sectors = [s for s in sorted(fund) if fund[s] in moves]
    close = (1 + moves[[fund[s] for s in sectors]].set_axis(sectors, axis=1).fillna(0)).cumprod().where(moves[[fund[s] for s in sectors]].set_axis(sectors, axis=1).notna())
    events = json.loads(inventory.read_text())["events"]
    x, when = listed(events, sectors), month_ends(list(close.index))
    looks = looks_at(x, when)
    cells = {k: {h: cell(v, ahead(close, when, n), k == AS_LIVE) for h, n in AHEAD.items()} for k, v in looks.items()}
    of = ia.sectors(high / "index" / "current.csv")
    now, ours = ia.table(high / "index", s30)[0], dr.table(s30)[0]
    trades = {INDEX: on_trades(now[now["reason"] != "END"].assign(sector=lambda d: d["ticker"].map(of)), looks[SHARE]), OURS: on_trades(ours[(ours["reason"] != "END") & (ours["date"] >= FIRST)], looks[SHARE])}
    whole = x.sum()
    return {"the answer": answer(cells, trades), "listings": int(whole.sum()), "from": SINCE, "months": len(when), "sectors": {s: int(v) for s, v in whole.items()},
            "each sector's share": {s: float(v) for s, v in (whole / whole.sum()).items()}, "the sectors' funds, points": cells, "demo's trades, look 2": trades, "beside: the whole market": the_market(x, ht.spy_closes(outdir), when)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--inventory", type=Path, required=True)
    ap.add_argument("--high", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    archive.write(a.outdir / "new_listings.json", read(a.outdir, a.inventory, a.high), why=WHY)
    print("new_listings.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
