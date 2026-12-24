"""When a company whose shares a book holds has reported (R241 a, Niclas 2026-12-24: "241: a"; "ja lägg till detta").

A demo trade that stood open at its company's report is held at least report_hold_days sessions after the session that answers it
(wallet.check_exits), so the exits must know each morning whether a name has reported since the evening before. The SEC tells: every company
that files there sends an 8-K with item 2.02 when it gives its results, free, a question a name (data.sec.gov, a generic client string; 0.12
to 0.24 seconds each, measured 2026-12-24). A company from another country sends another form; its days are Yahoo's.

The rule for which session answers a report is the test's own (backend/backtest/around_reports_2026_12.py reads it from here).
data/company_numbers.json holds each name's number at the SEC, written by scripts/company_numbers.py, never by hand.
"""
from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
from loguru import logger

NUMBERS = Path(__file__).resolve().parents[2] / "data" / "company_numbers.json"
WHO = {"User-Agent": "apex-research-probe/1.0"}   # generic; data.sec.gov answers it (measured 2026-11-23)
FILINGS = "https://data.sec.gov/submissions/{}"
CLOSES = 960                                 # minutes into the day in New York: four in the afternoon
APART = 7                                    # days: a second filing this soon belongs to the first
BACK_DAYS = 60                               # how far back a name is asked about: longer than any trade is held


# ── what a filing is, and which session answers it ────────────────────────────

def results(page: dict) -> list[str]:
    """When each 8-K with item 2.02 was received, from one page of a company's filings."""
    return [t for form, items, t in zip(page["form"], page["items"], page["acceptanceDateTime"]) if form == "8-K" and "2.02" in (items or "").split(",")]


def reaction(received: str, days: list[str]) -> str | None:
    """The first session that could answer a filing: that day's before the close, the next one's after it."""
    t = pd.Timestamp(received).tz_convert("America/New_York")
    day, late = t.date().isoformat(), t.hour * 60 + t.minute >= CLOSES
    k = bisect_right(days, day) if late else bisect_left(days, day)
    return days[k] if k < len(days) else None


def apart(found: list[str]) -> list[str]:
    """The reaction days, a second one within APART days of the first left out."""
    out: list[str] = []
    for d in sorted(set(found)):
        if not out or (pd.Timestamp(d) - pd.Timestamp(out[-1])).days > APART:
            out.append(d)
    return out


def _sessions(around: date) -> list[str]:
    from backend.market_calendar import _nyse_year
    return [d.isoformat() for y in (around.year - 1, around.year, around.year + 1) for d in _nyse_year(y)]


# ── asking ────────────────────────────────────────────────────────────────────

def numbers() -> dict[str, int]:
    return {t: int(n) for t, n in json.loads(NUMBERS.read_text(encoding="utf-8"))["numbers"].items()}


def _of_the_sec(number: int) -> list[str]:
    import requests
    r = requests.get(FILINGS.format(f"CIK{number:010d}.json"), headers=WHO, timeout=(5, 30))
    r.raise_for_status()
    return results(r.json()["filings"]["recent"])


def _of_yahoo(ticker: str) -> list[str]:
    import yfinance as yf
    d = yf.Ticker(ticker).get_earnings_dates(limit=12)
    if d is None or not len(d):
        raise ValueError("Yahoo gave no days")
    return [t.tz_convert("UTC").isoformat() for t in d.index]


def told(ticker: str, now: datetime | None = None, sec=_of_the_sec, yahoo=_of_yahoo) -> list[tuple[str, str, str]]:
    """[(received, the session that answers it, source)] of a name's reports in the last BACK_DAYS days, none that lies ahead."""
    now = now or datetime.now(UTC)
    number = numbers().get(ticker)
    source, found = ("sec", sec(number)) if number else ("yahoo", yahoo(ticker))
    days, first, out = _sessions(now.date()), now - timedelta(days=BACK_DAYS), []
    for t in sorted(set(found)):
        at = pd.Timestamp(t).to_pydatetime()
        if first <= at <= now and (day := reaction(t, days)):
            out.append((at.astimezone(UTC).isoformat(), day, source))
    return out


def ask(tickers: list[str], now: datetime | None = None, of=told) -> dict:
    """Every name asked about, what is new stored, and each asking stamped with its fault if it had one: a name nobody could ask about is
    said aloud, and CHECK 115 finds it."""
    from backend.db import insert_company_report, stamp_report_ask
    new, failed = [], {}
    for t in sorted(set(tickers)):
        try:
            for received, day, source in of(t, now):
                if insert_company_report(t, received, day, source):
                    new.append((t, day))
            stamp_report_ask(t)
        except Exception as e:  # noqa: BLE001 — one name's fault is that name's, and is stored and logged
            failed[t] = f"{type(e).__name__}: {e}"[:200]
            stamp_report_ask(t, failed[t])
            logger.warning(f"Company reports [{t}]: could not be asked — {failed[t]}")
    logger.info(f"Company reports: {len(set(tickers))} name(s) asked, {len(new)} new {new or ''}, {len(failed)} could not be asked")
    return {"asked": len(set(tickers)), "new": new, "failed": failed}
