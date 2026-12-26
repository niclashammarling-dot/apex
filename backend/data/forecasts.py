"""The analysts' forecasts of every company a book may buy, kept once a week.

Yahoo says what a forecast is and what it was 7, 30, 60 and 90 days ago, and no further back. So what Niclas asked for on 2026-12-24 ("ändrade
vinstprognoser") could only be read as changed target prices (SIGNAL_REGISTER S53). Kept once a week the forecasts themselves can be held against
what the shares then did (S56). No book reads them, and nothing is asked here during a session.

    venv/bin/python -m backend.data.forecasts             # what is kept
    venv/bin/python -m backend.data.forecasts --if-due    # scripts/audit_publish.sh, every noon: on Saturday, or the first noon after it
    venv/bin/python -m backend.data.forecasts --fetch     # now, whatever is kept

One file a week, data/forecasts/<day>.parquet, a row for each name and period (0q and +1q the quarter under way and the next, 0y and +1y the years),
and a copy beside the database's in the folder Google Drive syncs. Not in git: the figures are Yahoo's and the repository is public. CHECK 118 says
when a week is missing. exit 0, or 1 when fewer than ENOUGH of the names came: nothing is then written, and the next noon asks again.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from loguru import logger

FOLDER = Path(__file__).resolve().parents[2] / "data" / "forecasts"
# column: where it stands in one period of Yahoo's answer. The mean, the least and the most the analysts expect, what the same period gave a year
# before, how many they are; the mean 7 to 90 days ago; how many have raised and lowered theirs.
# Kept as Yahoo gives them. A 0 in eps_7 to eps_90 is as a rule "there was none then" (ERIE and WELL the first week, 3 rows of 2,013) and no forecast
# of nothing earned, so a reader lets such a row go.
FIELDS = {"eps": ("earningsEstimate", "avg"), "eps_low": ("earningsEstimate", "low"), "eps_high": ("earningsEstimate", "high"), "eps_year_ago": ("earningsEstimate", "yearAgoEps"),
          "eps_analysts": ("earningsEstimate", "numberOfAnalysts"), "eps_7": ("epsTrend", "7daysAgo"), "eps_30": ("epsTrend", "30daysAgo"), "eps_60": ("epsTrend", "60daysAgo"),
          "eps_90": ("epsTrend", "90daysAgo"), "up_7": ("epsRevisions", "upLast7days"), "up_30": ("epsRevisions", "upLast30days"), "down_7": ("epsRevisions", "downLast7Days"),
          "down_30": ("epsRevisions", "downLast30days"), "revenue": ("revenueEstimate", "avg"), "revenue_low": ("revenueEstimate", "low"), "revenue_high": ("revenueEstimate", "high"),
          "revenue_year_ago": ("revenueEstimate", "yearAgoRevenue"), "revenue_analysts": ("revenueEstimate", "numberOfAnalysts")}
ENOUGH = 0.95            # of the names, or nothing is written
PAUSE = 0.2              # seconds between two names
REFUSED = 10             # failures in a row: Yahoo has stopped answering, and the rest wait for the second round
REST = 120               # seconds before it
NOBODY = "no forecast"
SATURDAY = 5


def names() -> list[str]:
    """Our own list and the index's other members: everything a book may come to buy."""
    from backend.ticker_config import get_sectors, index_names
    return sorted({t for c in get_sectors().values() for t in c["tickers"]} | {t for some in index_names().values() for t in some})


def _asked(ticker: str) -> list[dict]:
    """Yahoo's four periods of one name, whole. One question: the library keeps the answer beside the table it makes of it."""
    import yfinance as yf
    asked = yf.Ticker(ticker)
    _ = asked.eps_trend
    return asked._analysis._earnings_trend or []


def rows_of(ticker: str, periods: list[dict]) -> list[dict]:
    def value(p: dict, block: str, key: str):
        v = (p.get(block) or {}).get(key)
        v = v.get("raw") if isinstance(v, dict) else v
        return float(v) if v is not None else None
    out = [{"ticker": ticker, "period": p["period"], "ends": p.get("endDate"), "currency": (p.get("earningsEstimate") or {}).get("earningsCurrency"),
            **{c: value(p, *where) for c, where in FIELDS.items()}} for p in periods]
    return [r for r in out if r["eps"] is not None]


def fetch(tickers: list[str], ask: Callable[[str], list[dict]] = _asked, sleep: Callable[[float], None] = time.sleep) -> tuple[list[dict], dict[str, str]]:
    """The rows, and the names that gave none with their cause. A question that failed is asked once more after a rest; that nobody has a forecast of a
    company is an answer."""
    rows, lacking = [], dict.fromkeys(tickers, "not asked")
    for wait in (0, REST):
        again = [t for t, why in lacking.items() if why != NOBODY]
        if not again:
            break
        sleep(wait)
        in_a_row = 0
        for t in again:
            if in_a_row >= REFUSED:
                break
            try:
                got = rows_of(t, ask(t))
                lacking[t], in_a_row = NOBODY, 0
            except Exception as e:  # noqa: BLE001 — any failure is a name without a forecast and its cause
                got, lacking[t], in_a_row = [], f"{type(e).__name__}: {e}"[:120], in_a_row + 1
            if got:
                rows += got
                del lacking[t]
            sleep(PAUSE)
    return rows, lacking


def _off_host(file: Path) -> bool:
    """The copy in the synced folder; False where there is none to copy to. Made ready outside it, so that Drive never sees half a file."""
    from backend.db_backup import offhost_dir
    root = offhost_dir()
    if root is None or not root.is_dir():
        return False
    ready = root.parent / f".{root.name}-partial"
    ready.mkdir(exist_ok=True)
    (root / FOLDER.name).mkdir(exist_ok=True)
    shutil.copyfile(file, ready / file.name)
    os.replace(ready / file.name, root / FOLDER.name / file.name)
    return True


def keep(rows: list[dict], day: date, at: datetime) -> Path:
    FOLDER.mkdir(parents=True, exist_ok=True)
    file = FOLDER / f"{day.isoformat()}.parquet"
    table = pd.DataFrame(rows)
    table.insert(0, "at", at.isoformat())
    table.to_parquet(file.with_suffix(".partial"), index=False)
    os.replace(file.with_suffix(".partial"), file)
    return file


def kept(folder: Path | None = None) -> list[date]:
    """The days there is a file for, oldest first."""
    return sorted(date.fromisoformat(f.stem) for f in (folder or FOLDER).glob("20??-??-??.parquet"))


def last_saturday(today: date) -> date:
    return today - timedelta(days=(today.weekday() - SATURDAY) % 7)


def due(today: date) -> bool:
    days = kept()
    return not days or days[-1] < last_saturday(today)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--if-due", action="store_true", help="fetch when there is no file since the last Saturday")
    ap.add_argument("--fetch", action="store_true", help="fetch now")
    a = ap.parse_args(argv)
    now = datetime.now(ZoneInfo("Europe/Stockholm"))
    if not a.fetch and not (a.if_due and due(now.date())):
        days = kept()
        print(f"forecasts: {'not due, ' if a.if_due else ''}{len(days)} weeks kept" + (f", the newest {days[-1]}" if days else ""))
        return 0
    wanted = names()
    rows, lacking = fetch(wanted)
    came = len(wanted) - len(lacking)
    causes = ", ".join(f"{n} {c}" for c, n in Counter(lacking.values()).most_common(4))
    if came < ENOUGH * len(wanted):
        logger.error(f"forecasts: {came} of {len(wanted)} names came, under {ENOUGH:.0%}: nothing written ({causes})")
        return 1
    file = keep(rows, now.date(), now)
    print(f"forecasts: {came} of {len(wanted)} names, {len(rows)} rows, {file.name}, {'copied' if _off_host(file) else 'NOT copied'} off the computer"
          + (f"; without: {', '.join(sorted(lacking)[:12])} ({causes})" if lacking else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
