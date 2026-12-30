import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger


def _assert_insert_fields(fn_name: str, sql: str, row: dict) -> None:
    """
    Extract named params from INSERT SQL and error-log any missing from row.
    Uses row.get() fallback so nothing raises at the call site — but the
    missing field will write NULL silently without this guard.
    """
    required = set(re.findall(r":(\w+)", sql))
    missing  = required - row.keys()
    if missing:
        logger.error(
            f"{fn_name}: call site missing fields {sorted(missing)} — "
            "these will write NULL; update the insert dict at the call site"
        )

BASE_DIR = Path(__file__).parent.parent
DB_PATH  = BASE_DIR / "data" / "apex.db"
# The database the backend serves. init_db creates or migrates its schema only at the backend's start or behind an
# explicit flag (OT-apex-113, second case, 2026-11-29); tests and scripts that build a temp schema point DB_PATH
# elsewhere and need neither.
PRODUCTION_DB_PATH = DB_PATH
PRODUCTION_MIGRATION_ENV = "APEX_ALLOW_PRODUCTION_MIGRATION"


# Trades annotated as not a valid outcome sample (trade_annotations, 2026-09-16:
# "Filter on this tag in any outcome analysis"). Nothing read the table until
# 2026-10-10, so demo AMD (trades.id 61, entered on the contaminated posterior,
# closed WIN +$6.51) counted in every win rate. Applied to outcome statistics
# (counts, win rate, PF, averages, sector rows); money totals (balance, equity)
# keep every trade — the book did make or lose that money.
OUTCOME_EXCLUDED_TAGS = ("superseded_posterior",)


def not_annotated(table: str, alias: str = "") -> str:
    """SQL predicate: the row is not an annotated non-sample. table is 'trades' or 'live_trades'."""
    col = f"{alias}.id" if alias else "id"
    tags = ", ".join(f"'{t}'" for t in OUTCOME_EXCLUDED_TAGS)
    return (f"{col} NOT IN (SELECT trade_id FROM trade_annotations "
            f"WHERE trade_table = '{table}' AND tag IN ({tags}))")


def get_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_rolling_win_rate() -> float | None:
    """
    Returns win rate from the most recent ROLLING_WIN_WINDOW closed trades.
    Using a rolling window prevents stale historical performance from distorting
    the current P(win) estimate — important when system quality changes over time.
    Returns None until WIN_RATE_MIN_TRADES have closed.
    """
    from backend.config import WIN_RATE_MIN_TRADES
    ROLLING_WIN_WINDOW = 50
    conn = get_db()
    try:
        row = conn.execute(f"""
            SELECT
                COUNT(*)                                          AS total,
                SUM(CASE WHEN outcome = 'WIN' THEN 1 ELSE 0 END) AS wins
            FROM (
                SELECT outcome
                FROM trades
                WHERE outcome IN ('WIN', 'LOSS') AND {not_annotated("trades")}
                ORDER BY exited_at DESC
                LIMIT ?
            )
        """, (ROLLING_WIN_WINDOW,)).fetchone()
        total = row["total"] or 0
        wins  = row["wins"]  or 0
        if total < WIN_RATE_MIN_TRADES:
            return None
        return wins / total
    finally:
        conn.close()


def get_wallet_context() -> dict:
    """Returns current wallet state for L6 REVIEW's context."""
    from backend.demo_config import starting_balance
    start = starting_balance()
    conn = get_db()
    try:
        exposure_rows = conn.execute("""
            SELECT sector, SUM(amount) AS total
            FROM trades
            WHERE outcome = 'OPEN' AND action = 'BUY'
            GROUP BY sector
        """).fetchall()

        closed_pnl_row = conn.execute("""
            SELECT COALESCE(SUM(pnl), 0) AS total
            FROM trades WHERE outcome IN ('WIN', 'LOSS', 'EXPIRED')
        """).fetchone()

        open_row = conn.execute("""
            SELECT COUNT(DISTINCT ticker) AS cnt
            FROM trades
            WHERE outcome = 'OPEN' AND action = 'BUY'
        """).fetchone()

        invested     = sum(r["total"] for r in exposure_rows) if exposure_rows else 0
        realized_pnl = closed_pnl_row["total"] if closed_pnl_row else 0
        balance      = start + realized_pnl
        open_positions = open_row["cnt"] if open_row else 0

        sector_exposure = {
            r["sector"]: round(r["total"] / start, 3)
            for r in exposure_rows
        } if invested > 0 else {}

        return {
            "balance":         round(balance, 2),
            "open_positions":  open_positions,
            "sector_exposure": sector_exposure,
            "starting_balance": start,
        }
    finally:
        conn.close()


def insert_trade(row: dict) -> int:
    conn = get_db()
    try:
        cur = conn.execute("""
            INSERT INTO trades
              (timestamp, ticker, sector, action, price, shares, amount,
               signal_score, sentiment_score, claude_confidence, claude_reasoning,
               outcome, pnl, peak_price, added_to)
            VALUES
              (:timestamp, :ticker, :sector, :action, :price, :shares, :amount,
               :signal_score, :sentiment_score, :claude_confidence, :claude_reasoning,
               :outcome, :pnl, :peak_price, :added_to)
        """, {**row, "peak_price": row.get("peak_price", row.get("price")), "added_to": row.get("added_to")})
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def update_trade_peak_price(trade_id: int, peak_price: float) -> None:
    conn = get_db()
    try:
        conn.execute("UPDATE trades SET peak_price = ? WHERE id = ?", (peak_price, trade_id))
        conn.commit()
    finally:
        conn.close()


def set_trade_exits_checked(trade_id: int, at: str) -> None:
    conn = get_db()
    try:
        conn.execute("UPDATE trades SET exits_checked_at = ? WHERE id = ?", (at, trade_id))
        conn.commit()
    finally:
        conn.close()


def set_trade_exit_due(trade_id: int, reason: str, at: str, price: float) -> None:
    """The first of a held trade's own exits that has come (wallet.check_exits, R241 a), and the price it would have sold at, which the hold
    is judged by; a later one does not move it."""
    conn = get_db()
    try:
        conn.execute("UPDATE trades SET exit_due = ?, exit_due_at = ?, exit_due_price = ? WHERE id = ? AND exit_due IS NULL", (reason, at, price, trade_id))
        conn.commit()
    finally:
        conn.close()


def insert_company_report(ticker: str, received_at: str, answered_on: str, source: str) -> bool:
    """One report; False when it was stored already."""
    conn = get_db()
    try:
        cur = conn.execute("INSERT OR IGNORE INTO company_reports (ticker, received_at, answered_on, source, seen_at) VALUES (?, ?, ?, ?, ?)",
                           (ticker, received_at, answered_on, source, datetime.now(timezone.utc).isoformat()))
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


def stamp_report_ask(ticker: str, error: str | None = None) -> None:
    conn = get_db()
    try:
        conn.execute("INSERT INTO company_report_asks (ticker, asked_at, error) VALUES (?, ?, ?) "
                     "ON CONFLICT (ticker) DO UPDATE SET asked_at = excluded.asked_at, error = excluded.error",
                     (ticker, datetime.now(timezone.utc).isoformat(), error))
        conn.commit()
    finally:
        conn.close()


def reports_answered(tickers: list[str]) -> dict[str, list[str]]:
    """{ticker: the sessions that answered its reports, in order}; a name with none is not there."""
    if not tickers:
        return {}
    conn = get_db()
    try:
        out: dict[str, list[str]] = {}
        for r in conn.execute(f"SELECT DISTINCT ticker, answered_on FROM company_reports WHERE ticker IN ({', '.join('?' * len(tickers))}) "
                              f"ORDER BY answered_on", tickers):
            out.setdefault(r["ticker"], []).append(r["answered_on"])
        return out
    finally:
        conn.close()


def update_live_trade_peak_price(trade_id: int, peak_price: float) -> None:
    conn = get_db()
    try:
        conn.execute("UPDATE live_trades SET peak_price = ? WHERE id = ?", (peak_price, trade_id))
        conn.commit()
    finally:
        conn.close()


def set_live_trade_profit_lock_activated(trade_id: int) -> None:
    conn = get_db()
    try:
        conn.execute("UPDATE live_trades SET profit_lock_activated = 1 WHERE id = ?", (trade_id,))
        conn.commit()
    finally:
        conn.close()


def append_stop_ratchet(trade_id: int, ticker: str, old_stop: float | None, new_stop: float,
                        peak: float, old_leg_id: str | None, new_leg_id: str | None,
                        moved_at: str | None = None) -> None:
    """One row per confirmed live stop move; the table refuses UPDATE and DELETE."""
    from datetime import datetime, timezone
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO stop_ratchet_log (trade_id, ticker, moved_at, old_stop, new_stop, peak,"
            " old_leg_id, new_leg_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trade_id, ticker, moved_at or datetime.now(timezone.utc).isoformat(), old_stop,
             new_stop, peak, old_leg_id, new_leg_id))
        conn.commit()
    finally:
        conn.close()


def stop_ratchet_summary() -> tuple[str | None, dict[int, float]]:
    """(first moved_at in the log or None, {trade_id: its last logged new_stop})."""
    conn = get_db()
    try:
        first = conn.execute("SELECT MIN(moved_at) FROM stop_ratchet_log").fetchone()[0]
        last = {r[0]: r[1] for r in conn.execute(
            "SELECT trade_id, new_stop FROM stop_ratchet_log s WHERE id ="
            " (SELECT MAX(id) FROM stop_ratchet_log WHERE trade_id = s.trade_id)")}
        return first, last
    finally:
        conn.close()


def close_trade(trade_id: int, price_exit: float, pnl: float,
                outcome: str, exit_reason: str, exited_at: str, catch_up: bool = False) -> None:
    """Close a demo trade. catch_up marks a close the exit catch-up made from a missed interval's 5-minute bars
    (exit_catch_up = 1; R157 b), leaving exit_reason as any close writes it."""
    conn = get_db()
    try:
        conn.execute("""
            UPDATE trades
            SET price_exit    = ?,
                pnl           = ?,
                outcome       = ?,
                exit_reason   = ?,
                exited_at     = ?,
                exit_catch_up = ?
            WHERE id = ?
        """, (price_exit, pnl, outcome, exit_reason, exited_at, 1 if catch_up else 0, trade_id))
        conn.commit()
    finally:
        conn.close()


def get_open_trades() -> list[dict]:
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT * FROM trades WHERE outcome = 'OPEN' ORDER BY timestamp ASC
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_open_tickers() -> set[str]:
    """Return set of ticker symbols that currently have an open demo position."""
    conn = get_db()
    try:
        rows = conn.execute("SELECT DISTINCT ticker FROM trades WHERE outcome = 'OPEN'").fetchall()
        return {r[0] for r in rows}
    finally:
        conn.close()


def get_added_to() -> dict[int, int]:
    """Trade id -> how many times it has been bought more of (S23), the adds that are sold included."""
    conn = get_db()
    try:
        rows = conn.execute("SELECT added_to, COUNT(*) FROM trades WHERE added_to IS NOT NULL GROUP BY added_to").fetchall()
        return {r[0]: r[1] for r in rows}
    finally:
        conn.close()


def get_recently_exited_tickers(sl_hours: float, tp_hours: float) -> tuple[set[str], set[str]]:
    """Return tickers blocked from re-entry after a recent exit, as (exit_cooloff, exit_cooloff_win):
    the two L1 rules (phase 3, Niclas 2026-10-31). A ticker can be in both.

    Only genuine TP/TSL wins use tp_hours (7d), under exit_cooloff_win.
    REGIME wins, TIME wins, LOSS, and EXPIRED all use sl_hours (24h), under exit_cooloff.
    """
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    sl_cutoff = (now - timedelta(hours=sl_hours)).isoformat()
    tp_cutoff = (now - timedelta(hours=tp_hours)).isoformat()
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT DISTINCT ticker, outcome = 'WIN' AND exit_reason IN ('TP', 'TSL') AS win FROM trades
            WHERE exited_at IS NOT NULL
              AND outcome IN ('WIN', 'LOSS', 'EXPIRED')
              AND exited_at > CASE
                  WHEN outcome = 'WIN' AND exit_reason IN ('TP', 'TSL') THEN ?
                  ELSE ?
              END
        """, (tp_cutoff, sl_cutoff)).fetchall()
        return {r[0] for r in rows if not r[1]}, {r[0] for r in rows if r[1]}
    finally:
        conn.close()


def get_open_live_tickers() -> set[str]:
    """Return set of ticker symbols that currently have an open live position."""
    conn = get_db()
    try:
        rows = conn.execute("SELECT DISTINCT ticker FROM live_trades WHERE outcome = 'OPEN' OR outcome IS NULL").fetchall()
        return {r[0] for r in rows}
    finally:
        conn.close()


def get_recently_exited_live_tickers(sl_hours: float, tp_hours: float) -> tuple[set[str], set[str]]:
    """Return live tickers blocked from re-entry after a recent exit, as (exit_cooloff, exit_cooloff_win):
    the two L1 rules (phase 3, Niclas 2026-10-31). A ticker can be in both.

    Only genuine TP/TSL wins use tp_hours (7d), under exit_cooloff_win.
    REGIME wins, TIME wins, LOSS, and EXPIRED all use sl_hours (24h), under exit_cooloff.
    """
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    sl_cutoff = (now - timedelta(hours=sl_hours)).isoformat()
    tp_cutoff = (now - timedelta(hours=tp_hours)).isoformat()
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT DISTINCT ticker, outcome = 'WIN' AND exit_reason IN ('TP', 'TSL') AS win FROM live_trades
            WHERE exited_at IS NOT NULL
              AND outcome IN ('WIN', 'LOSS', 'EXPIRED')
              AND exited_at > CASE
                  WHEN outcome = 'WIN' AND exit_reason IN ('TP', 'TSL') THEN ?
                  ELSE ?
              END
        """, (tp_cutoff, sl_cutoff)).fetchall()
        return {r[0] for r in rows if not r[1]}, {r[0] for r in rows if r[1]}
    finally:
        conn.close()


def get_all_trades() -> list[dict]:
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT * FROM trades ORDER BY timestamp DESC
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def get_equity_curve(current_prices: dict[str, float] | None = None) -> list[dict]:
    """
    Running balance over time from closed trades, plus a live 'Now' point that
    marks open positions to market.

    current_prices: live price dict {ticker: price} supplied by the caller.
    If not provided, falls back to the latest stored signal price (up to 15 min stale).

    Without the MTM point, flat segments are ambiguous — they could mean
    'nothing happened' or 'open positions are moving but not yet closed'.
    """
    from datetime import datetime, timezone

    from backend.demo_config import starting_balance
    start = starting_balance()
    conn = get_db()
    try:
        closed = conn.execute("""
            SELECT exited_at AS ts, pnl
            FROM trades
            WHERE outcome IN ('WIN','LOSS','EXPIRED') AND exited_at IS NOT NULL
            ORDER BY exited_at ASC
        """).fetchall()

        points = [{"ts": "Start", "balance": start, "mtm": False}]
        balance = start
        for r in closed:
            balance += r["pnl"] or 0
            points.append({"ts": r["ts"][:10], "balance": round(balance, 2), "mtm": False})

        # Mark open positions to market
        open_trades = conn.execute("SELECT ticker, price AS entry_price, amount FROM trades WHERE outcome = 'OPEN' AND action = 'BUY'").fetchall()
        if current_prices is None:
            # One look at each open name's rows. Joined with every signal and its newest one asked for beside it, the question took 3.5 s on
            # 38,097 rows with 14 names open, and more for each day that went (2026-12-30).
            current_prices = {n: r["price"] for n in {t["ticker"] for t in open_trades}
                              if (r := conn.execute("SELECT price FROM signals WHERE ticker = ? ORDER BY timestamp DESC LIMIT 1", (n,)).fetchone())}

        unrealised = 0.0
        for t in open_trades:
            price = current_prices.get(t["ticker"])
            if price and t["entry_price"] and t["entry_price"] > 0:
                unrealised += t["amount"] * (price - t["entry_price"]) / t["entry_price"]

        now_ts = datetime.now(timezone.utc).strftime("%m/%d %H:%M")
        points.append({
            "ts":      now_ts,
            "balance": round(balance + unrealised, 2),
            "mtm":     True,
            "unrealised": round(unrealised, 2),
        })

        return points
    finally:
        conn.close()


def get_live_equity_curve(unrealised_total: float = 0.0, since: str | None = None) -> list[dict]:
    """
    Running balance over time from closed live trades, plus a live MTM 'Now' point.
    Mirrors get_equity_curve() but reads from live_trades instead of trades.
    unrealised_total: summed unrealized P&L from Alpaca positions — caller supplies this
    so we use Alpaca's actual fill prices rather than our DB signal prices.
    since: ISO date string (YYYY-MM-DD) — only include trades on or after this date.
    """
    from datetime import datetime, timezone

    from backend.live_config import get_live_config
    cfg                  = get_live_config()
    starting_balance     = cfg["starting_balance"]       # one value per fact (M12): the file's, no 100000 fallback
    conn = get_db()
    try:
        # exit_confidence != 'unverified' excludes rows whose exit was never
        # corroborated against a real fill (2026-08-18) — see the
        # RECONCILIATION-batch note on the exit_confidence column above.
        if since:
            closed = conn.execute("""
                SELECT exited_at AS ts, pnl
                FROM live_trades
                WHERE outcome IN ('WIN', 'LOSS') AND exited_at IS NOT NULL
                  AND exit_confidence != 'unverified'
                  AND timestamp >= ?
                ORDER BY exited_at ASC
            """, (since,)).fetchall()
        else:
            closed = conn.execute("""
                SELECT exited_at AS ts, pnl
                FROM live_trades
                WHERE outcome IN ('WIN', 'LOSS') AND exited_at IS NOT NULL
                  AND exit_confidence != 'unverified'
                ORDER BY exited_at ASC
            """).fetchall()

        points = [{"ts": "Start", "balance": starting_balance, "mtm": False}]
        balance = starting_balance
        for r in closed:
            balance += r["pnl"] or 0
            points.append({"ts": r["ts"][:10], "balance": round(balance, 2), "mtm": False})

        now_ts = datetime.now(timezone.utc).strftime("%m/%d %H:%M")
        points.append({
            "ts":         now_ts,
            "balance":    round(balance + unrealised_total, 2),
            "mtm":        True,
            "unrealised": round(unrealised_total, 2),
        })

        return points
    finally:
        conn.close()


def demo_m4_rows(since: str) -> tuple[list[dict], float, float]:
    """
    The demo book's M4 inputs (l0_portfolio.evaluate_demo): the trades entered since `since`, closed or open, keyed
    as l0_portfolio reads live rows (exit_price, notional); the realised P&L of trades entered before it (the
    window's opening equity is the starting balance plus this); and the realised P&L of every closed trade.
    """
    conn = get_db()
    try:
        rows = [{"timestamp": r["timestamp"], "exited_at": r["exited_at"], "exit_price": r["price_exit"],
                 "pnl": r["pnl"], "notional": r["amount"]}
                for r in conn.execute("SELECT timestamp, exited_at, price_exit, pnl, amount FROM trades "
                                      "WHERE timestamp >= ? ORDER BY timestamp", (since,))]
        closed = "outcome IN ('WIN','LOSS','EXPIRED')"
        before = conn.execute(f"SELECT COALESCE(SUM(pnl), 0) FROM trades WHERE {closed} AND timestamp < ?",
                              (since,)).fetchone()[0]
        total = conn.execute(f"SELECT COALESCE(SUM(pnl), 0) FROM trades WHERE {closed}").fetchone()[0]
        return rows, float(before), float(total)
    finally:
        conn.close()


def get_portfolio_summary() -> dict:
    """Lightweight summary for risk checks during trade execution."""
    from backend.demo_config import starting_balance
    start = starting_balance()
    conn = get_db()
    try:
        open_rows = conn.execute("""
            SELECT sector, SUM(amount) AS total
            FROM trades WHERE outcome = 'OPEN'
            GROUP BY sector
        """).fetchall()

        closed_pnl_row = conn.execute("""
            SELECT COALESCE(SUM(pnl), 0) AS total
            FROM trades WHERE outcome IN ('WIN','LOSS','EXPIRED')
        """).fetchone()

        invested     = sum(r["total"] for r in open_rows)
        realized_pnl = closed_pnl_row["total"]
        cash         = start - invested + realized_pnl

        sector_exposure = {
            r["sector"]: round(r["total"] / start, 3)
            for r in open_rows
        }

        open_count = conn.execute(
            "SELECT COUNT(DISTINCT ticker) AS cnt FROM trades WHERE outcome = 'OPEN'"       # places are names (S23's adds)
        ).fetchone()["cnt"]

        return {
            "cash":                round(cash, 2),
            "open_position_count": open_count,
            "sector_exposure":     sector_exposure,
        }
    finally:
        conn.close()


# E1 part two (apex da62f9d, 2026-11-28): every live entry from this date stores entry_order_status, since every one
# goes through gate_runner_live._submit_entry, which always sets it. A row after it holding NULL means the readback
# never ran (a serving process older than the build, or an insert path that bypasses it); R163 a, 2026-11-30.
# CHECK 89 and the entry-fills card (/api/ops/entry-fills, orders.entry_no_status) count those rows.
ENTRY_STATUS_SINCE = "2026-11-28"


def insert_live_trade(row: dict) -> int:
    conn = get_db()
    try:
        cur = conn.execute("""
            INSERT INTO live_trades
              (timestamp, ticker, sector, alpaca_order_id,
               entry_price, signal_price, qty, notional, tp_price, sl_price, signal_class, entry_order_status)
            VALUES
              (:timestamp, :ticker, :sector, :alpaca_order_id,
               :entry_price, :signal_price, :qty, :notional, :tp_price, :sl_price, :signal_class, :entry_order_status)
        """, {**row, "signal_class": row.get("signal_class"), "entry_order_status": row.get("entry_order_status"),
              "signal_price": row.get("signal_price", row["entry_price"])})
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


# live_trades ids that cannot carry an entry fill, each with its reason (CHECK 89 and
# /api/ops/entry-fills list them as excepted, never as missing).
ENTRY_FILL_EXCEPTED: dict[int, str] = {
    43: "HON 2026-08-04: recorded order id has no fills (orphan id; case dropped 2026-10-12, Niclas)",
}


def record_entry_fill(trade_id: int, fill_price: float, filled_at: str) -> int:
    """
    Set entry_price to the entry order's fill (once: only while entry_filled_at is
    NULL). A row already closed has its pnl and WIN/LOSS recomputed from the fill, so
    a capture that lands after the exit (regime exit in another job, backfill) leaves
    the row consistent. Returns the rowcount (0 = already captured or no such row).
    """
    conn = get_db()
    try:
        cur = conn.execute("""
            UPDATE live_trades
            SET entry_price = ?, entry_filled_at = ?
            WHERE id = ? AND entry_filled_at IS NULL
        """, (fill_price, filled_at, trade_id))
        if cur.rowcount:
            conn.execute("""
                UPDATE live_trades
                SET pnl = ROUND((exit_price - entry_price) * qty, 2),
                    outcome = CASE WHEN ROUND((exit_price - entry_price) * qty, 2) > 0 THEN 'WIN' ELSE 'LOSS' END
                WHERE id = ? AND exit_price IS NOT NULL AND outcome IN ('WIN', 'LOSS')
            """, (trade_id,))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def correct_exit_fill(trade_id: int, old_exit_price: float, exit_price: float, exited_at: str) -> int:
    """
    Replace a closed row's exit with its order's quantity-weighted fill (2026-10-31), guarded on the old
    exit_price so a row changed since the plan is left alone; pnl and WIN/LOSS are recomputed. Found
    2026-10-31: TER row 70 and MSFT row 47 were booked at the first of two slices of one sell order
    ($4.84 together). Returns the rowcount (0 = the row no longer holds old_exit_price).
    A row booked at the quote (exit_confidence QUOTE_EXIT…) is marked RECONCILED, keeping the old text after it
    (2026-12-12: VTR row 107 took its two-slice fill, but CHECK 89 still read the QUOTE_EXIT prefix and would have
    kept its "reconcile each against the broker's fill" WARNING standing for a row already reconciled).
    """
    conn = get_db()
    try:
        cur = conn.execute("""
            UPDATE live_trades SET exit_price = ?, exited_at = ?,
                exit_confidence = CASE WHEN exit_confidence LIKE ? || '%'
                                       THEN ? || exit_confidence ELSE exit_confidence END
            WHERE id = ? AND exit_price = ? AND outcome IN ('WIN', 'LOSS')
        """, (exit_price, exited_at, QUOTE_EXIT,
              f"{RECONCILED} {datetime.now(timezone.utc).date().isoformat()} at the broker's fill "
              f"{exit_price} (was {old_exit_price}); ", trade_id, old_exit_price))
        if cur.rowcount:
            conn.execute("""
                UPDATE live_trades
                SET pnl = ROUND((exit_price - entry_price) * qty, 2),
                    outcome = CASE WHEN ROUND((exit_price - entry_price) * qty, 2) > 0 THEN 'WIN' ELSE 'LOSS' END
                WHERE id = ?
            """, (trade_id,))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


# The canonical live sample (Niclas ruling 2026-10-20). One set, defined here only: closed
# rows (WIN/LOSS/EXPIRED) entered on or after live_config live_account_since (the 2026-07-07
# paper reset; earlier rows are a different system with $15-30k positions and are never
# pooled), minus exits never corroborated against a fill (exit_confidence 'unverified', the
# 08-18 RECONCILIATION batch) and annotated non-samples. Found 2026-10-20: a probe with its
# own filter pooled the pre-reset rows and read the live/engine comparison the opposite
# way. Every statistic and analysis of live outcomes reads live_sample_rows() or this
# predicate and names LIVE_SAMPLE in its output.
LIVE_SAMPLE = ("live_sample: closed live_trades with timestamp >= live_account_since, "
               "exit_confidence != 'unverified', not annotated")
LIVE_VERIFIED_EXIT = "COALESCE(exit_confidence, 'confirmed') != 'unverified'"
# A time-stop or regime close whose own order had not filled within the readback window, booked at the quote
# (audit finding 5, R064 a, 2026-11-14). exit_confidence starts with this and names the close order; CHECK 89
# counts the rows. Such a row stays in the sample, as quote-booked closes did before.
QUOTE_EXIT = "QUOTE_EXIT"
RECONCILED = "RECONCILED"   # a QUOTE_EXIT row corrected to its broker fill (correct_exit_fill, 2026-12-12)


def live_sample_predicate() -> str:
    """SQL predicate over live_trades for the canonical sample, without its date bound."""
    return (f"outcome IN ('WIN', 'LOSS', 'EXPIRED') AND {LIVE_VERIFIED_EXIT} AND "
            + not_annotated("live_trades"))


def live_sample_since() -> str:
    from backend.live_config import get_live_config
    return get_live_config()["live_account_since"]           # no "0000": a missing start is a halt (R150 b)


def add_exception_counts(day: str, rows: list[tuple[str, str, str, int]]) -> None:
    """Add handled-exception counts to `day` (backend/exception_census.flush). rows: (site, qualname, exc_type, n)."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    try:
        conn.executemany(
            "INSERT INTO exception_census (day, site, qualname, exc_type, n, last_seen) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(day, site, qualname, exc_type) DO UPDATE SET n = n + excluded.n, last_seen = excluded.last_seen",
            [(day, site, qual, typ, n, now) for site, qual, typ, n in rows])
        conn.commit()
    finally:
        conn.close()


def exception_census_rows(since_day: str) -> list[dict]:
    """exception_census rows from since_day (New York date), newest first."""
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute(
            "SELECT day, site, qualname, exc_type, n, last_seen FROM exception_census WHERE day >= ? "
            "ORDER BY day DESC, n DESC", (since_day,)).fetchall()]
    finally:
        conn.close()

def live_sample_rows(since: str | None = None, until: str | None = None) -> list[dict]:
    """The canonical live sample: rows entered in [since, until), since defaulting to the reset."""
    since = since or live_sample_since()
    sql = f"SELECT * FROM live_trades WHERE timestamp >= ? AND {live_sample_predicate()}"
    args: tuple = (since,)
    if until:
        sql += " AND timestamp < ?"
        args += (until,)
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute(sql + " ORDER BY timestamp", args).fetchall()]
    finally:
        conn.close()


def live_trade_stats(since: str | None = None) -> dict:
    """
    Closed live-trade statistics over the canonical live sample (live_sample_rows),
    overall and per signal_class (2026-10-10), the one implementation the dashboard
    renders. since defaults to live_config live_account_since.

    by_class separates entries decided on in-session signals from the rest
    (Finding 1: 25 of 55 live entries since 07-07 were not): a win rate over all
    rows mixes three decision inputs, so the in-session figure is the one that
    describes the strategy as it now trades.
    """
    since = since or live_sample_since()
    rows = live_sample_rows(since)

    classes: dict[str, list[dict]] = {}
    for r in rows:
        classes.setdefault(r["signal_class"] or "unclassified", []).append(r)
    return {"since": since, "sample": LIVE_SAMPLE, "overall": _trade_summary(rows),
            "by_class": {k: _trade_summary(v) for k, v in sorted(classes.items())}}


def _trade_summary(rs: list[dict]) -> dict:
    """One book's closed-trade figures, the same for every book (the wallet panel renders them side by side).
    A win is a trade that ended over what was paid, whatever sold it: until 2026-12-29 one sold on time in profit (outcome EXPIRED) was
    counted as a loss, three of demo's five."""
    wins   = [r for r in rs if (r["pnl"] or 0) > 0]
    losses = [r for r in rs if (r["pnl"] or 0) <= 0]
    paid   = [(r["pnl"], r.get("amount") or (r.get("entry_price") or 0) * (r.get("qty") or 0)) for r in rs]      # live's row holds price and shares
    parts  = [p / a for p, a in paid if p is not None and a]
    gw = sum(r["pnl"] or 0 for r in wins)
    gl = abs(sum(r["pnl"] or 0 for r in losses))
    return {
        "trades":        len(rs),
        "wins":          len(wins),
        "win_rate":      round(len(wins) / len(rs), 4) if rs else None,
        "realized":      round(sum(r["pnl"] or 0 for r in rs), 2),
        "avg_win":       round(gw / len(wins), 2) if wins else None,
        "avg_loss":      round(gl / len(losses), 2) if losses else None,
        "profit_factor": round(gw / gl, 2) if gl else None,
        "a_trade":       round(sum(parts) / len(parts), 5) if parts else None,      # of what was paid
    }


# The executing gate row is written seconds before its trade (probe 2026-12-21: 6-24 s on the 10-13..10-15 rows); a
# gate row older than this is another decision, and the trade reads as unclassified.
_DEMO_ENTRY_MATCH_S = 600


def demo_trade_stats() -> dict:
    """
    Closed demo-trade statistics, overall and per signal_class, in live_trade_stats' form (2026-12-21, Niclas 12-20:
    "Det är bra om både demo och live visar samma saker i wallet modulen"), over the trades bought since demo's series began
    (cockpit.SERIES), as live's count from its reset. The older ones are kept under `before` and never added to them (Niclas
    2026-12-29: "detta är en soft reset kan man säga … De gamla affärerna arkiveras och behålls som data. De nya affärerna observeras
    mot testernas hypotes"); `tests` is what those tests gave. Demo's trades carry no signal_class: each
    is classified from its own executing gate row (same ticker, TRADE_EXECUTED, at or before the trade and within
    _DEMO_ENTRY_MATCH_S) by freshness.signal_class on that row's signal_ts. Rows before signal_ts was recorded
    (2026-10-10) or with no matching gate row are "unclassified", never counted as in_session.
    """
    from backend.cockpit import SERIES
    from backend.gate.freshness import signal_class
    conn = get_db()
    try:
        trades = [dict(r) for r in conn.execute(
            "SELECT id, ticker, timestamp, outcome, pnl, amount FROM trades "
            "WHERE outcome IN ('WIN','LOSS','EXPIRED') ORDER BY timestamp").fetchall()]
        for t in trades:
            g = conn.execute(
                "SELECT timestamp, signal_ts FROM demo_gate_history WHERE ticker = ? "
                "AND gate_decision = 'TRADE_EXECUTED' AND timestamp <= ? ORDER BY timestamp DESC LIMIT 1",
                (t["ticker"], t["timestamp"])).fetchone()
            near = g is not None and (datetime.fromisoformat(t["timestamp"])
                                      - datetime.fromisoformat(g["timestamp"])).total_seconds() <= _DEMO_ENTRY_MATCH_S
            t["signal_class"] = signal_class(g["signal_ts"], t["timestamp"]) if near and g["signal_ts"] else None
    finally:
        conn.close()
    def of(rows: list[dict]) -> dict:
        classes: dict[str, list[dict]] = {}
        for t in rows:
            classes.setdefault(t["signal_class"] or "unclassified", []).append(t)
        return {"overall": _trade_summary(rows), "by_class": {k: _trade_summary(v) for k, v in sorted(classes.items())}}
    since = SERIES["since"]
    old = [t for t in trades if t["timestamp"] < since]
    return {"since": since, **of([t for t in trades if t["timestamp"] >= since]), "tests": SERIES["tests"],
            "before": {"since": old[0]["timestamp"][:10], **of(old)} if old else None}



def update_live_trade_order_id(trade_id: int, alpaca_order_id: str) -> None:
    """
    Repoint the bracket-leg order a trade's exit checks and profit-lock
    ratchet look at (_find_filled_sell_leg, _maybe_ratchet_bracket_sl both key
    off live_trades.alpaca_order_id). Needed after re-arming protection with a
    standalone order that isn't the original entry order — e.g.
    reopen_unreconciled() + place_oco_exit() — otherwise both keep reading a
    stale, terminal parent order and the ratchet silently no-ops (warns, never
    errors) forever.
    """
    # Manual recovery kit (restored 2026-10-10, removed the same day in a6ddc08 as
    # "referenced nowhere"): run by hand with reopen_unreconciled() and
    # brokers.alpaca.place_oco_exit() when a position is still held after an
    # UNRECONCILED freeze (HON, 2026-08-10). No code calls it; an operator does.
    conn = get_db()
    try:
        conn.execute(
            "UPDATE live_trades SET alpaca_order_id = ? WHERE id = ?",
            (alpaca_order_id, trade_id),
        )
        conn.commit()
    finally:
        conn.close()

def close_live_trade(trade_id: int, exit_price: float, pnl: float,
                     outcome: str, exit_reason: str, exited_at: str,
                     exit_confidence: str | None = None) -> int:
    """
    Book an exit on an OPEN row. Returns the rowcount: 1 booked, 0 the row was
    no longer OPEN (2026-10-01). All three callers act on rows read as OPEN
    earlier in the same pass; a second exit path that booked or froze the row in
    between used to be silently overwritten — a WIN rewritten as a LOSS, or an
    UNRECONCILED freeze replaced by a booked exit. The predicate is the guard
    across processes; the tracker's _EXIT_LOCK only serialises callers in one.
    resolve_unreconciled has its own UPDATE and does not come through here.
    exit_confidence, when given, replaces the column's default (a QUOTE_EXIT booking, 2026-11-14).
    """
    conn = get_db()
    try:
        cur = conn.execute("""
            UPDATE live_trades
            SET exit_price = ?, pnl = ?, outcome = ?, exit_reason = ?, exited_at = ?,
                exit_confidence = COALESCE(?, exit_confidence)
            WHERE id = ? AND outcome = 'OPEN'
        """, (exit_price, pnl, outcome, exit_reason, exited_at, exit_confidence, trade_id))
        conn.commit()
        if cur.rowcount == 0:
            logger.warning(f"close_live_trade: trade {trade_id} is no longer OPEN — "
                           f"{exit_reason} exit at ${exit_price:.2f} ({outcome}) NOT booked")
        return cur.rowcount
    finally:
        conn.close()


def flag_session(date: str, kind: str, cause: str, source: str) -> bool:
    """Provisional session flag; the first writer of the day wins. True if newly written."""
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO session_flags (date, kind, status, cause, source, first_seen_at) "
            "VALUES (?, ?, 'provisional', ?, ?, ?)",
            (date, kind, cause, source, datetime.now(timezone.utc).isoformat()))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def finalize_session_flag(date: str, kind: str, cycles: int, expected: int,
                          live_cycles: int, live_expected: int) -> bool:
    """Fill the final ratio into an existing flag. True if a flag existed."""
    conn = get_db()
    try:
        cur = conn.execute(
            "UPDATE session_flags SET status = 'final', cycles = ?, expected = ?, live_cycles = ?, "
            "live_expected = ?, finalized_at = ? WHERE date = ? AND kind = ?",
            (cycles, expected, live_cycles, live_expected,
             datetime.now(timezone.utc).isoformat(), date, kind))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_session_flags(since: str, until: str | None = None) -> list[dict]:
    """Session flags in [since, until). A failed read raises (2026-12-07, 6b): until then any OperationalError read
    as "no flags", so the weekly report showed a partial week as full and cycle_watch finalized nothing. init_db has
    created the table since 10-03, so "not created yet" is no longer a case to catch."""
    conn = get_db()
    try:
        q = "SELECT * FROM session_flags WHERE date >= ?" + (" AND date < ?" if until else "") + " ORDER BY date"
        return [dict(r) for r in conn.execute(q, (since, until) if until else (since,)).fetchall()]
    finally:
        conn.close()


def insert_m4_reset(book: str, rule: str, equity: float, peak: float, drawdown: float, reason: str,
                    host_commit: str, host_dirty: bool) -> dict:
    """Append one M4 reset (R174 a) and return it as stored."""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    try:
        cur = conn.execute("INSERT INTO m4_resets (book, reset_at, rule, equity, peak, drawdown, reason, host_commit, "
                           "host_dirty) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (book, now, rule, equity, peak, drawdown, reason, host_commit, int(bool(host_dirty))))
        conn.commit()
        return dict(conn.execute("SELECT * FROM m4_resets WHERE id = ?", (cur.lastrowid,)).fetchone())
    finally:
        conn.close()


def latest_m4_reset(book: str) -> dict | None:
    """The book's newest M4 reset, the drawdown's window start; None before the first."""
    conn = get_db()
    try:
        r = conn.execute("SELECT * FROM m4_resets WHERE book = ? ORDER BY reset_at DESC, id DESC LIMIT 1",
                         (book,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def latest_guard_lift(book: str) -> dict | None:
    """The newest row a person lifted the book's last stop with (R242 c), from which the highest is counted anew; None before the first.
    A row of rule 1's own, a person's or the system's, never moves it."""
    conn = get_db()
    try:
        r = conn.execute("SELECT * FROM m4_resets WHERE book = ? AND rule = 'drawdown_guard' ORDER BY reset_at DESC, id DESC LIMIT 1", (book,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def list_m4_resets() -> list[dict]:
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM m4_resets ORDER BY reset_at DESC, id DESC").fetchall()]
    finally:
        conn.close()


def stamp_job_run(job: str, phase: str, outcome: str | None = None) -> None:
    """Record a scheduled job's start ("start") or end ("end", with outcome) in job_runs."""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    try:
        if phase == "start":
            conn.execute("INSERT INTO job_runs (job, started_at) VALUES (?, ?) "
                         "ON CONFLICT(job) DO UPDATE SET started_at = excluded.started_at, "
                         "finished_at = NULL, outcome = NULL", (job, now))
        else:
            conn.execute("UPDATE job_runs SET finished_at = ?, outcome = ? WHERE job = ?",
                         (now, outcome, job))
        conn.commit()
    finally:
        conn.close()


def get_job_runs() -> list[dict]:
    """Every job_runs row (one per job: its last start, finish and outcome)."""
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM job_runs ORDER BY job").fetchall()]
    finally:
        conn.close()


def insert_weekly_snapshot(week: str, payload: dict) -> bool:
    """Store one week's report facts (weekly_report_snapshots). True when written,
    False when the week already has a row: the first send's facts are the record."""
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO weekly_report_snapshots (week, written_at, payload) VALUES (?, ?, ?)",
            (week, datetime.now(timezone.utc).isoformat(), json.dumps(payload, sort_keys=True, default=str)))
        conn.commit()
        return cur.rowcount == 1
    finally:
        conn.close()


def get_weekly_snapshot(week: str) -> dict | None:
    conn = get_db()
    try:
        r = conn.execute("SELECT week, written_at, payload FROM weekly_report_snapshots WHERE week = ?",
                         (week,)).fetchone()
        return {"week": r["week"], "written_at": r["written_at"], "payload": json.loads(r["payload"])} if r else None
    finally:
        conn.close()


def record_config_changes(file: str, source: str, old: dict | None, new: dict) -> int:
    """One config_changes row per key whose value differs between `old` (None: no readable file) and `new`;
    a write that changes nothing records nothing. Returns the rows written."""
    old = old or {}
    keys = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
    if not keys:
        return 0
    ts = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    try:
        conn.executemany(
            "INSERT INTO config_changes (ts, file, source, key, old, new) VALUES (?, ?, ?, ?, ?, ?)",
            [(ts, file, source, k, json.dumps(old[k]) if k in old else None,
              json.dumps(new[k]) if k in new else None) for k in keys])
        conn.commit()
        return len(keys)
    finally:
        conn.close()


def get_config_changes(limit: int = 20, since: str | None = None) -> list[dict]:
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT ts, file, source, key, old, new FROM config_changes WHERE ts >= ? ORDER BY id DESC LIMIT ?",       # not by ts: the host's clock steps back
            (since or "", limit)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def set_alert_latch(key: str) -> bool:
    """
    Persisted one-shot alert dedup — survives process restarts, unlike a
    module-level set() (2026-08-07: uvicorn --reload cleared _untracked_alerted
    mid-incident and re-sent an already-latched alert; a plain in-memory set
    can't tell a real recurrence from a redeploy). Returns True if the latch
    was newly set (caller should alert), False if it was already set.
    """
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO alert_latches (key, set_at) VALUES (?, ?)",
            (key, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def clear_alert_latch(key: str) -> None:
    """Release a latch set by set_alert_latch() so a future recurrence re-alerts."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM alert_latches WHERE key = ?", (key,))
        conn.commit()
    finally:
        conn.close()


def get_alert_latch_age_hours(key: str) -> float | None:
    """
    Hours since `key` was first latched (set_alert_latch's `set_at`), or
    None if no latch is currently set. 2026-09-10, added for the
    exit_in_progress staleness cap: the persisted `set_at` is what makes
    this survive a process restart, same reasoning as set_alert_latch's own
    docstring — a caller using this to bound a retry loop must not have
    that bound reset to zero by the exact event (a restart) most likely to
    happen while something is stuck.
    """
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT set_at FROM alert_latches WHERE key = ?", (key,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    set_at = datetime.fromisoformat(row["set_at"])
    return (datetime.now(timezone.utc) - set_at).total_seconds() / 3600.0


def clear_alert_latches_except(prefix: str, keep_keys: set[str]) -> None:
    """
    Release all latches under `prefix` (e.g. "untracked:") not in keep_keys —
    the persisted equivalent of set.intersection_update(), for latch families
    keyed per-ticker/per-item rather than a single fixed key.
    """
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT key FROM alert_latches WHERE key LIKE ?", (f"{prefix}%",)
        ).fetchall()
        stale = [r["key"] for r in rows if r["key"] not in keep_keys]
        if stale:
            conn.executemany("DELETE FROM alert_latches WHERE key = ?", [(k,) for k in stale])
            conn.commit()
    finally:
        conn.close()


def mark_live_trade_unreconciled(trade_id: int, note: str) -> int:
    """
    Position vanished from the broker with no fill, order, or activity record
    to explain it (distinct from a normal SL/TP/time exit). Freezes the trade
    out of get_open_live_trades() polling — no exit_price/pnl is fabricated —
    until a human or a confirmed broker record resolves it.

    Freezes an OPEN row only and returns the rowcount: 1 frozen, 0 the row was
    no longer OPEN (2026-10-02, the mirror of close_live_trade's guard). The
    callers act on rows read as OPEN earlier in the pass; without the predicate
    a freeze could overwrite an exit another process had just booked, and its
    alert would report a position that was already accounted for.
    """
    from datetime import datetime, timezone
    conn = get_db()
    try:
        cur = conn.execute("""
            UPDATE live_trades
            SET outcome = 'UNRECONCILED', exit_reason = ?, exited_at = ?
            WHERE id = ? AND outcome = 'OPEN'
        """, (note, datetime.now(timezone.utc).isoformat(), trade_id))
        conn.commit()
        if cur.rowcount == 0:
            logger.warning(f"mark_live_trade_unreconciled: trade {trade_id} is no longer OPEN — "
                           f"freeze NOT applied ({note[:120]})")
        return cur.rowcount
    finally:
        conn.close()


def get_unreconciled_live_trades() -> list[dict]:
    """
    Trades frozen by mark_live_trade_unreconciled() and not yet resolved.
    The live gate must refuse all new entries while this is non-empty — see
    gate_runner_live.run() (CHECK 66). A day-boundary equity reset or the
    broker quietly restoring a wiped position must not be able to release
    the halt on its own; only resolve_unreconciled() can.
    """
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT * FROM live_trades WHERE outcome = 'UNRECONCILED' ORDER BY timestamp ASC
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def resolve_unreconciled(trade_id: int, resolution: str, evidence: str,
                          exit_price: float | None = None) -> None:
    """
    Close out an UNRECONCILED trade. Two paths:

    - resolution="CONFIRMED_EXIT": a broker record (order, activity, or Alpaca
      support confirmation) surfaced the real fill. exit_price is required;
      pnl and outcome (WIN/LOSS) are computed from it same as a normal exit.
    - resolution="WRITTEN_OFF": no broker record ever surfaced; Alpaca support
      confirmed the wipe (or it's being written off after investigation).
      Books the full position value as lost. exit_price is not used.

    Both paths assume the trade actually ended. If the position turns out to
    still be held at the broker — a snapshot omission that self-corrected
    rather than a real exit or a real loss — use reopen_unreconciled()
    instead; forcing that case through either path here fabricates an exit
    that never happened (see the 2026-08-06/07 HON incident, CHECK 66).

    `evidence` must be non-empty and is appended verbatim to exit_reason — this
    is the human sign-off trail; there is no other way for a trade to leave
    the UNRECONCILED state, and CHECK 66 will keep flagging until one of these
    is called. `outcome` is deliberately never WIN/LOSS/EXPIRED for a written-off
    trade so it can't be silently binned into win-rate/cooloff stats alongside
    real exits — see WRITTEN_OFF handling in downstream `outcome` consumers.
    """
    if not evidence:
        raise ValueError("resolve_unreconciled requires non-empty evidence")
    if resolution not in ("CONFIRMED_EXIT", "WRITTEN_OFF"):
        raise ValueError(f"resolution must be CONFIRMED_EXIT or WRITTEN_OFF, got {resolution!r}")

    from datetime import datetime, timezone
    conn = get_db()
    try:
        row = conn.execute("SELECT entry_price, qty FROM live_trades WHERE id = ?",
                            (trade_id,)).fetchone()
        if row is None:
            raise ValueError(f"no live_trades row with id={trade_id}")
        entry_price, qty = row["entry_price"], row["qty"]

        exited_at = datetime.now(timezone.utc).isoformat()
        note = f"[{resolution}] {evidence}"

        if resolution == "CONFIRMED_EXIT":
            if exit_price is None:
                raise ValueError("CONFIRMED_EXIT requires exit_price")
            pnl     = round((exit_price - entry_price) * qty, 2)
            outcome = "WIN" if pnl > 0 else "LOSS"
        else:
            exit_price = 0.0
            pnl         = round(-entry_price * qty, 2)
            outcome     = "WRITTEN_OFF"

        conn.execute("""
            UPDATE live_trades
            SET outcome = ?, exit_price = ?, pnl = ?, exit_reason = ?, exited_at = ?
            WHERE id = ?
        """, (outcome, exit_price, pnl, note, exited_at, trade_id))
        conn.commit()
    finally:
        conn.close()


def reopen_unreconciled(trade_id: int, evidence: str) -> None:
    """
    Release an UNRECONCILED trade back to normal open-position management
    because the position was confirmed still held at the broker, matching
    what it should be — the freeze was a reporting-layer false alarm, not a
    real exit or a real loss. Unlike resolve_unreconciled(), this does not
    fabricate an exit_price/pnl: it clears them (they were never real to
    begin with — see the fabricated -$4.04 fallback in the HON incident)
    and restores outcome='OPEN' so get_open_live_trades()/live_trades_tracker
    resume normal TP/SL/peak-price management on it, and CHECK 66 stops
    flagging it.

    `evidence` must be non-empty — same sign-off discipline as
    resolve_unreconciled(): what confirmed the position is still genuinely
    held (e.g. "Alpaca account/positions snapshot checked <date>, HON shown
    at qty/entry matching live_trades row, portfolio-history never showed a
    gap") and by whom.
    """
    if not evidence:
        raise ValueError("reopen_unreconciled requires non-empty evidence")

    conn = get_db()
    try:
        row = conn.execute("SELECT outcome FROM live_trades WHERE id = ?",
                            (trade_id,)).fetchone()
        if row is None:
            raise ValueError(f"no live_trades row with id={trade_id}")
        if row["outcome"] != "UNRECONCILED":
            raise ValueError(
                f"live_trades id={trade_id} outcome is {row['outcome']!r}, not UNRECONCILED"
            )

        note = f"[REOPENED — confirmed still held] {evidence}"
        conn.execute("""
            UPDATE live_trades
            SET outcome = 'OPEN', exit_price = NULL, pnl = NULL,
                exit_reason = ?, exited_at = NULL
            WHERE id = ?
        """, (note, trade_id))
        conn.commit()
    finally:
        conn.close()


def get_open_live_trades() -> list[dict]:
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT * FROM live_trades WHERE outcome = 'OPEN' ORDER BY timestamp ASC
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_live_trades_exited_since(cutoff_iso: str) -> list[dict]:
    """Live trades with a booked exit (pnl IS NOT NULL) at or after cutoff_iso.
    Excludes UNRECONCILED rows — those have no booked pnl by design (no
    fabricated exit), so the NOT NULL filter drops them naturally rather than
    requiring an explicit outcome exclusion."""
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT * FROM live_trades
            WHERE exited_at >= ? AND pnl IS NOT NULL
            ORDER BY exited_at ASC
        """, (cutoff_iso,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_all_live_trades() -> list[dict]:
    conn = get_db()
    try:
        rows = conn.execute("""
            SELECT * FROM live_trades ORDER BY timestamp DESC
        """).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# The gate's rows, the market's and the schema have a file each since 2026-12-27 (R228 a): this one had grown longer than one read shows, and
# what stood in the part nobody read was missed. Their names are given on here, so every `from backend.db import x` stands. Last in the file,
# since each of them asks this module for its connection.
from backend.db_gate import (  # noqa: E402, F401
    _NEWS_ANSWER,
    _REVIEW_ANSWER,
    _SENTIMENT_ANSWER,
    _SLOT_COLUMNS,
    BROKER_REREAD_RESOLUTIONS,
    BROKER_UNKNOWN_OPEN,
    GATE_JOB,
    _gate_funnel_counts,
    _ticker_gate_fails,
    earlier_cycle_errors,
    finish_gate_cycle,
    get_broker_unknown_rows,
    get_demo_gate_funnel_counts,
    get_demo_gate_history,
    get_l3_score_candidates,
    get_live_gate_funnel_counts,
    get_live_gate_history,
    get_live_ticker_gate_fails,
    get_news_answers,
    get_recently_failed_live_tickers,
    get_recently_failed_tickers,
    get_review_answers,
    get_sentiment_answers,
    get_ticker_gate_fails,
    insert_demo_gate_result,
    insert_gate_cycle,
    insert_live_gate_result,
    insert_news_answer,
    insert_review_answer,
    insert_sentiment_answer,
    l3_refused,
    prune_signals,
    resolve_broker_unknown,
    set_broker_reread,
    todays_or_the_last,
)
from backend.db_market import (  # noqa: E402, F401
    _PRICE_POLL,
    _SIGNAL,
    _SIGNAL_LATER,
    PCR_HISTORY_TABLES,
    SECTOR_SCORE_MAX_SESSIONS,
    _sector_score_floor,
    count_sector_posterior_history,
    get_existing_snapshot_dates,
    get_existing_ticker_history_dates,
    get_latest_sector_scores,
    get_pcr_history,
    get_prev_ticker_prices,
    get_price_polls,
    get_sector_history,
    get_sector_posteriors,
    get_sector_posteriors_asof,
    get_sector_score,
    get_ticker_daily_scores,
    get_ticker_thresholds,
    get_watchlist,
    get_yesterday_sector_avg_scores,
    get_yesterday_ticker_scores,
    insert_pcr_alpaca_observation,
    insert_pcr_observation,
    insert_price_poll,
    insert_sector_posterior_history,
    insert_sector_snapshots,
    insert_signals,
    insert_ticker_history,
    latest_signals,
    pcr_rows_by_day,
    persist_session_posteriors,
    prev_signals_by_ticker,
    prune_sector_snapshots,
    prune_watchlist_auto,
    remove_watchlist,
    save_ticker_thresholds,
    sector_posteriors_written_at,
    upsert_watchlist,
)
from backend.db_schema import (  # noqa: E402, F401
    GATE_COLUMN_RENAMES,
    GATE_COLUMN_TABLES,
    LIVE_OPEN_TICKER_INDEX,
    _add_column_if_missing,
    _rename_gate_columns,
    init_db,
)
