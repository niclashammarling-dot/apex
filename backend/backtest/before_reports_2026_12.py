"""S45, part 3: a name bought right before a company's report, when a trade open at a report is held at least 20 sessions past it.

    N=backend.backtest.before_reports_2026_12
    venv/bin/python -m $N OUTDIR --high HIGHDIR --index INDEXDIR --reports REPORTS.json --filings FILINGS                 # before_reports.json
    venv/bin/python -u -m $N OUTDIR … --s30 S30DIR --plateau PLATEAUDIR --books [--workers 3]                              # books_*.json
    venv/bin/python -m $N OUTDIR … --books --read                                                                       # before_reports_books.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-
preregistration.md § Part 3. The trades, the reports and the days are after_reports_2026_12's, the new hold is past_reports_2026_12's trade by
trade and first_and_held_2026_12's in the books, which are saturday_2026_12's.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import first_and_held_2026_12 as fh
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import past_reports_2026_12 as pr
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-preregistration.md"
GROUPS = {"1 session before": (1, 1), "2 sessions before": (2, 2), "3 to 5": (3, 5), "6 to 10": (6, 10), "11 to 14": (11, 14)}
NEAR = 14                                    # sessions ahead of a report a name stands in none of the others' group
HOLD = pr.AT_LEAST[-1]                       # sessions after the answer
KEPT, NOW = "held as from January", "with the exits of today"
TO_THE_LAST = "bought to the last day"
LAST = {"nothing bought in the last session before a report": 1, "in the last two": 2, "in the last five": 5}
SURE, SAME_WAY = 90, 60
OURS, INDEX = pr.OURS, pr.INDEX

_SHARED: dict = {}


# ── trade by trade ────────────────────────────────────────────────────────────

def held(d: pd.DataFrame, close: pd.DataFrame, days: list[str]) -> pd.DataFrame:
    """Every trade as demo will hold it: one open at a report not sold before HOLD sessions after it but by the stop loss."""
    c = close.reindex(days).ffill()
    col = {t: n for n, t in enumerate(c.columns)}
    d = d[(d["reason"] != "END") & d["ticker"].isin(col)].reset_index(drop=True)
    pnl, hold, kept = d["pnl"].to_numpy(float).copy(), d["hold"].to_numpy(int).copy(), np.zeros(len(d), bool)
    at = np.flatnonzero(d["early"].notna())
    e = d.iloc[at].reset_index(drop=True)
    pnl[at], hold[at], kept[at] = pr.longer(e, c.to_numpy(float), e["ticker"].map(col).to_numpy(int), HOLD)
    return d.assign(ahead=d["next"] - d["k"], **{"pnl then": pnl, "hold then": hold, "longer": kept})


def side(d: pd.DataFrame, pnl: str, hold: str) -> dict:
    x = d[pnl].to_numpy(float)
    return {"trades": len(d), "a trade": float(x.mean()), "sessions held": float(d[hold].mean()), "a session held": float(x.sum() / d[hold].sum()), "worst twentieth": od.tail(x)["worst twentieth"]}


def of_list(d: pd.DataFrame) -> dict:
    free = ~d["ahead"].between(1, NEAR)
    out: dict = {"names and days": len(d), "from": d["date"].min(), "to": d["date"].max()}
    for form, pnl, hold in ((KEPT, "pnl then", "hold then"), (NOW, "pnl", "hold")):
        rate = float(d[pnl].sum() / d[hold].sum())                          # what a session in any name gives, so that a longer hold is not called a better trade
        e = d.assign(**{"over the days": d[pnl] - rate * d[hold]})
        out[form] = {"the others": side(e[free], pnl, hold)}
        for g, (a, b) in GROUPS.items():
            m = d["ahead"].between(a, b)
            if m.any():
                out[form][g] = {**side(e[m], pnl, hold), "against the others": en.cell(en.one_side(e, m, free, pnl), len(GROUPS)),
                                "the sessions' own part taken out": en.cell(en.one_side(e, m, free, "over the days"), len(GROUPS)), "held longer, of all": float(e.loc[m, "longer"].mean()) if form == KEPT else 0.0}
    return out


# ── in whole books ────────────────────────────────────────────────────────────

def barred(events: dict[str, list[str]], days: list[str], n: int) -> set[tuple[str, str]]:
    """Name and day where nothing is bought: the `n` last closes before the session that answers."""
    at = {d: k for k, d in enumerate(days)}
    return {(t, days[at[d] - m]) for t, es in events.items() for d in es if d in at for m in range(1, n + 1) if at[d] >= m}


@contextmanager
def not_bought(shut: set[tuple[str, str]]):
    """The day's candidates without the names in `shut`, for this block, whichever way the window tells its order."""
    from backend.backtest import engine_fast as ef
    order, plain = sa._SHARED["order"], ef._get_candidates_from_cache
    if isinstance(order, dict) and sa._SHARED["window"].startswith(sa.ht.INDEX):
        sa._SHARED["order"] = {day: [c for c in names if (c["ticker"], day) not in shut] for day, names in order.items()}
    else:
        ef._get_candidates_from_cache = lambda signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw: [
            c for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw) if (c["ticker"], today_str) not in shut]
    try:
        yield
    finally:
        sa._SHARED["order"], ef._get_candidates_from_cache = order, plain


def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s, days = _SHARED, [d.isoformat() for d in sa._SHARED["pre"]["trading_days"]]
    if arm == sa.TODAY:
        got = sa.book(draw)
    else:
        with fh.held_back(s["events"], HOLD, days), not_bought(barred(s["events"], days, LAST[arm]) if arm in LAST else set()):
            got = sa.book(draw)
    return {"arm": arm, "draw": draw, **sa.kept(got), "sessions held": float(np.mean([h for *_, h in got["log"]]))}


def run_books(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, reports: Path, filings: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, days = archive.producer(WHY), ar.sessions()
    every = ar.events_of(filings, days)
    events = {sa.OURS: ar.ours_of(reports, days), sa.INDEX: every | {t.replace(".", "-"): e for t, e in every.items()}}
    wanted = {w for ws in fh.WITH_REPORTS.values() for w in ws}
    for w in sa.each_window(outdir, high, s30, index, lambda w: (outdir / f"books_{w}.json").exists() or w not in wanted):
        _SHARED = {"events": events[sa.INDEX if w.startswith(sa.ht.INDEX) else sa.OURS]}
        rows = list(_map(_job, [(a, n) for a in (sa.TODAY, TO_THE_LAST, *LAST) for n in sa.draws(w)], workers))
        same = sa.as_m2s(rows, plateau, w)
        (outdir / f"books_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books, the form of today is M2's in {same} draws")


def of_arm(runs: dict[str, list[dict]], arm: str, base: str) -> dict:
    o = od.of_books(runs, arm, base)

    def mean(a: str, k: str) -> float:
        return float(np.mean([r[k] for rows in runs.values() for r in rows if r["arm"] == a]))
    return {"a year": wd.growth(runs, arm), "a year without the change": wd.growth(runs, base), **{k: v for k, v in o.items() if k != "leads after"}, "after the looks": max(0, 100 - len(LAST) * (100 - o["the same at an equal swing"])),
            "invested": [mean(a, "invested") for a in (arm, base)], "trades": [mean(a, "trades") for a in (arm, base)]}


def answer(index: dict, ours: dict) -> str:
    if index["after the looks"] >= SURE and ours["the same at an equal swing"] >= SAME_WAY:
        return "put to him for demo"
    if index["the same at an equal swing"] <= 100 - SURE and ours["the same at an equal swing"] <= 100 - SAME_WAY:
        return "the purchases right before a report pay: bought to the last day"
    return "bought to the last day, as today"


def read_books(outdir: Path) -> dict:
    books = {k: sa.stored_books(outdir, "books", w) for k, w in fh.WITH_REPORTS.items()}
    if len({c for _, c in books.values()}) != 1:
        raise ValueError("the two lists were run on different commits")
    out = {k: {**{a: of_arm(runs, a, TO_THE_LAST) for a in LAST}, "the new hold against today's exits": of_arm(runs, TO_THE_LAST, sa.TODAY)} for k, (runs, _) in books.items()}
    return {"run at commit": next(iter(books.values()))[1], "the answers": {a: answer(out[sa.INDEX][a], out[sa.OURS][a]) for a in LAST}, **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("high", "index", "reports", "filings", "s30", "plateau"):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--books", action="store_true")
    ap.add_argument("--read", action="store_true", help="with --books: read the stored ones")
    a = ap.parse_args(argv)
    if a.read and not a.books:
        ap.error("--read reads the stored books: --books --read")
    needs = () if a.read else ("high", "index", "reports", "filings", *(("s30", "plateau") if a.books else ()))
    if missing := [n for n in needs if getattr(a, n) is None]:
        ap.error(f"a run needs {', '.join('--' + n for n in missing)}")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "before_reports_books.json", read_books(a.outdir), why=WHY)
        log("before_reports_books.json written")
        return 0
    if a.books:
        run_books(a.outdir, a.high, a.s30, a.index, a.plateau, a.reports, a.filings, a.workers, log)
        return 0
    days, spy = ar.sessions(), ht.spy_closes(a.outdir)
    bars = pd.read_parquet(a.high / "index" / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    moves = dr.one_series([pd.read_parquet(a.high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS])
    lists = {INDEX: (ia.table(a.high / "index", a.high / "s30")[0], ar.events_of(a.filings, days), bars[bars.index <= ar.LAST]), OURS: (dr.table(a.high / "s30")[0], ar.ours_of(a.reports, days), ar.closes_of(moves))}
    archive.write(a.outdir / "before_reports.json", {k: of_list(held(ar.with_reactions(ar.around(t, e, days), c, spy, days), c, days)) for k, (t, e, c) in lists.items()}, why=WHY)
    log("before_reports.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
