"""M4: the stops: the cap on a day's loss, the rule that reads the mean after forty trades, and the last one, that a person has to lift.

    F=venv/bin/python -u -m backend.backtest.stops_2026_12
    $F OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --plateau PLATEAUDIR [--workers 3]      # demo's form on both lists, live's on our own
    $F OUTDIR --read [--falls S41DIR]                                                              # stops.json; with S41's books the last stop too

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-m4-the-days-cap-and-the-rule-after-forty-trades-
preregistration.md. The books are saturday_2026_12's and falls_2026_12's live's. A cap is a book run once more without a purchase on the
days it closes, until those are the days its own losses close. Every book keeps the share of the account that lies still each evening
(day_held_2026_12 reads it).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import numpy as np

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import falls_2026_12 as fa
from backend.backtest import halt_2026_12 as ht
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-m4-the-days-cap-and-the-rule-after-forty-trades-preregistration.md"
CAPS = [0.02, 0.03, 0.05]                    # of the account, lost in a day
COUNTED = [0.02, 0.03, 0.04, 0.05]
REFERENCE = 34                               # trades live's reference was made of
FIRST_READ = 40                              # L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT
READS = [40, 80, 120]
SURE = 1.645                                 # one-sided 95 %, l0_portfolio.expectancy's
ONE_IN = 20                                  # healthy runs that fall under the tests' own bound
WORSE = [0.0, 0.005, 0.010]                  # what each trade earns less
CHEAP = -0.002                               # a cap may cost this a year
OFF = 0.02                                   # and must take this off the worst window's fall
LAST = [0.20, 0.25]                          # under the start or the highest, the stop a person has to lift
WITHIN_YEARS = [1, 3]
SELDOM = 0.05                                # of the starts, what a form that works may meet it from in three years
ROUND = 120                                  # past this many trades the newest so many are read
FAR = 240                                    # and so far it is followed
# where each book's own rule stands, 2026-12-24: the bound its frozen reference gives, that reference (trades, mean), the trades left to its
# fortieth and what each of them must earn for the mean to stand at the bound there (live 29 at -0.24 %, demo 15 at -2.00 %)
LIVES_NOW = [0.0074, 34, 0.0185, 11, 0.0330]
DEMOS_NOW = [-0.0046, 72, 0.0071, 25, 0.0046]
NO_CAP = "no cap"
DEMOS, LIVES = "demo's form", "live's form"
AS_IT_IS, BY_TESTS, THREE_TIMES = "as it is", "by the tests", "by the tests, read at 40, 80 and 120"


def capped(level: float) -> str:
    return f"nothing bought on a day that has lost {level:.0%}"


# ── the books ─────────────────────────────────────────────────────────────────

def lost(got: dict, level: float) -> dict[str, float]:
    """Session -> the share of a position it buys: none on a day the book has lost `level` since the evening before."""
    days = got["days"][-len(got["returns"]):]
    out = dict.fromkeys(got["days"], 1.0)
    out.update({d: 0.0 for d, r in zip(days, got["returns"]) if r <= -level})
    return out


def settled(run: Callable[[dict[str, float]], dict], never: dict, level: float) -> tuple[dict, int]:
    """The book whose closed days are the ones its own losses close, begun from the one without a cap."""
    got, share = never, dict.fromkeys(never["days"], 1.0)
    for _ in range(ht.TURNS):
        new = lost(got, level)
        if new == share:
            return got, sum(v == 0.0 for v in share.values())
        share, got = new, run(new)
    raise RuntimeError(f"a cap at {level} did not settle in {ht.TURNS} turns")


def still(got: dict) -> list[float]:
    """Each evening's share of the account that lies still: the start and the closed trades, less what the open positions cost."""
    equity = ht.ACCOUNT * np.r_[1.0, np.cumprod(1 + np.asarray(got["returns"], float))]
    by = ht.closed_by_day(got)
    closed = ht.ACCOUNT + np.cumsum([sum(by.get(d, ())) for d in got["days"]])
    return np.clip(closed / equity - got["book"]["invested"].to_numpy(float), 0.0, 1.0).round(4).tolist()


def in_order(got: dict) -> list[list]:
    """[session it closed, what it made] of every trade, in the order the engine closed them."""
    at = {d: k for k, d in enumerate(got["days"])}
    return [[at[day], round(pnl, 5)] for (_, _, pnl, _), (_, day, why) in zip(got["log"], got["exits"]) if why != "END_OF_BACKTEST"]


def rows_of(run: Callable[[dict[str, float] | None], dict], draw: int, caps: list[float]) -> list[dict]:
    never = run(None)
    out = [{"arm": NO_CAP, "draw": draw, **sa.kept(never), "still": still(never), "closed": in_order(never), "days closed": 0}]
    for level in caps:
        got, n = settled(run, never, level)
        out.append({"arm": capped(level), "draw": draw, **sa.kept(got), "days closed": n})
    return out


def _demo_job(draw: int) -> list[dict]:
    return rows_of(lambda scale: sa.book(draw, scale=scale), draw, [] if sa._SHARED["window"].startswith(ht.INDEX) else CAPS)


def _live_job(draw: int) -> list[dict]:
    return rows_of(lambda scale: fa.lives_book(draw, scale), draw, CAPS)


def run_all(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, live = archive.producer(WHY), {**rb.files()[1], "stop_loss_pct": fa.LIVES_STOP}
    for w in sa.each_window(outdir, high, s30, index, lambda w: (outdir / f"demo_{w}.json").exists()):
        rows = [r for part in _map(_demo_job, sa.draws(w), workers) for r in part]
        same = sa.as_m2s([{**r, "arm": sa.TODAY if r["arm"] == NO_CAP else r["arm"]} for r in rows], plateau, w)
        (outdir / f"demo_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"demo's form, {w}: {len(rows)} books, the reference is M2's in {same} draws, {sum(r['days closed'] for r in rows)} days closed")
    for w in wh.RUNS:
        if (outdir / f"live_{w}.json").exists():
            continue
        pre = rb._prepare(w, outdir)
        fa._SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "cfg": live, "days": [d.isoformat() for d in pre["trading_days"]]}
        rows = [r for part in _map(_live_job, rb.DRAWS, workers) for r in part]
        (outdir / f"live_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"live's form, {w}: {len(rows)} books, {sum(r['days closed'] for r in rows)} days closed")


# ── A, the cap on a day's loss ────────────────────────────────────────────────

def own_days(runs: dict[str, list[dict]]) -> dict:
    """The book's own days without a cap: how bad one in a hundred and one in a thousand is, and how often each loss comes in a year."""
    x = np.concatenate([np.asarray(r["returns"], float) for rows in runs.values() for r in rows if r["arm"] == NO_CAP])
    return {"days": len(x), "one in a hundred": float(np.percentile(x, 1)), "one in a thousand": float(np.percentile(x, 0.1)), "the worst": float(x.min()),
            "days in ten years": {f"{c:.0%}": float((x <= -c).mean() * od.YEAR * 10) for c in COUNTED}}


def against(runs: dict[str, list[dict]], arm: str) -> dict:
    def worst(a: str) -> float:
        return max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in runs.values())
    o = od.of_books(runs, arm, NO_CAP)
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows")
    return {"a year": wd.growth(runs, arm), **{k: o[k] for k in keep}, "off the worst window's fall": worst(NO_CAP) - worst(arm),
            "days closed in ten years": float(np.mean([r["days closed"] / len(r["returns"]) for rows in runs.values() for r in rows if r["arm"] == arm]) * od.YEAR * 10)}


def answer_a(live: dict) -> str:
    found = [c for c in (capped(0.02), capped(0.03)) if live[c]["gain a year"] >= CHEAP and live[c]["off the worst window's fall"] >= OFF]
    return f"put to him: {found}" if found else "5 % stays: a guard against a fault in the data or an order, and not against the market"


# ── C, the last stop ──────────────────────────────────────────────────────────

def last_stop(books: list[dict]) -> dict:
    """How often an account falls so far under where it began, and under the highest it has had, from every 21st session; and the deepest."""
    out: dict = {"books": len(books), "the deepest fall from the highest": 0.0}
    met: dict[str, list[bool]] = {}
    for r in books:
        e = np.r_[1.0, np.cumprod(1 + np.asarray(r["returns"], float))]
        out["the deepest fall from the highest"] = max(out["the deepest fall from the highest"], float((1 - e / np.maximum.accumulate(e)).max()))
        for y in WITHIN_YEARS:
            n = y * od.YEAR
            for k in range(0, len(e) - n, rb.STEP):
                x = e[k:k + n + 1]
                start, high = 1 - float(x.min()) / x[0], float((1 - x / np.maximum.accumulate(x)).max())
                for v in LAST:
                    met.setdefault(f"{v:.0%} under the start, within {y} years", []).append(start >= v)
                    met.setdefault(f"{v:.0%} under the highest, within {y} years", []).append(high >= v)
    return {**out, "met, of the starts": {k: float(np.mean(v)) for k, v in met.items()}, "starts within three years": len(met.get(f"{LAST[0]:.0%} under the start, within {WITHIN_YEARS[-1]} years", []))}


def answer_c(lists: dict[str, dict]) -> str:
    for v in LAST:
        if all(x["met, of the starts"][f"{v:.0%} under the highest, within {WITHIN_YEARS[-1]} years"] <= SELDOM for x in lists.values()):
            return f"{v:.0%} under the highest is recommended"
    return "neither is seldom enough"


def read_c(falls: Path) -> dict:
    """Demo's form with its halt lifted after five sessions, and live's, from S41's stored books."""
    arm, lists = fa.halting(fa.FIVE, fa.LEVELS[0]), {}
    for k, w in sa.WINDOWS.items():
        lists[f"{DEMOS}, {k}"] = last_stop([r for rows in sa.stored_books(falls, "falls", w)[0].values() for r in rows if r["arm"] == arm])
    lists[f"{LIVES}, {sa.OURS}"] = last_stop([r for rows in sa.stored_books(falls, "live", tuple(wh.RUNS))[0].values() for r in rows if r["arm"] == "never halted"])
    return {"the answer": answer_c(lists), **lists}


# ── B, the rule after forty trades ────────────────────────────────────────────

def starts(closed: list[list], sessions: int, longest: int) -> list[int]:
    """The trade each 21st session begins with, where the reference and `longest` trades after it are in the book."""
    at = np.array([k for k, _ in closed])
    first = np.unique(np.searchsorted(at, range(0, sessions, rb.STEP)))
    return [int(s) for s in first if s + REFERENCE + longest <= len(at)]


def runs_of(rows: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """(the bound live's rule would have made of the 34 trades before, the mean of all since after 1, 2, … trades), one row a start."""
    bounds, means = [], []
    n = np.arange(1, READS[-1] + 1)
    for r in rows:
        x = np.array([v for _, v in r["closed"]], float)
        for s in starts(r["closed"], len(r["days"]), READS[-1]):
            ref, since = x[s:s + REFERENCE], x[s + REFERENCE:s + REFERENCE + READS[-1]]
            bounds.append(ref.mean() - SURE * ref.std(ddof=1) / math.sqrt(REFERENCE))
            means.append(np.cumsum(since) / n)
    return np.array(bounds), np.array(means)


def halted(means: np.ndarray, bound: np.ndarray, less: float, at: list[int]) -> dict[str, float]:
    """The share of the runs halted by each of READS when every trade earns `less` less: `bound` a column by run, or a row by number of trades."""
    read = np.array(at) - 1
    under = means[:, read] - less < (bound if bound.ndim == 2 else bound[read])
    return {str(n): float(under[:, read < n].any(axis=1).mean()) for n in READS}


def on_the_newest(rows: list[dict], bound: np.ndarray) -> dict:
    """The rule followed to the FAR-th trade: past ROUND the mean of the newest ROUND is held against the bound at ROUND."""
    halted_by, n = [], 0
    for r in rows:
        x = np.array([v for _, v in r["closed"]], float)
        for s in starts(r["closed"], len(r["days"]), FAR):
            since = np.r_[0.0, np.cumsum(x[s + REFERENCE:s + REFERENCE + FAR])]
            k = np.arange(FIRST_READ, FAR + 1)
            m = (since[k] - since[np.maximum(k - ROUND, 0)]) / np.minimum(k, ROUND)
            under = m < bound[np.minimum(k, ROUND) - 1]
            halted_by.append(int(k[under.argmax()]) if under.any() else FAR + 1)
            n += 1
    return {"runs": n, "halted by": {str(t): float(np.mean([h <= t for h in halted_by])) for t in range(ROUND, FAR + 1, FIRST_READ)}}


def rule_b(runs: dict[str, list[dict]], now: list[float]) -> dict:
    bound, many, earned, left, needed = now
    by = {w: runs_of([r for r in rows if r["arm"] == NO_CAP]) for w, rows in runs.items()}
    refs, means = np.concatenate([b for b, _ in by.values() if len(b)]), np.concatenate([m for _, m in by.values() if len(m)])
    every, three = list(range(FIRST_READ, READS[-1] + 1)), READS
    healthy = np.percentile(means, 100 / ONE_IN, axis=0)
    # beside: the bound made of the other windows' years, asked on this one's
    others = {w: np.percentile(np.concatenate([m for v, (_, m) in by.items() if v != w and len(m)]), 100 / ONE_IN, axis=0) for w in by if len(by[w][1])}

    def elsewhere(less: float, at: list[int]) -> dict[str, float]:
        parts = [(len(by[w][1]), halted(by[w][1], b, less, at)) for w, b in others.items()]
        return {n: float(sum(k * h[n] for k, h in parts) / sum(k for k, _ in parts)) for n in map(str, READS)}
    table = {f"each trade earns {less:.1%} less" if less else "the form as it is": {AS_IT_IS: halted(means, refs[:, None], less, every), BY_TESTS: halted(means, healthy, less, every), THREE_TIMES: halted(means, healthy, less, three),
             f"beside: {BY_TESTS}, the bound made of the other windows": elsewhere(less, every), "beside: with the bound it has today": halted(means, np.full((len(means), 1), bound), less, every)} for less in WORSE}
    books = [np.array([v for _, v in r["closed"]], float) for rows in runs.values() for r in rows if r["arm"] == NO_CAP]
    x = np.concatenate(books)

    def in_a_row(n: int, mean: float) -> float:
        return float((np.concatenate([np.convolve(b, np.ones(n) / n, "valid") for b in books]) >= mean).mean())
    return {"runs": len(means), "a trade": float(x.mean()), "its swing": float(x.std(ddof=1)), "trades a year": float(np.mean([len(r["closed"]) / len(r["days"]) for rows in runs.values() for r in rows if r["arm"] == NO_CAP]) * od.YEAR),
            "the bound by the tests at": {str(n): float(healthy[n - 1]) for n in range(FIRST_READ, READS[-1] + 1, 10)},
            "a form that works, on the newest 120 past the 120th": on_the_newest([r for rows in runs.values() for r in rows if r["arm"] == NO_CAP], healthy), "the bound as it is, the middle one": float(np.median(refs)), "halted": table,
            "beside: the trades left to the fortieth earn what they must": {"trades": int(left), "each": needed, "of all so many in a row": in_a_row(int(left), needed)},
            "beside: so many in a row earn as its reference": {"trades": int(many), "each": earned, "of all so many in a row": in_a_row(int(many), earned)}}


def answer_b(b: dict) -> str:
    now = b["halted"]["the form as it is"][AS_IT_IS][str(READS[-1])]
    return "another reference is put to him" if now > 1 / 5 else "it stays as ruled in November"


def read(outdir: Path, falls: Path | None = None) -> dict:
    demo, a = sa.stored_books(outdir, "demo", sa.WINDOWS[sa.OURS])
    live, b = sa.stored_books(outdir, "live", tuple(wh.RUNS))
    if a != b:
        raise ValueError(f"demo's books were run at {a}, live's at {b}")
    table = {k: {"without a cap, a year": wd.growth(r, NO_CAP), "its own days": own_days(r), **{capped(c): against(r, capped(c)) for c in CAPS}} for k, r in ((LIVES, live), (DEMOS, demo))}
    rule = {k: rule_b(r, now) for k, r, now in ((LIVES, live, LIVES_NOW), (DEMOS, demo, DEMOS_NOW))}
    return {"run at commit": a, "A, the answer": answer_a(table[LIVES]), "B, the answer": answer_b(rule[LIVES]), "A, the cap on a day's loss": table, "B, the rule after forty trades": rule,
            **({"C, the last stop": read_c(falls)} if falls else {})}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = ("high", "s30", "index", "plateau")
    for name in needs:
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--falls", type=Path, help="S41's folder: the last stop is read on its books")
    a = ap.parse_args(argv)
    if not a.read and not all(getattr(a, n) for n in needs):
        ap.error(f"a run needs {', '.join('--' + n for n in needs)}")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "stops.json", read(a.outdir, a.falls), why=WHY)
        log("stops.json written")
    else:
        run_all(a.outdir, a.high, a.s30, a.index, a.plateau, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
