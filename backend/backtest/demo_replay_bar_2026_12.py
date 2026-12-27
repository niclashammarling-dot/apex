"""The bar demo's closed trades are read against, one by one (R223 a), set on demo's own trades from 2026-07-07 before the first of the twenty.

    venv/bin/python -m backend.backtest.demo_replay_bar_2026_12 OUTDIR        # OUTDIR/<trade>.json: the five-minute bars, fetched once; bar.json

Pre-registered before the first replay: vault raw/notes/2026-12/2026-12-27-apex-each-demo-trade-walked-once-more-by-the-tests-exits.md. What it
finds stands in backend/demo_watch.py (APART, MAY_BE_APART). A build with one setting wrong is made by demo's own way of selling, the close of
each five-minute bar with nothing resting; the settings the 87 trades ran under had the stop at 7 %, and 30 sessions until 2026-12-11.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from backend import demo_watch
from backend.backtest import archive, unread
from backend.backtest.path_exits import replay
from backend.market_calendar import session_after

FIRST, LAST = "2026-07-07", "2026-12-24"                                                # bought from; prices to
SHORTER = "2026-12-11T12:36:28"                                                         # when 30 sessions became 25
RAN = {"tp": 0.06, "sl": 0.07, "trigger": 0.04, "trail": 0.01}
WRONG = {"stop at 8": {"sl": 0.08}, "target 5": {"tp": 0.05}, "lock from 3": {"trigger": 0.03}, "trail 2": {"trail": 0.02}, "no lock": {"trigger": 0.0}, "ten sessions": {"hold": 10}}
NY = ZoneInfo("America/New_York")
WHY = "the bar demo's closed trades are read against, one by one, before live may follow (R223 a)"
DRAWS, SEED = 10_000, 20261227


def trades(conn: sqlite3.Connection) -> list[dict]:
    """Demo's trades bought from FIRST and sold by target, stop, lock or time by LAST."""
    return [t for t in demo_watch.closed_trades(conn, FIRST) if t["exit_reason"] in ("TP", "SL", "TSL", "TIME") and t["exited_at"][:10] <= LAST]


def path_of(t: dict, folder: Path, fetch: Callable = demo_watch.five_minutes) -> list[tuple]:
    """The trade's bars from the first whole one after the purchase, for as long as the test may have held it."""
    file, bought = folder / f"{t['id']}.json", datetime.fromisoformat(t["timestamp"]).astimezone(NY)
    if not file.exists():
        end = min(session_after(bought.date(), 30).isoformat(), LAST)
        unread.refuse(end, f"{t['ticker']}'s five-minute bars")
        file.write_text(json.dumps(fetch(t["ticker"], bought, datetime.fromisoformat(f"{end}T16:05:00").replace(tzinfo=NY))), encoding="utf-8")
    return [tuple(b) for b in json.loads(file.read_text(encoding="utf-8")) if b[0] > bought.strftime("%Y-%m-%d %H:%M")]


def last_day(t: dict, hold: int | None = None) -> str:
    return session_after(datetime.fromisoformat(t["timestamp"]).astimezone(NY).date(), hold or (30 if t["exited_at"] < SHORTER else 25)).isoformat()


def the_test(t: dict, bars: list[tuple]) -> dict:
    """The test's own exits, with the settings demo ran under."""
    held = [b for b in bars if b[0][:10] <= last_day(t)]
    sold = replay(held, t["price"], [RAN["trigger"], RAN["trail"]], RAN["tp"], RAN["sl"])
    if sold:
        return {"reason": sold["reason"], "result": sold["pnl"]}
    return {"reason": "TIME" if held and held[-1][0][:10] == last_day(t) else "OPEN", "result": held[-1][4] / t["price"] - 1 if held else 0.0}


def a_poll(t: dict, bars: list[tuple], wrong: dict | None = None) -> dict:
    """Demo's own way of selling: the close of each bar is asked about, on time at the first question of the last session."""
    c = {**RAN, **(wrong or {})}
    last, entry, peak = last_day(t, c.get("hold")), t["price"], t["price"]
    for b in bars:
        now, peak = b[4], max(peak, b[4])
        gain = now / entry - 1
        reason = ("TP" if gain >= c["tp"] else "SL" if gain <= -c["sl"] else
                  "TSL" if c["trigger"] and peak / entry - 1 >= c["trigger"] and 1 - now / peak >= c["trail"] else
                  "TIME" if b[0][:10] >= last else None)
        if reason:
            return {"reason": reason, "result": gain}
    return {"reason": "OPEN", "result": bars[-1][4] / entry - 1 if bars else 0.0}


def the_bar(booked: list[dict], test: list[dict], rng: np.random.Generator) -> dict:
    """APART and MAY_BE_APART by the rule written down beforehand, and the draws of twenty they were set on."""
    gap = np.array([abs(b["result"] - t["result"]) for b, t in zip(booked, test)])
    same = np.array([b["reason"] == t["reason"] for b, t in zip(booked, test)])
    apart = float(np.ceil(np.quantile(gap[same], 0.9) * 400) / 400)
    draws = np.array([rng.choice(len(booked), demo_watch.TWENTY, replace=False) for _ in range(DRAWS)])
    off = ~same | (gap > apart)
    return {"apart": apart, "may_be_apart": int(np.quantile(off[draws].sum(1), 0.9, method="higher")), "same reason": int(same.sum()), "agree": int((~off).sum()), "draws": draws}


def over(sold: list[dict], test: list[dict], bar: dict) -> tuple[int, float]:
    """(trades that agree, share of the draws of twenty over the bar)."""
    off = np.array([s["reason"] != t["reason"] or abs(s["result"] - t["result"]) > bar["apart"] for s, t in zip(sold, test)])
    return int((~off).sum()), float((off[bar["draws"]].sum(1) > bar["may_be_apart"]).mean())


def main(argv: list[str]) -> int:
    folder = Path(argv[0])
    folder.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{demo_watch.ROOT / 'data/apex.db'}?mode=ro", uri=True)
    try:
        sold = trades(conn)
    finally:
        conn.close()
    paths = [path_of(t, folder) for t in sold]
    booked = [{"reason": t["exit_reason"], "result": t["price_exit"] / t["price"] - 1} for t in sold]
    test = [the_test(t, p) for t, p in zip(sold, paths)]
    bar = the_bar(booked, test, np.random.default_rng(SEED))
    found = {"awake": over([a_poll(t, p) for t, p in zip(sold, paths)], test, bar), **{name: over([a_poll(t, p, wrong) for t, p in zip(sold, paths)], test, bar) for name, wrong in WRONG.items()}}
    archive.write(folder / "bar.json", {"trades": len(sold), **{k: v for k, v in bar.items() if k != "draws"}, "builds": {k: {"agree": n, "caught": share} for k, (n, share) in found.items()}}, why=WHY)
    print(f"{len(sold)} trades: same reason {bar['same reason']}, agree {bar['agree']}; apart beyond {100 * bar['apart']:.2f} points, at most {bar['may_be_apart']} of {demo_watch.TWENTY}")
    for name, (n, share) in found.items():
        print(f"  {name:13s} {n:2d} agree, caught in {100 * share:.0f} of 100 draws")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
