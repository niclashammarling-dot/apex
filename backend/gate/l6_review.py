"""
gate/l6_review.py — L6 REVIEW: Claude's synthesis (backend/gate/lock_codes.py)

The final and most contextual gate in the apex lock chain. Module numbers and chain locks differ
until the module rename (lock labels phase 3); by the time a ticker reaches here it has passed:
    l1_eligibility — L1 ELIGIBILITY (sector allocated, VIX, macro-event calendar) and L2 RISK's earnings block
    l3_score       — L3 SCORE: signal score above the sector threshold, after L1's macro and L2's earnings penalties
    l4_sentiment   — L4 SENTIMENT: sentiment is not strongly negative
    l5_positioning     — L5 POSITIONING: leading signals confirm direction
    chain.py          — L2 RISK's sector-ETF penalty re-test of the score
Claude sees the chain names (the prompt and the lock_results keys, _PAYLOAD_KEYS) since 2026-10-26.

Claude's role is synthesis — does everything together make sense
given the current portfolio state?

Model: claude-sonnet-4-6 only. No fallback to any other provider.

Rationale: L5 is a synthesis judge. A judge that hallucinates context produces
confident wrong output that is invisible to everything downstream — strictly worse
than no judge. When Anthropic is unavailable the gate fails closed; a missed trade
has a bounded cost, an invalid entry approved by a hallucinating fallback does not.
(June 2026 post-mortem: GPT-4o invoked as fallback fabricated "repeated L4 pass"
reasoning when L4 had passed exactly once, on the executing run.)

Do NOT add a provider fallback here. Do NOT change the model to Opus.

Public API:
    from gate.l6_review import evaluate
    result = evaluate(ticker, sector, lock_results, context, confidence_min=cfg["l6_review_claude_min"])
"""
from __future__ import annotations

import json
import time
from itertools import product
from typing import Any

import anthropic
from loguru import logger

from backend.config import ANTHROPIC_API_KEY
from backend.gate.types import L5_UNAVAILABLE_PREFIX, LockResult, as_text

LOCK_ID = 6

_SONNET_MODEL = "claude-sonnet-4-6"

# The instruction's name, the day it ships: answers to two wordings are not one sample (tests/test_l6_review_prompt.py holds the words to it).
FORM = "2026-12-28"

# How long one question may wait. The library's own is ten minutes, three times over, while the cycle holds the book's lock and nobody else is
# bought; an answer takes 3 to 8 s, and the longest L6_REVIEW_MAX_TOKENS allow about half a minute.
L6_REVIEW_TIMEOUT_S = 60

_anthropic_client: anthropic.Anthropic | None = None


def _get_anthropic() -> anthropic.Anthropic:
    global _anthropic_client
    if _anthropic_client is None:
        _anthropic_client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY or None, timeout=L6_REVIEW_TIMEOUT_S)
    return _anthropic_client


SYSTEM_PROMPT = """You are the final decision layer in an automated stock trading system.
By the time a ticker reaches you it has passed, in this order: L1 eligibility (market and sector state,
the macro-event calendar) with L2 risk's earnings block, L3 score (price and volume against the sector
threshold, after L1's macro-event and L2 risk's earnings penalties), L4 sentiment (what is said: analysts, dated headlines),
L5 positioning (what is done with money: options, accumulation), and a re-test of the score after L2 risk's
sector-ETF penalty. Their results are in lock_results (l1_eligibility, l3_score, l4_sentiment, l5_positioning).
Do NOT re-evaluate those — trust that they have done their job.
Two more things are not yours to judge and are not given to you. How far the account has fallen: L0 portfolio stops the
whole book on it, and no ticker is asked about while it does. The number of open positions: L2 risk decided it before you were asked, and lets a ticker past a full book only when its score clears a raised bar.

Your sole responsibilities are:
1. Sector concentration — compare this ticker's sector value in sector_exposure against risk_limits.sector_cap, the cap execution enforces for this sector today (dynamic: the flat base risk_limits.max_sector_exposure weighted by sector score, trend duration and regime allocation; sector_cap_source says whether the dynamic value or the flat fallback applies). Reject if at or near risk_limits.sector_cap.
2. Sentiment synthesis — given the sentiment score and themes in lock_results.l4_sentiment, is there any macro or qualitative reason NOT to enter this specific ticker right now?
3. Gate history — if ticker_gate_history is provided, treat it as a pattern signal. It lists this ticker's recent outcomes, newest first; `stage` is where each attempt stopped and `detail` the reason that stage recorded. Repeated stops at L4 · Sentiment indicate persistent sentiment weakness; at L5 · Positioning, that money is not positioning. Stops at L6 · Review are earlier rejections at your stage: your own, unless `detail` names anthropic_unavailable, or gives the number of open positions or the account's drawdown as its reason, which are no longer judged at this stage; for your own, approve now only if you can name what has changed. A recent Executed means the ticker was entered recently and may still be in play.
4. When genuinely uncertain across all factors, output HOLD.

For `position_size_pct`: if your decision is BUY, set this to risk_limits.max_position_size unless a specific portfolio risk factor (sector near capacity) warrants reduction. Do NOT factor regime_bayes_allocation, regime_bayes_posterior, regime_bayes_adjusted_score, regime_bayes_qualified, regime_bayes_rank, or any Bayesian allocation field into your size. The regime allocation has already acted upstream: Lock 1 admits only sectors with allocation > 0, which is why this ticker reached you. After this gate the system rescales your size by this ticker's signal score relative to the other trades queued in its sector this cycle, and weights the sector cap by the allocation. Your sizing is pure portfolio risk management.

market_leader, the rotation fields and the regime_bayes fields all derive from the same sector scores, so agreement among them is one piece of evidence, not three; independent confirmation comes only from sentiment and positioning.

Return ONLY valid JSON with exactly these keys:
{
  "room": "yes" | "no" | "unknown" (by what you have been given, can the price rise {target} % within {sessions} sessions?),
  "decision": "BUY" | "HOLD" | "SELL",
  "confidence": 0.0 to 1.0,
  "position_size_pct": 0.0 to risk_limits.max_position_size,
  "reasoning": "one or two sentences"
}"""

# A book without the regime layer (R225 a): the four places above that speak of the layer say what is true there. An
# instruction that names a rule which did not act makes Claude reason from nothing (vault 2026-12-22-apex-r225-demo-without-
# the-regime-layer-scope.md, item 4).
_WITHOUT_THE_LAYER = (
    ("L1 eligibility (market and sector state,\nthe macro-event calendar)", "L1 eligibility (the state of the market,\nthe macro-event calendar)"),
    ("the cap execution enforces for this sector today (dynamic: the flat base risk_limits.max_sector_exposure weighted by sector "
     "score, trend duration and regime allocation; sector_cap_source says whether the dynamic value or the flat fallback applies).",
     "the cap execution enforces, the same for every sector."),
    ("Do NOT factor regime_bayes_allocation, regime_bayes_posterior, regime_bayes_adjusted_score, regime_bayes_qualified, "
     "regime_bayes_rank, or any Bayesian allocation field into your size. The regime allocation has already acted upstream: Lock 1 "
     "admits only sectors with allocation > 0, which is why this ticker reached you. After this gate the system rescales your size by "
     "this ticker's signal score relative to the other trades queued in its sector this cycle, and weights the sector cap by the "
     "allocation. Your sizing is pure portfolio risk management.",
     "No sector is preferred in this book: every open sector may enter, and nothing about the sector's strength is given to you. After "
     "this gate the system halves your size while SPY is under its 50-day average, and changes it for no other reason. Your sizing is "
     "pure portfolio risk management."),
    ("market_leader, the rotation fields and the regime_bayes fields all derive from the same sector scores, so agreement among them "
     "is one piece of evidence, not three; independent confirmation comes only from sentiment and positioning.\n\n", ""),
)


def _replaced(text: str, pairs) -> str:
    for old, new in pairs:
        if text.count(old) != 1:
            raise ValueError(f"the instruction changed under its variant: {old[:60]!r} stands {text.count(old)} times")
        text = text.replace(old, new)
    return text


# A held name the book may buy once more (S23): the place that takes an earlier purchase as a reason to wait says what this one is.
_A_HELD_NAME = (
    ("A recent Executed means the ticker was entered recently and may still be in play.",
     "This ticker is already held: the book buys a held name once more when it costs no more than was paid for it (already_held gives "
     "the price paid and the day), so an Executed on that day is the first purchase and no reason against this one."),
)

# A book without a score bar (S29, l3_score_threshold_on off): the three places that speak of a threshold say what is true there.
_WITHOUT_A_BAR = (
    ("L3 score (price and volume against the sector\nthreshold, after L1's macro-event and L2 risk's earnings penalties)",
     "L3 score (this book sets no\nthreshold: the day's names are asked about in an order of its own, order_place 1.0 first, and a low signal score "
     "is no reason against a name)"),
    (", and a re-test of the score after L2 risk's\nsector-ETF penalty. Their", ". Their"),
    ("L2 risk decided it before you were asked, and lets a ticker past a full book only when its score clears a raised bar.",
     "L2 risk decided it before you were asked, and a full book asks about nobody."),
)

# A book whose L5 does not judge the price (S29, l5_positioning_leading_price off): the checks are in lock_results all the same.
_PRICE_JUDGES_NOTHING = (
    ("(what is done with money: options, accumulation)",
     "(what is done with money: options; relative_strength and volume_accumulation are recorded there and judge nothing in this book)"),
)

SYSTEM_PROMPT_NO_LAYER = _replaced(SYSTEM_PROMPT, _WITHOUT_THE_LAYER)
_VARIANTS = (_WITHOUT_THE_LAYER, _A_HELD_NAME, _WITHOUT_A_BAR, _PRICE_JUDGES_NOTHING)
# Every combination is built at import, so a sentence changed under its variant stops the start and not a question.
_INSTRUCTIONS = {on: _replaced(SYSTEM_PROMPT, [pair for v, used in zip(_VARIANTS, on) if used for pair in v]) for on in product((False, True), repeat=len(_VARIANTS))}


def instruction(payload: dict) -> str:
    """The instruction that is true for the book that asks and the name it asks about (chain.build_base_context marks what differs).

    `room` stands first of what Claude answers (R245): a question before the verdict and not a sentence that gives it. Tried 2026-12-25 as a survey
    tries its questions, eight kinds of news on six names under four wordings: told that a company agreed to be bought is a HOLD, Claude said no to
    five rumours of six and to every offer turned down as well; asked first whether the price can rise that much, it was right 42 times of 42
    (scripts/ask_l6_again.py --wordings)."""
    text = _INSTRUCTIONS[payload.get("regime_layer") == "off", "already_held" in payload, payload.get("score_bar") == "off", payload.get("price_group") == "off"]
    for k, v in (payload.get("trade") or {}).items():
        text = text.replace("{" + k + "}", f"{v:g}")
    return text


def evaluate(
    ticker:         str,
    sector:         str,
    lock_results:   dict[int, LockResult],
    context:        dict[str, Any],
    confidence_min: float,
) -> LockResult:
    """
    Evaluate final trade approval via Claude synthesis.

    Args:
        ticker:         Stock ticker symbol
        sector:         Apex sector name
        lock_results:   Results from the prior chain locks (1, 3, 4, 5), keyed by lock_id
        context:        Rich context dict from the runner (regime, portfolio,
                        rotation, risk limits, gate history)
        confidence_min: The book's own l6_review_claude_min

    Returns:
        LockResult with lock_id=6. data contains decision, confidence,
        position_size_pct, reasoning, and model used.
    """
    payload = _build_context_payload(ticker, sector, lock_results, context)
    began   = time.monotonic()
    result  = _judged(ticker, payload, confidence_min)
    result.data["asked"] = {"payload": payload, "seconds": round(time.monotonic() - began, 1), "tokens_in": result.data.get("input_tokens"),
                            "tokens_out": result.data.get("output_tokens")}                                        # for review_answers.keep
    return result


def _judged(ticker: str, payload: dict, confidence_min: float) -> LockResult:
    """Claude's verdict on the payload, or the lock closed with its cause."""
    if not ANTHROPIC_API_KEY:
        logger.error(f"L6 REVIEW [{ticker}]: ANTHROPIC_API_KEY not set — failing closed")
        return _fail_closed("no_api_key")

    try:
        raw, usage, *rest = _call_anthropic(payload, _SONNET_MODEL)
    except Exception as e:
        logger.error(f"L6 REVIEW [{ticker}]: Sonnet failed ({e}) — failing closed")
        return _fail_closed(_classify_api_error(e))
    stop = rest[0] if rest else None
    into, out = (usage.get(k) if isinstance(usage, dict) else getattr(usage, k, None) for k in ("input_tokens", "output_tokens"))
    try:
        result = _parse_to_result(raw, confidence_min, ticker, _SONNET_MODEL)
    except Exception as e:
        logger.error(f"L6 REVIEW [{ticker}]: reply not usable ({e}; stop_reason={stop}, output_tokens={out}) "
                     f"— failing closed")
        return _fail_closed(f"{REPLY_UNUSABLE} {type(e).__name__}")      # Claude answered: its own cause, not the API's
    # R215 a (vault, 2026-12-20, Niclas: "a med review om 6 veckor då. Samla observationer tills dess"): every usable
    # reply's output tokens and stop reason are logged and kept in the lock's data, so the 2027-01-31 review reads how
    # close replies come to L6_REVIEW_MAX_TOKENS, not only whether one failed (0 of 35 unusable 11-21..12-18).
    result.data["output_tokens"], result.data["stop_reason"], result.data["input_tokens"] = out, stop, into
    logger.info(f"L6 REVIEW [{ticker}]: output_tokens={out} of {L6_REVIEW_MAX_TOKENS}, stop_reason={stop}")
    return result


def _classify_api_error(e: Exception) -> str:
    """Short, stable cause tag for the persisted fail-closed reason."""
    msg = str(e).lower()
    if "credit balance" in msg:
        return "credit_exhausted"
    if isinstance(e, anthropic.AuthenticationError):
        return "auth"
    if isinstance(e, anthropic.RateLimitError):
        return "rate_limit"
    if isinstance(e, (anthropic.APIConnectionError, anthropic.APITimeoutError)):
        return "connection"
    return type(e).__name__


def _fail_closed(cause: str) -> LockResult:
    """
    Fail-closed result when the Anthropic call cannot be made or fails.

    The reason string is persisted verbatim into gate_history.decision_reason
    (gate_runner._run_l6_review_for_result), so the row is self-describing: a real
    Claude HOLD carries Claude's reasoning text; an unavailable-API HOLD carries
    `anthropic_unavailable: <cause>`, where the cause of a reply that came and could
    not be used is `reply_unusable <error>` (2026-12-25; until then it read as an
    API failure, `JSONDecodeError`). Before 2026-09-18 the reason was dropped
    and the row was indistinguishable from a genuine HOLD except by
    reasoning IS NULL — two live candidates (ANET, AMD) were lost that way on
    2026-09-18 under credit exhaustion, with nothing scheduled reading it.
    CHECK 81 keys on the L5_UNAVAILABLE_PREFIX prefix, never on nullness.
    """
    reason = f"{L5_UNAVAILABLE_PREFIX}: {cause}"
    return LockResult.fail(
        lock_id=LOCK_ID,
        reason=reason,
        data={"decision": "HOLD", "confidence": 0.0, "position_size_pct": 0.0,
              "reasoning": reason, "model": None,
              "unavailable": True},   # the rule is `unavailable`, not Claude's decision (lock_codes.RULES)
    )


# ── Context payload ───────────────────────────────────────────────────────────

# lock_results keys by chain lock: the chain's names, as the prompt uses them. Until 2026-10-26
# they were the module names (l1_eligibility … l5_positioning) while the prompt said Lock 1–4.
_PAYLOAD_KEYS = {1: "l1_eligibility", 3: "l3_score", 4: "l4_sentiment", 5: "l5_positioning"}
# The chain's bookkeeping in a lock's data (lock labels phase 2, 2026-10-29): which rules ran and whether a data
# error decided the lock. It names rows; it is not evidence about the candidate, and the L6 REVIEW prompt approved
# 2026-10-26 was written without it, so Claude's input stays as it was.
# earnings_shadow (2026-11-14): the earnings rules run in shadow mode, and their report date is recorded, not
# shown; with it in the payload the rule would act through Claude's review without a ruling.
_BOOKKEEPING = ("rule_states", "unavailable", "options_errors", "earnings_shadow")


def _build_context_payload(
    ticker:       str,
    sector:       str,
    lock_results: dict[int, LockResult],
    context:      dict[str, Any],
) -> dict:
    """
    Build the JSON context payload sent to Claude.
    Merges lock results summary into the existing runner context dict.
    """
    lock_summary = {}
    for lid, key in _PAYLOAD_KEYS.items():
        r = lock_results.get(lid)
        if r:
            lock_summary[key] = {
                "passed": r.passed,
                "score":  round(r.score, 4),
                "reason": r.reason,
                "data":   {k: v for k, v in r.data.items() if k not in _BOOKKEEPING},
            }

    payload = {
        "ticker":        ticker,
        "sector":        sector,
        "lock_results":  lock_summary,
        **context,
    }
    return payload


# Token usage logging removed 2026-10-10: l5_token_usage had no reader after CHECK 52
# (credit runway) was retired on 2026-09-18 — $2.41 over 223 calls, history kept in the
# table. L6 REVIEW credit exhaustion is caught as an event by CHECK 81 (persisted cause).


# ── Provider calls ────────────────────────────────────────────────────────────

# Output cap. Chosen 2026-11-21 (R124 a): at 500 a reply that reasons in prose before its JSON could be cut before the
# JSON arrives. Billing is per token used, so the cap costs nothing unless a reply needs it; output tokens and the stop
# reason are logged on every unparseable reply so the level can be measured.
L6_REVIEW_MAX_TOKENS = 2048


def question(payload: dict) -> str:
    """The payload as Claude is given it, and as review_answers keeps it."""
    return json.dumps(payload, indent=2, default=str)


def _call_anthropic(payload: dict, model: str) -> tuple[str, object, str | None]:
    """(reply text, usage, stop_reason)."""
    client   = _get_anthropic()
    response = client.messages.create(
        model      = model,
        max_tokens = L6_REVIEW_MAX_TOKENS,
        system     = instruction(payload),
        messages   = [{"role": "user", "content": question(payload)}],
    )
    return response.content[0].text.strip(), response.usage, getattr(response, "stop_reason", None)


# ── Parse & result ────────────────────────────────────────────────────────────

REPLY_UNUSABLE   = "reply_unusable"      # what CHECK 81 tells apart from an API that did not answer
_REPLY_KEYS      = ("decision", "confidence", "position_size_pct", "reasoning")
_REPLY_DECISIONS = {"BUY", "HOLD", "SELL"}
ROOM             = ("yes", "no", "unknown")


def _extract_decision(raw: str) -> dict:
    """
    The last JSON object in the reply that carries the four keys with a valid decision (R124 a, 2026-11-21).

    The prompt asks for JSON only, but claude-sonnet-4-6 sometimes reasons in prose first ("I need to work through
    each responsibility systematically …"); until 2026-11-21 the reply was decoded only at character 0, so such a
    reply failed closed (live 11-02..11-20: 8 of 34 calls; VTR 11-04 and DLR 11-12 lost without a decision). A
    reply may also hold a draft object in its reasoning before the final one, so the last valid object is taken.
    Raises json.JSONDecodeError when no object qualifies, which fails the lock closed with that cause (CHECK 81).
    """
    dec, found = json.JSONDecoder(), None
    for i, ch in enumerate(raw):
        if ch != "{":
            continue
        try:
            obj, _ = dec.raw_decode(raw, i)
        except json.JSONDecodeError:
            continue
        if (isinstance(obj, dict) and all(k in obj for k in _REPLY_KEYS)
                and str(obj.get("decision", "")).upper() in _REPLY_DECISIONS):
            found = obj
    if found is None:
        raise json.JSONDecodeError("no JSON object with decision, confidence, position_size_pct and reasoning", raw, 0)
    return found


def _share(value, name: str) -> float:
    v = float(value)
    if not 0.0 <= v <= 1.0:
        raise ValueError(f"{name} {value!r} is not a share between 0 and 1")
    return v


def _parse_to_result(raw: str, effective_min: float, ticker: str, model: str) -> LockResult:
    try:
        parsed = _extract_decision(raw)
    except json.JSONDecodeError:
        logger.warning(f"L6 REVIEW [{ticker}] ({model}): no decision object in the reply — failing closed\n"
                       f"Head: {raw[:200]}\nTail: {raw[-200:]}")
        raise

    # _extract_decision gives all four or raises. A share outside 0 to 1 (a confidence of 85) is no share: until 2026-12-25 it
    # passed every limit.
    decision      = str(parsed["decision"]).upper()
    confidence    = _share(parsed["confidence"], "confidence")
    position_size = _share(parsed["position_size_pct"], "position_size_pct")
    reasoning     = as_text(parsed["reasoning"])
    room          = parsed.get("room") if parsed.get("room") in ROOM else None      # kept for the read of what it is worth; the verdict is the decision's

    passed = decision == "BUY" and confidence >= effective_min

    reason = "pass" if passed else (
        f"decision={decision}" if decision != "BUY"
        else f"confidence {confidence:.2f} < {effective_min}"
    )

    logger.info(
        f"L6 REVIEW [{ticker}] ({model}): {decision} "
        f"confidence={confidence:.2f} passed={passed} — {reasoning}"
    )

    data = {
        "decision":          decision,
        "confidence":        confidence,
        "position_size_pct": position_size,
        "reasoning":         reasoning,
        "room":              room,
        "model":             model,
    }

    if not passed:
        return LockResult.fail(lock_id=LOCK_ID, reason=reason, data=data)

    return LockResult.pass_(lock_id=LOCK_ID, score=confidence, reason=reason, data=data)
