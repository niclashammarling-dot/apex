import re
import threading
import uuid
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from loguru import logger
from pydantic import BaseModel, field_validator

from backend.db import (
    get_db,
    get_prev_ticker_prices,
    get_sector_history,
    get_yesterday_sector_avg_scores,
    get_yesterday_ticker_scores,
    latest_signals,
)
from backend.ticker_config import add_ticker, remove_ticker


def _active_sectors() -> dict:
    from backend.ticker_config import polled_sectors
    return polled_sectors()                                     # what is scored: open in at least one book (R220 b)

# ── Backfill job tracking ──────────────────────────────────────────────────────
# Simple in-memory store — only one backfill should run at a time.
_backfill_jobs: dict[str, dict] = {}   # job_id → {status, inserted, error}

router = APIRouter(prefix="/api")

# ── Ticker validation ─────────────────────────────────────────────────────────

_TICKER_RE = re.compile(r"^[A-Z]{1,5}$")

def _validate_ticker(ticker: str) -> str:
    t = ticker.upper().strip()
    if not _TICKER_RE.match(t):
        raise HTTPException(status_code=400, detail=f"Invalid ticker symbol: '{ticker}'. Must be 1–5 uppercase letters.")
    return t


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/sectors")
def sectors_summary():
    """
    Returns sector-level summary: avg signal score, top ticker, last updated.
    Aggregates from the most recent signal per ticker.
    """
    signals = latest_signals(limit=-1)
    prev_avgs = get_yesterday_sector_avg_scores()
    prev_ticker = get_yesterday_ticker_scores()
    prev_prices = get_prev_ticker_prices()
    from backend.sector_regime import compute_ticker_signals
    ticker_signals = compute_ticker_signals()

    sector_map: dict[str, list] = {}
    for s in signals:
        sector_map.setdefault(s["sector"], []).append(s)

    result = []
    for sector_name, cfg in _active_sectors().items():
        active = set(cfg["tickers"])
        rows = [r for r in sector_map.get(sector_name, []) if r["ticker"] in active]
        if not rows:
            result.append({
                "sector":       sector_name,
                "etf":          cfg["etf"],
                "avg_signal":   None,
                "top_ticker":   None,
                "top_score":    None,
                "ticker_count": 0,
                "last_updated": None,
                "tickers":      [],
                "trend":        "flat",
            })
            continue

        avg_signal   = round(sum(r["signal_score"] for r in rows) / len(rows), 4)
        top          = max(rows, key=lambda r: r["signal_score"])
        last_updated = max(r["timestamp"] for r in rows)

        def _ticker_trend(ticker: str, score: float) -> str:
            prev = prev_ticker.get(ticker)
            if prev is None:
                return "flat"
            if score - prev > 0.01:
                return "up"
            if prev - score > 0.01:
                return "down"
            return "flat"

        def _chg(ticker: str, price: float | None) -> float:
            prev = prev_prices.get(ticker)
            if prev and price and prev > 0:
                return round((price - prev) / prev * 100, 2)
            return 0.0

        tickers = sorted(
            [
                {
                    "ticker":         r["ticker"],
                    "signal_score":   r["signal_score"],
                    "momentum_score": r.get("momentum_score"),
                    "volume_score":   r.get("volume_score"),
                    "ev":             r.get("ev"),
                    "rs_score":       r.get("rs_score"),
                    "trend_score":    r.get("trend_score"),
                    "rsi":            r.get("rsi"),
                    "price":          r.get("price"),
                    "chg":            _chg(r["ticker"], r.get("price")),
                    "trend":          _ticker_trend(r["ticker"], r["signal_score"]),
                    "signal":         ticker_signals.get(r["ticker"], {}).get("signal"),       # None: not worked out (demo's opened sectors)
                    "streak_days":    ticker_signals.get(r["ticker"], {}).get("streak_days", 0),
                }
                for r in rows
            ],
            key=lambda t: t["signal_score"],
            reverse=True,
        )

        prev = prev_avgs.get(sector_name)
        if prev is None:
            trend = "flat"
        elif avg_signal - prev > 0.01:
            trend = "up"
        elif prev - avg_signal > 0.01:
            trend = "down"
        else:
            trend = "flat"

        result.append({
            "sector":       sector_name,
            "etf":          cfg["etf"],
            "avg_signal":   avg_signal,
            "top_ticker":   top["ticker"],
            "top_score":    top["signal_score"],
            "ticker_count": len(rows),
            "last_updated": last_updated,
            "tickers":      tickers,
            "trend":        trend,
        })

    return result


@router.get("/sectors/history")
def sectors_history(days: int = 30):
    """
    Sector avg_score time series.
    days=0 returns all available history.
    days≤7 returns raw 15-min snapshots; days>7 returns daily averages.
    """
    if days < 0 or days > 3650:
        raise HTTPException(status_code=400, detail="days must be 0 (all) or 1–3650")
    return get_sector_history(days)


class BackfillRequest(BaseModel):
    start_date: str
    end_date:   str


@router.get("/sectors/rotation-forecast")
def sectors_rotation_forecast():
    """Sector rotation transition probabilities and current forecast."""
    from backend.sector_transitions import get_rotation_forecast
    return get_rotation_forecast()


@router.get("/sectors/rotation-leaderboard")
def sectors_rotation_leaderboard(limit: int = 10):
    """
    Top tickers ranked by composite rotation_score.
    Returns [{ticker, sector, signal, streak_days, velocity, velocity_5d,
              rotation_score, pre_rotation}] sorted descending.
    """
    from backend.sector_regime import compute_ticker_signals
    from backend.sector_transitions import (
        compute_ticker_rotation_scores,
        get_rotation_forecast,
    )

    rotation_scores = compute_ticker_rotation_scores()
    tk_signals      = compute_ticker_signals()

    try:
        forecast         = get_rotation_forecast()
        watching_sectors = {w["sector"] for w in forecast.get("watching", [])} \
                           if forecast.get("available") else set()
    except Exception as e:
        logger.warning(f"rotation forecast not read, pre-rotation is not told: {type(e).__name__}: {e}")
        watching_sectors = None

    rows = []
    for ticker, score in rotation_scores.items():
        tk = tk_signals.get(ticker, {})
        rows.append({
            "ticker":         ticker,
            "sector":         tk.get("sector", ""),
            "signal":         tk.get("signal", "weak"),
            "streak_days":    tk.get("streak_days", 0),
            "velocity":       tk.get("velocity"),
            "velocity_5d":    round(tk["velocity_5d"], 4) if tk.get("velocity_5d") is not None else None,
            "rotation_score": score,
            "pre_rotation":   None if watching_sectors is None else tk.get("sector", "") in watching_sectors,
        })

    rows.sort(key=lambda r: r["rotation_score"], reverse=True)
    return rows[:max(1, min(limit, 50))]


@router.post("/sectors/backfill")
def sectors_backfill(req: BackfillRequest):
    """
    Backfill sector_snapshots with historical signal data.
    Runs in a background thread — returns a job_id to poll via GET /sectors/backfill/{job_id}.
    Only one backfill may run at a time.
    """
    # Reject if a backfill is already running
    for job in _backfill_jobs.values():
        if job["status"] == "running":
            raise HTTPException(status_code=409, detail="A backfill is already running")

    job_id = str(uuid.uuid4())[:8]
    _backfill_jobs[job_id] = {"status": "running", "inserted": 0, "error": None,
                               "start_date": req.start_date, "end_date": req.end_date}

    def _run():
        from backend.backtest.sector_backfill import backfill_sector_snapshots
        try:
            n = backfill_sector_snapshots(req.start_date, req.end_date)
            _backfill_jobs[job_id].update({"status": "done", "inserted": n})
        except Exception as e:
            _backfill_jobs[job_id].update({"status": "error", "error": str(e)})

    threading.Thread(target=_run, daemon=True).start()
    return {"job_id": job_id, "status": "running"}


@router.get("/sectors/backfill/{job_id}")
def sectors_backfill_status(job_id: str):
    job = _backfill_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job_id": job_id, **job}


@router.get("/wallet")
def get_wallet():
    from backend.wallet import get_portfolio
    return get_portfolio()


@router.get("/gate/history")
def gate_history():
    import json as _json
    from datetime import datetime, timezone

    from backend.db import (
        get_demo_gate_funnel_counts,
        get_demo_gate_history,
        get_ticker_thresholds,
        todays_or_the_last,
    )
    from backend.demo_config import DemoConfigUnavailable, get_demo_config

    rows, day = todays_or_the_last(get_demo_gate_history, datetime.now(timezone.utc))
    thresholds = get_ticker_thresholds()
    try:
        cfg = get_demo_config()
        flat, bar = cfg["l3_score_threshold_min"], cfg["l3_score_threshold_on"]
    except DemoConfigUnavailable:
        flat, bar = None, True         # R162 a: shown as unknown, never as a default (the gate halts and mails)
    for row in rows:
        row["l3_score_threshold_min"] = thresholds.get(row["sector"], flat) if bar else None       # a book without a bar judges no score by it
        if row.get("l5_positioning_checks"):
            try:
                row["l5_positioning_checks"] = _json.loads(row["l5_positioning_checks"])
            except Exception:
                row["l5_positioning_checks"] = None
    from backend.gate.lock_codes import as_api, decorate_rows
    return {"rows": decorate_rows(rows, "demo"), "earlier_day": day, "funnel": get_demo_gate_funnel_counts(), "locks": as_api()}


@router.get("/demo/trades")
def get_demo_trades():
    from backend.db import get_all_trades
    return get_all_trades()


@router.get("/demo/stats")
def get_demo_stats():
    """Closed demo trades overall and per signal_class, in /api/live/stats' form (db.demo_trade_stats): the wallet
    panel shows the same in-session figures for both books."""
    from backend.db import demo_trade_stats
    return demo_trade_stats()


@router.get("/demo/pnl_calendar")
def get_demo_pnl_calendar():
    """Realised P&L per New York exit date, demo book (backend/pnl_calendar.py)."""
    from backend.pnl_calendar import book_calendar
    return book_calendar("demo")


@router.get("/wallet/equity")
def wallet_equity():
    """Demo's curve, its last point at the newest poll's prices. The page lays the wallet's own balance on that point (App.jsx, adaptEquity), so the
    open names are not asked of Yahoo a second time each half minute, which kept the curve waiting for three to six seconds (2026-12-30)."""
    from backend.db import get_equity_curve
    return get_equity_curve()


# ── Backtest ──────────────────────────────────────────────────────────────────

class BacktestRequest(BaseModel):
    start_date: str
    end_date: str
    initial_balance: float = 10_000.0
    book: Literal["live", "demo"] = "live"      # whose values the fields left empty take (backend/backtest/book_values.py)
    take_profit_pct:     float | None = None
    stop_loss_pct:       float | None = None
    trailing_stop_pct:   float | None = None
    atr_exits:              bool       = False
    earnings_filter_days:   int | None = None
    time_stop_days:         int | None = None
    l3_score_threshold_min:     float | None = None
    max_entries_per_day: int   | None = None

    @field_validator("initial_balance")
    @classmethod
    def balance_positive(cls, v: float) -> float:
        if v < 100:
            raise ValueError("initial_balance must be at least $100")
        return v

    @field_validator("take_profit_pct")
    @classmethod
    def tp_range(cls, v: float | None) -> float | None:
        if v is not None and not (0.01 <= v <= 1.0):
            raise ValueError("take_profit_pct must be between 0.01 and 1.0")
        return v

    @field_validator("stop_loss_pct")
    @classmethod
    def sl_range(cls, v: float | None) -> float | None:
        if v is not None and not (0.01 <= v <= 0.50):
            raise ValueError("stop_loss_pct must be between 0.01 and 0.50")
        return v

    @field_validator("trailing_stop_pct")
    @classmethod
    def tsl_range(cls, v: float | None) -> float | None:
        if v is not None and not (0.01 <= v <= 0.50):
            raise ValueError("trailing_stop_pct must be between 0.01 and 0.50")
        return v

    @field_validator("time_stop_days")
    @classmethod
    def tdays_positive(cls, v: int | None) -> int | None:
        if v is not None and v < 1:
            raise ValueError("time_stop_days must be >= 1")
        return v

    @field_validator("l3_score_threshold_min")
    @classmethod
    def l1_range(cls, v: float | None) -> float | None:
        if v is not None and not (0.0 <= v <= 1.0):
            raise ValueError("l3_score_threshold_min must be between 0.0 and 1.0")
        return v

    @field_validator("max_entries_per_day")
    @classmethod
    def epd_positive(cls, v: int | None) -> int | None:
        if v is not None and v < 1:
            raise ValueError("max_entries_per_day must be >= 1")
        return v


# ── Settings ──────────────────────────────────────────────────────────────────

@router.get("/tickers")
def get_tickers():
    """Return all sectors with their current ticker lists."""
    sectors = _active_sectors()
    return {
        name: {"etf": cfg["etf"], "tickers": cfg["tickers"]}
        for name, cfg in sectors.items()
    }


@router.post("/tickers/{sector}/add")
def add_ticker_to_sector(sector: str, ticker: str):
    try:
        updated = add_ticker(sector, ticker.upper().strip())
        return {"sector": sector, "tickers": updated[sector]["tickers"]}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/tickers/{sector}/remove")
def remove_ticker_from_sector(sector: str, ticker: str):
    try:
        updated = remove_ticker(sector, ticker.upper().strip())
        return {"sector": sector, "tickers": updated[sector]["tickers"]}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/settings")
def get_settings():
    """Return current demo and live threshold configs."""
    from backend.demo_config import DemoConfigUnavailable, get_demo_config
    from backend.live_config import LiveConfigUnavailable, get_live_config, own_ruling
    try:
        live = get_live_config()
    except LiveConfigUnavailable as e:          # R090 a: shown as unavailable, never as defaults
        live = {"unavailable": str(e)}
    try:
        demo = get_demo_config()
    except DemoConfigUnavailable as e:          # R162 a: the same for demo
        demo = {"unavailable": str(e)}
    try:
        held = sorted(own_ruling())
    except (OSError, ValueError, KeyError) as e:            # Promote would refuse: the window says so instead of showing rows
        logger.warning(f"settings: demo's list of differences could not be read — {type(e).__name__}: {e}")
        held = None
    return {
        "demo": demo,
        "live": live,
        "own_ruling": held,                     # what the Promote button leaves alone
    }


@router.post("/settings/demo")
def update_demo_settings(updates: dict):
    """A change by hand in demo's file, with its reason (`reason`), which goes into demo's list as his word (backend/demo_list.py)."""
    from backend.config_types import ConfigTypeError
    from backend.demo_list import NoReason, by_hand
    try:
        return {"config": by_hand({k: v for k, v in updates.items() if k != "reason"}, str(updates.get("reason") or ""))}
    except (ConfigTypeError, NoReason) as e:       # 2026-12-18: a wrong kind is refused, never written
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/settings/live")
def update_live_settings(updates: dict):
    """Update live gate thresholds at runtime."""
    from backend.config_types import ConfigTypeError
    from backend.live_config import set_live_config
    try:
        return {"config": set_live_config(updates)}
    except ConfigTypeError as e:                   # 2026-12-18: a wrong kind is refused, never written
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/backtest/book-values")
def get_book_values(book: Literal["live", "demo"] = "live"):
    """What a backtest's empty fields take from the book, and what the engine leaves out of it."""
    from backend.backtest.book_values import page
    return page(book)


@router.post("/backtest/run")
def run_backtest(req: BacktestRequest):
    """
    Run a historical backtest using the L3 SCORE quantitative signal engine.
    Downloads historical OHLCV data and simulates the full position lifecycle
    (entry on signal, exit on TP/SL/time-stop) across the requested date range.
    A field left empty takes the chosen book's own value.
    """
    from backend.backtest.book_values import for_run
    from backend.backtest.engine_fast import run
    try:
        values = for_run(req.book, req.model_dump(include={"take_profit_pct", "stop_loss_pct", "trailing_stop_pct", "earnings_filter_days",
                                                           "time_stop_days", "l3_score_threshold_min", "max_entries_per_day"}))
        return run(req.start_date, req.end_date, req.initial_balance, atr_exits=req.atr_exits, **values)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Backtest failed: {e}")


class BacktestABRequest(BacktestRequest):
    """Extends BacktestRequest with Sharpe engine params for A/B comparison."""
    vol_target:   float = 0.15
    vol_lookback: int   = 20
    max_leverage: float = 2.0


@router.post("/backtest/run-ab")
def run_backtest_ab(req: BacktestABRequest):
    """
    Run both engines on the same precomputed data and return side-by-side results.
    Engine A: return-optimized (engine_fast, fixed Kelly sizing).
    Engine B: Sharpe-optimized (engine_sharpe, vol-targeting + SPY regime sizing).
    Precompute is called once and shared — no duplicate downloads.
    """
    from backend.backtest.book_values import FIELDS, for_run
    from backend.backtest.engine_fast import precompute
    from backend.backtest.engine_fast import run as run_fast
    from backend.backtest.engine_sharpe import run as run_sharpe
    try:
        pc = precompute(req.start_date, req.end_date)

        values = for_run(req.book, req.model_dump(include={"trailing_stop_pct", "max_entries_per_day", *FIELDS}))
        shared = {"precomputed": pc, "trailing_stop_pct": req.trailing_stop_pct, "max_entries_per_day": req.max_entries_per_day,
                  **{k: values[k] for k in FIELDS}}
        result_a = run_fast(req.start_date, req.end_date, req.initial_balance, atr_exits=req.atr_exits,
                            earnings_filter_days=req.earnings_filter_days, **{**values, **shared})
        result_b = run_sharpe(
            req.start_date, req.end_date, req.initial_balance,
            vol_target=req.vol_target,
            vol_lookback=req.vol_lookback,
            max_leverage=req.max_leverage,
            **shared,
        )
        return {"a": result_a, "b": result_b}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"A/B backtest failed: {e}")


# ── Watchlist ──────────────────────────────────────────────────────────────────

@router.get("/watchlist")
def get_watchlist():
    """Return watchlist tickers enriched with current signal data."""
    from backend.db import get_watchlist, latest_signals, prev_signals_by_ticker
    from backend.sector_regime import compute_ticker_signals
    from backend.sector_transitions import (
        compute_ticker_rotation_scores,
        get_rotation_forecast,
    )

    entries         = get_watchlist()
    tk_signals      = compute_ticker_signals()
    rotation_scores = compute_ticker_rotation_scores()
    prev_tk         = prev_signals_by_ticker()

    # Sectors currently identified as pre-rotation setups
    try:
        forecast         = get_rotation_forecast()
        watching_sectors = {w["sector"] for w in forecast.get("watching", [])} \
                           if forecast.get("available") else set()
    except Exception as e:
        logger.warning(f"rotation forecast not read, pre-rotation is not told: {type(e).__name__}: {e}")
        watching_sectors = None

    # Build current score map from latest signals
    latest = {s["ticker"]: s["signal_score"] for s in latest_signals(limit=500)}

    result = []
    for e in entries:
        ticker  = e["ticker"]
        tk      = tk_signals.get(ticker, {})
        score   = latest.get(ticker)
        prev    = prev_tk.get(ticker)
        if score is not None and prev is not None:
            if score - prev > 0.01:
                trend = "up"
            elif prev - score > 0.01:
                trend = "down"
            else:
                trend = "flat"
        else:
            trend = "flat"
        result.append({
            "ticker":         ticker,
            "sector":         e["sector"],
            "added_at":       e["added_at"],
            "source":         e["source"],
            "score":          round(score, 4) if score is not None else None,
            "signal":         tk.get("signal"),
            "streak_days":    tk.get("streak_days", 0),
            "trend":          trend,
            "velocity":       tk.get("velocity"),           # accelerating/decelerating/flat
            "velocity_5d":    tk.get("velocity_5d"),        # raw 5d score delta
            "rotation_score": rotation_scores.get(ticker),  # composite 0–1 rotation score
            "pre_rotation":   None if watching_sectors is None else e["sector"] in watching_sectors,  # in a predicted-next sector; None: not told
        })
    return result


@router.post("/watchlist/{ticker}")
def add_to_watchlist(ticker: str):
    """Manually add a ticker to the watchlist."""
    ticker = _validate_ticker(ticker)
    from backend.db import latest_signals, upsert_watchlist
    signals = [s for s in latest_signals(limit=500) if s["ticker"] == ticker]
    if not signals:
        raise HTTPException(status_code=404, detail=f"No signal found for {ticker}")
    upsert_watchlist(ticker, signals[0]["sector"], source="manual")
    return {"ticker": ticker, "status": "added"}


@router.delete("/watchlist/{ticker}")
def remove_from_watchlist(ticker: str):
    """Remove a ticker from the watchlist."""
    ticker = _validate_ticker(ticker)
    from backend.db import remove_watchlist
    found = remove_watchlist(ticker)
    if not found:
        raise HTTPException(status_code=404, detail=f"{ticker} not in watchlist")
    return {"ticker": ticker, "status": "removed"}


# ── Regime Bayes ──────────────────────────────────────────────────────────────

@router.get("/sectors/regime-bayes")
def sectors_regime_bayes():
    """
    Latest Bayesian regime result: sector posteriors, adjusted scores,
    allocation percentages, and IPO sentiment.
    Returns {"available": false} if no EOD run has completed yet.
    """
    import json

    from backend.db import get_sector_posteriors_asof, sector_posteriors_written_at
    from backend.regime.ipo_sentiment import CACHE_PATH
    from backend.scheduler import _get_regime_bayes, eod_newest_due_session

    rb     = _get_regime_bayes()
    result = rb.last_result()

    if result is None:
        return {"available": False, "reason": "Waiting for the first EOD regime run (08:30 ET before the open, for the previous session)"}

    # Staleness on the NYSE calendar, not on weekdays (2026-11-30). A calendar failure is a
    # visible unknown on the card (stale None), never a silent "fresh".
    try:
        expected_date = eod_newest_due_session().isoformat()
    except Exception as e:
        logger.warning(f"regime-bayes: newest due session not computed — {e}")
        expected_date = None

    # Load cached IPO context if available
    ipo_context = None
    try:
        with open(CACHE_PATH) as f:
            ipo_context = json.load(f).get("context")
    except Exception:
        pass

    posteriors_1d = get_sector_posteriors_asof(result.date, days_back=1)
    posteriors_7d = get_sector_posteriors_asof(result.date, days_back=7)

    return {
        "available":   True,
        "date":        result.date,
        # The session date says which close the result reads; computed_at says when it was written (the next
        # morning's 08:30 ET run), so the card cannot read as stale on the day it was computed (2026-11-30).
        "computed_at": sector_posteriors_written_at(result.date),
        "expected_date": expected_date,
        "stale":       None if expected_date is None else result.date < expected_date,
        "leader":      result.leader,
        "qualifiers":  result.qualifiers,
        "allocation":  result.allocation,
        "leaderboard": [
            {
                "rank":            e.rank,
                "sector":          e.sector,
                "aggregate_score": e.aggregate_score,
                "posterior":       e.posterior,
                "adjusted_score":  e.adjusted_score,
                "allocation":      e.allocation,
                "signal_trace":    e.signal_trace,
                "delta":           e.posterior - posteriors_1d[e.sector] if e.sector in posteriors_1d else None,
                "delta_7d":        e.posterior - posteriors_7d[e.sector] if e.sector in posteriors_7d else None,
            }
            for e in result.leaderboard
        ],
        "ipo_context": ipo_context,
    }


@router.post("/sectors/regime-bayes/run")
def trigger_regime_bayes(persist: bool = False):
    """Manually trigger an EOD regime update.

    persist=false (default): compute-and-return on today's inputs as they stand —
    a throwaway RegimeBayes instance, no DB / result-cache / trace writes, the
    scheduler singleton untouched. This is the mid-session "show me the regime
    now" use. persist=true: the real EOD path, which refuses before 16:15 ET
    (2026-09-16: mid-session persisting runs stamped today's row from intraday
    inputs and blocked the genuine close write — 7 of 10 rows in 09-02..09-15).

    persist=true runs FOR the most recent NYSE session whose 16:15 ET slot has
    passed, not for the wall-clock date: this endpoint is the only caller of
    run_eod_regime's as_of=None path, and taking the wall-clock date let a press on
    a weekend stamp a row with a non-session date (the Sunday 2026-08-23 trace row).
    It refuses when that session already has persisted posteriors: a re-run would
    decay from live state that already includes the session and double-count it.
    There is no overwrite (removed 2026-09-26; a stale ?overwrite=true is ignored
    and gets the refusal) — recomputing a persisted session is
    scripts/replay_eod_regime.py.
    The response reports which of those happened rather than always saying ok.
    """
    from backend.scheduler import run_eod_regime, preview_eod_regime
    try:
        if persist:
            status = run_eod_regime()
            return {"status": "ok" if status == "ok" else "refused",
                    "persisted": status == "ok", "result": status,
                    "note": {
                        "ok":               "persisted for the last due session",
                        "refused_exists":   "that session already has posteriors — recompute with scripts/replay_eod_regime.py",
                        "refused_intraday": "16:15 ET close has not passed",
                        "no_inputs":        "input fetch failed — see server log",
                        "failed":           "update raised — see server log",
                    }.get(status, "see server log")}
        result = preview_eod_regime()
        if result is None:
            raise HTTPException(status_code=503, detail="preview failed — see server log")
        return {
            "status": "ok", "persisted": False, "date": result.date,
            "leader": result.leader, "qualifiers": result.qualifiers,
            "allocation": result.allocation,
            "leaderboard": [
                {"sector": e.sector, "rank": e.rank, "aggregate_score": e.aggregate_score,
                 "posterior": e.posterior, "adjusted_score": e.adjusted_score, "allocation": e.allocation}
                for e in result.leaderboard
            ],
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Threshold calibration ──────────────────────────────────────────────────────

@router.post("/calibrate/ticker-thresholds")
def calibrate_ticker_thresholds():
    """
    Recompute per-sector ticker thresholds from ticker_history.
    Run after backfill completes. Takes ~5s.
    """
    from backend.ticker_threshold_calibration import calibrate
    thresholds = calibrate()
    return {"thresholds": thresholds, "sectors": len(thresholds)}


@router.get("/calibrate/ticker-thresholds")
def get_ticker_thresholds():
    """Return currently active per-sector thresholds. `default_fallback` is sector_regime's default
    for a sector with no calibrated row, not the score lock's fallback: the L3 lock and the pre-filter both fall back
    to the book's l3_score_threshold_min (one default per book since 2026-11-07; until then L3 read
    demo's constant in both books). Neither bites while every sector is calibrated (15 of 15 on 11-07)."""
    from backend.db import get_ticker_thresholds
    from backend.sector_regime import TICKER_THRESHOLD_DEFAULT
    thresholds = get_ticker_thresholds()
    return {
        "thresholds": thresholds,
        "default_fallback": TICKER_THRESHOLD_DEFAULT,
        "calibrated": len(thresholds) > 0,
    }


# ── Market window (ops) ───────────────────────────────────────────────────────

_LOG_DIR = Path(__file__).parent.parent.parent / "logs"
_AUDIT_DIR = Path(__file__).parent.parent.parent / "audit"
# The launcher's heartbeat outcome (2026-09-30): the cell Niclas's after-work check
# reads while the counter-watch mail is off. "heartbeat <date> pushed @ <sha>" is
# push_heartbeat.py's success line; the two failure lines are market_window.sh's.
# backend.code_identity.identity_line, logged at startup (2026-10-02). Last match wins.
_SERVING_LINE   = re.compile(r"Serving commit (\w+) \(dirty: (True|False)")
_HEARTBEAT_OK   = re.compile(r"\| heartbeat \S+ pushed @ ")
_HEARTBEAT_FAIL = re.compile(r"\| (heartbeat push FAILED|not ready: .*no heartbeat pushed)")

_WINDOW_LINE = re.compile(
    r"^(\S+ \S+) \S+ \| (starting uvicorn|ended before window close|window closed|exit$"
    r"|outside ET window|port \d+ already bound|clock drift vs Windows: (-?\d+)s)"
)

def _evening_over(d: str, now) -> bool:
    """Whether what runs after session d's close is due: the put/call rows are read at 16:30 ET and the audit published at 16:33."""
    from datetime import datetime as _dt
    from datetime import time as _time
    from backend.scheduler import NY
    return now >= _dt.combine(_dt.fromisoformat(d).date(), _time(16, 40), tzinfo=NY)


def _pcr_state(d: str, rows: int, now) -> bool | None:
    """True = session d has its put/call rows; False = it was due and has none; None = not due yet. Until 2026-12-30 today stood with a red cross
    from the open on, as the regime's and the audit's columns had before it."""
    return True if rows else (False if _evening_over(d, now) else None)


def _audit_state(d: str, audit_date: str | None, now) -> bool | None:
    """True = the nightly audit published for session d; False = it was due and did
    not; None = not due yet (before 16:40 ET on d — publish runs 16:33 ET), or older
    than the one state the audit keeps. Before 2026-09-30 today read False all day,
    the same "a day that isn't over reads as a failed day" the regime column fixed."""
    if audit_date is not None and d < audit_date:
        return None
    if d == audit_date:
        return True
    return False if _evening_over(d, now) else None


def _window_now():
    """The ops window's clock. A seam (2026-12-03): tests hold the window on fixed dates
    instead of one that grows with the calendar."""
    from datetime import datetime

    from backend.scheduler import NY
    return datetime.now(NY)


@router.get("/ops/window")
def get_market_window(days: int = 10):
    """
    Session coverage and launcher events for the scheduled market window
    (scripts/market_window.sh) — the dashboard surface for what CHECK 80's
    coverage line and the market_window_<date>.log files record. Per NYSE
    session in the last `days` calendar days: demo gate cycles written vs
    expected (session minutes / GATE_INTERVAL, early closes from the calendar),
    and the launcher's own lines: start, early end (uvicorn died or the wrapper
    was signalled), clean close, no-op exits. Today's row is partial by nature.
    cycle_reasons (from 2026-10-04): scheduler cycles per exit reason per book,
    and manual /gate/run cycles, which the counts above exclude; None before.
    """
    from datetime import datetime, timedelta

    from backend.config import GATE_INTERVAL
    from backend.scheduler import NY, _nyse_session_bounds

    now = _window_now()
    today = now.date()
    since = (today - timedelta(days=days)).isoformat()

    def _regime_due(session_close) -> bool:
        nxt = session_close.date() + timedelta(days=1)
        while _nyse_session_bounds(nxt.isoformat()) is None:
            nxt += timedelta(days=1)
        return now >= datetime.combine(nxt, datetime.min.time(), tzinfo=NY).replace(hour=8, minute=30)
    with closing(get_db()) as conn:   # sqlite3's own context manager never closes (CHECK 45)
        # One cycle = one cycle_started_at, both books (audit/gate_cycles.py, 2026-10-01).
        from audit.gate_cycles import cycle_starts, expected_cycles
        starts = {"demo": cycle_starts(conn, "demo_gate_history", since),
                  "live": cycle_starts(conn, "live_gate_history", since)}
        # Why each cycle ended (2026-10-04, backend/gate/cycle.py): a quiet cycle and
        # a halted one both write no gate row; the reason tells them apart.
        reasons: dict[str, dict] = {}
        try:
            for d, job, trig, reason, n in conn.execute(
                    "SELECT substr(started_at, 1, 10), job, trigger, COALESCE(reason, outcome, 'running'), "
                    "COUNT(*) FROM gate_cycles WHERE started_at >= ? GROUP BY 1, 2, 3, 4", (since,)).fetchall():
                book = "live" if job == "run_live_gate" else "demo"
                r = reasons.setdefault(d, {"demo": {}, "live": {}, "manual": {"demo": 0, "live": 0}})
                if trig == "manual":
                    r["manual"][book] += n
                else:
                    r[book][reason] = r[book].get(reason, 0) + n
        except Exception:
            reasons = {}       # table not created yet (backend not started since 10-04)
        regime = {r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM sector_posterior_history WHERE date >= ?", (since,)).fetchall()}
        from backend.db import pcr_rows_by_day
        from backend.gate.l5_positioning import PCR_OI_SOURCE
        by_source = pcr_rows_by_day(since)            # the source's that decides, and yfinance's for the days before Alpaca's first
        first = min(by_source[PCR_OI_SOURCE], default="9999")
        pcr = {**{d: n for d, n in by_source["yfinance"].items() if d < first}, **by_source[PCR_OI_SOURCE]}
        # Startup catch-ups that raised (2026-09-29): the latch key is the durable record
        # (startup_catchup:<name>:<NY date>, set once per catch-up per day, never cleared).
        # Session flags (2026-10-03): written by the out-of-process cycle watch.
        try:
            partial = {r[0]: dict(zip(("status", "cause", "cycles", "expected"), r[1:])) for r in conn.execute(
                "SELECT date, status, cause, cycles, expected FROM session_flags "
                "WHERE kind = 'partial' AND date >= ?", (since,)).fetchall()}
        except Exception:
            partial = {}
        catchup_failed: dict[str, list[str]] = {}
        for (key,) in conn.execute("SELECT key FROM alert_latches WHERE key LIKE 'startup_catchup:%'").fetchall():
            _, name, d = key.split(":", 2)
            if d >= since:
                catchup_failed.setdefault(d, []).append(name)
    # The nightly audit keeps only its latest state; earlier sessions read as unknown.
    audit_date = None
    try:
        import json
        gen = json.loads((_AUDIT_DIR / "state" / "latest.json").read_text()).get("generated_at")
        audit_date = datetime.fromisoformat(gen).astimezone(NY).date().isoformat() if gen else None
    except (OSError, ValueError):
        pass
    # Counter-watch result (2026-09-29): latest only, like the audit. True = the
    # off-host heartbeat watcher recorded that session; False = gap alerted or the
    # counter-check errored; None = no record for that date.
    watcher = {}
    try:
        import json
        w = json.loads((_AUDIT_DIR / "state" / "watcher.json").read_text())
        if w.get("status") in ("ran", "gap", "error"):
            watcher[w["date"]] = {"ok": w["status"] == "ran", "detail": w.get("detail", "")}
    except (OSError, ValueError, KeyError):
        pass

    sessions = []
    for i in range(days, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        bounds = _nyse_session_bounds(d)
        if bounds is None:
            continue
        demo_starts, live_starts = starts["demo"].get(d, []), starts["live"].get(d, [])
        events, drift, heartbeat = [], None, None
        log = _LOG_DIR / f"market_window_{d}.log"
        if log.exists():
            for line in log.read_text(errors="replace").splitlines():
                if _HEARTBEAT_OK.search(line):
                    heartbeat = True
                elif _HEARTBEAT_FAIL.search(line) and heartbeat is None:
                    heartbeat = False
                m = _WINDOW_LINE.match(line)
                if not m:
                    continue
                if m.group(3) is not None:
                    drift = int(m.group(3))
                else:
                    events.append({"at": m.group(1)[:16], "event": m.group(2).strip()})
        serving = None
        app_log = _LOG_DIR / f"apex_{d}.log"
        if app_log.exists():
            for line in app_log.read_text(errors="replace").splitlines():
                if "Serving commit" in line:
                    m = _SERVING_LINE.search(line)
                    serving = ({"commit": m.group(1), "dirty": m.group(2) == "True"} if m
                               else {"commit": None, "dirty": None})
        # Cycle watch (2026-10-03, scripts/cycle_watch.py): one line per in-hours run.
        # None = no run logged that session (before 10-05, or the watch task never fired).
        watch = None
        wlog = _LOG_DIR / f"cycle_watch_{d}.log"
        if wlog.exists():
            wl = [ln for ln in wlog.read_text(errors="replace").splitlines() if " | " in ln]
            if wl:
                watch = {"runs": len(wl), "stale_runs": sum("STALE" in ln for ln in wl),
                         "alerted": any("alert sent" in ln for ln in wl),
                         "last_at": wl[-1][11:16], "last": wl[-1].split(" | ", 1)[1]}
        started = any(e["event"] == "starting uvicorn" for e in events)
        ended_early = any(e["event"] == "ended before window close" for e in events)
        closed = any(e["event"] == "window closed" for e in events)
        sessions.append({
            "date": d,
            "cycles": len(demo_starts),
            "expected": expected_cycles(bounds[0], bounds[1], demo_starts, GATE_INTERVAL),
            "live_cycles": len(live_starts),
            "live_expected": expected_cycles(bounds[0], bounds[1], live_starts, GATE_INTERVAL),
            "cycle_reasons": reasons.get(d),
            "early_close": bounds[1].hour < 16,
            "launcher": ("ended_early" if ended_early else "closed" if closed
                         else "running" if started else "not_started"),
            "events": events,
            "clock_drift_s": drift,
            "heartbeat_pushed": heartbeat,
            "serving_commit": serving,
            "startup_catchups_failed": sorted(catchup_failed.get(d, [])),
            "cycle_watch": watch,
            "partial": partial.get(d),
            # 2026-09-21: the window closed at 16:17 ET and neither collect_pcr nor the
            # audit ran; nothing on the dashboard said so. Same-day catch-ups exist now.
            # regime is due at 08:30 ET on the next session (moved pre-open 2026-09-22):
            # None until then, so today's row does not read as a missed run all day.
            "eod": {"regime": True if d in regime else (False if _regime_due(bounds[1]) else None),
                    "pcr_rows": pcr.get(d, 0), "pcr": _pcr_state(d, pcr.get(d, 0), now),
                    "audit": _audit_state(d, audit_date, now),
                    "watcher": watcher.get(d, {}).get("ok"),
                    "watcher_detail": watcher.get(d, {}).get("detail", "")},
        })
    try:   # while off by decision, the panel greys W instead of showing a daily red
        from audit.publish_state import WATCHER_GAP_ALERT
        watcher_alert_enabled = bool(WATCHER_GAP_ALERT)
    except Exception:
        watcher_alert_enabled = None
    return {"gate_interval_min": GATE_INTERVAL, "sessions": sessions,
            "watcher_alert_enabled": watcher_alert_enabled}


@router.get("/ops/jobs")
def get_job_runs_status():
    """
    Last start/finish/outcome per stamped scheduler job (job_runs), with the
    age of the last finish. The dashboard surface for CHECK 86: prune_signals
    stopped firing for three weeks (09-16 → 10-07) because its 02:00 ET slot
    sat outside the market window, and nothing showed it. `stale` marks a job
    whose last successful finish is older than its max_age_h.
    """
    from datetime import datetime, timezone

    from backend.db import get_job_runs
    # prune_signals daily, at each session's launch; the judges on each session (a long weekend is 96 h)
    max_age_h = {"prune_signals": 30, "judge_claude": 100, "judge_grok": 100}
    now = datetime.now(timezone.utc)
    out = []
    for r in get_job_runs():
        age_h = None
        if r["finished_at"]:
            age_h = round((now - datetime.fromisoformat(r["finished_at"])).total_seconds() / 3600, 1)
        limit = max_age_h.get(r["job"])
        stale = limit is not None and (r["outcome"] != "ok" or age_h is None or age_h > limit)
        out.append({**r, "age_h": age_h, "max_age_h": limit, "stale": stale})
    return {"jobs": out}


@router.get("/ops/pyramid")
def get_pyramid():
    """
    The APEX pyramid, derived (Niclas 2026-10-21): audit/QUESTIONS.md maps every question to the
    register rows that answer it; audit/question_map.py reads each row's state from its register
    and rolls the questions up. An unreadable register is a 503 with its cause, never a pyramid of
    zeros.
    """
    from audit.question_map import RegisterUnread, build
    try:
        return build()
    except RegisterUnread as e:
        raise HTTPException(status_code=503, detail=f"pyramid: {e}")


@router.get("/ops/cockpit")
def get_cockpit():
    """The demo and live tabs' first questions, per book (R221 a, 2026-12-22): does it work, what can be lost, does the
    challenger win, why was nothing bought. Stored rows only: no broker call, no price fetch (backend/cockpit.py)."""
    from backend.cockpit import summary
    return summary()


@router.get("/ops/companies")
def get_companies():
    """The index's company names by ticker, for every page that shows a name (frontend/src/companyNames.js holds the roster's own)."""
    from backend.name_list import companies
    return {"companies": companies()}


@router.get("/ops/names")
def get_names(book: str = "demo"):
    """Every name `book` may buy, sector by sector in the order it asks (demo without a bar) or by how far each score stands over its
    sector's bar, and what happened to each today (Niclas 2026-12-23: the page with four hundred names). Stored rows only
    (backend/name_list.py)."""
    from backend.name_list import BOOKS, names
    if book not in BOOKS:
        raise HTTPException(status_code=404, detail=f"no list of names for {book!r}")
    try:
        return names(book)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"names: {type(e).__name__}: {e}") from e


@router.get("/ops/sentiment")
def get_sentiment_answers(days: int = 90):
    """What L4 asked Grok, what each source gave, and the newest answers with their whole question (backend/gate/sentiment_answers.py); and
    `beside`, what is written of the same names judged piece by piece (backend/gate/news_judged.py)."""
    from backend.gate import news_judged, sentiment_answers
    days = max(1, min(days, 365))
    return {**sentiment_answers.overview(days), "beside": news_judged.overview(days)}


@router.get("/ops/review")
def get_review_answers(days: int = 90):
    """What Claude was asked in L6 REVIEW, what it answered, which purchases its answer settled either way, and how the share has moved since
    (backend/gate/review_answers.py)."""
    from backend.gate import review_answers
    return review_answers.overview(max(1, min(days, 365)))


@router.get("/ops/critical-ledger")
def get_critical_ledger():
    """
    The CRITICAL ledger for the NIGHTLY AUDIT card (2026-11-29, the ledger remainder; R119, R160 a): open items first,
    then disposed ones with their action, reference and date, and the runtime alerts recorded since the last fold.
    The ledger is written only by the nightly run (audit/critical_ledger.py); a missing file is a 503 with its cause,
    never an empty ledger.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from audit import critical_ledger as cl
    if not cl.LEDGER.exists():
        raise HTTPException(status_code=503, detail=f"critical ledger: {cl.LEDGER.name} missing (the nightly run writes it)")
    led = cl.load()
    items = [dict(it, key=k) for k, it in led.get("items", {}).items()]
    open_ = [it for it in items if not it.get("disposition")]
    disposed = sorted((it for it in items if it.get("disposition")), key=lambda it: it["first_seen"], reverse=True)
    runtime = cl.RUNTIME.read_text(encoding="utf-8").splitlines() if cl.RUNTIME.exists() else []
    today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    late = {it["key"] for it in cl.undisposed_at_open(led, today)}
    return {"updated": led.get("updated"), "open": sorted(open_, key=lambda it: it["first_seen"]),
            "past_bundle": sorted(late), "disposed": disposed[:10], "disposed_total": len(disposed),
            "runtime_lines": len(runtime)}


@router.get("/ops/exceptions")
def get_exception_census(days: int = 7):
    """The Test tab's HANDLED EXCEPTIONS card (2026-12-18, CHECK 108): exception_census summed per site over the last
    `days` New York days, each with its register treatment (unregistered when the register has no row, gone when the
    code it was caught in is not there any more). Unregistered and fault sites first."""
    import json
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    from backend.db import exception_census_rows
    from backend.exception_census import gone
    today = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
    since = (today - timedelta(days=max(1, days) - 1)).isoformat()
    reg_path = Path(__file__).resolve().parents[2] / "audit" / "exception_register.json"
    register = json.loads(reg_path.read_text()).get("sites", {})
    summed: dict[tuple, int] = {}
    for row in exception_census_rows(since):
        k = (row["site"], row["qualname"], row["exc_type"])
        summed[k] = summed.get(k, 0) + int(row["n"])
    order = {"fault": 0, "unregistered": 1, "expected": 2}
    sites = []
    for (site, qual, typ), n in summed.items():
        entry = register.get(f"{site}:{qual}:{typ}")
        left = None if entry else gone(site, qual)
        sites.append({"site": site, "qualname": qual, "exc_type": typ, "n": n,
                      "treatment": entry.get("treatment", "expected") if entry else "gone" if left else "unregistered",
                      "why": entry.get("why") if entry else left})
    sites.sort(key=lambda x: (order.get(x["treatment"], 3), -x["n"]))
    return {"since": since, "as_of": datetime.now(timezone.utc).isoformat(), "total": sum(summed.values()),
            "sites": sites}


@router.get("/ops/entry-fills")
def get_entry_fills(limit: int = 15):
    """
    Live entries at the fill vs the quote (2026-10-13; CHECK 89). Since the paper
    reset (live_account_since): entries with an order id, how many carry their fill
    (entry_filled_at), how many do not yet (P&L on the quote), mean absolute slip of
    fill vs signal_price, the largest, the count over 1%, and the newest `limit` rows.
    as_of is when this was computed; the panel shows it.
    """
    from datetime import datetime, timezone

    from backend.db import ENTRY_FILL_EXCEPTED
    from backend.live_config import get_live_config
    since = get_live_config()["live_account_since"]
    with closing(get_db()) as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, ticker, timestamp, outcome, signal_price, entry_price, entry_filled_at, pnl "
            "FROM live_trades WHERE alpaca_order_id IS NOT NULL AND timestamp >= ? ORDER BY timestamp DESC",
            (since,)).fetchall()]
    for r in rows:
        r["slip"] = (r["entry_price"] / r["signal_price"] - 1
                     if r["entry_filled_at"] and r["signal_price"] else None)
    slips = [r for r in rows if r["slip"] is not None]
    big = max(slips, key=lambda r: abs(r["slip"]), default=None)
    return {
        "as_of":      datetime.now(timezone.utc).isoformat(),
        "since":      since,
        "entries":    len(rows),
        "at_fill":    len(slips),
        "on_quote":   sum(1 for r in rows if not r["entry_filled_at"] and r["id"] not in ENTRY_FILL_EXCEPTED),
        "excepted":   {str(i): why for i, why in ENTRY_FILL_EXCEPTED.items() if any(r["id"] == i for r in rows)},
        "mean_abs_slip": sum(abs(r["slip"]) for r in slips) / len(slips) if slips else None,
        "largest":    {k: big[k] for k in ("ticker", "timestamp", "slip")} if big else None,
        "over_1pct":  sum(1 for r in slips if abs(r["slip"]) > 0.01),
        "orders":     _order_integrity(since),
        "rows":       rows[:limit],
    }


def _order_integrity(since: str) -> dict:
    """Book against broker since the reset (2026-11-14): entries left broker_unknown (order item 7c, should be 0),
    closes booked at the quote (QUOTE_EXIT, audit finding 5), and entries refused by the pre-submit open-order read
    (E1, 2026-11-28: broker_holds and broker_read_failed, both should be 0). Readbacks that found an order are logged, not stored
    (outcome_reason on an executed row would read as a refusal in the capacity panel)."""
    from backend.db import QUOTE_EXIT
    with closing(get_db()) as conn:
        unknown = conn.execute("SELECT COUNT(*) FROM live_gate_history WHERE outcome_reason LIKE 'broker_unknown%' "
                               "AND timestamp >= ?", (since,)).fetchone()[0]
        # E1 remainder (2026-11-28): still open after the exit pass's re-read (not re-read, failed, or found standing,
        # which halts the gate until resolve_broker_unknown); 0 when every broker_unknown is resolved.
        from backend.db import BROKER_UNKNOWN_OPEN
        unknown_open = conn.execute(f"SELECT COUNT(*) FROM live_gate_history WHERE {BROKER_UNKNOWN_OPEN}").fetchone()[0]
        quote = conn.execute("SELECT COUNT(*) FROM live_trades WHERE exit_confidence LIKE ? AND timestamp >= ?",
                             (QUOTE_EXIT + "%", since)).fetchone()[0]
        # E1 (2026-11-28): the pre-submit open-order read's two refusals, counted apart as CHECK 89 counts them.
        holds, read_failed = (conn.execute("SELECT COUNT(*) FROM live_gate_history WHERE outcome_reason LIKE ? "
                                           "AND timestamp >= ?", (f"{r}%", since)).fetchone()[0]
                              for r in ("broker_holds", "broker_read_failed"))
        # E1: entries whose readback after the submit failed or read a status Alpaca did not take (CHECK 89's count).
        entry_unconfirmed = conn.execute(
            "SELECT COUNT(*) FROM live_trades WHERE timestamp >= ? AND (entry_order_status LIKE 'unread%' "
            "OR entry_order_status IN ('rejected', 'canceled', 'expired'))", (since,)).fetchone()[0]
        # R163 a (2026-11-30): entries since the readback's build with no status at all, so the readback never ran
        # (CHECK 89's no-status count; ENTRY_STATUS_SINCE).
        from backend.db import ENTRY_STATUS_SINCE
        entry_no_status = conn.execute(
            "SELECT COUNT(*) FROM live_trades WHERE timestamp >= ? AND entry_order_status IS NULL",
            (max(since, ENTRY_STATUS_SINCE),)).fetchone()[0]
    return {"broker_unknown": unknown, "broker_unknown_open": unknown_open, "quote_exits": quote,
            "readback_found": "logged (WARNING 'readback found')",
            "broker_holds": holds, "broker_read_failed": read_failed, "entry_unconfirmed": entry_unconfirmed,
            "entry_no_status": entry_no_status}


@router.get("/ops/layers")
def get_ops_layers():
    """The Test tab's sub-tabs by layer: each nightly WARNING/CRITICAL on its check's layer, worst level per layer."""
    from backend import ops_layers
    return ops_layers.summary()


@router.get("/ops/shadows")
def get_shadows():
    """Everything that runs beside the trading and decides nothing: what it would do, since when, what it has said and when it is read, with the
    rules demo's file has switched off (backend/shadows.py)."""
    from backend import shadows
    return shadows.overview()


@router.get("/ops/l3-shadow")
def get_l3_shadow(days: int = 7):
    """L3 shadow (R088 a, built 2026-12-16): this week's thresholds from the 07-07 reset beside the live ones, and the
    tickers the shadow would have added or removed at the candidate filter, per date, book and sector."""
    from backend import l3_shadow
    return l3_shadow.summary(days)


@router.get("/ops/freshness")
def get_signal_freshness(days: int = 10):
    """
    Session bound on gate candidates, per NYSE session (Finding 1, 2026-10-10;
    CHECK 87). Per session: scheduler gate cycles, cycles that refused tickers as
    stale and how many ticker-cycles, cycles where every would-be candidate was
    stale (no_fresh_candidates), gate rows checked per book, and rows whose signal
    was written before the open (should be 0; nonzero means the bound was
    bypassed). Observed half, not enforced (review 2026-10-17): in-session rows
    whose newest bar is not the session's, per book and per sector, with how many
    were entered. Rows from before 2026-10-10 carry no signal_ts (unrecorded).
    series: polls that said whether a series lacked a finished session at Yahoo
    (since 2026-12-23, CHECK 114), how many had one laid in from Alpaca, and how
    many still lacked one; null where no poll of the day says.
    sources: our own names read from Yahoo and from Alpaca side by side (R235 a),
    and how many of the added names' prices came over the last week (R233 a).
    as_of is when this was computed; the panel shows it.
    """
    from collections import defaultdict
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    from backend.gate.freshness import bar_date_mismatch, stale_reason
    from backend.scheduler import _nyse_session_bounds

    ny = ZoneInfo("America/New_York")
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).isoformat()

    def day(ts: str) -> str:
        return datetime.fromisoformat(ts).astimezone(ny).date().isoformat()

    out: dict[str, dict] = defaultdict(lambda: {
        "cycles": 0, "stale_cycles": 0, "stale_ticker_cycles": 0, "no_fresh": 0,
        "live": {"checked": 0, "unrecorded": 0, "violations": 0, "bar_mismatch": 0,
                 "bar_mismatch_entered": 0, "no_bar_date": 0, "by_sector": {}},
        "demo": {"checked": 0, "unrecorded": 0, "violations": 0, "bar_mismatch": 0,
                 "bar_mismatch_entered": 0, "no_bar_date": 0, "by_sector": {}}})
    conn = get_db()
    try:
        for r in conn.execute("SELECT started_at, reason, stale_excluded FROM gate_cycles "
                              "WHERE started_at >= ? AND trigger = 'scheduler'", (since,)).fetchall():
            d = out[day(r["started_at"])]
            d["cycles"] += 1
            if r["stale_excluded"]:
                d["stale_cycles"] += 1
                d["stale_ticker_cycles"] += r["stale_excluded"]
            if r["reason"] == "no_fresh_candidates":
                d["no_fresh"] += 1
        rows = {book: conn.execute(f"SELECT cycle_started_at, sector, gate_decision, signal_ts, bar_date "
                                   f"FROM {table} "
                                   "WHERE cycle_started_at >= ?", (since,)).fetchall()
                for book, table in (("live", "live_gate_history"), ("demo", "demo_gate_history"))}
        # The newest poll of each day: how many of its series lacked a finished session at Yahoo (CHECK 114, 2026-12-23)
        polls = conn.execute("SELECT timestamp, COUNT(*) AS n, COUNT(bars_lacking) AS told, COALESCE(SUM(bars_put_back > 0), 0) AS laid, "
                             "COALESCE(SUM(bars_lacking > 0), 0) AS lacking FROM signals WHERE timestamp >= ? GROUP BY timestamp ORDER BY timestamp", (since,)).fetchall()
    finally:
        conn.close()
    series: dict[str, dict] = {}
    for r in polls:
        d = series.setdefault(day(r["timestamp"]), {"polls": 0, "laid": 0, "lacking": 0})
        if r["told"]:
            d["polls"] += 1
            d["laid"] += r["laid"] > 0
            d["lacking"] += r["lacking"] > 0
    opens: dict[str, datetime | None] = {}
    for book, rs in rows.items():
        for r in rs:
            dd = day(r["cycle_started_at"])
            b = out[dd][book]
            if r["signal_ts"] is None:
                b["unrecorded"] += 1
                continue
            if dd not in opens:
                bounds = _nyse_session_bounds(dd)
                opens[dd] = bounds[0].astimezone(timezone.utc) if bounds else None
            b["checked"] += 1
            if opens[dd] is None or stale_reason(r["signal_ts"], r["bar_date"], dd, opens[dd]):
                b["violations"] += 1
                continue
            if r["bar_date"] is None:
                b["no_bar_date"] += 1
            elif bar_date_mismatch(r["bar_date"], dd):
                entered = r["gate_decision"] == "TRADE_EXECUTED"
                b["bar_mismatch"] += 1
                b["bar_mismatch_entered"] += entered
                sec = b["by_sector"].setdefault(r["sector"] or "?", {"rows": 0, "entered": 0})
                sec["rows"] += 1
                sec["entered"] += entered
    from backend.data import two_sources
    return {"as_of": now.isoformat(), "sources": {"agree": two_sources.agree(), "week": two_sources.came(now)},
            "sessions": [{"date": d, **v, "series": series.get(d)} for d, v in sorted(out.items(), reverse=True)]}


@router.get("/ops/bundle")
def get_weekend_bundle():
    """
    The weekend bundle (audit/bundle.py; built in the week's last publish and
    mailed): every non-INFO finding, TODO marker, signal with no reader,
    config change since the last bundle and unfiled weekly report read, each
    with its first-seen date. The
    Saturday reading surface; decisions are made from it, nothing is removed
    automatically. present=False until the first bundle is built.
    An open CRITICAL that the ledger has been given an action for since the bundle was built carries it as `done` and is not counted:
    on 2026-12-30 one mended on 12-25 still stood in red as waiting its seventh day.
    """
    import json
    from datetime import datetime, timezone
    f = _AUDIT_DIR / "state" / "bundle.json"
    if not f.exists():
        return {"present": False, "as_of": datetime.now(timezone.utc).isoformat()}
    from audit import critical_ledger
    b = json.loads(f.read_text())
    ledger = critical_ledger.load(_AUDIT_DIR / "state" / "critical_ledger.json").get("items", {})
    items, counts = [], dict(b.get("counts", {}))
    for i in b.get("items", []):
        acted = i["section"] == "act" and (ledger.get(i["key"].removeprefix("act:")) or {}).get("disposition")
        if acted:
            i = {**i, "done": f"{acted['action']} {acted['ref']}"}
            counts["act"] -= 1
            counts["no_scope"] = counts.get("no_scope", 0) - (not i.get("scope"))
        items.append(i)
    return {"present": True, "as_of": datetime.now(timezone.utc).isoformat(),
            "generated_at": b["generated_at"], "host_commit": b.get("host_commit"),
            "counts": counts, "items": items,
            "excepted": b.get("excepted", [])}


@router.get("/ops/live-config")
def get_live_config_state():
    """Whether data/live_config.json is available (M12, R090 a, 2026-11-21; R150 b, 2026-11-28): when it is missing,
    unreadable or gives no value for a runtime key, live
    entries halt with the cause on each gate_cycles row; the Test tab's LIVE CONFIG card shows it in red."""
    from datetime import datetime, timezone

    from backend.live_config import _CONFIG_PATH, LiveConfigUnavailable, get_live_config
    out = {"as_of": datetime.now(timezone.utc).isoformat(), "path": f"data/{_CONFIG_PATH.name}"}
    try:
        return {**out, "available": True, "cause": None, "keys": len(get_live_config())}
    except LiveConfigUnavailable as e:
        return {**out, "available": False, "cause": str(e), "keys": 0}


@router.get("/ops/demo-config")
def get_demo_config_state():
    """Whether data/demo_config.json is available, and what demo's exits run on (M12's demo half, R162 a,
    2026-11-30): when the file is missing, unreadable or gives no value for a runtime key, demo entries halt with the
    cause on each gate_cycles row and exits run on the last good config (data/demo_config.last_good.json); with
    neither, exits halt too. The Test tab's DEMO CONFIG card shows it in red."""
    from datetime import UTC, datetime

    from backend.demo_config import state
    return {"as_of": datetime.now(UTC).isoformat(), **state()}


@router.get("/ops/config-sources")
def get_config_sources():
    """What is known of each setting's value, by book: the registry's kind, the value it speaks of and what the tests said (audit/PARAMETERS.json).
    The settings page shows it at the field. Until 2026-12-30 it warned by bounds written by hand in the spring, "Above 6: signal quality
    degrades" over the 9 and the 14 places that the tests of December stand behind."""
    import json
    rows = json.loads((_AUDIT_DIR / "PARAMETERS.json").read_text(encoding="utf-8"))["parameters"]
    out: dict[str, dict] = {"demo": {}, "live": {}}
    for name, r in rows.items():
        if m := re.fullmatch(r"data/(demo|live)_config\.json:(\w+)", name):
            out[m[1]][m[2]] = {"kind": r["kind"], "value": r["value"], "source": r["source"]}
    return out


class M4ResetIn(BaseModel):
    book: str
    reason: str


@router.post("/ops/m4-reset")
def post_m4_reset(body: M4ResetIn, request: Request):
    """Reset M4 rule 1 (the drawdown) in one book (R174 a, built 2026-12-07; vault
    raw/notes/2026-12/2026-12-03-apex-m4-reset-button-prep.md), or lift its last stop, which only a person does (R242 c): the row is
    the last stop's when that stands, and begins both counts anew. Refused unless one of them stands failed now (409); the
    reason is required (422). The record's equity, peak and drawdown are computed here, never sent by the client, and
    its host commit is the serving process's. Rules 2 and 3 are untouched. The client
    header guard (main.require_client_header) covers this route like every mutating /api route."""
    from backend.db import insert_m4_reset
    from backend.gate import l0_portfolio
    if body.book not in ("live", "demo"):
        raise HTTPException(status_code=422, detail=f"book must be live or demo, not {body.book!r}")
    if not body.reason.strip():
        raise HTTPException(status_code=422, detail="a reason is required")
    ident = getattr(request.app.state, "code_identity", None)
    if not ident or not ident.get("commit"):
        raise HTTPException(status_code=503, detail="the serving code's identity is unknown; no reset recorded")
    now = l0_portfolio.rule1_now(body.book)
    guard = now["guard"]
    if not now["failed"] and not guard["failed"]:
        raise HTTPException(status_code=409, detail=(
            f"M4 rule 1 does not stand failed in {body.book}: drawdown {now['drawdown']['drawdown']:.2%} "
            f"< {now['max']:.0%}, nor does the last stop: {guard['drawdown']:.2%} < {guard['max']:.0%}; nothing to reset"))
    dd, rule = (guard, l0_portfolio.HALT_GUARD) if guard["failed"] else (now["drawdown"], now["rule"])
    rec = insert_m4_reset(body.book, rule, dd["equity"], dd["peak"], dd["drawdown"], body.reason.strip(),
                          ident["commit"], bool(ident.get("dirty")))
    logger.warning(f"M4 reset ({body.book}, {rule}): the window restarts at equity ${dd['equity']:,.2f} "
                   f"(peak was ${dd['peak']:,.2f}, drawdown {dd['drawdown']:.2%}); reason: {rec['reason']}")
    return rec


@router.get("/ops/m4-resets")
def get_m4_resets():
    """Per book: M4 rule 1 now (drawdown, peak, equity, verdict, the newest reset) and the last stop's room; and every
    reset record. The Settings tab's M4 reset and the Test tab's card read it."""
    from datetime import UTC, datetime

    from backend.db import list_m4_resets
    from backend.gate import l0_portfolio
    books = {}
    for b in ("live", "demo"):
        try:
            books[b] = l0_portfolio.rule1_now(b)
        except Exception as e:                      # one book's failure is shown, never hides the other
            logger.warning(f"m4-resets: rule 1 for {b} could not be read — {type(e).__name__}: {e}")
            books[b] = {"book": b, "error": f"{type(e).__name__}: {e}"}
    return {"as_of": datetime.now(UTC).isoformat(), "books": books, "records": list_m4_resets()}


@router.get("/ops/roster")
def get_roster_state():
    """Whether data/tickers.json is readable, and what get_sectors() serves (R176 a's fallback role, 2026-12-07): an
    unreadable roster is served from its last good copy (data/tickers.last_good.json, its age the time since the last
    valid read); with neither, every cycle raises and nothing trades. Roster edits refuse while the file is
    unreadable. The Test tab's ROSTER card shows it in red."""
    from datetime import UTC, datetime

    from backend.ticker_config import state
    return {"as_of": datetime.now(UTC).isoformat(), **state()}


@router.get("/ops/config-changes")
def get_config_change_log(limit: int = 20):
    """The latest runtime config writes, one row per changed key (2026-11-07, Job 2): Settings saves, Promotes,
    corrupt-file resets and default materialisations of live_config.json and demo_config.json, with old and new
    values. Writes before the build were not recorded; git holds only what was committed."""
    from datetime import datetime, timezone

    from backend.db import get_config_changes
    return {"as_of": datetime.now(timezone.utc).isoformat(), "rows": get_config_changes(limit=limit)}


@router.get("/ops/gate-capacity")
def get_gate_capacity(days: int = 7):
    """
    Slot capacity as the gate decided it (2026-11-07, vault scope 2026-11-06 Job 1): per book, the latest cycle that
    recorded its held count and cap (gate_cycles held_at_start / l2_risk_max_positions_count), the cycles in the last
    `days` days that started at or over the cap, and the latest cycle's serial order (rank, ticker, pre-rotation,
    open count, overflow threshold, decision). Cycles and rows before the build carry NULL: "not recorded", so a book
    with no recorded cycle says so instead of showing zero.
    """
    from datetime import datetime, timedelta, timezone

    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    out = {"as_of": datetime.now(timezone.utc).isoformat(), "days": days, "books": {}}
    with closing(get_db()) as conn:   # sqlite3's own context manager never closes (CHECK 45)
        for book, job, table in (("live", "run_live_gate", "live_gate_history"), ("demo", "run_gate", "demo_gate_history")):
            last = conn.execute(
                "SELECT started_at, held_at_start, l2_risk_max_positions_count FROM gate_cycles "
                "WHERE job = ? AND held_at_start IS NOT NULL ORDER BY started_at DESC LIMIT 1", (job,)).fetchone()
            at_cap = conn.execute(
                "SELECT COUNT(*) FROM gate_cycles WHERE job = ? AND started_at >= ? AND held_at_start IS NOT NULL "
                "AND held_at_start >= l2_risk_max_positions_count", (job, since)).fetchone()[0]
            recorded = conn.execute(
                "SELECT COUNT(*) FROM gate_cycles WHERE job = ? AND started_at >= ? AND held_at_start IS NOT NULL",
                (job, since)).fetchone()[0]
            order = []
            if last:
                order = [dict(r) for r in conn.execute(
                    f"SELECT exec_rank, ticker, pre_rotation, l2_risk_open_count, l2_risk_overflow_threshold, "
                    f"gate_decision FROM {table} WHERE cycle_started_at = ? AND exec_rank IS NOT NULL "
                    f"ORDER BY exec_rank", (last["started_at"],))]
            out["books"][book] = {
                "last_cycle": dict(last) if last else None,
                "cycles_recorded": recorded, "cycles_at_cap": at_cap, "last_order": order,
            }
    return out


@router.get("/ops/rejections")
def get_live_rejections(days: int = 10):
    """
    Why orders were refused or failed after the candidate was chosen, per book, and what live's sector cap test
    saw (2026-09-27). Per day: refusals counted by outcome_reason, the refusing rule's identifier (position_open,
    notional_too_small, price_missing, sector_cap, broker_error; demo's wallet adds l2_risk_max_positions_count and loss_cap);
    FILTERED_UNKNOWN rows count as "unknown" (the 19 reasonless rejections of 05-25..08-10 in history, and any
    new outcome no rule covers). Demo writes outcome_reason from lock labels phase 2 (2026-10-31: "demo = live
    except trading"). Cap rows: every live decision where the execution-side cap test ran, with the enforced cap
    (dynamic, or flat_fallback) and whether the flat cap would have decided differently. Observe only.
    """
    import json
    from collections import Counter
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    from backend.gate.lock_codes import UNKNOWN

    _STHLM = ZoneInfo("Europe/Stockholm")

    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

    def _days(table: str, extra: str = "") -> tuple[list[dict], list]:
        with closing(get_db()) as conn:   # sqlite3's own context manager never closes (CHECK 45)
            rows = conn.execute(
                f"SELECT timestamp, ticker, sector, gate_decision, outcome_reason{extra} "
                f"FROM {table} WHERE timestamp >= ? "
                f"AND (outcome_reason IS NOT NULL OR gate_decision = ?{' OR cap_check IS NOT NULL' if extra else ''}) "
                "ORDER BY timestamp DESC",
                (since, UNKNOWN),
            ).fetchall()
        by_day: dict[str, Counter] = {}
        for r in rows:
            if r["outcome_reason"] or r["gate_decision"] == UNKNOWN:
                reason = (r["outcome_reason"] or "unknown").split(":", 1)[0]
                # Day in Stockholm local — the operator's clock, not the UTC row date.
                day = datetime.fromisoformat(r["timestamp"]).astimezone(_STHLM).date().isoformat()
                by_day.setdefault(day, Counter())[reason] += 1
        return [{"date": d, "reasons": dict(c)} for d, c in sorted(by_day.items(), reverse=True)], rows

    live_days, live_rows = _days("live_gate_history", ", cap_check")
    demo_days, _ = _days("demo_gate_history")
    caps, disagree = [], Counter()
    for r in live_rows:
        if r["cap_check"]:
            cc = json.loads(r["cap_check"])
            caps.append({"timestamp": r["timestamp"], "ticker": r["ticker"], "sector": r["sector"],
                         "decision": r["gate_decision"], **cc})
            disagree[cc["source"]] += 1
            if cc["over_cap"] != cc["over_flat"]:
                disagree["dynamic_rejects_flat_allows" if cc["over_cap"] else "flat_rejects_dynamic_allows"] += 1
    return {
        "days":      live_days,
        "demo_days": demo_days,
        "caps":      caps,
        "summary":   {"cap_tests": len(caps), **disagree},
    }
