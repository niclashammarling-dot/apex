"""S42 part 2 and S45 part 2 as whole books: the names of a falling sector put first, and a trade held back past a company's report.

    venv/bin/python -u -m backend.backtest.first_and_held_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --plateau PLATEAUDIR --reports REPORTS.json --filings FILINGS [--workers 3]
    … --risen                                                                                                                # the fourth look alone, beside its plain form
    venv/bin/python -m backend.backtest.first_and_held_2026_12 OUTDIR --read [--risen]                                       # first_and_held.json, risen.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s42-part-2-… § The book and 2026-12-24-apex-s45-…
§ Part 2, The book. The books are saturday_2026_12's. The reports begin in 2015, so the trades held back are read over the windows from then.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from bisect import bisect_right
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import fund_depth_2026_12 as fd
from backend.backtest import odds_2026_12 as od
from backend.backtest import past_reports_2026_12 as pr
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-preregistration.md"
NEWLY, LONG, BOTH = "a fund newly under its average first", "a fund long under it first", "both first"
UNDER = {NEWLY: ("1 to 5 sessions",), LONG: ("more than 60 sessions",), BOTH: ("1 to 5 sessions", "more than 60 sessions")}
NEVER_MET = "nobody put first, nobody held back"       # the control: both ways to change a book, with nothing to change
SURE = 90                                    # odds of 100 on the index after the looks
SEEN = 60                                    # and on our own list
LOOKS = 3                                    # of each question
DEEPER = 0.02                                # points the worst window's fall may grow
FAR = 9.0                                    # a target nobody reaches

_SHARED: dict = {}


def held(h: int) -> str:
    return f"held at least {h} sessions after a report"


HELD = {held(h): h for h in pr.AT_LEAST}
PLAIN = held(pr.AT_LEAST[-1])
RISEN = f"{PLAIN} it rose on"
FIRST = (NEWLY, LONG, BOTH)
WITH_REPORTS = {sa.OURS: ("OOS", "IS"), sa.INDEX: sa.WINDOWS[sa.INDEX]}


# ── the names put first ───────────────────────────────────────────────────────

def put_first(told: pd.DataFrame, etf: dict[str, str]) -> dict[str, set[tuple[str, str]]]:
    """{arm: (sector, day) whose fund stands so}."""
    of: dict[str, list[str]] = {}
    for s, f in etf.items():
        of.setdefault(f, []).append(s)
    out = {}
    for arm, names in UNDER.items():
        so = np.zeros(len(told), bool)
        for n in names:
            so |= told["under for"].between(*fd.UNDER_FOR[n]).to_numpy()
        out[arm] = {(s, d) for d, f in zip(told["date"][so], told["fund"][so]) for s in of.get(f, ())}
    return out


def _ahead(c: dict, day: str, chosen: set[tuple[str, str]]) -> dict:
    """The candidate in the upper half of the order when its sector is chosen, else in the lower; the places within a half are as they were."""
    return {**c, "signal_score": c["signal_score"] / 2 + (0.5 if (c["sector"], day) in chosen else 0.0)}


@contextmanager
def ahead(chosen: set[tuple[str, str]]):
    """sa.book's candidates with the chosen sectors' put before the others, for this block, whichever way the window tells its order."""
    from backend.backtest import engine_fast as ef
    order, plain = sa._SHARED["order"], ef._get_candidates_from_cache
    if isinstance(order, dict) and sa._SHARED["window"].startswith(sa.ht.INDEX):
        sa._SHARED["order"] = {day: [_ahead(c, day, chosen) for c in names] for day, names in order.items()}
    elif order is not None:
        sector = sa._SHARED["pre"]["ticker_sector"]
        sa._SHARED["order"] = {(t, day): v / 2 + (0.5 if (sector.get(t), day) in chosen else 0.0) for (t, day), v in order.items()}
    else:
        ef._get_candidates_from_cache = lambda signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw: [
            _ahead(c, today_str, chosen) for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw)]
    try:
        yield
    finally:
        sa._SHARED["order"], ef._get_candidates_from_cache = order, plain


# ── the trades held back ──────────────────────────────────────────────────────

@contextmanager
def held_back(events: dict[str, list[str]], h: int, days: list[str]):
    """engine_fast's exits with a trade that stood open at a report kept until `h` sessions after the market's answer, for this block: what
    would have sold it in between sells it at that session's close, and the stop loss alone is in force until then."""
    from backend.backtest import engine_fast as ef
    plain, at = ef._check_exits_fast, {d: k for k, d in enumerate(days)}
    answers = {t: [at[d] for d in es if d in at] for t, es in events.items()}

    def until(t: dict, k: int) -> int | None:
        e = answers.get(t["ticker"], ())
        n = bisect_right(e, k) - 1
        return e[n] + h if n >= 0 and e[n] > at[t["entry_date"]] and k <= e[n] + h else None

    def checked(open_trades, price_cache, today, today_str, tp, sl, tdays, tsl, trigger, trail, **kw):
        k, free, out = at[today_str], [], []
        for t in open_trades:
            end = until(t, k)
            if end is None:
                free.append(t)
                continue
            copy = dict(t)
            if t.get("due"):                                                 # its own exit has come: the stop loss alone, from the day after
                copy.update(tp=FAR, pl_trig=None, pl_trail=None)
                hit = plain([copy], price_cache, today, today_str, FAR, sl, math.inf, None, None, None, **kw)
            else:
                hit = plain([copy], price_cache, today, today_str, tp, sl, tdays, tsl, trigger, trail, **kw)
            if hit and hit[0]["record"]["exit_reason"] == "SL":
                out.append({"_trade": t, "record": hit[0]["record"]})
                continue
            if hit:
                t["due"] = hit[0]["record"]["exit_reason"]
            elif "peak_price" in copy:
                t["peak_price"] = copy["peak_price"]
            now = price_cache.get((t["ticker"], today_str))
            if k == end and t.get("due") and now:
                pnl = now / t["entry_price"] - 1
                out.append({"_trade": t, "record": ef.TradeRecord(ticker=t["ticker"], sector=t["sector"], entry_date=t["entry_date"], exit_date=today_str, entry_price=t["entry_price"], exit_price=round(now, 4),
                                                                 shares=t["shares"], amount=t["amount"], pnl=round(t["amount"] * pnl, 2), pnl_pct=round(pnl, 4), outcome="WIN" if pnl >= 0 else "LOSS", exit_reason=t["due"],
                                                                 signal_score=t["signal_score"], days_held=ef._trading_days_count(t["entry_date"], today_str, kw.get("session_calendar", True)))})
        return out + (plain(free, price_cache, today, today_str, tp, sl, tdays, tsl, trigger, trail, **kw) if free else [])
    ef._check_exits_fast = checked
    try:
        yield
    finally:
        ef._check_exits_fast = plain


def rose_on(events: dict[str, list[str]], close: pd.DataFrame) -> dict[str, list[str]]:
    """Of each name's reports, those its own share rose on the day the market answered."""
    up = close.ffill().pct_change(fill_method=None) > 0
    return {t: [d for d in es if d in up.index and bool(up.at[d, t])] if t in up else [] for t, es in events.items()}


# ── the books ─────────────────────────────────────────────────────────────────

def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s, days = _SHARED, [d.isoformat() for d in sa._SHARED["pre"]["trading_days"]]
    if arm in FIRST:
        way = ahead(s["first"][arm])
    elif arm in HELD:
        way = held_back(s["events"], HELD[arm], days)
    elif arm == RISEN:
        way = held_back(s["risen"], HELD[PLAIN], days)
    else:
        way = nullcontext()
    if arm == NEVER_MET:
        with ahead(set()), held_back({}, pr.AT_LEAST[0], days):
            got = sa.book(draw)
    else:
        with way:
            got = sa.book(draw)
    return {"arm": arm, "draw": draw, **sa.kept(got), "sessions held": float(np.mean([h for *_, h in got["log"]]))}


def run_all(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, reports: Path, filings: Path, workers: int, log, risen: bool = False) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, days = archive.producer(WHY), ar.sessions()
    etf = json.loads((s30 / "runs_IS.json").read_text())["sector_etf"]
    moves = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    first = put_first(fd.standing(moves[[f for f in sorted(set(etf.values()) - {None}) if f in moves]]), etf)
    every = ar.events_of(filings, days)
    events = {sa.OURS: ar.ours_of(reports, days), sa.INDEX: every | {t.replace(".", "-"): e for t, e in every.items()}}          # the index writes BRK.B, our own list BRK-B
    log("; ".join(f"{a}: {len(x)} sectors and days" for a, x in first.items()))
    name, up = "risen" if risen else "first_and_held", {}
    if risen:
        bars = pd.read_parquet(index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
        own = ar.closes_of(dr.one_series([pd.read_parquet(high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS]))
        # the index as it was holds our own list's names too: their reports are the SEC's, their closes our own table's
        up = {sa.OURS: rose_on(events[sa.OURS], own), sa.INDEX: rose_on(events[sa.INDEX], bars.join(own[[t for t in own if t not in bars]], how="outer"))}
        log("; ".join(f"{k}: {sum(map(len, up[k].values()))} of {sum(map(len, events[k].values()))} reports rose" for k in up))
    for w in sa.each_window(outdir, high, s30, index, lambda w: (outdir / f"{name}_{w}.json").exists() or risen and w not in {x for ws in WITH_REPORTS.values() for x in ws}):
        k = sa.INDEX if w.startswith(sa.ht.INDEX) else sa.OURS
        _SHARED = {"first": first, "events": events[k], "risen": up.get(k)}
        arms = (sa.TODAY, PLAIN, RISEN) if risen else (sa.TODAY, *FIRST, *(HELD if w in WITH_REPORTS[k] else ()))
        rows = list(_map(_job, [(a, n) for a in arms for n in sa.draws(w)] + [(NEVER_MET, 1)], workers))
        same = sa.as_m2s(rows, plateau, w)
        one, told = (next(r["returns"] for r in rows if r["arm"] == a and r["draw"] == 1) for a in (sa.TODAY, NEVER_MET))
        if one != told:
            raise RuntimeError(f"{w}: with nobody put first and nobody held back the book is not the reference")
        (outdir / f"{name}_{w}.json").write_text(json.dumps({"producer": started, "books": [r for r in rows if r["arm"] != NEVER_MET]}))
        log(f"{w}: {len(rows)} books, the reference is M2's in {same} draws, the control holds")


# ── the read ──────────────────────────────────────────────────────────────────

def of_arm(runs: dict[str, list[dict]], arm: str) -> dict:
    def worst(a: str) -> float:
        return max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in runs.values())

    def mean(a: str, k: str) -> float:
        return float(np.mean([r[k] for rows in runs.values() for r in rows if r["arm"] == a]))
    o = od.of_books(runs, arm, sa.TODAY)
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows", "swing, with and without")
    return {"a year": wd.growth(runs, arm), "a year as on Saturday": wd.growth(runs, sa.TODAY), **{k: o[k] for k in keep}, "after the looks": max(0.0, 100 - LOOKS * (100 - o["the same at an equal swing"])),
            "worst window's fall": worst(arm), "deeper by": worst(arm) - worst(sa.TODAY), "invested": [mean(a, "invested") for a in (arm, sa.TODAY)], "sessions held": [mean(a, "sessions held") for a in (arm, sa.TODAY)], "trades": [mean(a, "trades") for a in (arm, sa.TODAY)], "by year": by_year(runs, arm)}


def by_year(runs: dict[str, list[dict]], arm: str) -> dict[str, float]:
    """The arm's lead each calendar year, the mean of its draws."""
    d = od._daily_lead(runs, arm, sa.TODAY)
    return {str(y): float(np.expm1(v)) for y, v in d.groupby(d["date"].str[:4])["lead"].sum().items()}


def answer(index: dict, ours: dict) -> str:
    return "put to him" if index["after the looks"] >= SURE and ours["the same at an equal swing"] >= SEEN and max(index["deeper by"], ours["deeper by"]) <= DEEPER else "no use in a book"


def read_risen(outdir: Path) -> dict:
    """The fourth look: the plain form and the one after a rise, each against the reference, and the one against the other."""
    books = {k: sa.stored_books(outdir, "risen", w) for k, w in WITH_REPORTS.items()}
    if len({c for _, c in books.values()}) != 1:
        raise ValueError("the two lists were run on different commits")
    out = {k: {a: of_arm(runs, a) for a in (PLAIN, RISEN)} | {"the second less the first": od.of_books(runs, RISEN, PLAIN)} for k, (runs, _) in books.items()}
    better = all(x[RISEN]["gain a year at an equal swing"] > x[PLAIN]["gain a year at an equal swing"] for x in out.values())
    return {"run at commit": next(iter(books.values()))[1], "the form put to him": RISEN if better else PLAIN, **out}


def read(outdir: Path) -> dict:
    books = {k: sa.stored_books(outdir, "first_and_held", w) for k, w in sa.WINDOWS.items()}
    commits = {c for _, c in books.values()}
    if len(commits) != 1:
        raise ValueError(f"the two lists were run on different commits: {sorted(commits)}")
    out = {k: {a: of_arm({w: rows for w, rows in runs.items() if a in FIRST or w in WITH_REPORTS[k]}, a) for a in (*FIRST, *HELD)} for k, (runs, _) in books.items()}
    return {"run at commit": commits.pop(), "the answers": {a: answer(out[sa.INDEX][a], out[sa.OURS][a]) for a in (*FIRST, *HELD)}, **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = ("high", "s30", "index", "plateau", "reports", "filings")
    for name in needs:
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--risen", action="store_true", help="the fourth look: held only after a rise")
    a = ap.parse_args(argv)
    if not a.read and not all(getattr(a, n) for n in needs):
        ap.error(f"a run needs {', '.join('--' + n for n in needs)}")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        name, got = ("risen.json", read_risen) if a.risen else ("first_and_held.json", read)
        archive.write(a.outdir / name, got(a.outdir), why=WHY)
        log(f"{name} written")
    else:
        run_all(a.outdir, a.high, a.s30, a.index, a.plateau, a.reports, a.filings, a.workers, log, a.risen)
    return 0


if __name__ == "__main__":
    sys.exit(main())
