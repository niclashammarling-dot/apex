"""What the market was measured to be: each poll and its scores, the sectors, the options' put/call, the thresholds, the names watched and the
regime's posteriors (R228 a, 2026-12-27; in backend/db.py until then).

backend/db.py gives these names on, so `from backend.db import get_sector_posteriors` stands. The trades and the connection stay there.
"""
import sqlite3
from datetime import datetime, timezone

from loguru import logger


def get_db() -> sqlite3.Connection:
    """backend.db's connection, asked for at each call and never kept: a test or a rehearsal that puts another database under backend.db
    gets it here too."""
    from backend import db
    return db.get_db()


_SIGNAL = ("timestamp", "ticker", "sector", "price", "ma20", "rsi", "volume", "volume_ratio", "signal_score", "momentum_score", "volume_score", "ev", "kelly_size",
           "atr_pct", "trend_score", "ma50", "rs_score", "bar_date", "bars_put_back", "bars_lacking")
_SIGNAL_LATER = ("bar_date", "bars_put_back", "bars_lacking")          # columns a row may lack; every other is asked for


def insert_signals(rows: list[dict]) -> int:
    """A poll's rows in one write: all of them, or none when one is wrong. Until 2026-12-23 each row was its own commit, about 0.35 s on this
    disk: half a minute for 83 names, and two and a half for the 405 demo's list grows to."""
    conn = get_db()
    try:
        conn.executemany(f"INSERT INTO signals ({', '.join(_SIGNAL)}) VALUES ({', '.join(':' + k for k in _SIGNAL)})", [{**dict.fromkeys(_SIGNAL_LATER), **r} for r in rows])
        conn.commit()
        return len(rows)
    finally:
        conn.close()


_PRICE_POLL = ("at", "source", "names", "scored", "added", "added_scored", "put_back", "lacking", "beside", "first_same", "other_side", "price_apart",
               "score_apart", "cause")


def insert_price_poll(row: dict) -> None:
    """One poll's row in price_polls (backend/data/two_sources.py)."""
    conn = get_db()
    try:
        conn.execute(f"INSERT OR REPLACE INTO price_polls ({', '.join(_PRICE_POLL)}) VALUES ({', '.join('?' * len(_PRICE_POLL))})", [row.get(k) for k in _PRICE_POLL])
        conn.commit()
    finally:
        conn.close()


def get_price_polls(since=None) -> list[dict]:
    """price_polls from `since` (a date or a time), oldest first."""
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM price_polls WHERE at >= ? ORDER BY at", (since.isoformat() if since else "",))]
    finally:
        conn.close()


def latest_signals(limit: int = 100) -> list[dict]:
    """Most recent signal per ticker, the highest scores first; limit -1 for every one (a list of names must not lose its tail, 2026-12-23)."""
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT s.*
            FROM signals s
            INNER JOIN (
                SELECT ticker, MAX(timestamp) AS max_ts
                FROM signals
                GROUP BY ticker
            ) latest ON s.ticker = latest.ticker AND s.timestamp = latest.max_ts
            ORDER BY s.signal_score DESC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def prev_signals_by_ticker() -> dict[str, float]:
    """
    Returns the signal score from the second-most-recent poll per ticker.
    Used to compute per-ticker trend arrows.
    """
    conn = get_db()
    try:
        # One pass with window functions, not a correlated subquery per row: the
        # old shape cost 48.6 s on 48,880 signals rows (2026-10-07, DB copy) and
        # grew with the square of the table. Same semantics: the second-most-
        # recent distinct poll (DENSE_RANK), one row per ticker, latest id on a
        # tie (the 09-26 tie-break rule).
        rows = conn.execute("""
            SELECT ticker, signal_score FROM (
                SELECT ticker, signal_score,
                       DENSE_RANK() OVER (PARTITION BY ticker ORDER BY timestamp DESC) AS poll,
                       ROW_NUMBER() OVER (PARTITION BY ticker, timestamp ORDER BY id DESC) AS dup
                FROM signals
            ) WHERE poll = 2 AND dup = 1
        """).fetchall()
        return {r["ticker"]: round(r["signal_score"], 4) for r in rows}
    finally:
        conn.close()


def get_ticker_daily_scores(days: int = 180) -> list[dict]:
    """
    Daily signal score per ticker for the last N days.
    Merges ticker_history (backfilled daily scores) with the signals table
    (live intraday → daily aggregate) so streak signals work even when
    ticker_history has a gap between backfill end and system start.
    ticker_history is preferred; signals fills days not present there.
    The history is looked up once per name and day, not once per poll row: 0.5 s became 0.06 on production's copy, the same 10,445 rows in the
    same order (2026-12-30). The gate's cycle asks five times over (velocity, rotation, breadth, forecast), and so does the watchlist's card.
    """
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT ticker, sector, day, AVG(avg_score) AS avg_score
            FROM (
                SELECT ticker, sector, day, signal_score AS avg_score
                FROM ticker_history
                WHERE day >= DATE('now', ? || ' days')

                UNION ALL

                SELECT * FROM (
                    SELECT ticker, sector, DATE(timestamp) AS day, AVG(signal_score) AS avg_score
                    FROM signals
                    WHERE timestamp >= DATE('now', ? || ' days')
                    GROUP BY ticker, sector, DATE(timestamp)
                ) s
                WHERE NOT EXISTS (SELECT 1 FROM ticker_history th WHERE th.ticker = s.ticker AND th.day = s.day)
            )
            GROUP BY ticker, sector, day
            ORDER BY ticker, day
        """, (f"-{days}", f"-{days}")).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def insert_pcr_observation(
    ticker: str,
    date: str,
    pcr: float,
    expiry_1: str | None = None,
    expiry_2: str | None = None,
    call_oi: int | None = None,
    put_oi: int | None = None,
    is_dislocation: bool = False,
) -> None:
    """
    Insert a daily P/C ratio observation for L5 POSITIONING baseline calibration.
    Skips silently on duplicate (ticker, date) — idempotent.
    """
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO lock4_pcr_history
              (ticker, date, pcr, expiry_1, expiry_2, call_oi, put_oi, is_dislocation)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ticker, date, round(pcr, 4), expiry_1, expiry_2, call_oi, put_oi,
             1 if is_dislocation else 0),
        )
        conn.commit()
    finally:
        conn.close()


def insert_pcr_alpaca_observation(ticker: str, date: str, oi_date: str | None, pcr: float, expiry_1: str | None,
                                  expiry_2: str | None, call_oi: int, put_oi: int, is_dislocation: bool = False) -> None:
    """Alpaca's daily P/C observation (R126, 2026-11-21): its own table, idempotent per (ticker, date)."""
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO pcr_history_alpaca (ticker, date, oi_date, pcr, expiry_1, expiry_2, call_oi, "
            "put_oi, is_dislocation) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ticker, date, oi_date, round(pcr, 4), expiry_1, expiry_2, call_oi, put_oi, 1 if is_dislocation else 0))
        conn.commit()
    finally:
        conn.close()


PCR_HISTORY_TABLES = {"yfinance": "lock4_pcr_history", "alpaca": "pcr_history_alpaca"}


def get_pcr_history(
    ticker: str | None = None,
    exclude_dislocation: bool = True,
    min_date: str | None = None,
    source: str = "yfinance",
) -> list[dict]:
    """
    Retrieve PCR history for percentile calibration.

    Args:
        ticker:              Filter to a specific ticker (None = all).
        exclude_dislocation: Drop rows where is_dislocation=1 (default True).
        min_date:            ISO date string lower bound (inclusive).
        source:              whose open interest: "yfinance" or "alpaca" (PCR_HISTORY_TABLES).
    """
    table = PCR_HISTORY_TABLES[source]
    conn = get_db()
    try:
        clauses = []
        params: list = []
        if ticker:
            clauses.append("ticker = ?")
            params.append(ticker)
        if exclude_dislocation:
            clauses.append("is_dislocation = 0")
        if min_date:
            clauses.append("date >= ?")
            params.append(min_date)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"SELECT ticker, date, pcr, expiry_1, expiry_2, call_oi, put_oi, is_dislocation "
            f"FROM {table} {where} ORDER BY ticker, date",
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def pcr_rows_by_day(since: str) -> dict[str, dict[str, int]]:
    """{source: {date: rows}} of the evening's put/call collection since a day, for whoever asks whether it landed (2026-12-25)."""
    conn = get_db()
    try:
        return {src: dict(conn.execute(f"SELECT date, COUNT(*) FROM {table} WHERE date >= ? GROUP BY date", (since,)).fetchall())
                for src, table in PCR_HISTORY_TABLES.items()}
    finally:
        conn.close()


def insert_sector_snapshots(snapshots: list[dict]) -> None:
    """
    Batch-insert sector summary rows after each poll cycle.
    Each snapshot: {timestamp, sector, avg_score, top_ticker, top_score, ticker_count}
    """
    if not snapshots:
        return
    conn = get_db()
    try:
        conn.executemany("""
            INSERT INTO sector_snapshots (timestamp, sector, avg_score, top_ticker, top_score, ticker_count)
            VALUES (:timestamp, :sector, :avg_score, :top_ticker, :top_score, :ticker_count)
        """, snapshots)
        conn.commit()
    finally:
        conn.close()


def get_sector_history(days: int = 30) -> list[dict]:
    """
    Returns sector avg_score time series.

    days=0  → all available history
    days≤7  → raw 15-min snapshots   (intraday detail visible)
    days>7  → daily averages          (keeps payload small at any scale)

    Frontend pivots the flat rows into per-sector time series.
    """
    from datetime import datetime, timedelta, timezone
    conn = get_db()
    try:
        if days == 0:
            cutoff_clause = ""
            params: tuple = ()
        else:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            cutoff_clause = "WHERE timestamp > ?"
            params = (cutoff,)

        if 1 <= days <= 7:
            # Raw resolution — one row per snapshot per sector
            rows = conn.execute(f"""
                SELECT timestamp, sector, avg_score, top_ticker, top_score
                FROM sector_snapshots
                {cutoff_clause}
                ORDER BY timestamp ASC
            """, params).fetchall()
        else:
            # Daily aggregation — AVG per calendar day per sector
            rows = conn.execute(f"""
                SELECT
                    strftime('%Y-%m-%dT12:00:00', timestamp) AS timestamp,
                    sector,
                    ROUND(AVG(avg_score), 4)  AS avg_score,
                    NULL                       AS top_ticker,
                    MAX(top_score)             AS top_score
                FROM sector_snapshots
                {cutoff_clause}
                GROUP BY strftime('%Y-%m-%d', timestamp), sector
                ORDER BY timestamp ASC
            """, params).fetchall()

        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_existing_snapshot_dates(start_date: str, end_date: str) -> set[str]:
    """Return set of 'YYYY-MM-DD' strings that already have sector snapshots."""
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT DISTINCT strftime('%Y-%m-%d', timestamp) AS day
            FROM sector_snapshots
            WHERE timestamp >= ? AND timestamp <= ?
        """, (start_date, end_date + "T23:59:59")).fetchall()
        return {r["day"] for r in rows}
    finally:
        conn.close()


# A sector score older than the open of the SECTOR_SCORE_MAX_SESSIONS-th most
# recent NYSE session is dropped rather than used. 2 so that a read before the
# day's first poll (pre-open caps, the 08:30 ET EOD run) still sees the previous
# session, while one fully missed session of polling drops the sector.
SECTOR_SCORE_MAX_SESSIONS = 2


def _sector_score_floor(as_of: datetime) -> str:
    """
    UTC ISO lower bound for sector_snapshots reads as of `as_of`: the open of
    the SECTOR_SCORE_MAX_SESSIONS-th most recent NYSE session whose OPEN is at
    or before as_of. Keyed on open time, not date: before 09:30 ET today's
    session has not begun and does not count, so the window always spans the
    same number of begun sessions whatever the time of day.

    Walks the NYSE calendar (holidays skipped). If the calendar is unavailable,
    falls back to weekdays opening 09:30 ET and says so in a WARNING.
    """
    from datetime import time, timedelta
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    start = (as_of - timedelta(days=14)).date()
    try:
        import pandas_market_calendars as mcal
        sched = mcal.get_calendar("NYSE").schedule(start_date=start.isoformat(),
                                                   end_date=as_of.date().isoformat())
        opens = [o.to_pydatetime() for o in sched["market_open"]]
    except Exception as e:
        logger.warning(f"Sector score bound: NYSE calendar unavailable ({e}) — "
                       f"weekday fallback, holidays not skipped")
        opens = []
        d = start
        while d <= as_of.date():
            if d.weekday() < 5:
                opens.append(datetime.combine(d, time(9, 30), tzinfo=ny))
            d += timedelta(days=1)
    begun = [o for o in opens if o <= as_of]
    floor = begun[-SECTOR_SCORE_MAX_SESSIONS]
    return floor.astimezone(timezone.utc).isoformat()


def get_latest_sector_scores(as_of: str | None = None) -> dict[str, float]:
    """
    Returns the most recent avg_score per sector.
    Used by dynamic sector cap computation and the EOD RegimeBayes update.

    as_of: ISO timestamp (same clock as sector_snapshots.timestamp); when given,
    "most recent" means the last snapshot at or before it — the input the EOD
    regime update would have seen at that moment. Used by the replay path.

    EXCLUDED_SECTORS are filtered out. Found 2026-09-26: an excluded sector
    stops being polled but keeps its last row, and "latest per sector" returned
    it forever — Financials/Utilities/ConsumerStaples from 2025-06-13, Materials
    from 2026-07-07. compute_dynamic_caps averaged over them (mean_score 0.3977
    vs 0.3815 on 09-25, every unclamped live cap ~4% tighter); RegimeBayes'
    cold-start _current_leader could name one.

    Rows older than _sector_score_floor(as_of) are ignored — the same query had
    no lower bound, which is how the fossils survived. A polled sector with no
    row inside the bound is omitted and logged: compute_dynamic_caps then gives
    it the flat l2_risk_sector_cap_max and leaves it out of the mean; RegimeBayes
    reads it as aggregate_score 0.0, so it cannot lead or qualify that day.

    Ties on (sector, timestamp) resolve to the highest id — the historical
    backfill has 1,884 duplicate pairs with differing scores (last 2025-06-13),
    and the old join returned both, leaving the dict to SQLite's row order.
    """
    from backend.config import EXCLUDED_SECTORS
    at = datetime.fromisoformat(as_of) if as_of else datetime.now(timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    floor = _sector_score_floor(at)
    excluded = list(EXCLUDED_SECTORS)
    marks = ",".join("?" * len(excluded)) or "''"
    conn = get_db()
    try:
        rows = conn.execute(f"""
            SELECT sector, avg_score FROM (
                SELECT sector, avg_score,
                       ROW_NUMBER() OVER (PARTITION BY sector
                                          ORDER BY timestamp DESC, id DESC) AS rn
                FROM sector_snapshots
                WHERE timestamp >= ?
                  AND (? IS NULL OR timestamp <= ?)
                  AND sector NOT IN ({marks})
            ) WHERE rn = 1
        """, (floor, as_of, as_of, *excluded)).fetchall()
        scores = {r["sector"]: r["avg_score"] for r in rows}
    finally:
        conn.close()
    try:
        from backend.ticker_config import tradable_sectors
        missing = sorted(set(tradable_sectors()) - set(scores))
    except Exception as e:
        logger.warning(f"Sector scores: tradable sectors unreadable, the missing-sector check did not run — {e}")
        missing = []
    if missing:
        logger.warning(f"Sector scores: no snapshot since {floor} for {', '.join(missing)} "
                       f"— omitted (as_of={as_of or 'now'})")
    return scores


def get_sector_score(sector: str, as_of: str | None = None) -> float | None:
    """Current avg_score for one sector under get_latest_sector_scores' rules, or
    None. Replaces two identical unbounded point lookups in wallet.py and
    live_trades_tracker.py (regime-exit alert text only)."""
    return get_latest_sector_scores(as_of).get(sector)


def prune_sector_snapshots(keep_days: int = 1825) -> int:  # default 5 years
    """Delete sector_snapshots older than keep_days. Returns rows deleted."""
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM sector_snapshots WHERE timestamp < ?", (cutoff,))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def insert_ticker_history(rows: list[dict]) -> int:
    """
    Upsert per-ticker daily signal scores into ticker_history.
    Each row: {ticker, sector, day, signal_score}.
    Returns number of rows inserted (ignores duplicates).
    """
    if not rows:
        return 0
    conn = get_db()
    try:
        cur = conn.executemany("""
            INSERT OR REPLACE INTO ticker_history (ticker, sector, day, signal_score)
            VALUES (:ticker, :sector, :day, :signal_score)
        """, rows)
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def get_yesterday_sector_avg_scores() -> dict[str, float]:
    """
    Returns the most recent completed day's average signal score per sector.
    Used for day-over-day sector trend arrows.
    """
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT sector, AVG(signal_score) AS avg_score
            FROM ticker_history
            WHERE day = (
                SELECT MAX(day) FROM ticker_history WHERE day < DATE('now')
            )
            GROUP BY sector
        """).fetchall()
        return {r["sector"]: round(r["avg_score"], 4) for r in rows}
    finally:
        conn.close()


def get_yesterday_ticker_scores() -> dict[str, float]:
    """
    Returns the most recent completed day's signal score per ticker from ticker_history.
    Used for day-over-day trend arrows — more meaningful than poll-over-poll comparison.
    """
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT ticker, signal_score
            FROM ticker_history
            WHERE day = (
                SELECT MAX(day) FROM ticker_history WHERE day < DATE('now')
            )
        """).fetchall()
        return {r["ticker"]: r["signal_score"] for r in rows}
    finally:
        conn.close()


def get_prev_ticker_prices() -> dict[str, float]:
    """
    Returns the price from the second-most-recent signal poll per ticker.
    Used to compute intraday price-change % (chg) in the sector summary endpoint.
    """
    conn = get_db()
    try:
        # Window function, not a correlated ORDER BY ... OFFSET 1 per row: the old
        # shape took 43-46 s on 48,785 priced rows (2026-10-07, DB copy) and froze
        # /api/sectors; this takes ~0.1 s with an identical result. Same
        # semantics: the second-most-recent priced row per ticker, with id DESC
        # deciding ties so a duplicate timestamp has one defined answer.
        rows = conn.execute("""
            SELECT ticker, price FROM (
                SELECT ticker, price,
                       ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY timestamp DESC, id DESC) AS rn
                FROM signals WHERE price IS NOT NULL
            ) WHERE rn = 2
        """).fetchall()
        return {r["ticker"]: r["price"] for r in rows}
    finally:
        conn.close()


def get_existing_ticker_history_dates(start_date: str, end_date: str) -> set[str]:
    """Return set of days that already have ticker_history rows in the date range."""
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT DISTINCT day FROM ticker_history
            WHERE day >= ? AND day <= ?
        """, (start_date, end_date)).fetchall()
        return {r["day"] for r in rows}
    finally:
        conn.close()


def get_ticker_thresholds() -> dict[str, float]:
    """
    Return per-sector calibrated thresholds from ticker_history.
    Empty when no calibration has been saved yet: the table is created by save_ticker_thresholds, so "no such table"
    is that state. Any other database error raises (R175's form, 2026-12-07; riktning Niclas the same day, after the
    handled-exception census probe found this catch returning {} 27 times, all "no such table"): before, a locked or
    corrupt database read as "no calibration" and both gate runners and L3 SCORE ran on the default threshold with
    no word why; now the cycle raises, gate_cycles records it and the first-raise mail reaches Niclas.
    """
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT sector, threshold FROM ticker_thresholds"
        ).fetchall()
        return {r["sector"]: r["threshold"] for r in rows}
    except sqlite3.OperationalError as e:
        if str(e).startswith("no such table"):
            return {}
        raise
    finally:
        conn.close()


def save_ticker_thresholds(thresholds: dict[str, float]) -> None:
    """Persist calibrated per-sector thresholds."""
    conn = get_db()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ticker_thresholds (
                sector    TEXT PRIMARY KEY,
                threshold REAL NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        conn.executemany("""
            INSERT INTO ticker_thresholds (sector, threshold, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(sector) DO UPDATE SET threshold=excluded.threshold, updated_at=excluded.updated_at
        """, [(s, t, now) for s, t in thresholds.items()])
        conn.commit()
    finally:
        conn.close()


def get_watchlist() -> list[dict]:
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT ticker, sector, added_at, source FROM watchlist ORDER BY added_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def upsert_watchlist(ticker: str, sector: str, source: str = "auto") -> None:
    """Add ticker to watchlist. If already present, only upgrades source to 'manual'."""
    from datetime import datetime, timezone
    conn = get_db()
    try:
        conn.execute("""
            INSERT INTO watchlist (ticker, sector, added_at, source)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(ticker) DO UPDATE SET
                source = CASE WHEN excluded.source = 'manual' THEN 'manual' ELSE source END
        """, (ticker, sector, datetime.now(timezone.utc).isoformat(), source))
        conn.commit()
    finally:
        conn.close()


def remove_watchlist(ticker: str) -> bool:
    """Remove ticker from watchlist. Returns True if it existed."""
    conn = get_db()
    try:
        cur = conn.execute("DELETE FROM watchlist WHERE ticker = ?", (ticker,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def prune_watchlist_auto(keep_tickers: set[str]) -> int:
    """
    Remove auto-added tickers that are no longer RECOVERING.
    Manual entries are never auto-removed.
    """
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT ticker FROM watchlist WHERE source = 'auto'"
        ).fetchall()
        to_remove = [r["ticker"] for r in rows if r["ticker"] not in keep_tickers]
        if to_remove:
            conn.executemany("DELETE FROM watchlist WHERE ticker = ?", [(t,) for t in to_remove])
            conn.commit()
        return len(to_remove)
    finally:
        conn.close()


# ── Regime Bayesian posteriors ────────────────────────────────────────────────

def get_sector_posteriors() -> dict[str, float]:
    """Load persisted Bayesian posteriors for all sectors."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT sector, posterior FROM sector_posteriors"
        ).fetchall()
        return {r["sector"]: r["posterior"] for r in rows}
    finally:
        conn.close()


def persist_session_posteriors(date_str: str, posteriors: dict[str, float]) -> None:
    """
    Write one session's posteriors to sector_posteriors (live state) and
    sector_posterior_history in ONE transaction. Raises on failure; nothing is
    written then.

    Found 2026-09-26: the two writes were separate connections and commits, the
    upsert first. A failed history insert left live state a session ahead of
    history with nothing recording why, and the next session decayed from it.
    The history insert is plain INSERT, not OR IGNORE: if the session already has
    rows, both writes roll back — live state can never move without its history
    row (run_eod_regime refuses such a session before computing; this makes it
    structural). scripts/replay_eod_regime.py deletes the rows before replaying.
    """
    from datetime import datetime, timezone
    now  = datetime.now(timezone.utc).isoformat()
    rows = list(posteriors.items())
    conn = get_db()
    try:
        with conn:
            conn.executemany(
                """
                INSERT INTO sector_posteriors (sector, posterior, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(sector) DO UPDATE SET
                    posterior  = excluded.posterior,
                    updated_at = excluded.updated_at
                """,
                [(sector, posterior, now) for sector, posterior in rows],
            )
            conn.executemany(
                "INSERT INTO sector_posterior_history (date, sector, posterior, written_at) "
                "VALUES (?, ?, ?, ?)",
                [(date_str, sector, posterior, now) for sector, posterior in rows],
            )
    finally:
        conn.close()


def get_sector_posteriors_asof(date_str: str, days_back: int) -> dict[str, float]:
    """Load each sector's posterior from the most recent date at or before (date_str - days_back calendar days)."""
    conn = get_db()
    try:
        threshold = conn.execute(
            "SELECT date(?, ?)", (date_str, f"-{days_back} days"),
        ).fetchone()[0]
        prev_date = conn.execute(
            "SELECT MAX(date) FROM sector_posterior_history WHERE date <= ?",
            (threshold,),
        ).fetchone()[0]
        if prev_date is None:
            return {}
        rows = conn.execute(
            "SELECT sector, posterior FROM sector_posterior_history WHERE date = ?",
            (prev_date,),
        ).fetchall()
        return {r["sector"]: r["posterior"] for r in rows}
    finally:
        conn.close()


def sector_posteriors_written_at(date_str: str) -> str | None:
    """When a session's posterior row was written (UTC ISO), or None: no row, or rows older than the column.

    The allocation card labels its result by the session whose close it reads ("as of 2026-11-27"), and a
    session's row is written the next NYSE morning (the 08:30 ET eod_regime cron, or the startup catch-up just
    before it). With the session date alone, Monday 2026-11-30's card read as "not updated since 11-27" while the
    row had been written that day at 14:17 Stockholm (Niclas: "Men varför är allokeringen inte uppdaterad idag?").
    """
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT MAX(written_at) FROM sector_posterior_history WHERE date = ?", (date_str,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def count_sector_posterior_history(date_str: str) -> int:
    """How many sector rows are already persisted for a session date.

    Non-zero means the EOD regime update for that session has already run and its
    posteriors are the ones downstream sessions decayed from. Re-running such a session in
    process would decay from live state that already includes it (double-count), so
    run_eod_regime refuses it on this count; persist_session_posteriors additionally rolls
    back if the rows exist.
    """
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM sector_posterior_history WHERE date = ?", (date_str,),
        ).fetchone()
        return int(row[0]) if row else 0
    except Exception as e:
        logger.warning(f"count_sector_posterior_history: {e}")
        return 0
    finally:
        conn.close()


def insert_sector_posterior_history(date_str: str, posteriors: dict[str, float]) -> None:
    """Append daily posterior snapshot. Idempotent on (date, sector) key.

    `written_at` (UTC) is the provenance column: a row whose written_at falls on a
    different NY calendar day than `date`, or before 16:15 ET, was not produced by
    the 16:15 EOD run for that date (CHECK 77). Before 2026-09-16 the startup
    catch-up stamped the restart date instead of the missed date, and this
    INSERT OR IGNORE then discarded the genuine write — two contaminated rows
    (2026-09-03, 2026-09-08) were found that way; see scripts/replay_eod_regime.py.
    """
    from datetime import datetime, timezone
    written_at = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    try:
        conn.executemany(
            """
            INSERT OR IGNORE INTO sector_posterior_history (date, sector, posterior, written_at)
            VALUES (?, ?, ?, ?)
            """,
            [(date_str, sector, posterior, written_at) for sector, posterior in posteriors.items()],
        )
        conn.commit()
    except Exception as e:
        logger.warning(f"insert_sector_posterior_history: {e}")
    finally:
        conn.close()
