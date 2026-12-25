"""
gate/l4_sentiment.py — L4 SENTIMENT

Grok synthesizes quantitative signals (analyst consensus, short interest,
recent analyst actions, news) fetched from yfinance and the day's pre-fetched
RSS text. It searches nothing.

Fail-closed: if Grok is unreachable after retries, the lock fails.
Cache TTL: GROK_CACHE_TTL minutes per ticker (config.py).
Circuit breaker: after 3 consecutive API failures the circuit opens for
  25 minutes, causing all subsequent calls to fail-fast without hitting the
  network. Resets automatically once the cooldown expires.

Public API:
    from gate.l4_sentiment import evaluate
    result = evaluate(ticker, sentiment_min=cfg["l4_sentiment_grok_min"])
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

from backend.config import GROK_CACHE_TTL, XAI_API_KEY
from backend.data.fetcher_sentiment import fetch_market_signals
from backend.gate.types import LockResult
from backend.sentiment.sentiment_prefetch import (
    get_combined_content as get_prefetch_content,
)

LOCK_ID    = 4
GROK_URL   = "https://api.x.ai/v1/chat/completions"
GROK_MODEL = "grok-3"
# Who answers to that name: xAI retired grok-3 on 2026-05-15 and serves the name with grok-4.3 without a word in the call; every answer the
# gate has stored since then is grok-4.3's (seen 2026-12-25, in the reply's own `model`). Another name in a reply is mailed, once.
GROK_SERVED = "grok-4.3"

MAX_ATTEMPTS = 3
RETRY_WAITS  = [5, 15]   # waits between attempts; length must be MAX_ATTEMPTS - 1

# ── In-memory cache ───────────────────────────────────────────────────────────
_cache: dict[str, dict] = {}

# ── Circuit breaker ───────────────────────────────────────────────────────────
_CB_THRESHOLD  = 3
_CB_COOLDOWN   = 1500   # 25 min — must exceed the 20-min gate interval; 300s was the original bug
_cb_failures   = 0
_cb_open_until = 0.0
_cb_lock       = threading.Lock()


def _cache_cleanup() -> None:
    now     = datetime.now(timezone.utc).timestamp()
    expired = [k for k, v in _cache.items() if now >= v["expires_at"]]
    for k in expired:
        del _cache[k]


def _circuit_open() -> bool:
    with _cb_lock:
        return time.time() < _cb_open_until


def _record_success() -> None:
    global _cb_failures, _cb_open_until
    with _cb_lock:
        _cb_failures   = 0
        _cb_open_until = 0.0


def _record_failure() -> None:
    global _cb_failures, _cb_open_until
    with _cb_lock:
        _cb_failures += 1
        if _cb_failures >= _CB_THRESHOLD:
            _cb_open_until = time.time() + _CB_COOLDOWN
            logger.warning(
                f"L4 SENTIMENT circuit breaker OPEN — Grok API unreachable after "
                f"{_cb_failures} failures. Cooling down for {_CB_COOLDOWN}s."
            )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fetch_rss(ticker: str) -> list[str]:
    try:
        from backend.data.fetcher_rss import fetch_headlines
        items = fetch_headlines(ticker, max_items=5)
        return [item["headline"] for item in items if item["headline"]]
    except Exception as e:
        logger.warning(f"L4 SENTIMENT [{ticker}]: RSS headlines not fetched, judged without them — {e}")
        return []


def _build_prompt(ticker: str, signals: dict, rss_headlines: list[str], prefetch: str = "") -> str:
    """The question, in words that are true of the call (R243 a): no search is asked for, since none is turned on, and the day is told, since
    Grok knows none. The sources its certainty is weighed over are those below it."""
    company = signals.get("company_name", ticker)
    blocks  = [f"Today is {datetime.now(ZoneInfo('America/New_York')).date().isoformat()}.\nSentiment evaluation for {company} ({ticker})."]

    # ── Analyst signals ───────────────────────────────────────────────────────
    analyst_lines = []

    mean  = signals.get("analyst_mean")
    label = signals.get("analyst_label")
    count = signals.get("analyst_count", 0)
    if mean is not None:
        analyst_lines.append(
            f"Consensus: {mean:.1f}/5 ({label}) from {count} analyst(s)"
        )

    target  = signals.get("price_target_mean")
    current = signals.get("current_price")
    upside  = signals.get("upside_pct")
    if target and current and upside is not None:
        analyst_lines.append(
            f"Price target: ${target:.0f} mean vs ${current:.0f} current "
            f"({upside:+.1f}% implied upside)"
        )

    actions = signals.get("recent_analyst_actions", [])
    if actions:
        action_strs = []
        for a in actions[:5]:
            t_str = f" @ ${a['target']:.0f}" if a.get("target") else ""
            action_strs.append(
                f"  {a['date']} {a['firm']}: {a['from'] or '?'} → {a['to']}{t_str}"
            )
        analyst_lines.append("Recent grade changes (14d):\n" + "\n".join(action_strs))

    if analyst_lines:
        blocks.append("ANALYST SIGNALS:\n" + "\n".join(analyst_lines))

    # ── Short interest ────────────────────────────────────────────────────────
    short_lines = []
    short_pct   = signals.get("short_pct_float")
    short_ratio = signals.get("short_ratio")
    if short_pct is not None:
        pct  = short_pct * 100
        slbl = "high" if pct > 15 else "moderate" if pct > 7 else "low"
        short_lines.append(f"{pct:.1f}% of float short ({slbl})")
    if short_ratio is not None:
        short_lines.append(f"{short_ratio:.1f} days to cover at avg volume")

    if short_lines:
        blocks.append("SHORT INTEREST:\n" + "\n".join(short_lines))

    # ── News headlines ────────────────────────────────────────────────────────
    seen: dict[str, None] = {}
    for title in signals.get("news_titles", []) + rss_headlines:
        seen[title] = None
    all_headlines = list(seen.keys())[:10]

    if all_headlines:
        headline_block = "\n".join(f"- {h}" for h in all_headlines)
        blocks.append(f"RECENT NEWS:\n{headline_block}")

    # ── Pre-fetched RSS content ───────────────────────────────────────────────
    if prefetch:
        blocks.append(f"PRE-FETCHED RSS CONTENT:\n{prefetch}")

    # ── Grok instruction ──────────────────────────────────────────────────────
    blocks.append(
        "Synthesize all signals — analyst positioning, market structure, and pre-fetched "
        "RSS content (above) — into a sentiment assessment. "
        "Return a JSON object with exactly these keys:\n"
        "{\n"
        '  "sentiment": "positive" | "neutral" | "negative",\n'
        '  "score": float between -1.0 and 1.0,\n'
        '  "conviction": "high" | "medium" | "low",\n'
        '  "key_themes": [list of 3 short strings],\n'
        '  "summary": "one sentence"\n'
        "}\n"
        "conviction = cross-source alignment: assess whether analyst data, short interest, "
        "headlines and RSS (pre-fetched above) are pointing in the same direction. "
        "high = strong agreement across multiple independent sources. "
        "medium = partial alignment or one source diverges. "
        "low = conflicting signals, source-limited data, or the news contradicts analyst consensus. "
        "Only return the JSON. No preamble."
    )

    return "\n\n".join(blocks)


def _heard_from(model: str | None) -> None:
    """A reply signed by another model than GROK_SERVED is mailed once: the lock's limits were read on that one's answers."""
    if not model or model == GROK_SERVED:
        return
    try:
        from backend.alerts import alert_sentiment_model
        from backend.db import set_alert_latch
        if set_alert_latch(f"l4_model:{model}"):
            alert_sentiment_model(asked=GROK_MODEL, known=GROK_SERVED, answered=model)
    except Exception as e:
        logger.warning(f"L4 SENTIMENT: {model} answered, not {GROK_SERVED}, and the mail of it failed: {type(e).__name__}: {e}")


def _call_grok(ticker: str, signals: dict, rss_headlines: list[str], prefetch: str = "") -> dict | None:
    if not XAI_API_KEY:
        logger.warning("L4 SENTIMENT: XAI_API_KEY not set — failing closed")
        return None

    if _circuit_open():
        logger.warning(f"L4 SENTIMENT [{ticker}]: circuit breaker open — failing fast")
        return None

    payload = {
        "model":           GROK_MODEL,
        "messages":        [{"role": "user", "content": _build_prompt(ticker, signals, rss_headlines, prefetch)}],
        "response_format": {"type": "json_object"},
        "temperature":     0.1,
    }
    headers = {
        "Authorization": f"Bearer {XAI_API_KEY}",
        "Content-Type":  "application/json",
    }

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp    = httpx.post(GROK_URL, headers=headers, json=payload, timeout=20)
            resp.raise_for_status()
            reply   = resp.json()
            result  = json.loads(reply["choices"][0]["message"]["content"])
            result["score"], result["conviction"] = float(result["score"]), str(result["conviction"])
            _record_success()
            _heard_from(reply.get("model"))
            return result

        except httpx.HTTPStatusError as e:
            logger.warning(f"L4 SENTIMENT [{ticker}] attempt {attempt}: HTTP {e.response.status_code}")
        except httpx.RequestError as e:
            logger.warning(f"L4 SENTIMENT [{ticker}] attempt {attempt}: connection error — {e}")
        except (ValueError, KeyError, TypeError, IndexError) as e:      # no JSON, or an answer without its score: no answer, never a score of 0
            logger.warning(f"L4 SENTIMENT [{ticker}] attempt {attempt}: bad response — {type(e).__name__}: {e}")

        if attempt < MAX_ATTEMPTS:
            wait = RETRY_WAITS[attempt - 1]
            logger.debug(f"L4 SENTIMENT [{ticker}]: retrying in {wait}s…")
            time.sleep(wait)

    _record_failure()
    logger.error(f"L4 SENTIMENT [{ticker}]: all retries exhausted — failing closed")
    return None


# ── Public API ────────────────────────────────────────────────────────────────

def evaluate(ticker: str, sentiment_min: float) -> LockResult:
    """
    Evaluate sentiment for a ticker.

    Collects quantitative signals (analyst, short interest, news) from yfinance,
    the day's pre-fetched RSS text, then asks Grok for one judgement of it all. Nothing else is
    known to Grok: the call turns no search on (xAI: "No access to realtime events without search
    tools enabled"), and until R243 the prompt asked for one.

    Pass condition: score > sentiment_min AND conviction != "low".

    Args:
        ticker:        Stock ticker symbol
        sentiment_min: The book's own l4_sentiment_grok_min

    Returns:
        LockResult with lock_id=4
    """
    now = datetime.now(timezone.utc).timestamp()

    _cache_cleanup()

    cached = _cache.get(ticker)
    if cached and now < cached["expires_at"]:
        logger.debug(f"L4 SENTIMENT [{ticker}]: cache hit")
        grok = cached["result"]
    else:
        signals       = fetch_market_signals(ticker)
        rss_headlines = _fetch_rss(ticker)
        prefetch      = get_prefetch_content(ticker)
        logger.debug(
            f"L4 SENTIMENT [{ticker}]: {len(signals.get('news_titles', []))} yf news, "
            f"{len(rss_headlines)} RSS headlines, "
            f"prefetch={'yes' if prefetch else 'no'}, "
            f"analyst={signals.get('analyst_label')}, "
            f"short={signals.get('short_pct_float')}"
        )
        grok = _call_grok(ticker, signals, rss_headlines, prefetch)
        if grok:
            _cache[ticker] = {
                "expires_at": now + GROK_CACHE_TTL * 60,
                "result":     grok,
            }

    if grok is None:
        return LockResult.fail(
            lock_id=LOCK_ID,
            reason="Grok API unavailable — failing closed",
            data={
                "unavailable": True,   # the rule is `unavailable`, not Grok's verdict (lock_codes.RULES)
                "score":      None,
                "conviction": None,
                "key_themes": [],
                "summary":    None,
            },
        )

    score, conviction = grok["score"], grok["conviction"]          # _call_grok gives both or nothing
    passed     = score > sentiment_min and conviction != "low"

    reason = "pass" if passed else (
        f"score {score:.2f} <= {sentiment_min}" if score <= sentiment_min
        else "conviction too low"
    )

    data = {
        "score":      score,
        "sentiment":  grok.get("sentiment"),
        "conviction": conviction,
        "key_themes": grok.get("key_themes", []),
        "summary":    grok.get("summary"),
    }

    if not passed:
        logger.debug(f"L4 SENTIMENT [{ticker}] FAIL — {reason}")
        return LockResult.fail(lock_id=LOCK_ID, reason=reason, data=data)

    logger.debug(
        f"L4 SENTIMENT [{ticker}] PASS — score={score:.2f} conviction={conviction}"
    )
    return LockResult.pass_(
        lock_id=LOCK_ID,
        score=max(0.0, min(1.0, (score + 1.0) / 2.0)),  # normalise -1..1 → 0..1 for LockResult
        reason=reason,
        data=data,
    )
