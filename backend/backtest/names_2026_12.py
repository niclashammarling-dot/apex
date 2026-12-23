"""S34: which fallen names come back, a list of names picked with what was known then, the sectors we do not have, and the most of the
account in one name (Niclas 2026-12-23: "Hur testar vi detta? Och hur använder vi det till vår fördel?"; "ska vi ändra tak?"; "Finns det en
bättre logik?").

    venv/bin/python -u -m backend.backtest.names_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --run [--workers 3]    # the caps' books, the roster's turnover
    venv/bin/python -m backend.backtest.names_2026_12 OUTDIR --s30 S30DIR --index INDEXDIR --read                    # names.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s34-which-names-and-how-much-of-each-
preregistration.md. S30DIR holds the roster's trade on every day, INDEXDIR every other member's (direction_2026_12, index_as_it_was_2026_12).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s34-which-names-and-how-much-of-each-preregistration.md"
YEAR = 252
MONTH = 21
SEASON = 60                                                  # sessions turnover and swing are read over
OWN_FALL = -0.05                                             # behind the sector's fund over a month
DROP = -0.05                                                 # the worst day of the month
THIRD = 1 / 3
LIST = 100                                                   # names on the list, about as many as the roster holds
OWN_TRADES = 60                                              # closed name-days a name needs before its own record says anything
CHOSEN = 90                                                  # the odds a split needs on the roster, after its looks, to be read on the index
CAPS = [0.10, 0.12, 0.20, 0.25]
SMALL_YEAR = 40                                              # sessions a year needs before it counts as one
ALSO = {"META": "FB", "WELL": "HCN", "BKNG": "PCLN", "RTX": "UTX", "LIN": "PX", "HWM": "ARNC"}      # a roster name's earlier symbol in the index
LOST = [0.20, 0.30]

_SHARED: dict = {}


# ── what was known at each close ──────────────────────────────────────────────

def levels(moves: pd.DataFrame) -> pd.DataFrame:
    """Sessions x names: the log price from the daily moves, NaN before a name's first and after its last."""
    r = np.log1p(moves)
    return r.fillna(0.0).cumsum().where(r.notna())


def splits(moves: pd.DataFrame) -> pd.DataFrame:
    """Per name and session what A splits on beside the looks: the twelve months but the last, the month's worst day."""
    lv = levels(moves)
    out = pd.concat({"long way": (lv.shift(MONTH) - lv.shift(YEAR)).stack(), "worst day": moves.rolling(MONTH).min().stack()}, axis=1)
    out.index.names = ["date", "ticker"]
    return out.reset_index()


def held_and_fallen(d: pd.DataFrame, sessions: list[str], more: pd.DataFrame) -> pd.DataFrame:
    """The days a held name may be bought once more, with A's four answers."""
    d = d[d["reason"] != "END"].reset_index(drop=True)
    d = d.assign(restless=d.groupby("date")["volatility"].rank(pct=True) > 1 - THIRD, under=ia.under_a_running_trade(d, sessions))
    d = d[d["under"]].merge(more, on=["date", "ticker"], how="inner").dropna(subset=["long way", "worst day"])
    return d.assign(**{"up over the year": d["long way"] > 0, "fell by itself": d["last 21, less the sector"] < OWN_FALL, "fell in a day": d["worst day"] <= DROP}).reset_index(drop=True)


SPLITS = ("up over the year", "fell by itself", "fell in a day", "restless")


def fallen(d: pd.DataFrame, looks: int = len(SPLITS)) -> dict:
    out = {"names and days": len(d), "a trade": float(d["pnl"].mean())}
    for s in SPLITS:
        got = en.cell(en.one_side(d, d[s]), looks, d.loc[d[s], "pnl"].to_numpy(float))
        got["the others"] = {**od.tail(d.loc[~d[s], "pnl"].to_numpy(float)), "a trade": float(d.loc[~d[s], "pnl"].mean())}
        got["part of the days"] = float(d[s].mean())
        out[s] = got
    return out


def chosen_split(r: dict) -> tuple[str, int] | None:
    """The split with the highest odds, on either side, if it reaches CHOSEN after its looks: (name, +1 with it or -1 without it)."""
    best = max(SPLITS, key=lambda s: max(r[s]["p_better"] < 0.5 and 1 - r[s]["p_better"], r[s]["p_worse"] < 0.5 and 1 - r[s]["p_worse"]))
    side = 1 if r[best]["p_better"] < r[best]["p_worse"] else -1
    wrong = min(r[best]["p_better"], r[best]["p_worse"])
    return (best, side) if 100 * (1 - len(SPLITS) * wrong) >= CHOSEN else None


# ── a list picked with what was known ─────────────────────────────────────────

def known(moves: pd.DataFrame, turnover: pd.DataFrame, trades: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Rule -> sessions x names, higher first: each at the session's close, from what lay behind it."""
    lv = levels(moves)
    at = {d: k for k, d in enumerate(moves.index)}
    done = trades.assign(ends=trades["date"].map(at) + trades["hold"].clip(lower=1)).dropna(subset=["ends"])
    done = done[done["ends"] < len(moves)]
    grid = {how: np.zeros(moves.shape) for how in ("sum", "n")}
    col = {t: j for j, t in enumerate(moves.columns)}
    i, j = done["ends"].to_numpy(int), done["ticker"].map(col).to_numpy(int)
    np.add.at(grid["sum"], (i, j), done["pnl"].to_numpy(float))
    np.add.at(grid["n"], (i, j), 1.0)
    s, n = (pd.DataFrame(g, index=moves.index, columns=moves.columns).rolling(YEAR, min_periods=1).sum() for g in (grid["sum"], grid["n"]))
    return {"risen most in a year": lv.shift(MONTH) - lv.shift(YEAR), "risen most in three years": lv.shift(MONTH) - lv.shift(3 * YEAR),
            "largest": turnover.reindex(index=moves.index, columns=moves.columns).rolling(SEASON, min_periods=SEASON // 2).mean(),
            "calmest": -np.log1p(moves).rolling(SEASON, min_periods=SEASON // 2).std(), "our own record": (s / n).where(n >= OWN_TRADES)}


def lists(rule: pd.DataFrame, members: dict[str, set[str]], first: str) -> dict[str, set[str]]:
    """Quarter's first session -> the LIST names of the index the rule put first at the close before it."""
    days = list(rule.index)
    out = {}
    for k in range(1, len(days)):
        d, before = days[k], days[k - 1]
        if d < first or (d[:4], (int(d[5:7]) - 1) // 3) == (before[:4], (int(before[5:7]) - 1) // 3):
            continue
        row = rule.iloc[k - 1].dropna()
        row = row[[t in members[d] for t in row.index]]
        if len(row) >= 2 * LIST:
            out[d] = set(row.nlargest(LIST).index)
    return out


def on_the_list(d: pd.DataFrame, by_quarter: dict[str, set[str]]) -> pd.Series:
    """Whether each name and day was on its quarter's list; NA before the first."""
    starts = sorted(by_quarter)
    k = np.searchsorted(np.array(starts), d["date"].to_numpy(str), side="right") - 1
    return pd.Series([pd.NA if i < 0 else t in by_quarter[starts[i]] for i, t in zip(k, d["ticker"])], index=d.index, dtype="boolean")


def against_all(d: pd.DataFrame, mine: pd.Series, looks: int) -> dict:
    """The mean trade of the names in `mine` less the whole index's the same day."""
    d, mine = d[mine.notna()], mine[mine.notna()].astype(bool)
    a, b = d[mine].groupby("date")["pnl"].agg(["mean", "size"]), d.groupby("date")["pnl"].mean()
    a = a[a["size"] >= en.FEWEST]
    lead = (a["mean"] - b.reindex(a.index)).rename("lead")
    own = d.loc[mine, "pnl"].to_numpy(float)
    years = lead.groupby(lead.index.str[:4]).agg(["mean", "size"])
    years = years[years["size"] >= SMALL_YEAR]["mean"]
    return {**en.cell(lead, looks, own), "the whole index": float(d["pnl"].mean()), "years ahead": int((years > 0).sum()), "years": len(years)}


def whole_index(index: pd.DataFrame, roster: pd.DataFrame, rows) -> tuple[pd.DataFrame, dict[str, set[str]]]:
    """Every member's name and day, today's roster among them on the days its names were in; and who was in, each day."""
    days = sorted(set(index["date"]) | set(roster.loc[roster["date"] >= ia.FROM, "date"]))
    names, was = set(roster["ticker"]), {}
    for d in days:
        m = ia.on(rows, d)
        was[d] = set(m) | {t for t in names if t.replace("-", ".") in m or ALSO.get(t) in m}
    r = roster[roster["date"] >= ia.FROM]
    r = r[[t in was[d] for t, d in zip(r["ticker"], r["date"])]]
    cols = ["date", "ticker", "sector", "pnl", "hold", "reason"]
    return pd.concat([index[cols].assign(ours=False), r[cols].assign(ours=True)], ignore_index=True), was


def by_sector(d: pd.DataFrame) -> dict:
    """C: each sector's members outside the roster less the day's other members outside it; and the roster's own less those."""
    theirs = d[~d["ours"]].reset_index(drop=True)
    count = theirs.groupby("sector")["ticker"].nunique()
    sectors, out = sorted(count[count >= en.FEWEST].index), {}
    for s in sectors:
        here = theirs["sector"] == s
        both = d[d["sector"] == s].reset_index(drop=True)
        out[s] = {"names": int(count[s]), "outside": en.cell(en.one_side(theirs, here), len(sectors), theirs.loc[here, "pnl"].to_numpy(float)),
                  "ours less theirs": en.cell(en.one_side(both, both["ours"]), 1) if both["ours"].any() else {"days": 0}}
    return out


# ── the most in one name ──────────────────────────────────────────────────────

def _book_job(job: tuple[float, int]) -> dict:
    from backend.backtest.excluded_sectors_2026_12 import only_open
    cap, draw = job
    s = _SHARED
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    with only_open(*opened):
        got = rb.one_run(s["pre"], s["closed"], {**s["demo"], "max_position_size": cap}, (regime, True, way), ds.CHANCE, draw, begin=ds.DEMO_DOLLARS, add="down",
                         engine={"l2_risk_overflow_step": math.inf})
    b = got["book"]
    return {"arm": f"{cap:.0%}", "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "highest": float(b["invested"].max())}


def run_all(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    caps = sorted({demo["max_position_size"], *CAPS})
    for w in wh.RUNS:
        path, turned = outdir / f"runs_{w}.json", outdir / f"turnover_{w}.parquet"
        if path.exists() and (turned.exists() or w in wh.OLD):
            continue
        pre = rb._prepare(w, outdir)
        if w not in wh.OLD:
            raw = pre["raw_data"]
            t = pd.DataFrame({n: raw[n]["Close"] * raw[n]["Volume"] for n in pre["ticker_sector"] if n in raw.columns.get_level_values(0)})
            t.index = pd.DatetimeIndex(t.index).strftime("%Y-%m-%d")
            t.to_parquet(turned)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo}
        rows = list(_map(_book_job, [(c, n) for c in caps for n in rb.DRAWS], workers))
        path.write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books")


def caps(outdir: Path, trades: np.ndarray) -> dict:
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    runs = {w: x["books"] for w, x in raw.items()}
    base = f"{rb.files()[0]['max_position_size']:.0%}"
    b = pd.DataFrame([{**{k: r[k] for k in ("arm", "positions", "invested", "highest", "trades")}, **rb.figures(r, rb.FALLS), "window": w} for w, rows in runs.items() for r in rows])
    show = ["cagr", "fall", "positions", "invested", "highest", "trades"]
    arms = {a: {c: float(v) for c, v in g.groupby("window")[show].mean().mean().items()} for a, g in b.groupby("arm")}
    deep = {f"a trade that loses over {x:.0%}": float((trades <= -x).mean()) for x in LOST}
    return {"run at commit": commits.pop(), "arms": arms, "the worst trade": float(trades.min()), **deep,
            f"against {base}": {a: {**od.of_books(runs, a, base), "lead at an equal swing by window": pk.lead_at_even_swing(runs, a, base)} for a in arms if a != base}}


# ── the read ──────────────────────────────────────────────────────────────────

def read(outdir: Path, s30: Path, index: Path) -> dict:
    roster_moves = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    r, _ = dr.table(s30)
    r = r.join(levels(roster_moves).stack().rename("close"), on=["date", "ticker"])
    d, sessions = ia.table(index, s30)
    of = ia.sectors(index / "current.csv")
    d = d.assign(sector=d["ticker"].map(of))
    bars = pd.read_parquet(index / "bars.parquet", columns=["ticker", "date", "Close", "Volume"])
    wide = {c: bars.pivot(index="date", columns="ticker", values=c) for c in ("Close", "Volume")}
    index_moves = wide["Close"].pct_change(fill_method=None)

    ours = fallen(held_and_fallen(r, sorted(roster_moves.index), splits(roster_moves)))
    pick = chosen_split(ours)
    a = {"the roster": ours, "chosen": pick}
    if pick:
        a["the index, read once"] = {k: v for k, v in fallen(held_and_fallen(d, sessions, splits(index_moves)), 1).items() if k in (pick[0], "names and days", "a trade")}

    both, was = whole_index(d[d["reason"] != "END"], r[r["reason"] != "END"], ia.members(index / "members.csv"))
    names = [t for t in roster_moves if t in set(r["ticker"])]
    moves = index_moves.join(roster_moves[names], how="outer").loc["2016-01-04":]
    turned = pd.concat([pd.read_parquet(outdir / f"turnover_{w}.parquet") for w in ("OOS", "IS")])
    turned = turned[~turned.index.duplicated(keep="first")].sort_index()
    rules = known(moves, (wide["Close"] * wide["Volume"]).join(turned[[n for n in names if n in turned]], how="outer"), both)
    was_in = {x: was.get(x, set()) for x in moves.index}
    b = {}
    for rule, frame in rules.items():
        picked = lists(frame, was_in, ia.FROM)
        b[rule] = {"from": min(picked), "quarters": len(picked), "of them ours": float(np.mean([len(p & set(names)) for p in picked.values()])),
                   **against_all(both, on_the_list(both, picked), len(rules))}
    b["today's roster, which knows the answer"] = {"names": int(both.loc[both["ours"], "ticker"].nunique()), **against_all(both, both["ours"].astype("boolean"), 1)}
    return {"A, which fallen names come back": a, "B, a list picked with what was known": b, "C, the sectors": by_sector(both),
            "D, the most in one name": caps(outdir, d.loc[d["reason"] != "END", "pnl"].to_numpy(float))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names and moves, the roster's")
    ap.add_argument("--index", type=Path, required=True, help="the index read's members, bars and trades")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--run", action="store_true", help="run the caps' books and store the roster's turnover")
    ap.add_argument("--read", action="store_true", help="read the four, run nothing")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.run:
        run_all(a.outdir, a.workers, log)
    if a.read:
        archive.write(a.outdir / "names.json", read(a.outdir, a.s30, a.index), why=WHY)
        log("names.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
