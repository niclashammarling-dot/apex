"""The order demo buys by, alone: against a lot, on companies no test has read and in whole books on three lists (Niclas 2026-12-30: "Då
säkerställer vi detta nu").

    venv/bin/python -u -m backend.backtest.order_alone_2026_12 OUTDIR --books --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR
        --plateau M2DIR [--workers 3]                                                                                # books_<window>.json
    venv/bin/python -m backend.backtest.order_alone_2026_12 OUTDIR --read --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR
        --lots BY_LOT.json                                                                                           # order_alone.json
    venv/bin/python -m backend.backtest.order_alone_2026_12 OUTDIR --a-day --new NEWDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR   # order_a_day.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-30-apex-the-orders-own-edge-on-names-no-test-has-read-
preregistration.md. NEWDIR is names_unread_2026_12's and INDEXDIR index_as_it_was_2026_12's, both with false_jumps_2026_12's nights taken out
and the trades made on those prices; the trades are read by the code of 12-24 (by_lot_2026_12), the books are M2's (saturday_2026_12). A lot gives every name another name's places for a quarter at a time, so it keeps to its names as long as the order does.
A year is judged with both books swinging as much, as the other tests of whole books are; the plain figure stands beside.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from bisect import bisect_right
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import by_lot_2026_12 as bl
from backend.backtest import conditions_2026_12 as co
from backend.backtest import depth_2026_12 as dp
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import names_unread_2026_12 as nu
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = nu.WHY
ORDER, LOT, SCORE, TURNED = "the order", "a lot", "today's score", "the order turned round"
DRAWS = {"the order": 20, "a lot": 20, "today's score": 10, "the order turned round": 10}
NEW = "companies no test has read"
NO_ORDER = ("OLD1", "OLD2")                  # our own list's windows before the first weights
WINDOWS = {sa.OURS: tuple(w for w in sa.WINDOWS[sa.OURS] if w not in NO_ORDER), sa.INDEX: sa.WINDOWS[sa.INDEX], NEW: tuple(f"new_{w}" for w in wd.WINDOWS)}
SINCE = {sa.OURS: "2008-01-01", sa.INDEX: "2017-01-01", NEW: "2017-01-01"}
CERTAIN, BOTH_LISTS, NEARLY, BOOKS = 95, 97.5, 90, 80                          # odds of 100 in the table's first row
PROBABLE, PROBABLE_BOOKS, WORSE = 80, 65, 10
GONE = 14                                    # days before its last bar was due that a name's prices end: it has left the market

_SHARED: dict = {}


# ── who is asked, and in what order ───────────────────────────────────────────

def weights_of(s30: Path) -> dict[str, dict[str, float]]:
    return json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]


def placed(d: pd.DataFrame, weights: dict[str, dict[str, float]]) -> pd.DataFrame:
    """Every name's place among the day's names by the order, 0 to 1, where it has one."""
    e = d.assign(new=ia.order_place(d.reset_index(drop=True), weights).to_numpy()).dropna(subset=["new"])
    return e.assign(place=e.groupby("date")["new"].rank(pct=True).astype(float))[["date", "ticker", "sector", "score", "place"]]


def handed_on(e: pd.DataFrame, draw: int) -> pd.DataFrame:
    """A lot: each quarter every name gets the places of another name drawn for it, day by day; on a day the other has none it is not asked."""
    rng, sector, out = np.random.default_rng([wh.SEED, draw]), e.drop_duplicates("ticker").set_index("ticker")["sector"], []
    for _, g in e.groupby(e["date"].str[:4] + ((e["date"].str[5:7].astype(int) - 1) // 3).astype(str)):
        p = g.pivot(index="date", columns="ticker", values="place")
        own, theirs = p.to_numpy(), p.to_numpy()[:, rng.permutation(p.shape[1])]
        i, j = np.nonzero(~np.isnan(own) & ~np.isnan(theirs))
        out.append(pd.DataFrame({"date": p.index.to_numpy()[i], "ticker": p.columns.to_numpy()[j], "place": theirs[i, j]}))
    d = pd.concat(out, ignore_index=True)
    return d.assign(sector=d["ticker"].map(sector))


def asked_in(e: pd.DataFrame, arm: str, draw: int) -> pd.DataFrame:
    if arm == LOT:
        return handed_on(e, draw)
    return e.assign(place={ORDER: e["place"], SCORE: e["score"], TURNED: 1 - e["place"]}[arm])


def as_the_book_reads(e: pd.DataFrame, index: bool) -> dict:
    """The index's form of an order, each day's first names, or our own list's, every name's place."""
    if not index:
        return dict(zip(zip(e["ticker"], e["date"]), e["place"].astype(float)))
    return wd._lists(e.sort_values(["date", "place"], ascending=[True, False]).groupby("date").head(wd.DEPTH), "place")


# ── the books ─────────────────────────────────────────────────────────────────

def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s = sa._SHARED
    s["order"] = as_the_book_reads(asked_in(_SHARED["placed"], arm, draw), s["window"].startswith(sa.ht.INDEX))
    got = sa.book(draw)
    made = np.array([p for *_, p, _ in got["log"]], float)
    return {"arm": arm, "draw": draw, **sa.kept(got), "a trade": float(made.mean()), "worst twentieth": od.tail(made)["worst twentieth"]}


def _run(outdir: Path, name: str, e: pd.DataFrame, started: dict, workers: int, log, plateau: Path | None = None) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    days = sa._SHARED["days"]
    _SHARED = {"placed": e[e["date"].between(days[0], days[-1])]}
    rows = list(_map(_job, [(a, n) for a in DRAWS for n in range(1, DRAWS[a] + 1)], workers))
    same = sa.as_m2s([{**r, "arm": sa.TODAY} for r in rows if r["arm"] == ORDER], plateau, name) if plateau else 0
    (outdir / f"books_{name}.json").write_text(json.dumps({"producer": started, "books": rows}))
    log(f"{name}: {len(rows)} books, M2's in {same} draws")


def each_list(outdir: Path, new: Path, high: Path, s30: Path, index: Path, stored: Callable[[str], bool]) -> Iterator[tuple[str, pd.DataFrame]]:
    """Every window that is not `stored` on the three lists, the new names first, prepared for saturday_2026_12's book: what it is called, and
    every name's place by the order each day."""
    weights = weights_of(s30)
    late = {w: b for w, b in weights.items() if w >= "2015"}
    if not all(stored(f"new_{w}") for w in wd.WINDOWS):
        d = ia.table(new, s30)[0]
        of, bars = ia.sectors(new / "current.csv"), pd.read_parquet(new / "bars.parquet")
        e = placed(d.assign(sector=d["ticker"].map(of)), late)
        e = e[~e["sector"].isin(_closed())]
        for w in wd.WINDOWS:
            if not stored(f"new_{w}"):
                plain = rb._prepare(w, outdir)
                first, last = plain["trading_days"][0].isoformat(), plain["trading_days"][-1].isoformat()
                mine = set(e.loc[e["date"].between(first, last), "ticker"])
                pre = wd.with_the_others(plain, bars[bars["ticker"].isin(mine)], of)
                start = max(e["date"].min(), first)
                sa._SHARED.clear()
                sa._SHARED.update(pre=pre, closed=co.closed_market_days(pre), window=f"{sa.ht.INDEX}_{w}", demo=rb.files()[0], start=start,
                                  days=[x.isoformat() for x in pre["trading_days"] if x.isoformat() >= start])
                yield f"new_{w}", e
    ours, theirs = (placed(d, w) for d, w in ((dr.table(high / "s30", unfinished=True)[0], weights), (wd.everybody(high / "s30", index)[0], late)))
    for w in sa.each_window(outdir, high, s30, index, lambda w: w in NO_ORDER or stored(w)):
        yield w, theirs if w.startswith(sa.ht.INDEX) else ours


def run_books(outdir: Path, new: Path, high: Path, s30: Path, index: Path, plateau: Path, workers: int, log) -> None:
    started = archive.producer(WHY)
    for w, e in each_list(outdir, new, high, s30, index, lambda w: (outdir / f"books_{w}.json").exists()):
        _run(outdir, w, e, started, workers, log, plateau if w in WINDOWS[sa.OURS] else None)          # M2's books on the index stood on the prices as fetched


def _closed() -> set[str]:
    """The sectors demo does not buy in."""
    from backend.backtest import demo_start_2026_12 as ds
    from backend.config import EXCLUDED_SECTORS
    return set(EXCLUDED_SECTORS) - set(ds.ARMS[ds.MONDAY][3])


# ── the read ──────────────────────────────────────────────────────────────────

def with_interval(runs: dict[str, list[dict]], arm: str, base: str) -> dict:
    """odds_2026_12's read of whole books, with the 95 % interval of what a year gains."""
    d = od._daily_lead(runs, arm, base)
    drawn = od._drawn(d["lead"].to_numpy(float), (d["window"] + d["date"].str[:7]).to_numpy()) * od.YEAR
    return {**od.of_books(runs, arm, base), "ci95 a year": [float(x) for x in np.percentile(drawn, [2.5, 97.5])]}


def half_in_each(a: dict[str, list[dict]], b: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Two lists' books as one with half its money in each, window by window and draw by draw, on the days both have: a month is one month
    then, and not two."""
    out = {}
    for (w, x), y in zip(a.items(), b.values()):
        theirs = {(r["arm"], r["draw"]): pd.Series(r["returns"], r["days"][-len(r["returns"]):]) for r in y}
        rows = []
        for r in x:
            if (r["arm"], r["draw"]) in theirs:
                both = pd.concat([pd.Series(r["returns"], r["days"][-len(r["returns"]):]), theirs[r["arm"], r["draw"]]], axis=1, join="inner").mean(axis=1)
                rows.append({"arm": r["arm"], "draw": r["draw"], "days": both.index.tolist(), "returns": both.tolist()})
        out[w] = rows
    return out


def turnover_places(new: Path) -> list[tuple[str, dict[str, int]]]:
    """Each quarter's first session, and every company's place by dollars traded, the first 0."""
    csv.field_size_limit(10 ** 9)
    with (new / "members.csv").open(encoding="utf-8") as f:
        return [(r["date"], {t: k for k, t in enumerate(r["tickers"].split(","))}) for r in csv.DictReader(f)]


def gone(new: Path) -> tuple[set[str], list[str]]:
    """The names whose prices ended before they were due: bought up, bankrupt or taken off the market while on the list or soon after. And
    those on the list that have no prices at all (false_jumps_2026_12.ANOTHERS)."""
    last = pd.read_parquet(new / "bars.parquet", columns=["ticker", "date"]).groupby("ticker")["date"].max()
    due = {t: first for first, places in turnover_places(new) for t in places}

    def end(first: str) -> str:
        return min((date.fromisoformat(first) + timedelta(days=92 + nu.AFTER)).isoformat(), unread.until())
    return {t for t, first in due.items() if t in last and last[t] < (date.fromisoformat(end(first)) - timedelta(days=GONE)).isoformat()}, sorted(set(due) - set(last.index))


def beside(d: pd.DataFrame, new: Path, late: dict) -> dict:
    """What stands beside the question on the new names and decides nothing."""
    rows, (left, without) = turnover_places(new), gone(new)
    firsts = [first for first, _ in rows]
    k = [rows[bisect_right(firsts, x) - 1][1].get(t, nu.LIST) for x, t in zip(d["date"], d["ticker"])]
    upper = np.array(k) < nu.LIST // 2
    place = d.groupby("date")[bl.ORDER].rank(pct=True)
    top = d.loc[place > 1 - dr.FIFTH, "pnl"].to_numpy(float), d.loc[place <= 1 - dr.FIFTH, "pnl"].to_numpy(float)
    return {"by its place": dp.by_place(d.drop(columns=bl.ORDER), late, d, SINCE[NEW]), "today's score": en.cell(dr.fifths(d, "score"), 1),
            "the half most traded": en.cell(dr.fifths(d[upper], bl.ORDER), 1), "the half less traded": en.cell(dr.fifths(d[~upper], bl.ORDER), 1),
            "on the list without prices": without, "names that have left the market": len(left & set(d["ticker"])),
            "without those that have left": en.cell(dr.fifths(d[~d["ticker"].isin(left)], bl.ORDER), 1),
            "each figure alone": {x: {y: z for y, z in en.cell(dr.fifths(d, x), 1).items() if y in ("odds of 100", "gain a trade", "ci95")} for x in dr.KNOWN},
            "the highest fifth's trades, and the others'": [od.tail(x) for x in top]}


def answer(a_months: float, a_lot: float, both: float, books: float, ours: float) -> str:
    """The table. `a_*`: odds of 100 on the new names by months and by lot; `both`: the two lists together; `books`: whole books on the two
    together at an equal swing; `ours`: what a year gains on our own list."""
    if (min(a_months, a_lot) >= CERTAIN or both >= BOTH_LISTS and a_months >= NEARLY) and books >= BOOKS and ours >= 0:
        return "an edge of its own: certain"
    if a_months <= WORSE or books <= WORSE:
        return "worse than a lot: put to him the same day, to take it out of demo"
    if a_months >= PROBABLE and books >= PROBABLE_BOOKS:
        return "probable: the order stays, and is asked once more of the unread quarter, 2027-03-29"
    return "not shown: put to him, with a new fit of the weights on all names as the next step"


def of_trades(d: pd.DataFrame, weights: dict) -> tuple[pd.DataFrame, pd.Series]:
    """The trades that closed with the order's figure beside, and each day's highest fifth less its lowest."""
    d = d[d["reason"] != "END"].reset_index(drop=True)
    d = d.assign(**{bl.ORDER: ia.order_place(d, weights)}).dropna(subset=[bl.ORDER]).reset_index(drop=True)
    return d, dr.fifths(d, bl.ORDER)


def a_day_held(lists: dict[str, pd.DataFrame]) -> dict:
    """What a session of tied-up money gave in the day's highest and lowest fifth and the three between, and the highest less each of them by
    whole months drawn; the lists together are the mean of their differences in the same months. Asked after the answer was read, and decides
    nothing: a trade that the order puts high runs longer, and a book sees the session and not the trade."""
    of = {}
    for name, d in lists.items():
        place = d.groupby("date")[bl.ORDER].rank(pct=True)
        part = np.select([place <= dr.FIFTH, place > 1 - dr.FIFTH], ["lowest", "highest"], "between")
        of[name] = d.assign(part=part, month=d["date"].str[:7])
    sums = {name: d.groupby(["month", "part"])[["pnl", "hold"]].sum().unstack("part") for name, d in of.items()}
    months = sorted(set.intersection(*(set(m.index) for m in sums.values())))
    drawn = np.random.default_rng(wh.SEED).integers(0, len(months), (wh.DRAWS, len(months)))

    def a_session(m: pd.DataFrame, part: str, at: np.ndarray) -> np.ndarray:
        won, held = (m.loc[months, (k, part)].to_numpy(float)[at].sum(axis=-1) for k in ("pnl", "hold"))
        return won / held
    out, less = {}, {}
    for name, m in sums.items():
        plain = of[name].groupby("part")[["pnl", "hold"]].mean()
        out[name] = {part: {"a trade": float(r["pnl"]), "sessions held": float(r["hold"]), "a session": float(r["pnl"] / r["hold"])} for part, r in plain.iterrows()}
        less[name] = {part: a_session(m, "highest", drawn) - a_session(m, part, drawn) for part in ("lowest", "between")}
    less["together"] = {part: np.mean([x[part] for x in less.values()], axis=0) for part in ("lowest", "between")}
    for name, x in less.items():
        out.setdefault(name, {}).update({f"highest less {part}": {"a session": float(v.mean()), "ci95": [float(y) for y in np.percentile(v, [2.5, 97.5])],
                                                                  "odds of 100": 100 * float((v > 0).mean())} for part, v in x.items()})
    return out


def read(outdir: Path, new: Path, high: Path, s30: Path, index: Path, lots: Path) -> dict:
    weights = weights_of(s30)
    late = {w: b for w, b in weights.items() if w >= "2015"}
    (old, _), (right, right_days), (d, days) = (of_trades(ia.table(folder, s30)[0], weights) for folder in (high / "index", index, new))
    then, again = json.loads(lots.read_text())[bl.INDEX][bl.ORDER], bl.looked(old, bl.ORDER)
    if then["by months drawn"] != again["by months drawn"]:
        raise RuntimeError(f"the read does not give the index's figures of 12-24: {again['by months drawn']} for {then['by months drawn']}")
    a = {**en.cell(days, 1), "by lot": bl.looked(d, bl.ORDER)["by lot"]}
    b = en.cell(pd.concat([right_days, days], axis=1, join="inner").mean(axis=1), 1)
    runs, commits = {}, set()
    for k, windows in WINDOWS.items():
        runs[k], commit = sa.stored_books(outdir, "books", windows)
        commits.add(commit)
    if len(commits) != 1:
        raise ValueError(f"the books were run on more than one commit: {sorted(commits)}")
    joint = half_in_each(runs[sa.INDEX], runs[NEW])
    books = {**{k: {f"{x} over {y}": with_interval(r, x, y) for x, y in ((ORDER, LOT), (ORDER, SCORE), (ORDER, TURNED), (SCORE, LOT))} for k, r in runs.items()},
             "the index and the new names together": {f"{ORDER} over {LOT}": with_interval(joint, ORDER, LOT), f"{ORDER} over {TURNED}": with_interval(joint, ORDER, TURNED)}}
    whole = books["the index and the new names together"][f"{ORDER} over {LOT}"]
    shape = {k: {x: {"a year": wd.growth(r, x), **{c: float(np.mean([y[c] for rows in r.values() for y in rows if y["arm"] == x])) for c in ("trades", "a trade", "worst twentieth", "invested")}} for x in DRAWS} for k, r in runs.items()}
    return {"the answer": answer(a["odds of 100"], a["by lot"]["odds of 100"], b["odds of 100"], whole["the same at an equal swing"], books[sa.OURS][f"{ORDER} over {LOT}"]["gain a year"]),
            "run at commit": commits.pop(), "A. the new names": {**a, "names and days": len(d), "names": int(d["ticker"].nunique()), "names a day": float(d.groupby("date").size().mean()), "a trade": float(d["pnl"].mean())},
            "the index, as read on 12-24": again, "the index with false nights out": bl.looked(right, bl.ORDER), "B. the two together": b, "C. whole books": books, "the books themselves": shape, "D. beside": beside(d, new, late),
            "the list": json.loads((new / "unread.json").read_text())}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("new", "high", "s30", "index"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    for name in ("plateau", "lots"):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--books", action="store_true", help="run the whole books")
    ap.add_argument("--read", action="store_true", help="read what is stored")
    ap.add_argument("--a-day", action="store_true", help="what a session held gave by the order's fifths, on the new names and the index")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.books:
        run_books(a.outdir, a.new, a.high, a.s30, a.index, a.plateau, a.workers, log)
    if a.read:
        archive.write(a.outdir / "order_alone.json", read(a.outdir, a.new, a.high, a.s30, a.index, a.lots), why=WHY)
        log("order_alone.json written")
    if a.a_day:
        weights = weights_of(a.s30)
        got = a_day_held({k: of_trades(ia.table(folder, a.s30)[0], weights)[0] for k, folder in ((NEW, a.new), (sa.INDEX, a.index))})
        archive.write(a.outdir / "order_a_day.json", got, why=WHY)
        log("order_a_day.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
