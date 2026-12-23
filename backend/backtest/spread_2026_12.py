"""S36: how soon a name sold at a win may be bought again, and the same money in more or fewer names, in demo with the new entries
(Niclas 2026-12-23: "sedan fortsätter vi testa fler perspektiv").

    venv/bin/python -u -m backend.backtest.spread_2026_12 OUTDIR --s30 S30DIR --run [--workers 3]                        # the roster, six windows
    venv/bin/python -m backend.backtest.spread_2026_12 OUTDIR --read                                                    # spread.json
    venv/bin/python -u -m backend.backtest.spread_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --confirm                 # the chosen arms, once, on the index

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s36-how-soon-again-and-how-many-names-
preregistration.md. --confirm runs only the arms the read lets through, and refuses when there is none.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import price_group_2026_12 as pg
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s36-how-soon-again-and-how-many-names-preregistration.md"
WAIT, PLACES, SIZE = "l1_eligibility_exit_cooloff_win_hours", "l2_risk_max_positions_count", "max_position_size"
OWN, LARGE = "demo's own", "10,000"
ACCOUNTS = {"demo's own": ds.DEMO_DOLLARS, "10,000": 10_000.0}
TODAY = "as today"
HOURS = {"1 day": 24, "3 days": 72, "14 days": 336}
NAMES = {"10 names of 20 %": [10, 0.20], "20 names of 10 %": [20, 0.10], "28 names of 7.5 %": [28, 0.075]}
WAITS = {a: {WAIT: h} for a, h in HOURS.items()}
SPREADS = {a: {PLACES: n, SIZE: share} for a, (n, share) in NAMES.items()}
FAMILIES = {OWN: WAITS, LARGE: SPREADS}                                     # each family on its own account, with today's book beside it
CHOSEN = 90                                                                 # the odds an arm needs on the roster, after its family's looks
DEEPER = 0.03                                                               # what a window's fall may deepen by, the wait's own condition

_SHARED: dict = {}


def values(arm: str, account: str, demo: dict) -> dict:
    """Demo's file with the new entries and the arm's own values."""
    return {**pk.values(pg.THREE, "IS", demo), **FAMILIES[account].get(arm, {})}


def _book_job(job: tuple[str, str, int]) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import only_open
    arm, account, draw = job
    s = _SHARED
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    cfg = values(arm, account, s["demo"])
    ordered = wd.asked(s["asked"]) if s.get("asked") else pk.ordered_by(s["place"], cfg) if s["place"] else nullcontext()
    with only_open(*opened), ordered:
        got = rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), wd.OTHER_LOCKS, draw, begin=ACCOUNTS[account], add="down", start=s.get("start"),
                         engine={"l2_risk_overflow_step": math.inf})
    b = got["book"]
    return {"arm": arm, "account": account, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "trade": [[round(float(p), 5), int(h)] for (*_, p, h), (*_, why) in zip(got["log"], got["exits"]) if why != "END_OF_BACKTEST"]}


def jobs(only: dict[str, list[str]] | None = None) -> list[tuple[str, str, int]]:
    """Every arm of each family and today's book on its account; `only`: these arms and today's beside them."""
    arms = {acc: [TODAY, *(f if only is None else only.get(acc, []))] for acc, f in FAMILIES.items() if only is None or only.get(acc)}
    return [(a, acc, n) for acc, names in arms.items() for a in names for n in rb.DRAWS]


def run_all(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    place = pk.order_scores(s30)
    for w, (a, b) in wh.RUNS.items():
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "place": {k: v for k, v in place.items() if a <= k[1] <= b} or None}
        rows = list(_map(_book_job, jobs(), workers))
        path.write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books")


def confirm(outdir: Path, s30: Path, index: Path, only: dict[str, list[str]], workers: int, log) -> None:
    """The chosen arms once on the index as it was, S35's names and order."""
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    d, _ = wd.everybody(s30, index)
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    asked, bars, of = wd.the_days_order(d, weights), pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    for w in wd.WINDOWS:
        pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "asked": asked, "start": max(d["date"].min(), pre["trading_days"][0].isoformat())}
        rows = list(_map(_book_job, jobs(only), workers))
        (outdir / f"index_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books on the index")


# ── the read ──────────────────────────────────────────────────────────────────

def _stored(outdir: Path, name: str, windows) -> tuple[dict[str, list[dict]], str]:
    raw = {w: json.loads((outdir / f"{name}_{w}.json").read_text()) for w in windows}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    return {w: x["books"] for w, x in raw.items()}, commits.pop()


def side_by_side(runs: dict[str, list[dict]], account: str) -> dict:
    """The account's arms: what each earned and fell, and against today's book the odds alone and after the family's looks."""
    mine = {w: [r for r in rows if r["account"] == account] for w, rows in runs.items()}
    arms = list(dict.fromkeys(r["arm"] for r in next(iter(mine.values()))))
    b = pd.DataFrame([{**{k: r[k] for k in ("arm", "positions", "invested", "trades")}, **rb.figures(r, rb.FALLS), "window": w} for w, rows in mine.items() for r in rows])
    show = ["cagr", "fall", "positions", "invested", "trades"]
    out = {"arms": {a: {**{c: float(v) for c, v in b[b["arm"] == a].groupby("window")[show].mean().mean().items()}, **pk.shape([r for rows in mine.values() for r in rows if r["arm"] == a])}
                    for a in arms}, "against today": {}}
    for a in arms:
        if a == TODAY:
            continue
        r = od.of_books(mine, a, TODAY)
        looks = {k: round(100 * max(0.0, 1 - len(FAMILIES[account]) * (1 - r[k] / 100))) for k in ("odds of 100 a year is better", "the same at an equal swing")}
        out["against today"][a] = {**r, "after the looks": looks, "lead at an equal swing by window": pk.lead_at_even_swing(mine, a, TODAY)}
    return out


def let_through(r: dict[str, dict]) -> dict[str, list[str]]:
    """The arms the roster's read sends to the index: a wait by its growth and its fall, a spread by its odds at an equal swing."""
    out: dict[str, list[str]] = {}
    for acc in FAMILIES:
        for a, x in r[acc]["against today"].items():
            deep = x["the window it deepened most"]
            ok = (x["after the looks"]["odds of 100 a year is better"] >= CHOSEN and deep["with"] - deep["without"] <= DEEPER) if acc == OWN else \
                x["after the looks"]["the same at an equal swing"] >= CHOSEN
            if ok:
                out.setdefault(acc, []).append(a)
    return out


def read(outdir: Path) -> dict:
    runs, commit = _stored(outdir, "runs", wh.RUNS)
    roster = {acc: side_by_side(runs, acc) for acc in FAMILIES}
    out = {"run at commit": commit, "the roster": roster, "let through": let_through(roster)}
    if (outdir / f"index_{wd.WINDOWS[0]}.json").exists():
        on, at = _stored(outdir, "index", wd.WINDOWS)
        out["the index, read once"] = {"run at commit": at, **{acc: side_by_side(on, acc) for acc in out["let through"]}}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, help="S30's stored names, moves and weights; needed to run")
    ap.add_argument("--index", type=Path, help="the index read's members, bars and trades; needed to confirm")
    ap.add_argument("--workers", type=int, default=3)
    for flag, what in (("run", "the roster's books"), ("read", "read what is stored"), ("confirm", "the chosen arms on the index")):
        ap.add_argument(f"--{flag}", action="store_true", help=what)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.run:
        run_all(a.outdir, a.s30, a.workers, log)
    if a.confirm:
        only = read(a.outdir)["let through"]
        if not only:
            log("the roster let nothing through: the index is not read")
            return 1
        confirm(a.outdir, a.s30, a.index, only, a.workers, log)
    if a.read:
        archive.write(a.outdir / "spread.json", read(a.outdir), why=WHY)
        log("spread.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
