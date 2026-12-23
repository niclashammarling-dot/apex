"""S29's package: exits that wait, no bar for the score, the score chosen on earlier years for the order, and a held name bought once
more at or under its entry, whole books with the odds and the risk of each (Niclas 2026-12-23: "gör båda"; "Testa först, visa ärliga
odds och risk, sedan fatta beslut").

    venv/bin/python -u -m backend.backtest.package_2026_12 OUTDIR --s30 S30DIR [--workers 3]     # ten arms, six windows, five draws
    venv/bin/python -m backend.backtest.package_2026_12 OUTDIR --read                            # package.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-22-apex-s29-earning-without-choosing-the-day-scope.md
§ The package test. S30DIR holds S30's stored names and moves (direction_2026_12), from which the chosen score is taken.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from contextlib import contextmanager, nullcontext
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-22-apex-s29-earning-without-choosing-the-day-scope.md"
EXITS, BAR, ORDER, ADD = "exits", "no bar", "order", "add"
PARTS = (EXITS, BAR, ORDER, ADD)
REF, ALL = "demo from Monday", "all four"
ARMS = {REF: (), **{p: (p,) for p in PARTS}, ALL: PARTS, **{f"all but {p}": tuple(q for q in PARTS if q != p) for p in PARTS}}
ACCOUNTS = {"demo's own": ds.DEMO_DOLLARS, "10,000": 10_000.0}
ON_10K = [REF, ALL, *(f"all but {p}" for p in PARTS)]
# The exits the evening of 2026-12-22 chose for each window from the six others (conditions_2026_12.choose, package_chosen.json).
WAIT = {"stop_loss_pct": 0.10, "max_hold_days": 40, "take_profit_pct": 0.04}
KEPT_TARGET = ("OLD4",)                                                     # 2012-2014: the others chose no other target than demo's

_SHARED: dict = {}


# ── the parts ─────────────────────────────────────────────────────────────────

def order_scores(s30: Path) -> dict[tuple[str, str], float]:
    """(name, day) -> the chosen score's place among the day's names, from 0 to 1, from the first window that has earlier years. The weights
    are S30's own, which production buys by. Until 2026-12-23 22:29 they were fitted on the unfinished table less its unfinished trades, so
    29 days at the windows' ends with a handful of finished trades went into the fit; the books of S29 to S36, M4 and the old rules on our own
    list have that order, and plateau_2026_12 reads what it was worth."""
    d, _ = dr.table(s30, unfinished=True)
    new, _ = dr.chosen_scores(dr.table(s30)[0], d)
    d = d.assign(new=new).dropna(subset=["new"])
    return dict(zip(zip(d["ticker"], d["date"]), d.groupby("date")["new"].rank(pct=True).astype(float)))


@contextmanager
def ordered_by(place: dict[tuple[str, str], float], cfg: dict):
    """The engine's candidates in the order of `place`, for this block. The bar is still met by the score it was set for: a name in
    after today's bar (and the eve of a report's raised one) keeps its place over that bar whatever its new score."""
    from backend.backtest import engine_fast as ef
    plain = ef._get_candidates_from_cache

    def ordered(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw):
        eve = ef.macro_status(date.fromisoformat(today_str), cpi_nfp_pre_days=cfg["l1_eligibility_macro_event_days"])[0] == "pre_event"
        bar = cfg["l3_score_threshold_min"] / (1.0 - (cfg["l1_eligibility_macro_pre_event_penalty"] if eve else 0.0))
        return [{**c, "signal_score": bar + (1.0 - bar) * place.get((c["ticker"], today_str), 0.0)}
                for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw) if c["signal_score"] >= bar]
    ef._get_candidates_from_cache = ordered
    try:
        yield
    finally:
        ef._get_candidates_from_cache = plain


def values(parts: tuple[str, ...], window: str, demo: dict) -> dict:
    """Demo's file with the parts' values in it."""
    cfg = dict(demo)
    if EXITS in parts:
        cfg.update({k: v for k, v in WAIT.items() if not (k == "take_profit_pct" and window in KEPT_TARGET)})
    if BAR in parts:
        cfg["l3_score_threshold_min"] = 0.0
    return cfg


def book(arm: str, account: str, draw: int) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s, parts = _SHARED, ARMS[arm]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    cfg = values(parts, s["window"], s["demo"])
    scored = ORDER in parts and s["place"] is not None
    with only_open(*opened), ordered_by(s["place"], cfg) if scored else nullcontext():
        return rb.one_run(s["pre"], s["closed"], cfg, (regime, EXITS not in parts, way), ds.CHANCE, draw, begin=ACCOUNTS[account],
                          add="down" if ADD in parts else None, engine={"l2_risk_overflow_step": math.inf})


def _book_job(job: tuple[str, str, int]) -> dict:
    arm, account, draw = job
    got = book(arm, account, draw)
    b = got["book"]
    return {"arm": arm, "account": account, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")},
            "positions": float(b["positions"].mean()), "invested": float(b["invested"].mean()), "highest": float(b["invested"].max()),
            "trade": [[round(float(p), 5), int(h)] for (*_, p, h), (*_, why) in zip(got["log"], got["exits"]) if why != "END_OF_BACKTEST"]}


def jobs() -> list[tuple[str, str, int]]:
    own, large = ACCOUNTS
    return [*((a, own, d) for a in ARMS for d in rb.DRAWS), *((a, large, d) for a in ON_10K for d in rb.DRAWS)]


def run_all(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    place = order_scores(s30)
    log(f"the chosen score for {len(place)} names and days")
    for w, (a, b) in wh.RUNS.items():
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        here = {k: v for k, v in place.items() if a <= k[1] <= b}
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "window": w, "place": here or None}
        rows = list(_map(_book_job, jobs(), workers))
        path.write_text(json.dumps({"producer": started, "books": rows, "ordered": len(here)}))
        log(f"{w}: {len(rows)} books, {len(here)} names and days in the new order")


# ── the read ──────────────────────────────────────────────────────────────────

def lead_at_even_swing(runs: dict[str, list[dict]], arm: str, base: str = REF) -> dict[str, float]:
    """Per window the arm's lead a year in log growth, both books swinging as much as the base's does."""
    out = {}
    for w, rows in runs.items():
        by = {(r["arm"], r["draw"]): np.asarray(r["returns"], float) for r in rows}
        lead = []
        for k in (d for a, d in by if a == arm):
            x, y = by[arm, k], by[base, k]
            lead.append(float((np.log1p(x * y.std() / x.std()) - np.log1p(y)).mean() * od.YEAR))
        out[w] = float(np.mean(lead))
    return out


def picked(leads: dict[str, dict[str, float]]) -> dict:
    """For each window the arm that led most over the others, and what it led by in the window it was not picked on."""
    windows = list(next(iter(leads.values())))
    out = {}
    for w in windows:
        best = max(leads, key=lambda a: np.mean([leads[a][v] for v in windows if v != w]))
        out[w] = {"arm": best, "lead": leads[best][w]}
    whole = max(leads, key=lambda a: np.mean(list(leads[a].values())))
    return {"windows": out, "lead where it was not picked": float(np.mean([x["lead"] for x in out.values()])),
            "best over all windows": whole, "its lead there": float(np.mean(list(leads[whole].values())))}


def shape(rows: list[dict]) -> dict:
    t = np.array([x for r in rows for x in r["trade"]], float)
    return {**od.tail(t[:, 0]), "a trade": float(t[:, 0].mean()), "a day held": float(t[:, 0].sum() / t[:, 1].sum()), "days held": float(t[:, 1].mean())}


def read(outdir: Path) -> dict:
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    out: dict = {"run at commit": commits.pop(), "windows in the new order": [w for w, x in raw.items() if x["ordered"]]}
    show = ["cagr", "fall", f"cagr at {rb.FALLS[0]:.0%}", "positions", "invested", "highest", "trades", "closed_fall"]
    for acc in ACCOUNTS:
        runs = {w: [r for r in x["books"] if r["account"] == acc] for w, x in raw.items()}
        arms = [a for a in ARMS if any(r["arm"] == a for r in runs["IS"])]
        b = pd.DataFrame([{**{k: v for k, v in r.items() if k not in ("days", "returns", "trade")}, "window": w, **rb.figures(r, rb.FALLS)} for w, rows in runs.items() for r in rows])
        figures = {a: {c: float(v) for c, v in g.groupby("window")[show].mean().mean().items()} for a, g in b.groupby("arm")}
        leads = {a: lead_at_even_swing(runs, a) for a in arms if a != REF}
        out[acc] = {"arms": {a: {**figures[a], **shape([r for rows in runs.values() for r in rows if r["arm"] == a])} for a in arms},
                    "against demo from Monday": {a: {**od.of_books(runs, a, REF), "lead at an equal swing by window": leads[a]} for a in arms if a != REF},
                    "the brake": {a: {"ahead at the same fall": x["ahead"][show[2]], "passes": x["passes"]} for a, x in rb.against(b, REF, rb.FALLS).items()},
                    "the picking": picked(leads)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, help="S30's stored names and moves; needed to run")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if not a.read:
        if a.s30 is None:
            ap.error("--s30 is needed to run")
        run_all(a.outdir, a.s30, a.workers, log)
        return 0
    archive.write(a.outdir / "package.json", read(a.outdir), why=WHY)
    log("package.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
