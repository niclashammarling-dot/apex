"""M4: what the halt does to demo's new form, how to start again after it, and how much of the account is out (the apex Friday 12-25
order, rows 3 and 4; the card of 2026-11-10; Niclas 2026-12-23: "Fortsätt med fredagen").

    venv/bin/python -u -m backend.backtest.halt_2026_12 OUTDIR --s30 S30DIR [--workers 3]                     # nine arms, six windows, five draws
    venv/bin/python -u -m backend.backtest.halt_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR [--workers 3]    # the whole index as it was, ten draws
    venv/bin/python -m backend.backtest.halt_2026_12 OUTDIR --read                                            # halt.json
    venv/bin/python -m backend.backtest.halt_2026_12 OUTDIR --low                                             # halt_low.json: where SPY stood at each halt

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-m4-what-the-halt-does-to-demos-new-form-and-how-much-
is-out-preregistration.md. The halt is demo's and live's own (l0_portfolio): nothing is bought on a day the closed trades stand LEVEL or
more under their highest point; what is held keeps its exits. A way to start again is a book run once more with the days it closes, until
the days it is run with are the days it decides (`settled`), so the engine is as it was; its own "after 25 sessions" is the control.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_forms_2026_12 as df
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-m4-what-the-halt-does-to-demos-new-form-and-how-much-is-out-preregistration.md"
ACCOUNT = 10_000.0                              # demo's from 2026-12-26 (R234 a), and live's
DEMOS = 0.16                                    # demo's halt from 2026-12-26 (R225 a)
MIDDLE = 0.10                                   # Niclas 2026-12-22, for the general case
SESSIONS = 25                                   # the card's: the time stop, so every position held at the halt has closed
NEVER, LEFT, WAIT, SPY, HALF = "never halted", "nobody starts it again", "after 25 sessions", "when SPY is over its average", "half size"
# arm -> (the level, the way to start again, the share of a position that is bought)
ARMS = {NEVER: (None, NEVER, 1.0), LEFT: (DEMOS, LEFT, 1.0), WAIT: (DEMOS, WAIT, 1.0), SPY: (DEMOS, SPY, 1.0), HALF: (DEMOS, HALF, 1.0),
        f"{WAIT}, at 10 %": (MIDDLE, WAIT, 1.0), f"{SPY}, at 10 %": (MIDDLE, SPY, 1.0), "three quarters out": (None, NEVER, 0.75), "half out": (None, NEVER, 0.5)}
ON_THE_INDEX = (NEVER, WAIT, SPY, "three quarters out", "half out")
WAYS = (LEFT, WAIT, SPY, HALF)
SHARES = {"the whole account": NEVER, "three quarters": "three quarters out", "half": "half out"}
LEVELS = [0.06, 0.10, 0.16, 0.20]
MONTHS = {"3 months": 63, "6 months": 126, "12 months": 252}
YEARS = {"2001 and 2002": ("2001", "2002"), "2008": ("2008",), "2020": ("2020",), "2022": ("2022",)}
INDEX_DRAWS = 10
FEW = 10                                        # a way that rests on fewer halts is told as such
AROUND = 60                                     # sessions either way in which the market's low is looked for: about a quarter
TURNS = 200                                     # runs of one book before it is given up as never settling
INDEX = "index"

_SHARED: dict = {}


# ── the halt, day by day ──────────────────────────────────────────────────────

def closed_by_day(got: dict) -> dict[str, list[float]]:
    """Session -> what the trades closed that day brought, in the order the engine closed them."""
    out: dict[str, list[float]] = {}
    for (_, day, why), pnl in zip(got["exits"], got["pnl"]):
        if why != "END_OF_BACKTEST":
            out.setdefault(day, []).append(pnl)
    return out


def decided(days: list[str], closed: dict[str, list[float]], begin: float, level: float | None, way: str, under: set[str]) -> tuple[list[float], list[dict]]:
    """(each session's share of a position, the halts) for a book whose trades closed as `closed` says. As the gate counts it: the start
    and the closed trades from their highest point, after the day's own exits. `under`: the sessions SPY's last close is under its average."""
    if level is None:
        return [1.0] * len(days), []
    eq = peak = begin
    run, half, share, halts = 0, False, [], []
    for d in days:
        for pnl in closed.get(d, ()):
            eq += pnl
            peak = max(peak, eq)
        if run and (way == WAIT and run >= SESSIONS or way == SPY and d not in under):
            peak, run, halts[-1]["again"] = eq, 0, d
        fall = (peak - eq) / peak if peak > 0 else 0.0
        if way == HALF:
            if not half and fall >= level:
                halts.append({"from": d, "sessions": 0, "again": None})
            half = fall >= level or half and fall >= level / 2
            if half:
                halts[-1]["sessions"] += 1
            share.append(0.5 if half else 1.0)
            continue
        if fall >= level:
            if not run:
                halts.append({"from": d, "sessions": 0, "again": None})
            run += 1
            halts[-1]["sessions"] += 1
        else:
            run = 0
        share.append(0.0 if run else 1.0)
    return share, halts


def settled(run: Callable[[dict[str, float]], dict], days: list[str], begin: float, level: float | None, way: str, under: set[str], out: float = 1.0) -> tuple[dict, list[dict]]:
    """The book whose halted days are the ones its own trades decide: run, decide, run again. What a day decides rests on trades bought
    before it, so each turn is right for at least a day more than the last."""
    share = [1.0] * len(days)
    for _ in range(TURNS):
        got = run({d: s * out for d, s in zip(days, share)})
        new, halts = decided(days, closed_by_day(got), begin, level, way, under)
        if new == share:
            return got, halts
        share = new
    raise RuntimeError(f"{way} at {level}: not settled in {TURNS} turns")


# ── the books ─────────────────────────────────────────────────────────────────

def _kept(arm: str, draw: int, got: dict, halts: list[dict], days: list[str]) -> dict:
    b, by = got["book"], closed_by_day(got)
    return {"arm": arm, "draw": draw, "days": days, "returns": got["returns"], "trades": got["trades"], "closed_fall": got["closed_fall"], "halts": halts,
            "positions": float(b["positions"].mean()), "invested": float(b["invested"].mean()),
            "closed": np.round(ACCOUNT + np.cumsum([sum(by.get(d, ())) for d in days]), 2).tolist()}


def roster_book(draw: int, scale: dict[str, float] | None, engine: dict | None = None) -> dict:
    """Demo's form of Saturday on our own list and the account it begins with (demo_forms_2026_12's new entries)."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s, (_, parts, _, chance) = _SHARED, df.ARMS[df.NEW]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    cfg = pk.values(parts, s["window"], s["demo"])
    from contextlib import nullcontext
    with only_open(*opened), pk.ordered_by(s["place"], cfg) if s["place"] is not None else nullcontext():
        return rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), chance, draw, begin=ACCOUNT, add="down", scale=scale,
                          engine={"l2_risk_overflow_step": math.inf, **(engine or {})})


def index_book(draw: int, scale: dict[str, float] | None, engine: dict | None = None) -> dict:
    """The same form on every member of the index as it was (wide_2026_12's whole index)."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s = _SHARED
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    with only_open(*opened), wd.asked(s["asked"]):
        return rb.one_run(s["pre"], s["closed"], pk.values((pk.BAR,), "IS", s["demo"]), (regime, True, way), wd.OTHER_LOCKS, draw, begin=ACCOUNT, add="down", scale=scale,
                          start=s["start"], engine={"l2_risk_overflow_step": math.inf, **(engine or {})})


def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s, (level, way, out) = _SHARED, ARMS[arm]
    book = index_book if s["window"].startswith(INDEX) else roster_book
    got, halts = settled(lambda scale: book(draw, scale), s["days"], ACCOUNT, level, way, s["closed"], out)
    return _kept(arm, draw, got, halts, s["days"])


def _control(draw: int) -> dict:
    """The engine's own "after 25 sessions" beside this module's, and a level nobody reaches beside the reference."""
    s = _SHARED
    book = index_book if s["window"].startswith(INDEX) else roster_book
    own = book(draw, None, {"l0_portfolio_halt_m4_drawdown": DEMOS, "m4_reset_sessions": SESSIONS})
    here, _ = settled(lambda scale: book(draw, scale), s["days"], ACCOUNT, DEMOS, WAIT, s["closed"])
    never, _ = settled(lambda scale: book(draw, scale), s["days"], ACCOUNT, 1.0, WAIT, s["closed"])
    return {"draw": draw, "the engine's own": own["returns"] == here["returns"] and own["pnl"] == here["pnl"], "a level nobody reaches": never["returns"] == book(draw, None)["returns"]}


def _run(outdir: Path, window: str, started: dict, arms: tuple[str, ...], draws: list[int], workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    control = list(_map(_control, draws[:2], workers))
    if not all(c["the engine's own"] and c["a level nobody reaches"] for c in control):
        raise RuntimeError(f"{window}: the control does not hold: {control}")
    rows = list(_map(_job, [(a, n) for a in arms for n in draws], workers))
    (outdir / f"halt_{window}.json").write_text(json.dumps({"producer": started, "control": control, "books": rows}))
    log(f"{window}: {len(rows)} books, {sum(len(r['halts']) for r in rows)} halts, the control holds")


def run_roster(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    demo, _ = rb.files()
    started, place = archive.producer(WHY), pk.order_scores(s30)
    for w, (a, b) in wh.RUNS.items():
        if (outdir / f"halt_{w}.json").exists():
            continue
        pre = rb._prepare(w, outdir)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "window": w, "demo": demo, "days": [d.isoformat() for d in pre["trading_days"]],
                   "place": {k: v for k, v in place.items() if a <= k[1] <= b} or None}
        _run(outdir, w, started, tuple(ARMS), rb.DRAWS, workers, log)


def run_index(outdir: Path, s30: Path, index: Path, workers: int, log) -> None:
    global _SHARED
    demo, _ = rb.files()
    started = archive.producer(WHY)
    d, _ = wd.everybody(s30, index)
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    asked, bars, of = wd.the_days_order(d, weights), pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    for w in wd.WINDOWS:
        if (outdir / f"halt_{INDEX}_{w}.json").exists():
            continue
        pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
        start = max(d["date"].min(), pre["trading_days"][0].isoformat())
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "window": f"{INDEX}_{w}", "demo": demo, "asked": asked, "start": start,
                   "days": [x.isoformat() for x in pre["trading_days"] if x.isoformat() >= start]}
        _run(outdir, f"{INDEX}_{w}", started, ON_THE_INDEX, list(range(1, INDEX_DRAWS + 1)), workers, log)


# ── the read ──────────────────────────────────────────────────────────────────

def met(rows: list[dict], arm: str) -> dict[str, dict[str, float]]:
    """The chance that the closed trades fall so far within so long, the count begun on every 21st session where the account then stands."""
    out: dict[str, dict[str, list[bool]]] = {m: {f"{lv:.0%}": [] for lv in LEVELS} for m in MONTHS}
    for r in rows:
        if r["arm"] != arm:
            continue
        eq = np.asarray(r["closed"], float)
        for m, n in MONTHS.items():
            for k in range(0, len(eq) - n, rb.STEP):
                x = eq[k:k + n + 1]
                fall = float((1 - x / np.maximum.accumulate(x)).max())
                for lv in LEVELS:
                    out[m][f"{lv:.0%}"].append(fall >= lv)
    return {m: {lv: float(np.mean(v)) for lv, v in x.items()} for m, x in out.items()}


def in_years(rows: list[dict], arm: str, years: tuple[str, ...]) -> float | None:
    """What the arm's book did over those calendar years, the mean of its draws; None where the window does not hold them whole."""
    out = []
    for r in rows:
        if r["arm"] == arm:
            mine = [x for d, x in zip(r["days"][-len(r["returns"]):], r["returns"]) if d[:4] in years]
            if len(mine) > 240 * len(years):
                out.append(float(np.prod(1 + np.asarray(mine)) - 1))
    return float(np.mean(out)) if out else None


def of_group(runs: dict[str, list[dict]]) -> dict:
    """Every arm of one list of names: a year, the falls, the halts, and each way against never halted."""
    arms = [a for a in ARMS if any(r["arm"] == a for r in next(iter(runs.values())))]
    falls = {a: {w: float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for w, rows in runs.items()} for a in arms}
    every = [r for rows in runs.values() for r in rows]
    table = {a: {"a year": wd.growth(runs, a), "fall": float(np.mean(list(falls[a].values()))), "worst window's fall": max(falls[a].values()),
                 "closed trades' worst": max(r["closed_fall"] for r in every if r["arm"] == a), "invested": float(np.mean([r["invested"] for r in every if r["arm"] == a])),
                 "halts": sum(len(r["halts"]) for r in every if r["arm"] == a), "sessions halted": float(np.mean([sum(h["sessions"] for h in r["halts"]) / len(r["days"]) for r in every if r["arm"] == a])),
                 "years": {y: v for y, k in YEARS.items() if (v := in_years(every, a, k)) is not None}} for a in arms}
    against = {}
    for a in arms:
        if a != NEVER:
            o = od.of_books(runs, a, NEVER)
            looks = len(WAYS) if a in WAYS else 1
            against[a] = {**o, "after the looks": max(0.0, 100 - looks * (100 - o["odds of 100 a year is better"])), "looks": looks,
                          "off the worst window's fall": table[NEVER]["worst window's fall"] - table[a]["worst window's fall"], "few halts": 0 < table[a]["halts"] < FEW}
    return {"arms": table, "against never halted": against, "how often a level is met": {name: met(every, a) for name, a in SHARES.items() if a in arms}}


def stored(outdir: Path, windows: list[str]) -> tuple[dict[str, list[dict]], str]:
    raw = {w: json.loads((outdir / f"halt_{w}.json").read_text()) for w in windows}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    return {w: x["books"] for w, x in raw.items()}, commits.pop()


def read(outdir: Path) -> dict:
    ours, commit = stored(outdir, list(wh.RUNS))
    index, other = stored(outdir, [f"{INDEX}_{w}" for w in wd.WINDOWS])
    if other != commit:
        raise ValueError(f"our list was run at {commit}, the index at {other}")
    return {"run at commit": commit, "our own list": of_group(ours), "the index as it was": of_group(index)}


# ── where the market stood ────────────────────────────────────────────────────
# Asked after the read, registered nowhere: every halt seemed to come at the end of a fall.

def spy_closes(outdir: Path) -> pd.Series:
    """SPY's closes over every window the engine has, by day. Kept beside the engine's own caches from the first time: every window is
    prepared to take one column of it, which is minutes, and the windows' days do not move."""
    from backend.backtest import engine_fast as ef
    kept = ef._SIGNAL_CACHE_DIR / f"spy_closes_{hashlib.md5(repr(wh.RUNS).encode()).hexdigest()[:12]}.json"
    if kept.exists():
        return pd.Series(json.loads(kept.read_text()))
    parts = []
    for w in wh.RUNS:
        s = rb._prepare(w, outdir)["raw_data"]["SPY"]["Close"].dropna()
        s.index = pd.DatetimeIndex(s.index).strftime("%Y-%m-%d")
        parts.append(s)
    out = pd.concat(parts)
    out = out[~out.index.duplicated()].sort_index()
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps(out.to_dict()))
    return out


def beside_the_low(runs: dict[str, list[dict]], spy: pd.Series) -> list[dict]:
    """Each day a halt began (started again after 25 sessions), its distance in sessions from SPY's lowest close within AROUND sessions
    either way (negative: before it), and SPY's move over the AROUND sessions that followed."""
    days, out = list(spy.index), []
    for d in sorted({h["from"] for rows in runs.values() for r in rows if r["arm"] == WAIT for h in r["halts"]}):
        k = days.index(d)
        low = spy.iloc[max(0, k - AROUND):k + AROUND + 1].idxmin()
        out.append({"from": d, "the low": low, "sessions from it": k - days.index(low), "SPY after": float(spy.iloc[min(k + AROUND, len(days) - 1)] / spy.iloc[k] - 1)})
    return out


def low(outdir: Path) -> dict:
    ours, commit = stored(outdir, list(wh.RUNS))
    index, _ = stored(outdir, [f"{INDEX}_{w}" for w in wd.WINDOWS])
    spy = spy_closes(outdir)
    return {"run at commit": commit, "our own list": beside_the_low(ours, spy), "the index as it was": beside_the_low(index, spy)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path)
    ap.add_argument("--index", type=Path, help="the whole index as it was in place of our own list")
    ap.add_argument("--read", action="store_true", help="read what is stored")
    ap.add_argument("--low", action="store_true", help="where the market stood when each halt began")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    if not (a.read or a.low) and a.s30 is None:
        ap.error("a run needs --s30")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "halt.json", read(a.outdir), why=WHY)
        log("halt.json written")
    elif a.low:
        archive.write(a.outdir / "halt_low.json", low(a.outdir), why=WHY)
        log("halt_low.json written")
    elif a.index:
        run_index(a.outdir, a.s30, a.index, a.workers, log)
    else:
        run_roster(a.outdir, a.s30, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
