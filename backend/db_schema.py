"""The schema of data/apex.db: the tables, their indexes, and every migration since (R228 a, 2026-12-27; in backend/db.py until then).

backend/db.py gives these names on, so `from backend.db import init_db` stands. The path and the connection are backend.db's, asked for at
each call and never kept: a test or a rehearsal that puts another database there gets it here too.
"""
import os
import sqlite3
from pathlib import Path

from loguru import logger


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
    from backend.db import DB_PATH, PRODUCTION_DB_PATH, PRODUCTION_MIGRATION_ENV, get_db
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
            -- first_same: of the first 14 of demo's order; NULL before any closes are stored. added_scored: the added names whose prices
            -- came, scored or not. Never pruned.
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

            -- Companies' reports (R241 a, 2026-12-24; backend/data/company_reports.py): when the SEC received it (Yahoo's hour for a
            -- company that files no 8-K) and the session that answers it. Demo's exits read it; asked for the names demo holds.
            CREATE TABLE IF NOT EXISTS company_reports (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker      TEXT NOT NULL,
                received_at TEXT NOT NULL,       -- UTC ISO
                answered_on TEXT NOT NULL,       -- the NYSE session, YYYY-MM-DD
                source      TEXT NOT NULL CHECK (source IN ('sec', 'yahoo')),
                seen_at     TEXT NOT NULL,
                UNIQUE (ticker, received_at)
            );

            -- When each name was last asked about, and the fault if it could not be (CHECK 120).
            CREATE TABLE IF NOT EXISTS company_report_asks (
                ticker   TEXT PRIMARY KEY,
                asked_at TEXT NOT NULL,
                error    TEXT
            );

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
        # its last verdict there (0 to 149 evaluations a week lost since September). demo_gate_history has every one.
        # The production table lost them, and L4's two empty ones, on 2026-12-27 (scripts/migrate_signals_gate_copy.py);
        # the 34,557 rows that held a verdict lie in data/backups/signals_gate_copy_until_2026-12-23.csv.gz.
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
        # R241 a (2026-12-24): what would have sold a trade its company's report holds, and when; it is sold for it when its time is out.
        _add_column_if_missing(conn, "trades",      "exit_due", "TEXT")
        _add_column_if_missing(conn, "trades",      "exit_due_at", "TEXT")
        _add_column_if_missing(conn, "trades",      "exit_due_price", "REAL")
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
