"""
Data-integrity mechanical checks — CHECKs 14, 15, 17, 22, 33, 35, 39, 44, 46, 47, 55, 56.

Covers: EOD regime freshness, calibration freshness, sentiment cache,
Yahoo data pipeline health, Bayesian multiplier health, PCR collection
freshness, live peak_price integrity, regime-conditioned aggregator
weight validation, profit-lock ratchet wiring integrity, IPO sentiment
consecutive-zero detection, and EDGAR S-1 search API health.
"""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from audit._audit_core import (REPO, _most_recent_trading_day, event_level, flag, last_due_session, nothing_to_judge,
                               require_data_file, skipped)


NY = ZoneInfo("America/New_York")

# ── CHECK 14 — EOD regime freshness ──────────────────────────────────────────

def check14(now_et: datetime | None = None):
    """
    The regime of the last session that is due has been written: sector_posteriors.updated_at at or after that session's close.
    A session's regime is due at 08:30 ET on the session after it (the evening run writes it earlier). Until 2026-12-27 the alarm was
    three calendar days, so the noon run of a Monday after a holiday warned with nothing missed, and a session missed midweek stood
    unsaid for two days.
    """
    db = REPO / "data/apex.db"
    if not require_data_file(14, "EOD regime freshness", db):
        return
    try:
        conn = _ro(db)                   # read-only since 2026-12-18 (it opened the database read-write)
        row  = conn.execute("SELECT MAX(updated_at) FROM sector_posteriors").fetchone()
        conn.close()
    except Exception as e:
        flag(14, "EOD regime freshness", "WARNING", "data/apex.db:sector_posteriors",
             f"could not query sector_posteriors: {e}")
        return

    if not row or not row[0]:
        flag(14, "EOD regime freshness", "WARNING", "data/apex.db:sector_posteriors",
             "sector_posteriors empty — EOD regime has never run")
        return

    last_dt = datetime.fromisoformat(row[0])
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)
    due = last_due_session("0830", due_offset_sessions=1, now_et=now_et)
    if due and last_dt < datetime(due.year, due.month, due.day, 13, tzinfo=NY):       # 13:00 ET: the close of a half day
        flag(14, "EOD regime freshness", "WARNING", "data/apex.db:sector_posteriors",
             f"EOD regime last updated {row[0][:16]} UTC, before the close of {due}, the last session due — catch-up may have failed")


# ── CHECK 15 — Calibration freshness ─────────────────────────────────────────

def check15(now_et: datetime | None = None):
    """
    data/calibration_done.txt must hold the ISO week of the last session whose day is over. The calibration runs on Monday 17:00
    Stockholm, or at the week's first start after it, so until that session's evening the week before is right. Until 2026-12-27 the
    label asked for was the calendar's own week, and every Monday noon warned of a run that was not due.
    """
    marker       = REPO / "data/calibration_done.txt"
    due          = last_due_session("1633", due_offset_sessions=0, now_et=now_et)
    current_week = due.strftime("%G-W%V") if due else ""

    if not require_data_file(15, "Calibration freshness", marker,
                             hint="where the app runs, absence means calibration never wrote its marker"):
        return

    stored = marker.read_text().strip()
    if stored < current_week:                        # labels sort as they follow: 2026-W53 < 2027-W01
        flag(15, "Calibration freshness", "WARNING", "data/calibration_done.txt:—",
             f"calibration last ran {stored}, the last session's week is {current_week} — catch-up may have failed")


# ── CHECK 17 — Sentiment cache freshness ─────────────────────────────────────

def _missing_table(e: Exception) -> bool:
    """The one sqlite3 case CHECKs 17/35/44 read as "never ran" (2026-12-07, 6b, R175's form): a table that does not
    exist. Any other database error (locked, not a database, a missing column) is "did not evaluate" with its text."""
    return isinstance(e, sqlite3.OperationalError) and str(e).startswith("no such table")


def _ro(db):
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def _c17_35_session_day(today: date, num: int, name: str) -> bool:
    """True on an NYSE session day. Otherwise nothing to judge (idle, not clean). Until 2026-12-16 CHECK 17 and 35
    returned on `weekday() >= 5`, so a Monday holiday WARNed on a day nothing was due (next 2027-01-18) and a weekend
    read as clean (false-clear review; guard-return list class B, ruled 2026-12-08)."""
    try:
        if _nyse_sessions(today, today):
            return True
    except Exception as e:
        flag(num, name, "WARNING", "audit/checks_data.py:_nyse_sessions", f"CHECK {num} did not evaluate: calendar "
             f"unavailable ({e})")
        return False
    nothing_to_judge(num, name, "audit/checks_data.py:_nyse_sessions", f"{today} is not an NYSE session")
    return False


def check17(now: datetime | None = None):
    """
    L4 SENTIMENT's question has its sources (2026-12-25; before that: the morning's news text was fetched today).

    Reads the questions of the last seven days as they were asked (sentiment_answers) and flags a source that gave nothing to more than
    half of them, one that answers and never has a title, and answers the gate acted on that were not kept; and the same of what is judged piece by
    piece beside them (news_answers).

    Prompted by: every reader asked whether the morning's fetch had run, and none what the question held. In 486 questions 2026-10-07 to
    12-16 yfinance's headlines came 0 times, and the text was of the same day in 31.
    """
    name, where = "Sentiment's sources", "data/apex.db:sentiment_answers"
    db = REPO / "data/apex.db"
    if not require_data_file(17, name, db):
        return
    from backend.gate.news_judged import beside_faults
    from backend.gate.sentiment_answers import FEWEST, FIRST, faults
    since = ((now or datetime.now(timezone.utc)) - timedelta(days=7)).isoformat()
    try:
        conn = _ro(db)
        conn.row_factory = sqlite3.Row
        try:
            began = conn.execute("SELECT MIN(at) FROM sentiment_answers").fetchone()[0]
            rows  = [dict(r) for r in conn.execute("SELECT * FROM sentiment_answers WHERE at >= ? ORDER BY id", (since,))]
            acted = {(r[0], r[1][:10]) for t in ("live_gate_history", "demo_gate_history") for r in conn.execute(
                f"SELECT ticker, timestamp FROM {t} WHERE l4_sentiment_score IS NOT NULL AND timestamp >= ?", (max(since, began or FIRST),))}
            beside = [dict(r) for r in conn.execute("SELECT ticker, question, alpaca, yahoo, items FROM news_answers WHERE at >= ? ORDER BY id", (since,))]
        finally:
            conn.close()
    except sqlite3.Error as e:
        if _missing_table(e) and ("sentiment_answers" in str(e) or "news_answers" in str(e)):
            nothing_to_judge(17, name, where, "no question is kept yet: the backend has not started since the table was written")
        else:
            flag(17, name, "WARNING", where, f"did not evaluate: {type(e).__name__}: {e}")
        return
    kept = {(r["ticker"], r["at"][:10]) for r in rows}
    for text in faults(rows[-20:]):
        flag(17, name, "WARNING", where, f"of the last {len(rows[-20:])} questions to Grok: {text}")
    if lost := sorted(acted - kept):
        flag(17, name, event_level(max(d for _, d in lost), now and now.date()), where, f"{len(lost)} answers the gate acted on are not kept ({', '.join(f'{t} {d}' for t, d in lost[:5])}): the read of the "
             "sentiment lock lacks them")
    if len(rows) >= FEWEST:                       # what is judged beside the lock (2026-12-28): it stops nothing, so nobody would miss it
        for text in beside_faults(len(rows), beside):
            flag(17, name, "WARNING", "data/apex.db:news_answers", text)
    if len(rows) < FEWEST and not lost:
        nothing_to_judge(17, name, where, f"{len(rows)} questions in seven days, {FEWEST} needed")


# ── CHECK 22 — Yahoo data pipeline health ────────────────────────────────────

def check22(now_et: datetime | None = None):
    """
    The last session that has opened has its sector snapshots, and regime_result_cache.json holds the last session due.

    Canary for Yahoo Finance rate-limiting or API outage: a session without
    snapshots means the polling pipeline silently failed. By sessions since 2026-12-27: a weekday rule of 26 hours warned at the
    noon run of every Monday, and said nothing of a Friday's gap on Saturday and Sunday.
    """
    opened = last_due_session("0930", due_offset_sessions=0, now_et=now_et)
    due    = last_due_session("0830", due_offset_sessions=1, now_et=now_et)

    if opened:
        db_path = REPO / "data/apex.db"
        if require_data_file(22, "Yahoo data pipeline health", db_path):
            try:
                conn = _ro(db_path)      # read-only since 2026-12-18
                row  = conn.execute("SELECT MAX(timestamp) FROM sector_snapshots").fetchone()
                conn.close()
                last_ts = row[0] if row else None
                if not last_ts:
                    flag(22, "Yahoo data pipeline health", "WARNING",
                         "data/apex.db:sector_snapshots",
                         "sector_snapshots is empty — polling has never run")
                else:
                    last_dt = datetime.fromisoformat(last_ts)
                    if last_dt.tzinfo is None:
                        last_dt = last_dt.replace(tzinfo=timezone.utc)
                    if last_dt.astimezone(NY).date() < opened:
                        flag(22, "Yahoo data pipeline health", "WARNING",
                             "data/apex.db:sector_snapshots",
                             f"Last sector snapshot {last_ts[:16]} UTC, none in the session of {opened} — "
                             "polling may have failed due to Yahoo rate limit or API outage")
            except Exception as e:
                flag(22, "Yahoo data pipeline health", "WARNING",
                     "data/apex.db:sector_snapshots",
                     f"Could not query sector_snapshots: {e}")

    cache = REPO / "data/regime_result_cache.json"
    if require_data_file(22, "Yahoo data pipeline health", cache,
                         hint="where the app runs, absence means regime-bayes shows unavailable after any restart until next EOD run"):
        try:
            cached     = json.loads(cache.read_text())
            cached_date = cached.get("date", "")
            if due and (not cached_date or date.fromisoformat(cached_date) < due):
                flag(22, "Yahoo data pipeline health", "WARNING",
                     "data/regime_result_cache.json",
                     f"regime_result_cache.json holds {cached_date or 'no session'}, the last session due is {due} — "
                     "EOD regime may not have run successfully")
        except Exception as e:
            flag(22, "Yahoo data pipeline health", "WARNING",
                 "data/regime_result_cache.json",
                 f"Could not parse regime_result_cache.json: {e}")


# ── CHECK 33 — Bayesian multiplier health ────────────────────────────────────

def _c33_halted(runner: str, day: date) -> bool:
    """Every cycle of the runner's on `day` was stopped by L0 (the day's cap, M4, the last stop): a halted book weighs no trade and
    writes no multiplier, and that is no gate that stands still (2026-12-27; a halt by M4 lasts five sessions)."""
    from backend.gate.l0_portfolio import REASONS
    db = REPO / "data/apex.db"
    if not db.exists():
        return False
    try:
        conn = _ro(db)
        try:
            ended = {r[0] for r in conn.execute("SELECT reason FROM gate_cycles WHERE job = ? AND trigger = 'scheduler' AND substr(started_at, 1, 10) = ?",
                                                ({"demo": "run_gate", "live": "run_live_gate"}[runner], day.isoformat()))}
        finally:
            conn.close()
    except sqlite3.Error:
        return False                                  # not known: the warning stands as it did
    return bool(ended) and ended <= set(REASONS)


def check33():
    """
    Bayesian multiplier health — silent all-1.0 detection.

    _compute_bayesian_multipliers() can silently return all 1.0 in two
    distinct failure modes:
      A) regime_bayes_result was None (legitimate: no regime data)
      B) ticker_allocations() returned empty/zero (broken: upstream failure)

    Mode A produces no multiplier entries at all (multiplier_count=0).
    Mode B produces entries but every value is 1.0 (all_unity=True).

    Cycles are tagged by runner ("demo"/"live") since gate_runner.py and
    gate_runner_live.py both write to this file; suspicious_cycles is
    counted separately per runner so one runner's failure can't be masked
    by the other's healthy cycles. Live freshness is only required when
    LIVE_ENABLED — when live trading is off, no live cycles are expected.

    WARNING: any suspicious cycle detected for either runner in the most
    recent stats file; stats file missing or predates the most recent trading day for
    a runner that should have run. Not for a book L0 halted that whole day (_c33_halted).
    """
    from backend.config import LIVE_ENABLED

    path       = REPO / "data" / "bayesian_multiplier_stats.json"
    today      = date.today()
    is_trading = today.weekday() < 5

    if not require_data_file(33, "Bayesian multiplier health", path,
                             hint="where the app runs, absence means _persist_multiplier_stats() was never called — "
                                  "gate runner down or the call removed from gate_runner.run()"):
        return

    try:
        stats = json.loads(path.read_text())
    except Exception as e:
        flag(33, "Bayesian multiplier health", "WARNING",
             "data/bayesian_multiplier_stats.json",
             f"Stats file unreadable: {e}")
        return

    file_date = stats.get("date", "")
    cycles     = stats.get("cycles", [])
    runners_seen = {c.get("runner", "demo") for c in cycles}
    required_runners = {"demo"} | ({"live"} if LIVE_ENABLED else set())

    if is_trading:
        last_trading_day = _most_recent_trading_day(today - timedelta(days=1))
        file_d = date.fromisoformat(file_date) if file_date else None
        if file_d is None or file_d < last_trading_day:
            if all(_c33_halted(r, last_trading_day) for r in required_runners):
                nothing_to_judge(33, "Bayesian multiplier health", "data/apex.db:gate_cycles",
                                 f"L0 stopped every cycle on {last_trading_day}: no trade was weighed")
                return
            flag(33, "Bayesian multiplier health", "WARNING",
                 "data/bayesian_multiplier_stats.json",
                 f"Stats file is from {file_date or '(missing)'}, last trading day was "
                 f"{last_trading_day} — gate runner did not complete a full cycle or "
                 "_persist_multiplier_stats() was removed")
            return

        missing_runners = {r for r in required_runners - runners_seen if not _c33_halted(r, file_d)}
        if missing_runners:
            flag(33, "Bayesian multiplier health", "WARNING",
                 "data/bayesian_multiplier_stats.json",
                 f"No cycles recorded today for runner(s) {sorted(missing_runners)} — "
                 "that gate runner may not be completing cycles")

    suspicious = stats.get("suspicious_cycles", {})
    if not isinstance(suspicious, dict):
        suspicious = {"demo": suspicious}  # back-compat with pre-tagging int format

    for runner, count in suspicious.items():
        if count > 0:
            total = sum(1 for c in cycles if c.get("runner", "demo") == runner)
            flag(33, "Bayesian multiplier health", "WARNING",
                 "data/bayesian_multiplier_stats.json",
                 f"[{runner}] {count}/{total} gate cycle(s): regime_result present, ≥3 tickers "
                 f"queued, but all multipliers=1.0 — ticker_allocations() likely returned zeros "
                 f"or sector allocation lookup failed silently; Bayesian sizing had no effect")


# ── CHECK 35 — PCR collection freshness ──────────────────────────────────────

def check35():
    """
    Both tables of the evening's put/call collection must hold the most recent trading day.

    Freshness only — "did yesterday land". This clears the moment any one day
    is collected and says nothing about cumulative gaps: 2026-09-16 the series
    was 47% present under a green row here. CHECK 78 is the gap count against
    the exchange calendar; this check is kept as the next-morning alert.
    Until 2026-12-25 it read yfinance's table alone; Alpaca's is the one L5
    decides by from 2026-12-28 (R237 a).

    Uses the 26h staleness window. Only fires on weekdays.
    """
    name  = "PCR collection freshness"
    today = date.today()
    if not _c17_35_session_day(today, 35, name):
        return

    db = REPO / "data/apex.db"
    if not require_data_file(35, name, db):
        return
    for table, whose in _C78_TABLES:
        try:
            conn = _ro(db)
            try:
                row = conn.execute(f"SELECT MAX(date) FROM {table}").fetchone()
            finally:
                conn.close()
        except sqlite3.Error as e:
            flag(35, name, "WARNING", f"data/apex.db:{table}",
                 f"{table} table missing — PCR collection has never run; "
                 "check that scheduler collect_pcr job is wired and backend has been restarted" if _missing_table(e)
                 else f"did not evaluate: {type(e).__name__}: {e}")
            continue

        if not row or not row[0]:
            flag(35, name, "WARNING", f"data/apex.db:{table}",
                 f"{table} is empty — collect_pcr cron job has never completed successfully")
            continue

        last_date        = date.fromisoformat(row[0])
        last_trading_day = _most_recent_trading_day(today - timedelta(days=1))
        if last_date < last_trading_day:
            flag(35, name, "WARNING", f"data/apex.db:{table}",
                 f"last {whose} observation is from {row[0]} ({(today - last_date).days}d ago, last trading day was "
                 f"{last_trading_day}) — collect_pcr cron job may have failed; open interest is a snapshot and is not had again")


# ── CHECK 39 — Live peak_price integrity ─────────────────────────────────────

def check39():
    """
    An open live position whose peak_price lags the prices seen since entry means
    the software trailing stop is not tracking: peak updates stopped (scheduler,
    tracker) or the price feed is failing. Either leaves the profit-lock ratchet
    working from a stale peak.

    Corrected 2026-10-10: until then the check flagged any position open > 2
    trading days with peak_price NULL or = entry_price as "trailing stop silently
    disabled". live_trades_tracker raises peak only when the current price
    exceeds it (live_trades_tracker.py:327), so peak = entry is correct for a
    position that has only fallen — ADI (entry 421.59, polls since 400.52–408.06)
    was flagged for that. The check now tests the defect itself:
      WARNING  max(signals.price since entry) > peak × (1 + 0.5%) — the tracker
               missed a higher price (tolerance covers tracker vs poll quotes)
      WARNING  no signals.price since entry after > 2 trading days — the feed
               peak tracking reads is not running for that ticker
    Opens apex.db read-only.
    """
    def _business_days_between(start: date, end: date) -> int:
        """Count Mon–Fri days in (start, end] exclusive of start."""
        n, cur = 0, start + timedelta(days=1)
        while cur <= end:
            if cur.weekday() < 5:
                n += 1
            cur += timedelta(days=1)
        return n

    name = "Live peak_price integrity"
    tolerance = 0.005
    db = REPO / "data/apex.db"
    if not require_data_file(39, name, db):
        return

    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT t.id, t.ticker, t.timestamp, t.entry_price, t.peak_price,
                   (SELECT MAX(s.price) FROM signals s
                     WHERE s.ticker = t.ticker AND s.timestamp > t.timestamp) AS max_since,
                   (SELECT COUNT(*) FROM signals s
                     WHERE s.ticker = t.ticker AND s.timestamp > t.timestamp) AS n_since
            FROM live_trades t
            WHERE t.outcome = 'OPEN'
        """).fetchall()
        conn.close()
    except Exception as e:
        flag(39, name, "WARNING", "data/apex.db:live_trades", f"could not query live_trades: {e}")
        return

    lagging, unfed, unparsed = [], [], []
    for r in rows:
        peak = r["peak_price"] or r["entry_price"]
        if r["n_since"]:
            if peak and r["max_since"] > peak * (1 + tolerance):
                lagging.append(f"{r['ticker']} (peak {peak:.2f}, max seen {r['max_since']:.2f})")
            continue
        # An unparseable entry time is named (2026-12-07, 6b): it read as age 0, so the position could never read
        # as unfed.
        try:
            age = _business_days_between(datetime.fromisoformat(r["timestamp"]).date(), date.today())
        except (TypeError, ValueError):
            unparsed.append(f"{r['ticker']} (trade {r['id']}, timestamp {r['timestamp']!r})")
            continue
        if age > 2:
            unfed.append(f"{r['ticker']} (age {age}d)")

    if lagging:
        flag(39, name, "WARNING", "data/apex.db:live_trades",
             f"{len(lagging)} open position(s) whose peak_price lags prices seen since entry — the trailing "
             f"stop is ratcheting from a stale peak: {'; '.join(lagging)}")
    if unfed:
        flag(39, name, "WARNING", "data/apex.db:signals",
             f"{len(unfed)} open position(s) with no price since entry after >2 trading days — peak tracking "
             f"has no feed: {'; '.join(unfed)}")
    if unparsed:
        flag(39, name, "WARNING", "data/apex.db:live_trades",
             f"{len(unparsed)} open position(s) with no price since entry and an entry time that cannot be parsed, "
             f"so whether peak tracking has a feed is unknown: {'; '.join(unparsed)}")


# ── CHECK 44 — Regime-conditioned aggregator weight validation ────────────────

def check44():
    """
    Sub-check A: sector_posterior_history must have entries for ≥ 7 of the last
    10 trading days — persistence is confirmed accumulating.

    Sub-check B: once 20+ trading days of history exist, verify at least two
    distinct regime buckets have appeared (bull ≥ 0.75, bear < 0.60, neutral
    between). Monotone bucket state means regime-conditioned weights never switch.

    Bucket thresholds from CHECK 9 annotation (2026-05-28, single-snapshot).
    Do not adjust thresholds until sub-check B fails — that is the empirical
    validation signal.
    """
    db = REPO / "data/apex.db"
    if not require_data_file(44, "Regime-conditioned aggregator weight validation", db):
        return

    name44 = "Regime-conditioned aggregator weight validation"
    # One read, opened mode=ro (2026-12-07, 6b): until then any OperationalError read as "table missing, never ran"
    # (CRITICAL) and sub-check B skipped a date whose read failed, so a failed read could read as one bucket.
    try:
        conn = _ro(db)
        try:
            rows_a = conn.execute("""
                SELECT COUNT(DISTINCT date) AS n
                FROM sector_posterior_history
                WHERE date >= DATE('now', '-14 days')
            """).fetchone()
            all_dates = conn.execute(
                "SELECT DISTINCT date FROM sector_posterior_history ORDER BY date DESC LIMIT 20").fetchall()
            top3_by_date = {d: conn.execute(
                "SELECT posterior FROM sector_posterior_history WHERE date = ? ORDER BY posterior DESC LIMIT 3",
                (d,)).fetchall() for (d,) in all_dates}
        finally:
            conn.close()
    except sqlite3.Error as e:
        if _missing_table(e):
            flag(44, name44, "WARNING", "data/apex.db:sector_posterior_history",
                 "sector_posterior_history table missing — insert_sector_posterior_history "
                 "never ran; regime-conditioned weights have no validation data accumulating")
        else:
            flag(44, name44, "WARNING", "data/apex.db:sector_posterior_history",
                 f"did not evaluate: {type(e).__name__}: {e}")
        return
    distinct_dates = rows_a[0] if rows_a else 0

    # Sub-check A — persistence accumulation
    if distinct_dates < 7:
        flag(44, name44, "WARNING",
             "data/apex.db:sector_posterior_history",
             f"only {distinct_dates} distinct date(s) in last 14 calendar days — "
             "persistence not accumulating; validation window cannot be built; "
             "check insert_sector_posterior_history call in EOD regime runner")
        return

    # Sub-check B — bucket switching (only once 20+ dates exist)
    if len(all_dates) < 20:
        nothing_to_judge(44, name44, "sector_posterior_history", f"sub-check B: {len(all_dates)} dates, needs 20")
        return

    buckets = set()
    for (d,) in all_dates:
        top3 = top3_by_date[d]
        if not top3:
            continue
        mean_top3 = sum(r[0] for r in top3) / len(top3)
        if mean_top3 >= 0.75:
            buckets.add("bull")
        elif mean_top3 < 0.60:
            buckets.add("bear")
        else:
            buckets.add("neutral")

    if len(buckets) == 1:
        flag(44, "Regime-conditioned aggregator weight validation", "WARNING",
             "data/apex.db:sector_posterior_history",
             f"last 20 trading days all in bucket '{next(iter(buckets))}' — "
             "regime-conditioned weights have never switched; bucket thresholds "
             "(bull≥0.75, bear<0.60) may be misplaced relative to actual posterior "
             "distribution; run retrospective bucket analysis")


# ── CHECK 46 — Profit-lock ratchet wiring integrity ──────────────────────────

def _live_keys(*keys):
    """(values, None) from REPO/data/live_config.json, or (None, cause) when the file is missing or unreadable or a
    key is absent (2026-12-07, 6b; prep raw/notes/2026-12/2026-12-03-apex-6b-broad-catch-places-prep.md item 2).
    Until then CHECK 46 and 47 read an unreadable file as their own defaults (trigger 0.02 in 46, 0.04 in 47).
    Narrow on purpose: backend.live_config.get_live_config reads production's path, not REPO, and refuses the whole
    file when any runtime key is missing."""
    path = REPO / "data/live_config.json"
    if not path.exists():
        return None, "data/live_config.json missing"
    try:
        cfg = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return None, f"data/live_config.json unreadable ({type(e).__name__}: {str(e)[:80]})"
    if not isinstance(cfg, dict):
        return None, "data/live_config.json is not an object"
    absent = [k for k in keys if k not in cfg]
    if absent:
        return None, f"data/live_config.json has no {', '.join(absent)}"
    return {k: cfg[k] for k in keys}, None


def check46():
    """
    Any open live trade where peak gain >= profit_lock_trigger_pct and
    profit_lock_activated = 0 is a wiring failure: the ratchet should have
    fired and set the flag on the cycle that first crossed the trigger.

    Freshness guard: trades entered within the last 10 minutes are excluded.
    The exit-check loop runs every 5 minutes — a brand-new position may not
    have had a cycle run yet and should not trip the check before that window.

    The flag is one-way: once set it is never cleared within a trade's lifetime.
    A finding here means _maybe_ratchet_bracket_sl() either was not called,
    raised and suppressed its own error, or replace_stop_leg failed every cycle
    since trigger was crossed. Cross-reference gate 4/6 log warnings for the
    trade_id and parent_order_id to determine which path failed.

    WARNING (CRITICAL until 2026-12-30): a position in profit-lock territory without the bracket SL ratcheted can
    give its gain back, and no more: the stop loss it was bought with rests at the broker all the while.

    Peak gain is measured from the exit anchor, as the ratchet measures it
    (live_trades_tracker._exit_anchor: signal_price, else entry_price). Since the
    2026-10-13 fill capture, entry_price is the fill and the exit rules stay on the
    signal quote; measuring from the fill raised a false CRITICAL on COP 90 and
    EOG 92 (2026-10-20: 4.3 / 4.1 % from the fill, 3.8 / 3.7 % from the anchor).
    """
    db = REPO / "data/apex.db"
    if not require_data_file(46, "Profit-lock ratchet wiring", db):
        return

    cfg, cause = _live_keys("profit_lock_trigger_pct")
    if cause:
        flag(46, "Profit-lock ratchet wiring", "WARNING", "data/live_config.json",
             f"did not evaluate: {cause}; the trigger the ratchet uses is unknown here")
        return
    trigger_pct = cfg["profit_lock_trigger_pct"]
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT id, ticker, alpaca_order_id, peak_price, profit_lock_activated, timestamp,
                   COALESCE(NULLIF(signal_price, 0), entry_price) AS anchor
            FROM live_trades
            WHERE outcome = 'OPEN'
              AND profit_lock_activated = 0
              AND peak_price IS NOT NULL
              AND (peak_price - COALESCE(NULLIF(signal_price, 0), entry_price))
                  / COALESCE(NULLIF(signal_price, 0), entry_price) >= :trigger
              AND datetime(timestamp) < datetime('now', '-10 minutes')
        """, {"trigger": trigger_pct}).fetchall()
        conn.close()
    except sqlite3.Error as e:
        flag(46, "Profit-lock ratchet wiring", "WARNING",
             "data/apex.db:live_trades",
             f"did not evaluate: live_trades unreadable ({type(e).__name__}: {e})")
        return

    for r in rows:
        peak_gain = (r["peak_price"] - r["anchor"]) / r["anchor"]
        flag(46, "Profit-lock ratchet wiring", "WARNING",
             "data/apex.db:live_trades",
             f"{r['ticker']} trade_id={r['id']} parent={r['alpaca_order_id']}: "
             f"peak_gain={peak_gain:.1%} >= trigger={trigger_pct:.1%} "
             f"but profit_lock_activated=0 — bracket SL not ratcheted; "
             f"check gate-4/6 log warnings for this trade_id")


# ── CHECK 47 — Profit-lock SL trail vs peak ───────────────────────────────────

def check47():
    """
    Continuous ratchet integrity: if profit_lock_activated fired, the SL was
    supposed to trail peak*(1-trail). A closed SL exit where exit_price < entry
    means the ratchet set a floor but stopped following the peak — one-shot bug
    recurrence or replace_stop_leg failures across multiple cycles.

    Sub-check A: open trades with profit_lock_activated=True and peak_price
    materially above the ratchet floor — flagged when peak gain exceeds trigger
    by more than 2× and profit_lock_activated has been set for >30 min. This is
    a proxy for "ratchet should have moved SL further but may not have."

    Sub-check B: closed SL exits where profit_lock_activated=True but
    exit_price < entry_price — the ratcheted SL fired below entry, which means
    the trail was set but didn't protect the gain at all.
    """
    db = REPO / "data/apex.db"
    if not require_data_file(47, "Profit-lock SL trail vs peak", db):
        return

    cfg, cause = _live_keys("profit_lock_trigger_pct", "profit_lock_trail_pct")
    if cause:
        flag(47, "Profit-lock SL trail vs peak", "WARNING", "data/live_config.json",
             f"did not evaluate: {cause}; the trigger and trail the ratchet uses are unknown here")
        return
    trigger_pct, trail_pct = cfg["profit_lock_trigger_pct"], cfg["profit_lock_trail_pct"]
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row

        # Sub-check A: open trades where peak gain >> trigger but flag set >30 min ago
        open_rows = conn.execute("""
            SELECT id, ticker, peak_price, profit_lock_activated,
                   COALESCE(NULLIF(signal_price, 0), entry_price) AS anchor
            FROM live_trades
            WHERE outcome = 'OPEN'
              AND profit_lock_activated = 1
              AND peak_price IS NOT NULL
              AND (peak_price - COALESCE(NULLIF(signal_price, 0), entry_price))
                  / COALESCE(NULLIF(signal_price, 0), entry_price) >= :double_trigger
              AND datetime(timestamp) < datetime('now', '-30 minutes')
        """, {"double_trigger": trigger_pct * 2}).fetchall()

        for r in open_rows:
            peak_gain    = (r["peak_price"] - r["anchor"]) / r["anchor"]   # the ratchet's anchor (CHECK 46)
            ratchet_floor = r["peak_price"] * (1 - trail_pct)
            flag(47, "Profit-lock SL trail vs peak", "WARNING",
                 "data/apex.db:live_trades",
                 f"{r['ticker']} trade_id={r['id']}: peak_gain={peak_gain:.1%} "
                 f"(>2x trigger={trigger_pct:.1%}), ratchet floor should be ~${ratchet_floor:.2f} — "
                 f"verify Alpaca SL leg is tracking peak, not frozen at initial ratchet price")

        # Sub-check B: closed SL exits where ratchet was set but exit below entry
        closed_rows = conn.execute("""
            SELECT id, ticker, entry_price, exit_price, peak_price, exited_at
            FROM live_trades
            WHERE outcome != 'OPEN'
              AND exit_reason = 'SL'
              AND profit_lock_activated = 1
              AND exit_price IS NOT NULL
              AND exit_price < entry_price
              AND datetime(exited_at) > datetime('now', '-7 days')
        """).fetchall()

        for r in closed_rows:
            peak_gain = f"{(r['peak_price'] - r['entry_price']) / r['entry_price']:.1%}" if r["peak_price"] else "unknown"
            flag(47, "Profit-lock SL trail vs peak", event_level(r["exited_at"]),
                 "data/apex.db:live_trades",
                 f"{r['ticker']} trade_id={r['id']}: SL exit at ${r['exit_price']:.2f} "
                 f"< entry ${r['entry_price']:.2f} despite profit_lock_activated=True "
                 f"(peak_gain={peak_gain}) — "
                 f"ratchet set a floor but trail did not follow peak; check replace_stop_leg log errors")

        conn.close()
    except sqlite3.Error as e:
        flag(47, "Profit-lock SL trail vs peak", "WARNING",
             "data/apex.db:live_trades",
             f"did not evaluate: live_trades unreadable ({type(e).__name__}: {e})")


# ── CHECK 55 — IPO sentiment consecutive-zero detection ──────────────────────

def check55():
    """
    Flag if ipo_sentiment total_ipos has been 0 for 3+ consecutive logged days.

    A single zero day is not actionable — genuine IPO activity is sparse
    enough that 0 confirmed listings in a 30-day window happens routinely.
    But 3+ consecutive zeros is a pipeline-regression signal: the 2026-06-15
    bug (redundant `q` param → EDGAR 500s, `entity_name`/`display_names`
    field mismatch, filer-CIK-vs-issuer-CIK) produced exactly this pattern
    (total=0, risk_off=True) every single day with no error visible in the
    happy-path log line. See PRE_FIX_CONTAMINATION_DATE in ipo_sentiment.py.
    """
    # A false zero in an input nothing reads costs nothing (2026-12-23), and a line every night about it is read as one that does (2026-12-27).
    from backend.regime.regime_bayes import IPO_LR_NEUTRAL
    if IPO_LR_NEUTRAL:
        nothing_to_judge(55, "IPO sentiment consecutive-zero", "backend/regime/regime_bayes.py:IPO_LR_NEUTRAL",
                         "no decision reads it: the term runs at 1 in both books. Before it is used again: a listing is counted only while its filing is "
                         "under 30 days old (ADVI, listed 2026-12-09, left the count 2026-12-18)")
        return
    history_path = REPO / "data/ipo_sentiment_history.json"
    if not require_data_file(55, "IPO sentiment consecutive-zero", history_path):
        return

    try:
        entries = json.loads(history_path.read_text())
    except Exception as e:
        flag(55, "IPO sentiment consecutive-zero", "WARNING",
             "data/ipo_sentiment_history.json",
             f"could not read history: {e}")
        return

    recent = sorted(entries, key=lambda e: e["date"])[-3:]
    if len(recent) == 3 and all(e.get("total_ipos", 0) == 0 for e in recent):
        dates = ", ".join(e["date"] for e in recent)
        # The first cause found: a listing leaves the count when its last filing is 30 days old, however new it is.
        flag(55, "IPO sentiment consecutive-zero", "WARNING",
             "data/ipo_sentiment_history.json",
             f"total_ipos=0 for 3 consecutive logged days ({dates}) — "
             "a listing is counted only while its filing is under 30 days old (ADVI, listed "
             "2026-12-09, left the count 2026-12-18); else verify against CHECK 56 (EDGAR S-1 smoke test), and if EDGAR "
             "itself is healthy this points to a pipeline regression in backend/regime/ipo_sentiment.py")


# ── CHECK 56 — EDGAR S-1 search API smoke test ───────────────────────────────

def check56():
    """
    Hit EDGAR full-text search directly for S-1 filings in the last 30 days
    and assert hit count > 0.

    This is independent of ipo_sentiment.py's parsing/dedup/CIK-resolution
    logic — it catches API-level breakage (param rejection, schema changes,
    rate limiting, outage) that CHECK 55 alone can't distinguish from a
    pipeline bug. S-1 filings are continuous and frequent (~200+ in any
    30-day window); 0 hits or a non-200 response means EDGAR itself is
    broken or unreachable, not that IPO activity is genuinely zero.
    """
    end   = date.today()
    start = end - timedelta(days=30)

    try:
        resp = requests.get(
            "https://efts.sec.gov/LATEST/search-index",
            params={
                "forms":     "S-1",
                "dateRange": "custom",
                "startdt":   start.isoformat(),
                "enddt":     end.isoformat(),
            },
            headers={
                "User-Agent": "apex-trading-system contact@apex.local",
                "Accept":     "application/json",
            },
            timeout=15,
        )
        resp.raise_for_status()
        total = resp.json().get("hits", {}).get("total", {}).get("value", 0)
    except Exception as e:
        flag(56, "EDGAR S-1 search API smoke test", "WARNING",
             "backend/regime/ipo_sentiment.py",
             f"EDGAR search-index request failed: {e}")
        return

    if total == 0:
        flag(56, "EDGAR S-1 search API smoke test", "WARNING",
             "backend/regime/ipo_sentiment.py",
             f"EDGAR returned 0 S-1 filings for {start} to {end} — "
             f"S-1 filings are continuous; 0 indicates EDGAR API "
             f"breakage (param rejection, schema change, rate limit)")


# ── CHECK 75 — Prior-close fallback rate ─────────────────────────────────────

def check75():
    """
    Flag when `_compute_apex_day_pnl`'s prior-close fallback fires, measured
    against a denominator — the "prior-close legs processed=N fallbacks=M"
    line the runner emits whenever a carried-over exit is handled.

    The fallback is designed for a rare transient (one Alpaca fetch failing);
    each hit replaces a daily-P&L leg with a lifetime one and the number
    stays plausible. 2026-09-14: the path had failed on every carried-over
    exit since the 08-12 dual-P&L fix shipped — `get_prior_close` queried
    `end=now`, which the free data plan rejects ("subscription does not
    permit querying recent SIP data") — and no run of the fix ever produced a
    real daily figure. Five of fifteen retained log days carried the warning;
    it read as an acceptable degradation because each line was individually
    reasonable. A logged fallback with no rate check is a silent one.

    Two-term observable (same day, second revision): counting only the
    WARNING would report green on a path that was never exercised — a zero
    numerator over a zero denominator is this check's own instance of the
    failure class it was built for. So: no denominator line in the window →
    SKIPPED ("path not exercised"), never ✓. Window is the three most recent
    log days. WARNING if any fallback in a day with legs, and the text says when it was two or
    more such days. Host-only (reads logs/), SKIPPED in CI and merged from
    the host's state report. Pre-revision logs (before this line existed)
    carry only the WARNING; those are counted as fallbacks with an unknown
    denominator so the historical failure still surfaces.
    """
    import re as _re
    log_dir = REPO / "logs"
    if not require_data_file(75, "Prior-close fallback rate", log_dir,
                             "app log directory is host-only"):
        return
    legs, fell = {}, {}
    for path in sorted(log_dir.glob("apex_*.log"))[-3:]:
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        day = path.stem.removeprefix("apex_")
        for m in _re.finditer(r"prior-close legs processed=(\d+) fallbacks=(\d+)", text):
            legs[day] = legs.get(day, 0) + int(m.group(1))
            fell[day] = fell.get(day, 0) + int(m.group(2))
        if day not in legs:
            n = text.count("no prior close for")
            if n:
                fell[day] = n   # pre-denominator log: fallbacks known, legs unknown
    bad = {d: n for d, n in fell.items() if n}
    if bad:
        detail = ", ".join(
            f"{d} {n}/{legs[d]}" if d in legs else f"{d} {n}/?" for d, n in sorted(bad.items())
        )
        flag(75, "Prior-close fallback rate", "WARNING",
             "backend/brokers/alpaca.py:get_prior_close",
             f"prior-close fallback fired on {len(bad)} of the last 3 log day(s) "
             f"(fallbacks/legs: {detail}) — every hit replaces a daily-P&L leg with "
             f"lifetime P&L in _compute_apex_day_pnl. One day: check Alpaca "
             f"data-plan / network. Two or more: the fetch path is broken, not "
             f"flaky — the daily realized figure has been wrong on each of those days.")
        return
    if not any(legs.values()):
        skipped.append((75, "Prior-close fallback rate", "logs/",
                        "no carried-over exit processed in the last 3 log days — "
                        "path not exercised, zero fallbacks is not evidence"))


# ── CHECK 77 — Posterior history provenance and gap count ────────────────────

def _nyse_sessions(start: date, end: date) -> list[date]:
    """NYSE sessions in [start, end] from the exchange calendar — never inferred from the
    data being checked: something polls on holidays and Sundays (sector_snapshots has
    11-row days on 2026-09-07 and 2026-09-13), so "a row exists for D" is not evidence
    D was a session."""
    import pandas_market_calendars as mcal
    sched = mcal.get_calendar("NYSE").schedule(start_date=start.isoformat(), end_date=end.isoformat())
    return [ts.date() for ts in sched.index]


CHECK77_LIVE_STATE = "live state ≠ history"


def _check77_live_state(name: str, db, rows) -> None:
    """
    Sub-check (3): sector_posteriors (the live state the next session decays from)
    must equal the latest sector_posterior_history row for every sector in it, and
    regime_result_cache.json must be dated that same session.

    Why (2026-09-26): run_eod_regime's overwrite=True re-ran a persisted session
    from live state that already included it — sector_posteriors and the cache took
    the double-counted values while history kept the original. Sub-check (1) judges
    history rows only, so it could never see this; nothing checked the three
    writers against each other. The escape is removed (apex dc33663) and the two DB
    writes are one transaction (persist_session_posteriors), so this should never
    fire; it is the check that would see the class if another path reopens it.

    Detection window — the honest limit: this sees a divergence only until the
    next session's EOD run. That run decays from the wrong live state and writes
    the result into history, after which live and history agree again and are both
    wrong. A durable check is a replay of history against itself on a DB copy
    (scripts/replay_eod_regime.py), filed as a candidate, not built. The
    millisecond gap between the two DB writes that existed before 2026-09-26 is
    closed by the transaction; the cache file is written after it and can lag by
    the length of one run.
    """
    try:
        conn = sqlite3.connect(db)
        live = dict(conn.execute("SELECT sector, posterior FROM sector_posteriors").fetchall())
        conn.close()
    except Exception as e:
        flag(77, name, "WARNING", "data/apex.db:sector_posteriors",
             f"{CHECK77_LIVE_STATE}: could not query sector_posteriors: {e}")
        return
    hist_rows = [(d, s) for d, s, _ in rows]
    latest = max(d for d, _ in hist_rows)
    try:
        conn = sqlite3.connect(db)
        hist = dict(conn.execute(
            "SELECT sector, posterior FROM sector_posterior_history WHERE date = ?", (latest,)).fetchall())
        conn.close()
    except Exception as e:
        flag(77, name, "WARNING", "data/apex.db:sector_posterior_history",
             f"{CHECK77_LIVE_STATE}: could not read {latest}: {e}")
        return
    diffs = []
    for sector, hp in sorted(hist.items()):
        lp = live.get(sector)
        if lp is None:
            diffs.append(f"{sector}: history {hp:.4f}, no live row")
        elif abs(lp - hp) > 1e-9:
            diffs.append(f"{sector}: live {lp:.4f} vs history {hp:.4f}")
    cache_note = ""
    cache = REPO / "data/regime_result_cache.json"
    if cache.exists():
        try:
            cdate = json.loads(cache.read_text()).get("date")
        except Exception as e:
            cdate = f"unreadable ({e})"
        if cdate != latest:
            cache_note = f"result cache dated {cdate}, history's latest session {latest}"
    if diffs or cache_note:
        parts = ([f"{len(diffs)} sector(s) differ from history {latest} — " + "; ".join(diffs[:6])
                  + (" …" if len(diffs) > 6 else "")] if diffs else []) + ([cache_note] if cache_note else [])
        flag(77, name, "WARNING", "backend/regime/regime_bayes.py:_save_session_posteriors",
             f"{CHECK77_LIVE_STATE}: {' | '.join(parts)}. The next session decays from the live "
             f"state; once it runs, the divergence is written into history and this check goes "
             f"quiet. Recompute from {latest}'s predecessor with scripts/replay_eod_regime.py "
             f"(DB copy first) before the next 08:30 ET run.")


def check77():
    """
    sector_posterior_history: every row must have been written at or after the
    16:15 ET close of its own date, and every NYSE session since the series
    began must have a row. (Since 2026-09-22 the scheduled run is 08:30 ET on
    the next session, FOR the previous one — written_at is then the next
    morning, which the provenance rule below accepts; the gap rule's last_due
    is the session before today, unchanged.)

    Two defects this replaces a row count with. (1) Provenance: before
    2026-09-16 the startup catch-up stamped the restart date, not the missed
    date, and INSERT OR IGNORE then discarded the genuine write for that date
    — a present, countable, wrong row (2026-09-03 written 11:20 ET from 09-02
    close data; 2026-09-08 written 10:45 ET mid-session, "catching up" Labor
    Day). A row-count check passes both. So: any row whose written_at (NY
    date) differs from its date, or whose written_at time-of-day is before
    16:15 ET, is a WARNING. Rows with written_at NULL predate the column and
    are reported as a count, not judged. (2) Gap count: CHECK 44 sub-check A
    asks for 7 of the last 10 sessions — a rolling tolerance that never sums.
    14 of 81 sessions were missing on 2026-09-16 and it had never said so.
    WARNING when a session in the trailing 3 is absent; the cumulative share is
    INFO, a history nobody can mend. Sessions come
    from the NYSE calendar, not from the data.
    """
    from datetime import datetime, timezone
    name = "Posterior history provenance and gap count"
    db = REPO / "data/apex.db"
    if not require_data_file(77, name, db):
        return
    try:
        conn = sqlite3.connect(db)
        rows = conn.execute(
            "SELECT date, sector, written_at FROM sector_posterior_history ORDER BY date"
        ).fetchall()
        conn.close()
    except Exception as e:
        flag(77, name, "WARNING", "data/apex.db:sector_posterior_history",
             f"could not query sector_posterior_history: {e}")
        return
    if not rows:
        flag(77, name, "WARNING", "data/apex.db:sector_posterior_history",
             "table empty — EOD regime has never persisted")
        return

    # (1) provenance — the single invariant: a row for date D must have been written
    # at or after 16:15 ET on D, otherwise its inputs could not have been D's close.
    # A catch-up or replay row written days later is fine (inputs are read as-of D);
    # the old catch-up's 09-03 row written 11:20 ET on 09-03 is not.
    bad, unstamped = [], 0
    for d, sector, wa in rows:
        if not wa:
            unstamped += 1
            continue
        try:
            w = datetime.fromisoformat(wa)
        except ValueError:
            bad.append(f"{d}/{sector}: unparseable written_at {wa!r}")
            continue
        if w.tzinfo is None:
            w = w.replace(tzinfo=timezone.utc)
        cutoff = datetime.combine(date.fromisoformat(d), datetime.min.time().replace(hour=16, minute=15), tzinfo=NY)
        if w < cutoff:
            bad.append(f"{d}/{sector}: written {w.astimezone(NY):%Y-%m-%d %H:%M} ET, before that date's 16:15 close")
    if bad:
        flag(77, name, "WARNING", "backend/scheduler.py:_check_missed_eod_regime",
             f"{len(bad)} row(s) written before their own date's close — "
             f"{'; '.join(bad[:6])}{' …' if len(bad) > 6 else ''}. Such a row also "
             f"blocks the genuine write (INSERT OR IGNORE) and feeds the next day's prior; "
             f"repair with scripts/replay_eod_regime.py, do not delete in place.")

    # (3) live-state agreement (2026-09-26)
    _check77_live_state(name, db, rows)

    # (2) gap count against the exchange calendar
    have  = {d for d, _, _ in rows}
    first = date.fromisoformat(min(have))
    # Anchor declared, not inherited (see last_due_session's rule in _audit_core):
    # eod_regime writes session S's posterior at 08:30 ET on the session AFTER S,
    # so S is not due until then. Identical to the previous
    # _most_recent_trading_day(today - 1) at the 16:33 ET audit slot; it differs,
    # correctly, when the check runs before 08:30 ET (CI at 01:00 UTC, an early
    # manual run), where the old anchor could call a posterior missing hours
    # before it was due.
    last_due = last_due_session("0830", due_offset_sessions=1)
    if last_due is None:
        nothing_to_judge(77, name, "audit/_audit_core.py:last_due_session", "no session due yet")
        return
    sessions = _nyse_sessions(first, last_due)
    missing  = [s.isoformat() for s in sessions if s.isoformat() not in have]
    # Event vs level (2026-09-16, second pass): a gap in the trailing 3 sessions
    # is an event — the EOD window failed this week and a run can act on it.
    # The cumulative share is a level: 13 July–August holes are unrepairable
    # (no written_at, logs rotated) and would be told on every run until the
    # series outgrows them, which is wallpaper, not an alert.
    if sessions:
        share = len(missing) / len(sessions)
        new_gaps = [m for m in missing if m >= sessions[-3].isoformat()] if len(sessions) >= 3 else missing
        if new_gaps:
            flag(77, name, "WARNING", "backend/scheduler.py:eod_regime",
                 f"posterior row missing for {', '.join(new_gaps)} — a session in the trailing 3 "
                 f"with no EOD write; the sequential prior decays on stale state from here. "
                 f"Replay with scripts/replay_eod_regime.py (inputs retained). "
                 f"Cumulative {len(missing)}/{len(sessions)} since {first}.")
        elif missing:
            level = "above" if share > 0.10 else "within"
            # INFO since 2026-10-10: a standing level re-lists the same unrepairable
            # history every night, and every non-INFO finding is a weekend-bundle item
            # to decide. The event (trailing 3) is told as one; the level stays visible.
            flag(77, name, "INFO", "data/apex.db:sector_posterior_history",
                 f"{len(missing)} of {len(sessions)} NYSE sessions since {first} have no posterior row "
                 f"({share:.0%}, {level} the 10% line); none in the trailing 3. Most recent gaps: "
                 f"{', '.join(missing[-8:])}. Standing level, not an event — the July–August holes "
                 f"are unadjudicable (no written_at, logs rotated).")


_C78_TABLES = (("lock4_pcr_history", "yfinance"), ("pcr_history_alpaca", "Alpaca"))     # Alpaca's decides from 2026-12-28 (R237 a)


def _c78_last_due(name: str) -> date | None:
    """The newest session whose collection should be written: today from 16:30 ET, once collect_pcr has said it is done."""
    # Anchor declared, not inherited (see last_due_session's rule in _audit_core).
    # collect_pcr runs 16:30 ET on the session itself, so today counts from 16:30 —
    # the audit's own slot is 16:33 ET. Until 2026-09-23 this read
    # _most_recent_trading_day(today - 1), copied from CHECK 77, whose producer
    # runs the NEXT morning; 78 therefore could not report a failed collection on
    # the night it failed and first fired one night late.
    last_due = last_due_session("1630", due_offset_sessions=0)
    if last_due is None:
        nothing_to_judge(78, name, "audit/_audit_core.py:last_due_session", "no session due yet")
        return None
    # Completion gate (2026-09-23). The anchor above counts today from 16:30 ET,
    # and this audit publishes at 16:33 — measured slack 87 s against a ~93 s
    # collection, i.e. under one job-length. So drop the newest session back to
    # the previous one unless collect_pcr says it finished writing it. Absence of
    # the marker means "not finished yet", never "missing": an unfinished
    # collection must not be reported as an irrecoverable gap.
    # An unreadable marker is named (2026-12-07, 6b) and keeps the drop-back: absent means "not finished" by the rule
    # above; a corrupt one read the same way silently.
    done_path = REPO / "data/pcr_collect_done.json"
    done_date = None
    if done_path.exists():
        try:
            marker = json.loads(done_path.read_text())
            if not isinstance(marker, dict):
                raise ValueError(f"not an object: {type(marker).__name__}")
            done_date = marker.get("date")
        except (OSError, ValueError) as e:
            flag(78, name, "WARNING", "data/pcr_collect_done.json",
                 f"data/pcr_collect_done.json unreadable ({type(e).__name__}: {str(e)[:80]}); the newest session "
                 f"is judged unfinished")
    if done_date != last_due.isoformat():
        last_due = last_due_session("1630", due_offset_sessions=1)
        if last_due is None:
            nothing_to_judge(78, name, "audit/_audit_core.py:last_due_session", "no earlier session due")
    return last_due


def _p25_read() -> bool:
    """Whether a book judges put/call by each ticker's own history; a file that cannot be read counts as one that does."""
    for book in ("demo", "live"):
        try:
            mode = json.loads((REPO / f"data/{book}_config.json").read_text()).get("l5_positioning_leading_mode", "per_ticker_p25")
        except (OSError, ValueError):
            mode = "per_ticker_p25"
        if mode == "per_ticker_p25":
            return True
    return False


def _c78_gaps(name: str, table: str, whose: str, have: set[str], last_due: date) -> None:
    """One source's table against the calendar, from its own first day."""
    if not have:
        flag(78, name, "WARNING", f"data/apex.db:{table}",
             "table empty — collect_pcr has never completed")
        return
    first = date.fromisoformat(min(have))
    sessions = _nyse_sessions(first, last_due)
    if not sessions:
        nothing_to_judge(78, name, f"data/{table}", f"no NYSE session in {first}..{last_due}")
        return
    missing = [s.isoformat() for s in sessions if s.isoformat() not in have]
    share   = len(missing) / len(sessions)
    # Event vs level, same split as CHECK 77: a gap in the trailing 3 sessions is
    # the window having failed this week (one thing to act on); the cumulative
    # share is irrecoverable history.
    new_gaps = [m for m in missing if m >= sessions[-3].isoformat()] if len(sessions) >= 3 else missing
    if new_gaps:
        flag(78, name, "WARNING", "backend/scheduler.py:collect_pcr",
             f"no {whose} PCR rows for {', '.join(new_gaps)} — a session in the trailing 3 with no 16:30 ET "
             f"collection; open interest is a snapshot, this cannot be backfilled. "
             f"Cumulative {len(missing)}/{len(sessions)} since {first}.")
    elif missing:
        level = "above" if share > 0.10 else "within"
        # INFO since 2026-10-10, as CHECK 77: the history cannot be backfilled (OI is a
        # snapshot); only a new gap is a decision.
        flag(78, name, "INFO", f"data/apex.db:{table}",
             f"{len(missing)} of {len(sessions)} NYSE sessions since {first} have no {whose} PCR rows "
             f"({share:.0%}, {level} the 10% line); none in the trailing 3. Most recent gaps: "
             f"{', '.join(missing[-8:])}. Standing level: "
             + (f"the per-ticker P25 calibration reads a {1 - share:.0%}-present sample." if _p25_read()
                else "no book reads a ticker's own history today; it is kept for a lock that would."))


def check78():
    """
    lock4_pcr_history and pcr_history_alpaca: every NYSE session since each
    source's collection began must have PCR rows. Cumulative gap count against
    the exchange calendar — never inferred from the data. Both since 2026-12-28:
    until then Alpaca's evening could fail for every name under a green row,
    and its count is the one that decides (R237 a).

    CHECK 35 asks whether the most recent session landed (freshness). That
    clears the moment any one day is collected and says nothing about the
    days that were not: on 2026-09-16 the series was 38 of 80 sessions
    present (47%) under a green CHECK 35 row, because the host was up at
    16:15 on the latest day. PCR open interest is a snapshot with no history
    — a missed session is irrecoverable — which is exactly why the gap count
    is the quantity that matters (schedule-earning test clause b': the gap
    detector counts rows against the trading calendar). CHECK 35 is kept for
    the next-morning "yesterday didn't land" alert; this check is the
    cumulative reading.
    """
    name = "PCR history gap count"
    db = REPO / "data/apex.db"
    if not require_data_file(78, name, db):
        return
    have: dict[str, set[str]] = {}
    for table, _whose in _C78_TABLES:
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            have[table] = {r[0] for r in conn.execute(f"SELECT DISTINCT date FROM {table}").fetchall()}
            conn.close()
        except sqlite3.Error as e:
            flag(78, name, "WARNING", f"data/apex.db:{table}",
                 f"could not query {table}: {e}")
    last_due = _c78_last_due(name) if any(have.values()) else None
    for table, whose in _C78_TABLES:
        if table in have and (last_due is not None or not have[table]):
            _c78_gaps(name, table, whose, have[table], last_due)


# ── CHECK 89 — live entry recorded at the fill ───────────────────────────────

C89_CAPTURE_GRACE_MIN = 30   # a market bracket fills in seconds; the tracker polls every few minutes


def check89(now: datetime | None = None) -> None:
    """
    CHECK 89 — every live entry since the paper reset carries its fill, not the quote.

    Traced 2026-10-12: entry_price was signal["price"] on 56/56 since-reset rows
    (|slip| mean 0.39%, max 2.80% UNH 07-17), recorded realized $17.94 above the
    broker's fills. Since 2026-10-13 the tracker replaces entry_price with the parent
    order's filled_avg_price and stamps entry_filled_at; signal_price keeps the quote.
    This reads that back, so a capture that stops (a changed order shape, a new entry
    path that bypasses the tracker, an order that never fully filled) shows as rows.

      WARNING  rows older than C89_CAPTURE_GRACE_MIN with entry_filled_at NULL —
               their P&L is booked on the quote; names tickers and ids
      WARNING  signal_price/entry_filled_at columns missing (migration not run)
      INFO     coverage (captured / population) and slip: mean |slip|, the largest,
               count over 1% — the input to the TP/SL re-anchor ruling
      WARNING  a time-stop or regime close booked at the quote this week (exit_confidence
               QUOTE_EXIT: its own order unfilled within the readback, audit finding 5,
               R064 a, 2026-11-14), with the close order to reconcile; INFO the total
    Population: live_trades with an order id, timestamp >= live_account_since
    (data/live_config.json), any outcome. SKIPPED without apex.db.
    """
    from backend.db import ENTRY_FILL_EXCEPTED as C89_EXCEPTED
    from backend.db import QUOTE_EXIT, RECONCILED
    name = "live entry recorded at the fill"
    db = REPO / "data/apex.db"
    if not require_data_file(89, name, db):
        return
    now = now or datetime.now(timezone.utc)
    try:
        since = json.loads((REPO / "data/live_config.json").read_text()).get("live_account_since") or "0000"
    except Exception as e:
        flag(89, name, "WARNING", "data/live_config.json", f"live_account_since unreadable ({e}) — population unbounded")
        since = "0000"
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        cols = {r[1] for r in conn.execute("PRAGMA table_info(live_trades)")}
        if not {"signal_price", "entry_filled_at"} <= cols:
            conn.close()
            flag(89, name, "WARNING", "backend/db_schema.py:init_db",
                 "live_trades has no signal_price/entry_filled_at — the 2026-10-13 migration has not run")
            return
        rows = conn.execute(
            "SELECT id, ticker, timestamp, entry_price, signal_price, entry_filled_at, outcome, "
            "exit_reason, exited_at, exit_confidence "
            "FROM live_trades WHERE alpaca_order_id IS NOT NULL AND timestamp >= ? ORDER BY timestamp",
            (since,)).fetchall()
        conn.close()
    except Exception as e:
        flag(89, name, "WARNING", "data/apex.db:live_trades", f"could not query: {e}")
        return

    cutoff = now - timedelta(minutes=C89_CAPTURE_GRACE_MIN)
    excepted = [r for r in rows if r["id"] in C89_EXCEPTED and r["entry_filled_at"] is None]
    missing = [r for r in rows if r["entry_filled_at"] is None and r["id"] not in C89_EXCEPTED
               and datetime.fromisoformat(r["timestamp"]) < cutoff]
    if missing:
        flag(89, name, "WARNING", "data/apex.db:live_trades",
             f"{len(missing)} live entr{'y' if len(missing) == 1 else 'ies'} since {since} without a captured fill "
             f"(P&L on the quote): " + ", ".join(f"{r['ticker']} id={r['id']} {r['timestamp'][:10]} {r['outcome']}"
                                                  for r in missing[:8]))
    filled = [r for r in rows if r["entry_filled_at"] is not None and r["signal_price"]]
    if filled:
        slips = [(r["entry_price"] / r["signal_price"] - 1, r) for r in filled]
        big = max(slips, key=lambda x: abs(x[0]))
        flag(89, name, "INFO", "data/apex.db:live_trades",
             f"{len(filled)}/{len(rows)} entries at the fill; |slip| mean "
             f"{sum(abs(x) for x, _ in slips) / len(slips):.2%}, largest {big[0]:+.2%} "
             f"({big[1]['ticker']} {big[1]['timestamp'][:10]}), {sum(1 for x, _ in slips if abs(x) > 0.01)} over 1%"
             + (f"; excepted: " + "; ".join(f"id={r['id']} {C89_EXCEPTED[r['id']]}" for r in excepted)
                if excepted else ""))
        week = now - timedelta(days=C89_SLIP_WINDOW_DAYS)
        wide = [(x, r) for x, r in slips if abs(x) > C89_SLIP_WARN and datetime.fromisoformat(r["timestamp"]) >= week]
        if wide:
            flag(89, name, event_level(max(r["timestamp"] for _, r in wide), now.date()), "data/apex.db:live_trades",
                 f"{len(wide)} entr{'y' if len(wide) == 1 else 'ies'} this week filled over "
                 f"{C89_SLIP_WARN:.0%} from the quote the TP/SL legs are anchored on: "
                 + ", ".join(f"{r['ticker']} id={r['id']} {x:+.2%}" for x, r in wide[:8])
                 + " — the TP/SL re-anchor ruling (a, 2026-10-31) is reopened with a real case")
    quoted = [r for r in rows if (r["exit_confidence"] or "").startswith(QUOTE_EXIT)]
    if quoted:
        week = now - timedelta(days=C89_SLIP_WINDOW_DAYS)
        recent = [r for r in quoted if r["exited_at"] and datetime.fromisoformat(r["exited_at"]) >= week]
        if recent:
            flag(89, name, "WARNING", "data/apex.db:live_trades",
                 f"{len(recent)} close(s) this week booked at the quote, the close order unfilled within the "
                 f"readback: " + "; ".join(f"{r['ticker']} id={r['id']} {r['exit_reason']} — {r['exit_confidence']}"
                                           for r in recent[:8])
                 + " — reconcile each against the broker's fill")
        flag(89, name, "INFO", "data/apex.db:live_trades",
             f"{len(quoted)} close(s) booked at the quote since {since} ({QUOTE_EXIT}, audit finding 5)")
    reconciled = [r for r in rows if (r["exit_confidence"] or "").startswith(RECONCILED)]
    if reconciled:   # 2026-12-12: a QUOTE_EXIT row corrected to its fill (db.correct_exit_fill) is counted, not warned
        flag(89, name, "INFO", "data/apex.db:live_trades",
             f"{len(reconciled)} quote-booked close(s) since {since} reconciled to the broker's fill: "
             + ", ".join(f"{r['ticker']} id={r['id']}" for r in reconciled[:8]))
    _check89_broker_unknown(db, since, now)
    _check89_broker_reads(db, since, now)
    _check89_entry_status(db, since, now)
    _check89_reconcile(now)


def _check89_broker_unknown(db, since: str, now: datetime) -> None:
    """Entries whose submit raised and whose readback by client order id failed too (2026-11-14, order item 7c): the
    position may stand at Alpaca with no live_trades row. Since the E1 remainder (2026-11-28, R152 b) the exit pass
    re-reads each and stores the outcome on live_gate_history.broker_reread: CRITICAL (WARNING until 2026-12-30) for every
    row still open (not yet re-read, every re-read failed, or found standing and not yet resolved, which halts the gate), at
    any age, since an open one cannot age out of being open; INFO the resolved total when not 0. Before the column exists
    (the backend not restarted since the build) the old reading applies: this week's rows, and an INFO naming the gap."""
    name = "live entry recorded at the fill"
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        has_col = "broker_reread" in [r[1] for r in conn.execute("PRAGMA table_info(live_gate_history)")]
        col = "broker_reread" if has_col else "NULL"
        rows = conn.execute(f"SELECT ticker, timestamp, outcome_reason, {col} FROM live_gate_history "
                            "WHERE outcome_reason LIKE 'broker_unknown%' AND timestamp >= ? ORDER BY timestamp",
                            (since,)).fetchall()
        conn.close()
    except Exception as e:
        flag(89, name, "WARNING", "data/apex.db:live_gate_history", f"could not query broker_unknown rows: {e}")
        return
    if not has_col:
        flag(89, name, "INFO", "data/apex.db:live_gate_history",
             "live_gate_history.broker_reread not migrated yet (the backend has not started since the E1 remainder "
             "build): broker_unknown rows read without their re-read outcome")
        week = (now - timedelta(days=C89_SLIP_WINDOW_DAYS)).isoformat()
        open_rows = [r for r in rows if r[1] >= week]
    else:
        open_rows = [r for r in rows if r[3] is None or r[3].startswith(("failed", "found"))]
    if open_rows:
        flag(89, name, "CRITICAL", "data/apex.db:live_gate_history:broker_unknown",
             f"{len(open_rows)} broker_unknown entr{'y' if len(open_rows) == 1 else 'ies'} still open (the order may "
             f"stand with no row; a found one halts the gate until resolve_broker_unknown): "
             + "; ".join(f"{r[0]} {r[1][:16]} {(r[3] or 'not re-read')[:80]}" for r in open_rows[:5]))
    resolved = len(rows) - len(open_rows) if has_col else 0
    if resolved:
        flag(89, name, "INFO", "data/apex.db:live_gate_history",
             f"{resolved} broker_unknown entr{'y' if resolved == 1 else 'ies'} resolved since {since} (not placed, or "
             f"cancelled or closed at the broker)")


C89_ENTRY_NOT_RECEIVED = ("rejected", "canceled", "expired")   # brokers/alpaca.py ENTRY_NOT_RECEIVED (Alpaca's words)


def _check89_entry_status(db, since: str, now: datetime) -> None:
    """The entry order's status read back after the submit (E1, 2026-11-28, R102 d; live_trades.entry_order_status).
    WARNING for this week's entries whose readback failed ("unread: ...") or read a status Alpaca did not take
    (rejected, canceled, expired): reconcile each against the broker. Rows before the build (C89_STATUS_SINCE) hold
    NULL and are not counted (backend.db.ENTRY_STATUS_SINCE); a row after it with NULL is a WARNING of its own (R163 a, 2026-11-30): every live entry
    goes through _submit_entry, which always sets the status, so NULL means the readback never ran (a serving process
    older than the build, or an insert path that bypasses it), which until then no line showed. INFO on every run, 0
    included, with the entries since the build split by outcome, so the first real readback is seen (silent zero)."""
    from backend.db import ENTRY_STATUS_SINCE as C89_STATUS_SINCE
    name = "live entry recorded at the fill"
    cut = max(since, C89_STATUS_SINCE)
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = conn.execute("SELECT ticker, timestamp, entry_order_status FROM live_trades "
                            "WHERE timestamp >= ? ORDER BY timestamp", (cut,)).fetchall()
        conn.close()
    except Exception as e:
        flag(89, name, "WARNING", "data/apex.db:live_trades", f"could not query entry_order_status: {e}")
        return
    week = (now - timedelta(days=C89_SLIP_WINDOW_DAYS)).isoformat()
    missing = [r for r in rows if r[2] is None]
    bad = [r for r in rows if r[2] is not None and (r[2].startswith("unread") or r[2] in C89_ENTRY_NOT_RECEIVED)]
    recent = [r for r in bad if r[1] >= week]
    if recent:
        flag(89, name, event_level(max(r[1] for r in recent), now.date()), "data/apex.db:live_trades",
             f"{len(recent)} entr{'y' if len(recent) == 1 else 'ies'} this week whose order was not confirmed received "
             f"at the readback after the submit: " + "; ".join(f"{r[0]} {r[1][:16]} {r[2][:100]}" for r in recent[:5])
             + " — reconcile each against Alpaca")
    recent_missing = [r for r in missing if r[1] >= week]
    if recent_missing:
        flag(89, name, event_level(max(r[1] for r in recent_missing), now.date()), "data/apex.db:live_trades",
             f"{len(recent_missing)} live entr{'y' if len(recent_missing) == 1 else 'ies'} this week with no "
             f"entry_order_status, so the readback after the submit never ran (a serving process older than "
             f"{C89_STATUS_SINCE}, or an insert path that bypasses _submit_entry): "
             + "; ".join(f"{r[0]} {r[1][:16]}" for r in recent_missing[:5]) + " — reconcile each against Alpaca")
    unread = sum(1 for r in bad if r[2].startswith("unread"))
    flag(89, name, "INFO", "data/apex.db:live_trades",
         f"{len(rows)} live entr{'y' if len(rows) == 1 else 'ies'} since {cut} (the readback's build): "
         f"{len(rows) - len(bad) - len(missing)} confirmed at the readback, {unread} unread, "
         f"{len(bad) - unread} not received, {len(missing)} with no status")


def _check89_broker_reads(db, since: str, now: datetime) -> None:
    """The pre-submit open-order read (E1, 2026-11-28), its two refusals counted apart (Niclas 2026-11-27):
    broker_holds (Alpaca held an open order for the ticker, which the DB does not track) is a WARNING for this week's
    (reconcile each), INFO the total; broker_read_failed (the read raised; the entry waited a cycle) is INFO only, with
    its own counts, so a network error never reads as a double order. Both should read 0."""
    name = "live entry recorded at the fill"
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = conn.execute("SELECT ticker, timestamp, outcome_reason FROM live_gate_history "
                            "WHERE (outcome_reason LIKE 'broker_holds%' OR outcome_reason LIKE 'broker_read_failed%') "
                            "AND timestamp >= ? ORDER BY timestamp", (since,)).fetchall()
        conn.close()
    except Exception as e:
        flag(89, name, "WARNING", "data/apex.db:live_gate_history", f"could not query the broker-read refusals: {e}")
        return
    week = (now - timedelta(days=C89_SLIP_WINDOW_DAYS)).isoformat()
    holds = [r for r in rows if r[2].startswith("broker_holds")]
    failed = [r for r in rows if r[2].startswith("broker_read_failed")]
    recent = [r for r in holds if r[1] >= week]
    if recent:
        flag(89, name, event_level(max(r[1] for r in recent), now.date()), "data/apex.db:live_gate_history",
             f"{len(recent)} entr{'y' if len(recent) == 1 else 'ies'} refused this week with broker_holds (Alpaca held "
             f"an open order the DB does not track): " + "; ".join(f"{r[0]} {r[1][:16]} {r[2][:120]}" for r in recent[:5])
             + " — reconcile each order against live_trades")
    if holds:
        flag(89, name, "INFO", "data/apex.db:live_gate_history",
             f"{len(holds)} broker_holds refusal{'' if len(holds) == 1 else 's'} since {since}")
    if failed:
        failed_week = sum(1 for r in failed if r[1] >= week)
        flag(89, name, "INFO", "data/apex.db:live_gate_history",
             f"{len(failed)} broker_read_failed refusal{'' if len(failed) == 1 else 's'} since {since} "
             f"({failed_week} this week; the open-order read raised and the entry waited a cycle, not a double order)")


C89_RECONCILE_MAX_AGE_DAYS = 4     # written each publish (Mon–Fri); a weekend plus one missed night
C89_SLIP_WARN = 0.01               # TP/SL re-anchor ruling (a) 2026-10-31: an entry this far from the quote reopens it
C89_SLIP_WINDOW_DAYS = 7           # an event, not a level: the line names entries of the last week only, a WARNING for its first three days


def check95(now: datetime | None = None) -> None:
    """
    CHECK 95 — the database has a recent, intact backup (Finding 4, 2026-10-07 review; built 2026-10-31).

    The host is never up at midnight, so the backup is taken at the scheduler-owner start
    (backend/db_backup.backup_once) and recorded in data/backups/auto/MANIFEST.json with its
    integrity check. Before this the only copies were manual pre-repair snapshots.

      WARNING  no manifest (the startup backup has never run); the newest backup older than
               C95_MAX_AGE_DAYS; its integrity check not "ok"; its file missing
      INFO     the newest backup, its size, and how many are kept

    Off-host copy (R114 a, built 2026-11-21): backend/db_backup.offhost_copy puts the newest backup into the
    folder Google Drive for desktop syncs. This part reads that local folder, not the cloud: a file there does
    not prove the upload (ruling condition 2); the cloud copy was checked by hand after the first run.
      WARNING  no off-host copy (folder or apex_latest.json missing); the copy older than C95_MAX_AGE_DAYS;
               apex_latest.db missing or not the size its meta records
      INFO     the off-host copy's source, age and size, with the limit stated
    SKIPPED without apex.db (CI).
    """
    name = "database backup age"
    if not require_data_file(95, name, REPO / "data/apex.db"):
        return
    now = now or datetime.now(timezone.utc)
    d = REPO / "data/backups/auto"
    manifest = d / "MANIFEST.json"
    if not manifest.exists():
        flag(95, name, "WARNING", "data/backups/auto/MANIFEST.json",
             "no startup backup has ever been written (backend/db_backup.py runs at the scheduler-owner start)")
        return
    entries = json.loads(manifest.read_text())
    if not entries:
        flag(95, name, "WARNING", "data/backups/auto/MANIFEST.json", "backup manifest is empty")
        return
    last = entries[-1]
    age = now - datetime.fromisoformat(last["written_at"])
    if age > timedelta(days=C95_MAX_AGE_DAYS):
        flag(95, name, "WARNING", f"data/backups/auto/{last['file']}",
             f"newest backup is {age.days} days old ({last['written_at'][:16]}) — the startup backup stopped")
    if last.get("integrity") != "ok":
        flag(95, name, "WARNING", f"data/backups/auto/{last['file']}",
             f"newest backup failed its integrity check: {last.get('integrity')!r}")
    if not (d / last["file"]).exists():
        flag(95, name, "WARNING", f"data/backups/auto/{last['file']}", "newest backup in the manifest is not on disk")
    flag(95, name, "INFO", f"data/backups/auto/{last['file']}",
         f"newest backup {last['file']} ({last['bytes'] / 1e6:.0f} MB, integrity {last.get('integrity')}), "
         f"{len(list(d.glob('apex_auto_*.db')))} kept")
    _check95_offhost(name, now)


def _c95_offhost_dir():
    from backend.db_backup import offhost_dir
    return offhost_dir()


def _check95_offhost(name: str, now: datetime) -> None:
    from backend.db_backup import OFFHOST_DB, OFFHOST_META
    od = _c95_offhost_dir()
    where = f"{od}/{OFFHOST_META}"
    limit = "the local sync folder, not Drive: a file here does not prove the upload"
    if od is None or not (od / OFFHOST_META).exists():
        flag(95, name, "WARNING", where,
             f"no off-host copy in {od} (R114 a; backend/db_backup.offhost_copy at the scheduler-owner start; "
             f"is Drive for desktop syncing the folder?)")
        return
    meta = json.loads((od / OFFHOST_META).read_text())
    age = now - datetime.fromisoformat(meta["copied_at"])
    if age > timedelta(days=C95_MAX_AGE_DAYS):
        flag(95, name, "WARNING", where,
             f"off-host copy is {age.days} days old ({meta['copied_at'][:16]}, from {meta['source']}) — the copy stopped")
    db_file = od / OFFHOST_DB
    if not db_file.exists() or db_file.stat().st_size != meta["bytes"]:
        flag(95, name, "WARNING", f"{od}/{OFFHOST_DB}",
             f"off-host {OFFHOST_DB} missing or not the {meta['bytes']} bytes its meta records")
    flag(95, name, "INFO", where,
         f"off-host copy {meta['source']} copied {meta['copied_at'][:16]} ({meta['bytes'] / 1e6:.0f} MB); this reads {limit}")


C95_MAX_AGE_DAYS = 4               # one backup per session-day start; a weekend plus one missed start
C89_GAP_USD = 1.0                  # per-row fill gaps sum; fees are not in any row's P&L, reported beside


def _check89_reconcile(now: datetime) -> None:
    """The book against the broker's fills (2026-10-31): reads data/fill_reconcile.json, written by
    audit/fill_reconcile.py in publish_state before the checks. Found 2026-10-31: TER row 70 and MSFT row 47
    were booked at one slice of a two-slice sell order ($4.84) and no reader compared the two ledgers; M4's
    drawdown halt reads realised equity from these rows."""
    from backend.db import ENTRY_FILL_EXCEPTED as C89_EXCEPTED
    name = "live entry recorded at the fill"
    f = REPO / "data/fill_reconcile.json"
    if not f.exists():
        flag(89, name, "WARNING", "data/fill_reconcile.json",
             "fill reconcile missing — the book has not been compared with the broker's fills "
             "(audit/fill_reconcile.py runs in publish_state)")
        return
    r = json.loads(f.read_text())
    age = now - datetime.fromisoformat(r["generated_at"])
    if age > timedelta(days=C89_RECONCILE_MAX_AGE_DAYS):
        flag(89, name, "WARNING", "data/fill_reconcile.json",
             f"fill reconcile is {age.days} days old (generated {r['generated_at'][:16]}) — the writer stopped")
    unmatched = sorted(set(r.get("entry_unmatched", []) + r.get("exit_unmatched", [])) - set(C89_EXCEPTED))
    if unmatched:
        flag(89, name, "WARNING", "data/apex.db:live_trades",
             f"{len(unmatched)} closed row(s) with no matching broker order to reconcile: ids {unmatched[:10]}")
    gap = round(r["entry_gap"] + r["exit_gap"], 2)
    rows = r.get("entry_rows", []) + r.get("exit_rows", [])
    if abs(gap) > C89_GAP_USD:
        flag(89, name, "WARNING", "data/apex.db:live_trades",
             f"recorded book differs from broker fills by ${gap:+.2f} over {r['rows']} closed rows since {r['since']} "
             f"(entries ${r['entry_gap']:+.2f}, exits ${r['exit_gap']:+.2f}): "
             + ", ".join(f"{x['ticker']} id={x['id']} ${x['gap']:+.2f}" for x in rows[:8])
             + " — correct with scripts/backfill_entry_fills.py (--exits for exits), backup and dry run first")
    else:
        flag(89, name, "INFO", "data/fill_reconcile.json",
             f"book vs broker fills: {r['rows']} closed rows since {r['since']}, gap ${gap:+.2f} "
             f"(entries ${r['entry_gap']:+.2f}, exits ${r['exit_gap']:+.2f}); fees ${r['fees_total']:+.2f} "
             f"over {r['fee_days']} fee rows, not in row P&L")


C99_FROM = "2026-11-16"          # the first session after the 2026-11-14 fix; earlier rows are the dead source's 100 %
C99_WINDOW_DAYS = 10             # the no_data share is read over the last two weeks of sessions
C99_MIN_TICKER_DAYS = 12         # about two sessions (2026-12-14: 28 ticker-days in the 5 sessions with rule rows 11-16..12-11,
                                 # 5.6 a session; was C99_MIN_ROWS 50, two sessions of rows at 28 a day to 11-13)
C99_MAX_NO_DATA = 0.5            # a dead source reads 1.0 (553/553 live rows 10-19..11-13); a live one, a few names
C99_READ_REPORTS = 20            # the shadow read's condition (Niclas 2026-11-14): distinct ticker-reports


def check99(now: datetime | None = None, since: str | None = None) -> None:
    """
    CHECK 99 — the earnings rule has its date (2026-11-14, Saturday order item 2; ruling 2026-10-18).

    The blackout and the near-term penalty never fired: _get_earnings_date tested `cal.empty` on yfinance's dict
    calendar, and L2_RISK_EARNINGS read no_data on 553/553 live and 679/679 demo rows 10-19..11-13. The fix runs
    in shadow mode (config.L2_RISK_EARNINGS_SHADOW): rows record days_to_earnings, nothing blocks.

      WARNING  L2_RISK_EARNINGS is no_data on more than C99_MAX_NO_DATA of the live ticker-days where the rule ran
               (each ticker-day's first evaluation; rows beside), over the last C99_WINDOW_DAYS from C99_FROM, with at
               least C99_MIN_TICKER_DAYS: the date source is dead. Counted over rows until 2026-12-14 (probe T7: one
               ticker evaluated every cycle weighed as many; CHECK 36's 12-09 form, as CHECK 80 and 90)
      INFO     rows, the no_data share, the days_to_earnings fill (seasonal: near zero in December, so it is
               reported, not alarmed), and the shadow read's counter: distinct ticker-reports inside the window
               since C99_FROM against C99_READ_REPORTS, candidate-days beside
    SKIPPED without apex.db. `since` replaces C99_FROM (the control reads the historical rows).
    """
    name = "earnings rule has its date"
    db = REPO / "data/apex.db"
    if not require_data_file(99, name, db):
        return
    now = now or datetime.now(timezone.utc)
    start = since or C99_FROM
    window_start = max(start, (now - timedelta(days=C99_WINDOW_DAYS)).date().isoformat())
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = conn.execute(
            "SELECT ticker, timestamp, days_to_earnings, json_extract(rule_states, '$.L2_RISK_EARNINGS') "
            "FROM live_gate_history WHERE timestamp >= ? AND json_extract(rule_states, '$.L2_RISK_EARNINGS') IS NOT NULL",
            (start,)).fetchall()
        conn.close()
    except Exception as e:
        flag(99, name, "WARNING", "data/apex.db:live_gate_history", f"could not query: {e}")
        return
    recent = [r for r in rows if r[1] >= window_start]
    no_data = sum(1 for r in recent if r[3] == "no_data")
    first: dict[tuple[str, str], tuple] = {}
    for r in sorted(recent, key=lambda r: r[1]):
        first.setdefault((r[0], r[1][:10]), r)
    td = len(first)
    td_no = sum(1 for r in first.values() if r[3] == "no_data")
    if td >= C99_MIN_TICKER_DAYS and td_no / td > C99_MAX_NO_DATA:
        flag(99, name, "WARNING", "backend/gate/l2_risk.py:_get_earnings_date",
             f"L2_RISK_EARNINGS no_data on {td_no}/{td} live ticker-days since {window_start} (rows {no_data}/"
             f"{len(recent)}; over {C99_MAX_NO_DATA:.0%}): the earnings date source returns nothing")
    near = [r for r in rows if r[2] is not None]
    reports = {(r[0], (date.fromisoformat(r[1][:10]) + timedelta(days=r[2])).isoformat()) for r in near}
    cand_days = {(r[0], r[1][:10]) for r in near}
    filled = sum(1 for r in recent if r[2] is not None)
    flag(99, name, "INFO", "data/apex.db:live_gate_history",
         f"{td} ticker-days ({len(recent)} rows) since {window_start}: no_data {td_no / max(td, 1):.0%} of ticker-days "
         f"({no_data / max(len(recent), 1):.0%} of rows), days_to_earnings "
         f"filled {filled / max(len(recent), 1):.0%}; shadow read since {start}: {len(reports)} of {C99_READ_REPORTS} "
         f"distinct ticker-reports, {len(cand_days)} candidate-days")


def _check114_sources(name: str, db) -> None:
    """The two readings of price_polls, by the module that stores them. Silent before its first row."""
    from backend import db as store
    from backend.data import two_sources
    where = "backend/data/two_sources.py"
    kept, store.DB_PATH = store.DB_PATH, db
    try:
        week, both = two_sources.came(), two_sources.agree()
    except sqlite3.Error as e:
        if not _missing_table(e):
            flag(114, name, "WARNING", "data/apex.db:price_polls", f"CHECK 114 did not evaluate the sources: {e}")
        return
    finally:
        store.DB_PATH = kept
    if week["asked"] and week["share"] < two_sources.CAME:
        flag(114, name, "WARNING", where, f"{week['scored']} of {week['asked']} prices of the added names came over {week['sessions']} session(s), under "
             f"{two_sources.CAME:.0%}: demo's list may not grow (R233 a), and the missing names are not asked about")
    if both["polls"]:
        first = (f"the first fourteen the same but for one in {both['same']} of {both['ordered']} polls" if both["ordered"] else
                 "the first fourteen not laid side by side yet: demo has not bought by its order in any poll")
        limits = f"{'within' if both['agree'] else 'not within'} R235's limits" if both["ordered"] else "R235's limits are read when it has"
        flag(114, name, "INFO", where, f"two sources since {both['since']}: {first}, "
             f"{both['other_side']} of {both['names']} names on the other side of their bar; {limits}")


C114_MAX_LACKING = 0.10     # share of a poll's names that may lack a session (one halted name is no hole in the source)


def check114(day: date | None = None) -> None:
    """
    CHECK 114 — every score of the day was reckoned on a series with every finished session in it.

    Found 2026-12-23: Yahoo had no close for 2026-12-22 on any of 107 names and funds, yfinance dropped the row without a word, and both
    books' scores were reckoned from Monday straight to Wednesday. It had happened on 7 of 156 days since April (49 of 2,264 polls,
    scripts/price_sources.py missing). Since then backend/data/daily_bars.py lays the session in from Alpaca, and each stored score
    carries how many were laid in and how many still lack (signals.bars_put_back, bars_lacking). Reads the latest session's polls:

      WARNING  a poll where more than C114_MAX_LACKING of the names still lack a session (Yahoo left it out and Alpaca did not give it):
               the scores and demo's order stand on a series with a hole
      WARNING  the session's scores carry no count: the writer stopped recording it (absence is not a whole series)
      INFO     polls read, and where a session was laid in, on how many
    Beside it (R233 a and R235 a, 2026-12-23; backend/data/two_sources.py, price_polls), once they have rows:
      WARNING  under C114_CAME of the added names' prices came over the last week: demo's list may not grow, and the names are missing
      INFO     how often the first fourteen of demo's order, and each name's side of its bar, were the same from Yahoo and from Alpaca
    SKIPPED without apex.db; idle without a session's poll.
    """
    from zoneinfo import ZoneInfo
    name, where = "every finished session is in the day's series", "backend/data/daily_bars.py:whole"
    db = REPO / "data/apex.db"
    if not require_data_file(114, name, db):
        return
    _check114_sources(name, db)
    try:
        conn = _ro(db)
        try:
            newest = conn.execute("SELECT MAX(timestamp) FROM signals").fetchone()[0]
            day = day or (datetime.fromisoformat(newest).astimezone(ZoneInfo("America/New_York")).date() if newest else None)
            start = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc) if day else None
            rows = conn.execute("SELECT timestamp, COUNT(*), COUNT(bars_lacking), SUM(bars_lacking > 0), SUM(bars_put_back > 0) FROM signals "
                                "WHERE timestamp >= ? AND timestamp < ? GROUP BY timestamp ORDER BY timestamp",
                                (start.isoformat(), (start + timedelta(hours=7)).isoformat())).fetchall() if day else []
        finally:
            conn.close()
    except sqlite3.Error as e:
        flag(114, name, "WARNING", "data/apex.db:signals", f"CHECK 114 did not evaluate: {e}")
        return
    if not rows:
        nothing_to_judge(114, name, "data/apex.db:signals", f"no poll in a session on {day}")
        return
    if not sum(r[2] for r in rows):
        flag(114, name, "WARNING", "backend/db_market.py:insert_signals", f"{day}: none of {sum(r[1] for r in rows)} scores says whether its series lacked a session")
        return
    holes = [r for r in rows if (r[3] or 0) / r[1] > C114_MAX_LACKING]
    if holes:
        worst = max(holes, key=lambda r: r[3])
        flag(114, name, "WARNING", where, f"{day}: {len(holes)} of {len(rows)} polls scored names on a series without a finished session, at most "
             f"{worst[3]} of {worst[1]} names: Yahoo left it out and Alpaca did not give it (the cause is in backend.log, 'daily bars')")
    laid = [r for r in rows if r[4]]
    flag(114, name, "INFO", where, f"{day}: {len(rows)} polls; " + (f"a session Yahoo left out was laid in from Alpaca in {len(laid)} of them, on at most "
         f"{max(r[4] for r in laid)} names" if laid else "Yahoo's series held every finished session"))


C118_PATIENCE = 2           # days after Saturday: its own noon and Sunday's have then both asked


def check118(today: date | None = None, folder: Path | None = None, copies: Path | None = None) -> None:
    """
    CHECK 118 — the analysts' forecasts of the week are kept (2026-12-26; backend/data/forecasts.py, asked for by Niclas 2026-12-24: "ändrade
    vinstprognoser"). Yahoo says what a forecast was for ninety days and no further back, so what nobody has kept is gone.
      WARNING  no file since the last Saturday, from the Monday after it
      WARNING  the newest file has no copy off the computer, where there is a folder for one
      INFO     how many weeks are kept, the newest, and how many names are in it
    SKIPPED where no week has been kept (CI). `today`, `folder`, `copies`: for tests.
    """
    from backend.data import forecasts
    from backend.db_backup import OFFHOST_DIR
    name, where = "the week's forecasts are kept", "data/forecasts"
    folder, today = folder or forecasts.FOLDER, today or datetime.now().date()
    if not require_data_file(118, name, folder):
        return
    days, saturday = forecasts.kept(folder), forecasts.last_saturday(today)
    if not days and (today - saturday).days < C118_PATIENCE:
        nothing_to_judge(118, name, where, f"no week kept yet; that of Saturday {saturday} has until Monday")
        return
    if (not days or days[-1] < saturday) and (today - saturday).days >= C118_PATIENCE:
        flag(118, name, "WARNING", where, f"no forecasts kept since Saturday {saturday}" + (f", the newest are of {days[-1]}" if days else "") + ": logs/audit_publish_<day>.log says why, "
             "and `venv/bin/python -m backend.data.forecasts --fetch` asks again")
    if not days:
        return  # clean: said above
    file, synced = folder / f"{days[-1]}.parquet", copies or OFFHOST_DIR
    if synced.is_dir() and not (synced / forecasts.FOLDER.name / file.name).exists():
        flag(118, name, "WARNING", where, f"{file.name} has no copy in {synced / forecasts.FOLDER.name}: it is on one disk alone, and Yahoo does not give it again")
    try:
        import pandas as pd
        names = pd.read_parquet(file, columns=["ticker"])["ticker"].nunique()
    except Exception as e:  # noqa: BLE001 — a file that cannot be read is no week kept
        flag(118, name, "WARNING", where, f"{file.name} could not be read: {type(e).__name__}: {e}")
        return
    flag(118, name, "INFO", where, f"{len(days)} week(s) kept, the newest {days[-1]} with {names} names")


C119_DAYS = 7                # how long a trade that came out otherwise than the test stands in the report: one Monday reads it


def check119(conn=None, since: str | None = None, sold: dict | None = None, changes: list[dict] | None = None, today: date | None = None) -> None:
    """
    CHECK 119 — demo does what its tests said (2026-12-27; backend/demo_watch.py, scope item 4 of vault
    raw/notes/2026-12/2026-12-22-apex-demo-runs-on-the-tests-results-scope.md). Live may follow demo when twenty of its trades have closed
    and behaved as the test said (R223 a), and nobody read them one by one.
      WARNING  more of the last twenty closed trades than the bar allows were not sold as the test's own exits would have
      WARNING  a change in demo's list has had its chances and has never acted, with what takes it out
      WARNING  a closed trade's prices could not be read
      INFO     each trade of the last week that came out otherwise than the test, and once twenty have closed, that the reading is due
    SKIPPED without the database (CI). `sold`, `changes`, `today`: for tests.
    """
    from backend import demo_watch
    name, where = "Demo does what its tests said", "backend/demo_watch.py"
    db = REPO / "data/apex.db"
    if conn is None and sold is None and not require_data_file(119, name, db):
        return
    if since is None:
        from backend.cockpit import SERIES
        since = SERIES["since"]
    today, own = today or datetime.now().date(), None
    if sold is None or changes is None:
        own = conn or sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        sold = sold if sold is not None else demo_watch.sold_again(own, since)
        changes = changes if changes is not None else demo_watch.changes(own, since)
    finally:
        if own is not None and conn is None:
            own.close()
    if sold["wrong"]:
        flag(119, name, "WARNING", where, f"{len(sold['apart'])} of the last {min(sold['closed'], sold['of'])} closed trades were not sold as the test would have; at most "
             f"{sold['may_be_apart']} may be: " + "; ".join(demo_watch.said(r) for r in sold["apart"]))
    else:
        for r in sold["apart"]:
            if (today - datetime.fromisoformat(r["sold"]).date()).days <= C119_DAYS:
                flag(119, name, "INFO", where, demo_watch.said(r))
    for r in sold["unread"]:
        flag(119, name, "WARNING", where, f"{r['ticker']}: the prices of a closed trade could not be read, {r['why']}")
    for c in changes:
        if c["never"]:
            flag(119, name, "WARNING", "data/config_book_differences.json", f"{c['key']} has never acted: {c['words']}. Out by: {c['out']}")
    if sold["closed"] >= sold["of"]:
        flag(119, name, "INFO", where, f"{sold['closed']} of demo's trades have closed since {sold['since']}: the reading before live may follow is due (R223 a), "
             f"{len(sold['apart'])} of the last {sold['of']} apart from the test")
    elif not sold["closed"] and not changes:
        nothing_to_judge(119, name, where, f"no trade of demo's has closed since {since}")


def check120(now: datetime | None = None) -> None:
    """
    CHECK 120 — demo knows whether each company it holds has reported, and sells what a report has held when its time is out.

    Built 2026-12-24 with R241 a (Niclas: "ja lägg till detta"): a trade that stood open at its company's report is held at least
    report_hold_days sessions after the answer, so an exit that does not know of a report sells as before without a word. The names are asked
    about at the backend's start and five minutes before the open (scheduler.ask_company_reports; company_report_asks holds when, and the
    fault). Read over demo's open trades bought before the latest session that has opened: before 09:30 in New York the day's question is not
    due yet (2026-12-30: the noon run in Stockholm told all 14 names as not asked about):

      WARNING  a name not asked about since that session's day began, or whose last question failed: its report, if one came, holds nothing
      WARNING  a trade whose own exit has come (exit_due) and whose time is out still stands open
      INFO     names asked, and the trades a report holds
    SKIPPED without apex.db; idle without an open trade, or before the tables are there (the backend's next start makes them).
    """
    from zoneinfo import ZoneInfo

    from backend.market_calendar import _nyse_year
    name, where, ny = "a held company's report is known", "backend/data/company_reports.py:ask", ZoneInfo("America/New_York")
    db = REPO / "data/apex.db"
    if not require_data_file(120, name, db):
        return
    at = (now or datetime.now(timezone.utc)).astimezone(ny)
    today, opened = at.date(), at.hour * 60 + at.minute >= 9 * 60 + 30
    day = max(d for y in (today.year - 1, today.year) for d in _nyse_year(y) if d < today or d == today and opened)
    try:
        conn = _ro(db)
        conn.row_factory = sqlite3.Row
        try:
            trades = [dict(r) for r in conn.execute("SELECT id, ticker, timestamp, exit_due FROM trades WHERE outcome = 'OPEN'")]
            asks = {r["ticker"]: r for r in conn.execute("SELECT ticker, asked_at, error FROM company_report_asks")}
            answered: dict[str, list[str]] = {}
            for r in conn.execute("SELECT DISTINCT ticker, answered_on FROM company_reports ORDER BY answered_on"):
                answered.setdefault(r["ticker"], []).append(r["answered_on"])
        finally:
            conn.close()
    except sqlite3.Error as e:
        if _missing_table(e) or "exit_due" in str(e):
            nothing_to_judge(120, name, "data/apex.db:company_report_asks", "the tables are made at the backend's next start")
        else:
            flag(120, name, "WARNING", "data/apex.db:trades", f"CHECK 120 did not evaluate: {e}")
        return
    trades = [t for t in trades if datetime.fromisoformat(t["timestamp"]).astimezone(ny).date() < day]
    if not trades:
        nothing_to_judge(120, name, "data/apex.db:trades", f"no open demo trade bought before {day}")
        return
    from backend.demo_config import get_demo_exit_config
    from backend.wallet import held_to
    hold = get_demo_exit_config()["report_hold_days"]
    unknown = {}
    for t in sorted({t["ticker"] for t in trades}):
        a = asks.get(t)
        if a is None or datetime.fromisoformat(a["asked_at"]).astimezone(ny).date() < day:
            unknown[t] = "never" if a is None else f"last {a['asked_at'][:16]}"
        elif a["error"]:
            unknown[t] = a["error"]
    if unknown:
        flag(120, name, "WARNING", where, f"{len(unknown)} of the names demo holds were not asked about on {day}: "
             + "; ".join(f"{t} ({why})" for t, why in unknown.items()) + " — a report that has come holds nothing in them")
    ends = {t["id"]: held_to(t, answered.get(t["ticker"], []), hold, today) if hold else None for t in trades}
    late = [t for t in trades if t["exit_due"] and ends[t["id"]] is None]
    if late:
        flag(120, name, "WARNING", "backend/wallet.py:check_exits", f"{len(late)} trade(s) whose own exit has come and whose time is out still stand open: "
             + ", ".join(f"{t['ticker']} #{t['id']} ({t['exit_due']})" for t in late))
    held = [f"{t['ticker']} to {ends[t['id']]}" for t in trades if ends[t["id"]]]
    names = len({t["ticker"] for t in trades})
    flag(120, name, "INFO", where, f"{day}: {names - len(unknown)} of {names} names asked, {len(held)} trade(s) held by a report" + (f": {', '.join(held)}" if held else ""))

def check121(reads: list[dict] | None = None, get=None, today: date | None = None) -> None:
    """
    CHECK 121 — Niclas's own reads of the market are scored when they fall due (2026-12-30; backend/hand_reads.py, scope item 6 of vault
    raw/notes/2026-12/2026-12-22-apex-demo-runs-on-the-tests-results-scope.md). A read said in passing is remembered when it was right.
      WARNING  a read is due and its prices could not be read
      INFO     how many were right against what the things do by themselves, and the odds that they are worth more than a lot
    Idle while none is written down. `reads`, `get`, `today`: for tests.
    """
    from backend import hand_reads
    name, where = "His own reads of the market are scored", "data/hand_reads.json"
    if reads is None:
        if not require_data_file(121, name, REPO / where):
            return
        reads = hand_reads.kept(REPO / where)
    if not reads:
        nothing_to_judge(121, name, where, "no read is written down yet: `venv/bin/python -m backend.hand_reads add`, the day he makes one")
        return
    try:
        s = hand_reads.standing(reads, get or hand_reads.closes, today)
    except Exception as e:  # noqa: BLE001 — a source that does not answer is told, and the night goes on
        flag(121, name, "WARNING", where, f"the prices could not be read: {type(e).__name__}: {e}")
        return
    if s["unread"]:
        flag(121, name, "WARNING", where, f"due and without a price: {', '.join(s['unread'])}")
    flag(121, name, "INFO", where, hand_reads.told(s))


def run() -> None:
    check14()
    check15()
    check17()
    check22()
    check33()
    check35()
    check39()
    check44()
    check46()
    check47()
    check55()
    check56()
    check75()
    check77()
    check78()
    check89()
    check95()
    check99()
    check114()
    check118()
    check119()
    check120()
    check121()
