"""No stop loss, and out sooner: after a report, and in every trade (Niclas 2026-12-30: "Vad sägs om ingen stop loss och kortare time stop?
Tex 10, 15 eller 20 dagar?").

    venv/bin/python -u -m backend.backtest.no_stop_2026_12 OUTDIR --books --high HIGHDIR --s30 S30DIR --index INDEXDIR --plateau PLATEAUDIR --reports REPORTS.json --filings FILINGS --before S45DIR [--workers 4]
    venv/bin/python -u -m backend.backtest.no_stop_2026_12 OUTDIR --real --paths PATHDIR --part4 PART4.json          # no_stop_real.json
    venv/bin/python -m backend.backtest.no_stop_2026_12 OUTDIR --read                                              # no_stop.json, both together
    venv/bin/python -u -m backend.backtest.no_stop_2026_12 OUTDIR --again --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR [--workers 4]
    venv/bin/python -m backend.backtest.no_stop_2026_12 OUTDIR --read-again --order ORDERDIR                       # no_stop_again.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-30-apex-no-stop-loss-and-a-shorter-time-stop-preregistration.md.
The books are saturday_2026_12's and the hold after a report first_and_held_2026_12's; S45DIR holds that one's part 4, whose two arms must come
out the same here. PATHDIR is target_path_2026_12's (5,912 trades and their five-minute bars), PART4 exit_grid_2026_12's result. --again is the
note's part 2, the same question on companies no test had read and on the index, on the lists and prices of order_alone_2026_12: today's form
must come out as that one's books of the order, in ORDERDIR.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import exit_grid_2026_12 as eg
from backend.backtest import first_and_held_2026_12 as fh
from backend.backtest import odds_2026_12 as od
from backend.backtest import order_alone_2026_12 as oa
from backend.backtest import profit_metrics as pm
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import wide_2026_12 as wd
from backend.backtest.saturday_2026_12 import held_back

WHY = "raw/notes/2026-12/2026-12-30-apex-no-stop-loss-and-a-shorter-time-stop-preregistration.md"
NEVER = 1.0                                  # a stop loss nobody meets: a share can fall 100 per cent and no more
SESSIONS = [10, 15, 20]                      # his
NOW = 25                                     # demo's time stop
RULED = "after a report 20 sessions, the stop loss in force"                     # R241 a; fell 2026-12-30, before it went in
FREE = {f"after a report {h} sessions, nobody sells": (h, False) for h in SESSIONS}
AFTER = {**FREE, **{f"after a report {h} sessions, the stop loss in force": (h, True) for h in SESSIONS}}
NO_STOP = {f"no stop loss, {t} sessions": {"stop_loss_pct": NEVER, "max_hold_days": t} for t in (*SESSIONS, NOW)}
EVERY = {**NO_STOP, **{f"the stop loss kept, {t} sessions": {"max_hold_days": t} for t in SESSIONS}}
ASKED = {"after a report": [f"after a report {h} sessions, nobody sells" for h in SESSIONS[:2]], "every trade": [f"no stop loss, {t} sessions" for t in SESSIONS]}
WAS = {RULED: fh.PLAIN, f"after a report {SESSIONS[-1]} sessions, nobody sells": fh.FREE}                 # an arm here -> the same one in S45 part 4
LOOKS = 3                                    # of each question: yesterday's 20 sessions is one of the first's
SURE, PROBABLE, SEEN = 90, 80, 60            # odds of 100: on the index after the looks, on it alone, and on our own list
DEEPER = 0.02                                # points the worst window's fall may grow
HALT = 0.16                                  # demo's own, on closed trades
AGAIN, LOOKS_AGAIN = ASKED["every trade"][:2], 2                                 # part 2 asks two forms once

_SHARED: dict = {}


# ── the books ─────────────────────────────────────────────────────────────────

def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    days = [d.isoformat() for d in sa._SHARED["pre"]["trading_days"]]
    with held_back(_SHARED["events"], AFTER[arm][0], days, stop=AFTER[arm][1]) if arm in AFTER else nullcontext():
        return as_kept(arm, draw, sa.book(draw, keys=EVERY.get(arm)))


def as_kept(arm: str, draw: int, got: dict) -> dict:
    """A book as it is stored here: its days, and what its trades were."""
    made = np.array([p for *_, p, _ in got["log"]], float)
    return {"arm": arm, "draw": draw, **sa.kept(got), "sessions held": float(np.mean([h for *_, h in got["log"]])), "a trade": float(made.mean()),
            "worst twentieth": od.tail(made)["worst twentieth"], "worst trade": float(made.min())}


def as_yesterdays(rows: list[dict], before: Path, window: str) -> int:
    """The second control: the two arms S45 part 4 ran are its own books here, in every draw."""
    there = {(b["arm"], b["draw"]): b["returns"] for b in json.loads((before / f"nobody_sells_{window}.json").read_text())["books"]}
    mine = [b for b in rows if (WAS.get(b["arm"]), b["draw"]) in there]
    apart = [(b["arm"], b["draw"]) for b in mine if b["returns"] != there[WAS[b["arm"]], b["draw"]]]
    if apart or not mine:
        raise RuntimeError(f"{window}: not the books of S45 part 4: {apart[:3] or 'none to hold them against'}")
    return len(mine)


def run_all(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, reports: Path, filings: Path, before: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, days = archive.producer(WHY), ar.sessions()
    every = ar.events_of(filings, days)
    events = {sa.OURS: ar.ours_of(reports, days), sa.INDEX: every | {t.replace(".", "-"): e for t, e in every.items()}}          # the index writes BRK.B, our own list BRK-B
    for w in sa.each_window(outdir, high, s30, index, lambda w: (outdir / f"no_stop_{w}.json").exists()):
        k = sa.INDEX if w.startswith(sa.ht.INDEX) else sa.OURS
        _SHARED = {"events": events[k]}
        told = w in fh.WITH_REPORTS[k]
        rows = list(_map(_job, [(a, n) for a in (sa.TODAY, *EVERY, *(AFTER if told else ())) for n in sa.draws(w)], workers))
        same = sa.as_m2s(rows, plateau, w), as_yesterdays(rows, before, w) if told else 0
        (outdir / f"no_stop_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books, M2's in {same[0]} draws, S45 part 4's in {same[1]}")


# ── on real five-minute prices ────────────────────────────────────────────────

@contextmanager
def the_forms() -> Iterator[None]:
    """The exit grid with demo's target and lock, its stop loss or none."""
    kept = {k: getattr(eg, k) for k in ("TARGETS", "STOPS", "LOCKS")}
    target, stop, lock, _ = eg.SATURDAY
    eg.TARGETS, eg.STOPS, eg.LOCKS = [target], [stop, NEVER], [lock]
    try:
        yield
    finally:
        for k, v in kept.items():
            setattr(eg, k, v)


def on_real_prices(paths: Path, part4: dict, log) -> dict:
    """Every trade without a stop loss under each hold, less demo's own form, a day of tied-up money at an equal swing."""
    with the_forms():
        every = eg.forms()
        picks, pnl, held = eg.follow(paths, log)
    target, stop, lock, _ = eg.SATURDAY
    mine, months = every.index(eg.SATURDAY), picks["date"].str[:7].to_numpy()
    lists = {"both lists": np.ones(len(picks), bool), **{k: (picks["list"] == v).to_numpy() for k, v in eg.LISTS.items()}}

    def lead(form: tuple) -> dict:
        n = every.index(form)
        return {k: {**eg.lead(pnl[m, n], held[m, n], pnl[m, mine], held[m, mine], months[m]), "worst trade": float(pnl[m, n].min())} for k, m in lists.items()}
    was = {k: v["both lists"] for k, v in part4["each number by itself"]["sessions"].items()}
    for h in SESSIONS:
        got, then = lead((target, stop, lock, h))["both lists"], was[eg.label((target, stop, lock, h))]
        if any(abs(got[k] - then[k]) > od.SAME for k in ("odds of 100", "a day held, more at an equal swing", "trades")):
            raise RuntimeError(f"{h} sessions with the stop loss kept is another here than in M2 part 4")
    return {"trades": len(picks), "worst trade, demo's form": float(pnl[:, mine].min()), "no stop loss": {f"no stop loss, {h} sessions": lead((target, NEVER, lock, h)) for h in (*SESSIONS, NOW)}}


# ── the read ──────────────────────────────────────────────────────────────────

def of_arm(runs: dict[str, list[dict]], arm: str, base: str, looks: int = LOOKS) -> dict:
    """The arm's book less the base's, with what it risks beside it."""
    def mean(a: str, k: str) -> float:
        return float(np.mean([r[k] for rows in runs.values() for r in rows if r["arm"] == a]))

    def worst(a: str) -> float:
        return max(float(np.mean([pm.max_drawdown(pd.Series(r["returns"])) for r in rows if r["arm"] == a])) for rows in runs.values())

    def all_of(a: str) -> list[dict]:
        return [r for rows in runs.values() for r in rows if r["arm"] == a]
    o = od.of_books(runs, arm, base)
    alone = o["the same at an equal swing"]
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows", "worst month against it")
    return {"a year": wd.growth(runs, arm), "a year, the base": wd.growth(runs, base), **{k: o[k] for k in keep}, "after the looks": max(0, 100 - looks * (100 - alone)),
            "worst window's fall": worst(arm), "deeper by": worst(arm) - worst(base), **{k: [mean(a, k) for a in (arm, base)] for k in ("trades", "sessions held", "a trade", "worst twentieth", "invested")},
            "worst trade": [min(r["worst trade"] for r in all_of(a)) for a in (arm, base)], "worst day": [min(min(r["returns"]) for r in all_of(a)) for a in (arm, base)],
            "books that met the halt, of all": [[sum(r["closed_fall"] >= HALT for r in all_of(a)), len(all_of(a))] for a in (arm, base)]}


def answer(index: dict[str, dict], ours: dict[str, dict], real: dict[str, float] | None = None) -> str:
    """{arm: of_arm} on each list, and what a day of tied-up money earned more on real prices where that was asked."""
    calm = [a for a in index if ours[a]["the same at an equal swing"] >= SEEN and max(index[a]["deeper by"], ours[a]["deeper by"]) <= DEEPER]
    if good := [a for a in calm if index[a]["after the looks"] >= SURE and (real is None or real[a] > 0)]:
        return f"put to him: {', '.join(good)}"
    if near := [a for a in calm if index[a]["the same at an equal swing"] >= PROBABLE]:
        return f"probable, asked again of the unread quarter: {', '.join(near)}"
    return "the stop loss stays"


def read(outdir: Path) -> dict:
    books = {k: sa.stored_books(outdir, "no_stop", w) for k, w in sa.WINDOWS.items()}
    if len({c for _, c in books.values()}) != 1:
        raise ValueError("the two lists were run on different commits")
    real = json.loads((outdir / "no_stop_real.json").read_text())
    more = {a: v["both lists"]["a day held, more at an equal swing"] for a, v in real["no stop loss"].items()}
    told = {k: {w: runs[w] for w in fh.WITH_REPORTS[k]} for k, (runs, _) in books.items()}
    after = {k: {a: of_arm(told[k], a, RULED) for a in (*AFTER, sa.TODAY) if a != RULED} for k in books}
    each = {k: {a: of_arm(runs, a, sa.TODAY) for a in EVERY} for k, (runs, _) in books.items()}
    beside = {k: {a: of_arm(told[k], a, RULED) for a in ASKED["every trade"]} for k in books}

    def of(got: dict, q: str) -> list[dict]:
        return [{a: got[k][a] for a in ASKED[q]} for k in (sa.INDEX, sa.OURS)]
    return {"run at commit": next(iter(books.values()))[1], "the answers": {"after a report": answer(*of(after, "after a report")), "every trade": answer(*of(each, "every trade"), real=more)},
            "1. after a report, less the hold as ruled": after, "2. every trade, less today's form": each, "beside: every trade, less the hold as ruled": beside,
            "on real five-minute prices": {k: v for k, v in real.items() if k != "producer"}}


# ── part 2: the companies no test had read ────────────────────────────────────

def run_again(outdir: Path, new: Path, high: Path, s30: Path, index: Path, workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    started = archive.producer(WHY)
    for w, e in oa.each_list(outdir, new, high, s30, index, lambda w: w in sa.WINDOWS[sa.OURS] or (outdir / f"again_{w}.json").exists()):
        days = sa._SHARED["days"]
        sa._SHARED["order"] = oa.as_the_book_reads(e[e["date"].between(days[0], days[-1])], True)
        rows = list(_map(_job, [(a, n) for a in (sa.TODAY, *AGAIN) for n in range(1, oa.DRAWS[oa.ORDER] + 1)], workers))
        (outdir / f"again_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books")


def as_the_orders(rows: list[dict], order: Path, window: str) -> int:
    """The control: today's form is the order test's own book of the order, in every draw."""
    there = {b["draw"]: b["returns"] for b in json.loads((order / f"books_{window}.json").read_text())["books"] if b["arm"] == oa.ORDER}
    mine = {b["draw"]: b["returns"] for b in rows if b["arm"] == sa.TODAY}
    if not mine or mine != there:
        raise RuntimeError(f"{window}: today's form is not the order test's book in draws {sorted(k for k in {*mine, *there} if mine.get(k) != there.get(k)) or 'at all'}")
    return len(mine)


def answer_again(each: dict[str, dict[str, dict]], both: dict[str, dict]) -> str:
    """Part 2's table. `each`: list -> arm -> of_arm; `both`: arm -> the two lists as one book."""
    good = [a for a in AGAIN if each[oa.NEW][a]["after the looks"] >= SURE and both[a]["the same at an equal swing"] >= SURE and max(k[a]["deeper by"] for k in each.values()) <= DEEPER]
    if good:
        return f"the rule holds outside our own list, put to him: {', '.join(good)}"
    return "our own list's answer is the list's own: the stop loss stays on every list, not asked again before 2027-03-29"


def read_again(outdir: Path, order: Path) -> dict:
    books = {k: sa.stored_books(outdir, "again", oa.WINDOWS[k]) for k in (oa.NEW, sa.INDEX)}
    if len({c for _, c in books.values()}) != 1:
        raise ValueError("the two lists were run on different commits")
    same = {w: as_the_orders(rows, order, w) for runs, _ in books.values() for w, rows in runs.items()}
    each = {k: {a: of_arm(runs, a, sa.TODAY, LOOKS_AGAIN) for a in AGAIN} for k, (runs, _) in books.items()}
    joint = oa.half_in_each(books[sa.INDEX][0], books[oa.NEW][0])
    both = {a: oa.with_interval(joint, a, sa.TODAY) for a in AGAIN}
    return {"run at commit": next(iter(books.values()))[1], "the answer": answer_again(each, both), "less today's form": each, "the index and the new names together": both,
            "draws that are the order test's own": same}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = {"books": ("high", "s30", "index", "plateau", "reports", "filings", "before"), "real": ("paths", "part4"), "read": (), "again": ("new", "high", "s30", "index"), "read-again": ("order",)}
    for name in dict.fromkeys(n for ns in needs.values() for n in ns):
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
    if a.what == "books":
        run_all(a.outdir, a.high, a.s30, a.index, a.plateau, a.reports, a.filings, a.before, a.workers, log)
        return 0
    if a.what == "again":
        run_again(a.outdir, a.new, a.high, a.s30, a.index, a.workers, log)
        return 0
    if a.what == "real":
        archive.producer(WHY)                                                  # a changed tree is refused before the trades are followed, not after
        name, got = "no_stop_real.json", on_real_prices(a.paths, json.loads(a.part4.read_text()), log)
    else:
        name, got = ("no_stop.json", read(a.outdir)) if a.what == "read" else ("no_stop_again.json", read_again(a.outdir, a.order))
    archive.write(a.outdir / name, got, why=WHY)
    log(f"{name} written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
