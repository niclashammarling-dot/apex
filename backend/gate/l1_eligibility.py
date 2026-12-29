"""
gate/l1_eligibility.py — L1 ELIGIBILITY

The first and coarsest gate in the apex lock chain. Combines two checks:

  A. Regime eligibility — is this ticker's sector currently qualifying
     for portfolio allocation? Sector must have allocation > 0 in the
     latest regime result. regime_bayes uses hysteresis (enter ≥ 0.37 = ENTRY_COMPOSITE_MIN × clamp ceiling,
     exit < 0.33) so the allocation field is the authoritative signal.
     A book whose l1_eligibility_regime_on is off runs without the layer (R225 a): the rule passes, and
     every open sector may enter.

  B. Macro filter — are current conditions safe for new entries?
       1. VIX above threshold — market-wide fear, block all tickers
       2. Within N days of a scheduled macro event (FOMC, CPI, NFP)
     The ticker's earnings rules are L2 RISK's (backend/gate/l2_risk.py, phase 3 2026-10-31); since phase 4a
     (2026-11-28) the chain calls them as their own step right after this lock passes (l2_risk.earnings_lock).

If the regime singleton hasn't run yet this session, the lock fails
safely with a clear reason rather than crashing downstream locks.

Deliberately minimal — no scoring logic, no signal computation.
Downstream locks (Quant, Sentiment, Leading, Claude) handle quality.

Public API:
    from gate.l1_eligibility import evaluate
    result = evaluate(ticker, sector, cfg)
"""
from __future__ import annotations

import threading
import time
from datetime import date

from loguru import logger

from backend.config import EXCLUDED_SECTORS, SPY_TICKER
from backend.gate.lock_codes import FAIL, NO_DATA, PASS
from backend.gate import lock_codes
from backend.gate.types import LockResult
# One calendar for L1 ELIGIBILITY and both backtest engines (2026-10-17, Niclas: "live måste ha
# en enda kalender att gå efter"): backend/macro_calendar.py, official FOMC / BLS dates.
# _CPI/_FOMC/_NFP_DATES are re-exported: tests/test_l1_eligibility_macro_blackout.py imports them from here.
from backend.macro_calendar import (CPI_DATES as _CPI_DATES, FOMC_DATES as _FOMC_DATES,  # noqa: F401
                                    MACRO_DATES as _MACRO_DATES, NFP_DATES as _NFP_DATES,  # noqa: F401
                                    macro_status as _shared_macro_status)
from backend.regime.regime_bayes import ALLOCATION_ENTRY_THRESHOLD, ALLOCATION_EXIT_THRESHOLD, LEADERBOARD_SIZE

LOCK_ID = 1

# ── VIX cache ─────────────────────────────────────────────────────────────────
_vix_cache: dict = {}
_vix_lock  = threading.Lock()
_VIX_TTL   = 30 * 60   # 30 minutes
_NO_ANSWER_TTL = 5 * 60  # a question the clock ended is not asked again for every candidate of the cycle, and is asked at the next one

# ── Economic calendar ─────────────────────────────────────────────────────────
# Imported at the top from backend/macro_calendar.py.

# FOMC spans two meeting days; pre-event window is 2 to cover the full session.
# CPI and NFP are single-day releases; their window comes from l1_eligibility_macro_event_days (cfg).
_FOMC_PRE_EVENT_DAYS = 2

def evaluate(ticker: str, sector: str, cfg: dict) -> LockResult:
    """
    Evaluate eligibility for a ticker.

    data["rule_states"] holds each check that ran, by the identifier it emits (lock_codes.rule_for maps it
    to its rule): PASS, FAIL (the fail_type), or NO_DATA when the check had no input and let the ticker
    through (VIX unreadable). The pre-event penalties are decided at the score test
    (chain.py), so they are not here.

    Checks (in order):
      1. Regime: sector must be in leaderboard above allocation floor
      2. VIX: must be below threshold
      3. Market trend: SPY's last completed close must not be under its 50-day average (2026-12-16); a book
         with l1_eligibility_market_trend_size above 0 passes instead, and buys that share of a position (R226 a)
      4. Macro events: must not be within blackout window of FOMC/CPI/NFP
    The earnings rules follow as L2 RISK's own step (l2_risk.earnings_lock, phase 4a 2026-11-28).

    Args:
        ticker: Stock ticker symbol
        sector: Apex sector name
        cfg:    Config dict (demo_config or live_config) — supplies
                l1_eligibility_vix_max, l1_eligibility_macro_event_days, l1_eligibility_regime_on,
                l1_eligibility_market_trend_size, sectors_opened

    Returns:
        LockResult with lock_id=1
    """
    states: dict[str, str] = {}
    result = _evaluate(ticker, sector, cfg, states)
    if not result.passed:
        states[result.data["fail_type"]] = FAIL
    result.data["rule_states"] = states
    return result


def _evaluate(ticker: str, sector: str, cfg: dict, states: dict[str, str]) -> LockResult:
    # ── 0. Structural exclusion — before any market-state check ──────────────
    if sector in EXCLUDED_SECTORS and sector not in cfg["sectors_opened"]:      # demo opens two of them (R220 b)
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason=f"Sector '{sector}' excluded from entry: {EXCLUDED_SECTORS[sector]}",
            data={
                "regime_available": True,
                "fail_type":        "excluded_sector",
                "sector":           sector,
                "exclusion_reason": EXCLUDED_SECTORS[sector],
            },
        )

    # ── A. Regime eligibility ─────────────────────────────────────────────────
    if not cfg["l1_eligibility_regime_on"]:
        states["regime"] = PASS
        return _market(sector, cfg, states, {"regime_layer": "off"}, f"Sector '{sector}' is open; no regime layer in this book",
                       {"regime_layer": "off", "sector": sector})
    regime_result = _get_regime_result()

    if regime_result is None:
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason="Regime module has not run this session — eligibility cannot be determined",
            data={"regime_available": False, "fail_type": "regime_unavailable"},
        )

    sector_entry = _find_sector(regime_result, sector)

    if sector_entry is None:
        leaders = [e.sector for e in regime_result.leaderboard]
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason=(
                f"Sector '{sector}' below leaderboard cutoff — "
                f"only top {LEADERBOARD_SIZE} sectors by adjusted score qualify "
                f"(leaders: {', '.join(leaders)})"
            ),
            data={
                "regime_available":  True,
                "fail_type":         "below_leaderboard_cutoff",
                "sector":            sector,
                "leaderboard_size":  LEADERBOARD_SIZE,
                "leaderboard":       leaders,
            },
        )

    adjusted_score = sector_entry.adjusted_score
    allocation     = sector_entry.allocation
    rank           = sector_entry.rank

    if allocation == 0:
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason=(
                f"Sector '{sector}' has no allocation — "
                f"adjusted score {adjusted_score:.3f} below hysteresis band "
                f"(entry ≥ {ALLOCATION_ENTRY_THRESHOLD}, exit < {ALLOCATION_EXIT_THRESHOLD})"
            ),
            data={
                "regime_available":    True,
                "fail_type":          "regime_floor",
                "sector":             sector,
                "adjusted_score":     adjusted_score,
                "allocation":         allocation,
                "rank":               rank,
                "entry_threshold":    ALLOCATION_ENTRY_THRESHOLD,
                "exit_threshold":     ALLOCATION_EXIT_THRESHOLD,
            },
        )

    states["regime"] = PASS
    return _market(
        sector, cfg, states, {"regime_available": True, "adjusted_score": adjusted_score},
        f"Sector '{sector}' qualifies — adjusted score {adjusted_score:.3f} (rank #{rank}, allocation {allocation:.1%})",
        {
            "regime_available": True,
            "sector":           sector,
            "adjusted_score":   adjusted_score,
            "allocation":       allocation,
            "rank":             rank,
            "entry_threshold":  ALLOCATION_ENTRY_THRESHOLD,
            "exit_threshold":   ALLOCATION_EXIT_THRESHOLD,
            "regime_leader":    regime_result.leader,
            "regime_date":      regime_result.date,
        })


def _market(sector: str, cfg: dict, states: dict[str, str], seen: dict, reason: str, passed: dict) -> LockResult:
    """The market's own conditions, the same for every sector: VIX, SPY's trend, the macro calendar. `seen` goes with a stop,
    `reason` and `passed` with a pass: what the sector's part above found, or that it did not run."""
    # ── B. Macro filter ───────────────────────────────────────────────────────
    l1_eligibility_vix_max     = cfg["l1_eligibility_vix_max"]                 # the book's file, no default (R150 b)
    l1_eligibility_macro_pre_event_penalty = cfg["l1_eligibility_macro_pre_event_penalty"]
    today             = date.today()

    vix = _get_vix()
    if vix is not None and vix >= l1_eligibility_vix_max:
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason=f"VIX={vix:.1f} >= threshold {l1_eligibility_vix_max}",
            data={
                **seen,
                "fail_type":        "vix",
                "vix":              vix,
            },
        )

    states["vix"] = PASS if vix is not None else NO_DATA

    # Market trend (Niclas 2026-12-16, "A på alla, bara spy"): no new entry while the market falls. Every rule passed
    # on GD, LMT and HII 12-11 with SPY 6.2 % under its 50-day average; the locks judge the ticker, none the market.
    # Fail closed: an unreadable SPY stops the entry with its cause (a money-path input, R090 a), never a pass.
    # A book with a size above 0 buys that share of a position instead (R226 a, Niclas 2026-12-23): the stop cost 1.4 % a
    # year and lowered no fall (vault 2026-12-22-apex-a-test-book-as-full-as-the-real-one-preregistration.md, cell G).
    trend = _get_market_trend()
    under = trend is not None and trend["close"] < trend["sma"]
    size = cfg["l1_eligibility_market_trend_size"]
    if trend is None or (under and not size):
        reason = (f"Market trend unreadable: {MARKET_TREND_TICKER} daily closes not available — failing closed"
                  if trend is None else
                  f"Market falling: {MARKET_TREND_TICKER} {trend['close']:.2f} on {trend['date']} under its "
                  f"{MARKET_TREND_SMA_DAYS}-day average {trend['sma']:.2f} ({trend['close'] / trend['sma'] - 1:+.1%})")
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason=reason,
            data={
                **seen,
                "fail_type":        "market_trend",
                "market_trend":     trend,
                "vix":              vix,
            },
        )
    states["market_trend"] = PASS

    cpi_nfp_blackout = cfg["l1_eligibility_macro_event_days"]
    macro_status, event_desc = _macro_status(today, _FOMC_PRE_EVENT_DAYS, cpi_nfp_blackout)
    if macro_status == "hard_block":
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason=f"Macro event blackout: {event_desc}",
            data={
                **seen,
                "fail_type":        "macro_event",
                "event":            event_desc,
                "vix":              vix,
            },
        )
    states["macro_event"] = PASS
    macro_penalty_data: dict = {}
    if macro_status == "pre_event":
        macro_penalty_data = {
            "macro_pre_event":         True,
            "macro_pre_event_event":   event_desc,
            "l1_eligibility_macro_pre_event_penalty": l1_eligibility_macro_pre_event_penalty,
        }

    # ── Pass ──────────────────────────────────────────────────────────────────
    logger.debug(f"L1 ELIGIBILITY PASS — {reason}" + (f" VIX={vix:.1f}" if vix else ""))

    return LockResult.pass_(
        lock_id=LOCK_ID,
        score=1.0,
        reason=reason,
        data={
            **passed,
            **macro_penalty_data,
            "vix":              vix,
            "market_trend":     trend,
            **({"market_trend_size": size} if under else {}),
        },
    )


# ── L1's rules before the chain (phase 4a M4 (i), 2026-11-28) ─────────────────────────────────────────────────
# Moved from gate_runner, where both runners called them: the runners read their own book (open positions, the
# cooloff windows, the blocklist, the largest notional) and call these at the same point, before the chain.

def pre_chain_states(ticker: str, checks: dict[str, set[str]]) -> dict[str, str]:
    """L1's checks before the chain, each with its verdict for this ticker: the live blocklist, an open position,
    gate cooloff, exit cooloff (Niclas 2026-10-29: separate markers). Only the checks the candidate met are passed
    in (demo has no blocklist). Since 2026-11-28 pre-rotation candidates meet every check, the live blocklist
    included, and a candidate that fails one stops before the chain in both runners."""
    states: dict[str, str] = {}
    for ident, tickers in checks.items():
        lock_codes.put(states, ident, lock_codes.FAIL if ticker in tickers else lock_codes.PASS)
    return states


def affordability(states: dict[str, str], notional: float, price: float | None, *,
                   min_notional: float, whole_shares: bool) -> str | None:
    """L1's checks that an order can be bought, recorded in states: a price, a notional of at least
    `min_notional`, and with `whole_shares` (live's bracket orders) at least one share. Returns the refusing rule's
    identifier, or None. Used before the chain on the largest possible notional, and by live at execution."""
    lock_codes.put(states, "price_missing", lock_codes.FAIL if not price else lock_codes.PASS)
    if not price:
        return "price_missing"
    too_small = notional < min_notional or (whole_shares and int(notional / price) < 1)
    lock_codes.put(states, "notional_too_small", lock_codes.FAIL if too_small else lock_codes.PASS)
    return "notional_too_small" if too_small else None


# ── Regime helpers ────────────────────────────────────────────────────────────

def _get_regime_result():
    """Retrieve the current RegimeResult from the scheduler singleton."""
    try:
        from backend.scheduler import _get_regime_bayes
        rb = _get_regime_bayes()
        if rb is None:
            return None
        return rb.last_result()
    except Exception as e:
        logger.warning(f"L1 ELIGIBILITY: could not access regime singleton: {e}")
        return None


def _find_sector(regime_result, sector: str):
    """Find a sector entry in the regime leaderboard by name."""
    for entry in regime_result.leaderboard:
        if entry.sector == sector:
            return entry
    return None


# ── VIX helpers ───────────────────────────────────────────────────────────────

# VIX has never closed above ~90 (2008/2020 peaks). Anything above this is a
# yfinance data error, not a market reading — treat as unavailable (don't
# block) rather than substituting a default, so the bad read doesn't get
# masked. 2026-06-04: a single VIX=332.9 read blocked an entire session.
_VIX_SANITY_CEILING = 100.0


# ── Market trend (2026-12-16) ─────────────────────────────────────────────────
# SPY's last completed daily close against the mean of the 50 completed closes ending there: the bar known at the
# open, the split read on 12-16 (vault raw/notes/2026-12/2026-12-16-apex-no-lock-reads-the-market-direction.md).
# Today's partial bar is dropped. Cached 30 minutes like VIX.
MARKET_TREND_TICKER   = SPY_TICKER
MARKET_TREND_SMA_DAYS = 50
_trend_cache: dict = {}
_trend_lock  = threading.Lock()


def market_trend_from_closes(closes, today: date) -> dict | None:
    """{"date", "close", "sma"} from a date-indexed series of daily closes: the last close before `today` and the
    mean of the MARKET_TREND_SMA_DAYS closes ending at it. None when fewer closes than that are there."""
    done = closes[[d.date() < today for d in closes.index]].dropna()
    if len(done) < MARKET_TREND_SMA_DAYS:
        return None
    window = done.iloc[-MARKET_TREND_SMA_DAYS:]
    return {"date": done.index[-1].date().isoformat(), "close": float(done.iloc[-1]),
            "sma": float(window.mean()), "days": MARKET_TREND_SMA_DAYS}


def _get_market_trend() -> dict | None:
    with _trend_lock:
        if _trend_cache.get("expires_at", 0) > time.time():
            return _trend_cache["value"]
    try:
        from backend.data import yahoo_bars
        data = yahoo_bars.download(MARKET_TREND_TICKER, period="6mo")
        closes = data["Close"].squeeze() if not data.empty else None
        if closes is not None:                       # yesterday left out at Yahoo would judge the market by the day before (2026-12-23)
            from backend.data.daily_bars import whole
            closes = whole(closes.to_frame("Close"), MARKET_TREND_TICKER).bars["Close"]
        value = market_trend_from_closes(closes, _market_today()) if closes is not None else None
    except TimeoutError as e:
        logger.warning(f"L1 ELIGIBILITY: market trend fetch failed — {e}")
        with _trend_lock:
            _trend_cache.update(value=None, expires_at=time.time() + _NO_ANSWER_TTL)
        return None
    except Exception as e:
        logger.warning(f"L1 ELIGIBILITY: market trend fetch failed — {e}")
        return None                                  # not cached: the next candidate tries again
    if value is None:
        logger.warning(f"L1 ELIGIBILITY: market trend unreadable — fewer than {MARKET_TREND_SMA_DAYS} daily closes")
        return None
    with _trend_lock:
        _trend_cache["value"]      = value
        _trend_cache["expires_at"] = time.time() + _VIX_TTL
    return value


def _market_today() -> date:
    """The exchange's date (New York): a bar dated today is today's partial session."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/New_York")).date()


def _get_vix() -> float | None:
    with _vix_lock:
        now = time.time()
        if _vix_cache.get("expires_at", 0) > now:
            return _vix_cache["value"]

    try:
        from backend.data import yahoo_bars
        data  = yahoo_bars.download("^VIX", period="1d", interval="1m")
        value = float(data["Close"].values.flatten()[-1]) if not data.empty else None
        if value is not None and value > _VIX_SANITY_CEILING:
            logger.warning(
                f"L1 ELIGIBILITY: VIX reading {value:.1f} exceeds sanity ceiling "
                f"{_VIX_SANITY_CEILING} — discarding as data error, treating as unavailable"
            )
            value = None
        with _vix_lock:
            _vix_cache["value"]      = value
            _vix_cache["expires_at"] = time.time() + _VIX_TTL
        logger.debug(f"L1 ELIGIBILITY: VIX={value:.2f}" if value else "L1 ELIGIBILITY: VIX fetch empty")
        return value
    except TimeoutError as e:
        logger.warning(f"L1 ELIGIBILITY: VIX fetch failed — {e}")
        with _vix_lock:
            _vix_cache.update(value=None, expires_at=time.time() + _NO_ANSWER_TTL)
        return None
    except Exception as e:
        logger.warning(f"L1 ELIGIBILITY: VIX fetch failed — {e}")
        return None


# ── Macro event helpers ───────────────────────────────────────────────────────

def _macro_status(today: date, fomc_blackout: int, cpi_nfp_blackout: int = 1) -> tuple[str, str | None]:
    """Return ("hard_block", desc), ("pre_event", desc), or ("clear", None).

    FOMC: hard block for the full pre-event window (fomc_blackout days).
    CPI/NFP: hard block on event day; pre_event within cpi_nfp_blackout days before.
    Post-event entries are never blocked — the print is known. The rule lives in
    backend/macro_calendar.py; a hard block now wins over a pre_event on the same day
    (the loop over a set used to return whichever matched first, 2026-10-17).
    """
    return _shared_macro_status(today, fomc_blackout, cpi_nfp_blackout)


def _check_calendar_expiry() -> None:
    """Warn when the macro calendar is within 60 days of expiring."""
    today       = date.today()
    future      = [d for d in _MACRO_DATES if d >= today]
    if not future:
        logger.error("L1 ELIGIBILITY: macro event calendar is exhausted — update backend/macro_calendar.py")
        return
    last_date   = max(future)
    days_left   = (last_date - today).days
    if days_left < 60:
        logger.warning(
            f"L1 ELIGIBILITY: macro calendar expires in {days_left}d (last entry {last_date.isoformat()}) "
            "— add next year's official dates to backend/macro_calendar.py before it runs dry"
        )

_check_calendar_expiry()

