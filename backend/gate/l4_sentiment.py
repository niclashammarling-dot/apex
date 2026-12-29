"""
gate/l4_sentiment.py — L4 SENTIMENT

Grok weighs what it is given and nothing else (it searches nothing): analyst
consensus, short interest and recent grade changes from yfinance, and the
dated titles of the last two weeks from Alpaca, Yahoo Finance and Seeking
Alpha.
Every question and answer is kept (sentiment_answers), so that another form
of the question can be asked of the same days (scripts/ask_grok_again.py).
Beside each one the news alone are judged piece by piece (news_judged): it
stops nothing and is waited for by nobody.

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
from backend.data.fetcher_alpaca_news import company_news
from backend.data.fetcher_rss import NEWS_DAYS, dated_titles
from backend.data.fetcher_sentiment import fetch_market_signals
from backend.gate import news_judged
from backend.gate.types import LockResult, as_text

LOCK_ID    = 4
GROK_URL   = "https://api.x.ai/v1/chat/completions"
GROK_MODEL = "grok-3"
# Who answers to that name: xAI retired grok-3 on 2026-05-15 and serves the name with grok-4.3 without a word in the call; every answer the
# gate has stored since then is grok-4.3's (seen 2026-12-25, in the reply's own `model`). Another name in a reply is mailed, once.
GROK_SERVED = "grok-4.3"
# The question's words by name, kept with every answer: answers to two wordings are not one sample. New words take a new name
# (tests/test_l4_sentiment.py holds the two together). Before 2026-12-28: another question, whose text was not kept.
FORM = "2026-12-28"

CERTAINTIES = ("high", "medium", "low")      # the words the question offers; "Low" or "none" is not the word the lock stops at, and passed until 2026-12-29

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
    for k, v in list(_cache.items()):              # up to ten names are judged at once, and another thread may have been here first
        if now >= v["expires_at"]:
            _cache.pop(k, None)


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

NEWS_HEADS = {"alpaca": "NEWS OF THE COMPANY (Alpaca)", "yahoo": "RECENT NEWS WHERE IT IS NAMED (Yahoo Finance)", "seeking_alpha": "NEWS AND AUTHORS' ARTICLES (Seeking Alpha)"}


def written_of(ticker: str) -> tuple[dict[str, list[str] | None], list[tuple[str, str, str]] | None]:
    """({source: its dated titles, or None where it did not answer}, Alpaca's pieces with their sentences)."""
    pieces = company_news(ticker)
    return {"alpaca": None if pieces is None else [f"{day} {title}" for day, title, _ in pieces], **{feed: dated_titles(feed, ticker) for feed in ("yahoo", "seeking_alpha")}}, pieces


def build_question(ticker: str, signals: dict, news: dict[str, list[str] | None]) -> str:
    """The question, in words that are true of the call (R243 a): no search is asked for, since none is turned on; the day is told, since Grok
    knows none, and each title has its own; a source that did not answer is named, since silence there is not silence about the name.
    Analysts and short interest that Yahoo refused are left out without a word, on purpose: told of the gap, Grok turned 38 of 102 verdicts
    against its answer to the whole question, 22 in silence, and 7 when the whole question was asked again (51 names, 2026-12-29)."""
    company = signals.get("company_name", ticker)
    blocks  = [f"Today is {datetime.now(ZoneInfo('America/New_York')).date().isoformat()}.\nSentiment evaluation for {company} ({ticker})."]

    # ── Analyst signals ───────────────────────────────────────────────────────
    analyst_lines = []

    mean  = signals.get("analyst_mean")
    label = signals.get("analyst_label")
    count = signals.get("analyst_count", 0)
    if mean is not None:
        analyst_lines.append(
            f"Consensus: {mean:.1f} ({label}; 1 is strong buy, 5 is sell) from {count} analyst(s)"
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
        analyst_lines.append("Analysts' actions, last 14 days (grade before → after):\n" + "\n".join(action_strs))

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

    # ── What is written ───────────────────────────────────────────────────────
    for feed, head in NEWS_HEADS.items():
        titles = news.get(feed)
        blocks.append(f"{head}, last {NEWS_DAYS} days:\n" + ("not available, the source did not answer" if titles is None else "\n".join(titles) or "nothing written"))

    # ── Grok instruction ──────────────────────────────────────────────────────
    blocks.append(
        "Synthesize all signals above — analyst positioning, market structure and what is "
        "written — into a sentiment assessment. "
        "Return a JSON object with exactly these keys:\n"
        "{\n"
        '  "sentiment": "positive" | "neutral" | "negative",\n'
        '  "score": float between -1.0 and 1.0,\n'
        '  "conviction": "high" | "medium" | "low",\n'
        '  "key_themes": [list of 3 short strings],\n'
        '  "summary": "one sentence"\n'
        "}\n"
        "conviction = cross-source alignment: assess whether analyst data, short interest "
        "and the three news sources are pointing in the same direction. "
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


def _call_grok(ticker: str, question: str) -> dict | None:
    """Grok's answer, with what the reply says of itself under "reply"; None when there is none to use."""
    if not XAI_API_KEY:
        logger.warning("L4 SENTIMENT: XAI_API_KEY not set — failing closed")
        return None

    if _circuit_open():
        logger.warning(f"L4 SENTIMENT [{ticker}]: circuit breaker open — failing fast")
        return None

    payload = {
        "model":           GROK_MODEL,
        "messages":        [{"role": "user", "content": question}],
        "response_format": {"type": "json_object"},
        "temperature":     0.1,
    }
    headers = {
        "Authorization": f"Bearer {XAI_API_KEY}",
        "Content-Type":  "application/json",
    }

    for attempt in range(1, MAX_ATTEMPTS + 1):
        started = time.monotonic()
        try:
            resp    = httpx.post(GROK_URL, headers=headers, json=payload, timeout=20)
            resp.raise_for_status()
            reply   = resp.json()
            result  = json.loads(reply["choices"][0]["message"]["content"])
            result["score"], result["conviction"] = float(result["score"]), str(result["conviction"]).strip().lower()
            if not -1.0 <= result["score"] <= 1.0:                      # 85 would pass every limit, and so would no number at all (NaN)
                raise ValueError(f"score {result['score']} is not between -1 and 1")
            if result["conviction"] not in CERTAINTIES:
                raise ValueError(f"certainty {result['conviction']!r} is none of {', '.join(CERTAINTIES)}")
            result |= {k: as_text(result.get(k)) for k in ("sentiment", "summary")}
            _record_success()
            _heard_from(reply.get("model"))
            usage = reply.get("usage") or {}
            result["reply"] = {"model": reply.get("model"), "seconds": round(time.monotonic() - started, 1),
                               "tokens_in": usage.get("prompt_tokens"), "tokens_out": usage.get("completion_tokens")}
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


def _keep(ticker: str, question: str, signals: dict, news: dict, grok: dict | None) -> None:
    """The question and its answer, or that there was none, in sentiment_answers. A row that cannot be written stops no trade."""
    grok = grok or {}
    try:
        from backend.db import insert_sentiment_answer
        insert_sentiment_answer({
            "at": datetime.now(timezone.utc).isoformat(), "ticker": ticker, "form": FORM, "question": question,
            "analysts": signals.get("analyst_count") or 0, "short_interest": signals.get("short_pct_float"),
            **{feed: None if titles is None else len(titles) for feed, titles in news.items()},
            **{k: grok.get(k) for k in ("score", "conviction", "sentiment", "summary")}, "key_themes": json.dumps(grok.get("key_themes") or []),
            **(grok.get("reply") or {})})
    except Exception as e:
        logger.warning(f"L4 SENTIMENT [{ticker}]: the answer was not kept — {type(e).__name__}: {e}")


# ── Public API ────────────────────────────────────────────────────────────────

def evaluate(ticker: str, sentiment_min: float) -> LockResult:
    """
    Evaluate sentiment for a ticker.

    Collects the analysts and the short interest from yfinance and the dated titles of the last
    two weeks, then asks Grok for one judgement of it all. Nothing else is known to Grok: the call
    turns no search on (xAI: "No access to realtime events without search tools enabled"), and
    until R243 the prompt asked for one.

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
        signals  = fetch_market_signals(ticker)
        news, pieces = written_of(ticker)
        question = build_question(ticker, signals, news)
        logger.debug(f"L4 SENTIMENT [{ticker}]: titles {({f: None if t is None else len(t) for f, t in news.items()})}, "
                     f"analyst={signals.get('analyst_label')}, short={signals.get('short_pct_float')}")
        grok = _call_grok(ticker, question)
        _keep(ticker, question, signals, news, grok)
        news_judged.ask_beside(ticker, signals.get("company_name", ticker), pieces, news)     # beside it, waited for by nobody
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
