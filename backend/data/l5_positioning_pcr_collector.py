"""
data/l5_positioning_pcr_collector.py — Daily P/C ratio collection for L5 POSITIONING baseline calibration.

Fetches near-term put/call OI ratios for all active APEX tickers after market close,
yfinance's to lock4_pcr_history and Alpaca's to pcr_history_alpaca.
backend/gate/pcr_baseline.py reads the table of the source that decides
(l5_positioning.PCR_OI_SOURCE) into the partial-pooled per-ticker P25 that L5
POSITIONING uses in "per_ticker_p25" mode (built 2026-09-17; the fixed
PCR_THRESHOLD 0.85 remains the "pooled_scalar" mode, both books' since 2026-12-22).

Design rules:
  - Only tickers in the current universe (get_sectors()) are collected — stays clean
    if the universe changes.
  - Idempotent: duplicate (ticker, date) rows are silently skipped.
  - Dislocation auto-flag: VIX >= VIX_DISLOCATION_THRESHOLD marks the day.
  - Uses the same 2-expiry logic as _check_put_call_ratio in l5_positioning.py so the
    baseline is directly comparable to live gate readings.

Entry point:
    from backend.data.l5_positioning_pcr_collector import collect_pcr_snapshot
    collect_pcr_snapshot()
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import yfinance as yf
from loguru import logger

from backend.data import yahoo_bars
from backend.db import insert_pcr_alpaca_observation, insert_pcr_observation
from backend.ticker_config import get_sectors

# Completion marker read by CHECK 78 (audit/checks_data.py). The check counts a
# session's PCR rows against the exchange calendar; since 2026-09-23 its window
# ends at the session itself once 16:30 ET has passed, so it can now examine a
# collection that is still being written. Measured 2026-09-23: the job takes
# ~93 s and the audit publishes at 16:33 ET — under one job-length of slack. A
# slow run (the chain fetches retry on empty responses) would otherwise report
# today's session as an irrecoverable gap while its rows were landing.
# So 78 gates on this marker, not on the clock: no marker for a date means
# "not finished", never "missing". Same intent-carrying-artifact shape as
# calibration_done.txt / CHECK 15.
PCR_DONE_PATH = Path(__file__).parent.parent.parent / "data" / "pcr_collect_done.json"

VIX_DISLOCATION_THRESHOLD = 30.0


def _fetch_vix() -> float | None:
    try:
        data = yahoo_bars.download("^VIX", period="1d", interval="1m")
        return float(data["Close"].values.flatten()[-1]) if not data.empty else None
    except Exception as e:
        logger.warning(f"PCR collector: VIX fetch failed — {e}")
        return None


def _fetch_pcr(ticker: str) -> dict | None:
    """
    Fetch near-term (2 expiries) put/call OI ratio for a ticker.
    Returns None on any data failure — caller skips the ticker.
    """
    try:
        t        = yf.Ticker(ticker)
        expiries = t.options
        if not expiries:
            logger.debug(f"PCR collector [{ticker}]: no options data")
            return None

        call_oi = put_oi = 0
        used_expiries: list[str] = []
        for exp in expiries[:2]:
            chain    = t.option_chain(exp)
            call_oi += int(chain.calls["openInterest"].fillna(0).sum())
            put_oi  += int(chain.puts["openInterest"].fillna(0).sum())
            used_expiries.append(exp)

        if call_oi + put_oi == 0:
            logger.debug(f"PCR collector [{ticker}]: zero open interest")
            return None

        pcr = put_oi / call_oi if call_oi > 0 else 99.0
        return {
            "pcr":      round(pcr, 4),
            "call_oi":  call_oi,
            "put_oi":   put_oi,
            "expiry_1": used_expiries[0] if len(used_expiries) > 0 else None,
            "expiry_2": used_expiries[1] if len(used_expiries) > 1 else None,
        }
    except Exception as e:
        logger.warning(f"PCR collector [{ticker}]: fetch failed — {e}")
        return None


def _fetch_pcr_alpaca(ticker: str, today: date) -> dict | None:
    """Alpaca's near-term put/call open interest over the two nearest expiries, with its open_interest_date (since
    2026-11-21 beside yfinance's; its own table, the deciding source's from 2026-12-28). None on any failure."""
    from backend.data import options_alpaca as oa
    try:
        rows = oa.contracts(ticker, today)
        exps = oa.nearest_expiries(rows)
        if not exps:
            return None
        c = sum(r["oi"] or 0 for r in rows if r["expiry"] in exps and r["type"] == "call")
        p = sum(r["oi"] or 0 for r in rows if r["expiry"] in exps and r["type"] == "put")
        if c + p == 0:
            return None
        return {"pcr": round(p / c, 4) if c else 99.0, "call_oi": c, "put_oi": p, "expiry_1": exps[0],
                "expiry_2": exps[1] if len(exps) > 1 else None, "oi_date": oa.oi_date(rows, exps)}
    except Exception as e:
        logger.warning(f"PCR collector [{ticker}]: Alpaca fetch failed — {e}")
        return None


def collect_pcr_snapshot(today: date | None = None) -> dict:
    """
    Fetch and store P/C ratios for all active APEX tickers.

    Args:
        today: Date to record observations for. Defaults to today (UTC date).

    Returns:
        Summary dict: {collected, skipped, errors, is_dislocation}
    """
    if today is None:
        today = datetime.now(timezone.utc).date()

    date_str = today.isoformat()
    sectors  = get_sectors()

    tickers = sorted({
        t
        for cfg in sectors.values()
        for t in cfg["tickers"]
    })

    vix            = _fetch_vix()
    is_dislocation = vix is not None and vix >= VIX_DISLOCATION_THRESHOLD

    if is_dislocation:
        logger.warning(
            f"PCR collector: VIX={vix:.1f} >= {VIX_DISLOCATION_THRESHOLD} — "
            f"marking {date_str} as dislocation day"
        )

    collected = skipped = errors = 0
    alpaca_collected = alpaca_errors = 0

    for ticker in tickers:
        alp = _fetch_pcr_alpaca(ticker, today)          # both sources every evening, whatever the other returns
        if alp is None:
            alpaca_errors += 1
        else:
            insert_pcr_alpaca_observation(ticker=ticker, date=date_str, oi_date=alp["oi_date"], pcr=alp["pcr"],
                                          expiry_1=alp["expiry_1"], expiry_2=alp["expiry_2"],
                                          call_oi=alp["call_oi"], put_oi=alp["put_oi"], is_dislocation=is_dislocation)
            alpaca_collected += 1
        result = _fetch_pcr(ticker)
        if result is None:
            errors += 1
            continue
        insert_pcr_observation(
            ticker         = ticker,
            date           = date_str,
            pcr            = result["pcr"],
            expiry_1       = result["expiry_1"],
            expiry_2       = result["expiry_2"],
            call_oi        = result["call_oi"],
            put_oi         = result["put_oi"],
            is_dislocation = is_dislocation,
        )
        collected += 1

    logger.info(
        f"PCR snapshot {date_str}: collected={collected} skipped={skipped} "
        f"errors={errors} dislocation={is_dislocation}; alpaca collected={alpaca_collected} errors={alpaca_errors}"
    )
    if alpaca_collected < 0.9 * len(tickers):
        logger.warning(f"PCR collector: Alpaca rows {alpaca_collected} of {len(tickers)} tickers on {date_str} — "
                       f"the source that decides lacks them for good (open interest is a snapshot)")

    # Written only when the run actually produced rows: a completed run that
    # collected nothing is a gap, and must stay visible to CHECK 78. Either
    # source's rows count (2026-12-25): with yfinance silent and Alpaca whole
    # the run was read as unfinished, and CHECK 78 judged neither table.
    if collected or alpaca_collected:
        try:
            PCR_DONE_PATH.write_text(json.dumps({
                "date":         date_str,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "collected":    collected,
                "errors":       errors,
                "alpaca_collected": alpaca_collected,
                "alpaca_errors":    alpaca_errors,
            }))
        except Exception as e:                      # never fail the collection on the marker
            logger.warning(f"PCR collector: could not write {PCR_DONE_PATH.name}: {e}")

    return {
        "collected":       collected,
        "skipped":         skipped,
        "errors":          errors,
        "alpaca_collected": alpaca_collected,
        "alpaca_errors":    alpaca_errors,
        "is_dislocation":  is_dislocation,
        "vix":             vix,
        "date":            date_str,
    }
