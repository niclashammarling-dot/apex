"""The old rules on demo's new form: macro days, VIX at 30, the sector fund's fall, and the rest after a stop or a no (the apex Friday
12-25 order, rows 6, 8 and 9; S13, S14, the ETF penalty and cooloff cards; Niclas 2026-12-23: "Fortsätt med fredagen").

    venv/bin/python -u -m backend.backtest.old_rules_2026_12 OUTDIR --s30 S30DIR [--workers 3]                      # the books, our own list
    venv/bin/python -u -m backend.backtest.old_rules_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR [--workers 3]     # the books, the index as it was
    venv/bin/python -u -m backend.backtest.old_rules_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --high [--workers 3]  # the days of a high VIX, which both tables lack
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
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backend.backtest import add_to_held_2026_12 as ah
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


def _run(outdir: Path, window: str, started: dict, draws: list[int], workers: int, log, arms: list[str] | None = None, name: str = "rules") -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    rows = list(_map(_job, [(a, n) for a in arms or arms_of(window) for n in draws], workers))
    vix = {d.isoformat(): _SHARED["pre"]["vix_cache"].get(d.isoformat()) for d in _SHARED["pre"]["trading_days"]}
    (outdir / f"{name}_{window}.json").write_text(json.dumps({"producer": started, "books": rows, "vix": vix}))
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


# ── the days of a high VIX ────────────────────────────────────────────────────
# Both tables were made for books that buy nothing at VIX 30, so they lack those days (seen when the rule's book on the index came out the
# same without it as with it). The same trades by the same code, for those days alone, laid beside the rest; the order's weights stay.

def turned(vix: dict[str, float], days: list[str]) -> dict[str, float]:
    """A VIX that lets in what the limit keeps out, and keeps out the rest."""
    return {d: 0.0 if vix.get(d, 0.0) >= VIX else math.inf for d in days}


@contextmanager
def high_days_alone():
    """The windows prepared with their VIX turned, for this block."""
    plain = rb._prepare

    def prepared(w: str, outdir: Path) -> dict:
        pre = plain(w, outdir)
        return {**pre, "vix_cache": turned(pre["vix_cache"], [d.isoformat() for d in pre["trading_days"]])}
    rb._prepare = prepared
    try:
        yield
    finally:
        rb._prepare = plain


def laid_beside(source: Path, target: Path, added: dict[str, pd.DataFrame]) -> None:
    """`source`'s files in `target`, the tables named in `added` with their new rows; a day in both is refused."""
    target.mkdir(parents=True, exist_ok=True)
    for f in source.iterdir():
        if f.is_file() and f.name not in added and not (target / f.name).exists():
            (target / f.name).symlink_to(f.resolve())
    for name, more in added.items():
        old = pd.read_parquet(source / name)
        if set(old["date"]) & set(more["date"]):
            raise ValueError(f"{name}: {len(set(old['date']) & set(more['date']))} of the added days stand in it already")
        (pd.concat([old, more[list(old.columns)]], ignore_index=True) if len(more) else old).to_parquet(target / name, index=False)


def our_trades(w: str, outdir: Path, demo: dict, workers: int) -> pd.DataFrame:
    """direction_2026_12's table for one window, the days of a high VIX alone."""
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    with high_days_alone():
        pre = rb._prepare(w, outdir)
    with only_open(all_open=True):
        P = ld.panels(pre)
    ah._SHARED = {"pre": pre, "P": P, "files": {"demo": demo}}
    d = dr.name_days(pre, P, VIX)
    cells = list(zip(d["i"], d["j"]))
    got = {(i, j): rest for part in _map(ah._trade_job, [cells[k:k + dr.CHUNK] for k in range(0, len(cells), dr.CHUNK)], workers) for i, j, *rest in part}
    d = d.drop(columns=["i", "j"])
    return d.join(pd.DataFrame([got[c] for c in cells], columns=["pnl", "reason", "hold"], index=d.index))


def places(s30: Path, high: set[str]) -> dict[tuple[str, str], float]:
    """package_2026_12.order_scores with the weights fitted as they were, without the days of a high VIX."""
    d, _ = dr.table(s30, unfinished=True)
    done, _ = dr.table(s30)
    new, _ = dr.chosen_scores(done[~done["date"].isin(high)], d)
    d = d.assign(new=new).dropna(subset=["new"])
    return dict(zip(zip(d["ticker"], d["date"]), d.groupby("date")["new"].rank(pct=True).astype(float)))


def as_before(new: dict, old: dict, high: set[str], day) -> None:
    """The control: no other day may have another order than it had."""
    apart = [k for k in set(old) | {k for k in new if day(k) not in high} if new.get(k) != old.get(k)]
    if apart:
        raise RuntimeError(f"{len(apart)} orders of other days changed, the first {min(apart)}")


def run_high(outdir: Path, s30: Path, index: Path, workers: int, log) -> None:
    """The two tables with the days they lack, then demo's form of Saturday and the book without the rule on both lists."""
    global _SHARED
    demo, _ = rb.files()
    started = archive.producer(WHY)
    ours, theirs = outdir / "s30", outdir / "index"
    if not (ours / "names_IS.parquet").exists():
        more = {}
        for w in wh.RUNS:
            more[f"names_{w}.parquet"] = our_trades(w, outdir, demo, workers)
            log(f"{w}: {len(more[f'names_{w}.parquet'])} names and days at a high VIX")
        laid_beside(s30, ours, more)
    if not (theirs / "trades_IS.parquet").exists():
        alone = outdir / "index-high"
        alone.mkdir(exist_ok=True)
        for f in ("bars.parquet", "members.csv", "current.csv"):
            if not (alone / f).exists():
                (alone / f).symlink_to((index / f).resolve())
        with high_days_alone():
            ia.run_all(alone, s30, workers, log)
        laid_beside(index, theirs, {f"trades_{w}.parquet": pd.read_parquet(alone / f"trades_{w}.parquet") for w in wd.WINDOWS})
    high = {d for w in wh.RUNS for d, v in json.loads((outdir / f"rules_{w}.json").read_text())["vix"].items() if v is not None and v >= VIX}
    place = places(ours, high)
    as_before(place, pk.order_scores(s30), high, lambda k: k[1])
    for w, (a, b) in wh.RUNS.items():
        if not (outdir / f"vix_{w}.json").exists():
            pre = rb._prepare(w, outdir)
            _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "window": w, "demo": demo, "place": {k: v for k, v in place.items() if a <= k[1] <= b} or None}
            _run(outdir, w, started, rb.DRAWS, workers, log, [TODAY, NO_VIX], "vix")
    d, _ = wd.everybody(ours, theirs)
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    asked, bars, of = wd.the_days_order(d, weights), pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv")
    as_before(asked, wd.the_days_order(wd.everybody(s30, index)[0], weights), high, lambda k: k)
    for w in wd.WINDOWS:
        if not (outdir / f"vix_{ht.INDEX}_{w}.json").exists():
            pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
            _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "window": f"{ht.INDEX}_{w}", "demo": demo, "asked": asked, "start": max(d["date"].min(), pre["trading_days"][0].isoformat())}
            _run(outdir, f"{ht.INDEX}_{w}", started, list(range(1, ht.INDEX_DRAWS + 1)), workers, log, [TODAY, NO_VIX], "vix")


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

def of_books(runs: dict[str, list[dict]], arms: tuple[str, ...] = tuple(ARMS)) -> dict:
    """Every arm of one list against the book as on Saturday; the macro days only over the windows their calendar covers."""
    out = {}
    for a in arms:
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


def the_same_book(before: dict[str, dict], now: dict[str, dict]) -> int:
    """The other control: demo's form of Saturday on the widened tables is the very book it was, in every window and draw."""
    n = 0
    for w, x in now.items():
        was = {r["draw"]: r["returns"] for r in before[w]["books"] if r["arm"] == TODAY}
        for r in x["books"]:
            if r["arm"] == TODAY:
                n += 1
                if r["returns"] != was[r["draw"]]:
                    raise RuntimeError(f"{w}, draw {r['draw']}: the book as on Saturday is another on the widened tables")
    return n


def read(outdir: Path, s30: Path, index: Path) -> dict:
    ours, commit = _stored(outdir, list(wh.RUNS))
    theirs, other = _stored(outdir, [f"{ht.INDEX}_{w}" for w in wd.WINDOWS])
    if commit != other:
        raise ValueError(f"our list was run at {commit}, the index at {other}")
    ours_high, at = _stored(outdir, list(wh.RUNS), "vix")
    theirs_high, _ = _stored(outdir, [f"{ht.INDEX}_{w}" for w in wd.WINDOWS], "vix")
    same = the_same_book(ours, ours_high) + the_same_book(theirs, theirs_high)
    vix = {d: v for x in ours.values() for d, v in x["vix"].items() if v is not None}
    high = {d for d, v in vix.items() if v >= VIX}
    raw = json.loads((s30 / "runs_IS.json").read_text())
    moves = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    a, _ = dr.table(s30)
    b, _ = ia.table(index, s30)
    b = b[b["reason"] != "END"].reset_index(drop=True)
    b = b.assign(sector=b["ticker"].map(ia.sectors(index / "current.csv")))
    every = {"our own list": dr.table(outdir / "s30")[0], "the index as it was": ia.table(outdir / "index", outdir / "s30")[0].query("reason != 'END'")}
    out: dict = {"run at commit": commit, "the days of a high VIX at commit": at, "books found the same on the widened tables": same}
    for name, d, runs, more in (("our own list", a, ours, ours_high), ("the index as it was", b, theirs, theirs_high)):
        sessions = sorted(set(d["date"]))
        covered = {x for x in sessions if x >= wh.RUNS["OOS"][0]}
        books = of_books({w: x["books"] for w, x in runs.items()})
        books[NO_VIX] = of_books({w: x["books"] for w, x in more.items()}, (TODAY, NO_VIX))[NO_VIX]
        out[name] = {"names and days": len(d), "A. macro days": days_apart(d, macro_days(sorted(covered)), covered), "B. VIX at 30": days_apart(every[name], high, set(vix)),
                     "C. the fund's fall": fund_falls(d, moves, raw["sector_etf"]), "D. after a stop": after_a_stop(d, sessions), "books": books}
    got = json.loads((outdir / "answers.json").read_text())
    return {**out, "E. the second answer": got.get("result", got)}


def _stored(outdir: Path, windows: list[str], name: str = "rules") -> tuple[dict[str, dict], str]:
    raw = {w: json.loads((outdir / f"{name}_{w}.json").read_text()) for w in windows}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    return raw, commits.pop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--high", action="store_true", help="the days of a high VIX, which both tables lack, and the VIX rule's books with them")
    ap.add_argument("--answers", action="store_true", help="the second answer, from both books' own rows")
    ap.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "apex.db")
    ap.add_argument("--read", action="store_true", help="read what is stored")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    if (a.read or a.high) and not (a.s30 and a.index):
        ap.error("--read and --high need --s30 and --index")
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
    elif a.high:
        run_high(a.outdir, a.s30, a.index, a.workers, log)
    else:
        run_all(a.outdir, a.s30, a.index, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
