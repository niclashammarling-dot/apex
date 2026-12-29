"""
gate/l5_positioning.py — L5 POSITIONING: leading signals

Four sub-checks that ask "is informed/smart money positioning into this
ticker ahead of a move?":

  1. relative_strength    — ticker 5-day return > its sector ETF 5-day return
  2. put_call_ratio       — near-term options skewing toward calls (P/C < threshold)
  3. unusual_calls        — call volume >= 2x put volume (unusual accumulation)
  4. volume_accumulation  — up/down volume ratio > 1.2 over 20 days (equity-market
                            accumulation; independent of options and price momentum)

Passes when both groups pass: price (relative strength, volume accumulation; no data error)
and options (put/call ratio, unusual calls). Until 2026-06-03 it passed at 2 of the 4 checks
(min_pass); that flat rule let the CRM/NVDA/FDX entries through (CHECK 49, 50).

Public API:
    from gate.l5_positioning import evaluate
    result = evaluate(ticker, sector)
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from contextlib import contextmanager
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from loguru import logger

from backend.data import yahoo_bars
from backend.gate.types import LockResult
from backend.gate.pcr_baseline import pcr_threshold_for

# Shared semaphore across all outer gate-runner threads.
# Caps concurrent yfinance requests to stay below Yahoo rate-limit threshold.
# Current worst case: 5 outer threads × 3 inner fetches = 15 theoretical max.
# Set to 4: curl-cffi (used by yfinance ≥0.2.31) is a shared BoringSSL singleton;
# running >4 TLS handshakes simultaneously in WSL2 produces intermittent
# "curl:(35) TLS connect error" failures. Tune upward only on bare-metal Linux.
_YF_SEMAPHORE = threading.Semaphore(4)

# Hard ceiling on a single yfinance call. yf.download() defaults to timeout=10
# internally, but Ticker.options/.option_chain() take no timeout parameter and
# curl_cffi's shared BoringSSL singleton has been observed to hang outright
# under concurrent load rather than raise (2026-06-23: one ticker's L5 POSITIONING
# evaluation never returned, which blocked the entire gate cycle's
# ThreadPoolExecutor.shutdown(wait=True) forever — no further cycles ran).
# This bounds each sub-check's future so one hung call degrades to a logged
# failure instead of freezing the whole gate cycle. Acquiring the semaphore is
# itself time-bounded too: a thread that's still genuinely stuck inside a call
# leaks its permit permanently (Python has no way to cancel a running thread),
# but bounding acquire() means everyone else degrades to "fewer slots
# available" instead of every future caller blocking forever once permits run out.
_YF_CALL_TIMEOUT_S      = 15
_BARS_BOUND_S           = 12   # the bars' own clock, under the caller's 15: the question ends itself and gives its permit back
_YF_SEMAPHORE_TIMEOUT_S = 20

LOCK_ID  = 5


class _YfSemaphoreBusy(Exception):
    """Raised when the yfinance semaphore can't be acquired within the timeout —
    likely because a prior call leaked a permit by hanging forever."""


@contextmanager
def _yf_slot():
    """Bounded-wait semaphore acquire. Raises _YfSemaphoreBusy instead of
    blocking forever if every permit is held (possibly leaked by a hung call)."""
    if not _YF_SEMAPHORE.acquire(timeout=_YF_SEMAPHORE_TIMEOUT_S):
        raise _YfSemaphoreBusy(
            f"could not acquire yfinance semaphore within {_YF_SEMAPHORE_TIMEOUT_S}s "
            "— all permits busy or leaked by a hung call"
        )
    try:
        yield
    finally:
        _YF_SEMAPHORE.release()

# PCR threshold, pooled scalar — set to 0.85 on a 17-day APEX universe sample (mean 0.827).
# Generic options-literature prior (0.7) passes Utilities/Financials names that are
# excluded from APEX on fundamentals and blocks Technology/Industrials names that are
# the primary targets.
#
# DECIDED 2026-09-17 (vault: raw/notes/2026-09/2026-09-17-apex-lock4-pcr-design-rate-and-regime-bucket-decision.md):
# design rate stays 25%, restated as PER-TICKER — a pooled scalar is a ticker fixed effect
# (ticker median PCR spans 0.07–2.97; 21 of 105 tickers can essentially never pass 0.85).
# Measured at the gate (live_gate_history since 2026-05-21, n=1,149): 0.85 delivers a PCR
# pass rate of 24.8%, own-P25 would deliver ~13.8%; the options group (PCR ∪ unusual calls)
# moves 32.2% → 31.3% because UC absorbs the difference.
# BUILT 2026-09-17: backend/gate/pcr_baseline.py (partial-pooled per-ticker P25, K=3), selected
# per config by l5_positioning_leading_mode — demo ran "per_ticker_p25" 2026-09-17 to 2026-12-22, live always
# "pooled_scalar"; both pooled since (R218: neither rule read better). CHECK 80 holds demo's read; Promote
# carries the key. This constant is the pooled_scalar mode and the fallback when the
# baseline table is empty — the fallback is a counted row in CHECK 80, not a silent one.
PCR_THRESHOLD = 0.85
PCR_MODES     = ("pooled_scalar", "per_ticker_p25")


def _build_sector_etf() -> dict[str, str]:
    try:
        from backend.ticker_config import get_sectors
        return {s: cfg["etf"] for s, cfg in get_sectors().items()}   # which fund is whose; what is open is not asked here (R220 b)
    except Exception:
        logger.warning("l5_positioning: ticker_config load failed — using hardcoded fallback ETF map")
        return {
            "Technology":      "XLK",
            "Energy":          "XLE",
            "ConsumerDisc":    "XLY",
            "ConsumerStaples": "XLP",
            "Healthcare":      "XLV",
            "Financials":      "XLF",
            "Industrials":     "XLI",
            "Materials":       "XLB",
            "Utilities":       "XLU",
            "RealEstate":      "XLRE",
            "Communication":   "XLC",
            "Semiconductors":  "SOXX",
            "Defense":         "ITA",
            "Homebuilders":    "ITB",
            "Transportation":  "IYT",
        }


SECTOR_ETF = _build_sector_etf()

# Sub-check weights for score computation
WEIGHTS = {
    "relative_strength":   0.25,
    "put_call_ratio":      0.25,
    "unusual_calls":       0.25,
    "volume_accumulation": 0.25,
}

# Up/down volume ratio threshold. Re-dated 2026-11-14 when CHECK 79's gate had passed (11-13): S24's L0 card read
# unanswered (vault raw/notes/2026-11/2026-11-12-apex-s24-va-l0-card.md, item 9: an IC of 0.03 at h1 excluded, h5-h25
# and the RS-fail split under-powered); the L3 price-group read that could measure it was not run (R069 c, 2026-11-14), so 1.2
# stays chosen; revisit after 2 months.
# The live L5 rows since September sit above it (median 1.58, 75.7 % above 1.2; QUESTIONS M11), so +-0.1 moves 3 to 7
# of 169 ticker-days. History: 1.2 was read off a 90-day sample of 65 universe tickers in May 2026 (median 0.88,
# P75 1.35), which described the universe, not the rows the threshold acts on.
VOL_ACCUM_THRESHOLD = 1.2
VOL_ACCUM_WINDOW    = 20  # trading days


def evaluate(ticker: str, sector: str, pcr_mode: str = "pooled_scalar", price_on: bool = True) -> LockResult:
    """
    Evaluate leading signals for a ticker.

    Gate logic — group constraint (not flat threshold):
      PRICE group  (relative_strength, volume_accumulation):
          any data error  → price group FAIL (yfinance errors are correlated;
                            a partial error state taints the group)
          no errors, ≥1 pass → price group PASS
      OPTIONS group (put_call_ratio, unusual_calls):
          ≥1 pass → options group PASS
          (options errors surface at the shared fetch level: a failed fetch marks both checks
           `error`, so a fail it decides is L5 `unavailable`, data["unavailable"])
      LD passes only when BOTH groups pass.
      A book whose l5_positioning_leading_price is off (S29, demo only) passes on the options group alone. Its two price checks
      run and are stored all the same, marked `recorded_only`, so a later read has what they said.

    Args:
        ticker:   Stock ticker symbol
        sector:   Apex sector name
        price_on: whether the price group judges

    Returns:
        LockResult with lock_id=5
    """
    # Run the three independent I/O fetches in parallel.
    # put_call_ratio and unusual_calls are pure computation on options_chains — no I/O.
    # _YF_SEMAPHORE (module-level) caps total concurrent yfinance requests across all
    # outer gate-runner threads; inner pool size of 3 matches the fetch count.
    #
    # Deliberately NOT a `with ThreadPoolExecutor(...) as inner_pool:` block —
    # its __exit__ calls shutdown(wait=True) unconditionally, which would block
    # here forever on a genuinely hung future even with .result(timeout=...)
    # below. shutdown(wait=False) lets this function return; the hung thread
    # itself still leaks (Python has no way to kill a running thread), but it
    # no longer takes the whole gate cycle down with it.
    inner_pool  = ThreadPoolExecutor(max_workers=3)
    fut_options = inner_pool.submit(_fetch_options, ticker)
    fut_rs      = inner_pool.submit(_check_relative_strength, ticker, sector)
    fut_va      = inner_pool.submit(_check_volume_accumulation, ticker)

    oi_chains: list[tuple] = []
    vol_chains: list[tuple] = []
    opt_meta: dict = {}
    oi_err: str | None = None
    vol_err: str | None = None
    try:
        oi_chains, vol_chains, opt_meta = fut_options.result(timeout=_OPTIONS_TIMEOUT_S)
        oi_err, vol_err = opt_meta.get("oi_error"), opt_meta.get("volume_error")
    except FutureTimeoutError:
        logger.error(f"L5 POSITIONING [{ticker}] options fetch: timed out after {_OPTIONS_TIMEOUT_S}s — abandoning")
        oi_err = vol_err = "timed out"
    except Exception as e:
        logger.warning(f"L5 POSITIONING [{ticker}] options fetch: {e}")
        oi_err = vol_err = _fetch_error_text(e)

    try:
        rs_result = fut_rs.result(timeout=_YF_CALL_TIMEOUT_S)
    except FutureTimeoutError:
        logger.error(f"L5 POSITIONING [{ticker}] relative_strength: timed out after {_YF_CALL_TIMEOUT_S}s — abandoning")
        rs_result = {"pass": False, "error": True, "reason": f"timed out after {_YF_CALL_TIMEOUT_S}s"}
    except Exception as e:
        logger.warning(f"L5 POSITIONING [{ticker}] relative_strength: {e}")
        rs_result = {"pass": False, "error": True, "reason": f"error: {e}"}

    try:
        va_result = fut_va.result(timeout=_YF_CALL_TIMEOUT_S)
    except FutureTimeoutError:
        logger.error(f"L5 POSITIONING [{ticker}] volume_accumulation: timed out after {_YF_CALL_TIMEOUT_S}s — abandoning")
        va_result = {"pass": False, "error": True, "reason": f"timed out after {_YF_CALL_TIMEOUT_S}s"}
    except Exception as e:
        logger.warning(f"L5 POSITIONING [{ticker}] volume_accumulation: {e}")
        va_result = {"pass": False, "error": True, "reason": f"error: {e}"}

    inner_pool.shutdown(wait=False)

    if not price_on:
        rs_result, va_result = ({**r, "recorded_only": True} for r in (rs_result, va_result))
    checks = {
        "relative_strength":   rs_result,
        "put_call_ratio":      {**_told(ticker, "put_call_ratio", lambda: _check_put_call_ratio(oi_chains, oi_err, ticker=ticker, mode=pcr_mode)),
                                **_source_fields(opt_meta, "oi")},
        "unusual_calls":       {**_told(ticker, "unusual_calls", lambda: _check_unusual_call_volume(vol_chains, vol_err, session=datetime.now(_NY).date())),
                                **_source_fields(opt_meta, "volume")},
        "volume_accumulation": va_result,
    }

    # Group evaluation
    price_checks   = [checks["relative_strength"], checks["volume_accumulation"]]
    options_checks = [checks["put_call_ratio"],     checks["unusual_calls"]]

    price_errors      = sum(1 for c in price_checks   if c and c.get("error"))
    options_errors    = sum(1 for c in options_checks if c and c.get("error"))
    price_passes      = sum(1 for c in price_checks   if c and c.get("pass"))
    options_passes    = sum(1 for c in options_checks if c and c.get("pass"))

    price_group_pass   = price_errors == 0 and price_passes >= 1
    options_group_pass = options_passes >= 1
    price_holds        = price_group_pass or not price_on          # what the price has to say about the verdict
    passed             = price_holds and options_group_pass

    pass_count    = sum(1 for v in checks.values() if v and v.get("pass"))
    failed_checks = [k for k, v in checks.items() if not (v and v.get("pass"))]
    score         = round(sum(WEIGHTS[k] for k, v in checks.items() if v and v.get("pass")), 4)

    data = {
        "checks":              checks,
        "pass_count":          pass_count,
        "failed_checks":       failed_checks,
        "price_group_pass":    price_group_pass,
        "options_group_pass":  options_group_pass,
        "price_errors":        price_errors,
        "options_errors":      options_errors,
        # A data error decided the failing group: the rule is `unavailable`, not `leading` (lock_codes.RULES).
        # The price group fails on any error; the options group decides only when the price group passed.
        "unavailable":         (not passed) and ((not price_holds and price_errors > 0)
                                                 or (price_holds and options_errors > 0)),
        # Kept for DB compat (l5_positioning_checks serialised as JSON)
        "sub_checks":          checks,
    }

    if not passed:
        if not price_holds and price_errors > 0:
            reason = (
                f"price group failed ({price_errors} error(s)) — "
                f"RS: {checks['relative_strength']['reason'][:60]}, "
                f"VA: {checks['volume_accumulation']['reason'][:60]}"
            )
        elif not price_holds:
            reason = "price group failed — neither RS nor VA passed"
        elif options_errors > 0:
            reason = f"options group failed ({options_errors} error(s)) — {checks['put_call_ratio']['reason'][:60]}"
        else:
            reason = "options group failed — neither PCR nor unusual calls passed"
        logger.debug(f"L5 POSITIONING [{ticker}] FAIL — {reason}")
        return LockResult.fail(lock_id=LOCK_ID, reason=reason, data=data)

    passed_names = [k for k, v in checks.items() if v and v.get("pass")]
    reason = (
        f"{'price+options groups' if price_on else 'options group'} passed — "
        f"{', '.join(passed_names)}"
    )
    logger.debug(f"L5 POSITIONING [{ticker}] PASS — {reason}")
    return LockResult.pass_(lock_id=LOCK_ID, score=score, reason=reason, data=data)


# ── Sub-checks ────────────────────────────────────────────────────────────────

def _told(ticker: str, name: str, check: Callable[[], dict]) -> dict:
    """An options check's answer. A chain it cannot read (a column gone, a value that is no number) is a data error with its cause, so the
    lock says `unavailable` and the other check still judges; until 2026-12-25 it raised out of the lock and the row read UNKNOWN."""
    try:
        return check()
    except Exception as e:
        logger.warning(f"L5 POSITIONING [{ticker}] {name}: options data not readable — {type(e).__name__}: {e}")
        return {"pass": False, "error": True, "reason": f"options data not readable ({type(e).__name__}: {str(e)[:60]})"}


class MissingChainError(Exception):
    """A listed expiry's chain did not arrive on any attempt: the rest is half the input (2026-10-31)."""


# The source the put/call check reads open interest from, in both books. "alpaca" since 2026-12-28 (R237 a, Niclas
# 2026-12-24: "237: a men spara Clearinghuset som potentiell reserv om behov uppstår"): Alpaca's contracts, and yfinance
# when that call fails or lists none. Why: yfinance's count stood still from about 2026-12-02, and against the clearing
# house's own on 13 names it was 8.8 % off where Alpaca was 3.0 % (vault, R126's note). "yfinance" is the way back: it
# decides then, with Alpaca's beside it (R126 c, 2026-11-21, twenty sessions). The nightly collector stores both whichever
# decides, and the per-ticker baseline reads the table of the one that does. A third source, the clearing house's page a
# name (scripts/pcr_source_comparison.py), is built in here when both fail on a tenth of a session's rows (CHECK 101) or
# Alpaca stops giving open interest. Volume (unusual_calls) is Alpaca's from 2026-11-23.
PCR_OI_SOURCE = "alpaca"

# Alpaca first (contracts, then the chain snapshot) and, when a field falls back, yfinance's fetch with its own
# retries: the whole fetch keeps the yfinance call's 15 s ceiling plus room for the two Alpaca requests.
_OPTIONS_TIMEOUT_S = _YF_CALL_TIMEOUT_S + 10


def _fetch_error_text(e: Exception) -> str:
    msg = str(e)
    if isinstance(e, MissingChainError):
        return msg[:80]
    if "curl" in msg.lower() or "tls" in msg.lower():
        return "curl TLS error"
    if "429" in msg or "rate" in msg.lower():
        return "Yahoo 429 rate limit"
    return f"fetch error: {msg[:60]}"


def _source_fields(meta: dict, field: str) -> dict:
    """What a check's row records about its input (2026-11-21): the source, the OI date for the OI check, Alpaca's
    open interest beside a yfinance decision (R126: `alpaca_shadow`), and the Alpaca error when the field read
    yfinance, so the fallback rate is readable from the rows."""
    out = {"source": meta.get(f"{field}_source")} if meta.get(f"{field}_source") else {}
    if field == "oi" and meta.get("oi_date"):
        out["oi_date"] = meta["oi_date"]
    if field == "oi" and meta.get("alpaca_shadow"):
        out["alpaca_shadow"] = meta["alpaca_shadow"]
    if meta.get(f"{field}_source") == "yfinance" and meta.get("alpaca_error"):
        out["alpaca_error"] = meta["alpaca_error"]
    return out


def _alpaca_shadow(oi_chains: list[tuple], oi_date: str | None) -> dict:
    """Alpaca's put/call open interest over the same two nearest expiries, recorded beside a yfinance decision."""
    c = p = 0
    for calls, puts, *_ in oi_chains:
        c += int(calls["openInterest"].fillna(0).sum())
        p += int(puts["openInterest"].fillna(0).sum())
    return {"pc_ratio": round(p / c, 4) if c else None, "call_oi": c, "put_oi": p, "oi_date": oi_date,
            "expiries": [e for *_, e in oi_chains]}


def _fetch_options(ticker: str, today: date | None = None) -> tuple[list[tuple], list[tuple], dict]:
    """
    The two options inputs, each from its own source (2026-11-21, the 11-21 order's item 1; vault INDEX "APEX
    options source", Niclas 2026-11-04: Alpaca primary, yfinance fallback per field).

    Returns (oi_chains, volume_chains, meta). put_call_ratio reads open interest from oi_chains and unusual_calls
    reads volume from volume_chains, both as [(calls, puts, expiry), ...] for the two nearest expiries.
      open interest  with PCR_OI_SOURCE "alpaca" (R237 a, from 2026-12-28): Alpaca's contracts endpoint, yfinance
                     when that call fails or lists no contract. With "yfinance" (R126's comparison, the way back):
                     yfinance's chains, a yfinance failure is a data error, and Alpaca's contracts are recorded
                     beside the decision (meta alpaca_shadow).
      volume         Alpaca's chain snapshot (dailyBar, its date as lastTradeDate); yfinance when the snapshot
                     fails or open interest already fell back (the expiries then come from yfinance).
    meta: oi_source, volume_source ("alpaca" | "yfinance"), oi_date (Alpaca's open_interest_date, one session
    behind by measurement), alpaca_error, and oi_error / volume_error when a field has no source at all
    (a data error: L5 `unavailable`, as before).
    """
    from backend.data import options_alpaca as oa
    today = today or datetime.now(_NY).date()
    meta: dict = {}
    rows, expiries, snaps = None, [], None
    try:
        rows = oa.contracts(ticker, today)
        expiries = oa.nearest_expiries(rows)
        if not expiries:
            meta["alpaca_error"] = "no contract within the horizon"
    except Exception as e:
        meta["alpaca_error"] = f"contracts: {str(e)[:80]}"
    if expiries:
        try:
            snaps = oa.snapshots(ticker, expiries)
        except Exception as e:
            meta["alpaca_error"] = f"snapshot: {str(e)[:80]}"

    yf_cache: dict = {}

    def _yf() -> list[tuple]:
        if "chains" not in yf_cache:
            try:
                yf_cache["chains"] = _fetch_options_chains(ticker)
            except Exception as e:
                logger.warning(f"L5 POSITIONING [{ticker}] yfinance fallback fetch: {e}")
                yf_cache["chains"], yf_cache["error"] = [], _fetch_error_text(e)
        return yf_cache["chains"]

    alpaca_oi = [(*oa.frames(rows, snaps, exp), exp) for exp in expiries] if expiries else None
    if alpaca_oi is not None and PCR_OI_SOURCE == "yfinance":
        meta["alpaca_shadow"] = _alpaca_shadow(alpaca_oi, oa.oi_date(rows, expiries))
        oi_chains = _yf()
        meta["oi_source"] = "yfinance"
        if yf_cache.get("error"):
            meta["oi_error"] = yf_cache["error"]
    elif alpaca_oi is not None:
        oi_chains = alpaca_oi
        meta.update(oi_source="alpaca", oi_date=oa.oi_date(rows, expiries))
    else:
        oi_chains = _yf()
        meta["oi_source"] = "yfinance"
        if yf_cache.get("error"):
            meta["oi_error"] = yf_cache["error"]
    if alpaca_oi is not None and snaps is not None:
        vol_chains = alpaca_oi
        meta["volume_source"] = "alpaca"
    else:
        vol_chains = _yf()
        meta["volume_source"] = "yfinance"
        if yf_cache.get("error"):
            meta["volume_error"] = yf_cache["error"]
    if meta.get("alpaca_error"):
        logger.warning(f"L5 POSITIONING [{ticker}] Alpaca options: {meta['alpaca_error']} — "
                       f"OI from {meta['oi_source']}, volume from {meta['volume_source']}")
    return oi_chains, vol_chains, meta


def _fetch_options_chains(ticker: str) -> list[tuple]:
    """
    Fetch near-term options chains once per ticker per L5 POSITIONING evaluation.
    Returns [(calls_df, puts_df, expiry), ...] for the first 2 expiries.
    Both put_call_ratio and unusual_calls consume this shared list.

    Retries once on curl TLS errors and on silently-empty t.options — both are
    intermittent under concurrent load via the shared curl_cffi BoringSSL singleton.

    A listed expiry whose chain is missing (None calls/puts, or a fetch exception) retries the whole
    fetch, and raises MissingChainError when the last attempt is still short, so the options group
    decides L5 `unavailable` instead of evaluating on half its input. Found 2026-10-29: the nearest
    expiry's chain came back None in EOG 9 of 12 and TMO 6 of 12 cycles, skipped without a log, and
    both options checks ran on the second expiry alone (vault phase 2 scope note, fifteenth round).
    """
    _RETRY_DELAYS = [1.5, 3.0]  # seconds before attempt 2, 3
    last_exc: Exception | None = None
    for attempt in range(3):
        if attempt > 0:
            time.sleep(_RETRY_DELAYS[attempt - 1])
        try:
            with _yf_slot():
                t        = yf.Ticker(ticker)
                expiries = t.options
                if not expiries:
                    if attempt < 2:
                        logger.warning(f"L5 POSITIONING [{ticker}] options empty on attempt {attempt + 1}, retrying")
                        continue
                    return []
                chains = []
                for exp in expiries[:2]:
                    try:
                        chain = t.option_chain(exp)
                    except Exception as e:
                        raise MissingChainError(f"missing chain {exp}: {str(e)[:60]}") from e
                    # Under concurrent session reuse, .calls/.puts can be None
                    # instead of an empty DataFrame.
                    if chain.calls is None or chain.puts is None:
                        raise MissingChainError(f"missing chain {exp}")
                    chains.append((chain.calls, chain.puts, exp))
                return chains
        except Exception as e:
            last_exc = e
            if attempt < 2:
                logger.warning(f"L5 POSITIONING [{ticker}] options attempt {attempt + 1} failed ({e}), retrying")
    logger.warning(f"L5 POSITIONING [{ticker}] options fetch failed after 3 attempts: {last_exc}")
    raise last_exc  # type: ignore[misc]


def _check_relative_strength(ticker: str, sector: str) -> dict:
    """Ticker 5-day return exceeds its sector ETF return."""
    etf = SECTOR_ETF.get(sector)
    if not etf:
        return {"pass": False, "reason": f"no ETF mapped for sector '{sector}'"}

    data = None
    for attempt in range(2):
        if attempt > 0:
            time.sleep(1.5)
        try:
            with _yf_slot():
                raw = yahoo_bars.download([ticker, etf], period="8d", bound_s=_BARS_BOUND_S)
        except yf.exceptions.YFRateLimitError:
            return {"pass": False, "error": True, "reason": "Yahoo 429 rate limit"}
        except Exception as e:
            return {"pass": False, "error": True, "reason": f"download error: {e}"}

        try:
            data = raw["Close"]
        except KeyError:
            return {"pass": False, "error": True, "reason": f"no Close column — got {list(raw.columns[:4])}"}

        if data.empty:
            return {"pass": False, "error": True, "reason": "empty download (429 or delisted)"}
        missing = [t for t in [ticker, etf] if t not in data.columns]
        if not missing:
            break
        if attempt == 0:
            logger.warning(f"L5 POSITIONING [{ticker}] RS partial download {missing}, retrying")
            continue
        return {"pass": False, "error": True, "reason": f"missing from download: {missing}"}

    try:
        data = data[[ticker, etf]].dropna()
    except (KeyError, ValueError) as e:
        return {"pass": False, "error": True, "reason": f"column select failed: {e}"}
    if len(data) < 5:
        return {"pass": False, "error": True, "reason": "insufficient price history for 5d RS"}

    ticker_ret = float(data[ticker].iloc[-1] / data[ticker].iloc[0]) - 1
    etf_ret    = float(data[etf].iloc[-1]    / data[etf].iloc[0])    - 1
    passed     = ticker_ret > etf_ret

    return {
        "pass":          passed,
        "ticker_return": round(ticker_ret * 100, 2),
        "etf_return":    round(etf_ret    * 100, 2),
        "etf":           etf,
        "reason":        f"{ticker} {ticker_ret*100:+.1f}% vs {etf} {etf_ret*100:+.1f}% (5d)",
    }


def _check_put_call_ratio(chains: list[tuple], fetch_err: str | None = None,
                          ticker: str | None = None, mode: str = "pooled_scalar") -> dict:
    """
    Near-term put/call open-interest ratio below threshold (calls dominant).

    mode "pooled_scalar":  pc < PCR_THRESHOLD (0.85) for every ticker.
    mode "per_ticker_p25": pc < the ticker's partial-pooled P25 (pcr_baseline.py) —
                           "more call-skewed than usual for this name". Falls back
                           to the pooled scalar when no baseline exists, and says so
                           in threshold_mode so the fallback rate is observable.
    """
    if not chains:
        if fetch_err:   # a fetch error is a data error (L5 `unavailable`); no listed expiries is not
            return {"pass": False, "error": True, "reason": f"no options data ({fetch_err})"}
        return {"pass": False, "reason": "no options data (no listed expiries)"}

    call_oi = put_oi = 0
    by_expiry: dict[str, list[int]] = {}   # stored so each decision can be re-derived from its row
    for calls, puts, *exp in chains:
        c, p = int(calls["openInterest"].fillna(0).sum()), int(puts["openInterest"].fillna(0).sum())
        call_oi += c
        put_oi  += p
        if exp:
            by_expiry[exp[0]] = [c, p]

    if call_oi + put_oi == 0:
        return {"pass": False, "reason": "zero open interest"}

    pc = put_oi / call_oi if call_oi > 0 else 99.0

    threshold, threshold_mode, extra = PCR_THRESHOLD, "pooled_scalar", {}
    if mode == "per_ticker_p25":
        base = pcr_threshold_for(ticker) if ticker else None
        if base is None:
            threshold_mode = "pooled_scalar_fallback"
            logger.warning(f"L5 POSITIONING [{ticker}] PCR baseline unavailable — pooled scalar {PCR_THRESHOLD} used")
        else:
            threshold      = base["threshold"]
            threshold_mode = "per_ticker_p25"
            extra = {"own_p25": base["own_p25"], "pooled_p25": base["pooled_p25"],
                     "n_obs": base["n_obs"], "shrink_w": base["shrink_w"]}
    elif mode != "pooled_scalar":
        logger.warning(f"L5 POSITIONING [{ticker}] unknown pcr_mode {mode!r} — pooled scalar used")
        threshold_mode = "pooled_scalar_fallback"

    passed = pc < threshold

    return {
        "pass":           passed,
        "pc_ratio":       round(pc, 2),
        "call_oi":        call_oi,
        "put_oi":         put_oi,
        "threshold":      round(threshold, 4),
        "threshold_mode": threshold_mode,
        **({"oi_by_expiry": by_expiry} if by_expiry else {}),
        **extra,
        "reason":         f"P/C {pc:.2f} vs threshold {threshold:.2f} [{threshold_mode}] "
                          f"({'bullish' if passed else 'neutral/bearish'})",
    }


_NY = ZoneInfo("America/New_York")


def _today_volume(df: pd.DataFrame, session: date) -> tuple[int, int, int] | None:
    """(today's volume, all-days volume, contracts traded today) for one side of a chain; None when the
    chain has no lastTradeDate, so today's volume cannot be told from an earlier day's."""
    if df.empty:
        return 0, 0, 0
    if "lastTradeDate" not in df.columns:
        return None
    vol = df["volume"].fillna(0)
    traded = pd.to_datetime(df["lastTradeDate"], utc=True, errors="coerce").dt.tz_convert(_NY).dt.date
    today = (traded == session).to_numpy()
    return int(vol[today].sum()), int(vol.sum()), int(today.sum())


def _check_unusual_call_volume(chains: list[tuple], fetch_err: str | None = None,
                               session: date | None = None) -> dict:
    """Call volume >= 2x put volume across near-term expiries, counting only contracts traded in the
    evaluating session (New York date; 2026-11-14, scope raw/notes/2026-11/2026-11-02-apex-saturday-scopes-11-07.md § 1).
    yfinance's `volume` is each contract's last traded day's: summed without lastTradeDate, a contract
    last traded days ago counted as today's (11-02 probe: 20 of 102 unusual_calls and 9 options-group
    decisions flip). The row keeps the all-days sums beside today's, so the change stays observable."""
    if not chains:
        if fetch_err:   # a fetch error is a data error (L5 `unavailable`); no listed expiries is not
            return {"pass": False, "error": True, "reason": f"no options data ({fetch_err})"}
        return {"pass": False, "reason": "no options data (no listed expiries)"}

    session = session or datetime.now(_NY).date()
    call_vol = put_vol = call_all = put_all = n_today = 0
    for calls, puts, *_ in chains:
        c, p = _today_volume(calls, session), _today_volume(puts, session)
        if c is None or p is None:
            return {"pass": False, "error": True,
                    "reason": "options chain has no lastTradeDate: today's volume cannot be told from earlier days'"}
        call_vol += c[0]
        call_all += c[1]
        put_vol += p[0]
        put_all += p[1]
        n_today += c[2] + p[2]
    days = {"call_vol_all_days": call_all, "put_vol_all_days": put_all, "n_contracts_today": n_today}

    if call_vol + put_vol == 0:
        return {"pass": False, "reason": "no volume today", "call_vol": 0, "put_vol": 0, **days}

    # R208 a (Niclas 2026-12-20): with no put volume the ratio is undefined, not infinite. It used to read
    # inf and pass on any call volume (DLR 11-17: 1 call, 0 puts, decided a live entry, SL). A fail with no
    # compared value, which CHECK 36 counts as a shortfall; no volume floor (R122's read, 2026-12-19).
    if put_vol == 0:
        return {"pass": False, "cv_ratio": None, "call_vol": call_vol, "put_vol": 0, **days,
                "reason": f"no put volume today: call/put ratio undefined ({call_vol} calls)"}

    ratio  = call_vol / put_vol
    passed = ratio >= 2.0

    return {
        "pass":     passed,
        "cv_ratio": round(ratio, 2),
        "call_vol": call_vol,
        "put_vol":  put_vol,
        **days,
        "reason":   f"call/put vol {ratio:.1f}x today ({'unusual' if passed else 'normal'})",
    }


def _check_volume_accumulation(ticker: str) -> dict:
    """Up/down volume ratio over 20 days > 1.2 (accumulation dominates distribution)."""
    # Need ~30 calendar days to guarantee 20 trading days after weekends/holidays
    close = vol = None
    for attempt in range(2):
        if attempt > 0:
            time.sleep(1.5)
        try:
            with _yf_slot():
                raw = yahoo_bars.download(ticker, period="30d", bound_s=_BARS_BOUND_S)
        except yf.exceptions.YFRateLimitError:
            return {"pass": False, "error": True, "reason": "Yahoo 429 rate limit"}
        except Exception as e:
            return {"pass": False, "error": True, "reason": f"download error: {e}"}

        if raw.empty:
            return {"pass": False, "error": True, "reason": "empty download (429 or delisted)"}

        # Normalize MultiIndex columns to flat — concurrent downloads can contaminate
        # a single-ticker session with a different ticker label at the ticker level.
        # Identify which level holds OHLCV field names and keep that level; the ticker
        # label in the other level is irrelevant for a single-ticker download.
        if isinstance(raw.columns, __import__("pandas").MultiIndex):
            _fields = {"Open", "High", "Low", "Close", "Volume", "Adj Close"}
            _lvl0 = set(raw.columns.get_level_values(0))
            lvl = 0 if _lvl0 & _fields else 1
            raw.columns = raw.columns.get_level_values(lvl)
            if not ({"Close", "Volume"} <= set(raw.columns)):
                got = [str(c) for c in raw.columns[:4]]
                if attempt == 0:
                    logger.warning(f"L5 POSITIONING [{ticker}] VA unexpected columns {got}, retrying")
                    continue
                return {"pass": False, "error": True, "reason": f"unexpected column format: {got}"}

        try:
            close = raw["Close"]
            vol   = raw["Volume"]
            # Concurrent contamination can produce duplicate column labels so
            # raw["Close"] returns a DataFrame instead of a Series. Take first column.
            if isinstance(close, pd.DataFrame):
                close = close.iloc[:, 0]
            if isinstance(vol, pd.DataFrame):
                vol = vol.iloc[:, 0]
            break
        except KeyError:
            got = [str(c) for c in raw.columns[:4]]
            if attempt == 0:
                logger.warning(f"L5 POSITIONING [{ticker}] VA unexpected columns {got}, retrying")
                continue
            return {"pass": False, "error": True, "reason": f"unexpected column format: {got}"}
    from backend.data.daily_bars import whole
    idx   = close.index.intersection(vol.index)
    both  = whole(pd.DataFrame({"Close": close[idx], "Volume": vol[idx]}), ticker).bars
    close = both["Close"].dropna()
    vol   = both["Volume"].dropna()

    if len(close) < VOL_ACCUM_WINDOW:
        return {"pass": False, "reason": f"only {len(close)} trading days available (need {VOL_ACCUM_WINDOW})"}

    close = close.tail(VOL_ACCUM_WINDOW)
    vol   = vol.tail(VOL_ACCUM_WINDOW)
    ret   = close.diff()

    up_vol   = float(vol[ret > 0].sum())
    down_vol = float(vol[ret < 0].sum())

    if down_vol == 0:
        ratio = float("inf")
    else:
        ratio = up_vol / down_vol

    passed = ratio > VOL_ACCUM_THRESHOLD

    return {
        "pass":      passed,
        "ratio":     round(ratio, 3),
        "up_vol":    int(up_vol),
        "down_vol":  int(down_vol),
        "window":    VOL_ACCUM_WINDOW,
        "threshold": VOL_ACCUM_THRESHOLD,
        "reason":    f"up/down vol ratio {ratio:.2f} over {VOL_ACCUM_WINDOW}d ({'accumulation' if passed else 'distribution/neutral'})",
    }
