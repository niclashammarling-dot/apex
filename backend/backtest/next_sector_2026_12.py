"""S37: whether a sector's past says which to add next, what three sectors drawn by chance give beside the three that were chosen, and
twenty names of ten per cent once on the index (Niclas 2026-12-23: "Har vi en ordning på vilka som fortsätter?"; "Vi kan öka demos
startbalans. Vad är då det rimliga?").

    venv/bin/python -u -m backend.backtest.next_sector_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --run [--workers 3]     # eight sets and twenty names, two windows
    venv/bin/python -m backend.backtest.next_sector_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --step STEPDIR --read      # next_sector.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s37-which-sector-next-and-twenty-names-on-the-
index-preregistration.md. STEPDIR holds the first step's books (wide_2026_12 --step), whose hundred names each set is laid beside.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import names_2026_12 as nm
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import spread_2026_12 as sp
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s37-which-sector-next-and-twenty-names-on-the-index-preregistration.md"
SETS = 8                                                     # sets of three drawn beside the chosen one
FROM_YEAR = "2019"                                           # the first year with two years of leads behind it
TWENTY = "20 names of 10 %"


# ── A1: does the past tell ────────────────────────────────────────────────────

def leads(d: pd.DataFrame, period: pd.Series) -> pd.DataFrame:
    """Periods x sectors: the sector's trades less the day's others, the mean over the period's days with en.FEWEST names on each side."""
    day = d.groupby("date")["pnl"].agg(["sum", "size"])
    s = d.groupby(["date", "sector"])["pnl"].agg(["sum", "size"]).reset_index().join(day, on="date", rsuffix=" all")
    others = s["size all"] - s["size"]
    s = s[(s["size"] >= en.FEWEST) & (others >= en.FEWEST)]
    s = s.assign(lead=s["sum"] / s["size"] - (s["sum all"] - s["sum"]) / (s["size all"] - s["size"]), period=s["date"].map(dict(zip(d["date"], period))))
    return s.pivot_table(index="period", columns="sector", values="lead", aggfunc="mean")


def past_tells(table: pd.DataFrame, first: str) -> dict:
    """The rank correlation between each sector's mean lead before a period and its lead in it, the mean over the periods from `first`,
    beside the same with the period's sectors shuffled."""
    past, now = [], []
    for k, p in enumerate(table.index):
        if p < first or k == 0:
            continue
        both = pd.DataFrame({"past": table.iloc[:k].mean(), "now": table.loc[p]}).dropna()
        past.append(both["past"].rank().to_numpy())
        now.append(both["now"].rank().to_numpy())
    each = [float(np.corrcoef(a, b)[0, 1]) for a, b in zip(past, now)]
    rng = np.random.default_rng(wh.SEED)
    drawn = np.array([np.mean([np.corrcoef(a, rng.permutation(b))[0, 1] for a, b in zip(past, now)]) for _ in range(wh.DRAWS)])
    real = float(np.mean(each))
    return {"correlation": real, "each period": each, "odds of 100 the past tells": round(100 * float((drawn < real).mean())), "by chance, nineteen of twenty under": float(np.percentile(drawn, 95)),
            "pairs": int(sum(map(len, past)))}


# ── A2: three sectors by chance ───────────────────────────────────────────────

def drawn_sets(sectors: list[str]) -> list[tuple[str, ...]]:
    """SETS different sets of three, none of them the chosen one."""
    rng, out = np.random.default_rng(wh.SEED), []
    while len(out) < SETS:
        s = tuple(sorted(rng.choice(sorted(sectors), 3, replace=False).tolist()))
        if s not in out and set(s) != set(wd.FIRST):
            out.append(s)
    return out


def run_all(outdir: Path, s30: Path, index: Path, workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    d, _ = wd.everybody(s30, index)
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    bars, of = pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    hundred = {n: nm.on_the_list(d, wd.by_chance(d, n)).fillna(False).astype(bool) for n in rb.DRAWS}
    sets = drawn_sets(sorted(d["sector"].unique()))
    for w in wd.WINDOWS:
        path = outdir / f"sets_{w}.json"
        if path.exists():
            continue
        pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
        start = max(d["date"].min(), pre["trading_days"][0].isoformat())
        here = (d["date"] >= start) & (d["date"] <= pre["trading_days"][-1].isoformat())
        rows = []
        for s in sets:
            ask = {(wd.THREE_MORE, n): wd.the_days_order(d[here & (hundred[n] | d["sector"].isin(s))], weights) for n in rb.DRAWS}
            wd._SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "asked": ask, "start": start, "roster": set(d.loc[d["ours"], "ticker"])}
            rows += [{**r, "arm": " + ".join(s)} for r in _map(wd._book_job, [(wd.THREE_MORE, n) for n in rb.DRAWS], workers)]
            log(f"{w}: {' + '.join(s)}")
        path.write_text(json.dumps({"producer": started, "books": rows}))
    if not (outdir / f"index_{wd.WINDOWS[-1]}.json").exists():
        sp.confirm(outdir, s30, index, {sp.LARGE: [TWENTY]}, workers, log)


# ── the read ──────────────────────────────────────────────────────────────────

def beside(outdir: Path, step: Path) -> dict:
    """Each drawn set and the chosen one over the hundred names they are laid beside."""
    sets, commit = sp._stored(outdir, "sets", wd.WINDOWS)
    first, at = sp._stored(step, "step", wd.WINDOWS)
    runs = {w: [*sets[w], *(r for r in first[w] if r["arm"] in (wd.CHANCE_100, wd.THREE_MORE))] for w in wd.WINDOWS}
    arms = [*dict.fromkeys(r["arm"] for r in sets[wd.WINDOWS[0]]), wd.THREE_MORE]
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "lower end a year", "windows ahead")
    out = {a: {k: v for k, v in od.of_books(runs, a, wd.CHANCE_100).items() if k in keep} for a in arms}
    drawn = [out[a]["gain a year"] for a in arms[:-1]]
    return {"run at commit": commit, "the first step at": at, "over the hundred": out, "the drawn sets' mean gain a year": float(np.mean(drawn)),
            "their odds in the middle": float(np.median([out[a]["odds of 100 a year is better"] for a in arms[:-1]])),
            "drawn sets under the chosen": int(sum(g < out[wd.THREE_MORE]["gain a year"] for g in drawn))}


def read(outdir: Path, s30: Path, index: Path, step: Path) -> dict:
    d, _ = ia.table(index, s30)
    d = d[d["reason"] != "END"]
    d = d.assign(sector=d["ticker"].map(ia.sectors(index / "current.csv")))
    r, _ = dr.table(s30)
    window = r["date"].str[:4].map({str(y): w for w, (a, b) in wh.READ.items() for y in range(int(a), int(b) + 1)})
    on, at = sp._stored(outdir, "index", wd.WINDOWS)
    return {"A1, the index's other names, by year": past_tells(leads(d, d["date"].str[:4]), FROM_YEAR),
            "A1, the roster's names, by window": past_tells(leads(r, window), list(wh.READ)[1]),
            "A2, sets of three": beside(outdir, step), "B, twenty names on the index": {"run at commit": at, **sp.side_by_side(on, sp.LARGE)}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names, moves and weights")
    ap.add_argument("--index", type=Path, required=True, help="the index read's members, bars and trades")
    ap.add_argument("--step", type=Path, help="the first step's books; needed to read")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--run", action="store_true", help="run the sets and the twenty names")
    ap.add_argument("--read", action="store_true", help="read what is stored")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.run:
        run_all(a.outdir, a.s30, a.index, a.workers, log)
    if a.read:
        archive.write(a.outdir / "next_sector.json", read(a.outdir, a.s30, a.index, a.step), why=WHY)
        log("next_sector.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
