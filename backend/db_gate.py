"""What the gate asked, decided and kept: the candidates, each lock's stored answers, the rows of both books, the names that wait after
a stop, the funnel and the cycles (R228 a, 2026-12-27; in backend/db.py until then).

backend/db.py gives these names on, so `from backend.db import insert_live_gate_result` stands. The trades and the connection stay there.
"""
import json
import sqlite3
from collections.abc import Callable
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from loguru import logger


def get_db() -> sqlite3.Connection:
    """backend.db's connection, asked for at each call and never kept: a test or a rehearsal that puts another database under backend.db
    gets it here too."""
    from backend import db
    return db.get_db()


def _assert_insert_fields(fn_name: str, sql: str, row: dict) -> None:
    """backend.db's own: a field the row lacks is an error in the log, never a silent NULL."""
    from backend import db
    db._assert_insert_fields(fn_name, sql, row)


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
    is observed, enforced only under ENFORCE_BAR_DATE), one the newest poll gave no row, all of them when that
    poll is too old (freshness.poll_reason, 2026-12-28), and so is a ticker outside the asking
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
    from backend.gate.freshness import NO_SESSION, NOT_IN_UNIVERSE, poll_reason, session_for, stale_reason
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
    newest = max((c["timestamp"] for c in candidates), default=None)          # the newest poll's stamp, which all its rows share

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
    at = now or datetime.now(timezone.utc)

    def late(c: dict) -> str | None:
        return stale_reason(c.get("timestamp"), c.get("bar_date"), session_date, open_utc) or poll_reason(c["timestamp"], newest, at)
    # Closed sectors are not candidates at all (2026-11-28, Niclas 11-20); `sectors` is what the asking book may buy (R220 b).
    universe = {t for c in (tradable_sectors() if sectors is None else sectors).values() for t in c["tickers"]}

    fresh = []
    for c in candidates:
        if c["ticker"] not in universe:
            refuse(c, NOT_IN_UNIVERSE)
            continue
        reason = late(c)
        if reason:
            refuse(c, reason)
            continue
        fresh.append(c)
    if refused_out is not None:
        refused_out.extend({"ticker": c["ticker"], "sector": c.get("sector"), "signal_score": c["signal_score"]}
                           for c in under_bar if c["ticker"] in universe and not late(c))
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
        shadow_out.extend(shadow_row(c, "added") for c in shadow_only if c["ticker"] in universe and not late(c))
    return fresh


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


def todays_or_the_last(read: Callable[..., list[dict]], now: datetime) -> tuple[list[dict], str | None]:
    """A book's gate rows of the day in New York, and None; where the day has none, those of the last day that has any, and its date.
    A full book without a score bar asks nobody (gate_runner._in_order), and nobody is asked before the open: until 2026-12-29 the page
    was given no row then and left its card out (Niclas: "ser jag ingen gate activity på demo? Togs den modulen bort?")."""
    ny = ZoneInfo("America/New_York")

    def of(day) -> list[dict]:
        return read(since=datetime.combine(day, time(0), tzinfo=ny).astimezone(timezone.utc).isoformat())
    rows = of(now.astimezone(ny).date())
    newest = [] if rows else read(limit=1)
    if not newest:
        return rows, None
    day = datetime.fromisoformat(newest[0]["timestamp"]).astimezone(ny).date()
    return of(day), day.isoformat()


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
