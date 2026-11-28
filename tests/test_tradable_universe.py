"""One tradable universe: the poll, the candidate query, the recovering filter and CHECK 87's count read one definition.

Vault: raw/notes/2026-11/2026-11-28-apex-one-tradable-universe-build-scope.md; the 11-28 order's item 6 (Niclas
2026-11-20: "en enda definition som både pollen, kandidatfrågan och CHECK 87 läser, så att en exkluderad ticker aldrig
blir kandidat alls"). Before it, get_sectors() held the four excluded sectors (20 of 103 tickers) and six readers
filtered them inline, but the candidate query did not: an excluded ticker's old signal was refused as stale and
counted in gate_cycles.stale_excluded under the wrong cause, and a fresh one would have been a candidate.
"""
import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.config import EXCLUDED_SECTORS
from backend.db import get_db, get_l3_score_candidates, init_db
from backend.gate.cycle import GateCycle, record_stale
from backend.gate.freshness import BEFORE_OPEN, NOT_IN_UNIVERSE
from backend.ticker_config import get_sectors, tradable_sectors, tradable_tickers

init_db()
ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2031, 3, 7, 15, 0, tzinfo=timezone.utc)            # a Friday NYSE session, after the 14:30 UTC open
EXCLUDED = sorted(EXCLUDED_SECTORS)[0]
# Functions that read get_sectors() and EXCLUDED_SECTORS together for their own reasons (observed, the build note).
OBSERVED = {("backend/weekly_report.py", "_threshold_status")}


def _signal(ticker: str, sector: str, ts: str, bar: str) -> None:
    conn = get_db()
    try:
        conn.execute("INSERT INTO signals (timestamp, ticker, sector, price, signal_score, bar_date) "
                     "VALUES (?, ?, ?, 100.0, 0.95, ?)", (ts, ticker, sector, bar))
        conn.commit()
    finally:
        conn.close()


def test_the_definition_is_get_sectors_minus_the_excluded():
    every, tradable = get_sectors(), tradable_sectors()
    assert set(tradable) == set(every) - set(EXCLUDED_SECTORS) and set(tradable) < set(every)
    assert not tradable_tickers() & {t for s in EXCLUDED_SECTORS if s in every for t in every[s]["tickers"]}


def test_an_excluded_ticker_is_never_a_candidate_and_not_counted_as_stale(monkeypatch):
    monkeypatch.setattr("backend.ticker_config.get_sectors", lambda: {
        "Technology": {"etf": "XLK", "tickers": ["TUA", "TUB"]}, EXCLUDED: {"etf": "XLX", "tickers": ["TUX"]}})
    _signal("TUA", "Technology", "2031-03-07T14:45:00+00:00", "2031-03-07")        # fresh, tradable
    _signal("TUB", "Technology", "2031-03-07T13:20:00+00:00", "2031-03-06")        # stale (before the open), tradable
    _signal("TUX", EXCLUDED, "2031-03-07T14:45:00+00:00", "2031-03-07")            # fresh, excluded sector
    stale: list[dict] = []
    got = {c["ticker"] for c in get_l3_score_candidates(threshold=0.5, stale_out=stale, now=NOW)}
    assert "TUA" in got and "TUX" not in got and "TUB" not in got
    reasons = {s["ticker"]: s["reason"] for s in stale}
    assert reasons["TUX"] == NOT_IN_UNIVERSE and reasons["TUB"] == BEFORE_OPEN     # the right label for each
    cycle = GateCycle.unrecorded()
    record_stale(cycle, [s for s in stale if s["ticker"] in ("TUB", "TUX")], "live")
    assert cycle.stale_excluded == 1                                               # TUB counted, TUX not


def _inline_tradable_sets(src: str, name: str) -> list[tuple[str, str]]:
    """Functions that read get_sectors and EXCLUDED_SECTORS together: a second definition of the tradable set."""
    out = []
    for f in ast.walk(ast.parse(src)):
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names = {n.id for n in ast.walk(f) if isinstance(n, ast.Name)} | \
                    {n.attr for n in ast.walk(f) if isinstance(n, ast.Attribute)}
            if {"get_sectors", "EXCLUDED_SECTORS"} <= names:
                out.append((name, f.name))
    return out


def test_no_reader_rebuilds_the_tradable_set_inline():
    found = []
    for f in sorted((ROOT / "backend").rglob("*.py")):
        rel = str(f.relative_to(ROOT))
        if rel.startswith("backend/backtest/") or rel == "backend/ticker_config.py":
            continue
        found += [x for x in _inline_tradable_sets(f.read_text(), rel) if x not in OBSERVED]
    assert found == [], f"read backend.ticker_config.tradable_sectors()/tradable_tickers(): {found}"
    planted = ("def poll():\n    for s, cfg in get_sectors().items():\n        if s in EXCLUDED_SECTORS:\n"
               "            continue\n")
    assert _inline_tradable_sets(planted, "x.py") == [("x.py", "poll")]                 # control
    assert _inline_tradable_sets("def poll():\n    return tradable_sectors()\n", "x.py") == []
