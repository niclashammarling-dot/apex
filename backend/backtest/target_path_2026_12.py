"""M2, part 3: a target of 10 per cent by 20 sessions on real five-minute prices, where the daily model of the profit lock was never measured.

    venv/bin/python -m backend.backtest.target_path_2026_12 OUTDIR --draw --high HIGHDIR --s30 S30DIR --index INDEXDIR      # picks.parquet
    withkeys venv/bin/python -u -m backend.backtest.target_path_2026_12 OUTDIR --fetch [--threads 4]                        # their bars, Alpaca
    venv/bin/python -u -m backend.backtest.target_path_2026_12 OUTDIR --model --index INDEXDIR                              # the daily model on the same trades
    venv/bin/python -m backend.backtest.target_path_2026_12 OUTDIR --read                                                   # target_path.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-m2-part-2-target-and-hold-together-chosen-where-it-is-
not-asked-preregistration.md § Part 3. A trade is followed as live runs it (lock_path_2026_12.replay): the stop rests under the highest
polled price, the target is a limit, the poll is the bar's close.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import direction_2026_12 as dr
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-m2-part-2-target-and-hold-together-chosen-where-it-is-not-asked-preregistration.md"
FIRST, LAST = "2017-01-04", "2026-08-31"
TOP = 15                                     # the day's first names in demo's order
TRADES = 3000                                # drawn from each list
LONGEST = 25                                 # sessions a form can hold
STOP = 0.08                                  # demo's
LOCK = [0.04, 0.01]                          # demo's, and the one the daily model was measured on
PART = 200                                   # trades a stored file holds: what a stopped fetch loses
FEW_BARS = 60                                # of a session's 78: under this on the day of the purchase its close is not told
OURS, INDEX = "our own list", "the index outside our list"
SATURDAY, PICK = "6 %, 25 sessions", "10 %, 20 sessions"
FORMS = {SATURDAY: (0.06, 25), "7 %, 20 sessions": (0.07, 20), "8 %, 20 sessions": (0.08, 20), "10 %, 15 sessions": (0.10, 15), PICK: (0.10, 20), "10 %, 25 sessions": (0.10, 25),
         "12 %, 20 sessions": (0.12, 20), "no target, 20 sessions": (wh.NONE, 20)}


def sessions() -> list[str]:
    from backend.market_calendar import _nyse_year
    return [d.isoformat() for y in range(int(FIRST[:4]), int(LAST[:4]) + 1) for d in _nyse_year(y)]


# ── the trades ────────────────────────────────────────────────────────────────

def first_names(d: pd.DataFrame, weights: dict[str, dict[str, float]]) -> pd.DataFrame:
    """The day's first TOP names by demo's order among the names of `d`."""
    e = d.assign(place=ia.order_place(d.reset_index(drop=True), weights).to_numpy()).dropna(subset=["place"])
    return e[e["date"].between(FIRST, LAST)].sort_values(["date", "place"], ascending=[True, False]).groupby("date").head(TOP)


def draw(high: Path, s30: Path) -> pd.DataFrame:
    from backend.backtest import demo_start_2026_12 as ds
    from backend.config import EXCLUDED_SECTORS
    weights = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    ours, everyone = dr.table(high / "s30", unfinished=True)[0], wd.everybody(high / "s30", high / "index")[0]
    ours = ours[~ours["sector"].isin(set(EXCLUDED_SECTORS) - set(ds.ARMS[ds.MONDAY][3]))]
    out = []
    for k, (name, d) in enumerate(((OURS, ours), (INDEX, everyone[~everyone["ours"]]))):
        e = first_names(d, weights)
        out.append(e.sample(n=TRADES, random_state=np.random.RandomState(wh.SEED % 2 ** 31 + k))[["ticker", "date", "sector"]].assign(list=name))
    return pd.concat(out).sort_values(["list", "ticker", "date"]).reset_index(drop=True)


# ── the prices within the day ─────────────────────────────────────────────────

def bars_of(row: dict, days: list[str], headers: dict, pace: lp.Pace, page=lp._page, as_it_was: bool = False) -> list[tuple]:
    """The regular sessions' five-minute bars from the day of the purchase to the longest hold's end. `as_it_was`: of the company the symbol
    was that day, the second under a symbol being written X~2."""
    from datetime import datetime
    k = days.index(row["date"])
    start, end = (datetime.fromisoformat(f"{d}T{t}:00").replace(tzinfo=lp.NY).isoformat() for d, t in ((row["date"], "09:30"), (days[k + LONGEST], "16:00")))
    token, raw = None, []
    while True:
        d = page(row["ticker"].split("~")[0].replace("-", "."), start, end, token, headers, pace, **({"asof": row["date"]} if as_it_was else {}))
        raw += lp.regular(d.get("bars") or [])
        token = d.get("next_page_token")
        if not token:
            return raw


def run_fetch(outdir: Path, threads: int, log, as_it_was: bool = False) -> None:
    picks, headers, pace, days = pd.read_parquet(outdir / "picks.parquet"), lp._keys(), lp.Pace(lp.CALLS_A_MINUTE), sessions()
    parts = range(0, len(picks), PART)
    log(f"{len(picks)} trades in {len(parts)} parts")
    for k in parts:
        path = outdir / f"bars_{k // PART:03d}.parquet"
        if path.exists():
            continue
        rows = picks.iloc[k:k + PART]
        with ThreadPoolExecutor(threads) as pool:
            got = list(pool.map(lambda r: bars_of(r, days, headers, pace, lp._page, as_it_was), rows.to_dict("records")))
        pd.DataFrame([(n, *b) for n, bars in zip(rows.index, got) for b in bars], columns=["trade", "at", "open", "high", "low", "close"]).to_parquet(path, index=False)
        log(f"{path.name}: {sum(map(len, got))} bars, {sum(not g for g in got)} trades without any")


def followed(bars: list[tuple], date: str, days: list[str], forms: dict[str, tuple[float, int]] = FORMS) -> dict | None:
    """Every form's end on the real path: what it made, why, after how many sessions. None where the day of the purchase is not whole."""
    own = [b for b in bars if b[0][:10] == date]
    if len(own) < FEW_BARS and not (len(own) >= FEW_BARS // 2 and own[-1][0][11:] == "12:55"):               # a half day ends at one o'clock
        return None
    entry, k = own[-1][4], days.index(date)
    at = {d: n for n, d in enumerate(days)}
    out = {}
    for name, (target, hold) in forms.items():
        path = [b for b in bars if date < b[0][:10] <= days[k + hold]]
        if not path:
            return None
        got = lp.replay(path, entry, LOCK, target, STOP) or {"pnl": path[-1][4] / entry - 1, "reason": "TIME", "at": path[-1][0]}
        out[name] = (float(got["pnl"]), got["reason"], at[got["at"][:10]] - k)
    return out


# ── the daily model on the same trades ────────────────────────────────────────

def run_model(outdir: Path, index: Path, log) -> None:
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.excluded_sectors_2026_12 import only_open, polled_peak
    picks = pd.read_parquet(outdir / "picks.parquet")
    bars, of, out = pd.read_parquet(index / "bars.parquet"), ia.sectors(index / "current.csv"), []
    for w in wd.WINDOWS:
        a, b = wh.RUNS[w]
        pre = wd.with_the_others(rb._prepare(w, outdir), bars, of)
        with only_open(all_open=True):
            P = ld.panels(pre)
        di, dj = {d: i for i, d in enumerate(P["days"])}, {t: j for j, t in enumerate(P["tickers"])}
        mine = picks[picks["date"].between(a, b)]
        with polled_peak(), lp.sells_the_same_day(), lp.beyond_the_measured("held against the real prices of the same trades"):
            for r in mine.itertuples():
                if r.date in di and r.ticker in dj:
                    for name, (target, hold) in FORMS.items():
                        got = ld._simulate(P, pre, di[r.date], dj[r.ticker], {"tp": target, "sl": STOP, "pl": LOCK, "tdays": hold})
                        out.append((r.Index, name, float(got["pnl"]), got["reason"], int(got["hold"])))
        log(f"{w}: {len(mine)} trades")
    pd.DataFrame(out, columns=["trade", "form", "pnl", "reason", "hold"]).to_parquet(outdir / "model.parquet", index=False)


# ── the read ──────────────────────────────────────────────────────────────────

def real(outdir: Path) -> pd.DataFrame:
    picks, days, out = pd.read_parquet(outdir / "picks.parquet"), sessions(), []
    for f in sorted(outdir.glob("bars_*.parquet")):
        for n, g in pd.read_parquet(f).groupby("trade", sort=False):
            got = followed(list(g[["at", "open", "high", "low", "close"]].itertuples(index=False, name=None)), picks.loc[n, "date"], days)
            out += [(n, k, *v) for k, v in (got or {}).items()]
    return pd.DataFrame(out, columns=["trade", "form", "pnl", "reason", "hold"])


def compared(d: pd.DataFrame, base: pd.DataFrame, dates: pd.Series, looks: int = 1) -> dict:
    """One form less Saturday's, trade by trade."""
    r = lp._compare(d["pnl"] - base["pnl"], dates)
    day, was = (float(x["pnl"].sum() / x["hold"].clip(lower=1).sum()) for x in (d, base))
    return {**od.of_trades(r, looks), "ci95": r["ci95"], "windows": r["windows"], "a trade": float(d["pnl"].mean()), "a day held": day, "a day held, Saturday's": was, "sessions held": float(d["hold"].mean()),
            "ends": {k: float(v) for k, v in d["reason"].value_counts(normalize=True).items()}, "worst twentieth": od.tail(d["pnl"].to_numpy(float))["worst twentieth"]}


def tables(found: pd.DataFrame, picks: pd.DataFrame, trades: list[int]) -> dict:
    by = {k: g.set_index("trade").loc[trades] for k, g in found[found["trade"].isin(trades)].groupby("form")}
    dates = picks.loc[trades, "date"].reset_index(drop=True)
    base = by[SATURDAY].reset_index(drop=True)
    return {k: compared(by[k].reset_index(drop=True), base, dates) for k in FORMS if k != SATURDAY}


def let_through(path: pd.DataFrame, model: pd.DataFrame) -> dict:
    """Of the trades the daily model let reach the target: how many did on the real path, and what the others were sold for."""
    m = path.merge(model, on=["trade", "form"], suffixes=("", " model"))
    out = {}
    for k in FORMS:
        x = m[(m["form"] == k) & (m["reason model"] == "TP")]
        if len(x):
            sold = x[x["reason"] != "TP"]
            out[k] = {"reached the target by the model": len(x), "on real prices": float((x["reason"] == "TP").mean()), "the others were sold for": float(sold["pnl"].mean()) if len(sold) else None}
    return out


def answer(both: dict, index: dict, model: dict) -> str:
    r = both[PICK]
    if r["gain a trade"] <= 0 or r["odds of 100"] < 90 or index[PICK]["odds of 100"] < 80 or r["a day held"] < r["a day held, Saturday's"]:
        return "the find was the model's: discarded" if r["gain a trade"] <= 0 or r["odds of 100"] < 60 else "ahead, but not sure enough: the model is mended and the books run again"
    return "put to him" if r["gain a trade"] >= model[PICK]["gain a trade"] / 2 else "ahead by less than half of the model's lead: the model is mended and the books run again"


def read(outdir: Path) -> dict:
    picks, path, model = pd.read_parquet(outdir / "picks.parquet"), real(outdir), pd.read_parquet(outdir / "model.parquet")
    known = sorted(set(path["trade"]) & set(model.loc[model["reason"] != "END", "trade"]) - set(model.loc[model["reason"] == "END", "trade"]))
    lists = {"both lists": known, **{k: [n for n in known if picks.loc[n, "list"] == k] for k in (INDEX, OURS)}}
    got = {k: {"trades": len(t), "Saturday's form, a trade": {"on real prices": float(path[(path["form"] == SATURDAY) & path["trade"].isin(t)]["pnl"].mean()), "by the model": float(model[(model["form"] == SATURDAY) & model["trade"].isin(t)]["pnl"].mean())},
               "on real prices": tables(path, picks, t), "by the daily model": tables(model, picks, t)} for k, t in lists.items()}
    return {"drawn": len(picks), "followed": len(known), "the answer": answer(got["both lists"]["on real prices"], got[INDEX]["on real prices"], got["both lists"]["by the daily model"]), **got,
            "what the model let through": let_through(path[path["trade"].isin(known)], model)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("high", "s30", "index"):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--threads", type=int, default=4)
    what = ap.add_mutually_exclusive_group(required=True)
    for name in ("draw", "fetch", "model", "read"):
        what.add_argument(f"--{name}", action="store_true")
    a = ap.parse_args(argv)
    if a.draw and not (a.high and a.s30) or a.model and not a.index:
        ap.error("--draw needs --high and --s30, --model needs --index")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.draw:
        d = draw(a.high, a.s30)
        d.to_parquet(a.outdir / "picks.parquet", index=False)
        log(f"{len(d)} trades drawn, {d['ticker'].nunique()} names")
    elif a.fetch:
        run_fetch(a.outdir, a.threads, log)
    elif a.model:
        run_model(a.outdir, a.index, log)
    else:
        archive.write(a.outdir / "target_path.json", read(a.outdir), why=WHY)
        log("target_path.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
