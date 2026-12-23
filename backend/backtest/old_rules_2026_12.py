"""The old rules on demo's new form: macro days, VIX at 30, the sector fund's fall, and the rest after a stop or a no (the apex Friday
12-25 order, rows 6, 8 and 9; S13, S14, the ETF penalty and cooloff cards; Niclas 2026-12-23: "Fortsätt med fredagen").

    venv/bin/python -u -m backend.backtest.old_rules_2026_12 OUTDIR --s30 S30DIR [--workers 3]                      # the books, our own list
    venv/bin/python -u -m backend.backtest.old_rules_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR [--workers 3]     # the books, the index as it was
    venv/bin/python -m backend.backtest.old_rules_2026_12 OUTDIR --answers [--db PATH]                              # answers.json, from both books' rows
    venv/bin/python -m backend.backtest.old_rules_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --read               # old_rules.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-the-old-rules-on-demos-new-form-macro-days-vix-the-
sectors-fund-and-the-rest-preregistration.md. The trades are S30's and the index's (demo's exits, every name and day); the books are
halt_2026_12's, demo's form of Saturday on 10,000 dollars.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_forms_2026_12 as df
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-the-old-rules-on-demos-new-form-macro-days-vix-the-sectors-fund-and-the-rest-preregistration.md"
TODAY, NO_MACRO, NO_VIX, FIVE, TEN = "as on Saturday", "no macro days", "no VIX rule", "a rest of five sessions", "a rest of ten sessions"
# arm -> (demo's keys, the engine's keywords)
ARMS = {TODAY: ({}, {}), NO_MACRO: ({}, {"macro_blackout": False}), NO_VIX: ({"l1_eligibility_vix_max": None}, {}),
        FIVE: ({"l1_eligibility_exit_cooloff_hours": 7 * 24}, {}), TEN: ({"l1_eligibility_exit_cooloff_hours": 14 * 24}, {})}
LOOKS = {"no macro days": 1, "no VIX rule": 1, "a rest of five sessions": 2, "a rest of ten sessions": 2}
CALENDAR = ("OOS", "IS")                         # the windows the macro calendar covers (2015 on)
VIX = 30.0                                       # l1_eligibility_vix_max in both books
FALLS = [-0.01, -0.02]                           # the fund's day: live's floor, and twice it
SINCE_STOP = {"one session after a stop": [1, 1], "two to five": [2, 5], "six to ten": [6, 10]}
FIRST_ROW = "2026-07-07"                         # the books' own rows are read from the reset
YES = 0.30                                       # demo's line for the sentiment from 2026-12-26 (R218)
CACHE_HOURS = 1.0                                # the sentiment is kept an hour (GROK_CACHE_TTL): sooner is the same answer
LATER = 5                                        # sessions within which a second question is counted
NY = ZoneInfo("America/New_York")

_SHARED: dict = {}


# ── the books ─────────────────────────────────────────────────────────────────

def book(arm: str, draw: int) -> dict:
    """Demo's form of Saturday with one rule taken out or one rest made longer, on the list _SHARED holds."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s, (keys, engine) = _SHARED, ARMS[arm]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    if "asked" in s:
        cfg, names, chance, start = {**pk.values((pk.BAR,), "IS", s["demo"]), **keys}, wd.asked(s["asked"]), wd.OTHER_LOCKS, s["start"]
    else:
        _, parts, _, chance = df.ARMS[df.NEW]
        cfg, start = {**pk.values(parts, s["window"], s["demo"]), **keys}, None
        names = pk.ordered_by(s["place"], cfg) if s["place"] is not None else nullcontext()
    with only_open(*opened), names:
        return rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), chance, draw, begin=ht.ACCOUNT, add="down", start=start,
                          engine={"l2_risk_overflow_step": math.inf, **engine})


def _job(job: tuple[str, int]) -> dict:
    got = book(*job)
    b = got["book"]
    return {"arm": job[0], "draw": job[1], **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean())}


def arms_of(window: str) -> list[str]:
    return [a for a in ARMS if a != NO_MACRO or window.removeprefix(f"{ht.INDEX}_") in CALENDAR]


def _run(outdir: Path, window: str, started: dict, draws: list[int], workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    rows = list(_map(_job, [(a, n) for a in arms_of(window) for n in draws], workers))
    vix = {d.isoformat(): _SHARED["pre"]["vix_cache"].get(d.isoformat()) for d in _SHARED["pre"]["trading_days"]}
    (outdir / f"rules_{window}.json").write_text(json.dumps({"producer": started, "books": rows, "vix": vix}))
    log(f"{window}: {len(rows)} books")


def run_all(outdir: Path, s30: Path, index: Path | None, workers: int, log) -> None:
    global _SHARED
    demo, _ = rb.files()
    started = archive.producer(WHY)
    if index is None:
        place = pk.order_scores(s30)
        for w, (a, b) in wh.RUNS.items():
            if not (outdir / f"rules_{w}.json").exists():
                pre = rb._prepare(w, outdir)
                _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "window": w, "demo": demo, "place": {k: v for k, v in place.items() if a <= k[1] <= b} or None}
                _run(outdir, w, started, rb.DRAWS, workers, log)
        return
    d, _ = wd.everybody(s30, index)
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    asked, bars, of = wd.the_days_order(d, weights), pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    for w in wd.WINDOWS:
        if not (outdir / f"rules_{ht.INDEX}_{w}.json").exists():
            pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
            _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "window": f"{ht.INDEX}_{w}", "demo": demo, "asked": asked,
                       "start": max(d["date"].min(), pre["trading_days"][0].isoformat())}
            _run(outdir, f"{ht.INDEX}_{w}", started, list(range(1, ht.INDEX_DRAWS + 1)), workers, log)


# ── the trades ────────────────────────────────────────────────────────────────

def days_apart(d: pd.DataFrame, blocked: set[str], days: set[str] | None = None) -> dict:
    """What a name earned bought on a blocked day less on another, each day one figure, months drawn whole."""
    m = d.groupby("date")["pnl"].mean()
    if days is not None:
        m = m[m.index.isin(days)]
    inside = m.index.isin(blocked)
    if inside.sum() < en.FEWEST or (~inside).sum() < en.FEWEST:
        return {"blocked days": int(inside.sum())}
    r = wh.split_ci(m.to_numpy(float), inside, m.index.str[:7].to_numpy(str))
    return {"blocked days": int(inside.sum()), "other days": int((~inside).sum()), "bought then": r["kept"]["mean"], "bought otherwise": r["stopped"]["mean"], **od.of_trades(r, 1), "ci95": r["ci95"]}


def macro_days(days: list[str]) -> set[str]:
    """The days the macro rule closes, as the engine and both gates read them."""
    from backend.macro_calendar import macro_status
    return {x for x in days if macro_status(date.fromisoformat(x))[0] == "hard_block"}


def fund_falls(d: pd.DataFrame, moves: pd.DataFrame, etf: dict[str, str]) -> dict:
    """Names whose sector's fund fell so much that day against the other names of the day."""
    fund = d["sector"].map(etf)
    known = moves[[e for e in sorted(set(etf.values())) if e in moves]].stack().rename("fund move")
    e = d.assign(fund=fund.to_numpy()).merge(known.reset_index().set_axis(["date", "fund", "fund move"], axis=1), on=["date", "fund"], how="left")
    return {f"{f:.0%} or more": en.cell(en.one_side(e, e["fund move"] <= f, e["fund move"] > f), len(FALLS), e.loc[e["fund move"] <= f, "pnl"].to_numpy(float)) for f in FALLS}


def since_a_stop(d: pd.DataFrame, sessions: list[str]) -> pd.Series:
    """Sessions since the close of the name's last trade where that was a stop, NaN where it was not or none has closed. The trades are the
    name's own, one at a time from its first day: a new one begins on the first day after the last has closed."""
    at = {x: k for k, x in enumerate(sessions)}
    day, hold, stop = d["date"].map(at).to_numpy(int), d["hold"].to_numpy(int), (d["reason"] == "SL").to_numpy()
    out = np.full(len(d), np.nan)
    for rows in d.groupby("ticker", sort=False).indices.values():
        running = last = None                                                # (the session it closed on, by a stop)
        for r in rows[np.argsort(day[rows], kind="stable")]:
            k = day[r]
            if running and k > running[0]:
                running, last = None, running
            if last and last[1]:
                out[r] = k - last[0]
            running = running or (k + hold[r], stop[r])
    return pd.Series(out, index=d.index)


def after_a_stop(d: pd.DataFrame, sessions: list[str]) -> dict:
    n = since_a_stop(d, sessions)
    return {name: en.cell(en.one_side(d, n.between(a, b), ~n.between(1, 10)), len(SINCE_STOP), d.loc[n.between(a, b), "pnl"].to_numpy(float)) for name, (a, b) in SINCE_STOP.items()}


# ── the second answer ─────────────────────────────────────────────────────────

def answers(rows: list[dict], sessions: list[str]) -> dict[str, dict[str, float]]:
    """Of the noes, how many had another answer the next time the name was asked, by how long after. `rows`: ticker, at, yes; sooner than
    CACHE_HOURS is the same answer read again."""
    place = {x: k for k, x in enumerate(sessions)}
    out: dict[str, list[bool]] = {"the same session": [], "the next session": [], f"two to {LATER} sessions later": []}
    by: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: r["at"]):
        by.setdefault(r["ticker"], []).append(r)
    for mine in by.values():
        for k, r in enumerate(mine):
            if r["yes"]:
                continue
            nxt = next((x for x in mine[k + 1:] if (x["at"] - r["at"]).total_seconds() >= CACHE_HOURS * 3600), None)
            a, b = (place.get(x["at"].astimezone(NY).date().isoformat()) if x else None for x in (r, nxt))
            if a is None or b is None or b - a > LATER:
                continue
            out["the same session" if a == b else "the next session" if b == a + 1 else f"two to {LATER} sessions later"].append(nxt["yes"])
    return {k: {"asked again": len(v), "another answer": int(sum(v)), "share": float(np.mean(v)) if v else None} for k, v in out.items()}


def asked_again(db: Path) -> dict:
    """The sentiment's and Claude's noes in both books' rows since the reset, and what they said the next time."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    said, decided = [], {}
    try:
        for book_, t in (("demo", "demo_gate_history"), ("live", "live_gate_history")):
            for r in c.execute(f"SELECT ticker, timestamp, l4_sentiment_score FROM {t} WHERE timestamp >= ? AND l4_sentiment_score IS NOT NULL", (FIRST_ROW,)):
                said.append({"ticker": r["ticker"], "at": datetime.fromisoformat(r["timestamp"]), "score": r["l4_sentiment_score"], "yes": r["l4_sentiment_score"] >= YES})
            decided[book_] = [{"ticker": r["ticker"], "at": datetime.fromisoformat(r["timestamp"]), "yes": bool(r["l6_review_pass"])} for r in
                              c.execute(f"SELECT ticker, timestamp, l6_review_pass FROM {t} WHERE timestamp >= ? AND (l6_review_pass = 1 OR stop_code = 'FILTERED_L6_REVIEW_CLAUDE')", (FIRST_ROW,))]
    finally:
        c.close()
    from backend.market_calendar import _nyse_year
    sessions = [x.isoformat() for y in (2026, 2027) for x in _nyse_year(y)]
    return {"the sentiment, both books, a yes from 0.30": answers(said, sessions), "answers of the sentiment": {"asked": len(said), "yes": sum(r["yes"] for r in said)},
            **{f"Claude, {b}": answers(v, sessions) for b, v in decided.items()}, "answers of Claude": {b: {"asked": len(v), "yes": sum(r["yes"] for r in v)} for b, v in decided.items()}}


# ── the read ──────────────────────────────────────────────────────────────────

def of_books(runs: dict[str, list[dict]]) -> dict:
    """Every arm of one list against the book as on Saturday; the macro days only over the windows their calendar covers."""
    out = {}
    for a in ARMS:
        mine = {w: rows for w, rows in runs.items() if any(r["arm"] == a for r in rows)}
        every = [r for rows in mine.values() for r in rows if r["arm"] == a]
        falls = {w: float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for w, rows in mine.items()}
        out[a] = {"a year": wd.growth(mine, a), "worst window's fall": max(falls.values()), "fall": float(np.mean(list(falls.values()))),
                  "trades": float(np.mean([r["trades"] for r in every])), "invested": float(np.mean([r["invested"] for r in every])), "read over": list(mine)}
        if a != TODAY:
            o = od.of_books(mine, a, TODAY)
            base = max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == TODAY])) for rows in mine.values())
            out[a] = {**out[a], **o, "after the looks": max(0.0, 100 - LOOKS[a] * (100 - o["odds of 100 a year is better"])), "worst window deeper by": out[a]["worst window's fall"] - base}
    return out


def read(outdir: Path, s30: Path, index: Path) -> dict:
    ours, commit = _stored(outdir, list(wh.RUNS))
    theirs, other = _stored(outdir, [f"{ht.INDEX}_{w}" for w in wd.WINDOWS])
    if commit != other:
        raise ValueError(f"our list was run at {commit}, the index at {other}")
    vix = {d: v for x in ours.values() for d, v in x["vix"].items() if v is not None}
    high = {d for d, v in vix.items() if v >= VIX}
    raw = json.loads((s30 / "runs_IS.json").read_text())
    moves = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    a, _ = dr.table(s30)
    b, _ = ia.table(index, s30)
    b = b[b["reason"] != "END"].reset_index(drop=True)
    b = b.assign(sector=b["ticker"].map(ia.sectors(index / "current.csv")))
    out: dict = {"run at commit": commit}
    for name, d, runs in (("our own list", a, ours), ("the index as it was", b, theirs)):
        sessions = sorted(set(d["date"]))
        covered = {x for x in sessions if x >= wh.RUNS["OOS"][0]}
        out[name] = {"names and days": len(d), "A. macro days": days_apart(d, macro_days(sorted(covered)), covered), "B. VIX at 30": days_apart(d, high, set(vix)),
                     "C. the fund's fall": fund_falls(d, moves, raw["sector_etf"]), "D. after a stop": after_a_stop(d, sessions), "books": of_books({w: x["books"] for w, x in runs.items()})}
    got = json.loads((outdir / "answers.json").read_text())
    return {**out, "E. the second answer": got.get("result", got)}


def _stored(outdir: Path, windows: list[str]) -> tuple[dict[str, dict], str]:
    raw = {w: json.loads((outdir / f"rules_{w}.json").read_text()) for w in windows}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    return raw, commits.pop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--answers", action="store_true", help="the second answer, from both books' own rows")
    ap.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "apex.db")
    ap.add_argument("--read", action="store_true", help="read what is stored")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    if a.read and not (a.s30 and a.index):
        ap.error("--read needs --s30 and --index")
    if not a.answers and a.s30 is None:
        ap.error("the books need --s30")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.answers:
        archive.write(a.outdir / "answers.json", asked_again(a.db), why=WHY)
        log("answers.json written")
    elif a.read:
        archive.write(a.outdir / "old_rules.json", read(a.outdir, a.s30, a.index), why=WHY)
        log("old_rules.json written")
    else:
        run_all(a.outdir, a.s30, a.index, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
