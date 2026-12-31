"""
Quantitative sentiment signal fetcher for L4 SENTIMENT.

Collects analyst consensus, short interest and recent analyst actions from
yfinance. All fields fail gracefully — never raises. What is written about the
name comes from fetcher_rss: yfinance's own headlines never came (its page
answers "currently down": 0 of 486 questions 2026-10-07 to 12-16).

Yahoo refuses some of the calls (HTTP 401, "Invalid Crumb") and answers the next one: 19 of the 93 questions of 2026-12-28 went
to Grok without analysts and short interest, ten of them without a word in the log, since yfinance hands back the half it got.
So a call is asked again, and where Yahoo stays silent the name's last whole answer of the same run stands in.
"""
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import yfinance as yf
from loguru import logger

_TRIES  = 3
_WAIT_S = 1.0
_HALF   = ("numberOfAnalystOpinions", "shortPercentOfFloat", "sector")     # of the half of `info` that Yahoo refuses: one of them, and it came
_last_whole: dict[tuple[str, str], Any] = {}      # the server starts anew each session, so nothing here is older than the day


def _ask(ticker: str, field: str, whole: Callable[[Any], bool]) -> Any:
    """yfinance's `field` for the name, asked until it is whole; else the last whole one of the day, else what came (None if nothing)."""
    got, cause = None, ""
    for n in range(_TRIES):
        if n:
            time.sleep(_WAIT_S)
        try:
            got = getattr(yf.Ticker(ticker), field)
            if whole(got):
                _last_whole[ticker, field] = got
                if n:                                     # else a day without refusals and a mend that works look the same
                    logger.info(f"fetcher_sentiment [{ticker}]: {field} whole at try {n + 1} — {cause}")
                return got
            cause = "a part of the answer is missing"
        except Exception as e:
            cause = f"{type(e).__name__}: {e}"
    kept = _last_whole.get((ticker, field))
    logger.warning(f"fetcher_sentiment [{ticker}]: {field} not whole after {_TRIES} tries — {cause}; {'the last whole one of the day is used' if kept is not None else 'none to use instead'}")
    return got if kept is None else kept


def _half_came(info: dict | None) -> bool:
    """Whether the half of `info` that Yahoo refuses came: any one of its figures says so, since a company may lack the others."""
    return any(k in (info or {}) for k in _HALF)


def _analyst_label(mean: float) -> str:
    if mean <= 1.5:
        return "Strong Buy"
    if mean <= 2.5:
        return "Buy"
    if mean <= 3.5:
        return "Hold"
    if mean <= 4.5:
        return "Underperform"
    return "Sell"


def fetch_market_signals(ticker: str) -> dict:
    """
    Fetch quantitative sentiment signals for a ticker from yfinance.

    Returns a dict with:
      company_name           str — display name (e.g. "Apple Inc.")
      short_pct_float        float | None — e.g. 0.085 = 8.5% of float short
      short_ratio            float | None — days to cover at average volume
      analyst_mean           float | None — 1.0=Strong Buy … 5.0=Sell
      analyst_label          str  | None — human label for analyst_mean
      analyst_count          int  | None — number of analyst opinions; 0 for a company nobody follows, None when Yahoo refused the half that says it
      price_target_mean      float | None — consensus price target
      current_price          float | None — last price
      upside_pct             float | None — (target/current - 1) * 100
      recent_analyst_actions list[dict]   — grade changes last 14 days
    """
    result: dict = {
        "company_name":           ticker,
        "short_pct_float":        None,
        "short_ratio":            None,
        "analyst_mean":           None,
        "analyst_label":          None,
        "analyst_count":          None,
        "price_target_mean":      None,
        "current_price":          None,
        "upside_pct":             None,
        "recent_analyst_actions": [],
    }

    try:
        # A company may have no analysts (ERIE, L) or no short interest (VYLR): that is an answer. Until 2026-12-31 a missing count of analysts was
        # read as a refused call, on our own names, which all have one; the index's do not.
        info = _ask(ticker, "info", _half_came) or {}

        result["company_name"]      = info.get("longName", ticker)
        result["short_pct_float"]   = info.get("shortPercentOfFloat")
        result["short_ratio"]       = info.get("shortRatio")
        result["price_target_mean"] = info.get("targetMeanPrice")
        result["current_price"]     = info.get("currentPrice")

        mean = info.get("recommendationMean")
        if mean is not None:
            result["analyst_mean"]  = mean
            result["analyst_label"] = _analyst_label(mean)
        result["analyst_count"] = int(info.get("numberOfAnalystOpinions") or 0) if _half_came(info) else None

        if result["price_target_mean"] and result["current_price"]:
            result["upside_pct"] = round(
                (result["price_target_mean"] / result["current_price"] - 1) * 100, 1
            )

    except (TypeError, ValueError, AttributeError) as e:          # a figure in a form not seen before; the call itself is guarded in _ask
        logger.warning(f"fetcher_sentiment [{ticker}]: info error — {e}")

    try:
        # The whole history of grades is given, so an empty one is a refused call, but for a company without analysts.
        upgrades = _ask(ticker, "upgrades_downgrades", lambda u: u is not None and (result["analyst_count"] == 0 or not u.empty))
        if upgrades is not None and not upgrades.empty:
            cutoff  = datetime.now() - timedelta(days=14)
            recent  = upgrades[upgrades.index >= cutoff]
            actions = []
            for idx, row in recent.iterrows():
                target = row.get("currentPriceTarget")
                actions.append({
                    "date":   idx.strftime("%Y-%m-%d"),
                    "firm":   str(row.get("Firm", "")),
                    "from":   str(row.get("FromGrade", "")),
                    "to":     str(row.get("ToGrade", "")),
                    "action": str(row.get("Action", "")),
                    "target": float(target) if target and target == target else None,
                })
            result["recent_analyst_actions"] = actions

    except Exception as e:
        logger.warning(f"fetcher_sentiment [{ticker}]: upgrades error — {e}")

    return result
