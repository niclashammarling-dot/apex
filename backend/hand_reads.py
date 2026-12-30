"""Niclas's own reads of the market: each is written down with its date before anybody knows how it went, and scored like any other test.

Demo runs on the tests' results since 2026-12-28, and his own eye keeps a place beside them (vault raw/notes/2026-12/2026-12-22-apex-demo-runs-
on-the-tests-results-scope.md, item 6; Niclas 2026-12-22: "istället för att jag försöker läsa av marknaden"). A read said in passing is
remembered when it was right. Written down, it has two figures to be held against: how often the same thing went that way over as many
sessions since 2016, and by how much. The first read that counts is the next one he makes.

    venv/bin/python -m backend.hand_reads add "<his words>" --what XLE [--against SPY] --way up --sessions 10     # data/hand_reads.json, then commit it
    venv/bin/python -m backend.hand_reads                                                                       # how they stand; nothing is written

A read counts from the first close after it was made to the close `sessions` sessions later. The night's audit says how they stand (CHECK 121).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from datetime import time as clock
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backend.market_calendar import _nyse_year, session_after

KEPT = Path(__file__).resolve().parents[1] / "data" / "hand_reads.json"
NY, HERE = ZoneInfo("America/New_York"), ZoneInfo("Europe/Stockholm")
CLOSE = clock(16, 0)                                # New York
SINCE = date(2016, 1, 4)                            # Alpaca's first session: what a thing usually does is counted from it


def closes(symbols: Iterable[str], start: date = SINCE) -> pd.DataFrame:
    """Finished sessions' closes, a column a symbol, by date."""
    from backend.data import daily_bars
    got = daily_bars.bars(sorted(set(symbols)), start)
    now = datetime.now(NY)
    out = pd.DataFrame({s: pd.Series(df["Close"].to_numpy(), index=daily_bars.days(df)) for s, df in got.items()}).sort_index()
    return out[[d < now.date() or now.time() > CLOSE for d in out.index]]


def first_close(at: datetime) -> date:
    """The session whose close is the first after `at`."""
    ny = at.astimezone(NY)
    day = ny.date() if ny.time() < CLOSE else ny.date() + timedelta(days=1)
    while day not in _nyse_year(day.year):
        day += timedelta(days=1)
    return day


def moves(prices: pd.DataFrame, what: str, against: str | None, sessions: int) -> pd.Series:
    """What the thing earned from each close to the close `sessions` later, less the other thing's where it is held against one."""
    m = prices / prices.shift(sessions) - 1
    return (m[what] - m[against] if against else m[what]).shift(-sessions).dropna()


def written(said: str, what: str, against: str | None, way: str, sessions: int, reads: list[dict], at: datetime | None = None, get: Callable = closes) -> dict:
    """The read as it is kept, with what the thing usually did until then. A symbol without a price is refused: it could never be scored."""
    at = at or datetime.now(HERE)
    prices = get([s for s in (what, against) if s])
    if missing := [s for s in (what, against) if s and s not in prices]:
        raise ValueError(f"no price of {', '.join(missing)}: the read could not be scored")
    start = first_close(at)
    before = moves(prices[prices.index < start], what, against, sessions)
    right = before > 0 if way == "up" else before < 0
    return {"id": f"H{len(reads) + 1}", "at": at.isoformat(timespec="minutes"), "said": said, "what": what, "against": against, "way": way, "sessions": sessions,
            "from": start.isoformat(), "to": session_after(start, sessions).isoformat(), "right by chance": round(float(right.mean()), 3), "usual move": round(float(before.mean()), 4)}


def odds(right: int, chances: list[float]) -> float:
    """Odds of 100 that the reads are worth more than a lot: how often as many reads, each right as often as the thing goes that way by itself,
    give fewer right, a tie counted half."""
    p = np.array([1.0])
    for c in chances:
        p = np.convolve(p, [1 - c, c])
    return 100 * float(p[:right].sum() + p[right] / 2)


def standing(reads: list[dict], get: Callable = closes, today: date | None = None) -> dict:
    """The reads that are due, each with how it went, and what they come to together."""
    today = today or datetime.now(NY).date()
    due, unread = [], []
    for r in (x for x in reads if x["to"] < today.isoformat()):
        prices = get([s for s in (r["what"], r["against"]) if s], date.fromisoformat(r["from"]))
        try:
            m = float(moves(prices, r["what"], r["against"], r["sessions"]).loc[date.fromisoformat(r["from"])])
        except KeyError:
            unread.append(r["id"])
            continue
        due.append({**r, "move": m, "right": m > 0 if r["way"] == "up" else m < 0})
    out = {"written": len(reads), "due": due, "unread": unread}
    if due:
        sign = {"up": 1, "down": -1}
        out |= {"right": sum(r["right"] for r in due), "by chance": sum(r["right by chance"] for r in due), "odds of 100": odds(sum(r["right"] for r in due), [r["right by chance"] for r in due]),
                "a read, beyond the usual": float(np.mean([sign[r["way"]] * (r["move"] - r["usual move"]) for r in due]))}
    return out


def told(s: dict) -> str:
    if not s["due"]:
        return f"{s['written']} written down, none due yet"
    return (f"{s['right']} of {len(s['due'])} were right, {s['by chance']:.1f} by what the things do by themselves: {s['odds of 100']:.0f} of 100 that they are worth more than a lot, "
            f"{100 * s['a read, beyond the usual']:+.1f} % a read beyond the usual; {s['written'] - len(s['due'])} not due")


def kept(path: Path = KEPT) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["reads"]


def main(argv: list[str] | None = None, path: Path = KEPT) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add = ap.add_subparsers(dest="do").add_parser("add", help="write a read down")
    add.add_argument("said", help="his words")
    add.add_argument("--what", required=True, help="a symbol: a share, a sector's fund or SPY")
    add.add_argument("--against", help="a symbol it is held against")
    add.add_argument("--way", required=True, choices=("up", "down"))
    add.add_argument("--sessions", type=int, required=True)
    a = ap.parse_args(argv)
    whole = json.loads(path.read_text(encoding="utf-8"))
    if a.do == "add":
        r = written(a.said, a.what, a.against, a.way, a.sessions, whole["reads"])
        path.write_text(json.dumps({**whole, "reads": [*whole["reads"], r]}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{r['id']}: {r['what']}{' against ' + r['against'] if r['against'] else ''} {r['way']} from the close of {r['from']} to {r['to']}; by itself {100 * r['right by chance']:.0f} times of 100. Commit {path.name}")
        return 0
    s = standing(whole["reads"])
    for r in s["due"]:
        print(f"  {r['id']} {r['at'][:10]} {r['what']} {r['way']}, {r['sessions']} sessions: {100 * r['move']:+.1f} %, {'right' if r['right'] else 'wrong'}: {r['said']}")
    print(told(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
