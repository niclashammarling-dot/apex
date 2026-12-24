import re
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from functools import lru_cache
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from loguru import logger

from backend.config import EXIT_CHECK_INTERVAL, GATE_INTERVAL, POLL_INTERVAL_SECTORS
from backend.data.fetcher_yahoo import fetch_all_sectors
from backend.data.l5_positioning_pcr_collector import collect_pcr_snapshot
from backend.db import (
    insert_sector_snapshots,
    insert_signals,
    insert_ticker_history,
    prune_sector_snapshots,
    prune_signals,
)

NY = ZoneInfo("America/New_York")

scheduler = BackgroundScheduler(timezone="America/New_York")

# Persistent RegimeBayes singleton — keeps in-memory posteriors between daily runs
# (DB also persists them, so restarts are safe)
_regime_bayes = None



def _get_regime_bayes():
    """Return the singleton RegimeBayes instance, creating it on first call."""
    global _regime_bayes
    if _regime_bayes is None:
        from backend.regime.regime_bayes import RegimeBayes
        from backend.ticker_config import get_sectors

        sectors_cfg    = get_sectors()
        sector_etf_map = {s: cfg["etf"] for s, cfg in sectors_cfg.items()}

        _regime_bayes = RegimeBayes(sectors_cfg, sector_etf_map)
        logger.info("RegimeBayes initialised")
    return _regime_bayes


@lru_cache(maxsize=None)
def _nyse_year(year: int) -> dict[str, tuple[datetime, datetime]]:
    """
    Every NYSE session of `year`: date (YYYY-MM-DD) -> (open, close) in
    America/New_York. Built once per year (2026-12-03, Saturday 12-05 order,
    core 6). One entry per year in use, so the cache has no limit to outgrow.
    A calendar failure raises and is not cached; the next call retries.
    """
    import pandas_market_calendars as mcal
    sched = mcal.get_calendar("NYSE").schedule(start_date=f"{year}-01-01", end_date=f"{year}-12-31")
    return {ts.date().isoformat(): (o.tz_convert(NY).to_pydatetime(), c.tz_convert(NY).to_pydatetime())
            for ts, o, c in zip(sched.index, sched["market_open"], sched["market_close"])}


def _nyse_session_bounds(date_str: str) -> tuple[datetime, datetime] | None:
    """
    NYSE open/close for date_str (YYYY-MM-DD) in America/New_York, or None on a
    non-session. Early closes (13:00 ET — day after Thanksgiving, Christmas Eve)
    come from the calendar, not a fixed clock: until 2026-09-17 this read
    09:30–16:00 on every session, so a half-day kept the gate evaluating a
    closed market for three hours.

    Read from the year's calendar, built once (2026-12-03). Until then each date
    built its own schedule (about 0.17 s) under a 32-date cache, so a window over
    more than 32 dates rebuilt every date on each pass. The two ops-window tests
    in tests/test_gate_cycles.py had a window that grew by one date a day; on
    12-03 it reached 67 dates and 20-22 s per test. A larger cache would only
    move that limit. A malformed date raises instead of reading as a non-session.
    """
    d = date.fromisoformat(date_str)
    return _nyse_year(d.year).get(d.isoformat())


def _nyse_sessions_for_date(date_str: str) -> int:
    """Number of NYSE sessions on date_str (0 or 1). Kept for existing callers."""
    return 0 if _nyse_session_bounds(date_str) is None else 1


def is_session_today(what: str) -> bool:
    """
    True if today (ET) is an NYSE session. For jobs that write market data under
    today's date without an hours check of their own — the startup poll
    (force=True) and the 16:30 collect_pcr. Found 2026-09-26: neither consulted
    the calendar; since 09-18 market_window.sh holds the backend up to 16:40 ET
    on every weekday, so a weekday holiday would get a sector snapshot and a full
    PCR snapshot stamped with the holiday's date, holding the previous session's
    data (Labor Day 09-07 got the snapshot; the window script did not exist yet,
    so no PCR). Calendar failure → True with a WARNING: a missed PCR session is
    irrecoverable, a holiday row is identifiable by its date.
    """
    today = datetime.now(NY).date().isoformat()
    try:
        session = _nyse_sessions_for_date(today) == 1
    except Exception as e:
        logger.warning(f"{what}: NYSE calendar unavailable ({e}) — running anyway")
        return True
    if not session:
        logger.info(f"{what}: {today} is not an NYSE session — skipped")
    return session


def collect_pcr_if_session() -> None:
    """The 16:30 collect_pcr job, calendar-gated like its catch-up below."""
    if is_session_today("collect_pcr"):
        collect_pcr_snapshot()


def ask_company_reports() -> None:
    """Whether a name demo holds has reported since it was last asked (R241 a; backend/data/company_reports.py): at the start of the day and
    five minutes before the open, so that the first exit check knows a report that came the evening before or in the morning. Asked whatever
    demo's report_hold_days says, so that the answers are there the day it is set."""
    if not is_session_today("company reports"):
        return
    from backend.data import company_reports
    from backend.db import get_open_tickers
    held = sorted(get_open_tickers())
    if held:
        company_reports.ask(held)


def _check_missed_company_reports() -> None:
    """At every start: what came the evening before, and on a start after the open what the 09:25 job would have asked."""
    ask_company_reports()


def is_market_open() -> bool:
    now = datetime.now(NY)
    if now.weekday() >= 5:
        return False
    bounds = _nyse_session_bounds(now.strftime("%Y-%m-%d"))
    if bounds is None:
        return False
    open_, close = bounds
    return open_ <= now <= close


def poll_all_sectors(force: bool = False) -> None:
    if not force and not is_market_open():
        logger.debug("Market closed — skipping sector poll")
        return

    logger.info("Polling all sectors…")
    signals = fetch_all_sectors()
    if not signals:
        logger.error("Sector poll returned 0 signals — Yahoo rate-limit or API outage")
        try:
            from backend.alerts import alert_gate_blocked
            alert_gate_blocked("Sector poll returned 0 signals — Yahoo rate-limit or API outage")
        except Exception:
            pass
        return
    insert_signals(signals)
    logger.info(f"Stored {len(signals)} signals")

    # Aggregate per-sector and snapshot for rotation tracking
    _snapshot_sectors(signals)

    # Persist per-ticker scores for threshold calibration (never pruned)
    _record_ticker_history(signals)

    # Auto-manage watchlist based on RECOVERING ticker signals
    _sync_watchlist()

    # Last, when the scores are stored: what each source gave, and our own names read from both (R235 a)
    try:
        from backend.data.two_sources import after_poll
        after_poll(signals)
    except Exception as e:
        logger.warning(f"two sources: no row for this poll — {type(e).__name__}: {e}")


def _stamped(job: str, fn) -> None:
    """Run a gate job between job_runs stamps (2026-10-03, read by scripts/cycle_watch.py).

    A stamp failure is logged and never stops the job; the job's own exception
    is recorded as the outcome and re-raised to APScheduler as before.
    """
    from backend.db import stamp_job_run

    def _stamp(*args) -> None:
        try:
            stamp_job_run(job, *args)
        except Exception as e:
            logger.warning(f"job_runs stamp failed for {job}: {e!r}")

    _stamp("start")
    try:
        fn()
    except Exception as e:
        _stamp("end", f"error: {e!r}"[:300])
        raise
    _stamp("end", "ok")


def run_gate_candidates() -> None:
    if not is_market_open():
        logger.debug("Market closed — skipping gate evaluation")
        return
    from backend.gate import gate_runner
    from backend.gate.cycle import run_recorded
    _stamped("run_gate", lambda: run_recorded("run_gate", "scheduler", gate_runner.run))


def check_exit_conditions() -> None:
    if not is_market_open():
        return
    from backend import wallet
    closed = wallet.check_exits()
    if closed:
        logger.info(f"Exit check: closed {len(closed)} position(s)")
    regime_closed = wallet.check_regime_exits()
    if regime_closed:
        logger.info(f"Regime exit check: closed {len(regime_closed)} position(s)")


def check_live_exit_conditions() -> None:
    if not is_market_open():
        return
    from backend.live_trades_tracker import (
        EXIT_LOCK,
        cancel_orphan_brackets,
        check_live_exits,
        check_live_regime_exits,
    )
    # Interval job and startup catch-up both land here; one pass at a time (EXIT_LOCK).
    with EXIT_LOCK:
        # Sweep orphaned bracket legs before processing exits — prevents sell orders
        # attached to dead positions from creating short exposure.
        cancel_orphan_brackets()
        closed = check_live_exits()
        if closed:
            logger.info(f"Live exit check: closed {len(closed)} position(s)")
        regime_closed = check_live_regime_exits()
        if regime_closed:
            logger.info(f"Live regime exit check: closed {len(regime_closed)} position(s)")


def run_live_gate_candidates() -> None:
    if not is_market_open():
        logger.debug("Market closed — skipping live gate evaluation")
        return
    from backend.gate import gate_runner_live
    from backend.gate.cycle import run_recorded
    _stamped("run_live_gate", lambda: run_recorded("run_live_gate", "scheduler", gate_runner_live.run))


def _snapshot_sectors(signals: list[dict]) -> None:
    """Aggregate signals into per-sector snapshots and persist: the shared sectors and the roster's names only. The snapshots are what
    the regime layer, its transitions and live's sector state read, whole history and all, so a sector demo alone has opened leaves no
    row here (R220 b) and a name demo alone may buy moves no average (S35). Their scores stand in signals."""
    from collections import defaultdict
    from datetime import datetime, timezone

    from backend.ticker_config import tradable_sectors
    shared = tradable_sectors()
    ts = datetime.now(timezone.utc).isoformat()
    buckets: dict[str, list] = defaultdict(list)
    for s in signals:
        if s["sector"] in shared and s["ticker"] in shared[s["sector"]]["tickers"]:
            buckets[s["sector"]].append(s)

    snapshots = []
    for sector, rows in buckets.items():
        avg_score = round(sum(r["signal_score"] for r in rows) / len(rows), 4)
        top       = max(rows, key=lambda r: r["signal_score"])
        snapshots.append({
            "timestamp":    ts,
            "sector":       sector,
            "avg_score":    avg_score,
            "top_ticker":   top["ticker"],
            "top_score":    top["signal_score"],
            "ticker_count": len(rows),
        })

    insert_sector_snapshots(snapshots)
    logger.debug(f"Sector snapshots written: {len(snapshots)} sectors")


def _record_ticker_history(signals: list[dict]) -> None:
    """Write today's per-ticker scores to ticker_history (never pruned): the roster's names only, since both books' bars are calibrated
    from every row a sector has there, and live cannot buy the names demo is widened with (S35)."""
    from datetime import date

    from backend.ticker_config import get_sectors
    today = date.today().isoformat()
    ours = {t for c in get_sectors().values() for t in c["tickers"]}
    rows = [
        {
            "ticker":       s["ticker"],
            "sector":       s["sector"],
            "day":          today,
            "signal_score": s["signal_score"],
        }
        for s in signals if s.get("signal_score") is not None and s["ticker"] in ours
    ]
    insert_ticker_history(rows)


def _sync_watchlist() -> None:
    """
    Auto-add RECOVERING tickers to watchlist; remove auto entries that have faded.
    Manual watchlist entries are never removed automatically.
    """
    from backend.db import prune_watchlist_auto, upsert_watchlist
    from backend.sector_regime import compute_ticker_signals
    from backend.ticker_config import tradable_sectors

    ticker_sector = {t: s for s, cfg in tradable_sectors().items() for t in cfg["tickers"]}   # one definition (11-28)
    signals = compute_ticker_signals()
    recovering = {t for t, v in signals.items() if v["signal"] == "recovering" and t in ticker_sector}

    for ticker in recovering:
        sector = ticker_sector.get(ticker, "Unknown")
        upsert_watchlist(ticker, sector, source="auto")

    removed = prune_watchlist_auto(keep_tickers=recovering)
    if recovering or removed:
        logger.debug(f"Watchlist sync: {len(recovering)} recovering, {removed} removed")


_LOGURU_LEVEL = re.compile(r"^\S+ \S+ \| (TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\s*\|")


def publish_audit_state() -> None:
    """
    Run the mechanical audit checks here, where apex.db and the app-written
    data files exist, and push the findings to the orphan branch audit-state
    for CI to merge into the nightly report. See audit/publish_state.py —
    runs in a subprocess so a failing check can't touch this process.
    """
    import subprocess
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    try:
        r = subprocess.run([sys.executable, "-m", "audit.publish_state"],
                           cwd=repo, capture_output=True, text=True, timeout=1200)
    except subprocess.TimeoutExpired:
        logger.error("publish_audit_state: timed out after 1200s")
        return
    if r.returncode != 0:
        logger.error(f"publish_audit_state failed (rc={r.returncode}): "
                     f"{(r.stderr or r.stdout).strip()[-800:]}")
        return
    # Every line, both streams (2026-09-29). This used to log stdout[-4:] and drop
    # stderr on rc 0, where the counter-watch writes its gap line and any alert
    # failure: its first real alert (09-28 22:34) left no trace on the host.
    for line in r.stdout.strip().splitlines():
        logger.info(f"publish_audit_state: {line}")
    for line in r.stderr.strip().splitlines():
        # The subprocess's own loguru lines arrive on stderr with their level in them
        # ("… | INFO     | backend.alerts:…"): keep it, so "Email alert sent" is not a
        # WARNING. Lines without one (the gap line, prints, tracebacks) stay WARNING.
        m = _LOGURU_LEVEL.match(line)
        logger.log(m.group(1) if m else "WARNING", f"publish_audit_state (stderr): {line}")


def _eod_cutoff_utc(d: date) -> str:
    """ISO UTC timestamp of 16:15 ET on date d — the moment the EOD run reads its inputs."""
    from datetime import timezone
    return datetime.combine(d, time(16, 15), tzinfo=NY).astimezone(timezone.utc).isoformat()


def _eod_inputs(target: date, live: bool):
    """Assemble (raw_data, sector_snapshots, ipo_shares) for the EOD update, as of `target`.
    Returns None if the OHLCV download fails (nothing sensible can run without it)."""
    import yfinance as yf

    from backend.db import get_latest_sector_scores
    from backend.regime.ipo_sentiment import IpoSentiment
    from backend.ticker_config import get_sectors

    sectors_cfg = get_sectors()

    # Step 1: IPO sentiment
    try:
        ipo        = IpoSentiment(sectors_cfg)
        ipo_result = ipo.compute(reference_date=None if live else target)
        ipo_shares = ipo_result.ipo_shares
        logger.info(
            f"IPO sentiment: total={ipo_result.total_ipos} "
            f"risk_off={ipo_result.risk_off}"
        )
    except Exception as e:
        logger.warning(f"IPO sentiment failed — using uniform shares: {e}")
        n          = len(sectors_cfg)
        ipo_shares = {s: round(1.0 / n, 4) for s in sectors_cfg}

    # Step 2: raw OHLCV for all tickers + ETFs
    try:
        all_symbols = list({
            t
            for cfg in sectors_cfg.values()
            for t in cfg["tickers"] + [cfg["etf"]]
        })
        if live:
            raw_data = yf.download(
                all_symbols,
                period="60d",
                auto_adjust=True,
                progress=False,
                group_by="ticker",
            )
        else:
            # 60 trading days ≈ 90 calendar days; `end` is exclusive in yfinance.
            raw_data = yf.download(
                all_symbols,
                start=(target - timedelta(days=90)).isoformat(),
                end=(target + timedelta(days=1)).isoformat(),
                auto_adjust=True,
                progress=False,
                group_by="ticker",
            )
            raw_data = raw_data[raw_data.index.date <= target]
    except Exception as e:
        logger.error(f"EOD regime: raw data download failed — aborting: {e}")
        return None
    # yfinance does not raise when every symbol fails (rate limit, outage): it
    # prints "Failed download" and returns an empty frame (checked 2026-09-26,
    # yfinance 1.2.2). Until then that frame went into rb.update and PERSISTED a
    # posterior row computed from no data, reported as "ok".
    if raw_data is None or raw_data.empty:
        logger.error(f"EOD regime: raw data download returned nothing for {target} — aborting")
        return None
    # A session Yahoo leaves out is laid in from Alpaca (2026-12-23); the update reads the last row, so without the target's own
    # bar it would count the session before twice. More than a tenth still lacking is no input.
    from backend.data.daily_bars import whole_download
    raw_data, left = whole_download(raw_data, through=target)
    if len(left) > len(all_symbols) // 10:
        logger.error(f"EOD regime: a finished session lacks its close for {len(left)} of {len(all_symbols)} names to {target} — aborting")
        return None

    sector_snapshots = get_latest_sector_scores(
        as_of=None if live else _eod_cutoff_utc(target)
    )
    return raw_data, sector_snapshots, ipo_shares


# One EOD computation at a time (2026-09-30). The startup catch-up runs concurrently
# with the scheduled jobs (scheduler.start() comes first), so a launch still catching
# up at 08:30 ET would run the same session twice on the one RegimeBayes singleton:
# both pass the existence check before either persists, one commits, the other's
# plain-INSERT persist fails and restores ITS pre-update copy — memory back on D-1
# while the DB holds D — and sends a false "EOD regime failed" alert. Reentrant: the
# catch-up holds it across its MAX(date) read and calls run_eod_regime inside it.
# In-process only: a second PROCESS is kept off by the scheduler flock (2026-09-21);
# across processes the history PK (date, sector) keeps the DB right, not the memory.
_EOD_LOCK = threading.RLock()


def run_eod_regime(as_of: date | None = None, *,
                   now_ny: datetime | None = None) -> str:
    """Serialised entry point; see _run_eod_regime_unlocked for the computation."""
    with _EOD_LOCK:
        return _run_eod_regime_unlocked(as_of, now_ny=now_ny)


def _run_eod_regime_unlocked(as_of: date | None = None, *,
                             now_ny: datetime | None = None) -> str:
    """
    End-of-day Bayesian regime update — scheduled pre-open (08:30 ET) FOR the
    previous session since 2026-09-22 (was 16:15 ET same day); the inputs are
    read as of the session's 16:15 ET close either way.

    Steps:
      1. IPO sentiment — fetch/cache today's IPO sector shares from EDGAR
      2. Download raw OHLCV for all tickers + ETFs (60d lookback)
      3. RegimeBayes.update() — compute posteriors, allocation, persist to DB

    as_of: the trading *session* this update is FOR. The catch-up and replay paths
    pass it explicitly, both from the NYSE calendar. Every input is then read as it
    stood at 16:15 ET on that date — OHLCV truncated to as_of (`_compute_rank_lrs`
    reads `iloc[-1]`, it does not mask by date), sector snapshots as of the 16:15
    cutoff, EDGAR window ending as_of — and the row is stamped with as_of, not with
    the wall-clock date. Before 2026-09-16 the catch-up stamped the restart date and
    the `INSERT OR IGNORE` on the history table then dropped the genuine 16:15 write.

    as_of=None resolves to `_last_eod_due(now)` — the most recent NYSE session whose
    16:15 ET slot has passed — *not* to the wall-clock date. Its only caller is the
    manual `/sectors/regime-bayes/run?persist=true` button (there is no cron on this
    path: since 2026-09-22 the 08:30 job registers `_check_missed_eod_regime`, which
    always passes as_of). Taking the wall-clock date let a press on a non-session day
    stamp a row with that date: the 16:15 guard below passes trivially on a Saturday
    or Sunday, and a full 11-sector row dated Sunday 2026-08-23 sits in the trace,
    which is the only path that produces one. Resolving the session removes the case
    by construction rather than by a time comparison. Found 2026-09-25 from the
    CHECK 65 streak walk, which the off-session row had been silently bridging.

    Behaviour change, deliberate: a press between 00:00 and 16:15 ET on a weekday used
    to be refused as intraday; it now computes the previous session, which is what the
    08:30 cron does. A press after 16:15 ET still computes that day's session.

    A target session that already has history rows is refused, always. There is no
    in-process way to recompute one: RegimeBayes.update decays from self._posteriors,
    the live state AFTER the latest session, so re-running session D applies D's
    evidence on top of D's own posterior (double-counted) — or, for an older D, on
    top of later sessions' state, which it then writes as the live posterior. History
    (INSERT OR IGNORE) would keep the one correct row; sector_posteriors and the
    result cache would take the wrong one, and the next session would decay from it
    into history. The `overwrite=True` escape added 2026-09-25 did exactly that and
    was removed 2026-09-26 without ever having fired (one trace block for every
    session since). Recomputing a persisted session is scripts/replay_eod_regime.py:
    it resets state to D-1 first, on a DB copy by default.

    Returns a status string: "ok", "refused_intraday", "refused_exists", "no_inputs",
    or "failed".
    """
    # Anchor to the NY trading date, not the server's OS-local date — this job
    # can run close to Stockholm's midnight rollover (6h ahead of ET), which would
    # otherwise mislabel today's ET trading day as tomorrow.
    live   = as_of is None
    now_ny = now_ny or datetime.now(NY)
    target = as_of or _last_eod_due(now_ny)
    if now_ny < datetime.combine(target, time(16, 15), tzinfo=NY):
        # Reachable now only via an explicit as_of (replay of a future/today date).
        # The old live path hit it constantly: the button and the old catch-up ran
        # mid-session, stamped today, and INSERT OR IGNORE then dropped the genuine
        # 16:15 write. 7 of the 10 rows in 09-02..09-15 were produced that way.
        # Mid-session reads go through preview_eod_regime(), which persists nothing.
        logger.error(f"EOD regime: {target} 16:15 ET close has not passed — refusing (inputs would be intraday)")
        return "refused_intraday"

    from backend.db import count_sector_posterior_history
    existing = count_sector_posterior_history(target.isoformat())
    if existing:
        logger.error(
            f"EOD regime: {target} already has {existing} persisted posterior row(s) — refusing. "
            f"A re-run would decay from the live state, which already includes {target}, and "
            f"double-count it. To recompute a persisted session use scripts/replay_eod_regime.py "
            f"(resets to the previous session first)."
        )
        return "refused_exists"

    logger.info(f"EOD regime update starting… (as_of={target}{'' if live else ', replay'})")

    inputs = _eod_inputs(target, live)
    if inputs is None:
        _alert_eod_regime_failed(target, "input fetch returned nothing (no_inputs)", key="no_inputs")
        return "no_inputs"
    raw_data, sector_snapshots, ipo_shares = inputs

    # Step 3: RegimeBayes update
    try:
        rb     = _get_regime_bayes()
        result = rb.update(target, raw_data, sector_snapshots, ipo_shares)
        logger.info(
            f"Regime update complete — leader={result.leader} "
            f"qualifiers={result.qualifiers}"
        )
        return "ok"
    except Exception as e:
        logger.error(f"RegimeBayes update failed: {e}")
        _alert_eod_regime_failed(target, e)
        return "failed"


def _alert_eod_regime_failed(target: date, error, key: str = "failed") -> None:
    """Critical on an EOD regime run that wrote nothing — status "failed", or
    "no_inputs" on an NYSE session — once per session and key (2026-09-26).
    Before, both were ERROR lines: the gate traded on the previous session's
    regime all day and CHECK 77 (2) named the gap only at the 16:33 ET audit.
    Every caller targets a session by construction; the no_inputs gate is kept
    so a future caller cannot turn a non-session into an alert. Runs only on
    failure; never raises into the EOD path."""
    try:
        from backend.alerts import alert_eod_regime_failed
        from backend.db import set_alert_latch
        if key == "no_inputs" and not _nyse_sessions_for_date(target.isoformat()):
            return
        if set_alert_latch(f"eod_regime:{target.isoformat()}:{key}"):
            alert_eod_regime_failed(target.isoformat(), str(error))
    except Exception as ex:
        logger.error(f"EOD regime failure alert could not be sent: {ex}")


def preview_eod_regime():
    """Compute what the EOD update would produce on today's inputs as they stand
    right now, and return it WITHOUT persisting: a throwaway RegimeBayes built the
    same way as the singleton, with its DB / result-cache / trace writers stubbed.
    The singleton's in-memory state is not touched. Returns RegimeResult or None."""
    from backend.regime.regime_bayes import RegimeBayes
    from backend.ticker_config import get_sectors

    target = datetime.now(NY).date()
    inputs = _eod_inputs(target, live=True)
    if inputs is None:
        return None
    raw_data, sector_snapshots, ipo_shares = inputs
    try:
        sectors_cfg    = get_sectors()
        sector_etf_map = {s: cfg["etf"] for s, cfg in sectors_cfg.items()}
        rb = RegimeBayes(sectors_cfg, sector_etf_map)
        rb._save_session_posteriors = lambda *_, **__: None
        rb._save_result            = lambda *_: None
        rb._append_signal_trace    = lambda *_: None
        return rb.update(target, raw_data, sector_snapshots, ipo_shares)
    except Exception as e:
        logger.error(f"EOD regime preview failed: {e}")
        return None


def recalibrate_thresholds() -> None:
    """Re-derive per-sector L3 SCORE thresholds from ticker_history. Runs weekly."""
    try:
        from backend.ticker_threshold_calibration import calibrate
        calibrate()
    except Exception as e:
        logger.warning(f"Threshold recalibration failed: {e}")


def send_weekly_report() -> None:
    """Build and email/Slack the weekly performance report. Runs Friday at market close."""
    try:
        from backend.weekly_report import send_weekly_report as _send
        _send()
    except Exception as e:
        logger.error(f"Weekly report failed: {e}")


def run_weekend_sweep() -> None:
    """Run parameter grid search over last 90d. Called by run_weekly_research unless paused (R029)."""
    try:
        from backend.backtest.weekend_sweep import run_sweep
        run_sweep()
    except Exception as e:
        logger.error(f"Weekend sweep failed: {e}")


def run_optimizer() -> None:
    """Run autoresearch optimizer over last ~9 months. Runs after the sweep."""
    try:
        from backend.backtest.optimizer import run_optimizer as _run
        _run()
    except Exception as e:
        logger.error(f"Optimizer failed: {e}")


def run_weekly_research() -> None:
    """Sweep, then optimizer, then threshold recalibration — one sequential job.

    Moved 2026-09-13 from Sat/Sun to Monday 17:00 Stockholm: the host is a
    desktop under WSL2 with no service launcher, and the weekend slots never
    fired (no sweep_results.json / optimizer_results.json has ever been
    written). Chained rather than spaced by clock so ordering is by
    dependency, not by guessed duration.

    Sweep and optimizer paused from 2026-11-14 (R029): config.WEEKLY_SWEEP_OPTIMIZER_PAUSED.
    The calibration still runs; ticker_thresholds feeds live L3.
    """
    from backend import config
    if config.WEEKLY_SWEEP_OPTIMIZER_PAUSED:
        logger.info("Weekly research: recalibrate only (sweep and optimizer paused, R029)")
    else:
        logger.info("Weekly research: sweep → optimizer → recalibrate")
        run_weekend_sweep()
        run_optimizer()
    recalibrate_thresholds()
    logger.info("Weekly research: done")


def run_sentiment_prefetch() -> None:
    """Pre-fetch Reddit and RSS sentiment for all watchlist tickers at market open."""
    from backend.sentiment.sentiment_prefetch import run as prefetch_run
    summary = prefetch_run()
    logger.info(
        f"Sentiment pre-fetch: {summary['success']}/{summary['tickers']} tickers cached"
    )


def prune_old_signals() -> None:
    _stamped("prune_signals", _prune_old_signals)


def _prune_old_signals() -> None:
    deleted = prune_signals(keep_per_ticker=10)
    if deleted:
        logger.info(f"Signal pruning: removed {deleted} stale rows")
    snap_deleted = prune_sector_snapshots(keep_days=1825)  # keep 5 years
    if snap_deleted:
        logger.info(f"Sector snapshot pruning: removed {snap_deleted} old rows")


EOD_CATCHUP_MAX_DAYS = 10
# Retry before the open (2026-10-16, Niclas: "om den misslyckas och inget nytt försök görs
# samma dag, så handlar vi alltså på gårdagens information"). A failed catch-up re-runs
# every EOD_RETRY_MINUTES while the retry still lands by EOD_RETRY_UNTIL ET, five minutes
# before the 09:30 open the gate's first cycle trades at. Relative to the failure, not
# fixed cron slots: in the EU/US DST-mismatch weeks the launcher starts 09:20 ET.
EOD_RETRY_MINUTES = 10
EOD_RETRY_UNTIL   = time(9, 25)
# The slot that writes a session's row: the eod_regime cron at 08:30 ET on the next NYSE
# session after it. A row computed before that slot is ahead of it, not missed (2026-10-28, Niclas:
# "en varning som står på, det blir noise"): the 08:20 ET launch runs the catch-up ten minutes
# before the cron, so "EOD regime missed" was a WARNING on every normal morning, 8 of 8
# sessions 10-16..10-27, and a real miss read the same. One minute late is the cron's own run.
EOD_SLOT      = time(8, 30)
EOD_SLOT_LATE = time(8, 31)
EOD_REPLAY_LOCK      = Path(__file__).resolve().parent.parent / "data" / ".eod_replay.lock"


def _nyse_sessions_between(after: date | None, through: date) -> list[date]:
    """NYSE sessions strictly after `after` (or the 30 days before `through` if None) up to and including `through`."""
    import pandas_market_calendars as mcal
    start = (after + timedelta(days=1)) if after else (through - timedelta(days=30))
    sched = mcal.get_calendar("NYSE").schedule(start_date=start.isoformat(), end_date=through.isoformat())
    return [ts.date() for ts in sched.index]


def _last_eod_due(now: datetime) -> date:
    """Most recent NYSE session whose 16:15 ET EOD slot has already passed."""
    d = now.date()
    if now.time() < time(16, 15):
        d -= timedelta(days=1)
    while not _nyse_sessions_for_date(d.isoformat()):
        d -= timedelta(days=1)
    return d


def _eod_overdue(session: date, now: datetime) -> bool:
    """True once the slot that writes `session`'s row has passed: EOD_SLOT_LATE on the next
    NYSE session. Not the next weekday: the launcher's session gate keeps the backend down on
    a weekday holiday, so the cron never fires there and Labor Day would make every
    post-holiday morning a miss."""
    slot_day = _nyse_sessions_between(session, session + timedelta(days=10))[0]
    return (now.date(), now.time()) >= (slot_day, EOD_SLOT_LATE)


def eod_newest_due_session(now: datetime | None = None) -> date:
    """The newest session whose row should exist at `now`: the session before the latest NYSE
    session whose EOD_SLOT_LATE has passed, i.e. the newest session `_eod_overdue` calls overdue.
    The dashboard's STALE label reads this (2026-11-30, Niclas: "Regimratten: bygg. Inget får
    vara stale"). The frontend counted weekdays as sessions, so on 2026-11-27, the day after
    Thanksgiving, it read "STALE · last updated 2026-11-25" while 11-25 was the newest due row."""
    now = now or datetime.now(NY)
    slot_day = now.date() if now.time() >= EOD_SLOT_LATE else now.date() - timedelta(days=1)
    while not _nyse_sessions_for_date(slot_day.isoformat()):
        slot_day -= timedelta(days=1)
    session = slot_day - timedelta(days=1)
    while not _nyse_sessions_for_date(session.isoformat()):
        session -= timedelta(days=1)
    return session


def _check_missed_eod_regime() -> None:
    """Startup catch-up and the 08:30 ET job. Holds _EOD_LOCK across the MAX(date)
    read and the runs, so a second caller waits, re-reads, finds the session
    written and returns silently — not refused_exists, not an alert."""
    with _EOD_LOCK:
        complete = _eod_catchup_unlocked()
    if not complete:
        _schedule_eod_retry()


def _schedule_eod_retry(now: datetime | None = None) -> datetime | None:
    """One-off retry of the catch-up EOD_RETRY_MINUTES from now, if it lands by
    EOD_RETRY_UNTIL ET the same day; else log that the session trades on the previous
    posterior. The alert already went out once per session from _alert_eod_regime_failed."""
    now    = now or datetime.now(NY)
    run_at = now + timedelta(minutes=EOD_RETRY_MINUTES)
    if run_at.date() != now.date() or run_at.time() > EOD_RETRY_UNTIL:
        logger.error(
            f"EOD regime: not written and no retry fits before the open (next would be "
            f"{run_at:%H:%M} ET, limit {EOD_RETRY_UNTIL:%H:%M} ET) — this session trades on "
            f"the previous posterior; the next catch-up retries"
        )
        return None
    scheduler.add_job(
        _check_missed_eod_regime, "date", run_date=run_at,
        id="eod_regime_retry", replace_existing=True, misfire_grace_time=300,
    )
    logger.warning(f"EOD regime: not written — retry at {run_at:%H:%M} ET")
    return run_at


def _eod_catchup_unlocked() -> bool:
    """
    Run the EOD regime update for every session due and not yet written. Called at
    startup and, since 2026-09-22, as the 08:30 ET cron itself — the pre-open run
    FOR the previous session is exactly "the last due session has no row yet".
    Determines the most recent NYSE session for which EOD should have already run,
    then compares against MAX(date) in sector_posterior_history, and runs the
    update FOR that session (as_of=expected).

    Uses the NYSE calendar, not weekday arithmetic: the weekday version fired on
    2026-09-08 for Labor Day (2026-09-07) and wrote a mid-session row for 09-08.

    Returns True when every due session is written (or a replay holds the lock),
    False when one is still missing — the caller schedules a retry.
    """
    from backend.db import get_db

    if EOD_REPLAY_LOCK.exists():
        # scripts/replay_eod_regime.py holds this while it rewrites the series. Without
        # it, the uvicorn --reload worker restarted mid-repair on 2026-09-16, saw the
        # deleted range, and ran its own catch-up from a stale in-memory prior in
        # parallel with the replay — two writers racing INSERT OR IGNORE.
        logger.warning(f"EOD regime catch-up: {EOD_REPLAY_LOCK} present — replay in progress, skipping")
        return True

    now      = datetime.now(NY)
    expected = _last_eod_due(now)

    # Compare against the history table's own date column, not sector_posteriors.updated_at:
    # updated_at is wall-clock, so a catch-up run on Tuesday morning FOR Monday would
    # read as "Tuesday done" and a second outage before 16:15 would lose Tuesday.
    try:
        conn = get_db()
        try:
            row = conn.execute("SELECT MAX(date) FROM sector_posterior_history").fetchone()
        finally:
            conn.close()
        last_date = date.fromisoformat(row[0]) if row and row[0] else None
    except Exception as e:
        logger.warning(f"EOD regime catch-up: DB check failed — {e}")
        return False

    if last_date and last_date >= expected:
        return True

    # Fill every NYSE session in (last_date, expected], oldest first — the posterior
    # is sequential, so a two-day outage must be replayed in order, not patched at
    # the newest day. Capped so a stale DB on a fresh install doesn't replay months.
    missed = _nyse_sessions_between(last_date, expected)[-EOD_CATCHUP_MAX_DAYS:]
    overdue = [d for d in missed if _eod_overdue(d, now)]
    if overdue:
        logger.warning(
            f"EOD regime missed for {len(overdue)} session(s) {overdue[0]}..{overdue[-1]} "
            f"past their {EOD_SLOT:%H:%M} ET slot (last row: {last_date or 'never'}) — "
            f"running {len(missed)} now"
        )
    else:
        logger.info(
            f"EOD regime: {len(missed)} session(s) {missed[0]}..{missed[-1]} due ahead of "
            f"the {EOD_SLOT:%H:%M} ET slot (last row: {last_date or 'never'}) — running now"
        )
    # Stop at the first session not written (2026-10-16). The loop ignored the status:
    # with D1 failing and D2 succeeding, D2's row moved MAX(date) past D1, and D1 was
    # never due again — a permanent hole in a sequential posterior.
    for d in missed:
        status = run_eod_regime(as_of=d)
        if status not in ("ok", "refused_exists"):
            logger.error(
                f"EOD regime catch-up stopped at {d} ({status}) — later session(s) wait: "
                f"writing them first would move MAX(date) past {d} and leave it unwritten"
            )
            return False
    return True


def _check_missed_pcr_collect() -> None:
    """
    Same-evening catch-up for collect_pcr (16:30 ET). Found 2026-09-21: the
    market window's blind `sleep` ended 23 min early (WSL2 monotonic clock runs
    fast after a host sleep), the process died at 16:17 ET, and the 16:30 slot
    never fired; the EOD fallback had exited at 16:10 on "port bound". Open
    interest is a snapshot that OCC republishes overnight, so a run later the
    same evening reads the same data the slot would have — and a run the next
    morning would not. Same-day only, never a past date: a snapshot stamped
    with a date it was not taken on is the provenance defect CHECK 77 exists for.
    """
    from backend.db import get_db
    now = datetime.now(NY)
    today = now.date()
    if now.time() < time(16, 30) or not _nyse_sessions_for_date(today.isoformat()):
        return
    try:
        conn = get_db()
        try:
            n = conn.execute("SELECT COUNT(*) FROM lock4_pcr_history WHERE date = ?",
                             (today.isoformat(),)).fetchone()[0]
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"PCR catch-up: DB check failed — {e}")
        return
    if n:
        return
    logger.warning(f"collect_pcr missed for {today} (started {now:%H:%M} ET, no rows) — running now")
    collect_pcr_snapshot(today=today)


def _check_missed_audit_publish() -> None:
    """
    Same-evening catch-up for publish_audit_state (16:33 ET), keyed on the
    generated_at date in audit/state/latest.json. Same 2026-09-21 gap as the
    PCR catch-up: no nightly audit ran, so CHECKs 81–83 had no reader that
    night. Same-day only; a late run still reads today's state.
    """
    import json
    now = datetime.now(NY)
    today = now.date()
    if now.time() < time(16, 33) or not _nyse_sessions_for_date(today.isoformat()):
        return
    state = Path(__file__).resolve().parent.parent / "audit" / "state" / "latest.json"
    try:
        gen = json.loads(state.read_text()).get("generated_at") if state.exists() else None
        done = gen and datetime.fromisoformat(gen).astimezone(NY).date() >= today
    except Exception as e:
        logger.warning(f"audit catch-up: could not read {state.name} — {e}")
        return
    if done:
        return
    logger.warning(f"publish_audit_state missed for {today} (last: {gen or 'never'}) — running now")
    publish_audit_state()


def _check_missed_calibration() -> None:
    """
    Run threshold calibration on startup if the server was down at the
    scheduled Sunday 3 AM window and it hasn't run yet this week.
    """
    from backend.ticker_threshold_calibration import calibrate, was_calibrated_this_week
    if not was_calibrated_this_week():
        logger.warning("Threshold calibration was missed this week — running now")
        try:
            calibrate()
        except Exception as e:
            logger.warning(f"Catch-up calibration failed: {e}")
    # The L3 shadow (2026-12-16): its first week starts at the build, not at the next Sunday calibration.
    try:
        from backend import l3_shadow
        l3_shadow.ensure_this_week()
    except Exception as e:
        logger.warning(f"L3 shadow: catch-up not computed — {e}")


def _check_missed_sentiment_prefetch() -> None:
    """
    Run sentiment prefetch on startup if it was missed (server down at 9:35 AM ET).
    Only fires on weekdays; uses the same 26-hour staleness threshold as CHECK 17.
    """
    from backend.db import get_db

    now = datetime.now(NY)
    if now.weekday() >= 5:
        return

    try:
        conn = get_db()
        try:
            row = conn.execute("SELECT MAX(fetched_at) FROM sentiment_cache").fetchone()
        finally:
            conn.close()
        last_str = row[0] if row and row[0] else None
    except Exception:
        last_str = None

    if last_str:
        try:
            last_dt = datetime.fromisoformat(last_str)
        except ValueError as e:
            logger.warning(f"Sentiment catch-up: malformed timestamp in DB ({last_str!r}) — {e}")
            last_dt = None
        if last_dt is not None:
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=NY)
            age_hours = (datetime.now(NY) - last_dt).total_seconds() / 3600
            if age_hours <= 26:
                return

    logger.warning("Sentiment pre-fetch missed or stale — running catch-up now")
    try:
        run_sentiment_prefetch()
    except Exception as e:
        logger.warning(f"Sentiment catch-up failed: {e}")


def _check_missed_live_exits() -> None:
    """
    Run live exit checks immediately on startup if the market is open.
    Interval jobs self-heal after the first fire; this closes the startup gap
    where live positions are unprotected until the first scheduled interval.
    """
    if not is_market_open():
        return
    logger.warning("Startup: market is open — running live exit check immediately")
    check_live_exit_conditions()


def _check_missed_weekly_report() -> None:
    """
    Fire the weekly report immediately on startup if the server was down
    when it was scheduled (Friday 16:05 ET) and it hasn't been sent yet
    this week.
    """
    from backend.weekly_report import send_weekly_report, was_sent_this_week
    now = datetime.now(NY)
    # Only relevant if it's Friday after 16:05 or the weekend (Sat/Sun)
    day = now.weekday()  # 0=Mon … 4=Fri, 5=Sat, 6=Sun
    past_friday_close = (
        (day == 4 and now.time() >= time(16, 5)) or
        day in (5, 6)
    )
    if past_friday_close and not was_sent_this_week():
        logger.warning("Weekly report was missed (server was down at scheduled time) — sending now")
        send_weekly_report()


def _check_missed_prune() -> None:
    """
    Catch-up for prune_signals (02:00 ET daily). Found 2026-10-07: since the
    host moved to the market window (process up ~08:20–16:40 ET, 09-18) the
    02:00 slot never fired — last "Signal pruning" log line 2026-09-16 — and
    un-gated signals rows grew ~2,000 per session (26,725 older than 3 days),
    which is what turned the quadratic /api/sectors and /watchlist queries into
    multi-minute freezes. Runs at startup when job_runs has no successful prune
    in the last PRUNE_MAX_AGE_H hours. Only un-gated rows beyond the newest 10
    per ticker are deleted (prune_signals), so a run is idempotent.
    """
    from backend.db import get_job_runs
    row = next((r for r in get_job_runs() if r["job"] == "prune_signals"), None)
    if row and row["outcome"] == "ok" and row["finished_at"]:
        age_h = (datetime.now(NY) - datetime.fromisoformat(row["finished_at"])).total_seconds() / 3600
        if age_h < PRUNE_MAX_AGE_H:
            return
    logger.warning(f"prune_signals catch-up: last successful prune {row['finished_at'] if row else 'never recorded'} — running now")
    prune_old_signals()


PRUNE_MAX_AGE_H = 20

# Jobs whose cron slot falls outside the host's window (09:30–16:40 ET on
# weekdays; scripts/market_window.sh) and so need a startup catch-up to run at
# all. tests/test_schedule_window.py fails if a cron job fires outside the
# window and is not listed here with a catch-up in STARTUP_CATCHUPS (2026-10-07).
CATCHUP_FOR = {
    "eod_regime":    "_check_missed_eod_regime",   # 08:30 ET, before the open
    "prune_signals": "_check_missed_prune",        # 02:00 ET daily
    "company_reports": "_check_missed_company_reports",      # 09:25 ET: a start after the open asks at once
}


# Run in this order after scheduler.start(). eod_regime first: the gate's first
# cycle trades on whatever it writes.
STARTUP_CATCHUPS = (
    "_check_missed_eod_regime",
    "_check_missed_calibration",
    "_check_missed_weekly_report",
    "_check_missed_sentiment_prefetch",
    "_check_missed_live_exits",
    "_check_missed_pcr_collect",
    "_check_missed_audit_publish",
    "_check_missed_prune",
    "_check_missed_company_reports",
)


def _run_startup_catchup(name: str) -> None:
    """Run one startup catch-up; a raise is logged and alerted, never propagated.

    Before 2026-09-29 the catch-ups ran bare inside start_scheduler(), which
    lifespan calls bare: one raise (a DB read in _eod_inputs, an Alpaca error in
    the market-hours live-exit check) failed the lifespan, uvicorn never served,
    every later catch-up was skipped — and a same-day relaunch hit the
    same raise again. Only the off-host heartbeat would notice. Now each runs on
    its own; a failure alerts once per catch-up per NY date (persisted latch, so
    a relaunch loop does not re-send) and startup continues.
    """
    try:
        globals()[name]()   # looked up at call time: tests stub these by name
        logger.info(f"Startup catch-up {name}: ok")   # one line each, so a start is checkable
    except Exception as e:
        logger.exception(f"Startup catch-up {name} raised — continuing startup: {e!r}")
        try:
            from backend.alerts import alert_startup_catchup_failed
            from backend.db import set_alert_latch
            if set_alert_latch(f"startup_catchup:{name}:{datetime.now(NY).date().isoformat()}"):
                alert_startup_catchup_failed(name, repr(e))
        except Exception as ex:
            logger.error(f"Startup catch-up alert for {name} could not be sent: {ex!r}")


def start_scheduler() -> None:
    # Handled-exception census flush (2026-12-18, CHECK 108): counts since the last flush into exception_census.
    from backend import exception_census
    scheduler.add_job(exception_census.flush, "interval", minutes=10, id="exception_census_flush",
                      replace_existing=True)
    scheduler.add_job(
        poll_all_sectors,
        "interval",
        minutes=POLL_INTERVAL_SECTORS,
        id="poll_sectors",
        replace_existing=True,
    )
    scheduler.add_job(
        run_gate_candidates,
        "interval",
        minutes=GATE_INTERVAL,
        id="run_gate",
        replace_existing=True,
    )
    scheduler.add_job(
        check_exit_conditions,
        "interval",
        minutes=EXIT_CHECK_INTERVAL,
        id="check_exits",
        replace_existing=True,
    )
    scheduler.add_job(
        run_live_gate_candidates,
        "interval",
        minutes=GATE_INTERVAL,
        # Offset live gate by half the interval so demo and live never fire together.
        # Halves peak concurrent yfinance load on the shared _YF_SEMAPHORE in l5_positioning.
        # Plus half an exit-check interval (2026-09-25): GATE_INTERVAL is a multiple of
        # EXIT_CHECK_INTERVAL, so without it every live gate run fired in the same second
        # as check_live_exits and read the broker before the tracker had booked a fresh
        # exit fill (QCOM 09-25, OXY/EOG/COP 09-16 — the only two data-quality halts on
        # record, both this race). Defence in depth only: the gate's own fill lookup in
        # _compute_apex_day_pnl is the fix.
        #
        # Why the midpoint and not "a few seconds after the tracker": no fixed offset
        # can guarantee the gate reads after a *finished* tracker run. Measured over
        # 401 tracker runs (09-10 → 09-25 logs): p50 1.7s, p95 5s, but real runs of
        # 1-4.5 min exist (09-10 19:26-19:50 back-to-back ~250s; 09-14 several). A
        # seconds-after offset loses to every run longer than it; the midpoint clears
        # everything up to 150s and sits furthest from both neighbouring ticks. The
        # cost — the ledger may be up to 2.5 min behind the broker when the gate
        # reads — is covered by the fill lookup, and the other staleness effects are
        # conservative (a just-exited ticker still OPEN in the DB is skipped as held).
        # Do not tighten this toward the tracker tick to "freshen" the ledger.
        start_date=datetime.now(tz=scheduler.timezone)
                   + timedelta(minutes=GATE_INTERVAL // 2, seconds=EXIT_CHECK_INTERVAL * 30),
        id="run_live_gate",
        replace_existing=True,
    )
    scheduler.add_job(
        check_live_exit_conditions,
        "interval",
        minutes=EXIT_CHECK_INTERVAL,
        id="check_live_exits",
        replace_existing=True,
    )
    scheduler.add_job(
        _check_missed_eod_regime,   # runs every session due and not yet written, oldest first
        "cron",
        day_of_week="mon-fri",
        hour=8,             # = EOD_SLOT, literal: test_schedule_window reads these with ast
        minute=30,          # pre-open (14:30 Stockholm), FOR the previous session. Was 16:15 ET
                            # same day (22:15 Stockholm) — the slot the machine is most often
                            # off for, and the one the 09-18/09-21 outages hit. Every input is
                            # retained and read as of the session's 16:15 close, so the morning
                            # run is the same computation; the startup catch-up (same function)
                            # already covered every missed evening this way. Niclas, 2026-09-22.
        id="eod_regime",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    scheduler.add_job(
        collect_pcr_if_session,
        "cron",
        day_of_week="mon-fri",
        hour=16,
        minute=30,          # 30 min after market close — OI data settled post-close
        id="collect_pcr",
        replace_existing=True,
    )
    scheduler.add_job(
        ask_company_reports,
        "cron",
        day_of_week="mon-fri",
        hour=9,
        minute=25,          # five minutes before the open: a morning's reports are out; the evening's were asked at the start
        id="company_reports",
        replace_existing=True,
    )
    scheduler.add_job(
        run_sentiment_prefetch,
        "cron",
        day_of_week="mon-fri",
        hour=9,
        minute=35,          # 9:35 AM ET — 5 min after market open, first prints settling
        id="sentiment_prefetch",
        replace_existing=True,
    )
    scheduler.add_job(
        prune_old_signals,
        "cron",
        hour=2,
        minute=0,
        id="prune_signals",
        replace_existing=True,
    )
    scheduler.add_job(
        publish_audit_state,
        "cron",
        day_of_week="mon-fri",
        hour=16,
        minute=33,          # inside the Task Scheduler EOD window (16:05-16:40 ET), after
                            # collect_pcr 16:30. Was 20:00 ET ("one hour before CI's 01:00 UTC"):
                            # the host was never up at 02:00 Stockholm — fired twice in its
                            # life (09-12, 09-16, both by a late session). 20:33 UTC is still
                            # 4.5 h ahead of the CI cron. Full run measured 72 s (2026-09-16).
        id="publish_audit_state",
        replace_existing=True,
        misfire_grace_time=3600,
    )
    # ── Weekly jobs ──────────────────────────────────────────────────────────
    scheduler.add_job(
        send_weekly_report,
        "cron",
        day_of_week="fri",
        hour=16,
        minute=5,           # 5 min after market close
        id="weekly_report",
        replace_existing=True,
    )
    # structural_checks removed 2026-09-13: never fired in the retained log window
    # (host down Saturday 06:00 ET). The same seven checks run in CI on every
    # push via tests/test_structural.py — a failure domain independent of this host.
    # Weekly research moved 2026-09-13 from Sat 20:00 / Sat 22:00 / Sun 03:00 ET
    # to Monday 17:00 Stockholm — the one slot the host is reliably up.
    # Note: 17:00 Stockholm is 11:00 ET, mid-session; the sweep and optimizer
    # share this process with the live gate loop.
    scheduler.add_job(
        run_weekly_research,
        "cron",
        day_of_week="mon",
        hour=17,
        minute=0,
        timezone="Europe/Stockholm",
        id="weekly_research",
        replace_existing=True,
    )
    # precache_monday (Sun 18:00 ET) removed 2026-09-13: its only purpose was
    # warming Monday's first poll; at any Monday-afternoon slot it fires after
    # that poll. Restore under a Sunday slot if the host ever runs weekends.
    scheduler.start()
    # Logged here, when jobs actually begin (2026-09-30). It used to print after the
    # catch-ups, 1.5 min late on 09-29, and was read as the moment jobs started —
    # but the catch-ups run concurrently with the jobs, not before them.
    logger.info(
        f"Scheduler started — sectors every {POLL_INTERVAL_SECTORS}m, "
        f"gate every {GATE_INTERVAL}m, "
        f"exit checks every {EXIT_CHECK_INTERVAL}m (America/New_York); "
        f"startup catch-ups now run alongside the jobs"
    )
    t0 = datetime.now()
    for name in STARTUP_CATCHUPS:
        _run_startup_catchup(name)
    logger.info(f"Startup catch-ups done in {(datetime.now() - t0).total_seconds():.1f}s")
