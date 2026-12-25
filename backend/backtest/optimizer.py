"""
Apex autoresearch optimizer — mutates gate parameters in a backtest search,
keeps improvements, discards regressions.

Inspired by Karpathy's autoresearch loop but adapted for apex:
- Mutation space: L3 SCORE threshold, TP%, SL%, trailing stop, hold days,
  max positions, VIX threshold (per-run params, not sector-specific yet)
- Scoring: weighted Sharpe − drawdown penalty, with floors on win rate
  and trade frequency to prevent degenerate solutions
- Each experiment uses the fast engine (precomputed signal cache)
- Results saved to data/optimizer_results.json
- Called by scheduler.run_weekly_research after the sweep (Monday 17:00 Stockholm since
  2026-09-13); paused since 2026-11-14 (R029). The weekly report reads the results;
  nothing writes them into config, and the sweep does not read them

Usage:
    python -m backend.backtest.optimizer
    # or from scheduler:
    from backend.backtest.optimizer import run_optimizer
    run_optimizer()
"""
from __future__ import annotations

import json
from backend.json_io import write_json_atomic
import math
import random
import time
from datetime import date, timedelta
from pathlib import Path
from typing import TypedDict

from loguru import logger
from backend.gate.lock_codes import upgrade_keys

# ── Config ────────────────────────────────────────────────────────────────────

RESULTS_PATH   = Path(__file__).parent.parent.parent / "data" / "optimizer_results.json"
LOOKBACK_DAYS  = 90 * 3   # ~9 months of trading days for scoring
MIN_TRADES     = 10        # discard experiments with too few trades
MAX_EXPERIMENTS = 200      # hard cap per overnight run
TIME_BUDGET_SEC = 6 * 3600 # 6 hours max

# Scoring weights
W_SHARPE    = 0.60
W_DRAWDOWN  = 0.25   # penalty weight — higher = more drawdown aversion
W_WIN_RATE  = 0.15

# Floors — experiment is discarded if it falls below these
FLOOR_WIN_RATE     = 0.30   # minimum 30% win rate
FLOOR_TRADE_FREQ   = 8      # minimum trades over the lookback period

# Mutation bounds — agent cannot move params outside these ranges
BOUNDS = {
    "l3_score_threshold_min":  (0.50, 0.85),
    "take_profit_pct":  (0.05, 0.18),
    "stop_loss_pct":    (0.03, 0.10),
    "trailing_stop_pct": (None, None),   # None = can be disabled
    "time_stop_days":   (10, 50),
    "l2_risk_max_positions_count":    (2, 8),
    "l1_eligibility_vix_max":    (20, 40),        # None = disabled
}

# Step sizes for each param (how much a single mutation moves it)
STEPS = {
    "l3_score_threshold_min":   0.03,
    "take_profit_pct":   0.01,
    "stop_loss_pct":     0.01,
    "trailing_stop_pct": 0.01,
    "time_stop_days":    5,
    "l2_risk_max_positions_count":     1,
    "l1_eligibility_vix_max":     5,
}


class ParamSet(TypedDict):
    l3_score_threshold_min:   float
    take_profit_pct:   float
    stop_loss_pct:     float
    trailing_stop_pct: float | None
    time_stop_days:    int
    l2_risk_max_positions_count:     int
    l1_eligibility_vix_max:     float | None


class ExperimentResult(TypedDict):
    params:        ParamSet
    sharpe:        float
    max_drawdown:  float
    win_rate:      float | None
    total_trades:  int
    total_return:  float
    score:         float   # composite optimisation score
    kept:          bool


# ── Scoring function ──────────────────────────────────────────────────────────

def _composite_score(sharpe: float, max_dd: float, win_rate: float | None, n_trades: int) -> float | None:
    """
    Returns a composite score for optimisation. Higher is better.
    Returns None if the result fails floor checks (experiment discarded).
    """
    if n_trades < FLOOR_TRADE_FREQ:
        return None
    if win_rate is not None and win_rate < FLOOR_WIN_RATE:
        return None
    if not math.isfinite(sharpe):
        return None

    # Drawdown penalty: normalise max_dd (0→0 penalty, 0.5→full penalty)
    dd_penalty = min(max_dd / 0.50, 1.0)

    # Win rate contribution: normalise to 0-1 range (30%→0, 70%→1)
    wr_score = min(max((win_rate or 0.0) - 0.30, 0.0) / 0.40, 1.0)

    # Sharpe contribution: normalise (0→0, 2→1), no ceiling. The min(..., 1.0)
    # cap was lifted 2026-09-16 by the pre-registered walk-forward
    # (raw/notes/2026-09/2026-09-15-apex-optimizer-cap-walk-forward-preregistration.md):
    # on the corrected engine the uncapped arm won F2 and F3 by margin (4.10 /
    # 3.77 pp against a 1.0 pp bar) and beat the incumbent on mean-of-folds —
    # decision-table case 1. The cap had saturated at Sharpe 2 and flattened the
    # objective (09-14 finding). Limits travel with it: engine has no RegimeBayes
    # layer; CHECK 76 verified engine parity, not correctness; two rising-market
    # folds, F1 incumbent partly in-sample. This is the optimizer's objective —
    # it changes the weekly recommendation, not any live trading parameter.
    sharpe_score = max(sharpe, 0.0) / 2.0

    score = (
        W_SHARPE   * sharpe_score
        - W_DRAWDOWN * dd_penalty
        + W_WIN_RATE * wr_score
    )
    return round(score, 5)


# ── Mutation logic ────────────────────────────────────────────────────────────

def _mutate(params: ParamSet, n_mutations: int = 1) -> ParamSet:
    """
    Return a mutated copy of params. Applies n_mutations independent changes.
    Each change picks a random param and nudges it ±1 step.
    """
    import copy
    p = copy.deepcopy(params)

    mutable_keys = list(STEPS.keys())

    for _ in range(n_mutations):
        key = random.choice(mutable_keys)

        if key == "trailing_stop_pct":
            # Toggle between None and a float, or adjust if already set
            if p["trailing_stop_pct"] is None:
                p["trailing_stop_pct"] = 0.05
            elif random.random() < 0.2:
                p["trailing_stop_pct"] = None
            else:
                step = STEPS[key]
                p["trailing_stop_pct"] = round(
                    max(0.02, min(0.15, p["trailing_stop_pct"] + random.choice([-step, step]))), 3
                )

        elif key == "l1_eligibility_vix_max":
            # Toggle between None (disabled) and a value
            if p["l1_eligibility_vix_max"] is None:
                p["l1_eligibility_vix_max"] = 30.0
            elif random.random() < 0.2:
                p["l1_eligibility_vix_max"] = None
            else:
                step = STEPS[key]
                lo, hi = BOUNDS[key]
                p["l1_eligibility_vix_max"] = float(
                    max(lo, min(hi, p["l1_eligibility_vix_max"] + random.choice([-step, step])))
                )

        elif key == "l2_risk_max_positions_count":
            step = STEPS[key]
            lo, hi = BOUNDS[key]
            p["l2_risk_max_positions_count"] = int(
                max(lo, min(hi, p["l2_risk_max_positions_count"] + random.choice([-step, step])))
            )

        elif key == "time_stop_days":
            step = STEPS[key]
            lo, hi = BOUNDS[key]
            p["time_stop_days"] = int(
                max(lo, min(hi, p["time_stop_days"] + random.choice([-step, step])))
            )

        else:
            step = STEPS[key]
            lo, hi = BOUNDS[key]
            current = p[key]  # type: ignore[literal-required]
            new_val = round(max(lo, min(hi, current + random.choice([-step, step]))), 4)
            p[key] = new_val  # type: ignore[literal-required]

    return p


def _default_params() -> ParamSet:
    """Cold-start point for the search. Not the live config: TP 0.08 / hold 25
    here vs config.py 0.06 / 40 — and config already read 0.06 / 40 when this
    was written (cc2aa23). Use objective_walkforward.incumbent_params() for
    the live tunables; this set is only where a cold search begins."""
    return ParamSet(
        l3_score_threshold_min=0.70,
        take_profit_pct=0.08,
        stop_loss_pct=0.05,
        trailing_stop_pct=None,
        time_stop_days=25,
        l2_risk_max_positions_count=4,
        l1_eligibility_vix_max=None,
    )


# ── Date range ────────────────────────────────────────────────────────────────

def _date_range() -> tuple[str, str]:
    today    = date.today()
    days_back = (today.weekday() - 4) % 7   # roll to Friday
    end   = today - timedelta(days=days_back)
    start = end - timedelta(days=LOOKBACK_DAYS)
    return start.isoformat(), end.isoformat()


# ── Run-to-run noise floor ────────────────────────────────────────────────────
#
# Measured 2026-11-08 (scripts/noise_floor_runs.py; vault
# raw/notes/2026-11/2026-11-08-apex-noise-floor-remeasured.md): six cold-start
# runs (warm_start=False, seeds 0-5, 200 experiments each) on identical data:
# window 2026-02-09 → 2026-11-06, one precompute cache, the same start score
# -0.0097 in all six; rerun with the same seeds reproduced every score. Best
# scores 0.5447, 0.5447, 0.6361, 0.6315, 0.6428, 0.7208 → mean 0.620, σ 0.067
# (sample), range 0.176. Kept 4/4/2/5/5/6 → 4.3 ± 1.4.
#
# A new floor, not the 09-14 floor grown: the window, the engine (signal-code
# hash) and the roster all differ from the 2026-09-14 measurement (σ 0.032,
# threshold 0.09 on 2025-12-15 → 2026-09-11), so the two are not comparable.
#
# Threshold, two routes: (a) observed range 0.176; (b) the difference of two
# independent runs has σ√2 ≈ 0.095, so a 2σ band on a run-to-run comparison is
# 0.189. The larger, 0.19. A week-over-week move in the best score below
# NOISE_FLOOR["threshold"] is not distinguishable from search noise and the
# weekly report says so.
#
# Discarded experiments (_evaluate returned None), per run 0/15/1/46/2/13 = 77:
# every one failed FLOOR_WIN_RATE (no exception, no other floor), and every one
# had stop_loss_pct 0.03-0.04. The win-rate floor censors the tight-stop corner
# of the space by design; a run that wanders there spends experiments on it
# (run 3: 46 of 200). Cause known, not a silent failure.
#
# Equivalent levels: l1_eligibility_vix_max 35, 40 and None give the same trades
# on this window (VIX close max 31.05 on 2026-03-27, 0 days above 35), which is
# why runs 0 and 1 tied at 0.5447 with only that parameter different. 20/25/30
# do bind. Collapse levels above the window's VIX max before the next
# measurement (INDEX); a removal of the whole dimension would drop live levels.
#
# Validity: the floor is a property of this composite, on this window, on
# this engine. It is tied to a hash of _composite_score's source, the weights,
# the floors, LOOKBACK_DAYS, and (since 2026-09-16) the signal-code hash from
# engine_fast. If any change, noise_floor_valid() returns False and the report
# renders the floor as stale until it is re-measured (scripts/noise_floor_runs.py,
# then update this block). The roster the runs used (103 tickers, hash below) is
# recorded but is NOT in the validity key: whether a roster change invalidates
# the floor is an open decision (apex-moc {OT-apex-041}, INDEX), kept out of this
# measurement on purpose. A stored number without its validity condition is
# exactly the stale-fact shape this codebase keeps digging out.
NOISE_FLOOR = {
    "measured":  "2026-12-07",
    "n_runs":    20,
    "start":     "warm",            # every run from data/optimizer_results.json's best params, as the weekly series
    "mean":      0.723,
    "sigma":     0.153,
    "range":     0.554,
    "threshold": 0.43,              # 2σ√2 alone (route two_sigma)
    "threshold_route": "two_sigma",
    "kept_mean": 5.3,
    "kept_sigma": 2.9,
    "discarded": [0] * 20,
    "roster": {"n_tickers": 103, "hash": "6fa09571"},   # scripts/noise_floor_runs.py roster(); not in the key
    "objective_hash": "3ed47199",   # set by _objective_hash() at measurement time; re-keyed 2026-12-14, 2026-12-15 x2, 2026-12-20, 2026-12-23 x2, 2026-12-25 (below)
}
# Re-keyed 2026-12-25 without a re-measurement (d8aaa67f -> 3ed47199): engine_fast's seven defaults moved from backend/config.py to
# backtest/historical.py under names that say what they are (M12). Names alone: the module's AST with the new names mapped back and the
# two import statements joined equals 106cc90's, and each of the seven values is the same (both compared 2026-12-25).
# Re-keyed 2026-12-23 a second time without a re-measurement (7e07714e -> d8aaa67f): engine_fast._download_all asks unread.refuse()
# first (R231 a: no test reads prices from 2026-12-28 on before 2027-03-29). It raises or does nothing, and no run it lets through differs.
# Re-keyed 2026-12-23 without a re-measurement (544c137f -> 7e07714e): engine_fast gained S23's add_to_held, None by default
# (PRODUCTION_GAP row 44), and counts its places in names instead of trades, which are the same number while no name is held
# twice. The optimizer never sets it. Measured: 35 synthetic runs (five price draws; defaults, the golden's arguments, two and
# three places, no loss cap, the regime layer, the drawdown halt), 1,507 trades, on the parent engine (b328441) and this one:
# final balance, trade log and equity curve byte-identical in all 35.
# Re-keyed 2026-12-20 without a re-measurement (b395fa1a -> 544c137f): engine_fast gained L0's M4 drawdown halt behind
# l0_portfolio_halt_m4_drawdown=None (Niclas 2026-12-20, PRODUCTION_GAP row 33). The optimizer never sets it, so the
# branch never runs; two float additions on a realised-equity tally decide nothing. Measured: three synthetic runs
# (default, regime off, no loss cap) on the parent engine and this one give byte-identical results (final balance, trade
# log, equity curve). This is logic behind an off switch, not a no-logic change: the re-key rests on that measurement.
# Re-keyed 2026-12-15 a second time (d549fd9e -> b395fa1a): the engine defaults row added a counter call to each cache
# builder's except branch (_handled); every fill and skip is unchanged, so no run can differ.
# Re-keyed 2026-12-15 without a re-measurement (2eae53ca -> d549fd9e): ratchet round 6 made engine_fast._download_all
# read _SIGNAL_CACHE_DIR instead of building the same path locally (and dropped two local imports the module already
# has). The two paths are equal (evaluated 2026-12-15), and the cache directory decides no value, so no run can differ.
# Re-keyed 2026-12-14 without a re-measurement (32d854b2 -> 2eae53ca): R176's definition role removed engine_fast's dead
# `SECTORS` import (config.SECTORS is gone), which changes the file's bytes and so the signal-code hash. The ASTs of
# engine_fast before (0015bbc) and after are identical apart from that import name (compared 2026-12-14), so no run can
# differ; a re-key is not a re-measurement and holds only for a change with no logic (the 12-07 note below). The
# persisted signal cache is keyed on the same hash and rebuilds once on its next run.
# Re-measured 2026-12-07 a second time, after R179 (b) changed engine_fast (row 35), by the method Niclas directed the
# same day: 20 seeds, warm-started as the weekly series is (each from the series' last best params, frozen; start
# score 0.4169 in all 20), threshold 2σ√2 alone, since the range only grows with the number of runs and the difference
# of two independent runs has spread σ√2. Controls OK (hash 32d854b2 unchanged across runs, 0 discarded = 0 traced).
# Result: σ 0.153, threshold 0.43 (range 0.554). Warm starts do not narrow it: two of 20 runs never improved on the
# start in 200 experiments (0.4169), five reached 0.90-0.97. So the optimizer's best score itself moves this much
# between runs on identical data, and a week-over-week move below 0.43 is not distinguishable from search noise.
# Output /home/promenix/apex-battery/noise-floor-warm-2026-12-07/summary.json (producer a4c25f5).
# The cold measurement of earlier the same day (below) is kept as history.
# Re-measured 2026-12-07 (was 0.19 / σ 0.067 from 2026-11-08, hash f1655df1): the engine fix of PRODUCTION_GAP rows
# 36, 37 and 39 changes every run (time stop on NYSE sessions, sector exposure over the starting balance, stop fills
# floored at the bar's low), so a re-key without a measurement would not hold. Six cold starts, seeds 0-5, 200
# experiments each, window 2026-03-09 -> 2026-12-04, same start score 0.03158 in all six, hash unchanged across the
# runs, Nones traced = discarded (CONTROL OK); output /home/promenix/apex-battery/noise-floor-2026-12-07/summary.json.
# The producer block names 04172f5; the tree measured was that commit plus the uncommitted rows 38/39 and coverage
# census diff, committed next as one change (the hash 5adf09be is that tree's engine_fast). The threshold more than
# doubled; run 3 (seed 3, best 0.228, 22 of 200 discarded on the win-rate floor) is most of the range, and without
# it the range is 0.109. Range is the larger route (0.414 against 2σ√2 0.411). Read in vault
# raw/notes/2026-12/2026-12-07-apex-engine-fix-rows-36-39-and-the-coverage-census.md.
# Re-keyed 2026-11-29 without a new measurement (was 100bdeeb): engine_fast.py gained M5 (A)'s point-in-time masks
# (R156). Every changed logic line sits under `universe is not None` (the candidate pool, the regime timeline), which the
# optimizer never sets (no 'universe' in this file); unset, the run is the parent's plus a "universe" field in the
# result and the timeline: tests/test_engine_flag_off_parity.py's golden passed on the same tree (suite 2026-11-29).
# Re-keyed 2026-11-28 without a new measurement (was fc2b203e): engine_fast.py's earnings path moved to
# earnings_source.py (an explicit row limit, holes marked; PRODUCTION_GAP row 8). Every changed line sits under
# `earnings_filter_days is not None`, which the optimizer never sets (no 'earnings' in this file); with it unset the
# run is the parent's: tests/test_engine_flag_off_parity.py's golden passed on the same tree (suite 2026-11-28).
# Re-keyed 2026-11-21 without a new measurement (was 9961f0f0): engine_fast.py's bytes changed by names only (M4
# constants made shared for both books, R067 a: LIVE_L0_PORTFOLIO_LOSS_CAP_MAX -> L0_PORTFOLIO_LOSS_CAP_MAX, value 0.05
# unchanged; an unused DEMO_L0_PORTFOLIO_LOSS_CAP_MAX import dropped). Checked: the module's AST with the new name
# mapped back and the unused import removed equals HEAD's (ast.dump, 2026-11-21). A change in logic still needs
# scripts/noise_floor_runs.py.


def _objective_hash() -> str:
    import hashlib, inspect
    from backend.backtest.engine_fast import _signal_code_hash
    src = inspect.getsource(_composite_score)
    key = (f"{src}|{W_SHARPE}|{W_DRAWDOWN}|{W_WIN_RATE}|{FLOOR_WIN_RATE}|{FLOOR_TRADE_FREQ}|"
           f"{LOOKBACK_DAYS}|engine:{_signal_code_hash()}")
    return hashlib.sha256(key.encode()).hexdigest()[:8]


def noise_floor_valid() -> bool:
    """False once the objective or window differs from what the floor was measured on."""
    return _objective_hash() == NOISE_FLOOR["objective_hash"]


# ── Main optimizer loop ───────────────────────────────────────────────────────

def run_optimizer(
    seed: int | None = None,
    *,
    warm_start: bool = True,
    notify: bool = True,
    results_path: Path = RESULTS_PATH,
) -> dict:
    """
    Run the autoresearch optimization loop.
    Starts from current best params (or defaults), mutates, evaluates,
    keeps improvements. Saves all results to results_path.

    warm_start=False starts from defaults regardless of a previous results
    file — needed for repeat runs on frozen data (noise-floor measurement,
    2026-09-14): with warm start, consecutive runs chain into one hill-climb
    and their spread measures search progress, not run-to-run noise.
    Returns a small summary dict (best_score, kept, total, start_score).
    """
    from backend.backtest.engine_fast import precompute
    from backend.backtest.engine_fast import run as backtest_run

    if seed is not None:
        random.seed(seed)

    start_date, end_date = _date_range()
    logger.info(f"Optimizer: {start_date} → {end_date} | max {MAX_EXPERIMENTS} experiments")

    # Build all caches once — signal cache is the expensive part (~1-2 min).
    # All experiments share the same date range so there's no reason to rebuild.
    logger.info("Optimizer: building signal caches (once)…")
    pc = precompute(start_date, end_date)

    # Load previous best as starting point if available
    loaded = _load_best_params() if warm_start else None
    warm = loaded is not None
    current_params = loaded or _default_params()
    eval_result    = _evaluate(backtest_run, current_params, start_date, end_date, pc)

    if eval_result is None:
        logger.warning("Optimizer: starting params produced no valid result — using defaults")
        current_params = _default_params()
        eval_result    = _evaluate(backtest_run, current_params, start_date, end_date, pc)

    current_score = eval_result[0] if eval_result is not None else None

    all_results: list[ExperimentResult] = []
    kept = 0
    t0   = time.time()

    logger.info(f"Optimizer: starting score = {current_score} ({'warm start: last best re-scored on this window' if warm else 'cold start: defaults'})")
    start_score = current_score
    start_params = dict(current_params)

    for i in range(1, MAX_EXPERIMENTS + 1):
        if time.time() - t0 > TIME_BUDGET_SEC:
            logger.info(f"Optimizer: time budget reached at experiment {i}")
            break

        # Occasionally make larger jumps (2-3 mutations) to escape local minima
        n_mut     = 1 if random.random() < 0.75 else random.randint(2, 3)
        candidate = _mutate(current_params, n_mutations=n_mut)
        ev        = _evaluate(backtest_run, candidate, start_date, end_date, pc)

        elapsed  = time.time() - t0
        # bool(): ev[0] is a numpy float, so `>` yields numpy.bool_, which
        # json.dump rejects — the first scheduled run (2026-09-14) died at the
        # results write and left a truncated file.
        improved = bool(ev is not None and (current_score is None or ev[0] > current_score))

        if ev is not None:
            score, metrics = ev
            all_results.append(ExperimentResult(
                params=candidate,
                sharpe=round(metrics["sharpe"], 3),
                max_drawdown=round(metrics["max_drawdown"], 4),
                win_rate=metrics["win_rate"],
                total_trades=metrics["total_trades"],
                total_return=round(metrics["total_return_pct"], 4),
                score=score,
                kept=improved,
            ))

        if improved:
            current_params = candidate
            current_score  = ev[0]
            kept += 1
            logger.info(
                f"  ✓ [{i}/{MAX_EXPERIMENTS}] kept  score={current_score:.4f}  "
                f"(L1={candidate['l3_score_threshold_min']} "
                f"TP={candidate['take_profit_pct']*100:.0f}% "
                f"SL={candidate['stop_loss_pct']*100:.0f}% "
                f"hold={candidate['time_stop_days']}d "
                f"pos={candidate['l2_risk_max_positions_count']})"
            )
        else:
            logger.debug(f"  ✗ [{i}/{MAX_EXPERIMENTS}] discarded  score={ev[0] if ev else None}")

        if i % 10 == 0:
            logger.info(
                f"Optimizer: {i}/{MAX_EXPERIMENTS} experiments | "
                f"{kept} kept | best score={current_score:.4f} | "
                f"elapsed={elapsed/60:.1f}min"
            )

    # Final full metrics for the best params (already have them from last kept eval)
    final_ev      = _evaluate(backtest_run, current_params, start_date, end_date, pc)
    final_metrics = final_ev[1] if final_ev is not None else {}

    # The scheduled series is warm-started: last week's params are re-scored
    # on the new window (that re-score is the number that can fall when the
    # strategy degrades — the params carry over, the score does not), then
    # the search ratchets up from there within the window. So a week's
    # best_score is not a draw from the cold-start distribution NOISE_FLOOR
    # describes. Persist the incumbent re-score and whether the search beat
    # it: incumbent trend is the degradation signal, displacement is the
    # ratchet's health signal (2026-09-14).
    _save_results(current_params, current_score, all_results, final_metrics, start_date, end_date,
                  results_path=results_path, start={
                      "warm_start": warm, "start_score": start_score, "start_params": start_params,
                      "displaced": bool(current_score is not None and start_score is not None
                                        and current_score > start_score),
                  })
    if notify:
        _notify(current_params, current_score, final_metrics, kept, len(all_results))

    logger.info(
        f"Optimizer complete: {kept}/{len(all_results)} experiments kept. "
        f"Best score={current_score:.4f}"
    )
    return {
        "best_score": current_score, "start_score": start_score,
        "kept": kept, "total": len(all_results), "best_params": current_params,
    }


def _evaluate(
    backtest_run,
    params: ParamSet,
    start_date: str,
    end_date: str,
    precomputed: dict | None = None,
    score_fn=None,
) -> tuple[float, dict] | None:
    """Run backtest and return (composite_score, full_result). Returns None if invalid.

    score_fn defaults to _composite_score; the walk-forward harness
    (objective_walkforward.py) injects candidate objectives without touching
    the shipped one, so NOISE_FLOOR's hash stays valid during the experiment.
    """
    score_fn = score_fn or _composite_score
    try:
        r = backtest_run(
            start_date=start_date,
            end_date=end_date,
            initial_balance=10_000.0,
            l3_score_threshold_min=params["l3_score_threshold_min"],
            take_profit_pct=params["take_profit_pct"],
            stop_loss_pct=params["stop_loss_pct"],
            trailing_stop_pct=params["trailing_stop_pct"],
            time_stop_days=params["time_stop_days"],
            l2_risk_max_positions_count=params["l2_risk_max_positions_count"],
            l1_eligibility_vix_max=params["l1_eligibility_vix_max"],
            precomputed=precomputed,
        )
        score = score_fn(
            r["sharpe"], r["max_drawdown"], r["win_rate"], r["total_trades"]
        )
        if score is None:
            return None
        return score, r
    except Exception as e:
        logger.debug(f"Optimizer evaluate error: {e}")
        return None


# ── Persistence ───────────────────────────────────────────────────────────────

def _load_best_params() -> ParamSet | None:
    if not RESULTS_PATH.exists():
        return None
    try:
        with open(RESULTS_PATH) as f:
            data = upgrade_keys(json.load(f))
        return data.get("best_params")
    except Exception:
        return None


def _save_results(
    best_params: ParamSet,
    best_score: float | None,
    all_results: list[ExperimentResult],
    final_metrics: dict,
    start_date: str,
    end_date: str,
    results_path: Path = RESULTS_PATH,
    start: dict | None = None,
) -> None:
    from datetime import datetime, timezone

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "start_date":   start_date,
        "end_date":     end_date,
        "best_score":   best_score,
        "start":        start or {},
        "best_params":  best_params,
        "final_metrics": {
            "sharpe":          final_metrics.get("sharpe"),
            "max_drawdown":    final_metrics.get("max_drawdown"),
            "win_rate":        final_metrics.get("win_rate"),
            "total_trades":    final_metrics.get("total_trades"),
            "total_return_pct": final_metrics.get("total_return_pct"),
            "cagr":            final_metrics.get("cagr"),
            "profit_factor":   final_metrics.get("profit_factor"),
            "spy_return_pct":  final_metrics.get("spy_return_pct"),
        },
        "experiments_kept":  sum(1 for r in all_results if r["kept"]),
        "experiments_total": len(all_results),
        "experiment_history": [
            {"score": r["score"], "kept": r["kept"], "params": r["params"]}
            for r in all_results[-50:]   # keep last 50 for inspection
        ],
    }
    write_json_atomic(results_path, payload, indent=2)
    logger.info(f"Optimizer: results saved to {results_path}")


def _notify(
    best_params: ParamSet,
    best_score: float | None,
    final_metrics: dict,
    kept: int,
    total: int,
) -> None:
    try:
        from backend.alerts import _cfg, _send_email, _send_slack
        cfg = _cfg()

        subject = "[APEX] Weekly Optimizer Complete"
        m = final_metrics
        spy_line = ""
        if m.get("spy_return_pct") is not None:
            alpha = (m.get("total_return_pct") or 0) - m["spy_return_pct"]
            spy_line = f"\n  SPY return:   {m['spy_return_pct']*100:.1f}%  (alpha {alpha*100:+.1f}%)"

        from backend.backtest.live_shape import shape_label
        try:   # the file _save_results just wrote: its live_shape_hash (if any) decides
            saved = upgrade_keys(json.loads(RESULTS_PATH.read_text()))
        except Exception:
            saved = {}
        label = shape_label(saved, "optimizer")
        head = f"{label}\n\n" if label else ""
        body = head + f"""Weekly optimizer finished.

Experiments: {kept} kept / {total} total
Best composite score: {best_score:.4f}

Best params:
  L3 SCORE threshold:  {best_params['l3_score_threshold_min']}
  Take profit:      {best_params['take_profit_pct']*100:.0f}%
  Stop loss:        {best_params['stop_loss_pct']*100:.0f}%
  Trailing stop:    {f"{best_params['trailing_stop_pct']*100:.0f}%" if best_params['trailing_stop_pct'] else 'disabled'}
  Hold days:        {best_params['time_stop_days']}
  Max positions:    {best_params['l2_risk_max_positions_count']}
  VIX threshold:    {best_params['l1_eligibility_vix_max'] or 'disabled'}

Final metrics on best params:
  Sharpe:       {m.get('sharpe', '—')}
  Max drawdown: {f"{m['max_drawdown']*100:.1f}%" if m.get('max_drawdown') is not None else '—'}
  Win rate:     {f"{m['win_rate']*100:.0f}%" if m.get('win_rate') else '—'}
  Trades:       {m.get('total_trades', '—')}
  Return:       {f"{m['total_return_pct']*100:.1f}%" if m.get('total_return_pct') is not None else '—'}{spy_line}

Full results: data/optimizer_results.json
"""
        if cfg.get("slack_url"):
            _send_slack(cfg["slack_url"], subject, body)
        if cfg.get("email_to") and cfg.get("smtp_user") and cfg.get("smtp_pass"):
            _send_email(cfg, subject, body)   # plain body; _send_email escapes it and adds <br> (2026-10-03)
    except Exception as e:
        logger.debug(f"Optimizer notify failed: {e}")


if __name__ == "__main__":
    run_optimizer()
