"""S23: does buying more of a name we already hold earn more than any other day we held it (Niclas 2026-11-02: "we can add more if
there is space under the cap?"; 2026-12-23: "kör testet idag").

    venv/bin/python -u -m backend.backtest.add_to_held_2026_12 OUTDIR [--workers 3]     # books and days, six windows
    venv/bin/python -m backend.backtest.add_to_held_2026_12 OUTDIR --read               # add_to_held.json

Pre-registered: vault raw/notes/2026-11/2026-11-10-apex-s23-add-to-held-card.md, amended twice on 2026-12-23, the second time
before this file was written.

Two readings. The trades decide: of all the days a name was held on one side of its entry price, those it passed demo's filters
again on, against those it did not, each given the trade an add would have been. The whole book is the brake: demo from Monday
as it is, with adds above the entry price (UP), with adds at or under it (DOWN), and with every position larger by the same
money (LARGER), since an add that does not beat a plain larger size is a size and not an idea.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-11/2026-11-10-apex-s23-add-to-held-card.md"
NONE, UP, DOWN, LARGER = "no add", "above the entry", "at or under the entry", "larger positions"
SIDE = {NONE: None, UP: "up", DOWN: "down", LARGER: None}
ACCOUNTS = {"demo's own": ds.DEMO_DOLLARS, "10,000": 10_000.0}           # the first decides
FULL = 9                                                               # live's places (data/live_config.json)
CHUNK = 1500

_SHARED: dict = {}


# ── the books ─────────────────────────────────────────────────────────────────

def book(arm: str, account: str, draw: int, size: float = 1.0, whose: str = "demo") -> dict:
    """Demo as it starts on Monday (or live from Saturday), with the arm's adds; `size` scales every position and its cap."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s = _SHARED
    _, regime, way, opened = ds.ARMS[ds.MONDAY if whose == "demo" else ds.LIVE]
    cfg = s["files"][whose]
    with only_open(*opened):
        return rb.one_run(s["pre"], s["closed"], {**cfg, "max_position_size": cfg["max_position_size"] * size}, (regime, True, way),
                          ds.CHANCE, draw, begin=ACCOUNTS[account], add=SIDE[arm])


def added(got: dict) -> int:
    """The trades entered in a name that was already held, from the log."""
    t = [(n, a, b, why) for (n, *_), (a, b, why) in zip(got["names"], got["exits"])]
    return sum(any(n == m and c < a and (a < d or w == "END_OF_BACKTEST") for m, c, d, w in t) for n, a, *_ in t)


def _book_job(job: tuple[str, str, int, float]) -> dict:
    arm, account, draw, size = job
    got = book(arm, account, draw, size)
    b = got["book"]
    row = {"arm": arm, "account": account, "draw": draw, "size": size, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")},
           "positions": float(b["positions"].mean()), "invested": float(b["invested"].mean()), "highest": float(b["invested"].max()), "adds": added(got)}
    if arm == NONE:
        row["held"] = [(n, price, a, b_, why) for (n, price, _), (a, b_, why) in zip(got["names"], got["exits"])]
    return row


def _live_job(draw: int) -> list[tuple[str, float, float]]:
    """Live's trades: (entry day, names held the evening before, result)."""
    got = book(NONE, "10,000", draw, whose="live")
    before = got["book"]["positions"].shift(1).fillna(0.0)
    return [(a, float(before[a]), pnl) for (a, *_), (_, _, pnl, _) in zip(got["exits"], got["log"])]


def larger(rows: list[dict], account: str) -> float:
    """The size at which every position together puts the money to work that UP and DOWN did beyond the reference."""
    inv = {a: float(np.mean([r["invested"] for r in rows if r["arm"] == a and r["account"] == account])) for a in (NONE, UP, DOWN)}
    return 1.0 + (inv[UP] + inv[DOWN] - 2 * inv[NONE]) / inv[NONE]


# ── the days ──────────────────────────────────────────────────────────────────

def held_days(rows: list[dict], days: list[str], close: dict[tuple[str, str], float]) -> pd.DataFrame:
    """Every later day a first trade was held at the close, once however many draws held it, and the side of its entry price."""
    at = {d: k for k, d in enumerate(days)}
    seen = {(n, a, price, len(days) if why == "END_OF_BACKTEST" else at[b]) for r in rows if r["arm"] == NONE for n, price, a, b, why in r["held"]}
    out = [(n, a, days[k], c > price) for n, a, price, last in sorted(seen) for k in range(at[a] + 1, last) if (c := close.get((n, days[k]))) is not None]
    return pd.DataFrame(out, columns=["ticker", "entry", "date", "above"]).drop_duplicates(["ticker", "entry", "date"])


def passes(pre: dict, cfg: dict, opened: tuple[str, ...]) -> set[tuple[str, str]]:
    """The names and days demo's entry filters let through: the engine's own candidates and macro days, VIX, the sector fund's
    rule and the stock ahead of its sector."""
    from backend.backtest import engine_fast as ef
    from backend.backtest.excluded_sectors_2026_12 import only_open
    etf_close = {e: pre["raw_data"][e]["Close"] for e in set(pre["sector_etf"].values()) if e in pre["raw_data"].columns.get_level_values(0)}
    bar, out = cfg["l3_score_threshold_min"], set()
    with only_open(*opened):
        for today in pre["trading_days"]:
            ds_ = today.isoformat()
            macro = ef.macro_status(today, cpi_nfp_pre_days=cfg["l1_eligibility_macro_event_days"])[0]
            if macro == "hard_block" or pre["vix_cache"].get(ds_, 0.0) >= cfg["l1_eligibility_vix_max"]:
                continue
            cut = 1.0 - (cfg["l1_eligibility_macro_pre_event_penalty"] if macro == "pre_event" else 0.0)
            got = ef._get_candidates_from_cache(pre["signal_cache"], pre["ticker_sector"], pre["sector_etf"], pre["etf_cache"], ds_, bar,
                                                pre["spy_cache"].get(ds_, {"regime": 0.0})["regime"], None)
            for c in got:
                score = c["signal_score"] * cut
                fund = etf_close.get(pre["sector_etf"].get(c["sector"], ""))
                if score < bar or not pre["rs_cache"].get((c["ticker"], ds_), True):
                    continue
                if fund is not None and ef.etf_penalty_fails(score, ef.etf_return_as_live(fund, today), cfg["l2_risk_etf_penalty"], cfg["l2_risk_etf_floor"], bar):
                    continue
                out.add((c["ticker"], ds_))
    return out


def _trade_job(cells: list[tuple[int, int]]) -> list[tuple[int, int, float, str, int]]:
    from backend.backtest.excluded_sectors_2026_12 import polled_peak
    from backend.backtest.lock_path_2026_12 import sells_the_same_day
    P, pre, cfg = _SHARED["P"], _SHARED["pre"], _SHARED["files"]["demo"]
    exits = {"tp": cfg["take_profit_pct"], "sl": cfg["stop_loss_pct"], "pl": [cfg["profit_lock_trigger_pct"], cfg["profit_lock_trail_pct"]], "tdays": cfg["max_hold_days"]}
    with polled_peak() as ld, sells_the_same_day():
        return [(i, j, float(r["pnl"]), r["reason"], int(r["hold"])) for i, j in cells for r in [ld._simulate(P, pre, i, j, exits)]]


def run_all(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    demo, live = rb.files()
    started = archive.producer(WHY)
    for w in wh.RUNS:
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        with only_open(all_open=True):                                     # the opened sectors' names are held too
            P = ld.panels(pre)
        _SHARED = {"pre": pre, "P": P, "closed": co.closed_market_days(pre), "files": {"demo": demo, "live": {**live, "stop_loss_pct": rb.LIVE_STOP_FROM_SATURDAY}}}
        rows = list(_map(_book_job, [(a, acc, d, 1.0) for a in (NONE, UP, DOWN) for acc in ACCOUNTS for d in rb.DRAWS], workers))
        size = {acc: larger(rows, acc) for acc in ACCOUNTS}
        rows += list(_map(_book_job, [(LARGER, acc, d, size[acc]) for acc in ACCOUNTS for d in rb.DRAWS], workers))
        log(f"{w}: {len(rows)} books, positions larger by {size}")
        full = [x for part in _map(_live_job, list(rb.DRAWS), workers) for x in part]
        d = held_days(rows, P["days"], pre["price_cache"])
        again = passes(pre, demo, ds.OPENED)
        d["again"] = [(t, x) in again for t, x in zip(d["ticker"], d["date"])]
        di, dj = {x: i for i, x in enumerate(P["days"])}, {t: j for j, t in enumerate(P["tickers"])}
        cells = sorted({(di[x], dj[t]) for x, t in zip(d["date"], d["ticker"])})
        got = {(i, j): rest for part in _map(_trade_job, [cells[k:k + CHUNK] for k in range(0, len(cells), CHUNK)], workers) for i, j, *rest in part}
        d[["pnl", "reason", "hold"]] = [got[di[x], dj[t]] for x, t in zip(d["date"], d["ticker"])]
        d.to_parquet(outdir / f"days_{w}.parquet", index=False)
        path.write_text(json.dumps({"producer": started, "books": rows, "size": size, "live": full}))
        log(f"{w}: {len(d)} held days, {int(d['again'].sum())} of them passed again")


# ── the read ──────────────────────────────────────────────────────────────────

def against_other_days(d: pd.DataFrame) -> dict:
    """Per side, the days that passed again less the days that did not: points a trade, months drawn whole, Holm over the two."""
    d = d[d["reason"] != "END"]
    out = {}
    for name, above in ((UP, True), (DOWN, False)):
        g = d[d["above"] == above]
        r = wh.split_ci(g["pnl"].to_numpy(float), g["again"].to_numpy(bool), g["date"].str[:7].to_numpy())
        r["windows"] = {w: float(x.loc[x["again"], "pnl"].mean() - x.loc[~x["again"], "pnl"].mean()) for w in wh.READ
                        if (x := wh.in_window(g, w))["again"].any() and (~x["again"]).any()}
        r["days held"] = {"again": float(g.loc[g["again"], "hold"].mean()), "not": float(g.loc[~g["again"], "hold"].mean())}
        out[name] = r
    return co.judge(out)


def full_book(live: pd.DataFrame) -> dict:
    """The look beside the test: live's trades entered with FULL names or more held, less those entered with fewer."""
    kept = (live["held"] >= FULL).to_numpy(bool)
    r = wh.split_ci(live["pnl"].to_numpy(float), kept, live["date"].str[:7].to_numpy())
    r["windows"] = {w: float(x.loc[x["held"] >= FULL, "pnl"].mean() - x.loc[x["held"] < FULL, "pnl"].mean()) for w in wh.READ
                    if (x := wh.in_window(live, w))["held"].ge(FULL).any() and x["held"].lt(FULL).any()}
    return r


def whole_books(b: pd.DataFrame, falls: list[float]) -> dict:
    """Per account: the arms, UP and DOWN and LARGER against the reference, and UP and DOWN against LARGER, with the brake."""
    out: dict = {}
    k = f"cagr at {falls[0]:.0%}"
    show = ["cagr", "fall", k, "positions", "invested", "highest", "trades", "adds", "closed_fall", "size"]
    for acc, g in b.groupby("account", sort=False):
        arms = {a: {c: float(v) for c, v in x.groupby("window")[show].mean().mean().items()} for a, x in g.groupby("arm", sort=False)}
        ref = rb.against(g, NONE, falls)
        size = rb.against(g[g["arm"] != NONE], LARGER, falls)
        stops = {a: bool(sum(v < 0 for v in x[k]["windows"].values()) >= co.BRAKE_WINDOWS and x[k]["mean"] < 0) for a, x in ref.items()}
        out[acc] = {"arms": arms, "against no add": ref, "against larger positions": size, "the brake stops": stops}
    return out


def read(outdir: Path) -> dict:
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    b = pd.DataFrame([{**{k: v for k, v in r.items() if k != "held"}, "window": w} for w, x in raw.items() for r in x["books"]])
    b = pd.concat([b.drop(columns=["days", "returns"]), pd.DataFrame([rb.figures(r, rb.FALLS) for r in b.to_dict("records")])], axis=1)
    d = pd.concat([pd.read_parquet(outdir / f"days_{w}.parquet") for w in wh.RUNS], ignore_index=True)
    live = pd.DataFrame([x for w in wh.RUNS for x in raw[w]["live"]], columns=["date", "held", "pnl"])
    return {"run at commit": commits.pop(), "held days": {"all": len(d), "passed again": int(d["again"].sum())}, "size of LARGER": {w: x["size"] for w, x in raw.items()},
            "the days that passed again, against the other days held": against_other_days(d), "whole books": whole_books(b, rb.FALLS),
            "a look: live's trades into a full book, less the others": full_book(live)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if not a.read:
        run_all(a.outdir, a.workers, log)
        return 0
    archive.write(a.outdir / "add_to_held.json", read(a.outdir), why=WHY)
    log("add_to_held.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
