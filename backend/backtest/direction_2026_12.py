"""S30: which way a name goes by how far back we look, a score whose weights are chosen on earlier years, and the score's bar
(Niclas 2026-12-23: "Det måste gå att utvinna riktning om vi kan utforma ett test som visar rätt parametrar").

    venv/bin/python -u -m backend.backtest.direction_2026_12 OUTDIR [--workers 3]     # every name's trade on every day, and the books
    venv/bin/python -m backend.backtest.direction_2026_12 OUTDIR --read               # direction.json
    venv/bin/python -m backend.backtest.direction_2026_12 OUTDIR --weights            # data/entry_order_weights.json, for the book itself

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s30-which-way-by-how-far-back-we-look-preregistration.md.

  A  six looks at a name's own price, from the last week to seven to twelve months ago: the same day, the trades of the fifth
     highest on the look less those of the fifth lowest.
  B  one score of all that is known, its weights the daily regressions of the years before, read on the years after.
  C  the names over the score's bar less those under it, and the whole book with a lower bar.
A trade is demo's from 2026-12-28: target 6 %, stop 8 %, the lock as the real prices show it, 25 days, half size left out.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import add_to_held_2026_12 as ah
from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s30-which-way-by-how-far-back-we-look-preregistration.md"
YEAR = 252
# name -> (from, to) in sessions back, and whether the sector fund's own move over the same sessions is taken away
LOOKS = {"last 5": (5, 0, False), "last 5, less the sector": (5, 0, True), "last 21": (21, 0, False), "last 21, less the sector": (21, 0, True),
         "2 to 6 months": (126, 21, False), "7 to 12 months": (252, 126, False)}
PARTS = ("momentum", "volume", "trend", "relative strength")               # the score's, as the signal cache holds them
KNOWN = [*LOOKS, *PARTS, "volatility"]
VOL_DAYS = 60
HOLD = 25                                                                 # sessions a trade can last: its day ends before the read begins
FIFTH = 0.2
DAY_NAMES = 40                                                            # names a day needs before it is read
AHEAD = [10, 25, 63]
FIRST_READ = "2008-2011"                                                  # the first window B reads; the years before give its weights
SIGN_OF_FIVE = 4
BARS = {"bar 0.60": 0.60, "bar 0.50": 0.50, "bar 0.40": 0.40, "no bar": 0.0}
CHUNK = 1500

_SHARED: dict = {}


# ── the runs ──────────────────────────────────────────────────────────────────

def _bar_job(job: tuple[str, int]) -> dict:
    """Demo from Monday with another bar. The places are a hard limit in all four: the raised bar over a full book is a share of the
    bar, and with none it would let everybody in."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    name, draw = job
    s = _SHARED
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    with only_open(*opened):
        got = rb.one_run(s["pre"], s["closed"], {**s["files"]["demo"], "l3_score_threshold_min": BARS[name]}, (regime, True, way), ds.CHANCE, draw,
                         begin=ds.DEMO_DOLLARS, engine={"l2_risk_overflow_step": math.inf})
    b = got["book"]
    return {"arm": name, "draw": draw, **{k: got[k] for k in ("returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "at_limit": float((b["positions"] >= got["limit"]).mean())}


def name_days(pre: dict, P: dict, vix_max: float) -> pd.DataFrame:
    """Every name and session with a signal, a close and a later session, VIX under demo's limit; the score's parts as the day's
    close gave them."""
    rows = []
    for j, t in enumerate(P["tickers"]):
        close = P["close"].iloc[:, j].to_numpy()
        for i, d in enumerate(P["days"][:-1]):
            sig = pre["signal_cache"].get((t, d))
            if sig is not None and np.isfinite(close[i]) and pre["vix_cache"].get(d, 0.0) < vix_max:
                rows.append((i, j, d, t, P["sector"][t], sig["signal_score"], *sig["components"][:4]))
    return pd.DataFrame(rows, columns=["i", "j", "date", "ticker", "sector", "score", *PARTS])


def moves(pre: dict) -> pd.DataFrame:
    """The daily move of every name and sector fund from the window's own prices, its lead-in included."""
    raw = pre["raw_data"]
    held = [t for t in [*pre["ticker_sector"], *sorted({e for e in pre["sector_etf"].values() if e})] if t in raw.columns.get_level_values(0)]
    out = pd.DataFrame({t: raw[t]["Close"].dropna().pct_change() for t in dict.fromkeys(held)})
    out.index = pd.DatetimeIndex(out.index).strftime("%Y-%m-%d")
    return out


def run_all(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    demo, _ = rb.files()
    started = archive.producer(WHY)
    for w in wh.RUNS:
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        with only_open(all_open=True):
            P = ld.panels(pre)
        ah._SHARED = _SHARED = {"pre": pre, "P": P, "closed": co.closed_market_days(pre), "files": {"demo": demo}}
        d = name_days(pre, P, demo["l1_eligibility_vix_max"])
        cells = list(zip(d["i"], d["j"]))
        got = {(i, j): rest for part in _map(ah._trade_job, [cells[k:k + CHUNK] for k in range(0, len(cells), CHUNK)], workers) for i, j, *rest in part}
        d[["pnl", "reason", "hold"]] = [got[c] for c in cells]
        d.drop(columns=["i", "j"]).to_parquet(outdir / f"names_{w}.parquet", index=False)
        moves(pre).to_parquet(outdir / f"moves_{w}.parquet")
        log(f"{w}: {len(d)} names and days with their trade")
        books = list(_map(_bar_job, [(b, n) for b in BARS for n in rb.DRAWS], workers))
        path.write_text(json.dumps({"producer": started, "books": books, "sector_etf": pre["sector_etf"], "ticker_sector": pre["ticker_sector"]}))
        log(f"{w}: {len(books)} books")


# ── what was known at each close ──────────────────────────────────────────────

def one_series(parts: list[pd.DataFrame]) -> pd.DataFrame:
    """The windows' daily moves as one table. A session in two windows (a lead-in) is taken from the earlier window."""
    out = pd.concat(parts)
    return out[~out.index.duplicated(keep="first")].sort_index()


def known_at(m: pd.DataFrame, ticker_sector: dict[str, str], sector_etf: dict[str, str]) -> pd.DataFrame:
    """Per name and session the six looks and the volatility, from the moves up to and with that session. A name needs a year of
    sessions behind it. Where a sector had no fund yet, the mean of its names stands for it."""
    names = [t for t in ticker_sector if t in m.columns]
    r = np.log1p(m[names])
    had = r.notna()
    level = r.fillna(0.0).cumsum().where(had)
    fund = {}
    for s in {ticker_sector[t] for t in names}:
        own = m[[t for t in names if ticker_sector[t] == s]].mean(axis=1)
        etf = sector_etf.get(s)
        fund[s] = np.log1p(m[etf].fillna(own) if etf in m.columns else own).fillna(0.0).cumsum()
    enough = had.rolling(YEAR).sum() >= YEAR
    out = {}
    for look, (a, b, less) in LOOKS.items():
        v = level.shift(b) - level.shift(a)
        if less:
            v = v - pd.DataFrame({t: fund[ticker_sector[t]].shift(b) - fund[ticker_sector[t]].shift(a) for t in names})
        out[look] = v.where(enough)
    out["volatility"] = r.rolling(VOL_DAYS).std().where(enough)
    for h in AHEAD:
        out[f"next {h}"] = np.expm1(level.shift(-h) - level)
    long = pd.concat({k: v.stack() for k, v in out.items()}, axis=1)
    long.index.names = ["date", "ticker"]
    return long.reset_index()


def table(outdir: Path, unfinished: bool = False) -> tuple[pd.DataFrame, dict]:
    """Every name and day with its trade and what was known at its close. `unfinished`: also the days whose trade the window's end
    cut, which can be scored and not read."""
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    any_ = raw["IS"]
    m = one_series([pd.read_parquet(outdir / f"moves_{w}.parquet") for w in wh.RUNS])
    d = pd.concat([pd.read_parquet(outdir / f"names_{w}.parquet") for w in wh.RUNS], ignore_index=True)
    d = (d if unfinished else d[d["reason"] != "END"]).merge(known_at(m, any_["ticker_sector"], any_["sector_etf"]), on=["date", "ticker"], how="inner")
    d = d.dropna(subset=KNOWN)
    d = d[d.groupby("date")["ticker"].transform("size") >= DAY_NAMES]
    return d.sort_values(["date", "ticker"]).reset_index(drop=True), raw


# ── the reads ─────────────────────────────────────────────────────────────────

def fifths(d: pd.DataFrame, look: str, value: str = "pnl") -> pd.Series:
    """Per day the mean of the fifth highest on `look` less that of the fifth lowest."""
    e = d[["date", look, value]].dropna()
    place = e.groupby("date")[look].rank(pct=True)
    top, bottom = (e[m].groupby("date")[value].mean() for m in (place > 1 - FIFTH, place <= FIFTH))
    return (top - bottom).dropna()


def looks(d: pd.DataFrame) -> dict:
    cells = co.judge({k: co._daily(fifths(d, k)) for k in LOOKS})
    for k, r in cells.items():
        r["next"] = {f"{h} sessions": {x: v for x, v in co._daily(fifths(d, k, f"next {h}")).items() if x in ("mean", "ci95")} for h in AHEAD}
    return cells


def slopes(d: pd.DataFrame) -> pd.DataFrame:
    """Per day the trade regressed on the names' places in the day, each between -0.5 and 0.5."""
    x = d.groupby("date")[KNOWN].rank(pct=True) - 0.5
    x, y = x - x.groupby(d["date"]).transform("mean"), d["pnl"] - d.groupby("date")["pnl"].transform("mean")
    X, Y, at = x.to_numpy(float), y.to_numpy(float), d["date"].to_numpy()
    cuts = np.flatnonzero(np.r_[True, at[1:] != at[:-1], True])
    return pd.DataFrame([np.linalg.lstsq(X[a:b], Y[a:b], rcond=None)[0] for a, b in zip(cuts, cuts[1:])], index=at[cuts[:-1]], columns=KNOWN)


def chosen_scores(done: pd.DataFrame, d: pd.DataFrame) -> tuple[pd.Series, dict[str, pd.Series]]:
    """The new score of every row of `d` from FIRST_READ on, and each window's weights: the mean of the daily slopes of `done`, the
    trades that have closed, over the years before the window."""
    b = slopes(done)
    place = d.groupby("date")[KNOWN].rank(pct=True) - 0.5
    order = list(wh.READ)
    year, new, weights = d["date"].str[:4], pd.Series(np.nan, index=d.index), {}
    for w in order[order.index(FIRST_READ):]:
        first, last = wh.READ[w]
        weights[w] = b[b.index.str[:4] < first].iloc[:-HOLD].mean()
        here = (year >= first) & (year <= last)
        new[here] = place[here].to_numpy(float) @ weights[w].to_numpy(float)
    return new, weights


def walk_forward(d: pd.DataFrame, value: str = "pnl") -> dict:
    """The weights of every window from FIRST_READ on come from the days before it whose trades had closed; the new score is read
    on that window alone."""
    new, weights = chosen_scores(d, d)
    e = d.assign(new=new).dropna(subset=["new"])
    r = {"the new score": co._daily(fifths(e, "new", value)), "today's score": co._daily(fifths(e, "score", value))}
    signs = list(r["the new score"]["windows"].values())
    p = r["the new score"]
    p["answer"] = ("sure" if p["p_better"] <= wh.ALPHA and sum(s > 0 for s in signs) >= SIGN_OF_FIVE else
                   "worse" if p["p_worse"] <= wh.ALPHA and sum(s < 0 for s in signs) >= SIGN_OF_FIVE else
                   "probable" if p["mean"] > 0 and sum(s > 0 for s in signs) >= SIGN_OF_FIVE else "not seen")
    r["weights"] = {w: {k: float(v) for k, v in x.items()} for w, x in weights.items()}
    r["next"] = {f"{h} sessions": {x: v for x, v in co._daily(fifths(e, "new", f"next {h}")).items() if x in ("mean", "ci95")} for h in AHEAD}
    return r


def for_the_book(d: pd.DataFrame) -> dict:
    """The weights a book buys by from now on (backend/entry_order.py): the same mean of daily slopes as every window's, over every
    trade that has closed."""
    b = slopes(d)
    return {"weights": {k: float(v) for k, v in b.mean().items()}, "from": str(b.index[0]), "to": str(b.index[-1]), "days": len(b), "names and days": len(d)}


def over_the_bar(d: pd.DataFrame) -> dict:
    """The same day, the names over demo's bar less the names under it, and the names between each lower bar and the next."""
    day = d.groupby("date")["pnl"]
    over = d[d["score"] >= wh.THR].groupby("date")["pnl"].mean()
    out = {"over less under": co._daily((over - d[d["score"] < wh.THR].groupby("date")["pnl"].mean()).dropna()), "all names": float(day.mean().mean())}
    edges = sorted(BARS.values(), reverse=True)
    for hi, lo in zip(edges, edges[1:]):
        band = d[(d["score"] >= lo) & (d["score"] < hi)].groupby("date")["pnl"].mean()
        out[f"{lo:.2f} to {hi:.2f}, less over the bar"] = co._daily((band - over).dropna())
    return out


def books(raw: dict) -> dict:
    b = pd.DataFrame([{**r, "window": w} for w, x in raw.items() for r in x["books"]])
    b = pd.concat([b.drop(columns=["returns"]), pd.DataFrame([rb.figures(r, rb.FALLS) for r in b.to_dict("records")])], axis=1)
    k = f"cagr at {rb.FALLS[0]:.0%}"
    show = ["cagr", "fall", k, "positions", "invested", "at_limit", "trades", "closed_fall"]
    ref = rb.against(b, "bar 0.60", rb.FALLS)
    return {"arms": {a: {c: float(v) for c, v in x.groupby("window")[show].mean().mean().items()} for a, x in b.groupby("arm", sort=False)}, "against the bar at 0.60": ref,
            "the brake stops": {a: bool(sum(v < 0 for v in x[k]["windows"].values()) >= co.BRAKE_WINDOWS and x[k]["mean"] < 0) for a, x in ref.items()}}


def read(outdir: Path) -> dict:
    d, raw = table(outdir)
    return {"run at commit": raw["IS"]["producer"]["commit"], "names and days": len(d), "from": d["date"].min(), "to": d["date"].max(), "names a day": float(d.groupby("date").size().mean()),
            "A, the looks": looks(d), "B, the score chosen beforehand": walk_forward(d), "C, the bar on the trades": over_the_bar(d), "C, the bar in the whole book": books(raw)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    ap.add_argument("--weights", action="store_true", help="write the weights the book buys by, from every closed trade")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.weights:
        from backend.entry_order import WEIGHTS_PATH
        archive.write(WEIGHTS_PATH, for_the_book(table(a.outdir)[0]), why=WHY)
        log(f"{WEIGHTS_PATH} written")
        return 0
    if not a.read:
        run_all(a.outdir, a.workers, log)
        return 0
    archive.write(a.outdir / "direction.json", read(a.outdir), why=WHY)
    log("direction.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
