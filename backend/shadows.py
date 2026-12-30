"""What runs beside the trading and decides nothing, in one list (GET /api/ops/shadows, ShadowsPanel.jsx).

Niclas 2026-12-12: "Ska shadow mode få en egen flik bredvid paper? Jag har ingen överblick över vad och hur shadow mode fungerar idag."

A rule in shadow writes down what it would have said and stops nothing until its rows have been read. The list says of each what it would do, since
when, what it has said so far, when it last wrote, what its reading waits for and which day that is. Counted as names and days: a name asked about in
twenty cycles of one day is one.

tests/test_shadows.py holds the list to the code both ways. What the code names a shadow, or says of itself that it only observes, and stands in no line
fails; so does a line whose rule is gone. A day ahead stands on the same line as the vault INDEX row that carries it, and CHECK 103 reads the two
against each other every night (audit/register_dates.py).
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from backend.gate import sentiment_answers

T7_READS = Path(__file__).resolve().parents[1] / "data" / "t7_reads"
DIFFERENCES = Path(__file__).resolve().parents[1] / "data" / "config_book_differences.json"
GATE = {"live": "live_gate_history", "demo": "demo_gate_history"}
NOTHING = "nothing written yet"

# (what it has said, one line a book or a reading; when it last wrote, None before its first row)
Said = tuple[list[str], str | None]


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def _earnings(conn: sqlite3.Connection, since: str) -> Said:
    from backend.demo_config import get_demo_config
    from backend.gate.lock_codes import rule_key
    from backend.live_config import get_live_config
    lines, last = [], None
    for book, cfg in (("live", get_live_config()), ("demo", get_demo_config())):
        rows = conn.execute(f"SELECT ticker, substr(timestamp, 1, 10) AS day, MIN(days_to_earnings) AS ahead, MAX(timestamp) AS at FROM {GATE[book]} WHERE timestamp >= ? "
                            f"AND json_extract(rule_states, '$.{rule_key(2, 'earnings')}') IN ('pass', 'fail') GROUP BY 1, 2", (since,)).fetchall()
        near = [r["ahead"] for r in rows if r["ahead"] is not None]
        stopped = sum(n <= cfg["l2_risk_earnings_days"] for n in near)
        lines.append(f"{book}: {len(rows)} asked about, {stopped} it would have stopped, {len(near) - stopped} it would have marked down")
        last = max(filter(None, [last, *(r["at"] for r in rows)]), default=None)
    return lines, last


def _score_bars(conn: sqlite3.Connection, since: str) -> Said:
    if not _has(conn, "l3_shadow"):
        return [NOTHING], None
    lines, last = [], None
    for book in GATE:
        rows = conn.execute("SELECT DISTINCT ticker, substr(cycle_started_at, 1, 10) AS day, verdict FROM l3_shadow WHERE book = ? AND cycle_started_at >= ?", (book, since)).fetchall()
        if rows:
            let, kept = (sum(r["verdict"] == v for r in rows) for v in ("added", "removed"))
            days = sorted({r["day"] for r in rows})
            lines.append(f"{book}: {let} it would have let in, {kept} it would have kept out, over {len(days)} sessions")
            last = max(filter(None, [last, days[-1]]))
    return lines or [NOTHING], last


def price_checks_pass(checks: dict) -> bool:
    """L5's rule for its two price checks (l5_positioning.evaluate, held to it by a test): neither lacked its data, and one of them passed."""
    two = [checks.get(k) or {} for k in ("relative_strength", "volume_accumulation")]
    return not any(c.get("error") for c in two) and any(c.get("pass") for c in two)


def _price_checks(conn: sqlite3.Connection, since: str) -> Said:
    through, stopped, bought, last = set(), set(), set(), None
    for r in conn.execute("SELECT ticker, substr(timestamp, 1, 10) AS day, timestamp, gate_decision, l5_positioning_checks AS checks FROM demo_gate_history "
                          "WHERE timestamp >= ? AND l5_positioning_pass = 1 AND l5_positioning_checks LIKE '%recorded_only%'", (since,)):
        who, last = (r["ticker"], r["day"]), max(last or "", r["timestamp"])
        through.add(who)
        if not price_checks_pass(json.loads(r["checks"])):
            stopped.add(who)
            if r["gate_decision"] == "TRADE_EXECUTED":
                bought.add(who)
    return [f"demo: {len(through)} let through by the options, {len(stopped)} it would have stopped, {len(bought)} of those bought"] if through else [NOTHING], last


def _flat_cap(conn: sqlite3.Connection, since: str) -> Said:
    asked, stopped, bought, last = set(), set(), set(), None
    for r in conn.execute("SELECT ticker, substr(timestamp, 1, 10) AS day, timestamp, gate_decision, cap_check FROM live_gate_history WHERE timestamp >= ? AND cap_check IS NOT NULL", (since,)):
        who, last, saw = (r["ticker"], r["day"]), max(last or "", r["timestamp"]), json.loads(r["cap_check"])
        asked.add(who)
        if saw["over_flat"] and not saw["over_cap"]:
            stopped.add(who)
            if r["gate_decision"] == "TRADE_EXECUTED":
                bought.add(who)
    return [f"live: {len(asked)} came as far, {len(stopped)} it would have stopped, {len(bought)} of those bought"] if asked else [NOTHING], last


def _news(conn: sqlite3.Connection, since: str) -> Said:
    rows = conn.execute("SELECT ticker, at, about, score FROM news_answers WHERE at >= ? ORDER BY at", (since,)).fetchall() if _has(conn, "news_answers") else []
    if not rows:
        return [NOTHING], None
    told = [r["score"] for r in rows if r["score"] is not None]
    return [(f"{len(rows)} questions on {len({r['ticker'] for r in rows})} names: {sum(s > 0 for s in told)} with good news, {sum(s < 0 for s in told)} with bad, "
             f"{sum(s == 0 for s in told)} with neither, {len(rows) - len(told)} with nothing about the company")], rows[-1]["at"]


def _two_sources(conn: sqlite3.Connection, since: str) -> Said:
    from backend.data import two_sources
    got = two_sources.agree()
    if not got["polls"]:
        return [NOTHING], None
    last = conn.execute("SELECT MAX(at) AS at FROM price_polls WHERE beside IS NOT NULL").fetchone()["at"]
    order = f"demo's first {two_sources.FIRST} the same but for one in {got['same']} of {got['ordered']} polls" if got["ordered"] else "demo's first fourteen not laid beside each other yet"
    return [f"{got['polls']} polls: {got['other_side']} of {got['names']} names on the other side of their bar; {order}"], last


def _refused(conn: sqlite3.Connection, since: str) -> Said:
    kept = sorted(T7_READS.glob("20??-??.json"))
    if not kept:
        return [NOTHING], None
    read = json.loads(kept[-1].read_text(encoding="utf-8"))
    bought, others = read["groups"]["entered"], [g for name, g in read["groups"].items() if name != "entered" and g.get("n")]
    n = sum(g["n"] for g in others)
    return [(f"live: {n} refused names followed to {read['window_end']}, {100 * sum(g['n'] * g['mean'] for g in others) / n:+.1f} % each on average; "
             f"the {bought['n']} bought {100 * bought['mean']:+.1f} %")], read["read_date"]


def _sold_after_ten_days(conn: sqlite3.Connection, since: str) -> Said:
    r = conn.execute("SELECT COUNT(*) AS n, SUM(exit_price IS NOT NULL) AS sold, MAX(timestamp) AS at FROM live_trades WHERE timestamp >= ?", (since,)).fetchone()
    return [f"live: {r['n']} purchases to try it on, {r['sold'] or 0} of them sold"] if r["n"] else [NOTHING], r["at"]


@dataclass(frozen=True)
class Shadow:
    name: str
    would: str                                    # what it would do
    since: str                                    # its first session
    runs_in: str                                  # the file that writes it, or works it out
    goes_by: tuple[str, ...]                      # its names in the code
    said: Callable[[sqlite3.Connection, str], Said]
    waits_for: str
    due: str
    row: str                                      # where that day is carried


SHADOWS = (                                       # in the order they are read
    Shadow("Close to a report", "Buys nothing in the last two days before a company's report, and marks the score down in the fourteen before it", "2026-11-16",
           "backend/gate/l2_risk.py", ("L2_RISK_EARNINGS_SHADOW", "earnings_shadow"), _earnings,
           "Answered 2026-12-25 and again 2026-12-30: it is of no use in any form. It is asked once more with the hold after a report, on the "
           "days no test has read (R257 a: nothing in the market is settled for good)",
           "2027-03-30", 'INDEX "APEX demo holds a trade at least 20 sessions"'),
    Shadow("Sold after ten days", "Sells live's purchases at the tenth session's close, without a target, a stop or a lock", "2026-10-24",
           "backend/backtest/time10_shadow_2026_11.py", ("time10_shadow_2026_11",), _sold_after_ten_days,
           "Nothing is read until the reckoning gives its own control again (since 2026-12-18 it does not)",
           "2027-01-18", 'INDEX "APEX TIME10 shadow exit card: build the runner"'),
    Shadow("Prices from Alpaca", "Reads every price from Alpaca as well as from Yahoo", "2026-12-24",
           "backend/data/two_sources.py", ("price_polls",), _two_sources,
           "Alpaca is asked first if the first fourteen are the same but for one in 95 polls of 100, and one name in 100 at most is on the other side of its bar",
           "2027-01-19", 'INDEX "APEX prices: Alpaca first, Yahoo the reserve"'),
    Shadow("What the locks refused", "Follows every name live refused as if it had been bought", "2026-07-07",
           "backend/backtest/rejected_candidates_2026_10.py", ("t7_reads",), _refused,
           "Read once a month; a lock whose refused names do as well as the bought ones is put to Niclas",
           "each month from the 20th", "data/t7_reads"),
    Shadow("Price checks in demo", "Stops a name that neither beats its sector's fund nor is bought more than sold; in live it still does", "2026-12-28",  # vault raw/notes/2026-12/2026-12-28-apex-the-first-session-of-both-books-new-form-read-on-the-day.md
           "backend/gate/l5_positioning.py", ("recorded_only", "l5_positioning_leading_price"), _price_checks,
           "The reading of demo's new form",
           "2027-03-29", 'INDEX "APEX the promotion of demo"'),
    Shadow("The news alone", "Judges what is written about a company piece by piece, without the analysts", sentiment_answers.FIRST,
           "backend/gate/news_judged.py", ("news_answers",), _news,
           "The reading of the sentiment lock's own questions, laid beside it",
           "2027-03-29", 'INDEX "APEX the sentiment lock read again on its own questions"'),
    Shadow("Score bars from 7 July", "Judges a score by bars reckoned from 2026-07-07 in place of all the history there is", "2026-12-17",
           "backend/l3_shadow.py", ("l3_shadow", "l3_shadow_thresholds", "threshold_shadow", "shadow_fallback", "shadow_present", "shadow"), _score_bars,
           "Set aside with the regime layer: struck or taken up when live follows demo or does not",
           "2027-03-29", 'INDEX "APEX L3 calibration from the 07-07 reset"'),
    Shadow("The flat sector cap", "Stops a purchase that takes a sector over the one cap in live's file; the cap that decides moves with the sector's share", "2026-09-29",
           "backend/gate/gate_runner_live.py", ("over_flat",), _flat_cap,
           "Set aside with the regime layer, as the bars above",
           "2027-03-29", 'INDEX "APEX L1 market-trend rule: kept or removed"'),
)

# Named a shadow in the code and not running.
RESTING = {"alpaca_shadow": "Alpaca's open interest beside Yahoo's: read 2026-12-23, and Alpaca decides since. Runs again only if PCR_OI_SOURCE goes back to yfinance"}


def switched_off() -> list[dict]:
    """The rules demo's file has switched off and live's has not, from the list of the books' differences: the key, since when, why, and the shadow
    that still writes down what it would have said, None where nothing does."""
    listed = {k: s.name for s in SHADOWS for k in s.goes_by}
    rows = json.loads(DIFFERENCES.read_text(encoding="utf-8"))["differences"]
    return [{"key": k, "since": r["since"], "why": r["why"], "shadow": listed.get(k)} for k, r in rows.items() if r["live"] is True and r["demo"] is False]


def overview() -> dict:
    """For the page. A line that cannot be read says so and leaves the others standing."""
    from backend.db import get_db
    conn, rows = get_db(), []
    try:
        for s in SHADOWS:
            row = {k: getattr(s, k) for k in ("name", "would", "since", "runs_in", "waits_for", "due", "row")}
            try:
                lines, last = s.said(conn, s.since)
                rows.append({**row, "said": lines, "last": last[:10] if last else None, "error": None})
            except Exception as e:  # noqa: BLE001 — shown on its line, never a card that is empty
                rows.append({**row, "said": [], "last": None, "error": f"{type(e).__name__}: {e}"[:200]})
    finally:
        conn.close()
    return {"as_of": datetime.now(UTC).isoformat(), "shadows": rows, "off": switched_off(), "resting": RESTING}
