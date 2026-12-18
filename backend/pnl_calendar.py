"""Realised P&L per New York exit date, per book: the dashboard's P&L calendar (INDEX "APEX dashboard: equity curve gets
axis lines and numbers", re-scoped 2026-11-28 with the calendar row merged into it; built 2026-12-18).

Realised only: a closed row's stored pnl on the New York date of its exited_at, never broker equity (no Alpaca equity
toggle). Live reads the canonical sample (db.live_sample_rows), so the calendar and the dashboard's live stats count the
same rows. A closed row without exited_at or pnl cannot be placed on a day; it is counted in `unplaced` and shown,
never dropped silently. Display only, no trading path.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def _ny_date(iso: str) -> str | None:
    try:
        ts = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if ts.tzinfo is None:            # stored naive: the writers stamp UTC
        ts = ts.replace(tzinfo=ZoneInfo("UTC"))
    return ts.astimezone(NY).date().isoformat()


def daily_realised(rows: list[dict]) -> dict:
    """{"days": [{"date", "pnl", "n", "wins"}...] ascending, "unplaced": n} over closed rows (outcome not OPEN)."""
    days: dict[str, dict] = defaultdict(lambda: {"pnl": 0.0, "n": 0, "wins": 0})
    unplaced = 0
    for r in rows:
        if (r.get("outcome") or "OPEN").upper() == "OPEN":
            continue
        d = _ny_date(r["exited_at"]) if r.get("exited_at") else None
        if d is None or r.get("pnl") is None:
            unplaced += 1
            continue
        cell = days[d]
        cell["pnl"] += float(r["pnl"])
        cell["n"] += 1
        cell["wins"] += float(r["pnl"]) > 0
    return {"days": [{"date": d, "pnl": round(c["pnl"], 2), "n": c["n"], "wins": c["wins"]}
                     for d, c in sorted(days.items())],
            "unplaced": unplaced}


def book_calendar(book: str) -> dict:
    from backend import db
    if book == "live":
        rows, source = db.live_sample_rows(), "live_sample_rows (canonical live sample)"
    elif book == "demo":
        rows, source = db.get_all_trades(), "trades (demo book)"
    else:
        raise ValueError(f"unknown book {book!r}")
    return {"book": book, "source": source, "date_basis": "exited_at, America/New_York", **daily_realised(rows)}
