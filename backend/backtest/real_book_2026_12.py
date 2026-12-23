"""A test book as full as the real one, how much to invest and when, and demo against live before its start (Niclas 2026-12-22:
"Men vi ligger väldigt sällan på max positions? Hur ofta används verkligen allt kapital till max?").

    venv/bin/python -u -m backend.backtest.real_book_2026_12 OUTDIR --calibrate [--workers 3]   # chance.json: positions only, no return
    venv/bin/python -u -m backend.backtest.real_book_2026_12 OUTDIR --run [--workers 3]         # every arm, six windows, five draws
    venv/bin/python -m backend.backtest.real_book_2026_12 OUTDIR --second-road                  # the layer's answer without the engine
    venv/bin/python -m backend.backtest.real_book_2026_12 OUTDIR --read [--fall 0.16]           # real_book.json, at any accepted fall

Pre-registered before any run: vault raw/notes/2026-12/2026-12-22-apex-a-test-book-as-full-as-the-real-one-preregistration.md.

The engine has no sentiment, options or Claude, so nothing turns its candidates away and its places run out on days the real
books have room. Here a candidate gets past with one chance, set so that the book holds as many positions as live did on the
same days. Every run's daily results are kept: a new accepted fall is a new reading, never a new run.
"""
from __future__ import annotations

import argparse
import json
import pickle
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import conditions_2026_12 as co
from backend.backtest import wider_history_2026_12 as wh
from backend.backtest.lock_path_2026_12 import ROWS, _draw, sells_the_same_day

PREREG = "vault raw/notes/2026-12/2026-12-22-apex-a-test-book-as-full-as-the-real-one-preregistration.md"
SAME_DAYS = ("2026-07-07", "2026-10-16")     # live's first session on the account, and the engine's last
WARM = "2026-04-01"                          # the calibration's first session: the book is full by the first of the same days
LIVE_HELD = 5.1                              # live's positions at the close, the mean over the same days (data/apex.db, 2026-12-22)
CHANCES = [0.03, 0.05, 0.07, 0.10, 0.14, 0.20, 0.30]
CALIBRATION_DRAWS = 20
DRAWS = [1, 2, 3, 4, 5]
FALLS = [0.16, 0.10]                         # what we accept in demo from R225, and what was accepted the evening before
CALM_VIX = 16.0                              # full size at or under it, CALM_VIX / VIX of it above
HALF = 0.5
LIVE_STOP_FROM_SATURDAY = 0.08               # Niclas 2026-12-22, the apex Saturday 12-26 order, item 0
PERIODS = {"3 months": 63, "6 months": 126, "12 months": 252}
STEP = 21
SECOND_SIZE = 0.08                           # the second road's position, a share of the account; live's mean is 0.09
# regime layer, profit lock, what happens under SPY's average
ARMS = {"today": (True, True, "stop"), "no lock": (True, False, "stop"), "no regime layer": (False, True, "stop"), "neither": (False, False, "stop"),
        "half size under the average": (False, True, "half"), "full size under the average": (False, True, "full"), "size by VIX": (False, True, "vix")}
WAYS = ("stop", "half", "full", "vix")

_SHARED: dict = {}


# ── the book ──────────────────────────────────────────────────────────────────

@contextmanager
def turns_away(chance: float, draw: int, weekly: bool = False):
    """engine_fast's candidates with all but `chance` of them turned away, for this block: the same name and day draw the same
    number in every arm. `weekly`: one number for the name's whole week."""
    from backend.backtest import engine_fast as ef
    plain = ef._get_candidates_from_cache

    def some(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw):
        when = "{}-{}".format(*date.fromisoformat(today_str).isocalendar()[:2]) if weekly else today_str
        return [c for c in plain(signal_cache, ticker_sector, sector_etf, etf_cache, today_str, *a, **kw) if _draw(c["ticker"], f"{draw}|{when}") < chance]
    ef._get_candidates_from_cache = some
    try:
        yield
    finally:
        ef._get_candidates_from_cache = plain


def by_day(way: str, days: list[str], closed: set[str], vix: dict[str, float]) -> tuple[dict[str, float], dict[str, float] | None]:
    """What a way of meeting a weak market does to a day: (the fear index the engine sees, the share of a full position)."""
    if way == "stop":
        return {**vix, **dict.fromkeys(closed, 1000.0)}, None
    if way == "full":
        return vix, None
    if way == "half":
        return vix, {d: HALF if d in closed else 1.0 for d in days}
    if way == "vix":
        return vix, {d: min(1.0, CALM_VIX / vix[d]) if vix.get(d) else 1.0 for d in days}
    raise ValueError(f"unknown way {way!r}, one of {WAYS}")


def held(trades: list[dict], days: list[str], equity: pd.Series) -> pd.DataFrame:
    """Per session the open positions at the close and their cost as a share of the account."""
    at = {d: k for k, d in enumerate(days)}
    n, cost = np.zeros(len(days)), np.zeros(len(days))
    for t in trades:
        a = at[t["entry_date"]]
        b = len(days) if t["exit_reason"] == "END_OF_BACKTEST" else at[t["exit_date"]]
        n[a:b] += 1
        cost[a:b] += t["amount"]
    return pd.DataFrame({"positions": n, "invested": cost / equity.to_numpy(float)}, index=days)


def closed_fall(trades: list[dict], start: float) -> float:
    """The deepest fall of the start plus closed trades, L0's measure (l0_portfolio.realised_drawdown)."""
    done = sorted((t for t in trades if t["exit_reason"] != "END_OF_BACKTEST"), key=lambda t: t["exit_date"])
    eq = start + np.cumsum([t["pnl"] for t in done]) if done else np.array([start])
    peak = np.maximum.accumulate(np.r_[start, eq])[1:] if done else eq
    return float(((peak - eq) / peak).max())


def one_run(pre: dict, closed: set[str], cfg: dict, arm: tuple[bool, bool, str], chance: float, draw: int, start: str | None = None,
            weekly: bool = False, end: str | None = None, begin: float = 10_000.0, add: str | None = None, engine: dict | None = None,
            scale: dict[str, float] | None = None) -> dict:
    """One whole book: demo's or live's file, the arm's layers, its candidates turned away; the lock sells as the real prices show.
    `start` and `end`: the book opens empty at the one and is read to the other, both within the window. `begin`: the account's
    dollars, which decide how soon the engine's smallest order (50 dollars, demo's own) refuses the next position. `add`: a held
    name that is a candidate again is bought once more ("up", "down"; S23). `engine`: keywords of engine_fast.run beside the file's.
    `scale`: a day's share of a position on top of the arm's own (0: nothing is bought; halt_2026_12)."""
    from contextlib import nullcontext

    from backend.backtest import profit_metrics as pm
    from backend.backtest.config_keys_2026_12 import size_cap
    from backend.backtest.engine_fast import run
    from backend.backtest.exit_rules import POLLED_PEAK_GAP
    regime, lock, way = arm
    days = [d.isoformat() for d in pre["trading_days"] if (start is None or d.isoformat() >= start) and (end is None or d.isoformat() <= end)]
    vix, share = by_day(way, days, closed, pre["vix_cache"])
    if scale is not None:
        share = {d: (share or {}).get(d, 1.0) * scale[d] for d in days}
    with size_cap(cfg["max_position_size"]), turns_away(chance, draw, weekly), sells_the_same_day() if lock else nullcontext():
        res = run(days[0], days[-1], initial_balance=begin, precomputed={**pre, "vix_cache": vix}, exposure_factor=share,
                  add_to_held=add, **co.book_kwargs(cfg, regime, lock), **({"peak_haircut": POLLED_PEAK_GAP} if lock else {}), **(engine or {}))
    log = res["trade_log"]
    curve = pd.Series({p["date"]: p["balance"] for p in res["equity_curve"]}).groupby(level=0).last().reindex(days).ffill()
    book = held(log, days, curve)
    r = pm.daily_returns(res["equity_curve"])
    return {"days": days, "returns": [round(float(x), 7) for x in r], "book": book, "trades": len(log), "limit": cfg["l2_risk_max_positions_count"],
            "closed_fall": closed_fall(log, begin), "log": [(t["entry_date"], t["sector"], t["pnl_pct"], t["days_held"]) for t in log],
            "exits": [(t["entry_date"], t["exit_date"], t["exit_reason"]) for t in log],
            "names": [(t["ticker"], t["entry_price"], t["amount"]) for t in log], "pnl": [t["pnl"] for t in log]}


# ── the chance ────────────────────────────────────────────────────────────────

def _calibration_job(job: tuple[float, int]) -> tuple[float, int, float, float, float]:
    chance, draw = job
    s = _SHARED
    got = one_run(s["pre"], s["closed"], s["cfg"], ARMS["today"], chance, draw, start=WARM)
    b = got["book"].loc[SAME_DAYS[0]:SAME_DAYS[1]]
    entries = sum(SAME_DAYS[0] <= d <= SAME_DAYS[1] for d, *_ in got["log"])
    return chance, draw, float(b["positions"].mean()), float(b["invested"].mean()), entries / len(b)


def chance_for(table: pd.DataFrame, target: float) -> float:
    """The chance at which the mean number of positions is `target`, between the two tried on either side of it."""
    m = table.groupby("chance")["positions"].mean()
    if not m.iloc[0] <= target <= m.iloc[-1]:
        raise ValueError(f"{target} positions lie outside what was tried: {m.round(2).to_dict()}")
    return round(float(np.interp(target, m.to_numpy(), m.index.to_numpy())), 3)


def _prepare(w: str, outdir: Path) -> dict:
    from backend.backtest import coverage
    from backend.backtest.engine_fast import precompute
    from backend.backtest.excluded_sectors_2026_12 import only_open
    coverage.CENSUS_DIR = outdir / "coverage"
    with wh.caches_in(ROWS / "cache" if w in wh.OLD else None), only_open(all_open=True):
        pre = precompute(*wh.RUNS[w])
    pre["regime_timeline"] = pickle.loads((ROWS / f"timeline_{w}.pkl").read_bytes())
    return pre


def files() -> tuple[dict, dict]:
    """(demo's file, live's file); the score's bar is demo's in both, since in production both books read the sectors' own bars."""
    from backend.backtest.config_keys_2026_12 import DEMO_CONFIG
    demo = json.loads(DEMO_CONFIG.read_text())
    live = json.loads((DEMO_CONFIG.parent / "live_config.json").read_text())
    return demo, {**live, "l3_score_threshold_min": demo["l3_score_threshold_min"]}


def calibrate(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    pre = _prepare("IS", outdir)
    _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "cfg": files()[1]}
    rows = list(_map(_calibration_job, [(c, d) for c in CHANCES for d in range(1, CALIBRATION_DRAWS + 1)], workers))
    t = pd.DataFrame(rows, columns=["chance", "draw", "positions", "invested", "entries_a_session"])
    mean = t.groupby("chance")[["positions", "invested", "entries_a_session"]].mean()
    out = {"chance": chance_for(t, LIVE_HELD), "target": LIVE_HELD, "same_days": SAME_DAYS, "tried": json.loads(mean.round(3).to_json(orient="index"))}
    (outdir / "chance.json").write_text(json.dumps(out, indent=1))
    log(json.dumps(out))


# ── the runs ──────────────────────────────────────────────────────────────────

def _run_job(job: tuple[str, str, int, bool]) -> dict:
    name, book, draw, weekly = job
    s = _SHARED
    got = one_run(s["pre"], s["closed"], s["files"][book], ARMS[name] if book == "demo" else ARMS["today"], s["chance"], draw, weekly=weekly)
    b = got.pop("book")
    allowed = [s["pre"]["regime_timeline"]["days"].get(d, {}).get("allocation", {}).get(sec, 0.0) > 0 for d, sec, *_ in got["log"]]
    return {"arm": name, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "highest": float(b["invested"].max()), "at_limit": float((b["positions"] >= got["limit"]).mean()),
            "hold": float(np.mean([h for *_, h in got["log"]])), "log": [[*t, a] for t, a in zip(got["log"], allowed)]}


def jobs() -> list[tuple[str, str, int, bool]]:
    """Demo's arms, live from Saturday, and today's arm with one number a week."""
    return [*((a, "demo", d, False) for a in ARMS for d in DRAWS), *(("live from Saturday", "live", d, False) for d in DRAWS),
            *(("today", "demo", d, True) for d in DRAWS), *(("no lock", "demo", d, True) for d in DRAWS), *(("no regime layer", "demo", d, True) for d in DRAWS)]


def run_all(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    chance = json.loads((outdir / "chance.json").read_text())["chance"]
    demo, live = files()
    for w in wh.RUNS:
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = _prepare(w, outdir)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "chance": chance, "files": {"demo": demo, "live": {**live, "stop_loss_pct": LIVE_STOP_FROM_SATURDAY}}}
        rows = [{**r, "weekly": j[3]} for j, r in _map(_with_job, jobs(), workers)]
        path.write_text(json.dumps(rows))
        log(f"{w}: {len(rows)} runs")


def _with_job(job: tuple) -> tuple[tuple, dict]:
    return job, _run_job(job)


# ── the read ──────────────────────────────────────────────────────────────────

def load(outdir: Path) -> pd.DataFrame:
    rows = [{**r, "window": w} for w in wh.RUNS for r in json.loads((outdir / f"runs_{w}.json").read_text())]
    return pd.DataFrame(rows)


def figures(r: dict, falls: list[float]) -> dict:
    from backend.backtest import profit_metrics as pm
    x = pd.Series(r["returns"])
    out = {"cagr": pm.cagr(x), "fall": pm.max_drawdown(x)}
    for f in falls:
        s = co.at_fall(x, f)
        out[f"cagr at {f:.0%}"], out[f"scale at {f:.0%}"] = s["cagr"], s["scale"]
    return out


def against(d: pd.DataFrame, base: str, falls: list[float]) -> dict:
    """Every arm against `base` by window and draw: the mean over the windows and in how many the arm is ahead."""
    keys = ["cagr", "fall", *(f"cagr at {f:.0%}" for f in falls)]
    b = d[d["arm"] == base].set_index(["window", "draw"])[keys]
    out = {}
    for arm, g in d[d["arm"] != base].groupby("arm"):
        diff = (g.set_index(["window", "draw"])[keys] - b).groupby(level="window").mean().reindex(list(wh.RUNS))
        k = keys[2]
        out[arm] = {**{c: {"mean": float(diff[c].mean()), "windows": {w: float(v) for w, v in diff[c].items()}} for c in keys},
                    "ahead": {c: int((diff[c] > 0).sum()) for c in keys}, "passes": bool((diff[k] > 0).sum() >= co.BRAKE_WINDOWS and diff[k].mean() > 0)}
    return out


def periods(d: pd.DataFrame, a: str, b: str) -> dict:
    """Over every period of a length in the runs, arm `a` less arm `b`: how often it is ahead and the band it lies in."""
    out = {}
    for name, n in PERIODS.items():
        diff = []
        for _, g in d[d["arm"].isin((a, b))].groupby(["window", "draw"]):
            x, y = (np.array(g.loc[g["arm"] == k, "returns"].iloc[0]) for k in (a, b))
            m = min(len(x), len(y))
            for i in range(0, m - n, STEP):
                diff.append(np.prod(1 + x[i:i + n]) - np.prod(1 + y[i:i + n]))
        q = np.array(diff)
        out[name] = {"periods": len(q), "mean": float(q.mean()), "ahead": float((q > 0).mean()), "band": [float(v) for v in np.percentile(q, [5, 95])]}
    return out


def marked(d: pd.DataFrame) -> dict:
    """Inside the book without the layer: the trades it would have let through less those it would have stopped, and how often
    that difference has the test's sign after a year."""
    t = pd.DataFrame([(w, k, *x) for w, k, log in zip(d["window"], d["draw"], d["log"]) for x in log], columns=["window", "draw", "date", "sector", "pnl", "hold", "allowed"])
    diff = float(t.loc[t["allowed"], "pnl"].mean() - t.loc[~t["allowed"], "pnl"].mean())
    signs = []
    for _, g in t.groupby(["window", "draw", t["date"].str[:4]]):
        if g["allowed"].any() and (~g["allowed"]).any():
            signs.append(g.loc[g["allowed"], "pnl"].mean() < g.loc[~g["allowed"], "pnl"].mean())
    return {"trades": len(t), "allowed_share": float(t["allowed"].mean()), "allowed_less_stopped": diff, "right_sign_after_a_year": float(np.mean(signs))}


def read(outdir: Path, falls: list[float]) -> dict:
    d = load(outdir)
    d = pd.concat([d.drop(columns=["days"]), pd.DataFrame([figures(r, falls) for r in d.to_dict("records")])], axis=1)
    out: dict = {"prereg": PREREG, "chance": json.loads((outdir / "chance.json").read_text()), "falls": falls}
    show = ["cagr", "fall", *(f"{k} at {f:.0%}" for f in falls for k in ("cagr", "scale")), "positions", "invested", "highest", "at_limit", "trades", "hold", "closed_fall"]
    for weekly, label in ((False, "arms"), (True, "one number a week")):
        g = d[d["weekly"] == weekly]
        out[label] = {a: {k: float(v) for k, v in x.groupby("window")[show].mean().mean().items()} | {"worst_fall": float(x["fall"].max())} for a, x in g.groupby("arm")}
        out[f"{label}, against today"] = against(g[g["arm"] != "live from Saturday"], "today", falls)
    plain = d[~d["weekly"]]
    out["how much to invest, against the stop"] = against(plain[plain["arm"].isin(("no regime layer", *(a for a, (*_, way) in ARMS.items() if way != "stop")))], "no regime layer", falls)
    demo, live = "no regime layer", "live from Saturday"
    out["demo against live"] = {"yearly": against(plain[plain["arm"].isin((demo, live))], live, falls)[demo], "periods": periods(plain, demo, live)}
    out["marked inside demo"] = marked(plain[plain["arm"] == demo])
    out["closed trades fall past"] = {a: {f"{x:.0%}": float((g["closed_fall"] >= x).mean()) for x in (0.06, 0.10, 0.16, 0.20)} for a, g in plain.groupby("arm")}
    if (outdir / "second_road.json").exists():
        out["second road"] = json.loads((outdir / "second_road.json").read_text())
    return out


# ── the second road ───────────────────────────────────────────────────────────

def simple_book(rows: pd.DataFrame, chance: float, draw: int, places: int) -> dict:
    """The stored trades through a plain book: candidates in score order, `places` places of SECOND_SIZE each, one a name, demo's
    waits. It shares the trades with the engine and nothing else: no caps, no sizes, no engine code."""
    from backend.backtest.excluded_sectors_2026_12 import WAIT_DAYS
    keep = [_draw(t, f"{draw}|{d}") < chance for t, d in zip(rows["ticker"], rows["date"])]
    c = rows[keep].sort_values(["date", "score"], ascending=[True, False])
    out_on: list[str] = []
    free: dict[str, str] = {}
    pnl, n = 0.0, 0
    for day, g in c.groupby("date", sort=True):
        out_on = [d for d in out_on if d > day]
        for r in g.itertuples():
            if len(out_on) >= places:
                break
            if free.get(r.ticker, "") > day:
                continue
            out_on.append(r.exit_base)
            wait = WAIT_DAYS["win" if r.pnl_base > 0 else "loss"]
            free[r.ticker] = (date.fromisoformat(r.exit_base) + timedelta(days=wait)).isoformat()
            pnl, n = pnl + SECOND_SIZE * r.pnl_base, n + 1
    years = rows["date"].nunique() / 252
    return {"a_year": pnl / years, "trades_a_year": n / years}


def second_road(outdir: Path) -> dict:
    from backend.config import EXCLUDED_SECTORS
    chance = json.loads((outdir / "chance.json").read_text())["chance"]
    places = files()[0]["l2_risk_max_positions_count"]
    out: dict = {}
    for w in wh.RUNS:
        d = pd.read_parquet(ROWS / f"rows_{w}.parquet", columns=["date", "ticker", "sector", "score", "trend", "vix", "allocated", "pnl_base", "exit_base", "reason_base"])
        sessions = d["date"].nunique()
        d = d[(d["score"] >= wh.THR) & wh.market_ok(d) & ~d["sector"].isin(EXCLUDED_SECTORS) & (d["reason_base"] != "END") & d["pnl_base"].notna()]
        got = {k: [simple_book(e, chance, n, places) for n in DRAWS] for k, e in (("with the layer", d[d["allocated"].astype(bool)]), ("without it", d))}
        share = d["date"].nunique() / sessions                             # simple_book's years are open sessions; a year holds the closed too
        out[w] = {k: {m: float(np.mean([x[m] for x in v])) * (share if k == "without it" else d.loc[d["allocated"].astype(bool), "date"].nunique() / sessions)
                      for m in ("a_year", "trades_a_year")} for k, v in got.items()}
    out["mean difference a year"] = float(np.mean([out[w]["without it"]["a_year"] - out[w]["with the layer"]["a_year"] for w in wh.RUNS]))
    out["windows ahead"] = int(sum(out[w]["without it"]["a_year"] > out[w]["with the layer"]["a_year"] for w in wh.RUNS))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--fall", type=float, action="append", help="an accepted fall to read at (default: FALLS)")
    for flag in ("calibrate", "run", "second-road", "read"):
        ap.add_argument(f"--{flag}", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.calibrate:
        calibrate(a.outdir, a.workers, log)
    if a.run:
        run_all(a.outdir, a.workers, log)
    if a.second_road:
        (a.outdir / "second_road.json").write_text(json.dumps(second_road(a.outdir), indent=1))
        log("second_road.json written")
    if a.read:
        out = read(a.outdir, a.fall or FALLS)
        out["read_at_commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
        (a.outdir / "real_book.json").write_text(json.dumps(out, indent=1))
        log("real_book.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
