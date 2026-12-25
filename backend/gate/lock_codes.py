"""
gate/lock_codes.py — the one table of gate locks, their rules and the stored codes.

Lock labels (vault raw/notes/2026-10/2026-10-24-apex-lock-labels-scope.md and the phase 2 scope note; chain
approved by Niclas 2026-10-24: "Kedjan ser bra ut. Godkänd."):

    L0 PORTFOLIO → L1 ELIGIBILITY → L2 RISK → L3 SCORE → L4 SENTIMENT → L5 POSITIONING → L6 REVIEW

What each lock owns is the approved chain's table, amended 2026-10-26 ("flytta makro till l1": the macro
calendar is market state like VIX): L0 the portfolio (M4, the last stop), L1 market and sector state, VIX,
the macro calendar and whether the candidate can be bought at all (the skips, affordability), L2 ETF, earnings
and concentration (overflow, max positions, the sector cap), L3 the score, L4 what is said, L5 what is done with
money, L6 the review and the order it releases.

Every outcome is owned by a lock (Niclas 2026-10-28: "alla utfall måste ägas av ett lås"). A row records every
rule that ran on it with its verdict (`rule_states`, keyed by `rule_key`), and its stop is the first failing
rule in chain order (`stop_of`). The stored codes are derived from that by `codes_for`:
  - gate_decision: the owner's lock code (`FILTERED_L1_ELIGIBILITY` …), TRADE_EXECUTED, or FILTERED_UNKNOWN;
  - stop_code: "FILTERED_" + the rule key (`FILTERED_L1_ELIGIBILITY_COOLOFF` …), the same for the other two.
FILTERED_UNKNOWN is the one outcome without an owner: no registered rule failed. It is mailed when written.

Until phases 4b and 4c a lock's rules run in several places: L2's earnings rules are its own step right after L1 (phase
4a M2, 2026-11-28), but its ETF re-test runs after L5 (4c), overflow and the sector cap at execution (4b). So a code
names the owner, and how far the row got is the pass flags (FLAG_RULES; NULL where the lock did not run, ruling D) and `rule_states`.

One numbering since phase 3: "L0".."L6" and the names here are the chain, and every module, LockResult.lock_id
and lock_results key carries it (the module numbers, chain.py's exit_lock and MODULE_TO_CHAIN retired 2026-11-01).
The stored codes before the 2026-10-31 migration are LEGACY_CODES, read only by the history classifier, the
migration and archived producers (T7) through the migration record.
"""
from __future__ import annotations

import functools
import json
from dataclasses import dataclass

# The approved chain: number → (name, what it reads, the modules that run its rules today).
LOCKS: dict[int, tuple[str, str, str]] = {
    0: ("PORTFOLIO",   "portfolio stop rules (M4), cycle level",         "backend/gate/l0_portfolio.py"),
    1: ("ELIGIBILITY", "market and sector state, macro calendar",         "backend/gate/l1_eligibility.py, chain.py, gate_runner*.py"),
    2: ("RISK",        "ETF, earnings, concentration, overflow",          "backend/gate/l2_risk.py, gate_runner*.py"),
    3: ("SCORE",       "price and volume score",                          "backend/gate/l3_score.py"),
    4: ("SENTIMENT",   "what is said: analysts, news, social",            "backend/gate/l4_sentiment.py"),
    5: ("POSITIONING", "what is done with money: options, accumulation",  "backend/gate/l5_positioning.py"),
    6: ("REVIEW",      "judgement over the whole candidate",              "backend/gate/l6_review.py, gate_runner*.py"),
}

TRADE_EXECUTED = "TRADE_EXECUTED"
UNKNOWN = "FILTERED_UNKNOWN"
BOOKS = ("live", "demo")

# The codes stored before phase 2's migration (2026-10-31). No writer emits them; a CHECK flags one on a new row,
# and a test refuses any reader outside the legacy readers that names one.
LEGACY_CODES: tuple[str, ...] = (
    "SKIPPED_BLOCKLIST", "SKIPPED_OPEN", "SKIPPED_COOLOFF", "FILTERED_ELIGIBILITY", "FILTERED_L1", "FILTERED_L2",
    "FILTERED_LEADING", "FILTERED_ETF_PENALTY", "FILTERED_OVERFLOW_QUANT", "FILTERED_L3", "TRADE_REJECTED",
    "TRADE_FAILED", "FILTERED_MACRO",
)


def lock_code(n: int) -> str:
    """"FILTERED_L2_RISK": the gate_decision code of chain lock n (ruling B, 2026-10-26)."""
    return f"FILTERED_L{n}_{LOCKS[n][0]}"


def lock_label(n: int) -> str:
    """"L2 · Risk": the chain name of lock n, as every surface shows it."""
    return f"L{n} · {LOCKS[n][0].capitalize()}"


def sql_in(codes: tuple[str, ...]) -> str:
    """`'A', 'B'` for an IN (...) clause; codes are module constants, never user input."""
    return ", ".join(f"'{c}'" for c in codes)


@dataclass(frozen=True)
class Rule:
    owner: int                        # the chain lock that owns the stop
    name: str
    emitted_as: tuple[str, ...] = ()  # the code's own identifiers for it (fail_type, outcome_reason)
    config_keys: tuple[str, ...] = ()
    source: str = ""
    cooloff: bool = False             # a stop by this rule cools the ticker (db's cooloff query)
    history_only: bool = False        # written only by the history migration; a CHECK refuses it on new rows
    books: tuple[str, ...] = BOOKS    # the books that run it
    check: bool = True                # a check that passes or fails; False for a failure mode (unavailable,
                                      # broker_error), which appears only as a fail
    optional: bool = False            # runs only on some rows of its book (demo's l2_risk_max_positions_count, not on an
                                      # overflow slot), so a lock can show ✓ without it
    since: str = ""                   # the first session the rule could stop at its current place (the move's date, not
                                      # its first stop: a rule that has stopped no row keeps it), set only where a change
                                      # added or moved stops (R070); the weekly reference marks and nets it while the date
                                      # lies inside its window. tests/test_rule_placements.py fails a move without it.
    split_from: str = ""              # the rule whose stops this one took over by a rename or split (R070): the weekly
                                      # reference sums the two instead of netting
    counted: str = ""                 # the gate_cycles column that counts its stops per sector, for a rule that stops
                                      # before any row is written: a reader of rows alone sees a rule that never fires


# The rules within each lock (phase 2, ruling B 2026-10-26: stop_code = the lock's code + "_" + rule).
# Every rule name exists here once; the writers, the readers, the history classifier and the CHECKs read it,
# so a stop_code parses back to its owner and rule (parse_stop_code) and a writer's identifier maps to
# one rule (rule_for) (Niclas 2026-10-28: "konsekvent och kan härledas överallt där det används").
# A name is the code's own word for the check that stopped the row: the identifier it already emits
# (l1_eligibility's fail_type, the runners' outcome_reason) where there is one, else the check itself:
# the module whose check it is (leading, claude) or what it tests (threshold, grok's verdict).
# `unavailable` is a source that did not answer, failing closed; `_inferred` exists only in history (ruling F).
# Cooloff keeps the set db.py selected before phase 2 ({FILTERED_L2, FILTERED_L3}, ruling 6 2026-10-24):
# every L4 and L6 decision and the drawdown guard, which shared FILTERED_L3; not a broker error (TRADE_FAILED).
# Within a lock the rules are listed in the order they run, which stop_of reads when two fail on one row: the last
# stop, then M4's drawdown before its loss cap and expectancy (l0_portfolio.evaluate); position open
# before cooloff (the runners' skip label), gate cooloff before exit cooloff (ruling 2026-10-29), and exit cooloff
# before its win window.
RULES: tuple[Rule, ...] = (
    # The last stop (R242 c, Niclas 2026-12-24), first since its measure is the highest the account has had and the whole cycle's. Rows of
    # before 2026-12-28 carry it as the chain's stop of one name, after L5, from the starting balance (the reason ends
    # '(mechanical pre-L5 guard)'); no row holds it with another of L0's failed, so its place in this list changes no stop in history.
    Rule(0, "drawdown_guard", ("drawdown_guard",), ("l0_portfolio_drawdown_guard_max",), cooloff=True, since="2026-12-28",
         source="l0_portfolio.HALT_GUARD: realised equity off the highest the account has had, lifted by a person alone (both books, cycle level)"),
    # since 2026-11-23: M4 entered the demo book (R067 a, built 2026-11-21); live's stops are unchanged since 10-24.
    Rule(0, "halt_m4_drawdown", ("halt_m4_drawdown",), since="2026-11-23",
         source="M4 rule 1, l0_portfolio.HALT_DRAWDOWN: realised equity off its peak (both books, cycle level)"),
    # No config key since 2026-11-21 (R111 a): l0_portfolio_loss_cap_max is L0's dollar product on each runner's cfg
    # and the backtest engines' parameter name, not a value either config file holds.
    # Demo before 2026-11-23 ran it as wallet.execute_trade's fixed-dollar cap, at execution only, so demo rows before
    # then carry it on executed rows alone (29772, 30035: passes, not stops; tests/fixtures/rule_placements.json). It
    # has stopped no row in either book (measured 2026-12-14); since marks the move to M4, not a first stop.
    Rule(0, "loss_cap", ("loss_cap",), since="2026-11-23",
         source="M4 rule 2, l0_portfolio.HALT_LOSS_CAP: day loss against a share of equity (both books, cycle level)"),
    Rule(0, "halt_m4_expectancy", ("halt_m4_expectancy",), since="2026-11-23",
         source="M4 rule 3, l0_portfolio.HALT_EXPECTANCY: the trailing sample's expectancy (both books, cycle level)"),
    Rule(1, "blocklist", ("blocklist",), books=("live",),
         source="gate_runner_live: the live blocklist, before the chain; the verdict from l1_eligibility.pre_chain_states since phase 4a M4 (i), 2026-11-28"),
    # count: the open trades a name may hold. Over 1 (demo only, S23) a name held since an earlier day passes at or under what was paid.
    Rule(1, "position_open", ("position_open",), ("l1_eligibility_position_open_count",),
         source="both runners before the chain, and the execution re-check (gate_runner_live, wallet); the verdict from l1_eligibility.pre_chain_states since phase 4a M4 (i), 2026-11-28"),
    Rule(1, "cooloff", ("cooloff",), ("l1_eligibility_cooloff_hours",),
         "both runners, before the chain: a recent L4/L6 stop (the gate cooloff; before 2026-10-31 SKIPPED_COOLOFF "
         "also held the exit cooloff); the verdict from l1_eligibility.pre_chain_states since phase 4a M4 (i), 2026-11-28"),
    Rule(1, "exit_cooloff", ("exit_cooloff",), ("l1_eligibility_exit_cooloff_hours",),
         "both runners, before the chain: the ticker's own recent exit other than a TP/TSL win "
         "(db.get_recently_exited_*tickers; until phase 3 it also held the win window, as history rows do); the verdict from l1_eligibility.pre_chain_states since phase 4a M4 (i), 2026-11-28"),
    # since: phase 3 merged 11-07 (d357cfd); first rows 2026-11-09 in both books.
    Rule(1, "exit_cooloff_win", ("exit_cooloff_win",), ("l1_eligibility_exit_cooloff_win_hours",),
         "both runners, before the chain: the ticker's own recent TP/TSL win (its own rule from phase 3, Niclas "
         "2026-10-31: \"egen regel låter mer konsekvent\"; history before it is under exit_cooloff); the verdict from l1_eligibility.pre_chain_states since phase 4a M4 (i), 2026-11-28",
         since="2026-11-09", split_from="exit_cooloff"),
    Rule(1, "regime", ("regime", "excluded_sector", "regime_unavailable", "below_leaderboard_cutoff", "regime_floor"),
         ("l1_eligibility_regime_on",),
         "l1_eligibility fail_type: the regime module's verdict on the sector; passes in a book whose key is off (R225 a)"),
    Rule(1, "vix", ("vix",), ("l1_eligibility_vix_max",), "l1_eligibility fail_type"),
    # since: Niclas 2026-12-16 ("A på alla, bara spy"), first session at the backend's restart that day. The average's length is
    # one value for both books, MARKET_TREND_SMA_DAYS in l1_eligibility (PARAMETERS.json); fails closed when unread. What a
    # book does under it is its key's: 0 stops the entry, a share buys that much of a full position (R226 a).
    Rule(1, "market_trend", ("market_trend",), ("l1_eligibility_market_trend_size",), since="2026-12-16",
         source="l1_eligibility fail_type: SPY's last completed close under its 50-day average, or SPY unreadable"),
    Rule(1, "macro_event", ("macro_event",), ("l1_eligibility_macro_event_days",), "l1_eligibility fail_type"),
    Rule(1, "macro_pre_event", ("macro_pre_event",), ("l1_eligibility_macro_pre_event_penalty",),
         "l1_eligibility data key; the penalty bites at the score re-test (chain.py)"),
    # since: phases 1-2 merged 10-31 (848f052) and moved it before the chain; live had 11 rows at execution
    # (LLY 10-12..10-16), then 19 on 11-02 and 486 in two weeks (W45 read, R070).
    Rule(1, "notional_too_small", ("notional_too_small",),
         source="the order cannot buy: before the chain on the largest possible notional, and at execution "
                "(live < $10 or no whole share, demo < $50); the verdict from l1_eligibility.affordability since phase 4a M4 (i), 2026-11-28", since="2026-11-02"),
    Rule(1, "price_missing", ("price_missing",), source="before the chain and at execution: no price; the verdict from l1_eligibility.affordability since phase 4a M4 (i), 2026-11-28"),
    # since: E1 built 2026-11-28 (Saturday order, R102 d; riktning 2026-11-27: only the open-order read, fail closed);
    # the first session it can stop is Monday 2026-11-30. Last in L1: it runs at the submit, after every other check.
    Rule(1, "broker_holds", ("broker_holds",), cooloff=True, books=("live",), optional=True, since="2026-11-30",
         source="gate_runner_live._submit_entry: an open order for the ticker at Alpaca before the entry is submitted "
                "(an accepted but unfilled order the serial phase's positions cannot see); refused and cooled"),
    Rule(1, "broker_read_failed", ("broker_read_failed",), check=False, books=("live",), since="2026-11-30",
         source="gate_runner_live._submit_entry: the open-order read raised, so the entry is refused (fail closed) "
                "and tried at the next cycle, not cooled"),
    Rule(2, "earnings", ("earnings",), ("l2_risk_earnings_days",),
         "l2_risk.earnings_lock, the chain's step right after L1 ELIGIBILITY (phase 4a M2, 2026-11-28; inside "
         "l1_eligibility before, as its last rule)"),
    Rule(2, "earnings_near", ("earnings_near_penalty",), ("l2_risk_earnings_near_days", "l2_risk_earnings_near_penalty"),
         "l2_risk.earnings_lock data key; the penalty bites at the score re-test (chain.py); never fired"),
    Rule(2, "etf", config_keys=("l2_risk_etf_penalty", "l2_risk_etf_floor"),
         source="l2_risk.check_etf, called by chain.py after L5 (FILTERED_ETF_PENALTY before 2026-10-31)"),
    Rule(2, "overflow", ("overflow",), ("l2_risk_overflow_step",),
         "gate_runner*.py execution phase: a position beyond l2_risk_max_positions_count needs the escalated score; a free slot "
         "passes"),
    Rule(2, "max_positions", ("max_positions",), ("l2_risk_max_positions_count",), books=("demo",), optional=True,
         source="wallet.execute_trade: demo max positions without an overflow slot"),
    Rule(2, "sector_cap", ("sector_cap",), ("l2_risk_sector_cap_max",),
         "execution phase: gate_runner_live, wallet.execute_trade"),
    # since: phase 4b M6 (R193 a). The rule has stopped no row since 2026-06-11, when the candidate query took its test;
    # from this session its stops are counted there, per sector on the cycle's row, so the funnel's L3 is no longer 0.
    # on: off (demo only, S29) every fresh name is a candidate, and the day's order (backend/entry_order.py) decides who is asked.
    Rule(3, "threshold", config_keys=("l3_score_threshold_min", "l3_score_threshold_on"), since="2026-12-23", counted="l3_score_threshold_refused",
         source="db.get_l3_score_candidates: a fresh, tradable ticker under its sector's bar (l3_score.bar), counted "
                "per sector on gate_cycles.l3_score_threshold_refused, no row per ticker; one that reaches the chain "
                "raises (chain.py, ScoreUnderBar)"),
    Rule(4, "grok", config_keys=("l4_sentiment_grok_min",), cooloff=True,
         source="l4_sentiment: Grok's verdict (score at or below the minimum, or low conviction)"),
    Rule(4, "unavailable", cooloff=True, check=False,
         source="l4_sentiment 'Grok API unavailable — failing closed'"),
    Rule(4, "unavailable_inferred", cooloff=True, history_only=True, check=False,
         source="history: no summary and no reason"),
    # price: false (demo only, S29) the price group is recorded and does not judge.
    Rule(5, "leading", config_keys=("l5_positioning_leading_mode", "l5_positioning_leading_price"),
         source="l5_positioning: the leading-indicator checks (price and options groups; 2 of 4 before 2026-06-03)"),
    Rule(5, "unavailable", check=False,
         source="l5_positioning: a data error decided the failing group (price check error, or no options data "
                "with a fetch error)"),
    Rule(6, "claude", config_keys=("l6_review_claude_min",), cooloff=True,
         source="l6_review: Claude's decision (HOLD, or confidence below the minimum)"),
    Rule(6, "unavailable", cooloff=True, check=False, source="l6_review L5_UNAVAILABLE_PREFIX"),
    Rule(6, "unavailable_inferred", cooloff=True, history_only=True, check=False,
         source="history: no reasoning before ba12aa2 (2026-09-18)"),
    Rule(6, "broker_error", ("broker_error",), check=False, books=("live",),     # live-only: found by M9, 2026-11-21
         source="gate_runner_live: the broker refused the approved order"),
    Rule(6, "broker_unknown", ("broker_unknown",), check=False, cooloff=True, books=("live",),
         source="gate_runner_live: the submit raised and the readback by client order id failed too, so whether the order "
                "stands is unknown; fail closed and cooled until reconciled (2026-11-14, order item 7c)"),
)

# The pass flag columns (names until phase 3 part a) and the rules each one summarises: 1 when they passed, 0 when
# one failed, NULL when none ran (ruling D). l3_score_pass is the score test as run, so the two penalties that bite
# at it count; l6_review_pass is Claude's decision, so a broker error after an approval leaves it 1. These are the
# values the columns held before phase 2, minus the 0s for locks that never ran.
FLAG_RULES: dict[str, tuple[tuple[int, str], ...]] = {
    "l3_score_pass":        ((3, "threshold"), (1, "macro_pre_event"), (2, "earnings_near")),
    "l4_sentiment_pass":        ((4, "grok"), (4, "unavailable"), (4, "unavailable_inferred")),
    "l5_positioning_pass": ((5, "leading"), (5, "unavailable")),
    "l6_review_pass":        ((6, "claude"), (6, "unavailable"), (6, "unavailable_inferred")),
}
# The lock each flag column belongs to (the history migration's run-order check reads it).
FLAG_COLUMNS: dict[int, str] = {3: "l3_score_pass", 4: "l4_sentiment_pass", 5: "l5_positioning_pass", 6: "l6_review_pass"}

# A row's rule_states: every rule that ran on it, by rule_key, with its verdict (Niclas 2026-10-29: "Kedjan
# anger ägare och regel för varje stopp, men även för varje pass"). A rule that did not run is absent.
# NO_DATA: the rule ran without its input and let the row through (VIX unreadable, no earnings date), which a
# pass would hide; Terminal shows it N/A (Niclas 2026-10-29: "ett tillfälligt tredje läge").
PASS, FAIL, NO_DATA = "pass", "fail", "no_data"
_ORDER: dict[tuple[int, str], int] = {(r.owner, r.name): i for i, r in enumerate(RULES)}
_BY_KEY: dict[tuple[int, str], Rule] = {(r.owner, r.name): r for r in RULES}


def owner_code(owner: int) -> str:
    return lock_code(owner)


def rule_key(owner: int, rule: str) -> str:
    """"L1_ELIGIBILITY_MACRO_EVENT": a registered rule's one name. rule_states keys are this, and a stop_code is
    "FILTERED_" + this (ruling B), so a rule is spelled once wherever it is used."""
    if (owner, rule) not in _ORDER:
        raise KeyError(f"no rule {rule!r} under {owner!r} in lock_codes.RULES")
    return f"L{owner}_{LOCKS[owner][0]}_{rule.upper()}"


def parse_rule_key(key: str) -> tuple[int, str]:
    """(owner, rule) of a rule_key: the inverse of rule_key, through the register."""
    for r in RULES:
        if key == f"L{r.owner}_{LOCKS[r.owner][0]}_{r.name.upper()}":
            return r.owner, r.name
    raise KeyError(f"not a registered rule_key: {key!r}")


def stop_code(owner: int, rule: str) -> str:
    """"FILTERED_L1_ELIGIBILITY_MACRO_EVENT": the owner's code + "_" + a registered rule (ruling B)."""
    return "FILTERED_" + rule_key(owner, rule)


def parse_stop_code(code: str) -> tuple[int, str]:
    """(owner, rule) of a stop_code: the inverse of stop_code, through the register. UNKNOWN has no owner."""
    if not code.startswith("FILTERED_"):
        raise KeyError(f"not a registered stop_code: {code!r}")
    try:
        return parse_rule_key(code[len("FILTERED_"):])
    except KeyError:
        raise KeyError(f"not a registered stop_code: {code!r}") from None


def rule_for(emitted: str) -> Rule:
    """The rule a writer's own identifier belongs to (fail_type, or outcome_reason before ':').
    Identifiers are unique across the register (pinned by a test), so the identifier alone gives the owner."""
    key = emitted.split(":", 1)[0]
    for r in RULES:
        if key in r.emitted_as:
            return r
    raise KeyError(f"{emitted!r} is not an identifier of any rule in lock_codes.RULES")


def put(states: dict[str, str], ident: str, verdict: str) -> bool:
    """Record a writer's identifier (fail_type, outcome_reason) with its verdict under its rule's key. False when
    the identifier is in no rule: nothing is recorded, so the row's stop is unknown rather than guessed."""
    try:
        r = rule_for(ident)
    except KeyError:
        return False
    states[rule_key(r.owner, r.name)] = verdict
    return True


def stop_of(states: dict[str, str]) -> tuple[int, str] | None:
    """The rule that owns a row's stop: its first FAIL in chain order, by lock and then register order (ruling
    2026-10-28: "macro slår till först, L1, så den regeln gäller först"; when gate and exit cooloff both hold,
    cooloff). None when nothing failed. Writers and readers both take the stop from here."""
    fails = [parse_rule_key(k) for k, v in states.items() if v == FAIL]
    return min(fails, key=lambda f: (f[0], _ORDER[f])) if fails else None


def codes_for(states: dict[str, str], executed: bool) -> tuple[str, str]:
    """(gate_decision, stop_code) of a row, the one derivation every writer uses: TRADE_EXECUTED for an order
    placed, else the stop's owner code and stop_code, else FILTERED_UNKNOWN (no registered rule failed)."""
    if executed:
        return TRADE_EXECUTED, TRADE_EXECUTED
    stop = stop_of(states)
    if stop is None:
        return UNKNOWN, UNKNOWN
    return lock_code(stop[0]), stop_code(*stop)


def flags(states: dict[str, str]) -> dict[str, int | None]:
    """The four pass flag columns from rule_states (FLAG_RULES)."""
    out: dict[str, int | None] = {}
    for col, rules in FLAG_RULES.items():
        seen = [states[rule_key(o, r)] for o, r in rules if rule_key(o, r) in states]
        out[col] = None if not seen else 0 if FAIL in seen else 1
    return out


COOLOFF_STOPS: tuple[str, ...] = tuple(stop_code(r.owner, r.name) for r in RULES if r.cooloff)
HISTORY_ONLY_STOPS: tuple[str, ...] = tuple(stop_code(r.owner, r.name) for r in RULES if r.history_only)
# The L1 rules a candidate can be stopped by before any chain lock runs: a stop by one of them with no pass flag
# set is a skip (it carries no judgement on the candidate; Claude's gate history leaves it out).
SKIP_RULES: tuple[str, ...] = tuple(stop_code(1, n) for n in
                                    ("blocklist", "position_open", "cooloff", "exit_cooloff",
                                     "exit_cooloff_win", "notional_too_small", "price_missing"))


def is_skip(row: dict) -> bool:
    """A row stopped before any chain lock ran by one of SKIP_RULES."""
    return row.get("stop_code") in SKIP_RULES and all(row.get(c) is None for c in FLAG_RULES)


def skip_sql() -> str:
    """is_skip as an SQL predicate over a gate table's columns (the same constants)."""
    return f"(stop_code IN ({sql_in(SKIP_RULES)}) AND " + " AND ".join(f"{c} IS NULL" for c in FLAG_RULES) + ")"


def expected_checks(lock: int, book: str) -> tuple[str, ...]:
    """The rule keys a lock's ✓ needs on a row of `book`: its checks that the book runs on every row."""
    return tuple(rule_key(r.owner, r.name) for r in RULES
                 if r.owner == lock and r.check and not r.history_only and not r.optional and book in r.books)


def lock_marks(states: dict[str, str], book: str, exempt: frozenset[str] = frozenset()) -> list[str | None]:
    """One mark per lock L0..L6 for a row (Terminal, ruling 2026-10-28: one ✗ per stopped row, in its owner's
    column). "fail" in the stop owner's column; "n/a" when a rule of the lock ran without its input; "pass" when
    every check the book runs passed; "partial" when some ran and others not yet (until phases 4b and 4c a lock's
    rules run in several places) or another lock's stop ended the row; None when no rule of the lock ran."""
    stop = stop_of(states)
    out: list[str | None] = []
    for n in sorted(LOCKS):
        mine = {k: v for k, v in states.items() if parse_rule_key(k)[0] == n}
        if stop is not None and stop[0] == n:
            out.append("fail")
        elif not mine:
            out.append(None)
        elif NO_DATA in mine.values():
            out.append("n/a")
        elif all(mine.get(k) == PASS for k in expected_checks(n, book) if k not in exempt) and FAIL not in mine.values():
            out.append("pass")
        else:
            out.append("partial")
    return out


def badge(row: dict) -> str:
    """The Terminal's outcome pill: the rule that stopped the row ("L1 COOLOFF"), EXECUTED or UNKNOWN."""
    code = row.get("stop_code") or row.get("gate_decision")
    if code == TRADE_EXECUTED:
        return "EXECUTED"
    try:
        owner, rule = parse_stop_code(code or "")
    except KeyError:
        return "UNKNOWN" if code == UNKNOWN else (code or "")
    return f"L{owner} {rule.upper().replace('_', ' ')}"


def badge_kind(row: dict) -> str:
    code = row.get("stop_code") or row.get("gate_decision")
    if code == TRADE_EXECUTED:
        return "executed"
    if code == UNKNOWN or not (code or "").startswith("FILTERED_L"):
        return "unknown"
    return "skip" if is_skip(row) else "stop"


def reason_label(row: dict) -> str | None:
    """Whose reason the row's decision_reason column holds: Claude's once L6 ran (l6_review_pass set), otherwise the
    chain lock that stopped the row (gate_runner._chain_to_gate_result stores the stopping lock's reason). A row
    with no reason (skips, overflow before L6, affordability) gets no label."""
    if not row.get("decision_reason"):
        return None
    if row.get("l6_review_pass") is not None:
        return lock_label(6)
    try:
        return lock_label(parse_stop_code(row.get("stop_code") or "")[0])
    except KeyError:
        return None


# exit_cooloff_win became its own L1 rule at the phase 3 merge (ruled 2026-10-31: "egen regel låter mer konsekvent";
# first live start 2026-11-09). Rows written before it carry only exit_cooloff, whose verdict then covered both
# windows, and history is not re-coded (same ruling), so a row stamped before the split reads exit_cooloff's verdict
# for the win window too. Without this every earlier row that passed L1 showed ◐ (found 2026-11-07 by the surface
# replay: 93 live and 214 demo rows of the week 11-02). A later row missing the win rule still shows ◐.
EXIT_COOLOFF_WIN_SPLIT = "2026-11-08"


# A check added to a lock after a row was written is not expected on it: the row could not run it. Keyed by the rule
# and the first day rows can carry it; a row before that day without the key reads its lock without it (a row that
# has the key is read as written). Without this every older row that passed L1 shows ◐.
ADDED_CHECKS: dict[tuple[int, str], str] = {(1, "market_trend"): "2026-12-17"}


def _exempt_before_added(states: dict[str, str], ts: str | None) -> frozenset[str]:
    return frozenset(rule_key(*r) for r, day in ADDED_CHECKS.items()
                     if ts and ts < day and rule_key(*r) not in states)


def _states_before_split(states: dict[str, str], ts: str | None) -> dict[str, str]:
    exit_key, win_key = rule_key(1, "exit_cooloff"), rule_key(1, "exit_cooloff_win")
    if ts and ts < EXIT_COOLOFF_WIN_SPLIT and exit_key in states and win_key not in states:
        return {**states, win_key: states[exit_key]}
    return states


def decorate_rows(rows: list[dict], book: str) -> list[dict]:
    """Per-row lock marks, badge and reason label for the gate history endpoints (Terminal)."""
    for r in rows:
        try:
            states = json.loads(r.get("rule_states") or "{}")
        except (TypeError, ValueError):
            states = {}
        r["lock_states"] = lock_marks(_states_before_split(states, r.get("timestamp")), book,
                                      _exempt_before_added(states, r.get("timestamp")))
        r["badge"] = badge(r)
        r["badge_kind"] = badge_kind(r)
        r["reason_label"] = reason_label(r)
    return rows


# Config keys (phase 3 part a; Niclas 2026-10-31: "alla namn är konsekvent efter kodschemat ... konsekvent och lätt
# att härleda"): a rule's key is rule_key(owner, rule).lower() + "_" + one word from KEY_KINDS naming the value's kind
# (min passes at or above, max at or below, ref a frozen reference the rule compares against). LEGACY_KEYS holds the names before it. Stored forms written under them
# (a config file not yet rewritten, an archived result, a call with the old keyword) are read through upgrade_keys;
# a hash that identified something before the rename (a battery unit, a live shape) is taken over legacy_keys, so
# every archived key stays reachable.
# on: whether the book runs the rule at all; size: the share of a full position a rule leaves instead of stopping (R225 a, R226 a);
# price: whether the price half of a rule judges or is only recorded (S29).
KEY_KINDS = ("min", "max", "days", "hours", "penalty", "floor", "step", "mode", "count", "ref", "on", "size", "price")
LEGACY_KEYS: dict[str, str] = {
    "max_drawdown_pct": "l0_portfolio_drawdown_guard_max",
    "gate_cooloff_hours": "l1_eligibility_cooloff_hours",
    "exit_cooloff_hours": "l1_eligibility_exit_cooloff_hours",
    "tp_cooloff_hours": "l1_eligibility_exit_cooloff_win_hours",
    "vix_threshold": "l1_eligibility_vix_max",
    "macro_event_blackout_days": "l1_eligibility_macro_event_days",
    "macro_pre_event_penalty": "l1_eligibility_macro_pre_event_penalty",
    "macro_earnings_blackout_days": "l2_risk_earnings_days",
    "macro_earnings_near_days": "l2_risk_earnings_near_days",
    "macro_earnings_near_penalty": "l2_risk_earnings_near_penalty",
    "etf_negative_penalty": "l2_risk_etf_penalty",
    "etf_negative_floor": "l2_risk_etf_floor",
    "overflow_quant_increment": "l2_risk_overflow_step",
    "max_positions": "l2_risk_max_positions_count",
    "max_sector_exposure": "l2_risk_sector_cap_max",
    "lock1_threshold": "l3_score_threshold_min",
    "lock2_sentiment_min": "l4_sentiment_grok_min",
    "lock3_confidence_min": "l6_review_claude_min",
    "lock4_pcr_mode": "l5_positioning_leading_mode",
}
_NEW_TO_LEGACY = {v: k for k, v in LEGACY_KEYS.items()}


def config_key(owner: int, rule: str, kind: str) -> str:
    """"l1_eligibility_vix_max": the derived config key of a registered rule's value of `kind`."""
    if kind not in KEY_KINDS:
        raise ValueError(f"{kind!r} is not in KEY_KINDS")
    return f"{rule_key(owner, rule).lower()}_{kind}"


def constant_name(owner: int, rule: str, kind: str, book: str | None = None) -> str:
    """"LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX": the config.py constant of a rule's value that no book's file holds, its key in
    capitals, carrying the book's name when the value belongs to one book (Niclas 2026-11-01: "Skilj demo och live genom boknamn")."""
    name = config_key(owner, rule, kind).upper()
    return f"{book.upper()}_{name}" if book else name


def _rename(obj, names: dict[str, str]):
    if isinstance(obj, dict):
        return {names.get(k, k) if isinstance(k, str) else k: _rename(v, names) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_rename(v, names) for v in obj]
    return obj


def upgrade_keys(obj):
    """A stored form read under the derived names: every dict key in LEGACY_KEYS renamed, recursively. Where a dict
    holds both names, the derived one wins."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            new = LEGACY_KEYS.get(k, k) if isinstance(k, str) else k
            if new != k and new in obj:
                continue
            out[new] = upgrade_keys(v)
        return out
    if isinstance(obj, list):
        return [upgrade_keys(v) for v in obj]
    return obj


def legacy_keys(obj):
    """The inverse of upgrade_keys, for hashes that identified a unit or a shape before phase 3."""
    return _rename(obj, _NEW_TO_LEGACY)


def has_legacy_keys(obj) -> bool:
    if isinstance(obj, dict):
        return any(k in LEGACY_KEYS for k in obj) or any(has_legacy_keys(v) for v in obj.values())
    if isinstance(obj, list):
        return any(has_legacy_keys(v) for v in obj)
    return False


def accepts_legacy_keys(fn):
    """A function whose keywords took the derived names (the backtest engines) still takes the old keyword, so an
    archived producer's call reproduces. Both names in one call is refused."""
    @functools.wraps(fn)
    def wrapper(*args, **kw):
        for old in [k for k in kw if k in LEGACY_KEYS]:
            if LEGACY_KEYS[old] in kw:
                raise TypeError(f"{fn.__qualname__}: both {old} and {LEGACY_KEYS[old]} given")
            kw[LEGACY_KEYS[old]] = kw.pop(old)
        return fn(*args, **kw)
    return wrapper


def config_labels() -> dict[str, str]:
    """The lock label that owns each config key ("L4 · Sentiment"); Settings and Promote read it from as_api()."""
    return {k: lock_label(r.owner) for r in RULES for k in r.config_keys}


def funnel_stages(by_stop: dict[str, int]) -> list[dict]:
    """The dashboard funnel, per lock in chain order with each rule's stops, then executed and unknown (computed
    here, rendered as-is by the frontend). A code the register does not know is listed under its own name."""
    rows = []
    for n in sorted(LOCKS):
        rules = [{"rule": r.name, "stop_code": stop_code(n, r.name), "count": by_stop.get(stop_code(n, r.name), 0)}
                 for r in RULES if r.owner == n]
        rows.append({"code": lock_code(n), "label": lock_label(n), "kind": "lock", "lock": n,
                     "count": sum(x["count"] for x in rules), "rules": [x for x in rules if x["count"]]})
    rows.append({"code": TRADE_EXECUTED, "label": "Executed", "kind": "executed", "lock": None,
                 "count": by_stop.get(TRADE_EXECUTED, 0), "rules": []})
    rows.append({"code": UNKNOWN, "label": "Unknown (no rule)", "kind": "unknown", "lock": None,
                 "count": by_stop.get(UNKNOWN, 0), "rules": []})
    known = {stop_code(r.owner, r.name) for r in RULES} | {TRADE_EXECUTED, UNKNOWN}
    rows += [{"code": c, "label": c, "kind": "unregistered", "lock": None, "count": n, "rules": []}
             for c, n in sorted((c, n) for c, n in by_stop.items() if c is not None and c not in known)]
    return rows


MARKS = {"pass": "✓", "fail": "✗", "n/a": "N/A", "partial": "◐", "none": "·"}


def as_api() -> dict:
    """Served inside both gate-history responses (the funnel, Gate Activity, Settings and Promote render from
    it; the standalone /api/gate/locks had no caller and left 2026-10-31): the chain, the Terminal's lock
    columns L0–L6 and their marks, every rule with its stop code, and the config and detail labels."""
    return {
        "locks": [{"lock": n, "name": name, "reads": reads, "module": module}
                  for n, (name, reads, module) in sorted(LOCKS.items())],
        "columns": [{"lock": n, "head": f"L{n}", "label": lock_label(n), "code": lock_code(n)} for n in sorted(LOCKS)],
        "marks": MARKS,
        "rules": [{"lock": r.owner, "rule": r.name, "stop_code": stop_code(r.owner, r.name),
                   "label": f"{lock_label(r.owner)} · {r.name}", "cooloff": r.cooloff, "books": list(r.books),
                   "config_keys": list(r.config_keys)} for r in RULES],
        "config_labels": config_labels(),
        "detail_labels": {"l1_eligibility_reason": lock_label(1), "l4_sentiment_summary": lock_label(4),
                          "l5_positioning_checks": lock_label(5)},
    }
