"""
Gate runner tests — covers demo (gate_runner.py) and live (gate_runner_live.py)
orchestration logic:
  - Skip / cooloff guards
  - Full pipeline (L1 Eligibility → L2 Quant → L3 Sentiment → L4 Leading → L5 Claude)
  - Trade execution and rejection
  - gate_decision derived from outcome (not from lock internals)
  - Live-specific: LIVE_ENABLED flag, account blocked, daily loss cap,
    Alpaca pre-flight, max positions, notional floor

Patching strategy:
  - evaluate_chain   → patch at gate_runner / gate_runner_live scope
  - Module-level DB  → patch at gate_runner[_live] scope
  - Lazy imports     → patch at their source module path
"""
import json
from contextlib import ExitStack
from unittest.mock import MagicMock, patch, call

import pytest

from backend.gate.types import LockResult
from backend.gate.chain import ChainResult
from tests.book_cfg import demo_cfg
from tests.book_cfg import live_cfg


# ─────────────────────────────────────────────────────────────────────────────
# Shared fixtures / helpers
# ─────────────────────────────────────────────────────────────────────────────

def _signal(ticker="NVDA", sector="Technology", score=0.65, price=200.0, sid=1):
    return {"id": sid, "ticker": ticker, "sector": sector,
            "signal_score": score, "price": price}


def _demo_cfg(**overrides):
    base = demo_cfg({    # the rest: the tracked file (tests/book_cfg.py)
        "l3_score_threshold_min":              0.5,
        "l4_sentiment_grok_min":          0.2,
        "l6_review_claude_min":         0.6,
        "l1_eligibility_vix_max":                25.0,
        "l1_eligibility_macro_event_days":    1,
        "l2_risk_earnings_days": 3,
        "l1_eligibility_cooloff_hours":           4,
        "l2_risk_max_positions_count":                4,
        "l2_risk_sector_cap_max":          0.25,
        "max_position_size":            0.15,
        "l2_risk_etf_penalty":            0.0,    # read without a fallback since 2026-11-21 (M12)
        "l0_portfolio_loss_cap_max":               500.0,
        "starting_balance":             10000.0,
        "l0_portfolio_drawdown_guard_max":             0.20,
        "take_profit_pct":              0.08,
        "stop_loss_pct":                0.04,
    })
    base.update(overrides)
    return base


def _live_cfg(**overrides):
    base = live_cfg(_demo_cfg())          # the demo helper's stated values on live's file
    base.update({
        "l0_portfolio_loss_cap_max":    500.0,
        "l2_risk_max_positions_count":     5,
        "max_position_size": 0.10,
        "starting_balance":  10000.0,
    })
    base.update(overrides)
    return base


def _lr_pass(lock_id: int, score: float = 0.75, data: dict = None) -> LockResult:
    """Build a passing LockResult with realistic data for the given chain lock."""
    base: dict = {}
    if lock_id == 1:
        base = {"sector": "Technology", "adjusted_score": 0.8,
                "allocation": 0.3, "rank": 1, "entry_threshold": 0.37, "exit_threshold": 0.33,
                "regime_available": True}
    elif lock_id == 3:
        base = {"signal_score": score, "threshold": 0.5,
                "effective_threshold": 0.5, "on_watchlist": False,
                "watchlist_discount": 0.0, "sector": "Technology"}
    elif lock_id == 4:
        base = {"score": 0.5, "sentiment": "positive",
                "conviction": "high", "key_themes": [], "summary": "Bullish"}
    elif lock_id == 5:
        base = {
            "sub_checks": {
                "relative_strength": {"pass": True,  "reason": "outperforms"},
                "put_call_ratio":    {"pass": True,  "reason": "P/C 0.5"},
                "unusual_calls":     {"pass": True,  "reason": "3x"},
                "volume_accumulation": {"pass": False, "reason": "up/down vol ratio 0.88 over 20d (distribution/neutral)"},
            },
            "pass_count": 3, "price_group_pass": True, "options_group_pass": True,
        }
    elif lock_id == 6:
        base = {"decision": "BUY", "confidence": 0.85,
                "position_size_pct": 0.10,
                "reasoning": "Good setup.", "model": "claude-opus-4-6"}
    if data:
        base.update(data)
    return LockResult.pass_(lock_id=lock_id, score=score, reason="pass", data=base)


def _lr_fail(lock_id: int, reason: str = "fail") -> LockResult:
    return LockResult.fail(lock_id=lock_id, reason=reason, data={})


# The chain locks with a LockResult, and the rules each records in the order the chain meets them (chain.py
# rule_states; lock labels phase 2).
CHAIN = (1, 3, 4, 5, 6)
_LOCK_RULES = {1: [(1, "regime"), (1, "vix"), (1, "macro_event"), (2, "earnings")],
               3: [(3, "threshold"), (1, "macro_pre_event"), (2, "earnings_near")],
               4: [(4, "grok")], 5: [(5, "leading"), (2, "etf"), (0, "drawdown_guard")], 6: [(6, "claude")]}
# The rule a fixture's failing lock stops on.
_STOP_RULE = {1: (1, "regime"), 3: (3, "threshold"), 4: (4, "grok"), 5: (5, "leading"), 6: (6, "claude")}


def _states(upto: int, stop: int | None = None) -> dict[str, str]:
    from backend.gate.lock_codes import FAIL, PASS, rule_key
    out = {rule_key(o, r): PASS for m in CHAIN if m <= upto for (o, r) in _LOCK_RULES[m] if m != stop}
    if stop is not None:
        out[rule_key(*_STOP_RULE[stop])] = FAIL
    return out


def _chain_pass(ticker: str = "NVDA", sector: str = "Technology") -> ChainResult:
    """Return a fully-passing ChainResult (every lock)."""
    lr = {i: _lr_pass(i) for i in CHAIN}
    return ChainResult(
        ticker=ticker, sector=sector, approved=True,
        lock_results=lr, final_score=0.85, summary="APPROVED", rule_states=_states(6),
    )


def _chain_fail_at(
    lock: int,
    ticker: str = "NVDA",
    sector: str = "Technology",
    reason: str = "fail",
) -> ChainResult:
    """Return a ChainResult that failed at chain lock `lock` (every earlier lock passed)."""
    lr = {i: _lr_pass(i) for i in CHAIN if i < lock}
    lr[lock] = _lr_fail(lock, reason)
    return ChainResult(
        ticker=ticker, sector=sector, approved=False,
        lock_results=lr, final_score=0.3,
        summary=f"REJECTED at L{lock} — {reason}", rule_states=_states(lock, stop=lock),
    )


def _wallet_ctx():
    return {"balance": 10000, "starting_balance": 10000, "open_positions": 0, "sector_exposure": {}}


# ─────────────────────────────────────────────────────────────────────────────
# Demo gate runner
# ─────────────────────────────────────────────────────────────────────────────

def _demo_patches(candidates, open_tickers=None, failed_tickers=None,
                  chain_result=None, trade_result=True, cfg_overrides=None):
    """
    Build the patch list for demo gate runner tests.

    Mock index reference:
      0  get_demo_config
      1  get_ticker_thresholds
      2  compute_dynamic_caps
      3  compute_sector_regime
      4  get_l3_score_candidates
      5  get_open_tickers
      6  get_recently_failed_tickers
      7  get_ticker_gate_fails (until 2026-12-23 update_signal_gate, the verdicts' second copy; lock labels 4b M7)
      8  insert_demo_gate_result
      9  evaluate_chain
      10 wallet.execute_trade
      11 compute_ticker_rotation_scores
      12 get_rotation_forecast
      13 _get_regime_bayes
      14 get_wallet_context
      15 get_recently_exited_tickers
    """
    cfg = _demo_cfg(**(cfg_overrides or {}))
    # Default chain: all pass
    cr = chain_result if chain_result is not None else _chain_pass()
    wallet_ctx = {"balance": 2000.0, "starting_balance": 2000.0, "open_positions": 0, "sector_exposure": {}}
    return [
        # Lazy imports inside run() → patch at source
        patch("backend.demo_config.get_demo_config",           return_value=cfg),        # 0
        patch("backend.db.get_ticker_thresholds",              return_value={}),          # 1
        patch("backend.sector_caps.compute_dynamic_caps",      return_value={}),          # 2
        patch("backend.sector_regime.compute_sector_regime",   return_value={"available": False}),  # 3
        # Module-level imports → patch at gate_runner scope
        patch("backend.gate.gate_runner.get_l3_score_candidates",
              return_value=candidates),                                                    # 4
        patch("backend.gate.gate_runner.get_open_tickers",
              return_value=open_tickers or set()),                                         # 5
        patch("backend.gate.gate_runner.get_recently_failed_tickers",
              return_value=failed_tickers or set()),                                       # 6
        patch("backend.gate.gate_runner.get_ticker_gate_fails", return_value=[]),         # 7
        patch("backend.gate.gate_runner.insert_demo_gate_result"),                        # 8
        # Chain evaluation — replaces individual lock patches
        patch("backend.gate.gate_runner.evaluate_chain", return_value=cr),               # 9
        patch("backend.gate.gate_runner.wallet.execute_trade", return_value=trade_result),  # 10
        # Lazy imports for rotation + Bayesian — patch at source
        patch("backend.sector_transitions.compute_ticker_rotation_scores", return_value={}),  # 11
        patch("backend.sector_transitions.get_rotation_forecast",
              return_value={"available": False, "watching": [], "likely_next": []}),      # 12
        patch("backend.scheduler._get_regime_bayes",
              return_value=MagicMock(last_result=MagicMock(return_value=None))),          # 13
        patch("backend.gate.gate_runner.get_wallet_context",
              return_value=wallet_ctx),                                                    # 14
        patch("backend.gate.gate_runner.get_recently_exited_tickers",
              return_value=(set(), set())),                                                          # 15
    ]


def _run_demo(**kwargs):
    from backend.gate import gate_runner
    patches = _demo_patches(**kwargs)
    with ExitStack() as stack:
        mocks = [stack.enter_context(p) for p in patches]
        return gate_runner.run(), mocks


class TestDemoGateRunner:

    def test_no_candidates_returns_empty(self):
        results, _ = _run_demo(candidates=[])
        assert results == []

    def test_all_candidates_skipped_open(self):
        results, mocks = _run_demo(candidates=[_signal("NVDA")],
                                   open_tickers={"NVDA"})
        assert results == []
        insert_mock = mocks[8]  # insert_demo_gate_result
        insert_mock.assert_called_once()
        saved = insert_mock.call_args[0][0]
        assert saved["gate_decision"] == "FILTERED_L1_ELIGIBILITY"
        assert saved["stop_code"] == "FILTERED_L1_ELIGIBILITY_POSITION_OPEN"

    def test_all_candidates_skipped_cooloff(self):
        results, mocks = _run_demo(candidates=[_signal("NVDA")],
                                   failed_tickers={"NVDA"})
        assert results == []
        saved = mocks[8].call_args[0][0]
        assert saved["stop_code"] == "FILTERED_L1_ELIGIBILITY_COOLOFF"

    def test_mixed_skip_and_evaluate(self):
        results, mocks = _run_demo(
            candidates=[_signal("NVDA", sid=1), _signal("AAPL", sid=2)],
            open_tickers={"NVDA"},
        )
        assert len(results) == 1
        assert results[0]["ticker"] == "AAPL"
        # Two DB writes: one L1 position_open skip + one evaluation result
        assert mocks[8].call_count == 2

    def test_eligibility_fail_returns_filtered_l1_eligibility(self):
        results, _ = _run_demo(candidates=[_signal()],
                               chain_result=_chain_fail_at(1))
        assert results[0]["outcome"]       == "FILTERED_L1_ELIGIBILITY"
        assert results[0]["gate_decision"] == "FILTERED_L1_ELIGIBILITY"

    def test_score_fail_returns_filtered_l3_score(self):
        results, _ = _run_demo(candidates=[_signal()],
                               chain_result=_chain_fail_at(3))
        assert results[0]["outcome"]       == "FILTERED_L3_SCORE"
        assert results[0]["gate_decision"] == "FILTERED_L3_SCORE"

    def test_sentiment_fail_returns_filtered_l4_sentiment(self):
        results, _ = _run_demo(candidates=[_signal()],
                               chain_result=_chain_fail_at(4))
        assert results[0]["outcome"]       == "FILTERED_L4_SENTIMENT"
        assert results[0]["gate_decision"] == "FILTERED_L4_SENTIMENT"

    def test_positioning_fail_returns_filtered_l5_positioning(self):
        results, _ = _run_demo(candidates=[_signal()],
                               chain_result=_chain_fail_at(5))
        assert results[0]["outcome"]       == "FILTERED_L5_POSITIONING"
        assert results[0]["gate_decision"] == "FILTERED_L5_POSITIONING"

    def test_review_fail_returns_filtered_l6_review(self):
        results, _ = _run_demo(candidates=[_signal()],
                               chain_result=_chain_fail_at(6))
        assert results[0]["outcome"]       == "FILTERED_L6_REVIEW"
        assert results[0]["gate_decision"] == "FILTERED_L6_REVIEW"

    def test_all_pass_trade_executed(self):
        results, _ = _run_demo(candidates=[_signal()], trade_result=True)
        assert results[0]["outcome"]       == "TRADE_EXECUTED"
        assert results[0]["gate_decision"] == "TRADE_EXECUTED"

    def test_all_pass_wallet_rejects_trade(self):
        # A wallet refusal names its rule (wallet.execute_trade); a mock returning None without one is the
        # broken contract, FILTERED_UNKNOWN (tests/test_execution_rule_states.py covers both).
        results, _ = _run_demo(candidates=[_signal()], trade_result=None)
        assert results[0]["outcome"]       == "FILTERED_UNKNOWN"
        assert results[0]["gate_decision"] == "FILTERED_UNKNOWN"

    def test_gate_decision_not_derived_from_lock_internals(self):
        # Regression: gate_decision must never echo lock5's "BUY" decision
        results, _ = _run_demo(candidates=[_signal()], trade_result=True)
        assert results[0]["gate_decision"] == "TRADE_EXECUTED"
        assert results[0]["gate_decision"] != "BUY"

    def test_all_lock_passes_written_to_db(self):
        results, mocks = _run_demo(candidates=[_signal()], trade_result=True)
        saved = mocks[8].call_args[0][0]  # insert_demo_gate_result's row
        assert saved["l3_score_pass"]        == 1  # quant (L2) → old lock1 column
        assert saved["l4_sentiment_pass"]        == 1  # sentiment (L3) → old lock2 column
        assert saved["l5_positioning_pass"] == 1
        assert saved["l6_review_pass"]        == 1  # claude (L5) → old lock3 column

    def test_leading_checks_json_written_to_db(self):
        results, mocks = _run_demo(candidates=[_signal()], trade_result=True)
        saved = mocks[8].call_args[0][0]
        assert saved["l5_positioning_checks"] is not None
        parsed = json.loads(saved["l5_positioning_checks"])
        assert "relative_strength" in parsed

    def test_multiple_candidates_all_evaluated(self):
        sigs = [_signal("NVDA", sid=1), _signal("AAPL", sid=2),
                _signal("MSFT", sid=3)]
        results, _ = _run_demo(candidates=sigs, trade_result=True)
        assert len(results) == 3

    def test_evaluation_exception_does_not_crash_runner(self):
        patches = _demo_patches(candidates=[_signal()])
        boom = patch("backend.gate.gate_runner.evaluate_chain",
                     side_effect=RuntimeError("upstream exploded"))
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            stack.enter_context(boom)
            mail = stack.enter_context(patch("backend.alerts.alert_gate_unknown"))
            from backend.gate import gate_runner
            results = gate_runner.run()
        assert results == []
        # Since 2026-12-07 (6b, the 10-29 TODO's step 1) the raised candidate is one FILTERED_UNKNOWN row naming the
        # exception, in the cycle's UNKNOWN mail; until then nothing was written and it vanished from the funnel.
        insert_mock = mocks[8]  # insert_demo_gate_result
        insert_mock.assert_called_once()
        row = insert_mock.call_args.args[0]
        assert row["gate_decision"] == "FILTERED_UNKNOWN"
        assert row["outcome_reason"] == "evaluation raised: RuntimeError: upstream exploded"
        mail.assert_called_once()


# ─────────────────────────────────────────────────────────────────────────────
# Live gate runner
# ─────────────────────────────────────────────────────────────────────────────

def _account(equity=10000.0, buying_power=10000.0, day_pnl=0.0,
             trading_blocked=False, account_blocked=False, cash=None):
    # cash defaults to equity: gate_runner_live sizes notional on min(equity, cash)
    return {
        "equity": equity, "buying_power": buying_power,
        "cash": equity if cash is None else cash,
        "day_pnl": day_pnl, "day_pnl_pct": 0.0,
        "trading_blocked": trading_blocked,
        "account_blocked": account_blocked,
        "status": "ACTIVE",
    }


def _live_patches(candidates, open_tickers=None, failed_tickers=None,
                  chain_result=None, account=None, positions=None,
                  order_id="ord-123", cfg_overrides=None, live_enabled=True,
                  unreconciled=None, apex_day_pnl=None, forecast=None, open_orders=None):
    """
    Build the patch list for live gate runner tests. `forecast` replaces the rotation
    forecast (default: none watching, so no pre-rotation candidates).

    Mock index reference:
      0  LIVE_ENABLED
      1  get_unreconciled_live_trades
      2  alert_gate_blocked
      3  get_live_config
      4  get_ticker_thresholds
      5  compute_sector_regime
      6  get_l3_score_candidates
      7  get_open_live_tickers
      8  get_recently_failed_live_tickers
      9  insert_live_gate_result
      10 insert_live_trade
      11 evaluate_chain
      12 alpaca.get_account
      13 alpaca.get_positions
      14 alpaca.place_bracket_order
      15 alert_daily_loss_cap
      16 alert_trade_executed
      17 alert_data_quality_divergence
      18 _compute_apex_day_pnl
      19 compute_ticker_rotation_scores
      20 get_rotation_forecast
      21 _get_regime_bayes
      22 get_recently_exited_live_tickers
      -3 alpaca.get_open_orders (E1, 2026-11-28: the pre-submit read; none by default)
      -2 alerts.alert_broker_holds
      -1 alpaca.get_order_by_client_id (the readback; always last)
    """
    cfg       = _live_cfg(**(cfg_overrides or {}))
    acct      = account  or _account()
    positions = positions or []
    cr        = chain_result if chain_result is not None else _chain_pass()
    return [
        # Module-level constant
        patch("backend.gate.gate_runner_live.LIVE_ENABLED", live_enabled),              # 0
        # UNRECONCILED gate — checked before the broker is touched at all
        patch("backend.gate.gate_runner_live.get_unreconciled_live_trades",
              return_value=unreconciled or []),                                         # 1
        patch("backend.alerts.alert_gate_blocked"),                                     # 2
        # Lazy imports inside run() → patch at source
        patch("backend.live_config.get_live_config",           return_value=cfg),       # 3
        patch("backend.db.get_ticker_thresholds",              return_value={}),        # 4
        patch("backend.sector_regime.compute_sector_regime",   return_value={"available": False}),  # 5
        # Module-level imports → patch at gate_runner_live scope
        patch("backend.gate.gate_runner_live.get_l3_score_candidates",
              return_value=candidates),                                                  # 6
        patch("backend.gate.gate_runner_live.get_open_live_tickers",
              return_value=open_tickers or set()),                                       # 7
        patch("backend.gate.gate_runner_live.get_recently_failed_live_tickers",
              return_value=failed_tickers or set()),                                     # 8
        patch("backend.gate.gate_runner_live.insert_live_gate_result"),                 # 9
        patch("backend.gate.gate_runner_live.insert_live_trade"),                       # 10
        # Chain evaluation — replaces individual lock patches
        patch("backend.gate.gate_runner_live.evaluate_chain", return_value=cr),        # 11
        # Broker — lazy import, patch at source
        patch("backend.brokers.alpaca.get_account",          return_value=acct),       # 12
        patch("backend.brokers.alpaca.get_positions",        return_value=positions),  # 13
        patch("backend.brokers.alpaca.place_bracket_order",  return_value=order_id),  # 14
        # Alerts
        patch("backend.alerts.alert_daily_loss_cap"),                                   # 15
        patch("backend.alerts.alert_trade_executed"),                                   # 16
        patch("backend.alerts.alert_data_quality_divergence"),
        # Dual P&L check (2026-08-11) — real DB calls otherwise; harness has
        # no reason to model live_trades rows. Default APEX-side figure
        # agrees with the broker's day_pnl (divergence 0) so tests unrelated
        # to the data-quality gate don't silently trip it — the gate now
        # runs every cycle, independent of the loss-cap check (2026-08-11
        # cap-independence fix), so any test whose broker day_pnl disagreed
        # with a hardcoded 0.0 by >= LIVE_DATA_QUALITY_DIVERGENCE would halt
        # via data-quality before ever reaching the logic it's testing.
        # Tests that specifically want a divergence (or the loss-cap path
        # in particular) pass apex_day_pnl explicitly.
        patch("backend.gate.gate_runner_live._compute_apex_day_pnl",
              return_value=(apex_day_pnl if apex_day_pnl is not None else acct["day_pnl"], [], {})),
        # Lazy imports for rotation + Bayesian — patch at source
        patch("backend.sector_transitions.compute_ticker_rotation_scores", return_value={}),  # 17
        patch("backend.sector_transitions.get_rotation_forecast",
              return_value=forecast or {"available": False, "watching": [], "likely_next": []}),    # 18
        patch("backend.scheduler._get_regime_bayes",
              return_value=MagicMock(last_result=MagicMock(return_value=None))),        # 19
        patch("backend.gate.gate_runner_live.get_recently_exited_live_tickers",
              return_value=(set(), set())),                                                       # 20
        # E1 (2026-11-28): the open-order read before the submit; no open order by default. Its mail beside it.
        patch("backend.brokers.alpaca.get_open_orders", return_value=open_orders or []),          # -3
        patch("backend.alerts.alert_broker_holds"),                                               # -2
        # Order item 7c (2026-11-14): a submit exception reads the order back by client id; none found by default.
        patch("backend.brokers.alpaca.get_order_by_client_id", return_value=None),                # last
    ]


def _run_live(**kwargs):
    from backend.gate import gate_runner_live
    patches = _live_patches(**kwargs)
    with ExitStack() as stack:
        mocks = [stack.enter_context(p) for p in patches]
        return gate_runner_live.run(), mocks


class TestLiveGateRunner:

    # ── Global guards ─────────────────────────────────────────────────────────

    def test_live_disabled_returns_empty(self):
        results, _ = _run_live(candidates=[_signal()], live_enabled=False)
        assert results == []

    def test_trading_blocked_returns_empty(self):
        results, _ = _run_live(candidates=[_signal()],
                               account=_account(trading_blocked=True))
        assert results == []

    def test_account_blocked_returns_empty(self):
        results, _ = _run_live(candidates=[_signal()],
                               account=_account(account_blocked=True))
        assert results == []

    def test_alpaca_unreachable_returns_empty(self):
        patches = _live_patches(candidates=[_signal()])
        boom = patch("backend.brokers.alpaca.get_account",
                     side_effect=Exception("connection refused"))
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            stack.enter_context(boom)
            from backend.gate import gate_runner_live
            results = gate_runner_live.run()
        assert results == []
        # Pre-flight failure — no evaluation happened, nothing written to DB
        insert_mock = mocks[9]  # insert_live_gate_result
        insert_mock.assert_not_called()

    def test_daily_loss_cap_exceeded_returns_empty(self):
        """
        apex_day_pnl is set to agree with the broker (divergence 0) so this
        exercises the genuine loss-cap path specifically, not the
        data-quality gate — which now runs first, every cycle, and would
        otherwise halt on the very same day_pnl before this branch is ever
        reached (see TestDataQualityDivergence in test_live_reconciliation.py
        for that branch's own coverage).

        _ny_today is pinned and its latch cleared before/after — the
        loss_cap:<date> latch is one-shot per real day, and this test and
        test_daily_loss_at_cap_returns_empty would otherwise collide on
        today's real date and silently suppress the second test's alert.
        """
        from backend.db import clear_alert_latch
        clear_alert_latch("loss_cap:2026-08-11")
        with patch("backend.gate.gate_runner_live._ny_today", return_value="2026-08-11"):
            results, mocks = _run_live(candidates=[_signal()],
                                   account=_account(day_pnl=-600.0),
                                   apex_day_pnl=-600.0,
                                   cfg_overrides={"l0_portfolio_loss_cap_max": 500.0})
        clear_alert_latch("loss_cap:2026-08-11")
        assert results == []
        mocks[15].assert_called_once()   # alert_daily_loss_cap
        mocks[17].assert_not_called()    # alert_data_quality_divergence

    def test_daily_loss_at_cap_returns_empty(self):
        # Exactly at cap → exceeded (>=). apex_day_pnl agrees, same reasoning
        # as above. Own latch key/date — no collision with the test above.
        from backend.db import clear_alert_latch
        clear_alert_latch("loss_cap:2026-08-12")
        with patch("backend.gate.gate_runner_live._ny_today", return_value="2026-08-12"):
            results, mocks = _run_live(candidates=[_signal()],
                                   account=_account(day_pnl=-500.0),
                                   apex_day_pnl=-500.0,
                                   cfg_overrides={"l0_portfolio_loss_cap_max": 500.0})
        clear_alert_latch("loss_cap:2026-08-12")
        assert results == []
        mocks[15].assert_called_once()
        mocks[17].assert_not_called()

    def test_daily_loss_below_cap_continues(self):
        results, _ = _run_live(candidates=[_signal()],
                               account=_account(day_pnl=-100.0),
                               cfg_overrides={"l0_portfolio_loss_cap_max": 500.0})
        assert len(results) == 1

    def test_no_candidates_returns_empty(self):
        results, _ = _run_live(candidates=[])
        assert results == []

    # ── Skip guards ──────────────────────────────────────────────────────────

    def test_open_position_skipped(self):
        results, mocks = _run_live(candidates=[_signal("NVDA")],
                                   open_tickers={"NVDA"})
        assert results == []
        insert_mock = mocks[9]  # insert_live_gate_result
        insert_mock.assert_called_once()
        saved = insert_mock.call_args[0][0]
        assert saved["stop_code"] == "FILTERED_L1_ELIGIBILITY_POSITION_OPEN"

    def test_cooloff_ticker_skipped(self):
        results, mocks = _run_live(candidates=[_signal("NVDA")],
                                   failed_tickers={"NVDA"})
        assert results == []
        saved = mocks[9].call_args[0][0]
        assert saved["stop_code"] == "FILTERED_L1_ELIGIBILITY_COOLOFF"

    def test_all_skipped_no_evaluations(self):
        results, mocks = _run_live(
            candidates=[_signal("NVDA", sid=1), _signal("AAPL", sid=2)],
            open_tickers={"NVDA"},
            failed_tickers={"AAPL"},
        )
        assert results == []
        assert mocks[9].call_count == 2

    def test_blocklisted_ticker_skipped(self):
        """
        LIVE_TICKER_BLOCKLIST (backend/config.py) — live-only quarantine,
        distinct from open/cooloff. HON added 2026-08-12 pending Alpaca's
        answer on the account/positions snapshot omissions; not in the
        blocklist by default for any other ticker, so patch.dict rather
        than relying on the live config.
        """
        with patch.dict("backend.config.LIVE_TICKER_BLOCKLIST",
                         {"HON": "test reason"}, clear=True):
            results, mocks = _run_live(candidates=[_signal("HON", sector="Industrials")])
        assert results == []
        saved = mocks[9].call_args[0][0]
        assert saved["stop_code"] == "FILTERED_L1_ELIGIBILITY_BLOCKLIST"

    @staticmethod
    def _pre_rotation_lets_blocklisted_into_chain() -> bool:
        """Whether a blocklisted ticker returned as a pre-rotation candidate reaches
        evaluate_chain. A second, unblocked candidate keeps the cycle past the
        all-skipped return."""
        with patch.dict("backend.config.LIVE_TICKER_BLOCKLIST", {"HON": "probe"}, clear=True):
            _, mocks = _run_live(candidates=[_signal("HON", sector="Industrials"), _signal("XOM", sector="Energy")],
                                 forecast={"available": True, "watching": [{"sector": "Industrials"}], "likely_next": []})
        return any(c.args[0] == "HON" for c in mocks[11].call_args_list)   # evaluate_chain(ticker, ...)

    def test_pre_rotation_honours_the_blocklist(self):
        """Codebase audit finding 6 (R013, 2026-11-14), fixed 2026-11-28 (the pre-rotation fix, scoped as phase 4a
        M5): a blocklisted ticker returned as a pre-rotation candidate stops before the chain. This probe was the
        documented behaviour's positive control and changed with the fix, as its docstring said it would; the guard
        that held the list empty while pre-rotation skipped it is retired with it."""
        assert not self._pre_rotation_lets_blocklisted_into_chain()

    # ── Pipeline outcomes ─────────────────────────────────────────────────────

    def test_eligibility_fail(self):
        results, _ = _run_live(candidates=[_signal()],
                               chain_result=_chain_fail_at(1))
        assert results[0]["outcome"]       == "FILTERED_L1_ELIGIBILITY"
        assert results[0]["gate_decision"] == "FILTERED_L1_ELIGIBILITY"

    def test_score_fail(self):
        results, _ = _run_live(candidates=[_signal()],
                               chain_result=_chain_fail_at(3))
        assert results[0]["outcome"]       == "FILTERED_L3_SCORE"
        assert results[0]["gate_decision"] == "FILTERED_L3_SCORE"

    def test_sentiment_fail(self):
        results, _ = _run_live(candidates=[_signal()],
                               chain_result=_chain_fail_at(4))
        assert results[0]["outcome"] == "FILTERED_L4_SENTIMENT"

    def test_positioning_fail(self):
        results, _ = _run_live(candidates=[_signal()],
                               chain_result=_chain_fail_at(5))
        assert results[0]["outcome"] == "FILTERED_L5_POSITIONING"

    def test_review_fail(self):
        results, _ = _run_live(candidates=[_signal()],
                               chain_result=_chain_fail_at(6))
        assert results[0]["outcome"] == "FILTERED_L6_REVIEW"

    def test_all_pass_trade_executed(self):
        results, mocks = _run_live(candidates=[_signal()])
        assert results[0]["outcome"] == "TRADE_EXECUTED"
        mocks[14].assert_called_once()  # place_bracket_order
        mocks[10].assert_called_once()   # insert_live_trade

    def test_max_positions_reached_rejects_trade(self):
        positions = [{"ticker": f"T{i}"} for i in range(5)]
        # score=0.50 < overflow_threshold=0.525 (base 0.50 × 1.05) → overflow rejection
        results, mocks = _run_live(candidates=[_signal(score=0.50)], positions=positions,
                                   cfg_overrides={"l2_risk_max_positions_count": 5})
        assert results[0]["stop_code"] == "FILTERED_L2_RISK_OVERFLOW"
        mocks[14].assert_not_called()

    def test_ticker_already_open_at_execution_rejected(self):
        # Race condition: position opened between evaluation and execution
        results, mocks = _run_live(candidates=[_signal("NVDA")],
                                   positions=[{"ticker": "NVDA", "cost_basis": 200.0}])
        assert results[0]["stop_code"] == "FILTERED_L1_ELIGIBILITY_POSITION_OPEN"
        mocks[14].assert_not_called()

    def test_notional_too_small_rejected(self):
        # equity=$1 → the largest notional = 1 * 0.10 = $0.10, below the $10 floor: refused at L1 before the chain
        results, mocks = _run_live(candidates=[_signal()],
                                   account=_account(equity=1.0, buying_power=1.0),
                                   cfg_overrides={"max_position_size": 0.10})
        assert results == []
        assert mocks[9].call_args[0][0]["stop_code"] == "FILTERED_L1_ELIGIBILITY_NOTIONAL_TOO_SMALL"
        mocks[11].assert_not_called()
        mocks[14].assert_not_called()

    def test_broker_exception_sets_trade_failed(self):
        patches = _live_patches(candidates=[_signal()])
        boom = patch("backend.brokers.alpaca.place_bracket_order",
                     side_effect=Exception("order rejected"))
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            stack.enter_context(boom)
            from backend.gate import gate_runner_live
            results = gate_runner_live.run()
        assert results[0]["outcome"] == "FILTERED_L6_REVIEW"
        # gate_decision written to DB must match the final outcome
        saved = mocks[9].call_args[0][0]  # insert_live_gate_result arg
        assert saved["gate_decision"] == "FILTERED_L6_REVIEW"
        assert saved["stop_code"] == "FILTERED_L6_REVIEW_BROKER_ERROR"
        assert saved["alpaca_order_id"] is None

    def test_max_positions_gate_decision_in_db(self):
        positions = [{"ticker": f"T{i}"} for i in range(5)]
        # score=0.50 < overflow_threshold → L2 overflow, counted under L2 · Risk in the funnel
        results, mocks = _run_live(candidates=[_signal(score=0.50)], positions=positions,
                                   cfg_overrides={"l2_risk_max_positions_count": 5})
        saved = mocks[9].call_args[0][0]
        assert saved["gate_decision"] == "FILTERED_L2_RISK" and saved["stop_code"] == "FILTERED_L2_RISK_OVERFLOW"

    def test_gate_decision_not_buy_for_executed_trade(self):
        results, _ = _run_live(candidates=[_signal()])
        assert results[0]["gate_decision"] == "TRADE_EXECUTED"
        assert results[0]["gate_decision"] != "BUY"

    def test_insert_live_gate_result_called_per_evaluated_ticker(self):
        results, mocks = _run_live(
            candidates=[_signal("NVDA", sid=1), _signal("AAPL", sid=2)])
        assert mocks[9].call_count == 2  # insert_live_gate_result

    def test_leading_checks_stored_in_db(self):
        results, mocks = _run_live(candidates=[_signal()])
        saved = mocks[9].call_args[0][0]  # insert_live_gate_result arg
        assert saved["l5_positioning_pass"] == 1
        assert saved["l5_positioning_checks"] is not None
        parsed = json.loads(saved["l5_positioning_checks"])
        assert "relative_strength" in parsed

    # ── Demo / live parity ────────────────────────────────────────────────────

    @pytest.mark.parametrize("lock,expected_outcome", [
        (1, "FILTERED_L1_ELIGIBILITY"),
        (3, "FILTERED_L3_SCORE"),
        (4, "FILTERED_L4_SENTIMENT"),
        (5, "FILTERED_L5_POSITIONING"),
        (6, "FILTERED_L6_REVIEW"),
    ])
    def test_demo_live_outcome_parity(self, lock, expected_outcome):
        """Both runners produce identical outcome and gate_decision for each failure mode."""
        cr = _chain_fail_at(lock)

        demo_results, _ = _run_demo(candidates=[_signal()], chain_result=cr)
        live_results, _ = _run_live(candidates=[_signal()], chain_result=cr)

        assert demo_results[0]["outcome"]       == expected_outcome
        assert live_results[0]["outcome"]       == expected_outcome
        assert demo_results[0]["gate_decision"] == expected_outcome
        assert live_results[0]["gate_decision"] == expected_outcome

    def test_both_runners_record_skipped_open(self):
        """Both runners write the L1 position_open skip to their respective DB tables."""
        sig = _signal("NVDA")

        demo_results, demo_mocks = _run_demo(candidates=[sig],
                                             open_tickers={"NVDA"})
        live_results, live_mocks = _run_live(candidates=[sig],
                                             open_tickers={"NVDA"})

        demo_saved = demo_mocks[8].call_args[0][0]  # insert_demo_gate_result
        live_saved = live_mocks[9].call_args[0][0]  # insert_live_gate_result

        assert demo_saved["stop_code"] == live_saved["stop_code"] == "FILTERED_L1_ELIGIBILITY_POSITION_OPEN"


# ─────────────────────────────────────────────────────────────────────────────
# Mechanical pre-L5 drawdown guard (chain.py)
# ─────────────────────────────────────────────────────────────────────────────

class TestMechanicalDrawdownGuard:
    """
    The drawdown guard in evaluate_chain must reject before calling L5 when
    (starting_balance - wallet_balance) / starting_balance > l0_portfolio_drawdown_guard_max.

    This prevents the L5 failure mode observed on 2026-07-02 (BA 16:42):
    Claude returned 'REJECT on drawdown grounds' in its reasoning but 'BUY'
    in the JSON decision field — the system treated it as a pass and executed.
    """

    def _context(self, balance: float, starting: float = 2000.0, max_dd: float = 0.20):
        return {
            "wallet_balance": balance,
            "open_positions": 2,
            "sector_exposure": {},
            "risk_limits": {
                "starting_balance":    starting,
                "max_positions":       10,
                "max_sector_exposure": 0.30,
                "max_position_size":   0.10,
                "daily_loss_cap":      500.0,
                "max_drawdown_pct":    max_dd,
            },
        }

    def _run_chain(self, context: dict, cfg: dict | None = None):
        from backend.gate.chain import evaluate_chain
        return evaluate_chain(
            ticker="BA", sector="Industrials", signal_score=0.8,
            context=context, cfg=cfg or _demo_cfg(),
        )

    def _all_lock_patches(self, l6_return=None):
        """Patch every lock at the chain module's bound names."""
        return [
            patch("backend.gate.chain.l1_eligibility_evaluate", return_value=_lr_pass(1)),
            patch("backend.gate.l2_risk.earnings_lock", return_value=(_lr_pass(2), "pass")),   # phase 4a M2
            patch("backend.gate.chain.l3_score_evaluate", return_value=_lr_pass(3)),
            patch("backend.gate.chain.l4_sentiment_evaluate", return_value=_lr_pass(4)),
            patch("backend.gate.chain.l5_positioning_evaluate", return_value=_lr_pass(5)),
            patch("backend.gate.chain.l6_review_evaluate",
                  return_value=(l6_return if l6_return is not None else _lr_pass(6))),
        ]

    def test_drawdown_exceeded_rejects_before_l5(self):
        # 46.7% drawdown > 20% limit — must reject at the drawdown guard without calling Claude
        context = self._context(balance=1066.37, starting=2000.0, max_dd=0.20)
        patches = self._all_lock_patches()
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            result = self._run_chain(context)

        assert result.approved is False
        assert result.stop == (0, "drawdown_guard")
        assert "drawdown" in result.summary.lower()
        mocks[-1].assert_not_called()  # l6_review_evaluate (the last patch) must not be called

    def test_drawdown_at_limit_passes(self):
        # Exactly at 20% — should not be rejected by the guard (strictly greater than)
        context = self._context(balance=1600.0, starting=2000.0, max_dd=0.20)
        patches = self._all_lock_patches()
        with ExitStack() as stack:
            [stack.enter_context(p) for p in patches]
            result = self._run_chain(context)

        assert result.approved is True

    @pytest.mark.parametrize("drop", ["risk_limits", "wallet_balance", "starting_balance", "max_drawdown_pct"])
    def test_a_context_missing_a_guard_input_raises_at_the_guard(self, drop):
        """Required inputs (2026-11-28, vault raw/notes/2026-11/2026-11-28-apex-required-input-defaults-money-path-scope.md):
        build_base_context sets them for both books, so absence is a defect. From the guard's birth (d9a9cc1, 07-02)
        until then, this test asserted the opposite: "missing risk_limits skips guard safely", and the defaults (start
        0, wallet = start, max 1.0) could only pass it. That was the build's own choice; no ruling is on record."""
        context = self._context(balance=1066.37, starting=2000.0, max_dd=0.20)      # a breach if the guard ran
        if drop in ("risk_limits", "wallet_balance"):
            del context[drop]
        else:
            del context["risk_limits"][drop]
        patches = self._all_lock_patches()
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            with pytest.raises(KeyError, match=drop):
                self._run_chain(context)
        mocks[-1].assert_not_called()                                                # L6 never reached
