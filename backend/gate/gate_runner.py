"""
Gate Runner (demo) — runs the gate for all signal candidates.

Before the chain: L1's skips (an open position, gate cooloff, exit cooloff) and affordability. Then the chain
(gate/chain.py: the five module locks, L1 ELIGIBILITY .. L5 POSITIONING, and the ETF re-test), then
the serial execution phase: L2 overflow, L6 REVIEW (Claude) for a candidate with a slot, and wallet.py.
Every row records the rules that ran (rule_states) and is stored under the code lock_codes derives from them
(lock labels phase 2); an outcome no rule covers is FILTERED_UNKNOWN and is mailed once per cycle.
"""
import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path

from loguru import logger

from backend import entry_order, wallet
from backend.db import (
    get_added_to,
    get_l3_score_candidates,
    get_open_tickers,
    get_open_trades,
    get_recently_exited_tickers,
    get_recently_failed_tickers,
    get_ticker_gate_fails,
    get_wallet_context,
    insert_demo_gate_result,
)
from backend.gate.chain import ChainResult, build_base_context, evaluate_chain, verdict_states
from backend.gate.cycle import GateCycle, evaluated_reason, record_refused, record_stale
from backend.gate import lock_codes, review_answers
# L1's rules before the chain live in their lock module since phase 4a M4 (i) (2026-11-28); both runners keep
# these names (gate_runner_live imports them from here).
from backend.gate.l1_eligibility import affordability as _affordability  # noqa: F401
from backend.gate.l1_eligibility import pre_chain_states as _pre_chain_states  # noqa: F401

# Max parallel workers — bounded to avoid hammering rate limits
_MAX_WORKERS = 5

# Data reachability pre-flight (2026-11-14, Saturday order item 7; found 2026-10-24). On 10-22 the ISP outage left Yahoo
# fetches returning 0 rows (DNS failures, 245 warnings 19-21 CEST) while every demo cycle recorded `evaluated`; live
# recorded broker_unreachable from its account call. Demo has no broker call, so it checks its data host the same way.
DATA_HOST = ("query1.finance.yahoo.com", 443)
DATA_PROBE_TIMEOUT_S = 3.0


def _data_reachable() -> bool:
    """One TCP connection to the data host; an OSError (DNS failure, refused, timeout) is unreachable."""
    import socket
    try:
        socket.create_connection(DATA_HOST, timeout=DATA_PROBE_TIMEOUT_S).close()
        return True
    except OSError as e:
        logger.error(f"Gate runner: data host {DATA_HOST[0]} unreachable ({e}) — skipping cycle (data_unreachable)")
        return False

# The internal outcome of a row a rule stopped. What is stored is derived from its rule_states when the row is
# written (_finalize), so the control flow never names a stored code.
STOPPED = "STOPPED"


def _finalize(result: dict) -> dict:
    """The stored codes and pass flags of a row, from its rule_states (lock_codes.codes_for and flags; ruling D:
    a flag is NULL where its lock did not run). `outcome` becomes the stored gate_decision."""
    states = result.setdefault("rule_states", {})
    gate_decision, stop_code = lock_codes.codes_for(states, executed=result["outcome"] == "TRADE_EXECUTED")
    result.update(lock_codes.flags(states))
    result["gate_decision"] = result["outcome"] = gate_decision
    result["stop_code"] = stop_code
    return result


def _pre_chain_result(c: dict, states: dict[str, str], refusal: str | None = None) -> dict:
    """The result of a candidate stopped before the chain: a skip, or an affordability refusal (`refusal`)."""
    return {"ticker": c["ticker"], "sector": c.get("sector", ""), "signal_id": c.get("id"),
            "timestamp": datetime.now(timezone.utc).isoformat(), "outcome": STOPPED, "rule_states": states,
            "outcome_reason": refusal, "l5_positioning_checks": None, "claude_reasoning": None}


def _alert_unknown(book: str, rows: list[dict]) -> None:
    """One mail per cycle for the rows no registered rule covers (Niclas 2026-10-28: "om ett fel inte täcks av
    nuvarande regler och markörer så får vi ha en 'unknown', som direkt flaggas och skickas till min mail")."""
    if not rows:
        return
    from backend.alerts import alert_gate_unknown
    alert_gate_unknown(book, rows)


# The slot evidence each serial-phase row stores (2026-11-07, vault scope 2026-11-06 Job 1): the open count and cap
# the slot logic used, the overflow threshold it applied (NULL below the cap), the 1-based place in the serial order
# (regular candidates before pre-rotation ones, score descending within each) and the pre-rotation flag. Pre-chain
# rows never reach the serial phase and store NULL.
SLOT_FIELDS = ("l2_risk_open_count", "l2_risk_max_positions_count", "l2_risk_overflow_threshold", "exec_rank",
               "pre_rotation")


def _needs(open_count: int, cap: int, base_threshold: float, increment: float) -> float:
    """The score a candidate needs for its place: 0 while one is free, a bar raised by `increment` for each place beyond the last, and
    no score at all where the book has no bar to raise (base 0, l3_score_threshold_on off): full is full there, as the tests read it."""
    if open_count < cap:
        return 0.0
    return round(base_threshold * (1 + (open_count - cap + 1) * increment), 4) if base_threshold > 0 else math.inf


def _slot_evidence(signal: dict, exec_rank: int, open_count: int, cap: int, base_threshold: float,
                   increment: float) -> dict:
    needs = _needs(open_count, cap, base_threshold, increment)
    return {"l2_risk_open_count": open_count, "l2_risk_max_positions_count": cap,
            "l2_risk_overflow_threshold": needs if 0 < needs < math.inf else None,
            "exec_rank": exec_rank, "pre_rotation": 1 if signal.get("pre_rotation") else 0}


def _write_demo(signal: dict, result: dict, ts: str, unknown: list[dict]) -> None:
    """Finalize a demo row and write it to demo_gate_history (until 2026-12-23 a copy went to the signal row too, M7)."""
    _finalize(result)
    if result["gate_decision"] == lock_codes.UNKNOWN:
        unknown.append(result)
    insert_demo_gate_result({
        "cycle_started_at":       ts,
        "timestamp":              result["timestamp"],
        "ticker":                 signal["ticker"],
        "sector":                 signal.get("sector", ""),
        "signal_score":           signal["signal_score"],
        "l3_score_pass":             result["l3_score_pass"],
        "l4_sentiment_pass":             result["l4_sentiment_pass"],
        "l5_positioning_pass":      result["l5_positioning_pass"],
        "l5_positioning_checks":    result.get("l5_positioning_checks"),
        "l6_review_pass":             result["l6_review_pass"],
        "gate_decision":          result["gate_decision"],
        "stop_code":              result["stop_code"],
        "rule_states":            result["rule_states"],
        "decision_reason":        result.get("claude_reasoning"),
        "l4_sentiment_summary":             result.get("l4_sentiment_summary"),
        "l4_sentiment_score":  result.get("l4_sentiment_score"),
        "l4_sentiment_conviction":       result.get("l4_sentiment_conviction"),
        "l1_eligibility_reason":           result.get("l1_eligibility_reason"),
        "ticker_signal":          result.get("ticker_signal"),
        "earnings_near":          result.get("earnings_near"),
        "days_to_earnings":       result.get("days_to_earnings"),
        "overflow_slot":          result.get("overflow_slot", False),
        "outcome_reason":         result.get("outcome_reason"),   # the wallet's or the runner's rule identifier
        "l6_review_size_pct":     (result.get("l6_review") or {}).get("raw_position_size_pct"),
        "l6_review_room":         (result.get("l6_review") or {}).get("room"),
        "signal_ts":              signal.get("timestamp"),
        "bar_date":               signal.get("bar_date"),
        "l3_score_place":         signal.get("place"),
        **{k: (result.get("_slot") or {}).get(k) for k in SLOT_FIELDS},
    })


def run(cycle: GateCycle | None = None) -> list[dict]:
    """
    Evaluate the gate for all current Lock-1 candidates concurrently.
    Reads thresholds from demo_config.json at call time so UI changes take effect immediately.
    Returns list of full gate result dicts. cycle (backend/gate/cycle.py) carries
    the start every row of this cycle is stamped with, and takes the exit reason.
    """
    cycle = cycle or GateCycle.unrecorded()
    from backend.db import get_ticker_thresholds
    from backend.demo_config import DemoConfigUnavailable, get_demo_config

    # R162 a (2026-11-30): no demo entry on levels nobody chose. A missing, unreadable or incomplete demo_config.json
    # halts this cycle before anything reads it, with the cause on the gate_cycles row and one CRITICAL per cause;
    # demo's exits run on the last good config (wallet.check_exits). The cycle's one read is passed to execute_trade.
    try:
        cfg = get_demo_config()
    except DemoConfigUnavailable as e:
        cycle.reason = f"demo_config_unavailable: {e}"
        return []

    sector_thresholds = get_ticker_thresholds()
    if not _data_reachable():
        cycle.reason = "data_unreachable"
        return []

    # L0 Portfolio: M4's three rules in the demo book too (R067 a, 2026-11-14: "Demo finns för att spegla live";
    # built 2026-11-21), before L1 starts, as gate_runner_live does. The daily cap is a share of equity here as well;
    # L6 REVIEW's risk_limits read the effective dollar cap through cfg. A demo halt mails no one: the Friday bundle
    # names a week in which demo stood halted (Niclas 2026-11-21: "Ett stoppat demo slutar ge jämförelsedata").
    from backend.gate import l0_portfolio
    l0_portfolio.lift_if_due("demo")            # a halt nobody has lifted in its five sessions; the row and the log say so, nobody is mailed
    l0 = l0_portfolio.evaluate_demo(cfg["starting_balance"], cfg["l0_portfolio_drawdown_guard_max"])
    cfg["l0_portfolio_loss_cap_max"] = l0["l0_portfolio_loss_cap_max"]
    if l0["reason"]:
        logger.warning(f"Gate runner: L0 halt {l0['reason']} — day loss ${l0['day_loss']:.2f} / cap "
                       f"${l0['l0_portfolio_loss_cap_max']:.2f}; realised drawdown {l0['drawdown']['drawdown']:.2%}; "
                       f"under the highest {l0['guard']['drawdown']:.2%}; expectancy {l0['expectancy']}")
        cycle.reason = l0["reason"]
        return []
    l0_states: dict[str, str] = {}
    for ident, verdict in l0_portfolio.rule_verdicts(l0).items():
        lock_codes.put(l0_states, ident, verdict)

    # A book without a bar (S29, l3_score_threshold_on off): 0 is every sector's bar in this cycle, so each fresh name is a candidate, no
    # penalty stops one at the score, and _in_order and the rounds below decide who is asked.
    bar = cfg["l3_score_threshold_on"]
    if not bar:
        cfg, sector_thresholds = {**cfg, "l3_score_threshold_min": 0.0}, {}

    stale: list[dict] = []
    from backend import l3_shadow
    from backend.ticker_config import open_sectors
    shadow: list[dict] = []
    refused: list[dict] = []                 # L3 SCORE's threshold stops (4b M6): counted on the cycle's row
    candidates = get_l3_score_candidates(threshold=cfg["l3_score_threshold_min"],
                                      sector_thresholds=sector_thresholds,
                                      stale_out=stale,
                                      shadow_thresholds=l3_shadow.for_cycle("Gate runner") if bar else None, shadow_out=shadow,
                                      refused_out=refused, sectors=open_sectors(cfg))
    record_refused(cycle, refused)
    l3_shadow.record(cycle.started_at, "demo", shadow, "Gate runner")
    record_stale(cycle, stale, "Gate runner")
    n_stale_main = len(stale)

    if not candidates:
        logger.info("Gate runner: no L3 SCORE candidates this cycle")
        cycle.reason = "no_fresh_candidates" if cycle.stale_excluded else "no_candidates"
        _persist_multiplier_stats({}, None, [])
        return []

    # Skip tickers already held, in gate cooloff, or in exit cooloff
    open_tickers   = get_open_tickers()
    # S23: where a name may hold more than one trade, one held since an earlier day and priced at or under what was paid may be
    # bought once more. It goes through every lock as a new candidate would, the higher score a full book asks for included (as the
    # test read it: engine_fast's overflow_admits stands before its adds), and it takes no place: places are names.
    trades_a_name  = cfg["l1_eligibility_position_open_count"]
    adds           = wallet.may_add(get_open_trades(), candidates, trades_a_name, get_added_to()) if trades_a_name > 1 else {}
    held_tickers   = open_tickers - set(adds)
    candidates     = [{**c, "add_to": adds[c["ticker"]]} if c["ticker"] in adds else c for c in candidates]   # Claude is told it is held
    failed_tickers = get_recently_failed_tickers(cfg["l1_eligibility_cooloff_hours"])
    exited_tickers, won_tickers = get_recently_exited_tickers(
        sl_hours=cfg["l1_eligibility_exit_cooloff_hours"],
        tp_hours=cfg["l1_eligibility_exit_cooloff_win_hours"],
    )
    blocked = held_tickers | failed_tickers | exited_tickers | won_tickers
    pre_checks = {"position_open": held_tickers, "cooloff": failed_tickers, "exit_cooloff": exited_tickers,
                  "exit_cooloff_win": won_tickers}
    if not bar:
        candidates = _in_order(cycle, candidates, held_tickers, blocked, len(open_tickers), cfg["l2_risk_max_positions_count"])
        if not candidates:
            _persist_multiplier_stats({}, None, [])
            return []
    skipped = [c for c in candidates if c["ticker"] in blocked]
    candidates = [c for c in candidates if c["ticker"] not in blocked]

    ts = cycle.started_at
    unknown: list[dict] = []
    for c in skipped:
        _write_demo(c, _pre_chain_result(c, {**l0_states, **_pre_chain_states(c["ticker"], pre_checks)}), ts, unknown)

    if skipped:
        skipped_set = {c["ticker"] for c in skipped}
        # held= counts candidates this cycle already holds; the book size is separate
        # (2026-09-30: "open=6" was read as the position count on 09-28 and 09-29).
        logger.info(f"Gate runner: skipped {len(skipped)} candidate(s) "
                    f"(held={len(held_tickers & skipped_set)}, "
                    f"cooloff={len(failed_tickers & skipped_set)}, "
                    f"exit_cooloff={len(exited_tickers & skipped_set)}, "
                    f"exit_cooloff_win={len(won_tickers & skipped_set)}) "
                    f"— book holds {len(open_tickers)}")

    if not candidates:
        logger.info("Gate runner: all candidates skipped (open positions / cooloff)")
        cycle.reason = "all_skipped"
        _persist_multiplier_stats({}, None, [])
        return []

    tradable = open_sectors(cfg)             # what this book may buy (R220 b); the query checks the ticker
    candidates = [c for c in candidates if c.get("sector", "") in tradable]
    if not candidates:
        logger.info("Gate runner: all candidates in excluded sectors")
        cycle.reason = "all_excluded"
        _persist_multiplier_stats({}, None, [])
        return []

    logger.info(f"Gate runner: {len(candidates)} candidate(s) — {[c['ticker'] for c in candidates]}")

    wallet_ctx = get_wallet_context()
    results    = []

    # Compute dynamic sector caps + regime + rotation scores once per gate cycle
    from backend.scheduler import _get_regime_bayes
    from backend.sector_caps import compute_dynamic_caps
    from backend.sector_regime import compute_sector_regime, compute_ticker_signals
    from backend.sector_transitions import (
        compute_ticker_rotation_scores,
        get_rotation_forecast,
    )
    # A book without the regime layer (R225 a, l1_eligibility_regime_on) reads none of what it says: no allocation, a flat
    # sector cap, no size by the score within the sector, no lower bar for its watchlist. That is the book the test read.
    layer = cfg["l1_eligibility_regime_on"]
    regime_bayes_result = _get_regime_bayes().last_result() if layer else None
    dynamic_caps    = compute_dynamic_caps(cfg["l2_risk_sector_cap_max"],
                                           regime_result=regime_bayes_result) if layer else {}
    wallet_ctx = {**wallet_ctx, "dynamic_caps": dynamic_caps}   # L6 REVIEW judges the enforced cap (2026-10-17)
    sector_regime   = compute_sector_regime()
    rotation_scores = compute_ticker_rotation_scores()
    ticker_signals  = compute_ticker_signals()

    # Pre-rotation promotion — pull tickers from "watching" sectors at a discounted
    # L1 threshold so early-stage setups enter the pipeline before they clear the
    # standard score filter.
    forecast         = get_rotation_forecast() if layer and bar else {}
    watching_sectors = {w["sector"] for w in forecast.get("watching", [])}
    if watching_sectors:
        pr_candidates = get_l3_score_candidates(
            threshold=cfg["l3_score_threshold_min"],
            sector_thresholds={s: (sector_thresholds or {}).get(s, cfg["l3_score_threshold_min"]) for s in watching_sectors},
            stale_out=stale,
            on_watchlist=True,               # the bar 15 % lower (l3_score.WATCHLIST_DISCOUNT), the chain's own discount
            sectors=open_sectors(cfg),
        )
        record_stale(cycle, stale, "Gate runner", start=n_stale_main)
        existing = {c["ticker"] for c in candidates}
        for c in pr_candidates:
            if (c.get("sector") in watching_sectors
                    and c["ticker"] not in existing
                    and c["ticker"] not in open_tickers
                    and c["ticker"] not in failed_tickers
                    and c["ticker"] not in exited_tickers):
                c = dict(c)
                c["pre_rotation"] = True
                candidates.append(c)
                existing.add(c["ticker"])
        record_refused(cycle, refused, admitted={c["ticker"] for c in candidates if c.get("pre_rotation")})
        pr_count = sum(1 for c in candidates if c.get("pre_rotation"))
        if pr_count:
            logger.info(f"Gate runner: +{pr_count} pre-rotation candidate(s) from {sorted(watching_sectors)}")

    # L1 affordability before the chain (Niclas 2026-10-28: "L1 måste kontrollera först att beloppet räcker …
    # Kan vi spara anrop så är det bra"): the largest notional any later size can reach is cash × max_position_size
    # (L6 REVIEW's size and the Bayesian scaling are capped by it), so a refusal on it moves no order that could fill.
    from backend.db import get_portfolio_summary
    max_notional = get_portfolio_summary()["cash"] * cfg["max_position_size"]
    pre_states: dict[str, dict] = {}
    affordable = []
    for c in candidates:
        # A candidate that fails an L1 rule before the chain stops here, pre-rotation ones included (2026-11-28,
        # its own fix ahead of lock labels phase 4a; riktning, Niclas the same day): the pre-rotation filter above checks
        # exited_tickers only, so a TP/TSL winner in its exit_cooloff_win window reached the chain (gate_runner_live
        # has the history).
        states = {**l0_states, **_pre_chain_states(c["ticker"], pre_checks)}
        if any(c["ticker"] in tickers for tickers in pre_checks.values()):
            _write_demo(c, _pre_chain_result(c, states), ts, unknown)
            continue
        refusal = _affordability(states, max_notional, c.get("price"), min_notional=wallet.MIN_ORDER,
                                 whole_shares=False)
        if refusal:
            logger.info(f"Gate runner [{c['ticker']}]: {refusal} before the chain "
                        f"(largest notional ${max_notional:.2f}, price {c.get('price')!r})")
            _write_demo(c, _pre_chain_result(c, states, refusal), ts, unknown)
            if not bar and refusal == NO_MONEY:
                cycle.walk["ended"] = NO_MONEY        # the money is the book's, not the name's: the next name would hear the same
                break
        else:
            pre_states[c["ticker"]] = states
            affordable.append(c)
    candidates = affordable
    if not candidates:
        logger.info("Gate runner: no candidate affordable this cycle")
        cycle.reason = "all_skipped"
        _alert_unknown("demo", unknown)
        _persist_multiplier_stats({}, None, [])
        return []

    # Evaluate candidates in parallel, then execute trades sequentially (trade execution must be serial to prevent race conditions on
    # position limits). A book with a bar asks everybody over it in one round; one without asks its order a round at a time.
    l2_risk_max_positions_count = cfg["l2_risk_max_positions_count"]
    open_count      = len(open_tickers)                 # snapshot; incremented on each executed trade
    everyone: list[tuple[dict, dict]] = []              # (signal, result) of every name asked
    multipliers: dict[str, float] = {}
    pre_exec_queued = asked = 0
    cycle.held_at_start, cycle.l2_risk_max_positions_count = open_count, l2_risk_max_positions_count
    rounds = [candidates] if bar else [candidates[i:i + _MAX_WORKERS] for i in range(0, len(candidates), _MAX_WORKERS)]
    for batch in rounds:
        if not bar and everyone:                        # what the round before bought is in Claude's context and in the cash
            wallet_ctx = {**get_wallet_context(), "dynamic_caps": dynamic_caps}
        evaluated = _ask(batch, pre_states, ts, unknown, (wallet_ctx, cfg, sector_regime, sector_thresholds, rotation_scores,
                                                          regime_bayes_result, ticker_signals))
        asked += len(batch)
        cycle.reason = evaluated_reason(asked, len(everyone) + len(evaluated))
        if bar:
            evaluated.sort(key=lambda x: (0 if x[0].get("pre_rotation") else 1, x[0]["signal_score"]), reverse=True)
        else:
            turn = {c["ticker"]: i for i, c in enumerate(batch)}
            evaluated.sort(key=lambda x: turn[x[0]["ticker"]])
        sized = _compute_bayesian_multipliers(evaluated, regime_bayes_result)
        multipliers.update(sized)
        # Count queued outcomes before the serial loop mutates them to EXECUTED/REJECTED.
        pre_exec_queued += sum(1 for _, r in evaluated if r["outcome"] in ("TRADE_QUEUED", "TRADE_QUEUED_PENDING_L6"))
        open_count = _execute(evaluated, open_count, len(everyone), cfg, sector_thresholds, dynamic_caps, sized, adds, held_tickers, ts, unknown)
        results.extend(r for _, r in evaluated)
        everyone.extend(evaluated)
        if not bar and _walked(cycle, len(batch), [r for _, r in evaluated], open_count >= l2_risk_max_positions_count,
                               get_portfolio_summary()["cash"] * cfg["max_position_size"] < wallet.MIN_ORDER):
            break

    _alert_unknown("demo", unknown)
    _persist_multiplier_stats(multipliers, regime_bayes_result, everyone,
                              pre_exec_queued=pre_exec_queued)
    return results


# A book without a bar: what ends its walk down the order before the places or the names do. The market's own rules say the same of every
# name, and a source that does not answer says nothing of any, so the next round would only repeat a paid question.
MARKET_RULES = ("vix", "market_trend", "macro_event")
NO_MONEY = "notional_too_small"


def _in_order(cycle: GateCycle, candidates: list[dict], held: set[str], blocked: set[str], open_count: int, cap: int) -> list[dict]:
    """The names a book without a bar may ask, first first (entry_order), each with its place in the day's order; a name the order cannot
    place comes last, by its score. [] with the cycle's reason where nobody is asked: a full book, or no order to be had. Held and
    cooled names get no row, since every name is a candidate every cycle; they are counted on the cycle's row (GateCycle.walk)."""
    from backend.ticker_config import get_sectors
    names = {c["ticker"] for c in candidates}
    cycle.walk = {"asked": 0, "bought": 0, "held": len(names & held), "cooled": len((names & blocked) - held), "left": len(names - blocked), "ended": None}
    cycle.held_at_start, cycle.l2_risk_max_positions_count = open_count, cap
    if open_count >= cap:
        cycle.reason = cycle.walk["ended"] = "book_full"
        logger.info(f"Gate runner: {open_count} of {cap} places taken, nobody asked")
        return []
    try:
        # each name's sector from its own row: a book with names of the index (names_added_count) asks about some that no roster holds
        place = entry_order.order(candidates, {c["ticker"]: c["sector"] for c in candidates}, {s: c["etf"] for s, c in get_sectors().items()})
    except entry_order.OrderUnavailable as e:
        cycle.reason = cycle.walk["ended"] = "order_unavailable"
        cycle.walk["cause"] = str(e)[:300]
        logger.error(f"Gate runner: no order for a book without a bar, nobody asked — {e}")
        return []
    free = [{**c, "place": place.get(c["ticker"])} for c in candidates if c["ticker"] not in blocked]
    if not free:
        cycle.reason, cycle.walk["ended"] = "all_skipped", "all_asked"
    return sorted(free, key=lambda c: (c["place"] is not None, c["place"] or 0.0, c["signal_score"]), reverse=True)


def _walked(cycle: GateCycle, asked: int, round_: list[dict], full: bool, broke: bool) -> bool:
    """Count a round on the cycle's row; True when the walk ends here."""
    walk = cycle.walk
    walk["asked"] += asked
    walk["left"] -= asked
    walk["bought"] += sum(r["outcome"] == "TRADE_EXECUTED" for r in round_)
    stops = [lock_codes.stop_of(r["rule_states"]) for r in round_]
    silent = all(s is not None and s[1] in (*MARKET_RULES, "unavailable") for s in stops)       # a round where every name raised, too
    walk["ended"] = "filled" if full else NO_MONEY if broke else "nothing_learned" if silent or (6, "unavailable") in stops else "all_asked"
    return walk["ended"] != "all_asked"                   # what it stays at when the names run out


def _ask(candidates: list[dict], pre_states: dict[str, dict], ts: str, unknown: list[dict], shared: tuple) -> list[tuple[dict, dict]]:
    """Every candidate through the chain at once: (signal, result) as each is ready."""
    evaluated: list[tuple[dict, dict]] = []
    with ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, len(candidates))) as pool:
        future_to_signal = {pool.submit(_evaluate, signal, *shared): signal for signal in candidates}
        for future in as_completed(future_to_signal):
            signal = future_to_signal[future]
            try:
                result = future.result()
            except Exception as e:
                # Step 1 of the 10-29 TODO (backend/gate/cycle.py; built 2026-12-07, 6b): the candidate gets a
                # FILTERED_UNKNOWN row naming the exception, in this cycle's UNKNOWN mail; until then it vanished.
                logger.exception(f"Gate runner [{signal['ticker']}]: evaluation raised — {e}")
                _write_demo(signal, _pre_chain_result(signal, pre_states[signal["ticker"]],
                                                      f"evaluation raised: {type(e).__name__}: {e}"[:300]), ts, unknown)
                continue
            result["rule_states"] = {**pre_states[signal["ticker"]], **result.get("rule_states", {})}
            evaluated.append((signal, result))
    return evaluated


def _execute(evaluated: list[tuple[dict, dict]], open_count: int, before: int, cfg: dict, sector_thresholds: dict | None, dynamic_caps: dict,
             multipliers: dict[str, float], adds: dict[str, dict], held_tickers: set[str], ts: str, unknown: list[dict]) -> int:
    """The serial phase, one candidate at a time in the given turn: its place, Claude, its size, the trade and the row. `before`: how many
    names the cycle has put through already. Returns the open count after it."""
    l2_risk_max_positions_count = cfg["l2_risk_max_positions_count"]
    overflow_increment = cfg["l2_risk_overflow_step"]
    for exec_rank, (signal, result) in enumerate(evaluated, before + 1):
        result["_slot"] = _slot_evidence(
            signal, exec_rank, open_count, l2_risk_max_positions_count,
            (sector_thresholds or {}).get(signal.get("sector", ""), cfg["l3_score_threshold_min"]), overflow_increment)
        ticker = signal["ticker"]
        add_to = adds.get(ticker)

        # L5 deferred path — run Claude only when a slot is confirmed available.
        if result["outcome"] == "TRADE_QUEUED_PENDING_L6":
            sector         = signal.get("sector", "")
            base_threshold = (sector_thresholds or {}).get(sector, cfg["l3_score_threshold_min"])
            states = result.setdefault("rule_states", {})
            lock_codes.put(states, "position_open", lock_codes.FAIL if ticker in held_tickers else lock_codes.PASS)
            if ticker in held_tickers:
                logger.info(f"Gate runner: trade skipped [{ticker}]: position already open (pre-L5)")
                result["outcome"] = STOPPED
                result["outcome_reason"] = "position_open"
                result.pop("_l5_lock_results", None)
                result.pop("_l5_context", None)
            elif open_count >= l2_risk_max_positions_count:
                overflow_level     = open_count - l2_risk_max_positions_count + 1
                overflow_threshold = _needs(open_count, l2_risk_max_positions_count, base_threshold, overflow_increment)
                _overflow_state(result, signal["signal_score"] < overflow_threshold)
                if signal["signal_score"] < overflow_threshold:
                    logger.warning(
                        f"Gate runner [{ticker}]: overflow slot {overflow_level} rejected pre-L5 — "
                        f"score {signal['signal_score']:.4f} below {overflow_threshold:.4f}"
                    )
                    result["outcome"] = STOPPED
                    result.pop("_l5_lock_results", None)
                    result.pop("_l5_context", None)
                else:
                    _run_l6_review_for_result(signal, result, cfg)
            else:
                _overflow_state(result, False)          # a free slot passes overflow
                _run_l6_review_for_result(signal, result, cfg)

        # Apply Bayesian sector sizing — scale L6 REVIEW recommendation by relative
        # signal strength within the sector's portfolio allocation.
        if result["outcome"] == "TRADE_QUEUED" and result.get("l6_review"):
            _scale = multipliers.get(ticker, 1.0)
            if _scale != 1.0:
                _raw  = result["l6_review"]["position_size_pct"]
                result["l6_review"]["position_size_pct"] = min(
                    round(_raw * _scale, 4),
                    cfg["max_position_size"],
                )
                logger.info(
                    f"Gate [{ticker}]: Bayesian size scale={_scale:.3f} "
                    f"({_raw:.4f} → {result['l6_review']['position_size_pct']:.4f})"
                )
            _size_in_a_weak_market(ticker, result, cfg["max_position_size"])

        if result["outcome"] == "TRADE_QUEUED":
            if open_count >= l2_risk_max_positions_count:
                # Overflow slot — check escalating quant threshold
                sector           = signal.get("sector", "")
                base_threshold   = (sector_thresholds or {}).get(sector, cfg["l3_score_threshold_min"])
                overflow_level   = open_count - l2_risk_max_positions_count + 1
                overflow_threshold = _needs(open_count, l2_risk_max_positions_count, base_threshold, overflow_increment)
                _overflow_state(result, signal["signal_score"] < overflow_threshold)
                if signal["signal_score"] < overflow_threshold:
                    result["outcome"] = STOPPED
                    logger.info(
                        f"Gate runner [{ticker}]: overflow slot {overflow_level} rejected — "
                        f"score {signal['signal_score']:.4f} below {overflow_threshold:.4f} "
                        f"(base {base_threshold:.4f} ×{1 + overflow_level * overflow_increment:.2f})"
                    )
                else:
                    trade = wallet.execute_trade(result, signal["price"], dynamic_caps=dynamic_caps,
                                                 overflow=True, cfg=cfg, **({"add_to": add_to} if add_to else {}))
                    result["outcome"] = "TRADE_EXECUTED" if trade else STOPPED
                    if result["outcome"] == "TRADE_EXECUTED" and add_to is None:
                        result["overflow_slot"] = True
                        open_count += 1
                        logger.info(
                            f"Gate runner [{ticker}]: overflow slot {overflow_level} executed — "
                            f"score {signal['signal_score']:.4f} >= {overflow_threshold:.4f}"
                        )
            else:
                _overflow_state(result, False)          # a free slot passes overflow
                trade = wallet.execute_trade(result, signal["price"], dynamic_caps=dynamic_caps, cfg=cfg, **({"add_to": add_to} if add_to else {}))
                result["outcome"] = "TRADE_EXECUTED" if trade else STOPPED
                if result["outcome"] == "TRADE_EXECUTED" and add_to is None:
                    open_count += 1

        _write_demo(signal, result, ts, unknown)
        review_answers.keep("demo", signal, result, ts, lambda s=signal, r=result, a=add_to: wallet.would_refuse(
            s.get("sector", ""), _full_size(r, multipliers.get(s["ticker"], 1.0), cfg), s.get("price"), dynamic_caps, cfg, a))
        _log_summary(ticker, result)
    return open_count


def _evaluate(signal: dict, wallet_ctx: dict, cfg: dict,
              sector_regime: dict | None = None,
              sector_thresholds: dict | None = None,
              rotation_scores: dict | None = None,
              regime_bayes_result=None,
              ticker_signals: dict | None = None) -> dict:
    ticker       = signal["ticker"]
    sector       = signal.get("sector", "")
    signal_score = signal["signal_score"]
    # Pre-rotation tickers use the watchlist 15% discount in L3 SCORE, the bar the candidate query let them in on
    on_watchlist = signal.get("pre_rotation", False)

    signal = dict(signal)
    signal["ticker_signal"] = (ticker_signals or {}).get(ticker, {}).get("signal")

    context = build_base_context(
        signal, wallet_ctx, cfg,
        gate_history_fn=get_ticker_gate_fails,
        sector_regime=sector_regime,
        rotation_scores=rotation_scores,
        regime_bayes_result=regime_bayes_result,
    )
    chain   = evaluate_chain(ticker, sector, signal_score, context, cfg,
                             on_watchlist=on_watchlist, defer_l6_review=True,
                             sector_thresholds=sector_thresholds)
    result  = _chain_to_gate_result(signal, chain)
    # Stash L5 inputs so the serial executor can run L5 only when a slot is available.
    if chain.l6_review_pending:
        result["_l5_lock_results"] = chain.lock_results
        result["_l5_context"]      = context
    return result


def _size_in_a_weak_market(ticker: str, result: dict, most: float) -> None:
    """The share of a position the book buys while SPY is under its 50-day average, last of all sizes (R226 a, both runners).
    L1 gives the share only when SPY is under and the book's key is above 0; a book whose key is 0 was stopped there. `most`: the book's
    largest position. A figure of Claude's over it is brought down before the share is taken, or half of 20 % would be bought where half a
    position is 7.5."""
    share = result.get("market_trend_size")
    if share is None:
        return
    raw = min(result["l6_review"]["position_size_pct"], most)
    result["l6_review"]["position_size_pct"] = round(raw * share, 4)
    logger.info(f"Gate [{ticker}]: SPY under its average, {share:.0%} of the position ({raw:.4f} → {raw * share:.4f})")


def _full_size(result: dict, scale: float, cfg: dict) -> float:
    """What a yes of Claude's would have come to: the largest position, scaled as the loop scales Claude's own figure."""
    most = cfg["max_position_size"]
    share = result.get("market_trend_size")
    return min(round(most * scale, 4), most) * (1.0 if share is None else share)


def _overflow_state(result: dict, refused: bool) -> None:
    """L2 overflow's verdict on a candidate beyond l2_risk_max_positions_count (both runners' execution phase). With a slot
    free the rule does not run: the row's L2 stays open until l2_risk_max_positions_count is reached (ruling E, 2026-10-26)."""
    lock_codes.put(result.setdefault("rule_states", {}), "overflow", lock_codes.FAIL if refused else lock_codes.PASS)


def _run_l6_review_for_result(signal: dict, result: dict, cfg: dict) -> None:
    """
    Run L6 REVIEW (Claude) in the serial execution phase using stashed inputs.
    Mutates result in-place: sets outcome, lock3, l6_review_pass, claude_reasoning.
    """
    from backend.gate.l6_review import evaluate as l6_review_evaluate
    ticker       = signal["ticker"]
    sector       = signal.get("sector", "")
    lock_results = result.pop("_l5_lock_results", {})
    context      = result.pop("_l5_context", {})

    l5      = l6_review_evaluate(ticker, sector, lock_results, context,
                             confidence_min=cfg["l6_review_claude_min"])
    l5_data = l5.data                      # a verdict, or what _fail_closed says for it: decision, confidence and size stand in both

    result["l6_review"] = {
        "passed":            l5.passed,
        "decision":          l5_data["decision"],
        "confidence":        l5_data["confidence"],
        "position_size_pct": l5_data["position_size_pct"],
        # L6's own size before the Bayesian scale rewrites position_size_pct (lock labels 4b part 0, 2026-12-15);
        # None when L6 gave none, never 0.0. Stored per row as l6_review_size_pct.
        "raw_position_size_pct": l5_data.get("position_size_pct"),
        "reasoning":         l5_data.get("reasoning"),
        "room":              l5_data.get("room"),          # Claude's answer before its verdict: can the price rise as far as the book sells at?
        "asked":             l5_data.get("asked"),         # the question whole, for review_answers.keep
        "model":             l5_data.get("model"),
    }
    result["l6_review_pass"]       = int(l5.passed)
    result.setdefault("rule_states", {}).update(verdict_states(6, "claude", l5))
    result["claude_reasoning"], result["claude_confidence"] = l5_data.get("reasoning"), l5_data.get("confidence")
    result["outcome"]         = "TRADE_QUEUED" if l5.passed else STOPPED


def _chain_to_gate_result(signal: dict, chain: ChainResult) -> dict:
    """Translate ChainResult into the flat result dict expected by run() and DB writers.

    The stored codes and the pass flags (l3_score_pass = the score test, l4_sentiment_pass = L4, l5_positioning_pass = L5,
    l6_review_pass = L6) are not set here: _finalize derives them from rule_states when the row is written
    (lock_codes.codes_for, lock_codes.flags). Phase 3 part a renames the columns to the chain (l3_score_pass …;
    ruling 2026-10-28, eighth round).
    """
    lr = chain.lock_results           # keyed by chain lock
    l1 = lr.get(1)   # L1 ELIGIBILITY
    l2 = lr.get(2)   # L2 RISK's earnings step (phase 4a M2; before it these fields were in L1's data)
    l3 = lr.get(3)   # L3 SCORE      → DB l3_score_pass
    l4 = lr.get(4)   # L4 SENTIMENT  → DB l4_sentiment_pass
    l5 = lr.get(5)   # L5 POSITIONING
    l6 = lr.get(6)   # L6 REVIEW     → DB l6_review_pass

    outcome = (
        "TRADE_QUEUED"            if chain.approved    else
        "TRADE_QUEUED_PENDING_L6" if chain.l6_review_pending  else
        STOPPED
    )

    # L6 REVIEW (Claude) — backward compat with result["l6_review"]["position_size_pct"] in wallet.py
    l6_data = l6.data if l6 else {}
    _l6_reasoning = l6_data.get("reasoning") or chain.exit_reason or (l6.reason if l6 else None)
    l6_review_compat = {
        "passed":            l6.passed if l6 else False,
        "decision":          l6_data.get("decision"),
        "confidence":        l6_data.get("confidence", 0.0),
        "position_size_pct": l6_data.get("position_size_pct", 0.0),
        "raw_position_size_pct": l6_data.get("position_size_pct"),
        "reasoning":         _l6_reasoning,
        "model":             l6_data.get("model"),
    }

    # L5 POSITIONING — flatten pass_count and the two groups for _log_summary()
    l5_data   = l5.data if l5 else {}
    # l5_positioning uses "checks"; "sub_checks" is a DB-compat alias (same dict)
    l5_checks = l5_data.get("checks") or l5_data.get("sub_checks", {})
    l5_positioning_compat = None
    if l5:
        l5_positioning_compat = {
            "passed":     l5.passed,
            "score":      l5.score,
            "reason":     l5.reason,
            "pass_count": l5_data.get("pass_count", 0),
            "price_group_pass":   l5_data.get("price_group_pass"),
            "options_group_pass": l5_data.get("options_group_pass"),
            "checks":     l5_checks,
        }

    # L4 SENTIMENT data — for DB sentiment_score and l4_sentiment_summary columns
    l4_data = l4.data if l4 else {}

    # For _log_summary: show L3 SCORE if it ran, else L1 ELIGIBILITY
    l3_score_compat = l3.to_dict() if l3 else (l1.to_dict() if l1 else {"passed": False, "score": 0.0})

    return {
        "ticker":        signal["ticker"],
        "sector":        signal.get("sector", ""),
        "signal_id":     signal["id"],
        "pre_rotation":  signal.get("pre_rotation", False),
        "ticker_signal": signal.get("ticker_signal"),
        "timestamp":    datetime.now(timezone.utc).isoformat(),
        "outcome":      outcome,
        "rule_states":  dict(chain.rule_states),   # lock_codes.rule_key → verdict; L6 added by _run_l6_review_for_result
        "market_trend_size": l1.data.get("market_trend_size") if l1 else None,   # _size_in_a_weak_market
        # Named lock dicts (used by _log_summary and wallet.execute_trade)
        "l3_score":       l3_score_compat,
        "l4_sentiment":   l4.to_dict() if l4 else None,
        "l5_positioning": l5_positioning_compat,
        "l6_review":      l6_review_compat,
        # Flat DB fields (the codes and pass flags are derived from rule_states when the row is written, _finalize)
        "l5_positioning_checks": json.dumps(l5_checks) if l5 else None,
        "claude_confidence":   l6_data.get("confidence"),
        "claude_reasoning":    _l6_reasoning,
        "sentiment_score":        l4_data.get("score"),
        "l4_sentiment_summary":             l4_data.get("summary"),
        "l4_sentiment_score":  l4_data.get("score"),
        "l4_sentiment_conviction":       l4_data.get("conviction"),
        # an earnings stop keeps its reason here, as when the rule ran inside L1 (M7 retires the column's L1 name)
        "l1_eligibility_reason":  (l1.reason if (l1 and not l1.passed) else
                                   l2.reason if (l2 and not l2.passed) else None),
        "earnings_near":          int(l2.data.get("earnings_near", False)) if l2 and l2.passed else None,
        "days_to_earnings":       (l2.data.get("days_to_earnings", (l2.data.get("earnings_shadow") or {}).get("days_to_earnings"))
                                   if l2 and l2.passed else None),   # shadow mode records it too (2026-11-14)
    }


_MULTIPLIER_STATS_PATH = Path(__file__).parent.parent.parent / "data" / "bayesian_multiplier_stats.json"


def _persist_multiplier_stats(
    multipliers: dict[str, float],
    regime_bayes_result,
    evaluated: list[tuple[dict, dict]],
    runner: str = "demo",
    pre_exec_queued: int | None = None,
) -> None:
    """
    Append one cycle record to the daily Bayesian multiplier stats file.

    The file accumulates per-cycle entries within a trading day, tagged by
    runner ("demo" or "live") so the two gate runners' cycles don't get
    conflated into one signal. The audit check reads it nightly and flags
    any cycle where regime was present, ≥3 tickers were queued, but every
    multiplier was exactly 1.0 — the silent failure mode where
    ticker_allocations() returned zeros.
    """
    today = date.today().isoformat()
    queued_count    = pre_exec_queued if pre_exec_queued is not None else sum(
        1 for _, r in evaluated if r["outcome"] in ("TRADE_QUEUED", "TRADE_QUEUED_PENDING_L6")
    )
    regime_present  = regime_bayes_result is not None and bool(
        getattr(regime_bayes_result, "allocation", {})
    )
    vals      = list(multipliers.values())
    all_unity = bool(vals) and all(v == 1.0 for v in vals)
    variance  = 0.0
    if len(vals) >= 2:
        mean     = sum(vals) / len(vals)
        variance = round(sum((v - mean) ** 2 for v in vals) / len(vals), 6)

    cycle = {
        "timestamp":       datetime.now(timezone.utc).isoformat(),
        "runner":          runner,
        "regime_present":  regime_present,
        "queued_count":    queued_count,
        "multiplier_count": len(multipliers),
        "all_unity":       all_unity,
        "variance":        variance,
    }
    suspicious = regime_present and queued_count >= 3 and all_unity

    try:
        existing: dict = {}
        if _MULTIPLIER_STATS_PATH.exists():
            try:
                existing = json.loads(_MULTIPLIER_STATS_PATH.read_text())
            except (OSError, ValueError) as e:
                logger.warning(f"multiplier stats: {_MULTIPLIER_STATS_PATH.name} unreadable, started over — {e}")
                existing = {}

        if existing.get("date") != today:
            existing = {"date": today, "cycles": [], "suspicious_cycles": {"demo": 0, "live": 0}}
        if not isinstance(existing.get("suspicious_cycles"), dict):
            existing["suspicious_cycles"] = {"demo": 0, "live": 0}

        existing["cycles"].append(cycle)
        if suspicious:
            existing["suspicious_cycles"][runner] = existing["suspicious_cycles"].get(runner, 0) + 1

        _MULTIPLIER_STATS_PATH.write_text(json.dumps(existing, indent=2))
    except Exception as e:
        logger.warning(f"Gate runner: failed to persist multiplier stats: {e}")


def _compute_bayesian_multipliers(
    evaluated: list[tuple[dict, dict]],
    regime_bayes_result,
) -> dict[str, float]:
    """
    Per-ticker size multipliers from Bayesian sector allocation.

    For each sector with queued trades, distribute the sector's portfolio
    allocation proportionally by signal score via RegimeBayes.ticker_allocations().
    The multiplier is ticker_bayesian_alloc / equal_weight_baseline — tickers
    with above-average signal strength get sized up, laggards get sized down.

    Returns {} when regime_bayes_result is unavailable (multipliers default to 1.0).
    Non-qualifying sectors (allocation=0) are excluded; their trades are handled
    by dynamic_caps and the regime floor elsewhere.
    """
    if not regime_bayes_result:
        return {}

    from collections import defaultdict
    from backend.regime.regime_bayes import RegimeBayes

    sector_queued: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for signal, result in evaluated:
        if result["outcome"] in ("TRADE_QUEUED", "TRADE_QUEUED_PENDING_L6"):
            sector_queued[signal.get("sector", "")].append(
                (signal["ticker"], signal["signal_score"])
            )

    # One implementation, shared with the backtest engine (2026-10-17).
    return RegimeBayes.size_multipliers(regime_bayes_result.allocation, sector_queued)


def _mark(passed: bool | None) -> str:
    return "?" if passed is None else "✓" if passed else "✗"


def _log_summary(ticker: str, result: dict) -> None:
    l3        = result["l3_score"]
    l4        = result.get("l4_sentiment")
    l5        = result.get("l5_positioning")
    l6        = result.get("l6_review")
    outcome   = result["outcome"]

    parts = [f"L3={'✓' if l3['passed'] else '✗'}({l3['score']:.3f})"]
    if l4:
        parts.append(f"L4={'✓' if l4['passed'] else '✗'}({l4.get('score', '?')})")
    if l5:
        parts.append(f"L5={'✓' if l5['passed'] else '✗'}(price {_mark(l5.get('price_group_pass'))} "
                     f"options {_mark(l5.get('options_group_pass'))})")
    if l6:
        parts.append(f"L6={'✓' if l6['passed'] else '✗'}({l6.get('decision')} {l6.get('confidence', 0):.2f})")

    logger.info(f"Gate [{ticker}]: {' → '.join(parts)} → {outcome}")
