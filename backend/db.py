import json
import os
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


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """Add a column unless it exists. Runs inside init_db's one migration transaction and does not commit (2026-12-03,
    R175 a). Only "duplicate column name" is the expected no-op. Any other error (no such table, a locked or full
    disk) raises to init_db, which rolls every migration of that start back. Until 12-03 each column committed on
    its own, one disk sync per migration ever added (73 on a fresh DB, 9.5 s on /tmp), and every OperationalError
    was swallowed as "already exists"."""
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        logger.info(f"DB migration: adding {table}.{column}")
    except sqlite3.OperationalError as e:
        if "duplicate column name" not in str(e):
            raise


LIVE_OPEN_TICKER_INDEX = "ux_live_trades_held_ticker"


# Lock labels phase 3 (2026-11-07): gate columns take the names lock_codes derives, l<n>_<lock>_<what>
# (vault raw/notes/2026-10/2026-10-31-apex-lock-labels-phase3-plan.md, Columns; ruled 2026-10-26/31). init_db renames
# them in place before any _add_column_if_missing runs, so a database still on the old names is renamed, never given
# a second, empty column under the new name; a fresh one is created with the new names.
GATE_COLUMN_RENAMES = {
    "lock1_pass":            "l3_score_pass",
    "lock2_pass":            "l4_sentiment_pass",
    "lock_leading_pass":     "l5_positioning_pass",
    "lock3_pass":            "l6_review_pass",
    "lock_leading_checks":   "l5_positioning_checks",
    "l2_summary":            "l4_sentiment_summary",
    "lock3_sentiment_score": "l4_sentiment_score",
    "lock3_conviction":      "l4_sentiment_conviction",
    "macro_reason":          "l1_eligibility_reason",
    "lock3_reasoning":       "decision_reason",
}
GATE_COLUMN_TABLES = ("live_gate_history", "demo_gate_history", "signals")


def _rename_gate_columns(conn: sqlite3.Connection) -> list[str]:
    """Rename every old gate column that is present, in one transaction. A table holding both the old and the new
    name raises: one of them was added by a start that skipped the rename, and which holds the rows is not ours to
    guess. Returns the renames done, as table.old -> new.

    A savepoint, not `with conn:` (2026-12-03, R175 a): `with conn:` committed on exit, which inside init_db's one
    migration transaction ended that transaction early, so every migration after it committed on its own again and a
    failure could not roll them back (found by test_init_db_one_transaction). Alone, the savepoint is its own
    transaction; inside init_db's, it is part of it."""
    done = []
    conn.execute("SAVEPOINT rename_gate_columns")
    try:
        for table in GATE_COLUMN_TABLES:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            for old, new in GATE_COLUMN_RENAMES.items():
                if old in cols and new in cols:
                    raise RuntimeError(f"{table} has both {old} and {new}: resolve by hand before starting")
                if old in cols:
                    conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
                    done.append(f"{table}.{old} -> {new}")
    except BaseException:
        conn.execute("ROLLBACK TO rename_gate_columns")
        conn.execute("RELEASE rename_gate_columns")
        raise
    conn.execute("RELEASE rename_gate_columns")
    for d in done:
        logger.info(f"DB migration: renamed {d}")
    return done


def init_db(allow_production: bool = False) -> None:
    """Create the schema and run every migration (`_add_column_if_missing`, the gate column renames).

    On the production database this runs only at the backend's start (`backend/main.py`, allow_production=True)
    or when the operator sets APEX_ALLOW_PRODUCTION_MIGRATION=1 for a script that migrates on purpose; anything
    else raises before a connection opens. Founding case (2026-11-28): a read-only probe of sector_transitions,
    run outside pytest, called init_db() and E1's migration added live_trades.entry_order_status to data/apex.db
    ahead of the backend's start. Niclas: "Ett mer hållbart skydd är att migreringen bara körs när backend
    startar, eller kräver en uttrycklig flagga" (vault apex-moc OT-apex-113)."""
    if (not allow_production and os.environ.get(PRODUCTION_MIGRATION_ENV) != "1"
            and Path(DB_PATH).resolve() == Path(PRODUCTION_DB_PATH).resolve()):
        raise RuntimeError(
            f"init_db would create or migrate the production schema ({DB_PATH}); only the backend's start does that. "
            f"A script that reads the database opens it as it is (sqlite3 mode=ro); one that migrates on purpose runs "
            f"with {PRODUCTION_MIGRATION_ENV}=1")
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = get_db()
    try:
        # The base schema in one transaction too (2026-12-03, R175 a): executescript runs each statement on its own
        # otherwise, one disk sync per table, index and trigger (5.2 s of a fresh DB's start after the migrations
        # moved into one). The BEGIN stays open until the commit below.
        conn.executescript("""
            BEGIN;
            CREATE TABLE IF NOT EXISTS signals (
                id              INTEGER PRIMARY KEY,
                timestamp       TEXT NOT NULL,
                ticker          TEXT NOT NULL,
                sector          TEXT NOT NULL,
                price           REAL,
                ma20            REAL,
                rsi             REAL,
                volume          INTEGER,
                avg_vol_30d     REAL,
                volume_ratio    REAL,
                signal_score    REAL,
                momentum_score  REAL,
                volume_score    REAL,
                ev              REAL,
                kelly_size      REAL
            );

            CREATE TABLE IF NOT EXISTS trades (
                id                    INTEGER PRIMARY KEY,
                timestamp             TEXT NOT NULL,
                ticker                TEXT NOT NULL,
                sector                TEXT NOT NULL,
                action                TEXT NOT NULL,
                price                 REAL,
                shares                REAL,
                amount                REAL,
                signal_score          REAL,
                sentiment_score       REAL,
                claude_confidence     REAL,
                claude_reasoning      TEXT,
                outcome               TEXT DEFAULT 'OPEN',
                pnl                   REAL
            );

            CREATE TABLE IF NOT EXISTS news (
                id           INTEGER PRIMARY KEY,
                timestamp    TEXT NOT NULL,
                ticker       TEXT NOT NULL,
                headline     TEXT,
                source       TEXT,
                published_at TEXT,
                url          TEXT
            );

            CREATE TABLE IF NOT EXISTS live_trades (
                id              INTEGER PRIMARY KEY,
                timestamp       TEXT NOT NULL,
                ticker          TEXT NOT NULL,
                sector          TEXT NOT NULL,
                alpaca_order_id TEXT NOT NULL,
                entry_price     REAL,
                qty             REAL,
                notional        REAL,
                tp_price        REAL,
                sl_price        REAL,
                outcome         TEXT DEFAULT 'OPEN',
                exit_price      REAL,
                pnl             REAL,
                exited_at       TEXT,
                exit_reason     TEXT
            );

            CREATE TABLE IF NOT EXISTS live_gate_history (
                id              INTEGER PRIMARY KEY,
                timestamp       TEXT NOT NULL,
                ticker          TEXT NOT NULL,
                sector          TEXT NOT NULL,
                signal_score    REAL,
                l3_score_pass      INTEGER DEFAULT 0,
                l4_sentiment_pass      INTEGER DEFAULT 0,
                l6_review_pass      INTEGER DEFAULT 0,
                gate_decision   TEXT,
                decision_reason TEXT,
                alpaca_order_id TEXT
            );

            CREATE TABLE IF NOT EXISTS demo_gate_history (
                id                  INTEGER PRIMARY KEY,
                timestamp           TEXT NOT NULL,
                ticker              TEXT NOT NULL,
                sector              TEXT NOT NULL,
                signal_score        REAL,
                l3_score_pass          INTEGER DEFAULT 0,
                l4_sentiment_pass          INTEGER DEFAULT 0,
                l5_positioning_pass   INTEGER DEFAULT 0,
                l5_positioning_checks TEXT,
                l6_review_pass          INTEGER DEFAULT 0,
                gate_decision       TEXT,
                decision_reason     TEXT,
                l4_sentiment_summary          TEXT,
                l1_eligibility_reason        TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_signals_ticker    ON signals(ticker);
            CREATE INDEX IF NOT EXISTS idx_signals_sector    ON signals(sector);
            CREATE INDEX IF NOT EXISTS idx_signals_timestamp ON signals(timestamp DESC);
            CREATE INDEX IF NOT EXISTS idx_trades_ticker     ON trades(ticker);
            CREATE INDEX IF NOT EXISTS idx_news_ticker       ON news(ticker);
            CREATE INDEX IF NOT EXISTS idx_live_gate_ts      ON live_gate_history(timestamp DESC);
            CREATE INDEX IF NOT EXISTS idx_live_trades_ticker ON live_trades(ticker);
            CREATE INDEX IF NOT EXISTS idx_live_trades_outcome ON live_trades(outcome);

            CREATE TABLE IF NOT EXISTS sector_snapshots (
                id           INTEGER PRIMARY KEY,
                timestamp    TEXT NOT NULL,
                sector       TEXT NOT NULL,
                avg_score    REAL NOT NULL,
                top_ticker   TEXT,
                top_score    REAL,
                ticker_count INTEGER
            );

            CREATE INDEX IF NOT EXISTS idx_sector_snap_ts     ON sector_snapshots(timestamp DESC);
            CREATE INDEX IF NOT EXISTS idx_sector_snap_sector ON sector_snapshots(sector);

            CREATE TABLE IF NOT EXISTS watchlist (
                ticker    TEXT PRIMARY KEY,
                sector    TEXT NOT NULL,
                added_at  TEXT NOT NULL,
                source    TEXT NOT NULL DEFAULT 'auto'
            );

            CREATE TABLE IF NOT EXISTS ticker_history (
                ticker       TEXT NOT NULL,
                sector       TEXT NOT NULL,
                day          TEXT NOT NULL,
                signal_score REAL NOT NULL,
                PRIMARY KEY (ticker, day)
            );

            CREATE INDEX IF NOT EXISTS idx_ticker_hist_sector ON ticker_history(sector);
            CREATE INDEX IF NOT EXISTS idx_ticker_hist_day    ON ticker_history(day DESC);

            CREATE TABLE IF NOT EXISTS sector_posteriors (
                sector      TEXT PRIMARY KEY,
                posterior   REAL NOT NULL,
                updated_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sector_posterior_history (
                date        TEXT NOT NULL,
                sector      TEXT NOT NULL,
                posterior   REAL NOT NULL,
                written_at  TEXT,               -- UTC ISO; NULL on rows older than the 2026-09-16 migration
                PRIMARY KEY (date, sector)
            );

            -- Evidentiary tags on trade rows that later analysis must be able to filter
            -- (e.g. an entry taken on a posterior later withdrawn by replay). Never used
            -- to alter the trade — annotating is reversible, an artificial close is not.
            CREATE TABLE IF NOT EXISTS trade_annotations (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_table  TEXT NOT NULL,      -- 'trades' | 'live_trades'
                trade_id     INTEGER NOT NULL,
                tag          TEXT NOT NULL,      -- machine-readable, e.g. 'superseded_posterior'
                note         TEXT,
                created_at   TEXT NOT NULL,
                UNIQUE (trade_table, trade_id, tag)
            );

            CREATE TABLE IF NOT EXISTS lock4_pcr_history (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker         TEXT    NOT NULL,
                date           TEXT    NOT NULL,
                pcr            REAL    NOT NULL,
                expiry_1       TEXT,
                expiry_2       TEXT,
                call_oi        INTEGER,
                put_oi         INTEGER,
                is_dislocation INTEGER NOT NULL DEFAULT 0,
                UNIQUE (ticker, date)
            );

            CREATE INDEX IF NOT EXISTS idx_pcr_ticker_date ON lock4_pcr_history(ticker, date DESC);

            -- Alpaca's put/call open interest, collected beside lock4_pcr_history's yfinance rows since 2026-11-23
            -- (R126). Alpaca decides from 2026-12-28 (R237 a), so the PCR baseline reads here; both go on being
            -- collected, for the review of the sources. oi_date is Alpaca's open_interest_date: a comparison pairs
            -- readings by it, not by the run's date.
            CREATE TABLE IF NOT EXISTS pcr_history_alpaca (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker         TEXT    NOT NULL,
                date           TEXT    NOT NULL,
                oi_date        TEXT,
                pcr            REAL    NOT NULL,
                expiry_1       TEXT,
                expiry_2       TEXT,
                call_oi        INTEGER,
                put_oi         INTEGER,
                is_dislocation INTEGER NOT NULL DEFAULT 0,
                UNIQUE (ticker, date)
            );

            CREATE TABLE IF NOT EXISTS alert_latches (
                key    TEXT PRIMARY KEY,
                set_at TEXT NOT NULL
            );

            -- One row per scheduled job: when its last run started and ended
            -- (2026-10-03). Gate history is not proof of life — a cycle with no
            -- L3 SCORE candidates or a live halt writes no row — so the off-process
            -- cycle watch (scripts/cycle_watch.py) reads this instead.
            -- Sessions whose results must not be read as a normal trading day
            -- (2026-10-03, after 10-02 ran 8/19 cycles). Written outside the backend
            -- by scripts/cycle_watch.py: provisional when a gate job first goes
            -- stale, final (cycles/expected) on its first run after the close.
            -- CHECK 85 reconciles these rows against computed coverage.
            CREATE TABLE IF NOT EXISTS session_flags (
                date          TEXT NOT NULL,
                kind          TEXT NOT NULL,
                status        TEXT NOT NULL,
                cause         TEXT NOT NULL,
                source        TEXT NOT NULL,
                cycles        INTEGER,
                expected      INTEGER,
                live_cycles   INTEGER,
                live_expected INTEGER,
                first_seen_at TEXT NOT NULL,
                finalized_at  TEXT,
                PRIMARY KEY (date, kind)
            );

            -- One row per gate cycle, scheduled or manual (2026-10-04). Gate rows
            -- only exist for cycles that evaluated or skipped a candidate, so a quiet
            -- or halted cycle left nothing to count and coverage read low; job_runs
            -- keeps only the latest start. audit/gate_cycles.py counts trigger =
            -- 'scheduler' rows from GATE_CYCLES_FROM on. reason is the runner's own
            -- account of why the cycle ended (backend/gate/cycle.py).
            CREATE TABLE IF NOT EXISTS gate_cycles (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                job         TEXT NOT NULL,
                trigger     TEXT NOT NULL,
                started_at  TEXT NOT NULL,
                finished_at TEXT,
                outcome     TEXT,
                reason      TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_gate_cycles_start ON gate_cycles(started_at);

            -- One row a poll (R235 a and R233 a, 2026-12-23; backend/data/two_sources.py): what each source gave, and how far our own
            -- names stood apart when read from both. beside NULL: not laid side by side (cause says why, or Alpaca is asked first).
            -- first_same: of the first 14 of demo's order; NULL before any closes are stored. Never pruned.
            CREATE TABLE IF NOT EXISTS price_polls (
                at           TEXT PRIMARY KEY,
                source       TEXT NOT NULL,
                names        INTEGER,
                scored       INTEGER,
                added        INTEGER,
                added_scored INTEGER,
                put_back     INTEGER,
                lacking      INTEGER,
                beside       INTEGER,
                first_same   INTEGER,
                other_side   INTEGER,
                price_apart  REAL,
                score_apart  REAL,
                cause        TEXT
            );

            -- One row a question L4 SENTIMENT asked (R243 a, 2026-12-25; backend/gate/l4_sentiment.py): the whole question, so that another
            -- form can be asked of the same days, the answer, and what each source gave. yahoo and seeking_alpha: titles given, NULL when the
            -- source did not answer. score NULL: no answer that could be used. Never pruned.
            CREATE TABLE IF NOT EXISTS sentiment_answers (
                id             INTEGER PRIMARY KEY,
                at             TEXT NOT NULL,
                ticker         TEXT NOT NULL,
                form           TEXT NOT NULL,
                question       TEXT NOT NULL,
                analysts       INTEGER,
                short_interest REAL,
                alpaca         INTEGER,
                yahoo          INTEGER,
                seeking_alpha  INTEGER,
                score          REAL,
                conviction     TEXT,
                sentiment      TEXT,
                summary        TEXT,
                key_themes     TEXT,
                model          TEXT,
                seconds        REAL,
                tokens_in      INTEGER,
                tokens_out     INTEGER
            );
            CREATE TABLE IF NOT EXISTS news_answers (
                id             INTEGER PRIMARY KEY,
                at             TEXT NOT NULL,
                ticker         TEXT NOT NULL,
                form           TEXT NOT NULL,
                question       TEXT,
                alpaca         INTEGER,
                yahoo          INTEGER,
                seeking_alpha  INTEGER,
                items          TEXT,
                about          INTEGER,
                score          REAL,
                bad            INTEGER,
                sentence       TEXT,
                model          TEXT,
                seconds        REAL,
                tokens_in      INTEGER,
                tokens_out     INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_sentiment_answers_at ON sentiment_answers(at);
            CREATE TABLE IF NOT EXISTS review_answers (
                id             INTEGER PRIMARY KEY,
                at             TEXT NOT NULL,
                cycle          TEXT,
                book           TEXT NOT NULL,
                ticker         TEXT NOT NULL,
                sector         TEXT,
                price          REAL,
                form           TEXT NOT NULL,
                question       TEXT NOT NULL,
                passed         INTEGER,
                room           TEXT,
                decision       TEXT,
                confidence     REAL,
                size           REAL,
                reasoning      TEXT,
                bought         INTEGER NOT NULL,
                settled        INTEGER,
                rule           TEXT,
                model          TEXT,
                seconds        REAL,
                tokens_in      INTEGER,
                tokens_out     INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_review_answers_at ON review_answers(at);

            CREATE TABLE IF NOT EXISTS job_runs (
                job         TEXT PRIMARY KEY,
                started_at  TEXT NOT NULL,
                finished_at TEXT,
                outcome     TEXT
            );

            -- weekly_report_snapshots: what each sent weekly report stood on that the DB
            -- cannot recompute later (optimizer result, noise floor, thresholds as they
            -- stood, commentary, serving commit). One row per ISO week, never overwritten.
            CREATE TABLE IF NOT EXISTS weekly_report_snapshots (
                week        TEXT PRIMARY KEY,
                written_at  TEXT NOT NULL,
                payload     TEXT NOT NULL
            );

            -- Append-only record of every live stop ratchet (ruling Niclas 2026-10-21). The broker
            -- keeps replaced orders only for its retention window and live_trades.sl_price keeps
            -- the original stop, so without this the ratchet history is lost. Written by
            -- live_trades_tracker._maybe_ratchet_bracket_sl after a confirmed move; read by
            -- audit CHECK 93 (every TSL exit entered after the first row has its moves here).
            -- The triggers refuse UPDATE and DELETE.
            CREATE TABLE IF NOT EXISTS stop_ratchet_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id    INTEGER NOT NULL,
                ticker      TEXT    NOT NULL,
                moved_at    TEXT    NOT NULL,    -- UTC ISO
                old_stop    REAL,
                new_stop    REAL    NOT NULL,
                peak        REAL    NOT NULL,
                old_leg_id  TEXT,
                new_leg_id  TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_stop_ratchet_trade ON stop_ratchet_log(trade_id, moved_at);

            CREATE TRIGGER IF NOT EXISTS stop_ratchet_log_no_update BEFORE UPDATE ON stop_ratchet_log
            BEGIN SELECT RAISE(ABORT, 'stop_ratchet_log is append-only'); END;

            CREATE TRIGGER IF NOT EXISTS stop_ratchet_log_no_delete BEFORE DELETE ON stop_ratchet_log
            BEGIN SELECT RAISE(ABORT, 'stop_ratchet_log is append-only'); END;

            -- M4 drawdown resets (R174 a, built 2026-12-07; vault raw/notes/2026-12/2026-12-03-apex-m4-reset-button-prep.md).
            -- One row per lift of M4 rule 1 (the drawdown) in one book: by a person, or by the system after five sessions
            -- (l0_portfolio.lift_if_due, since 2026-12-28; its reason says so). A row whose rule is drawdown_guard is a person's lift
            -- of the last stop (R242 c), and the only kind that moves the highest it counts from. The values are computed at the moment of the
            -- lift, never typed; the reason is required. The newest row is the drawdown's window
            -- start: its equity is the new peak and only trades closed after reset_at fold in. Rules 2 and 3 never
            -- read it (an expectancy halt clears only through a ruling). host_commit
            -- is the commit the serving process loaded at its start (main.CODE_IDENTITY), not HEAD. Append-only.
            CREATE TABLE IF NOT EXISTS m4_resets (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                book        TEXT    NOT NULL CHECK (book IN ('live', 'demo')),
                reset_at    TEXT    NOT NULL,    -- UTC ISO
                rule        TEXT    NOT NULL,
                equity      REAL    NOT NULL,
                peak        REAL    NOT NULL,
                drawdown    REAL    NOT NULL,
                reason      TEXT    NOT NULL CHECK (length(trim(reason)) > 0),
                host_commit TEXT    NOT NULL,
                host_dirty  INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_m4_resets_book ON m4_resets(book, reset_at);

            CREATE TRIGGER IF NOT EXISTS m4_resets_no_update BEFORE UPDATE ON m4_resets
            BEGIN SELECT RAISE(ABORT, 'm4_resets is append-only'); END;

            CREATE TRIGGER IF NOT EXISTS m4_resets_no_delete BEFORE DELETE ON m4_resets
            BEGIN SELECT RAISE(ABORT, 'm4_resets is append-only'); END;

            -- l5_token_usage: no writer since 2026-10-10 (no reader after CHECK 52's retirement);
            -- history kept.
            CREATE TABLE IF NOT EXISTS l5_token_usage (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp     TEXT    NOT NULL,
                ticker        TEXT,
                input_tokens  INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL,
                cost_usd      REAL    NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_l5_token_ts ON l5_token_usage(timestamp DESC);

            -- One row per config key a runtime write changed (2026-11-07, vault scope 2026-11-06 Job 2): a Settings
            -- save or a Promote changed what the gate decided on with no record of when until someone committed.
            -- source: settings | promote | corrupt_reset | ensure_default. old is NULL when there was no readable file.
            CREATE TABLE IF NOT EXISTS config_changes (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                ts     TEXT NOT NULL,
                file   TEXT NOT NULL,
                source TEXT NOT NULL,
                key    TEXT NOT NULL,
                old    TEXT,
                new    TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_config_changes_ts ON config_changes(ts DESC);

            -- Handled exceptions per site and New York day in the serving process (backend/exception_census.py,
            -- 2026-12-18); CHECK 108 reads it against audit/exception_register.json.
            CREATE TABLE IF NOT EXISTS exception_census (
                day        TEXT    NOT NULL,
                site       TEXT    NOT NULL,
                qualname   TEXT    NOT NULL,
                exc_type   TEXT    NOT NULL,
                n          INTEGER NOT NULL,
                last_seen  TEXT    NOT NULL,
                PRIMARY KEY (day, site, qualname, exc_type)
            );
        """)
        conn.commit()
        logger.info(f"DB initialised at {DB_PATH}")

        # Migrations — safe to run every startup. One transaction, one commit at its end (2026-12-03, R175 a): a
        # failure anywhere rolls back every migration of this start, logs CRITICAL and raises to the caller (the
        # backend's start fails visibly), so a failed start leaves the database as it was. DDL opens no transaction
        # by itself under sqlite3's legacy mode, so it is opened here.
        conn.execute("BEGIN")
        _rename_gate_columns(conn)   # first: before any add could create a new name beside an old one
        # R205 a (2026-12-18): the drift monitor is retired; its two tables leave (both 0 rows, read-only 12-21).
        conn.execute("DROP TABLE IF EXISTS drift_alerts")
        conn.execute("DROP TABLE IF EXISTS drift_baselines")
        _add_column_if_missing(conn, "sector_posterior_history", "written_at", "TEXT")
        _add_column_if_missing(conn, "trades",  "price_exit",  "REAL")
        _add_column_if_missing(conn, "trades",  "exited_at",   "TEXT")
        _add_column_if_missing(conn, "trades",  "exit_reason", "TEXT")
        # The demo gate's verdicts were written on `signals` a second time until 2026-12-23 (update_signal_gate; lock
        # labels phase 4b M7): the eleven columns (l3_score_pass, l4_sentiment_pass, l5_positioning_pass,
        # l5_positioning_checks, l6_review_pass, gate_decision, stop_code, rule_states, decision_reason,
        # l4_sentiment_summary, l1_eligibility_reason) left the schema with it. A signal row evaluated twice kept only
        # its last verdict there (0 to 149 evaluations a week lost since September). demo_gate_history has every one;
        # the production table keeps the old columns and their rows, which nothing reads.
        # high_60d, low_60d, effective_sl, macd_hist (and avg_vol_30d in the base schema)
        # stopped being written 2026-10-10: no reader since the 03-27 L6 REVIEW context strip
        # (ded5edf) or ever; range position was tested and dropped 05-13; all recomputable
        # from OHLCV (Niclas: "Stop the 6, store info"). Columns and history are kept.
        # trades.wallet_balance_after left the schema 04-01 (cc2aa23), never written since.
        _add_column_if_missing(conn, "signals", "high_60d",         "REAL")
        _add_column_if_missing(conn, "signals", "low_60d",          "REAL")
        _add_column_if_missing(conn, "signals", "atr_pct",          "REAL")
        _add_column_if_missing(conn, "signals", "effective_sl",     "REAL")
        # Session 7 — new signals
        _add_column_if_missing(conn, "signals", "trend_score",      "REAL")
        _add_column_if_missing(conn, "signals", "macd_hist",        "REAL")
        _add_column_if_missing(conn, "signals", "ma50",             "REAL")
        _add_column_if_missing(conn, "signals", "rs_score",         "REAL")
        # Leading lock columns
        _add_column_if_missing(conn, "live_gate_history", "l5_positioning_pass",   "INTEGER DEFAULT 0")
        _add_column_if_missing(conn, "live_gate_history", "l5_positioning_checks", "TEXT")
        # Trailing stop — peak price tracking
        _add_column_if_missing(conn, "trades",      "peak_price", "REAL")
        # Demo exit catch-up (2026-11-07): when the exit check last evaluated this trade with a price; a skipped
        # check leaves it, so its age is the skip signal (CHECK 97) and the gap the catch-up walks bars over.
        _add_column_if_missing(conn, "trades",      "exits_checked_at", "TEXT")
        # A close the catch-up made from the 5-minute bars of a missed interval (R157 b, 2026-11-29): its own column,
        # so exit_reason keeps the values the win cooloff reads (exit_reason IN ('TP', 'TSL'), get_recently_exited_tickers).
        _add_column_if_missing(conn, "trades",      "exit_catch_up", "INTEGER DEFAULT 0")
        # S23 (2026-12-23): a name bought once more at or under its entry is a trade of its own; this is the id of the first.
        _add_column_if_missing(conn, "trades",      "added_to", "INTEGER")
        _add_column_if_missing(conn, "live_trades", "peak_price", "REAL")
        conn.execute("""
            UPDATE live_trades SET peak_price = entry_price
            WHERE outcome = 'OPEN' AND peak_price IS NULL
        """)
        # Gate fail reasoning — why each lock failed
        _add_column_if_missing(conn, "live_gate_history", "l4_sentiment_summary",   "TEXT")
        _add_column_if_missing(conn, "live_gate_history", "l1_eligibility_reason", "TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_demo_gate_ts ON demo_gate_history(timestamp DESC)")
        # L4 SENTIMENT (Grok) score and conviction — added with the Grok gate
        _add_column_if_missing(conn, "demo_gate_history", "l4_sentiment_score", "REAL")
        _add_column_if_missing(conn, "demo_gate_history", "l4_sentiment_conviction",      "TEXT")
        _add_column_if_missing(conn, "live_gate_history", "l4_sentiment_score", "REAL")
        _add_column_if_missing(conn, "live_gate_history", "l4_sentiment_conviction",      "TEXT")
        # Ticker signal state — per-ticker regime signal at gate evaluation time
        # Values: breakout | extended | trending | rising | breakdown | recovering | weak
        # NULL on pre-existing rows: historical rows predate signal state tracking
        _add_column_if_missing(conn, "demo_gate_history", "ticker_signal", "TEXT")
        _add_column_if_missing(conn, "live_gate_history", "ticker_signal", "TEXT")
        # Near-term earnings flag — tickers that passed L1 with earnings in the soft window
        _add_column_if_missing(conn, "demo_gate_history", "earnings_near",     "INTEGER")
        _add_column_if_missing(conn, "demo_gate_history", "days_to_earnings",  "INTEGER")
        _add_column_if_missing(conn, "live_gate_history", "earnings_near",     "INTEGER")
        _add_column_if_missing(conn, "live_gate_history", "days_to_earnings",  "INTEGER")
        # overflow_slot: 1 when the trade executed into a slot beyond l2_risk_max_positions_count
        _add_column_if_missing(conn, "live_gate_history", "overflow_slot",     "INTEGER DEFAULT 0")
        _add_column_if_missing(conn, "demo_gate_history", "overflow_slot",     "INTEGER DEFAULT 0")
        # outcome_reason: why a live TRADE_REJECTED / TRADE_FAILED happened — position_open |
        # notional_too_small | sector_cap | broker_error: <msg>. Before 2026-09-27 only the
        # log said which, and logs are kept 14 days. NULL on older rows and on other outcomes.
        # cap_check: JSON of the execution-side sector cap test wherever it ran (executed or
        # rejected) — enforced cap and its source, the flat cap, projected exposure, and
        # whether each cap would reject. Observe-only evidence for the two-caps decision.
        _add_column_if_missing(conn, "live_gate_history", "outcome_reason",    "TEXT")
        # Demo from lock labels phase 2 (2026-10-29: "demo = live except trading"): the wallet's refusal or the
        # runner's pre-L5 position check, by its rule identifier (lock_codes.RULES). NULL on older demo rows.
        _add_column_if_missing(conn, "demo_gate_history", "outcome_reason",    "TEXT")
        # Lock labels phase 2 (2026-10-31): stop_code = "FILTERED_" + the stopping rule's key, and rule_states, the
        # JSON of every rule that ran with its verdict (lock_codes; ruling B 2026-10-26, Niclas 2026-10-29). Written
        # by both runners; the history migration fills them on older rows.
        for _t in ("live_gate_history", "demo_gate_history"):
            _add_column_if_missing(conn, _t, "stop_code",   "TEXT")
            _add_column_if_missing(conn, _t, "rule_states", "TEXT")
        _add_column_if_missing(conn, "live_gate_history", "cap_check",         "TEXT")
        # One value per gate cycle, shared by every row it writes (2026-09-30): CHECK 83
        # keyed on row minutes and read one slow cycle (09-28, 1m40s under weekly_research)
        # as two schedulers. NULL on rows written before this column.
        _add_column_if_missing(conn, "live_gate_history", "cycle_started_at", "TEXT")
        _add_column_if_missing(conn, "demo_gate_history", "cycle_started_at", "TEXT")
        # Finding 1 (2026-10-10): the newest daily bar's own date, written by the fetcher, so
        # the gate can require this session's bar rather than infer it from write time. Gate
        # rows carry the signal they decided on (write time and bar date) so CHECK 87 can
        # read signal age at gate time. gate_cycles counts candidates refused as stale.
        # NULL on rows written before these columns.
        _add_column_if_missing(conn, "signals", "bar_date", "TEXT")
        # Finished sessions the score's own series had no close for at Yahoo (2026-12-23): laid in from Alpaca, and still lacking.
        # CHECK 114 reads both. NULL on rows written before these columns.
        _add_column_if_missing(conn, "signals", "bars_put_back", "INTEGER")
        _add_column_if_missing(conn, "signals", "bars_lacking", "INTEGER")
        for _t in ("live_gate_history", "demo_gate_history"):
            _add_column_if_missing(conn, _t, "signal_ts", "TEXT")
            _add_column_if_missing(conn, _t, "bar_date",  "TEXT")
        _add_column_if_missing(conn, "gate_cycles", "stale_excluded", "INTEGER")
        # The gate stores what it decided on (2026-11-07, vault scope 2026-11-06 Job 1): the slot logic's open count
        # and cap, the overflow threshold it applied, and the candidate's place in the serial order. Rows before the
        # build stay NULL, "not recorded", never 0. Until then every live read rebuilt them from fills and logs, with
        # an error the controls could only bound (the b3 read took four passes).
        for _t in ("live_gate_history", "demo_gate_history"):
            _add_column_if_missing(conn, _t, "l2_risk_open_count",          "INTEGER")
            _add_column_if_missing(conn, _t, "l2_risk_max_positions_count", "INTEGER")
            _add_column_if_missing(conn, _t, "l2_risk_overflow_threshold",  "REAL")
            _add_column_if_missing(conn, _t, "exec_rank",                   "INTEGER")
            _add_column_if_missing(conn, _t, "pre_rotation",                "INTEGER")
            # L6 REVIEW's own position_size_pct, before the Bayesian scale (lock labels 4b part 0, 2026-12-15): the
            # sizing move (4b-2, R192) is replayed from it. NULL where L6 did not run or gave no size, and on rows
            # before the build ("not recorded", never 0).
            _add_column_if_missing(conn, _t, "l6_review_size_pct",          "REAL")
            # What Claude answers before its verdict (R245, 2026-12-28): can the price rise as far as the book sells at, "yes", "no" or "unknown"
            _add_column_if_missing(conn, _t, "l6_review_room",              "TEXT")
        _add_column_if_missing(conn, "sentiment_answers", "alpaca",                "INTEGER")     # a table made on 2026-12-25 lacks it
        _add_column_if_missing(conn, "gate_cycles", "held_at_start",               "INTEGER")
        _add_column_if_missing(conn, "gate_cycles", "l2_risk_max_positions_count", "INTEGER")
        # The tickers under their sector's bar at the candidate query, JSON {sector: n} (lock labels phase 4b M6,
        # 2026-12-23): L3's threshold stops, which have no row of their own. NULL where the query did not run (a halt,
        # a cycle that raised before it) and on cycles before the build.
        _add_column_if_missing(conn, "gate_cycles", "l3_score_threshold_refused", "TEXT")
        # A book without a score bar (S29, 2026-12-23) asks down its own order and stops at its last place: the cycle's row says how far
        # it came (JSON: asked, bought, held, cooled, left, ended), since a name it did not reach has no row; each asked name's row holds
        # its place in the day's order, 1 first. NULL in a book with a bar and on rows before the build.
        _add_column_if_missing(conn, "gate_cycles", "l3_score_walk", "TEXT")
        _add_column_if_missing(conn, "demo_gate_history", "l3_score_place", "REAL")
        # Which input each live entry was decided on (Finding 1): in_session,
        # same_day_pre_open or earlier_day. Written once for history by
        # scripts/flag_live_signal_class.py; entries after the bound are in_session by
        # construction (CHECK 87 reads that). NULL = not classified.
        _add_column_if_missing(conn, "live_trades", "signal_class", "TEXT")
        # Entry is the fill, not the quote (2026-10-13; traced 10-12: 56/56 since-reset
        # rows held signal["price"], |slip| mean 0.39%, max 2.80% UNH 07-17). signal_price
        # keeps the quote the decision was made on: the bracket TP/SL and the profit-lock
        # trigger stay anchored to it until the separate re-anchor ruling. entry_price
        # becomes the parent order's filled_avg_price once the tracker sees the fill;
        # entry_filled_at NULL = not yet captured (CHECK 89 reads that).
        _add_column_if_missing(conn, "live_trades", "signal_price", "REAL")
        _add_column_if_missing(conn, "live_trades", "entry_filled_at", "TEXT")
        conn.execute("UPDATE live_trades SET signal_price = entry_price WHERE signal_price IS NULL")

        # The startup rewrite of BUY / HOLD / SELL / L1_FAIL / L2_FAIL into the pre-phase-2 codes was retired with
        # lock labels phase 2 (2026-10-31): 0 such rows in all three tables (probe 2026-10-28), and left in place it
        # would have written old codes into the migrated history.
        # Profit-lock ratchet tracking — one-way flag per live trade.
        # True means the bracket SL leg has been moved up to the profit-lock
        # trail level. Never reset within a trade's lifetime: regime changes,
        # price updates, and position events do not clear it. Once the ratchet
        # fires, subsequent cycles skip the check entirely via this flag.
        _add_column_if_missing(conn, "live_trades", "profit_lock_activated", "INTEGER DEFAULT 0")
        # Confidence flag — 2026-08-18, RECONCILIATION-tagged rows (7 exits
        # booked 2026-07-07, all in one batch, from a fabrication path closed
        # 2026-08-06). Zero of the seven have a corroborating fill in
        # /account/activities/FILL for their entire entry-to-exit window —
        # checked directly against the live Alpaca account, not assumed.
        # 'confirmed' is the default for every other row (real fills or the
        # freeze-not-fabricate UNRECONCILED path); 'unverified' marks rows
        # whose exit_price/pnl were never corroborated. The flag preserves
        # what happened (the raw row keeps its RECONCILIATION exit_reason and
        # numbers — nothing is deleted or silently dropped), and two
        # consumers (get_live_equity_curve, /live/compare) exclude
        # 'unverified' rows by default so a future reader can see that four
        # of the batch's rows were flagged WIN on unconfirmed exits without
        # having to independently re-derive it.
        _add_column_if_missing(conn, "live_trades", "exit_confidence", "TEXT DEFAULT 'confirmed'")
        # E1 (2026-11-28, R102 d): the entry order's status as Alpaca reported it when read back by its client order id
        # right after the submit ("accepted", "new", "filled", ...), or "unread: <error>" when that read failed. NULL on
        # rows before the build. CHECK 89 counts the unread and the terminal-unfilled ones.
        _add_column_if_missing(conn, "live_trades", "entry_order_status", "TEXT")
        # E1 remainder (2026-11-28, R102 d, R152 b): what the exit pass's re-read of a broker_unknown entry found, by its
        # client order id: "not placed", "not placed: <terminal status>", "failed <n>: <error>", "found <id> <status>"
        # (standing at Alpaca with no row: the gate halts until resolve_broker_unknown), "resolved <how>: <evidence>".
        # NULL on rows that were never broker_unknown, and on a broker_unknown row not yet re-read.
        _add_column_if_missing(conn, "live_gate_history", "broker_reread", "TEXT")
        conn.execute("""
            UPDATE live_trades SET exit_confidence = 'unverified'
            WHERE exit_reason = 'RECONCILIATION'
        """)
        conn.commit()   # the migrations' one commit (R175 a)
        # Finding 2 (2026-10-07 review, built 2026-10-31): at most one held position per ticker. Two gate runs
        # reading open tickers before either writes (a manual POST during a scheduled cycle, or a second
        # backend: the :8001 instance placed MU/QCOM/ANET on 09-21) would record a duplicate bracket.
        # UNRECONCILED is a still-held position (mark_live_trade_unreconciled). The runner's file lock is the
        # first guard; this is the second. Existing duplicates make the index fail: logged, never a failed start.
        try:
            conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {LIVE_OPEN_TICKER_INDEX} ON live_trades(ticker) "
                         "WHERE outcome IN ('OPEN', 'UNRECONCILED')")
            conn.commit()
        except sqlite3.IntegrityError as e:
            logger.critical(f"live_trades holds two held positions for one ticker; {LIVE_OPEN_TICKER_INDEX} "
                            f"not created: {e}")
    except BaseException as e:
        if conn.in_transaction:
            conn.rollback()
            logger.critical(f"DB migration failed at {DB_PATH}: every migration of this start rolled back, the "
                            f"database is as it was before it ({type(e).__name__}: {e})")
        raise
    finally:
        conn.close()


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


_SENTIMENT_ANSWER = ("at", "ticker", "form", "question", "analysts", "short_interest", "alpaca", "yahoo", "seeking_alpha", "score", "conviction", "sentiment",
                     "summary", "key_themes", "model", "seconds", "tokens_in", "tokens_out")


def insert_sentiment_answer(row: dict) -> None:
    """One question to Grok and its answer (backend/gate/l4_sentiment._keep)."""
    conn = get_db()
    try:
        conn.execute(f"INSERT INTO sentiment_answers ({', '.join(_SENTIMENT_ANSWER)}) VALUES ({', '.join('?' * len(_SENTIMENT_ANSWER))})",
                     [row.get(k) for k in _SENTIMENT_ANSWER])
        conn.commit()
    finally:
        conn.close()


def get_sentiment_answers(since: str = "") -> list[dict]:
    """sentiment_answers from `since` (UTC, ISO), oldest first."""
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM sentiment_answers WHERE at >= ? ORDER BY id", (since,))]
    finally:
        conn.close()


_NEWS_ANSWER = ("at", "ticker", "form", "question", "alpaca", "yahoo", "seeking_alpha", "items", "about", "score", "bad", "sentence", "model", "seconds",
                "tokens_in", "tokens_out")


def insert_news_answer(row: dict) -> None:
    """What was written of a name, judged piece by piece beside the sentiment lock (backend/gate/news_judged.ask)."""
    conn = get_db()
    try:
        conn.execute(f"INSERT INTO news_answers ({', '.join(_NEWS_ANSWER)}) VALUES ({', '.join('?' * len(_NEWS_ANSWER))})", [row.get(k) for k in _NEWS_ANSWER])
        conn.commit()
    finally:
        conn.close()


def get_news_answers(since: str = "") -> list[dict]:
    """news_answers from `since` (UTC, ISO), oldest first."""
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM news_answers WHERE at >= ? ORDER BY id", (since,))]
    finally:
        conn.close()


_REVIEW_ANSWER = ("at", "cycle", "book", "ticker", "sector", "price", "form", "question", "passed", "room", "decision", "confidence", "size", "reasoning",
                  "bought", "settled", "rule", "model", "seconds", "tokens_in", "tokens_out")


def insert_review_answer(row: dict) -> None:
    """One question to Claude, its answer, and whether it settled the purchase (backend/gate/review_answers.keep)."""
    conn = get_db()
    try:
        conn.execute(f"INSERT INTO review_answers ({', '.join(_REVIEW_ANSWER)}) VALUES ({', '.join('?' * len(_REVIEW_ANSWER))})", [row.get(k) for k in _REVIEW_ANSWER])
        conn.commit()
    finally:
        conn.close()


def get_review_answers(since: str = "") -> list[dict]:
    """review_answers from `since` (UTC, ISO), oldest first."""
    conn = get_db()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM review_answers WHERE at >= ? ORDER BY id", (since,))]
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

                SELECT ticker, sector, DATE(timestamp) AS day, AVG(signal_score) AS avg_score
                FROM signals
                WHERE timestamp >= DATE('now', ? || ' days')
                  AND DATE(timestamp) NOT IN (
                      SELECT day FROM ticker_history th
                      WHERE th.ticker = signals.ticker
                        AND th.day >= DATE('now', ? || ' days')
                  )
                GROUP BY ticker, sector, DATE(timestamp)
            )
            GROUP BY ticker, sector, day
            ORDER BY ticker, day
        """, (f"-{days}", f"-{days}", f"-{days}")).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_l3_score_candidates(threshold: float,
                         sector_thresholds: dict | None = None,
                         stale_out: list | None = None,
                         now: datetime | None = None,
                         shadow_thresholds: dict | None = None,
                         shadow_out: list | None = None,
                         on_watchlist: bool = False,
                         refused_out: list | None = None,
                         sectors: dict | None = None) -> list[dict]:
    """
    Latest signal per ticker filtered by threshold, then bounded to this session.
    If sector_thresholds provided, each ticker is filtered against its sector's
    calibrated threshold (falling back to `threshold` for uncalibrated sectors).

    This is where L3 SCORE's threshold rule stops a ticker (lock labels phase 4b M6, R193 a, 2026-12-23): the bar is
    l3_score.bar, the chain's own, with SECTOR_THRESHOLD_FLOORS and, with `on_watchlist`, the 15 % discount of the
    pre-rotation path. No row is written per ticker: each fresh, tradable ticker under its bar is appended to
    refused_out as {ticker, sector, signal_score}, and the runner stores the count per sector on its gate_cycles row.

    Session bound (Finding 1, 2026-10-10; backend/gate/freshness.py): a ticker
    whose latest signal was written before today's open is refused (bar_date
    is observed, enforced only under ENFORCE_BAR_DATE), and so is a ticker outside the asking
    book's universe (`sectors`: ticker_config.open_sectors of its file; None: tradable_sectors()),
    which freshness alone would not catch. A refusal is never silent: each is appended to stale_out as
    {ticker, sector, signal_score, timestamp, bar_date, reason} when the caller
    passes a list, and the runner records the count on its gate_cycles row.
    Refusals are counted only among tickers that clear the threshold, so the
    count means "would have been a candidate". On a non-session day (or with the
    calendar unavailable) nothing is fresh: [] with reason no_session.

    L3 shadow (R088 a, 2026-12-16; backend/l3_shadow.py): with shadow_thresholds and a shadow_out list, every fresh,
    in-universe ticker on which the shadow and the current threshold disagree is appended to shadow_out with both
    thresholds and its verdict (`added`: the shadow alone admits it; `removed`: the current alone). The candidates
    returned are the current threshold's only.
    """
    from backend.gate.freshness import NO_SESSION, NOT_IN_UNIVERSE, session_for, stale_reason
    from backend.gate.l3_score import bar
    from backend.ticker_config import tradable_sectors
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
        """).fetchall()
        candidates = [dict(r) for r in rows]
    finally:
        conn.close()

    def current_threshold(c: dict) -> float:
        return bar(c.get("sector", ""), sector_thresholds or {}, threshold, on_watchlist)

    shadow_only: list[dict] = []
    if shadow_thresholds is not None and shadow_out is not None:
        shadow_only = [c for c in candidates if c["signal_score"] < current_threshold(c)
                       and c["signal_score"] >= shadow_thresholds.get(c.get("sector", ""), threshold)]
    under_bar = [c for c in candidates if c["signal_score"] < current_threshold(c)]
    candidates = [c for c in candidates if c["signal_score"] >= current_threshold(c)]

    def refuse(c: dict, reason: str) -> None:
        if stale_out is not None:
            stale_out.append({"ticker": c["ticker"], "sector": c.get("sector"),
                              "signal_score": c["signal_score"], "timestamp": c.get("timestamp"),
                              "bar_date": c.get("bar_date"), "reason": reason})

    try:
        session = session_for(now)
    except Exception as e:
        logger.warning(f"get_l3_score_candidates: NYSE calendar unavailable ({e}) — no candidate is fresh")
        session = None
    if session is None:
        for c in candidates:
            refuse(c, NO_SESSION)
        return []
    session_date, open_utc = session
    # Closed sectors are not candidates at all (2026-11-28, Niclas 11-20); `sectors` is what the asking book may buy (R220 b).
    universe = {t for c in (tradable_sectors() if sectors is None else sectors).values() for t in c["tickers"]}

    fresh = []
    for c in candidates:
        if c["ticker"] not in universe:
            refuse(c, NOT_IN_UNIVERSE)
            continue
        reason = stale_reason(c.get("timestamp"), c.get("bar_date"), session_date, open_utc)
        if reason:
            refuse(c, reason)
            continue
        fresh.append(c)
    if refused_out is not None:
        refused_out.extend({"ticker": c["ticker"], "sector": c.get("sector"), "signal_score": c["signal_score"]}
                           for c in under_bar if c["ticker"] in universe
                           and not stale_reason(c.get("timestamp"), c.get("bar_date"), session_date, open_utc))
    if shadow_thresholds is not None and shadow_out is not None:
        def shadow_row(c: dict, verdict: str) -> dict:
            sector = c.get("sector", "")
            return {"ticker": c["ticker"], "sector": sector, "signal_score": c["signal_score"],
                    "timestamp": c.get("timestamp"), "verdict": verdict,
                    "threshold_current": current_threshold(c),
                    "threshold_shadow": shadow_thresholds.get(sector, threshold),
                    "shadow_fallback": sector not in shadow_thresholds}
        shadow_out.extend(shadow_row(c, "removed") for c in fresh
                          if c["signal_score"] < shadow_thresholds.get(c.get("sector", ""), threshold))
        shadow_out.extend(shadow_row(c, "added") for c in shadow_only if c["ticker"] in universe
                          and not stale_reason(c.get("timestamp"), c.get("bar_date"), session_date, open_utc))
    return fresh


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


def get_recently_failed_tickers(hours: float) -> set[str]:
    """Tickers the demo gate cooled within the last N hours: a stop by a rule marked cooloff in lock_codes.RULES
    (COOLOFF_STOPS: every L4 and L6 decision and the L0 drawdown guard, not a broker error). That is the set
    {FILTERED_L2, FILTERED_L3} held before lock labels phase 2 (ruling 6, 2026-10-24), the same row ids on the
    migrated history (identity check).

    The hours run from the signal the stop was decided on (signal_ts), as they did while this read the copy on
    `signals` (until 2026-12-23, M7): the same tickers on all 705 demo cycles since 2026-10-31. Counted from the
    evaluation, as live's are, 14 of those cycles would have held a ticker longer."""
    from backend.gate.lock_codes import COOLOFF_STOPS, sql_in
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    conn = get_db()
    try:
        # A signal is never younger than its evaluation, so the row's own time bounds the search by the index.
        rows = conn.execute(f"""
            SELECT DISTINCT ticker FROM demo_gate_history
            WHERE stop_code IN ({sql_in(COOLOFF_STOPS)})
            AND timestamp > ? AND COALESCE(signal_ts, timestamp) > ?
        """, (cutoff, cutoff)).fetchall()
        return {r[0] for r in rows}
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


def _ticker_gate_fails(table: str, ticker: str, limit: int) -> list[dict]:
    """
    Recent gate decisions for a ticker, newest first, skips left out (lock_codes.is_skip: stopped before any
    chain lock ran, no judgement on the candidate), for L6 REVIEW's (l6_review) ticker_gate_history. Each
    row: date, the stored code (`outcome`: the owner's lock code or TRADE_EXECUTED), the stage it stopped at
    (`stage`: the owner's lock label, the names the L6 REVIEW prompt uses) and `detail`, the reason recorded.

    `detail` is decision_reason first: the writers put the stopping lock's reason there, and Claude's reasoning
    once L6 ran (gate_runner._chain_to_gate_result, _run_l6_review_for_result). Only when it is empty does it fall back
    to the owner's own column: L1's l1_eligibility_reason, L4's summary, L5's checks. An execution-phase stop before L6
    (overflow) has none, so its detail is None and `stage` says what stopped it. From lock labels phase 2
    (2026-10-31) the stage is the lock that owns the stop, so the guard reads L0 · Portfolio and an unavailable
    source reads as its lock's `unavailable` rule (the L6 REVIEW prompt approved 2026-10-26 is unchanged; review 11-07).
    """
    import json as _json

    from backend.gate.lock_codes import TRADE_EXECUTED, lock_label, parse_stop_code, skip_sql
    conn = get_db()
    try:
        rows = conn.execute(f"""
            SELECT timestamp, gate_decision, stop_code, l4_sentiment_summary, l1_eligibility_reason,
                   l5_positioning_checks, decision_reason
            FROM {table}
            WHERE ticker = ?
              AND gate_decision IS NOT NULL
              AND NOT {skip_sql()}
            ORDER BY timestamp DESC
            LIMIT ?
        """, (ticker, limit)).fetchall()
    finally:
        conn.close()

    result = []
    for r in (dict(x) for x in rows):
        detail = r["decision_reason"]
        try:
            owner, _ = parse_stop_code(r["stop_code"] or "")
        except KeyError:
            owner = None
        if not detail and owner == 1:
            detail = r["l1_eligibility_reason"]
        elif not detail and owner == 4:
            detail = r["l4_sentiment_summary"]
        elif not detail and owner == 5 and r["l5_positioning_checks"]:
            try:
                checks = _json.loads(r["l5_positioning_checks"])
                failed = [k for k, v in checks.items() if not v.get("pass")]
                reasons = [checks[k].get("reason", "") for k in failed if checks[k].get("reason")]
                detail = "leading failed: " + "; ".join(reasons) if reasons else "leading checks failed"
            except (ValueError, TypeError, AttributeError):    # malformed checks JSON: the generic detail stands
                detail = "leading checks failed"
        stage = (lock_label(owner) if owner is not None
                 else "Executed" if r["gate_decision"] == TRADE_EXECUTED else r["gate_decision"])
        result.append({
            "date":     r["timestamp"][:10],
            "outcome":  r["gate_decision"],
            "stage":    stage,
            "detail":   detail,
        })
    return result


def get_ticker_gate_fails(ticker: str, limit: int = 5) -> list[dict]:
    """Demo: _ticker_gate_fails over demo_gate_history (the copy on `signals` until 2026-12-23, M7)."""
    return _ticker_gate_fails("demo_gate_history", ticker, limit)


def get_live_ticker_gate_fails(ticker: str, limit: int = 5) -> list[dict]:
    """Live: _ticker_gate_fails over live_gate_history (same shape)."""
    return _ticker_gate_fails("live_gate_history", ticker, limit)


def get_recently_failed_live_tickers(hours: float) -> set[str]:
    """Tickers the live gate cooled within the last N hours: a stop by a rule marked cooloff in lock_codes.RULES
    (COOLOFF_STOPS: every L4 and L6 decision and the L0 drawdown guard, not a broker error). That is the set
    {FILTERED_L2, FILTERED_L3} held before lock labels phase 2 (ruling 6, 2026-10-24), the same row ids on the
    migrated history (identity check). A broker_unknown entry stays cooled with no hour bound until its re-read says
    not placed or a found order is resolved (E1 remainder, R102 d: "the ticker stays cooled", 2026-11-28)."""
    from backend.gate.lock_codes import COOLOFF_STOPS, sql_in
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    conn = get_db()
    try:
        rows = conn.execute(f"""
            SELECT DISTINCT ticker FROM live_gate_history
            WHERE (stop_code IN ({sql_in(COOLOFF_STOPS)}) AND timestamp > ?)
               OR ({BROKER_UNKNOWN_OPEN})
        """, (cutoff,)).fetchall()
        return {r[0] for r in rows}
    finally:
        conn.close()


# A broker_unknown entry stays open until its re-read says not placed or a human resolves a found order (R152 b).
BROKER_UNKNOWN_OPEN = ("outcome_reason LIKE 'broker_unknown%' AND (broker_reread IS NULL OR broker_reread LIKE 'failed%' "
                       "OR broker_reread LIKE 'found%')")
BROKER_REREAD_RESOLUTIONS = ("CANCELED_AT_BROKER", "CLOSED_AT_BROKER")


def get_broker_unknown_rows(state: str) -> list[dict]:
    """broker_unknown gate rows by re-read state (E1 remainder, 2026-11-28): "to_reread" (never re-read, or every re-read
    failed: the exit pass reads them again) or "found" (standing at Alpaca with no live_trades row: the gate halts until
    resolve_broker_unknown)."""
    where = {"to_reread": "(broker_reread IS NULL OR broker_reread LIKE 'failed%')",
             "found":     "broker_reread LIKE 'found%'"}[state]
    conn = get_db()
    try:
        rows = conn.execute(f"SELECT id, ticker, cycle_started_at, timestamp, broker_reread FROM live_gate_history "
                            f"WHERE outcome_reason LIKE 'broker_unknown%' AND {where} ORDER BY id").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def set_broker_reread(row_id: int, state: str) -> None:
    """Store a re-read's outcome on its broker_unknown gate row (E1 remainder)."""
    conn = get_db()
    try:
        conn.execute("UPDATE live_gate_history SET broker_reread = ? WHERE id = ? AND outcome_reason LIKE 'broker_unknown%'",
                     (state[:300], row_id))
        conn.commit()
    finally:
        conn.close()


def resolve_broker_unknown(row_id: int, resolution: str, evidence: str) -> None:
    """Close out a found broker_unknown entry by hand (R152 b, 2026-11-28; the HON procedure's counterpart for an order
    that stands at Alpaca with no live_trades row, beside resolve_unreconciled). First act at the broker: cancel the
    open order (CANCELED_AT_BROKER) or close the position it filled into (CLOSED_AT_BROKER); then record it here with
    the evidence (the order id and what was done). Until then the live gate halts (halt_unreconciled). Adopting the
    order as a booked trade is not offered: R152 b rejected a second booking path ("En andra bokföringsväg för en
    händelse som aldrig inträffat är kod som ingen kör förrän den behövs")."""
    if resolution not in BROKER_REREAD_RESOLUTIONS:
        raise ValueError(f"resolution must be one of {BROKER_REREAD_RESOLUTIONS}, got {resolution!r}")
    if not evidence or not evidence.strip():
        raise ValueError("evidence is required: the order id and what was done at the broker")
    conn = get_db()
    try:
        cur = conn.execute("UPDATE live_gate_history SET broker_reread = ? WHERE id = ? AND broker_reread LIKE 'found%'",
                           (f"resolved {resolution}: {evidence.strip()}"[:300], row_id))
        conn.commit()
        if cur.rowcount != 1:
            raise ValueError(f"live_gate_history {row_id} is not a found broker_unknown row")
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


# The slot evidence the serial phase stores (2026-11-07, Job 1); a row from anywhere else writes NULL ("not recorded").
_SLOT_COLUMNS = ("l2_risk_open_count", "l2_risk_max_positions_count", "l2_risk_overflow_threshold", "exec_rank",
                 "pre_rotation")


def insert_demo_gate_result(row: dict) -> None:
    conn = get_db()
    try:
        _SQL = """
            INSERT INTO demo_gate_history
                (timestamp, ticker, sector, signal_score,
                 l3_score_pass, l4_sentiment_pass, l5_positioning_pass, l5_positioning_checks,
                 l6_review_pass, gate_decision, decision_reason, l4_sentiment_summary,
                 l4_sentiment_score, l4_sentiment_conviction, l1_eligibility_reason, ticker_signal,
                 earnings_near, days_to_earnings, overflow_slot, cycle_started_at,
                 signal_ts, bar_date, outcome_reason, stop_code, rule_states,
                 l2_risk_open_count, l2_risk_max_positions_count, l2_risk_overflow_threshold, exec_rank,
                 pre_rotation, l6_review_size_pct, l6_review_room, l3_score_place)
            VALUES
                (:timestamp, :ticker, :sector, :signal_score,
                 :l3_score_pass, :l4_sentiment_pass, :l5_positioning_pass, :l5_positioning_checks,
                 :l6_review_pass, :gate_decision, :decision_reason, :l4_sentiment_summary,
                 :l4_sentiment_score, :l4_sentiment_conviction, :l1_eligibility_reason, :ticker_signal,
                 :earnings_near, :days_to_earnings, :overflow_slot, :cycle_started_at,
                 :signal_ts, :bar_date, :outcome_reason, :stop_code, :rule_states,
                 :l2_risk_open_count, :l2_risk_max_positions_count, :l2_risk_overflow_threshold, :exec_rank,
                 :pre_rotation, :l6_review_size_pct, :l6_review_room, :l3_score_place)
        """
        _assert_insert_fields("insert_demo_gate_result", _SQL, row)
        conn.execute(_SQL, {**{k: None for k in _SLOT_COLUMNS}, "l3_score_place": None, **row,
              "stop_code":             row.get("stop_code"),
              "rule_states":           json.dumps(row["rule_states"]) if row.get("rule_states") is not None else None,
              "l4_sentiment_score": row.get("l4_sentiment_score"),
              "l4_sentiment_conviction":      row.get("l4_sentiment_conviction"),
              "ticker_signal":         row.get("ticker_signal"),
              "earnings_near":         row.get("earnings_near"),
              "days_to_earnings":      row.get("days_to_earnings"),
              "overflow_slot":         1 if row.get("overflow_slot") else 0,
              "cycle_started_at":      row.get("cycle_started_at"),
              "signal_ts":             row.get("signal_ts"),
              "bar_date":              row.get("bar_date"),
              "outcome_reason":        row.get("outcome_reason"),
              "l6_review_size_pct":    row.get("l6_review_size_pct"),
              "l6_review_room":        row.get("l6_review_room")})
        conn.commit()
    finally:
        conn.close()


def get_demo_gate_history(since: str | None = None, limit: int | None = 500) -> list[dict]:
    conn = get_db()
    try:
        where = "WHERE timestamp >= ?" if since else ""
        params: tuple = (since,) if since else ()
        limit_clause = f"LIMIT {int(limit)}" if limit else ""
        rows = conn.execute(f"""
            SELECT ticker, sector, timestamp, signal_score,
                   gate_decision, stop_code, rule_states, l3_score_pass, l4_sentiment_pass, l5_positioning_pass,
                   l5_positioning_checks, l6_review_pass, decision_reason,
                   l4_sentiment_summary, l4_sentiment_score, l4_sentiment_conviction, l1_eligibility_reason,
                   ticker_signal, earnings_near, days_to_earnings, overflow_slot, outcome_reason
            FROM demo_gate_history
            {where}
            ORDER BY timestamp DESC
            {limit_clause}
        """, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


GATE_JOB = {"demo_gate_history": "run_gate", "live_gate_history": "run_live_gate"}


def l3_refused(table: str, since: str | None = None, until: str | None = None) -> dict:
    """L3 SCORE's threshold stops in one book over [since, until): the candidate query's refusals, which have no row of
    their own (gate_cycles.l3_score_threshold_refused, lock labels phase 4b M6). {"refused": ticker looks under the bar,
    "cycles": the cycles that counted, "first": the first of them, "last": {sector: n} of the newest, "sectors":
    {sector: n} over all}. Cycles before 2026-12-23, and those that ended before the query, count nothing."""
    where, params = "job = ? AND l3_score_threshold_refused IS NOT NULL", [GATE_JOB[table]]
    if since:
        where, params = where + " AND started_at >= ?", [*params, since]
    if until:
        where, params = where + " AND started_at < ?", [*params, until]
    conn = get_db()
    try:
        # By id, the order they ran in: this machine's clock steps back a second now and then (measured 2026-12-23).
        rows = conn.execute(f"SELECT started_at, l3_score_threshold_refused FROM gate_cycles WHERE {where} ORDER BY id",
                            params).fetchall()
    finally:
        conn.close()
    sectors: dict[str, int] = {}
    last: dict[str, int] = {}
    for r in rows:
        last = json.loads(r["l3_score_threshold_refused"])
        for s, n in last.items():
            sectors[s] = sectors.get(s, 0) + n
    return {"refused": sum(sectors.values()), "cycles": len(rows), "first": rows[0]["started_at"] if rows else None,
            "last": last, "sectors": sectors}


def _gate_funnel_counts(table: str, since: str | None = None) -> dict:
    """The dashboard funnel for one gate table: stops per lock and rule from the one lock table
    (lock_codes.funnel_stages, counted by stop_code), the candidate total, and how many trades went into an
    overflow slot.

    One function for demo and live (2026-10-28, lock labels review R14): the two hand-written
    versions had drifted. Demo never returned `overflow_executed`, so its funnel showed "0u" with 2
    overflow entries in demo_gate_history, and demo's `executed` counted TRADE_REJECTED too. Since
    phase 1 the frontend reads only `stages`, `total_candidates` and `overflow_executed`; the
    named per-code keys (l1_fail …) had no reader left and are gone.

    L3's stage counts the tickers the candidate query found under their bar (l3_refused, phase 4b M6), and so do the
    tickers polled: until 2026-12-23 L3 read 0 and seemed to pass everything. `l3_counted_since` is the first cycle
    that counted them, since every other line reaches further back.
    """
    from backend.gate.lock_codes import funnel_stages, stop_code
    where = "WHERE gate_decision IS NOT NULL"
    params: tuple = ()
    if since:
        where += " AND timestamp >= ?"
        params = (since,)
    conn = get_db()
    try:
        counts = {r["code"]: r["cnt"] for r in conn.execute(f"""
            SELECT stop_code AS code, COUNT(*) AS cnt FROM {table} {where} GROUP BY stop_code
        """, params).fetchall()}
        overflow_executed = conn.execute(f"""
            SELECT COUNT(*) FROM {table} {where} AND gate_decision = 'TRADE_EXECUTED' AND overflow_slot = 1
        """, params).fetchone()[0]
    finally:
        conn.close()
    refused = l3_refused(table, since)
    if refused["refused"]:
        code = stop_code(3, "threshold")
        counts[code] = counts.get(code, 0) + refused["refused"]
    return {
        "total_candidates":  sum(counts.values()),
        "overflow_executed": overflow_executed,
        "l3_counted_since":  refused["first"],
        "stages":            funnel_stages(counts),
    }


def get_demo_gate_funnel_counts(since: str | None = None) -> dict:
    return _gate_funnel_counts("demo_gate_history", since)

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
        open_trades = conn.execute("""
            SELECT t.ticker, t.price AS entry_price, t.amount,
                   s.price AS signal_price
            FROM trades t
            LEFT JOIN (
                SELECT ticker, price
                FROM signals s1
                WHERE timestamp = (
                    SELECT MAX(timestamp) FROM signals s2 WHERE s2.ticker = s1.ticker
                )
            ) s ON s.ticker = t.ticker
            WHERE t.outcome = 'OPEN' AND t.action = 'BUY'
        """).fetchall()

        unrealised = 0.0
        for t in open_trades:
            if current_prices is not None:
                price = current_prices.get(t["ticker"])
            else:
                price = t["signal_price"]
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


def insert_live_gate_result(row: dict) -> int:
    conn = get_db()
    try:
        _SQL = """
            INSERT INTO live_gate_history
              (timestamp, ticker, sector, signal_score,
               l3_score_pass, l4_sentiment_pass, l5_positioning_pass, l5_positioning_checks,
               l6_review_pass, gate_decision, decision_reason, alpaca_order_id,
               l4_sentiment_summary, l4_sentiment_score, l4_sentiment_conviction, l1_eligibility_reason,
               ticker_signal, earnings_near, days_to_earnings, overflow_slot,
               outcome_reason, cap_check, cycle_started_at, signal_ts, bar_date, stop_code, rule_states,
               l2_risk_open_count, l2_risk_max_positions_count, l2_risk_overflow_threshold, exec_rank, pre_rotation,
               broker_reread, l6_review_size_pct, l6_review_room)
            VALUES
              (:timestamp, :ticker, :sector, :signal_score,
               :l3_score_pass, :l4_sentiment_pass, :l5_positioning_pass, :l5_positioning_checks,
               :l6_review_pass, :gate_decision, :decision_reason, :alpaca_order_id,
               :l4_sentiment_summary, :l4_sentiment_score, :l4_sentiment_conviction, :l1_eligibility_reason,
               :ticker_signal, :earnings_near, :days_to_earnings, :overflow_slot,
               :outcome_reason, :cap_check, :cycle_started_at, :signal_ts, :bar_date, :stop_code, :rule_states,
               :l2_risk_open_count, :l2_risk_max_positions_count, :l2_risk_overflow_threshold, :exec_rank,
               :pre_rotation, :broker_reread, :l6_review_size_pct, :l6_review_room)
        """
        # broker_reread is written only by the exit pass's re-read of a broker_unknown entry (E1 remainder, 2026-11-28);
        # a new row has none, so the insert supplies NULL itself and no call site carries the key.
        row = {**row, "broker_reread": None}
        _assert_insert_fields("insert_live_gate_result", _SQL, row)
        cur = conn.execute(_SQL, {**{k: None for k in _SLOT_COLUMNS}, **row,
              "l5_positioning_pass":      row.get("l5_positioning_pass"),
              "stop_code":              row.get("stop_code"),
              "rule_states":            json.dumps(row["rule_states"]) if row.get("rule_states") is not None else None,
              "l5_positioning_checks":    row.get("l5_positioning_checks"),
              "l4_sentiment_summary":             row.get("l4_sentiment_summary"),
              "l4_sentiment_score":  row.get("l4_sentiment_score"),
              "l4_sentiment_conviction":       row.get("l4_sentiment_conviction"),
              "l1_eligibility_reason":           row.get("l1_eligibility_reason"),
              "ticker_signal":          row.get("ticker_signal"),
              "earnings_near":          row.get("earnings_near"),
              "days_to_earnings":       row.get("days_to_earnings"),
              "overflow_slot":          1 if row.get("overflow_slot") else 0,
              "outcome_reason":         row.get("outcome_reason"),
              "cap_check":              json.dumps(row["cap_check"]) if row.get("cap_check") else None,
              "cycle_started_at":       row.get("cycle_started_at"),
              "signal_ts":              row.get("signal_ts"),
              "bar_date":               row.get("bar_date"),
              "l6_review_size_pct":     row.get("l6_review_size_pct"),
              "l6_review_room":         row.get("l6_review_room")})
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_live_gate_history(since: str | None = None, limit: int | None = 500) -> list[dict]:
    conn = get_db()
    try:
        where = "WHERE timestamp >= ?" if since else ""
        params: tuple = (since,) if since else ()
        limit_clause = f"LIMIT {int(limit)}" if limit else ""
        rows = conn.execute(f"""
            SELECT * FROM live_gate_history
            {where}
            ORDER BY timestamp DESC
            {limit_clause}
        """, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_live_gate_funnel_counts(since: str | None = None) -> dict:
    """Full funnel counts for the live gate, including pre-gate skips."""
    return _gate_funnel_counts("live_gate_history", since)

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
    """One book's closed-trade figures, the same for every book (the wallet panel renders them side by side)."""
    wins   = [r for r in rs if r["outcome"] == "WIN"]
    losses = [r for r in rs if r["outcome"] != "WIN"]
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
    }


# The executing gate row is written seconds before its trade (probe 2026-12-21: 6-24 s on the 10-13..10-15 rows); a
# gate row older than this is another decision, and the trade reads as unclassified.
_DEMO_ENTRY_MATCH_S = 600


def demo_trade_stats() -> dict:
    """
    Closed demo-trade statistics, overall and per signal_class, in live_trade_stats' form (2026-12-21, Niclas 12-20:
    "Det är bra om både demo och live visar samma saker i wallet modulen"). Demo's trades carry no signal_class: each
    is classified from its own executing gate row (same ticker, TRADE_EXECUTED, at or before the trade and within
    _DEMO_ENTRY_MATCH_S) by freshness.signal_class on that row's signal_ts. Rows before signal_ts was recorded
    (2026-10-10) or with no matching gate row are "unclassified", never counted as in_session.
    """
    from backend.gate.freshness import signal_class
    conn = get_db()
    try:
        trades = [dict(r) for r in conn.execute(
            "SELECT id, ticker, timestamp, outcome, pnl FROM trades "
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
    classes: dict[str, list[dict]] = {}
    for t in trades:
        classes.setdefault(t["signal_class"] or "unclassified", []).append(t)
    return {"since": trades[0]["timestamp"][:10] if trades else None, "overall": _trade_summary(trades),
            "by_class": {k: _trade_summary(v) for k, v in sorted(classes.items())}}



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


def insert_gate_cycle(job: str, trigger: str, started_at: str) -> int:
    """Open a gate_cycles row at the cycle's start; returns its id."""
    conn = get_db()
    try:
        cur = conn.execute("INSERT INTO gate_cycles (job, trigger, started_at) VALUES (?, ?, ?)",
                           (job, trigger, started_at))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def earlier_cycle_errors(job: str, day: str, before_id: int | None) -> int:
    """Scheduler cycles of `job` on UTC `day` (YYYY-MM-DD) that raised, other than `before_id`: the latch for the
    first-raise mail (one per book and day, 2026-12-07). Raises on a read error; the caller mails anyway."""
    conn = get_db()
    try:
        return conn.execute("SELECT COUNT(*) FROM gate_cycles WHERE job = ? AND trigger = 'scheduler' "
                            "AND substr(started_at, 1, 10) = ? AND outcome LIKE 'error:%' AND id IS NOT ?",
                            (job, day, before_id)).fetchone()[0]
    finally:
        conn.close()


def finish_gate_cycle(cycle_id: int, outcome: str, reason: str | None,
                      stale_excluded: int | None = None, held_at_start: int | None = None,
                      max_positions: int | None = None, l3_refused: dict[str, int] | None = None,
                      walk: dict | None = None) -> None:
    conn = get_db()
    try:
        conn.execute("UPDATE gate_cycles SET finished_at = ?, outcome = ?, reason = ?, stale_excluded = ?, "
                     "held_at_start = ?, l2_risk_max_positions_count = ?, l3_score_threshold_refused = ?, l3_score_walk = ? WHERE id = ?",
                     (datetime.now(timezone.utc).isoformat(), outcome, reason, stale_excluded,
                      held_at_start, max_positions, None if l3_refused is None else json.dumps(l3_refused, sort_keys=True),
                      None if walk is None else json.dumps(walk), cycle_id))
        conn.commit()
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


def prune_signals(keep_per_ticker: int = 10) -> int:
    """
    Delete old signal rows, keeping every row the demo gate decided on (the scores behind the decision) and, of the
    rest, the most recent `keep_per_ticker` per ticker. Returns the number of rows deleted.

    demo_gate_history.signal_ts names the rows decided on (until 2026-12-23 the verdict's copy on the row did, M7).
    It starts 2026-10-12, so rows older than the first of them are left alone: what was undecided among them was
    pruned when it was new. On a copy of the production table both rules deleted the same 1,976 rows.
    """
    conn = get_db()
    try:
        cur = conn.execute("""
            DELETE FROM signals WHERE id IN (
                SELECT id FROM (
                    SELECT id, ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY timestamp DESC, id DESC) AS newest
                    FROM signals
                    WHERE timestamp >= COALESCE((SELECT MIN(signal_ts) FROM demo_gate_history), '')
                      AND (ticker, timestamp) NOT IN (SELECT ticker, signal_ts FROM demo_gate_history
                                                      WHERE signal_ts IS NOT NULL)
                ) WHERE newest > ?
            )
        """, (keep_per_ticker,))
        conn.commit()
        return cur.rowcount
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
