"""Every trade held 20 sessions, the stop loss alone selling before: found beside the hold after a report (hold_for_all_2026_12, part 2) and
asked here where it can fall.

    C=backend.backtest.every_trade_held_2026_12
    venv/bin/python -m $C OUTDIR --draw --new NEWDIR --s30 S30DIR                                              # real/picks.parquet and model.parquet
    withkeys venv/bin/python -u -m $C OUTDIR --fetch [--threads 4]                                             # real/bars_*.parquet, Alpaca
    venv/bin/python -u -m $C OUTDIR --real --paths PATHDIR                                                     # real_prices.json
    venv/bin/python -u -m $C OUTDIR --his                                                                      # his_form_real.json
    venv/bin/python -u -m $C OUTDIR --books --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --why WHYDIR --stored NOSTOPDIR [--workers 4]
    venv/bin/python -m $C OUTDIR --read --new NEWDIR                                                           # every_trade_held.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-30-apex-the-hold-after-a-report-asked-of-those-who-left-and-of-
companies-no-test-had-read-preregistration.md § Part 4. PATHDIR holds target_path_2026_12's 5,912 trades and their five-minute bars; the new
companies' are drawn, fetched and followed the same way, each symbol read as the company it was on the day of the purchase. --his asks Niclas's
form (no stop loss, at most 10 sessions) of the same new companies: vault 2026-12-30-apex-no-stop-loss-and-a-shorter-time-stop-… § Part 3. The books are
saturday_2026_12's: WHYDIR's on the new companies and NOSTOPDIR's on our own list have to come out the same here.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import exit_grid_2026_12 as eg
from backend.backtest import hold_for_all_2026_12 as ha
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import no_stop_2026_12 as ns
from backend.backtest import order_alone_2026_12 as oa
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import target_path_2026_12 as tp
from backend.backtest import wider_history_2026_12 as wh

WHY = ha.WHY
TODAY, EVERY = sa.TODAY, ha.EVERY
FORM = (None, eg.SATURDAY[1], None, ha.HOLD)  # target, stop, lock, sessions, as the exits' grid writes a form
TRADES = 2000                                # drawn from the new companies
SURE, EVEN = 90, 50                          # odds of 100: B's, and what neither the index's real prices nor our own list's books may be under
BEST = 0.01                                  # of the trades, taken away to see what the rest gives
GONE = 30                                    # days before the last session of all without a price: the company is gone
WINDOWS = {oa.NEW: oa.WINDOWS[oa.NEW], sa.OURS: sa.WINDOWS[sa.OURS]}
_SHARED: dict = {}                           # the window's sessions; the jobs are forked after it is set


# ── the new companies' trades on real prices ──────────────────────────────────

def draw(new: Path, s30: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(TRADES names and days of the day's first by the order, as part 3 of M2 drew its own; the daily model's end of each)."""
    weights = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    d = ia.table(new, s30)[0]
    d = d.assign(sector=d["ticker"].map(ia.sectors(new / "current.csv")))
    e = tp.first_names(d[~d["sector"].isin(oa._closed())], weights)
    e = e.sample(n=min(TRADES, len(e)), random_state=np.random.RandomState(wh.SEED % 2 ** 31)).sort_values(["ticker", "date"]).reset_index(drop=True)
    return e[["ticker", "date", "sector"]].assign(list=oa.NEW), e[["pnl", "reason", "hold"]].rename_axis("trade").reset_index().assign(form=tp.SATURDAY)


def as_in_the_books(pnl: np.ndarray, held: np.ndarray, it: int, mine: int) -> tuple[np.ndarray, np.ndarray]:
    """The form as the books run it: a trade that nothing would have sold in 20 sessions goes on under today's exits."""
    kept = held[:, mine] <= ha.HOLD
    return np.where(kept, pnl[:, it], pnl[:, mine]), np.where(kept, held[:, it], held[:, mine])


def without_the_best(x: np.ndarray) -> float:
    return float(np.sort(x)[:len(x) - max(1, round(len(x) * BEST))].mean())


def on_real_prices(folders: list[Path], log) -> dict:
    """{list: the form less Saturday's, what a day of tied-up money earns at an equal swing, and what stands beside it}."""
    out = {}
    with ns.the_forms():
        every = eg.forms()
        mine, it = every.index(eg.SATURDAY), every.index(FORM)
        for folder in folders:
            picks, pnl, held = eg.follow(folder, log)
            model = pd.read_parquet(folder / "model.parquet")
            by_model = model[model["form"] == tp.SATURDAY].set_index("trade")["pnl"]
            for k in picks["list"].unique():
                m = (picks["list"] == k).to_numpy()
                months, p, h = picks.loc[m, "date"].str[:7].to_numpy(), pnl[m], held[m]
                own, lasted = as_in_the_books(p, h, it, mine)
                out[k] = {**eg.lead(p[:, it], h[:, it], p[:, mine], h[:, mine], months), "beside: as the books run it": eg.lead(own, lasted, p[:, mine], h[:, mine], months),
                          "beside: a trade without the best of a hundred": [without_the_best(p[:, it].astype(float)), without_the_best(p[:, mine].astype(float))],
                          "beside: the daily model's trades of today's form, all drawn": float(by_model[picks_of(model, folder, k)].mean()), "best trade": float(p[:, it].max())}
    return out


def his_on_real_prices(folder: Path, log) -> dict:
    """No stop loss and at most 10 sessions less Saturday's form on the new companies' trades, as no_stop_2026_12 read it on the two other lists."""
    target, _, lock, _ = eg.SATURDAY
    with ns.the_forms():
        every = eg.forms()
        picks, pnl, held = eg.follow(folder, log)
    mine, it = every.index(eg.SATURDAY), every.index((target, ns.NEVER, lock, ns.SESSIONS[0]))
    got = eg.lead(pnl[:, it], held[:, it], pnl[:, mine], held[:, mine], picks["date"].str[:7].to_numpy())
    odds = got["odds of 100"]
    said = "real prices agree on the third list too" if odds >= ns.PROBABLE else "probable by the books, and not by the prices" if odds >= EVEN else "the books' gain there was the daily model's"
    return {"the answer": said, oa.NEW: {**got, "worst trade": float(pnl[:, it].min()), "worst trade, demo's form": float(pnl[:, mine].min())}}


def picks_of(model: pd.DataFrame, folder: Path, name: str) -> list[int]:
    """The trades of a list whose end the daily model knows."""
    picks = pd.read_parquet(folder / "picks.parquet")
    ended = set(model.loc[(model["form"] == tp.SATURDAY) & (model["reason"] != "END"), "trade"])
    return [n for n in picks.index[picks["list"] == name] if n in ended]


# ── the books, with their trades ──────────────────────────────────────────────

@contextmanager
def trades_into(out: list) -> Iterator[None]:
    """Every trade the engine closes in this block, by name."""
    from backend.backtest import engine_fast as ef
    plain = ef._check_exits_fast

    def seen(*a, **k):
        got = plain(*a, **k)
        out.extend([x["record"][k] for k in ("ticker", "entry_date", "exit_date", "pnl_pct", "exit_reason")] for x in got)
        return got
    ef._check_exits_fast = seen
    try:
        yield
    finally:
        ef._check_exits_fast = plain


def _job(job: tuple[str, int]) -> dict:
    arm, n = job
    each: list = []
    with ha.as_the_form(arm, {}, _SHARED["days"]), trades_into(each):
        return {**ns.as_kept(arm, n, sa.book(n)), "each": each}


def the_same(rows: list[dict], path: Path) -> int:
    """How many of `rows` are stored in `path`; one of them that is another book there stops the run."""
    there = {(b["arm"], b["draw"]): b["returns"] for b in json.loads(path.read_text())["books"]}
    mine = [b for b in rows if (b["arm"], b["draw"]) in there]
    apart = [(b["arm"], b["draw"]) for b in mine if b["returns"] != there[b["arm"], b["draw"]]]
    if apart or not mine:
        raise RuntimeError(f"{path.name}: not the stored books: {apart[:3] or 'none to hold them against'}")
    return len(mine)


def run_books(outdir: Path, new: Path, high: Path, s30: Path, index: Path, why: Path, stored: Path, workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    started = archive.producer(WHY)

    def done(w: str) -> bool:
        return (outdir / f"books_{w}.json").exists()

    def one(w: str, control: Path) -> None:
        global _SHARED
        _SHARED = {"days": [d.isoformat() for d in sa._SHARED["pre"]["trading_days"]]}
        rows = list(_map(_job, [(a, n) for a in (TODAY, EVERY) for n in range(1, oa.DRAWS[oa.ORDER] + 1)], workers))
        same = the_same(rows, control)
        (outdir / f"books_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books, {same} of them stored before and the same")
    for w, e in oa.each_list(outdir, new, high, s30, index, lambda w: w not in WINDOWS[oa.NEW] or done(w)):
        days = sa._SHARED["days"]
        sa._SHARED["order"] = oa.as_the_book_reads(e[e["date"].between(days[0], days[-1])], True)
        one(w, why / f"why_{w}.json")
    for w in sa.each_window(outdir, high, s30, index, lambda w: w not in WINDOWS[sa.OURS] or done(w)):
        one(w, stored / f"no_stop_{w}.json")


# ── the read ──────────────────────────────────────────────────────────────────

def of_trades(rows: list[list], gone: set[str]) -> dict:
    d = pd.DataFrame(rows, columns=["ticker", "in", "out", "pnl", "why"])
    best = d.groupby(["ticker", "in", "out"])["pnl"].agg(["max", "size"]).nlargest(15, "max")
    return {"trades": len(d), "a trade": float(d["pnl"].mean()), "without the best of a hundred": without_the_best(d["pnl"].to_numpy(float)), "over 50 % of a thousand": float(1000 * (d["pnl"] > 0.5).mean()),
            "companies that are gone": {"trades": int(d["ticker"].isin(gone).sum()), "a trade": float(d.loc[d["ticker"].isin(gone), "pnl"].mean())}, "those that are left": float(d.loc[~d["ticker"].isin(gone), "pnl"].mean()),
            "ends": {k: float(v) for k, v in d["why"].value_counts(normalize=True).items()}, "the best": [[*map(str, k), round(float(r["max"]), 3), int(r["size"])] for k, r in best.iterrows()]}


def by_year(runs: dict[str, list[dict]], arm: str) -> dict[str, float]:
    """What the arm's books made each year, the mean of the draws."""
    s = pd.concat([pd.Series(r["returns"], r["days"][-len(r["returns"]):]).groupby(lambda d: d[:4]).apply(lambda x: float((1 + x).prod() - 1)) for rows in runs.values() for r in rows if r["arm"] == arm])
    return {y: float(v) for y, v in s.groupby(level=0).mean().items()}


def gone_from(new: Path) -> set[str]:
    last = pd.read_parquet(new / "bars.parquet", columns=["ticker", "date"]).groupby("ticker")["date"].max()
    return set(last.index[pd.to_datetime(last) < pd.Timestamp(last.max()) - pd.Timedelta(days=GONE)])


def answer(new: float, index: float, ours: float) -> str:
    """The note's table (odds of 100): real prices on the new companies, real prices on the index, our own list's books."""
    if new < SURE:
        return "the find was the model's or a few trades': asked once more of the unread quarter"
    return "put to Niclas for demo as probable" if min(index, ours) >= EVEN else "nothing for demo: a question about smaller companies"


def read(outdir: Path, new: Path) -> dict:
    real = json.loads((outdir / "real_prices.json").read_text())
    books = {k: sa.stored_books(outdir, "books", ws)[0] for k, ws in WINDOWS.items()}
    whole = {k: ns.of_arm(runs, EVERY, TODAY, 1) for k, runs in books.items()}
    odds = {"B, real prices, the new companies": real[oa.NEW]["odds of 100"], "A, real prices, the index": real[tp.INDEX]["odds of 100"], "C, books, our own list": whole[sa.OURS]["the same at an equal swing"]}
    gone = gone_from(new)
    hangs = {a: of_trades([t for rows in books[oa.NEW].values() for r in rows if r["arm"] == a for t in r["each"]], gone) for a in (TODAY, EVERY)}
    years = {k: {a: by_year(runs, a) for a in (TODAY, EVERY)} for k, runs in books.items()}
    return {"the answer": answer(*odds.values()), "the odds it goes by": odds, "whole books, every trade held less today's form": whole, "what it hangs on, the new companies": hangs, "by year": years}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = {"draw": ("new", "s30"), "fetch": (), "real": ("paths",), "his": (), "books": ("new", "high", "s30", "index", "why", "stored"), "read": ("new",)}
    for name in sorted({x for of in needs.values() for x in of}):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--threads", type=int, default=4)
    what = ap.add_mutually_exclusive_group(required=True)
    for name in needs:
        what.add_argument(f"--{name}", action="store_const", const=name, dest="what")
    a = ap.parse_args(argv)
    if lacks := [x for x in needs[a.what] if getattr(a, x) is None]:
        ap.error(f"--{a.what} needs {', '.join('--' + x for x in lacks)}")
    folder = a.outdir / "real"
    folder.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.what == "draw":
        picks, model = draw(a.new, a.s30)
        picks.to_parquet(folder / "picks.parquet", index=False)
        model.to_parquet(folder / "model.parquet", index=False)
        log(f"{len(picks)} trades drawn, {picks['ticker'].nunique()} names")
    elif a.what == "fetch":
        tp.run_fetch(folder, a.threads, log, as_it_was=True)
    elif a.what == "real":
        archive.write(a.outdir / "real_prices.json", on_real_prices([a.paths, folder], log), why=WHY)
        log("real_prices.json written")
    elif a.what == "his":
        archive.write(a.outdir / "his_form_real.json", his_on_real_prices(folder, log), why=ns.WHY)
        log("his_form_real.json written")
    elif a.what == "books":
        run_books(a.outdir, a.new, a.high, a.s30, a.index, a.why, a.stored, a.workers, log)
    else:
        archive.write(a.outdir / "every_trade_held.json", read(a.outdir, a.new), why=WHY)
        log("every_trade_held.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
