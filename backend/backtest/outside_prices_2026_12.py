"""S32: how much money is out from the state of the market, and which sector from what is not price (R229, Niclas 2026-12-23: "kan vi
kombinera a och b? … Oavsett så testa").

    venv/bin/python -m backend.backtest.outside_prices_2026_12 OUTDIR --s30 S30DIR --fetch               # five series, St. Louis Fed
    venv/bin/python -u -m backend.backtest.outside_prices_2026_12 OUTDIR --s30 S30DIR [--workers 3]      # ten arms, six windows, five draws
    venv/bin/python -m backend.backtest.outside_prices_2026_12 OUTDIR --s30 S30DIR --read                # outside_prices.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s32-how-much-and-which-sector-from-what-is-not-
price-preregistration.md. Every series is used as late as it is published.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import unread
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s32-how-much-and-which-sector-from-what-is-not-price-preregistration.md"
FROM = "1995-01-01"
RATE, CURVE, SPREAD, DOLLAR, OIL = "rate", "curve", "spread", "dollar", "oil"
SERIES = {RATE: ["DGS10"], CURVE: ["T10Y2Y"], SPREAD: ["BAA10Y"], DOLLAR: ["DTWEXM", "DTWEXBGS"], OIL: ["DCOILWTICO"]}
LATE = {"rate": 2, "curve": 2, "spread": 2, "dollar": 7, "oil": 7}                # sessions after its day a figure is used
OVER, OWN_SPREAD, YEAR = 63, 756, 252
SPLICE = "2006-01-02"                                                     # the broad dollar's first day; the major currencies' index before
#                       rate curve spread dollar oil
SIGNS = {"Energy": [1, 1, -1, -1, 1], "Materials": [1, 1, -1, -1, 1], "Industrials": [1, 1, -1, -1, 0], "Financials": [1, 1, -1, 0, 0],
         "Technology": [-1, 0, -1, -1, 0], "Semiconductors": [-1, 0, -1, -1, 0], "Communication": [-1, 0, -1, -1, 0],
         "ConsumerDisc": [0, 1, -1, 1, -1], "ConsumerStaples": [-1, -1, 1, -1, -1], "Utilities": [-1, -1, 1, 0, 0], "RealEstate": [-1, 0, -1, 0, 0],
         "Healthcare": [0, -1, 1, 0, 0], "Transportation": [1, 1, -1, 0, -1], "Homebuilders": [-1, 0, -1, 0, 0], "Defense": [0, 0, 1, 0, 0]}
RIDGE = 0.1                                                               # of the days fitted
THIRD = 1 / 3
FEWEST = 3                                                                # names a sector needs on a day
MONDAY, VIX_WAY = "as Monday", "VIX"
WAYS = [MONDAY, "full", VIX_WAY, "VIX and the average", "the spread", "all three"]
BY_BOOK, BY_YEARS = "by the book", "by the years before"
ARMS = {**{w: (w, None) for w in WAYS}, **{f"{w}, sectors {b}": (w, b) for w in (MONDAY, VIX_WAY) for b in (BY_BOOK, BY_YEARS)}}

_SHARED: dict = {}


# ── what may be seen ──────────────────────────────────────────────────────────

def fetch(outdir: Path, get=None) -> pd.DataFrame:
    """The files as published, one column a series, on their own days."""
    def plain(name: str) -> bytes:
        with urllib.request.urlopen(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={name}&cosd={FROM}&coed={unread.until()}", timeout=60) as r:
            return r.read()
    get = get or plain
    out = {}
    for name in [n for names in SERIES.values() for n in names]:
        x = pd.read_csv(io.BytesIO(get(name)), index_col=0, na_values=["."])
        out[name] = pd.to_numeric(x.iloc[:, 0], errors="coerce").dropna()
        if not len(out[name]):
            raise ValueError(f"{name}: no figures in the file")
    t = pd.DataFrame(out).sort_index()
    t.index = t.index.astype(str)
    t.to_parquet(outdir / "series.parquet")
    (outdir / "series.json").write_text(json.dumps(archive.producer(WHY)))
    return t


def levels(raw: pd.DataFrame) -> pd.DataFrame:
    """The five series on every weekday: rate, curve and spread in points, the dollar and oil in logs, the dollar's two indexes joined
    by their daily moves."""
    days = pd.bdate_range(raw.index[0], raw.index[-1]).strftime("%Y-%m-%d")
    x = raw.reindex(raw.index.union(days)).ffill().reindex(days)
    first, broad = (np.log(x[n]).diff() for n in SERIES[DOLLAR])
    return pd.DataFrame({RATE: x["DGS10"], CURVE: x["T10Y2Y"], SPREAD: x["BAA10Y"], OIL: np.log(x["DCOILWTICO"].clip(lower=1.0)),
                         DOLLAR: first.where(first.index < SPLICE, broad).fillna(0.0).cumsum()})[list(SERIES)]


def known(raw: pd.DataFrame, sessions: list[str]) -> tuple[pd.DataFrame, pd.Series]:
    """(per session the five changes over OVER weekdays in units of their own spread, whether the credit spread is over its year's mean),
    each figure LATE sessions old."""
    x = levels(raw)
    change = x.diff(OVER)
    z = change / change.rolling(OWN_SPREAD, min_periods=OWN_SPREAD).std()
    z = pd.DataFrame({k: z[k].shift(LATE[k]) for k in z})
    wide = (x[SPREAD] > x[SPREAD].rolling(YEAR).mean()).where(x[SPREAD].rolling(YEAR).mean().notna()).astype(float).shift(LATE[SPREAD])
    both = z.assign(wide=wide)
    both = both.reindex(both.index.union(sessions)).ffill().reindex(sessions)
    return both[list(SERIES)], both["wide"] > 0


# ── which sector ──────────────────────────────────────────────────────────────

def by_book(z: pd.DataFrame) -> pd.DataFrame:
    """Sessions x sectors: the changes with the signs written before."""
    return pd.DataFrame(z.to_numpy(float) @ np.array([SIGNS[s] for s in SIGNS], float).T, index=z.index, columns=list(SIGNS))


def sector_days(d: pd.DataFrame, value: str = "pnl") -> pd.DataFrame:
    """Days x sectors: the mean of a sector's names, where it has FEWEST of them."""
    g = d.dropna(subset=[value]).groupby(["date", "sector"])[value].agg(["mean", "size"])
    return g.loc[g["size"] >= FEWEST, "mean"].unstack()


def by_years(z: pd.DataFrame, trades: pd.DataFrame) -> pd.DataFrame:
    """The same from weights fitted, sector by sector, on the lead over the day's mean in the years before each window."""
    lead = trades.sub(trades.mean(axis=1), axis=0)
    out = pd.DataFrame(np.nan, index=z.index, columns=list(trades.columns))
    order = list(wh.READ)
    for w in order[order.index(dr.FIRST_READ):]:
        first, last = wh.READ[w]
        before = lead[lead.index.str[:4] < first].iloc[:-dr.HOLD]
        here = (z.index.str[:4] >= first) & (z.index.str[:4] <= last)
        for s in lead:
            y = before[s].dropna()
            X = z.reindex(y.index).dropna()
            if len(X) < OWN_SPREAD:
                continue
            A = X.to_numpy(float)
            b = np.linalg.solve(A.T @ A + RIDGE * len(X) * np.eye(A.shape[1]), A.T @ y.reindex(X.index).to_numpy(float))
            out.loc[here, s] = z.loc[here].to_numpy(float) @ b
    return out


def thirds(score: pd.DataFrame, value: pd.DataFrame) -> pd.Series:
    """Per day the mean over the highest third of the sectors less that over the lowest."""
    s = score.reindex(value.index)[value.columns].where(value.notna())
    place = s.rank(axis=1, pct=True)
    return (value.where(place > 1 - THIRD).mean(axis=1) - value.where(place <= THIRD).mean(axis=1)).dropna()


def lowest(score: pd.DataFrame) -> dict[str, set[str]]:
    """Per session the sectors in the lowest third; none on a day without scores."""
    place = score.rank(axis=1, pct=True)
    return {d: set(row.index[row <= THIRD]) for d, row in place.iterrows()}


# ── the books ─────────────────────────────────────────────────────────────────

def share(way: str, day: str, closed: set[str], vix: dict[str, float], wide: dict[str, bool]) -> float:
    """What a way lets a new buy be, of a full position."""
    calm = min(1.0, rb.CALM_VIX / vix[day]) if vix.get(day) else 1.0
    half, spread = (rb.HALF if day in closed else 1.0), (rb.HALF if wide.get(day) else 1.0)
    return {MONDAY: half, "full": 1.0, VIX_WAY: calm, "VIX and the average": calm * half, "the spread": spread, "all three": calm * half * spread}[way]


@contextmanager
def lets_in(shares: dict[str, float], out: dict[str, set[str]] | None):
    """The book's sizes from `shares`, and no candidate from a day's sectors in `out`, for this block."""
    from backend.backtest import engine_fast as ef
    plain, sizes = ef._get_candidates_from_cache, rb.by_day

    def some(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw):
        gone = out.get(today_str, set()) if out else set()
        return [c for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw) if c["sector"] not in gone]
    ef._get_candidates_from_cache, rb.by_day = some, lambda way, days, closed, vix: (vix, {d: shares[d] for d in days})
    try:
        yield
    finally:
        ef._get_candidates_from_cache, rb.by_day = plain, sizes


def _book_job(job: tuple[str, int]) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import only_open
    arm, draw = job
    s = _SHARED
    way, sectors = ARMS[arm]
    _, regime, _, opened = ds.ARMS[ds.MONDAY]
    days = [d.isoformat() for d in s["pre"]["trading_days"]]
    shares = {d: share(way, d, s["closed"], s["pre"]["vix_cache"], s["wide"]) for d in days}
    with only_open(*opened), lets_in(shares, s["out"].get(sectors)):
        got = rb.one_run(s["pre"], s["closed"], s["demo"], (regime, True, "half"), ds.CHANCE, draw, begin=ds.DEMO_DOLLARS, engine={"l2_risk_overflow_step": math.inf})
    b = got["book"]
    return {"arm": arm, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "size": float(np.mean(list(shares.values()))),
            "trade": [[round(float(p), 5), int(h)] for (*_, p, h), (*_, why) in zip(got["log"], got["exits"]) if why != "END_OF_BACKTEST"]}


def seen(outdir: Path, s30: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series, dict[str, pd.DataFrame]]:
    """S30's names and days, the changes, the spread's side, and the two sector scores by session."""
    d, _ = dr.table(s30)
    sessions = sorted({x for w in wh.RUNS for x in pd.read_parquet(s30 / f"moves_{w}.parquet").index})
    z, wide = known(pd.read_parquet(outdir / "series.parquet"), sessions)
    return d, z, wide, {BY_BOOK: by_book(z), BY_YEARS: by_years(z, sector_days(d))}


def run_all(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    _, _, wide, scores = seen(outdir, s30)
    out = {k: lowest(v) for k, v in scores.items()}
    for w in wh.RUNS:
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "wide": wide.to_dict(), "out": out}
        rows = list(_map(_book_job, [(a, n) for a in ARMS for n in rb.DRAWS], workers))
        path.write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books")


# ── the read ──────────────────────────────────────────────────────────────────

def on_the_trades(d: pd.DataFrame, scores: dict[str, pd.DataFrame]) -> dict:
    out = {}
    values = {"pnl": sector_days(d), **{f"next {h}": sector_days(d, f"next {h}") for h in dr.AHEAD}}
    for name, s in scores.items():
        r = co._daily(thirds(s, values["pnl"]))
        out[name] = {**r, **od.of_trades(r, len(scores)), "next": {k: {x: v for x, v in co._daily(thirds(s, values[k])).items() if x in ("mean", "ci95")} for k in values if k != "pnl"}}
    return out


def read(outdir: Path, s30: Path) -> dict:
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    d, z, _, scores = seen(outdir, s30)
    runs = {w: x["books"] for w, x in raw.items()}
    b = pd.DataFrame([{**{k: v for k, v in r.items() if k not in ("days", "returns", "trade")}, "window": w, **rb.figures(r, rb.FALLS)} for w, rows in runs.items() for r in rows])
    show = ["cagr", "fall", f"cagr at {rb.FALLS[0]:.0%}", "positions", "invested", "size", "trades", "closed_fall"]
    figures = {a: {c: float(v) for c, v in g.groupby("window")[show].mean().mean().items()} for a, g in b.groupby("arm")}
    leads = {a: pk.lead_at_even_swing(runs, a, MONDAY) for a in ARMS if a != MONDAY}
    return {"run at commit": commits.pop(), "the changes, first day": str(z.dropna().index[0]), "which sector, on the trades": on_the_trades(d, scores),
            "the books": {a: {**figures[a], **pk.shape([r for rows in runs.values() for r in rows if r["arm"] == a])} for a in ARMS},
            "against Monday": {a: {**od.of_books(runs, a, MONDAY), "lead at an equal swing by window": leads[a]} for a in leads},
            "the brake": {a: {"ahead at the same fall": x["ahead"][show[2]], "passes": x["passes"]} for a, x in rb.against(b, MONDAY, rb.FALLS).items()},
            "the picking": pk.picked(leads)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names and moves")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--fetch", action="store_true", help="the five series, nothing run")
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.fetch:
        t = fetch(a.outdir)
        log("; ".join(f"{c} {t[c].dropna().index[0]} to {t[c].dropna().index[-1]}" for c in t))
    elif a.read:
        archive.write(a.outdir / "outside_prices.json", read(a.outdir, a.s30), why=WHY)
        log("outside_prices.json written")
    else:
        run_all(a.outdir, a.s30, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
