"""The hold after a report (R241 a), asked of the companies that have left the index too and of companies no test had read.

    C=backend.backtest.hold_for_all_2026_12
    venv/bin/python -u -m $C OUTDIR --numbers --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --forms FORMS  # numbers.json
    venv/bin/python -u -m $C OUTDIR --fetch                                                                          # filings/, by number
    venv/bin/python -u -m $C OUTDIR --books --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --stored NOSTOPDIR [--workers 4]
    venv/bin/python -m $C OUTDIR --read --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR                   # hold_for_all.json
    venv/bin/python -u -m $C OUTDIR --why --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR [--workers 4]    # part 2's books
    venv/bin/python -m $C OUTDIR --read-why                                                                          # why_it_pays.json
    venv/bin/python -m $C OUTDIR --real --high HIGHDIR --index INDEXDIR --reports REPORTS.json --paths PATHDIR       # real_prices.json, part 3

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-30-apex-the-hold-after-a-report-asked-of-those-who-left-and-of-
companies-no-test-had-read-preregistration.md. S45 asked the index of the 397 companies outside our own list that are its members today, and
sold the others in its books, those that have left and our own names, as they always are. FORMS holds the insiders' forms (insiders_2026_12), by which a company that is gone has its number at the SEC; the
lists and prices are order_alone_2026_12's, and NOSTOPDIR holds no_stop_2026_12's part 2, whose books of today's form and of ten sessions
without a stop loss stand here too, after two draws of each have been made again and come out the same. Part 2 asks whether it is the report
that makes the hold pay (the same hold with every report's day moved to the middle of the quarter, and every trade kept as long, report or
not), and once more whether purchases right before a report should be left alone; the first part's books stand for the forms they share. Part 3 is S45's read on real five-minute prices
(past_reports_2026_12, whose PATHDIR and REPORTS these are) with everybody's reports.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import before_reports_2026_12 as br
from backend.backtest import direction_2026_12 as dr
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import insiders_2026_12 as ins
from backend.backtest import no_stop_2026_12 as ns
from backend.backtest import order_alone_2026_12 as oa
from backend.backtest import past_reports_2026_12 as pr
from backend.backtest import quality_2026_12 as qu
from backend.backtest import releases_2026_12 as rl
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-30-apex-the-hold-after-a-report-asked-of-those-who-left-and-of-companies-no-test-had-read-preregistration.md"
TODAY, HIS = sa.TODAY, "no stop loss, 10 sessions"
RULED, STAYED = "the hold as ruled", "the hold on those who stayed"
MOVED, EVERY = "the hold with every report's day moved", "every trade held 20 sessions"
PART_2 = (MOVED, EVERY, *br.LAST)
HOLD = 20                                    # sessions after the one that answers a report (R241 a)
LISTS = (oa.NEW, sa.INDEX)
MADE_AGAIN = (1, 2)                          # draws of the two stored forms that are made once more and must come out the same
RIGHT = 0.95                                 # of today's members, whose numbers are known, the share the forms have to find
EVEN = 50                                    # odds of 100: under it on either list the rule goes back to Niclas
HALF_WAY = 31                                # sessions a report's day is moved: the middle between two

_SHARED: dict = {}


# ── the companies' numbers, and the days of their reports ─────────────────────

def spans(d: pd.DataFrame) -> pd.DataFrame:
    """Each name's symbol and its first and last day in the tables. X~2 is the second company called X."""
    out = d.groupby("ticker")["date"].agg(["min", "max"])
    return out.assign(symbol=s5.plain(pd.Series([t.split("~")[0] for t in out.index], index=out.index, dtype=str)))


def numbers(new: Path, high: Path, s30: Path, index: Path, forms: Path) -> dict:
    """{list: {name: its number}} of everybody the books hold: today's members of the index by its own list, every other company by the forms;
    and how the forms do on those whose number is known."""
    held = wd.everybody(high / "s30", index)[0]
    both, ours = pd.concat({oa.NEW: spans(ia.table(new, s30)[0]), sa.INDEX: spans(held)}), set(held.loc[held["ours"], "ticker"])
    found = rl.by_forms(both, forms)
    now = dict(zip(s5.plain(pd.Series(list(qu.numbers(index)), dtype=str)), qu.numbers(index).values()))
    known = {t: now[s] for t, s in both.loc[sa.INDEX, "symbol"].items() if s in now}
    told = {t: found.get((sa.INDEX, t)) for t in known}
    right = sum(told[t] == n for t, n in known.items()) / len(known)
    if right < RIGHT:
        raise RuntimeError(f"the forms find {right:.0%} of the numbers that are known: the way is not used")
    out = {k: {t: n for (of, t), n in found.items() if of == k} for k in LISTS}
    out[sa.INDEX].update(known)
    return {**out, "stayed": sorted(set(known) - ours), "ours": sorted(ours), "of those known, right by the forms": right, "wrong": sorted(t for t, n in told.items() if n is not None and n != known[t]),
            "not found": sorted(t for t, n in told.items() if n is None), "names": {k: len(both.loc[k]) for k in LISTS}}


def ask(url: str) -> dict:
    import requests
    r = requests.get(url, headers=ins.who(), timeout=(5, 30))
    r.raise_for_status()
    return r.json()


def fetch(outdir: Path, asked: dict, log, get=ask) -> int:
    """Every company's filings that are not stored, one file a number, several at a time and no more questions a second than the SEC's bound."""
    folder, paced = outdir / "filings", rl.paced(rl.A_SECOND)
    left = sorted({str(n) for k in LISTS for n in asked[k].values()} - {p.stem for p in folder.glob("*.json")})
    with ThreadPoolExecutor(rl.THREADS) as pool:
        return sum(pool.map(lambda part: ar.fetch(folder, {n: int(n) for n in part}, lambda url: paced(get, url), 0.0, log), [left[k::rl.THREADS] for k in range(rl.THREADS)]))


def events(outdir: Path, days: list[str]) -> dict[str, dict[str, list[str]]]:
    """{list: {name: the sessions that answered its reports}}; a company that sends no such form has none."""
    asked, of = json.loads((outdir / "numbers.json").read_text()), ar.events_of(outdir / "filings", days)
    if lacks := {str(n) for k in LISTS for n in asked[k].values()} - set(of):
        raise RuntimeError(f"{len(lacks)} companies are not fetched: {sorted(lacks)[:5]}")
    out = {k: {t: of[str(n)] for t, n in asked[k].items() if of[str(n)]} for k in LISTS}
    return {**out, STAYED: {t: e for t, e in out[sa.INDEX].items() if t in set(asked["stayed"])}}


# ── the books ─────────────────────────────────────────────────────────────────

def moved(events: dict[str, list[str]], days: list[str]) -> dict[str, list[str]]:
    """Every report's day HALF_WAY sessions later, where nothing was reported."""
    at = {d: k for k, d in enumerate(days)}
    return {t: [days[at[d] + HALF_WAY] for d in es if d in at and at[d] + HALF_WAY < len(days)] for t, es in events.items()}


@contextmanager
def as_the_form(arm: str, events: dict[str, dict[str, list[str]]], days: list[str]) -> Iterator[None]:
    """The book's sales and purchases as `arm` has them, for this block. `events`: whose reports the hold goes by."""
    at = {d: k for k, d in enumerate(days)}
    if arm in (RULED, STAYED, MOVED):
        with sa.held_back(events[arm], HOLD, days):
            yield
    elif arm in br.LAST:
        with sa.held_back(events[RULED], HOLD, days), br.not_bought(br.barred(events[RULED], days, br.LAST[arm])):
            yield
    elif arm == EVERY:
        with sa.held_until(lambda t, k: end if k <= (end := at[t["entry_date"]] + HOLD) else None, days):
            yield
    else:
        yield


def out_of_the_hold(arm: str, got: dict, events: dict[str, dict[str, list[str]]], days: list[str]) -> int:
    """Trades of the finished book that something other than the stop loss (or the book's own end) sold before `arm` lets them go. It is
    read from what the book did, since what lies over the exits is only seen there (the lock's sale on a peak's own day, until 2026-12-30)."""
    at = {d: k for k, d in enumerate(days)}
    answers = {t: [at[d] for d in es if d in at] for t, es in events.get(arm if arm in (STAYED, MOVED) else RULED, {}).items()} if arm not in (TODAY, HIS, EVERY) else {}
    early = 0
    for (ticker, *_), (bought, sold, why) in zip(got["names"], got["exits"]):
        if why == "SL" or at[sold] >= len(days) - 1:
            continue
        kept = [e for e in answers.get(ticker, ()) if at[bought] < e <= at[sold]]
        early += arm == EVERY and at[sold] < at[bought] + HOLD or bool(kept) and at[sold] < kept[-1] + HOLD
    return early


def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    days = [d.isoformat() for d in sa._SHARED["pre"]["trading_days"]]
    with as_the_form(arm, _SHARED, days):
        got = sa.book(draw, keys=ns.EVERY.get(arm))
    if early := out_of_the_hold(arm, got, _SHARED, days):
        raise RuntimeError(f"{arm}, draw {draw}: {early} of {len(got['exits'])} trades were sold out of the hold")
    return ns.as_kept(arm, draw, got)


def the_stored(path: Path, arms: tuple[str, ...], again: list[dict]) -> list[dict]:
    """The books of `arms` that are stored; those made `again` have to be among them, to the last day."""
    there = {(b["arm"], b["draw"]): b for b in json.loads(path.read_text())["books"] if b["arm"] in arms}
    apart = [(b["arm"], b["draw"]) for b in again if b["returns"] != there[b["arm"], b["draw"]]["returns"]]
    if apart or not again:
        raise RuntimeError(f"{path.name}: not the stored books: {apart or 'none made again'}")
    return list(there.values())


def run_books(outdir: Path, new: Path, high: Path, s30: Path, index: Path, stored: Path, workers: int, log) -> None:
    """Part 1: the hold for everybody, on the index for those who stayed too, beside today's form and his."""
    _run(outdir, "hold", lambda k: (RULED, STAYED) if k == sa.INDEX else (RULED,), (TODAY, HIS), lambda w: stored / f"again_{w}.json", (new, high, s30, index), workers, log)


def run_why(outdir: Path, new: Path, high: Path, s30: Path, index: Path, workers: int, log) -> None:
    """Part 2, beside part 1's own books."""
    _run(outdir, "why", lambda k: PART_2, (TODAY, RULED), lambda w: outdir / f"hold_{w}.json", (new, high, s30, index), workers, log)


def _run(outdir: Path, name: str, arms: Callable[[str], tuple[str, ...]], known: tuple[str, ...], stored: Callable[[str], Path], folders: tuple, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, every = archive.producer(WHY), ar.sessions()
    told = events(outdir, every)
    for w, e in oa.each_list(outdir, *folders, lambda w: w in sa.WINDOWS[sa.OURS] or (outdir / f"{name}_{w}.json").exists()):
        days, k = sa._SHARED["days"], sa.INDEX if w.startswith(ht.INDEX) else oa.NEW
        sa._SHARED["order"] = oa.as_the_book_reads(e[e["date"].between(days[0], days[-1])], True)
        _SHARED = {RULED: told[k], STAYED: told[STAYED], MOVED: moved(told[k], every)}
        rows = list(_map(_job, [(a, n) for a in arms(k) for n in range(1, oa.DRAWS[oa.ORDER] + 1)] + [(a, n) for a in known for n in MADE_AGAIN], workers))
        before = the_stored(stored(w), known, [r for r in rows if r["arm"] in known])
        (outdir / f"{name}_{w}.json").write_text(json.dumps({"producer": started, "books": [r for r in rows if r["arm"] not in known] + before}))
        log(f"{w}: {len(rows)} books, {len(before)} stored ones beside them")


# ── the read ──────────────────────────────────────────────────────────────────

def singles(outdir: Path, folders: dict[str, tuple[Path, Path]]) -> dict:
    """The trades open at a report, held longer less as they went, and how much of each list has a known day. The index's are those outside our
    own list, as in S45."""
    days, spy, out = ar.sessions(), ht.spy_closes(outdir), {}
    told = events(outdir, days)
    for k, (folder, s30) in folders.items():
        close = pd.read_parquet(folder / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
        close, trades = close[close.index <= ar.LAST], ia.table(folder, s30)[0]
        d = ar.with_reactions(ar.around(trades, told[k], days), close, spy, days)
        parts = {k: d} | ({"the index's members of today": d[d["ticker"].isin(told[STAYED])], "those that have left it": d[~d["ticker"].isin(told[STAYED])]} if k == sa.INDEX else {})
        out |= {n: {"names": int(x["ticker"].nunique()), "of the list's names and days": len(x) / len(trades), **pr.of_list(x.reset_index(drop=True), close, days)} for n, x in parts.items()}
    return out


def answer(ruled: dict[str, dict], both: dict) -> str:
    """The note's table. `ruled`: list -> the hold as ruled less today's form."""
    alone = {k: r["the same at an equal swing"] for k, r in ruled.items()}
    if min(alone.values()) < EVEN or max(r["deeper by"] for r in ruled.values()) > ns.DEEPER:
        return "put to Niclas before it goes into demo: what he ruled on was read on those who stayed"
    if both["the same at an equal swing"] >= ns.PROBABLE:
        return "it goes into demo as ruled"
    return "it goes into demo as ruled, as probable and no more: asked once more of the unread quarter"


def his_form(his: dict[str, dict], both: dict) -> str:
    good = both["the same at an equal swing"] >= ns.PROBABLE and min(r["the same at an equal swing"] for r in his.values()) >= EVEN
    return "put to him as another form for the day the hold goes in" if good else "nothing"


def read(outdir: Path, new: Path, high: Path, s30: Path, index: Path) -> dict:
    books = {k: sa.stored_books(outdir, "hold", oa.WINDOWS[k]) for k in LISTS}
    if len({c for _, c in books.values()}) != 1:
        raise ValueError("the two lists were run on different commits")
    runs = {k: r for k, (r, _) in books.items()}
    joint = oa.half_in_each(runs[sa.INDEX], runs[oa.NEW])
    ruled, his = ({k: ns.of_arm(runs[k], a, b, 1) for k in LISTS} for a, b in ((RULED, TODAY), (HIS, RULED)))
    together = {"the hold as ruled less today's form": oa.with_interval(joint, RULED, TODAY), "his form less the hold as ruled": oa.with_interval(joint, HIS, RULED)}
    was = json.loads((outdir / "numbers.json").read_text())
    return {"run at commit": next(iter(books.values()))[1], "the answer": answer(ruled, together["the hold as ruled less today's form"]), "his form": his_form(his, together["his form less the hold as ruled"]),
            "the hold as ruled less today's form": ruled, "his form less the hold as ruled": his, "the two lists together": together,
            "the index, the hold on those who stayed": {"less today's form": ns.of_arm(runs[sa.INDEX], STAYED, TODAY, 1), "the hold as ruled less it": ns.of_arm(runs[sa.INDEX], RULED, STAYED, 1)},
            "the numbers": {**{k: was[k] for k in ("names", "wrong", "not found", "of those known, right by the forms")}, "with a number": {k: len(was[k]) for k in (*LISTS, "stayed", "ours")}},
            "trade by trade": singles(outdir, {oa.NEW: (new, s30), sa.INDEX: (index, high / "s30")})}


# ── part 2 ────────────────────────────────────────────────────────────────────

def why_it_pays(ruled_less_moved: float, moved_less_today: float) -> str:
    """The note's table A, on the two lists together (odds of 100)."""
    if ruled_less_moved >= ns.PROBABLE:
        return "it is the report: the rule and its reason stand"
    if moved_less_today >= ns.PROBABLE:
        return "what pays is to hold on, and not the report"
    return "not told apart: the rule goes in by its own odds, and its reason is not known"


def better(each: dict[str, dict], both: dict, looks: int) -> bool:
    """Whether a form is put to Niclas: at SURE on the two together after the looks, no list under even, no fall much deeper."""
    alone = [r["the same at an equal swing"] for r in each.values()]
    return 100 - looks * (100 - both["the same at an equal swing"]) >= ns.SURE and min(alone) >= EVEN and max(r["deeper by"] for r in each.values()) <= ns.DEEPER


def bought_when(stops: dict[str, tuple[dict, dict]]) -> str:
    """Table B. `stops`: {stop: (list -> it less the hold as ruled, the two together)}."""
    if good := [a for a, (each, both) in stops.items() if better(each, both, len(stops))]:
        return f"put to Niclas: {', '.join(good)}"
    if all(both["the same at an equal swing"] <= EVEN for _, both in stops.values()):
        return "bought to the last day: the shadow's rule is struck as planned"
    return "bought to the last day, and asked once more of the unread quarter"


def read_why(outdir: Path) -> dict:
    books = {k: sa.stored_books(outdir, "why", oa.WINDOWS[k]) for k in LISTS}
    if len({c for _, c in books.values()}) != 1:
        raise ValueError("the two lists were run on different commits")
    runs = {k: r for k, (r, _) in books.items()}
    joint = oa.half_in_each(runs[sa.INDEX], runs[oa.NEW])

    def told(arm: str, base: str) -> tuple[dict, dict]:
        return {k: ns.of_arm(runs[k], arm, base, 1) for k in LISTS}, oa.with_interval(joint, arm, base)
    pairs = {f"{a}, less {b}": told(a, b) for a, b in ((RULED, MOVED), (MOVED, TODAY), (EVERY, RULED), (EVERY, TODAY), *((a, RULED) for a in br.LAST))}
    odds = {k: both["the same at an equal swing"] for k, (_, both) in pairs.items()}
    return {"run at commit": next(iter(books.values()))[1], "why it pays": why_it_pays(odds[f"{RULED}, less {MOVED}"], odds[f"{MOVED}, less {TODAY}"]),
            "every trade held as long": "put to Niclas as the wider rule" if better(*pairs[f"{EVERY}, less {RULED}"], 2) else "the hold stays a report's",
            "purchases before a report": bought_when({a: pairs[f"{a}, less {RULED}"] for a in br.LAST}), **{k: {**each, "the two lists together": both} for k, (each, both) in pairs.items()}}


# ── part 3 ────────────────────────────────────────────────────────────────────

def real_prices(outdir: Path, high: Path, index: Path, reports: Path, paths: Path) -> dict:
    """The trades with stored five-minute prices, held longer less as they went, with everybody's reports on the index."""
    days, spy = ar.sessions(), ht.spy_closes(outdir)
    bars = pd.read_parquet(index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    own = ar.closes_of(dr.one_series([pd.read_parquet(high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS]))
    told = events(outdir, days)
    lists = {pr.INDEX: (told[sa.INDEX], bars[bars.index <= ar.LAST]), pr.OURS: (ar.ours_of(reports, days), own)}
    t = pr.real_trades(paths)
    d = {k: ar.with_reactions(ar.around(t[t["list"] == k].reset_index(drop=True), e, days), c, spy, days) for k, (e, c) in lists.items()}
    got = pr.on_real_prices({k: (d[k], c) for k, (_, c) in lists.items()}, days)
    both = got[f"both lists, at least {HOLD} sessions after"]
    alone = [got[k][f"at least {HOLD} sessions after"]["mean"] for k in lists]
    said = "the rule stands on real prices too" if both["gain a trade"] >= pr.HALF and both["odds of 100"] >= pr.SURE and min(alone) > 0 else "asked once more of the unread quarter" if both["gain a trade"] > 0 else "put to Niclas: the books rest on a daily model"
    open_ = d[pr.INDEX][d[pr.INDEX]["early"].notna()]["ticker"].isin(told[STAYED])
    return {**got, "the answer": said, "the index's trades open at a report": {"of members of today": int(open_.sum()), "of those that have left": int((~open_).sum())}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = {"numbers": ("new", "high", "s30", "index", "forms"), "fetch": (), "books": ("new", "high", "s30", "index", "stored"), "read": ("new", "high", "s30", "index"),
             "why": ("new", "high", "s30", "index"), "read-why": (), "real": ("high", "index", "reports", "paths")}
    for name in dict.fromkeys(n for ns_ in needs.values() for n in ns_):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=4)
    what = ap.add_mutually_exclusive_group(required=True)
    for name in needs:
        what.add_argument(f"--{name}", dest="what", action="store_const", const=name)
    a = ap.parse_args(argv)
    if lacks := [n for n in needs[a.what] if getattr(a, n) is None]:
        ap.error(f"--{a.what} needs {', '.join('--' + n for n in lacks)}")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.what == "numbers":
        got = numbers(a.new, a.high, a.s30, a.index, a.forms)
        archive.write(a.outdir / "numbers.json", got, why=WHY)
        log(f"numbers: {({k: len(got[k]) for k in LISTS})} of {got['names']}; of those known, right by the forms {got['of those known, right by the forms']:.3f}, wrong {got['wrong']}, not found {len(got['not found'])}")
    elif a.what == "fetch":
        log(f"{fetch(a.outdir, json.loads((a.outdir / 'numbers.json').read_text()), log)} companies fetched")
    elif a.what == "books":
        run_books(a.outdir, a.new, a.high, a.s30, a.index, a.stored, a.workers, log)
    elif a.what == "why":
        run_why(a.outdir, a.new, a.high, a.s30, a.index, a.workers, log)
    elif a.what == "read-why":
        archive.write(a.outdir / "why_it_pays.json", read_why(a.outdir), why=WHY)
        log("why_it_pays.json written")
    elif a.what == "real":
        archive.write(a.outdir / "real_prices.json", real_prices(a.outdir, a.high, a.index, a.reports, a.paths), why=WHY)
        log("real_prices.json written")
    else:
        archive.write(a.outdir / "hold_for_all.json", read(a.outdir, a.new, a.high, a.s30, a.index), why=WHY)
        log("hold_for_all.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
