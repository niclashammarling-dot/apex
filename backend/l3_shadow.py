"""
L3 shadow: the score thresholds calibrated from the 07-07 reset, recorded beside the live ones (R088 a; built 2026-12-16,
riktning Niclas: "Bygg a").

R088 a (2026-11-17, Niclas: "vi behöver räkna från 07-07 reset som med allt annat nu"): L3's per-sector thresholds are
calibrated over all of ticker_history; a shadow week records where thresholds from `live_account_since` would decide
differently, read the next weekday, and the switch is its own ruling with the entries it would remove or add.

Recorded at the candidate filter, not on gate rows: get_l3_score_candidates drops a ticker under the current threshold
before the chain, so a row-level field would see only entries the shadow removes, never those it adds; and `signals`
keeps 10 rows per ticker, so the comparison cannot be rebuilt later. Each cycle writes the fresh tickers on which the
two thresholds disagree to `l3_shadow` (verdict `added`: the shadow alone admits it; `removed`: the current alone).
A sector under min_rows in the shadow window takes the book's fallback (cfg l3_score_threshold_min), marked on the row.

Never on the money path: a failure is logged and the cycle runs on the live thresholds as before.
"""
from __future__ import annotations

from datetime import datetime, timezone

from loguru import logger

_DDL_THRESHOLDS = """
    CREATE TABLE IF NOT EXISTS l3_shadow_thresholds (
        week        TEXT NOT NULL,
        sector      TEXT NOT NULL,
        threshold   REAL NOT NULL,
        since       TEXT NOT NULL,
        computed_at TEXT NOT NULL,
        PRIMARY KEY (week, sector)
    )"""
_DDL_ROWS = """
    CREATE TABLE IF NOT EXISTS l3_shadow (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        cycle_started_at  TEXT NOT NULL,
        book              TEXT NOT NULL,
        ticker            TEXT NOT NULL,
        sector            TEXT,
        signal_score      REAL NOT NULL,
        threshold_current REAL NOT NULL,
        threshold_shadow  REAL NOT NULL,
        shadow_fallback   INTEGER NOT NULL,
        verdict           TEXT NOT NULL CHECK (verdict IN ('added', 'removed')),
        signal_ts         TEXT
    )"""


def _week(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%G-W%V")


def compute_and_save(min_rows: int = 500, now: datetime | None = None) -> dict[str, float]:
    """The shadow's thresholds over ticker_history from live_account_since, stored for this ISO week."""
    from backend.db import get_db
    from backend.live_config import get_live_config
    from backend.ticker_threshold_calibration import thresholds
    since = get_live_config()["live_account_since"]
    shadow = thresholds(min_rows, since=since)
    at = (now or datetime.now(timezone.utc)).isoformat()
    conn = get_db()
    try:
        conn.execute(_DDL_THRESHOLDS)
        conn.executemany("INSERT OR REPLACE INTO l3_shadow_thresholds VALUES (?, ?, ?, ?, ?)",
                         [(_week(now), s, t, since, at) for s, t in shadow.items()])
        conn.commit()
    finally:
        conn.close()
    logger.info(f"L3 shadow: {len(shadow)} sector thresholds from {since} stored for {_week(now)} "
                f"({', '.join(f'{s} {t}' for s, t in sorted(shadow.items()))})")
    return shadow


def ensure_this_week(now: datetime | None = None) -> None:
    """Compute the shadow at startup when this week has none (the weekly calibration had already run)."""
    if load(now) is None:
        compute_and_save(now=now)


def load(now: datetime | None = None) -> dict[str, float] | None:
    """This ISO week's shadow thresholds, or None when none are stored (the shadow is off for the cycle)."""
    from backend.db import get_db
    conn = get_db()
    try:
        conn.execute(_DDL_THRESHOLDS)
        rows = conn.execute("SELECT sector, threshold FROM l3_shadow_thresholds WHERE week = ?",
                            (_week(now),)).fetchall()
    finally:
        conn.close()
    return {r["sector"]: r["threshold"] for r in rows} or None


def for_cycle(runner: str) -> dict[str, float] | None:
    """load() for a gate cycle: a failure is logged and the cycle runs without the shadow."""
    try:
        shadow = load()
    except Exception as e:
        logger.warning(f"{runner}: L3 shadow thresholds unreadable, not recorded this cycle — {e}")
        return None
    if shadow is None:
        logger.warning(f"{runner}: no L3 shadow thresholds for {_week()}, not recorded this cycle")
    return shadow


def record(cycle_started_at: str, book: str, rows: list[dict], runner: str) -> None:
    """Write the cycle's disagreements; a failure is logged, never raised into the cycle."""
    if not rows:
        return
    from backend.db import get_db
    try:
        conn = get_db()
        try:
            conn.execute(_DDL_ROWS)
            conn.executemany(
                "INSERT INTO l3_shadow (cycle_started_at, book, ticker, sector, signal_score, threshold_current, "
                "threshold_shadow, shadow_fallback, verdict, signal_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(cycle_started_at, book, r["ticker"], r.get("sector"), r["signal_score"], r["threshold_current"],
                  r["threshold_shadow"], int(r["shadow_fallback"]), r["verdict"], r.get("timestamp")) for r in rows])
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"{runner}: L3 shadow rows not written ({len(rows)}) — {e}")
        return
    logger.info(f"{runner}: L3 shadow {sum(r['verdict'] == 'added' for r in rows)} added, "
                f"{sum(r['verdict'] == 'removed' for r in rows)} removed")


def summary(days: int = 7, now: datetime | None = None) -> dict:
    """The Test tab's L3 SHADOW card (/api/ops/l3-shadow): this week's thresholds per sector, current and shadow,
    and per session date, book and sector the distinct tickers the shadow would have added or removed."""
    from datetime import timedelta
    from backend.db import get_db, get_ticker_thresholds
    now = now or datetime.now(timezone.utc)
    shadow = load(now) or {}
    current = get_ticker_thresholds()
    conn = get_db()
    try:
        conn.execute(_DDL_ROWS)
        rows = conn.execute(
            "SELECT substr(cycle_started_at, 1, 10) AS d, book, sector, verdict, COUNT(DISTINCT ticker) AS n, "
            "COUNT(*) AS cycles FROM l3_shadow WHERE cycle_started_at >= ? GROUP BY 1, 2, 3, 4 ORDER BY 1 DESC, 2, 3",
            ((now - timedelta(days=days)).isoformat(),)).fetchall()
    finally:
        conn.close()
    return {
        "as_of": now.isoformat(), "week": _week(now), "shadow_present": bool(shadow),
        "thresholds": [{"sector": s, "current": current.get(s), "shadow": shadow.get(s)}
                       for s in sorted(set(current) | set(shadow))],
        "disagreements": [dict(r) for r in rows],
    }
