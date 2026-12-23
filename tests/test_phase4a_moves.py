"""Lock labels phase 4a (2026-11-28; vault raw/notes/2026-11/2026-11-14-apex-lock-labels-phase4-scope.md, R068 a):
the moves where no entry can change. Each move is verified by scripts/identity_replay.py against the parent (0
differences, shadow mode on and off for M2); these tests pin each move's new place and the row it writes."""
from contextlib import ExitStack
from unittest.mock import patch

from backend.gate import chain, gate_runner, l2_risk, lock_codes
from backend.gate.lock_codes import FAIL, PASS
from backend.gate.types import LockResult
from tests.book_cfg import live_cfg

CFG = live_cfg({"l3_score_threshold_min": 0.5, "l4_sentiment_grok_min": 0.0, "l5_positioning_leading_mode": "pooled_scalar",
       "l2_risk_etf_penalty": 0.0})


def _pass(lock_id, data=None):
    return LockResult.pass_(lock_id=lock_id, score=0.9, reason="pass", data=data or {})


def _run(l1, earnings, order=None):
    order = order if order is not None else []
    with ExitStack() as st:
        st.enter_context(patch("backend.gate.chain.l1_eligibility_evaluate",
                               side_effect=lambda *a, **k: (order.append("L1"), l1)[1]))
        st.enter_context(patch.object(l2_risk, "earnings_lock",
                                      side_effect=lambda *a, **k: (order.append("L2 earnings"), earnings)[1]))
        st.enter_context(patch("backend.gate.chain.l3_score_evaluate",
                               side_effect=lambda *a, **k: (order.append("L3"), LockResult.fail(lock_id=3, reason="stop here",
                                                                                                data={"effective_threshold": 0.5}))[1]))
        return chain.evaluate_chain("AAPL", "Technology", 0.60, {}, CFG)          # over the bar: a score under it raises (4b M6)


# ── M2: the earnings rules are L2 RISK's own step, right after L1 ───────────────────────────────────────────────

def test_m2_earnings_step_runs_after_l1_and_before_l3():
    order: list = []
    _run(_pass(1, {"rule_states": {"regime": PASS}}), (_pass(2), PASS), order)
    assert order == ["L1", "L2 earnings", "L3"]


def test_m2_earnings_step_is_not_called_when_l1_stops():
    order: list = []
    l1 = LockResult.fail(lock_id=1, reason="VIX", data={"fail_type": "vix", "rule_states": {"regime": PASS, "vix": FAIL}})
    cr = _run(l1, (_pass(2), PASS), order)
    assert order == ["L1"] and cr.stop == (1, "vix")
    assert lock_codes.rule_key(2, "earnings") not in cr.rule_states      # recorded only when it ran, as before


def test_m2_an_earnings_stop_is_l2_risks_and_keeps_the_rows_eligibility_reason():
    stop = LockResult.fail(lock_id=2, reason="Earnings on 2026-11-29 (Δ1d)",
                           data={"fail_type": "earnings", "days_to_earnings": 1, "earnings_date": "2026-11-29"})
    order: list = []
    cr = _run(_pass(1, {"rule_states": {"regime": PASS}}), (stop, FAIL), order)
    assert order == ["L1", "L2 earnings"] and cr.stop == (2, "earnings")
    assert cr.lock_results[2] is stop
    row = gate_runner._chain_to_gate_result({"id": 1, "ticker": "AAPL", "signal_score": 0.4}, cr)
    # the row as when the rule ran inside L1: the reason in l1_eligibility_reason, no earnings fields on a stop
    assert row["l1_eligibility_reason"] == "Earnings on 2026-11-29 (Δ1d)"
    assert row["earnings_near"] is None and row["days_to_earnings"] is None


def test_m2_near_window_data_reaches_the_score_and_the_row():
    near = _pass(2, {"earnings_near": True, "earnings_near_penalty": 0.15, "days_to_earnings": 8})
    seen = {}
    with ExitStack() as st:
        st.enter_context(patch("backend.gate.chain.l1_eligibility_evaluate", return_value=_pass(1)))
        st.enter_context(patch.object(l2_risk, "earnings_lock", return_value=(near, PASS)))
        st.enter_context(patch("backend.gate.chain.l3_score_evaluate",
                               side_effect=lambda t, s, score, **k: (seen.setdefault("score", score),
                                                                      LockResult.fail(lock_id=3, reason="x",
                                                                                      data={"effective_threshold": 0.7}))[1]))
        cr = chain.evaluate_chain("AAPL", "Technology", 0.80, {}, CFG)
    assert abs(seen["score"] - 0.80 * 0.85) < 1e-9
    assert cr.stop == (2, "earnings_near")                                # the penalty decided the threshold stop
    row = gate_runner._chain_to_gate_result({"id": 1, "ticker": "AAPL", "signal_score": 0.8}, cr)
    assert row["earnings_near"] == 1 and row["days_to_earnings"] == 8


def test_m2_earnings_lock_wraps_check_earnings():
    with patch.object(l2_risk, "check_earnings",
                      return_value=({"reason": "Earnings soon", "fail_type": "earnings", "days_to_earnings": 0}, {}, FAIL)):
        r, state = l2_risk.earnings_lock("AAPL", {}, None)
    assert not r.passed and r.lock_id == 2 and r.reason == "Earnings soon" and state == FAIL
    assert "reason" not in r.data and r.data["fail_type"] == "earnings"
    with patch.object(l2_risk, "check_earnings", return_value=(None, {"earnings_shadow": {"days_to_earnings": 3}}, PASS)):
        r, state = l2_risk.earnings_lock("AAPL", {}, None)
    assert r.passed and r.data == {"earnings_shadow": {"days_to_earnings": 3}} and state == PASS


# ── M4 (i): L1's rules before the chain live in their lock module ──────────────────────────────────────────────

def test_m4i_pre_chain_rules_are_defined_in_l1_eligibility_and_called_by_both_runners():
    import ast
    from pathlib import Path
    from backend.gate import gate_runner_live, l1_eligibility
    root = Path(__file__).resolve().parents[1] / "backend/gate"
    defined = {n.name for n in ast.parse((root / "gate_runner.py").read_text()).body if isinstance(n, ast.FunctionDef)}
    assert not {"_affordability", "_pre_chain_states"} & defined           # no copy left in the runner
    assert gate_runner._affordability is l1_eligibility.affordability
    assert gate_runner._pre_chain_states is l1_eligibility.pre_chain_states
    assert gate_runner_live._affordability is l1_eligibility.affordability
    assert gate_runner_live._pre_chain_states is l1_eligibility.pre_chain_states


def test_m4i_verdicts_unchanged():
    from backend.gate import l1_eligibility
    states = l1_eligibility.pre_chain_states("AAA", {"position_open": {"AAA"}, "cooloff": set()})
    assert states == {lock_codes.rule_key(1, "position_open"): FAIL, lock_codes.rule_key(1, "cooloff"): PASS}
    s: dict = {}
    assert l1_eligibility.affordability(s, 50.0, 100.0, min_notional=10.0, whole_shares=True) == "notional_too_small"
    assert s == {lock_codes.rule_key(1, "price_missing"): PASS, lock_codes.rule_key(1, "notional_too_small"): FAIL}
    assert l1_eligibility.affordability({}, 50.0, None, min_notional=10.0, whole_shares=True) == "price_missing"
    assert l1_eligibility.affordability({}, 500.0, 100.0, min_notional=10.0, whole_shares=True) is None


def test_m2_shadow_data_reaches_the_row_as_days_to_earnings():
    """Shadow mode (2026-11-14): the earnings step passes with only {"earnings_shadow": {...}} in its data, and the row
    still records days_to_earnings (gate_runner._chain_to_gate_result). The code-level positive control for the
    12-04 probe 2 (CHECK 99's 0 % fill: no report in window, or a field never written?), added 2026-12-03: the tests
    above cover the active near window only."""
    shadow = _pass(2, {"earnings_shadow": {"days_to_earnings": 5, "earnings_date": "2026-12-08"}})
    with ExitStack() as st:
        st.enter_context(patch("backend.gate.chain.l1_eligibility_evaluate", return_value=_pass(1)))
        st.enter_context(patch.object(l2_risk, "earnings_lock", return_value=(shadow, PASS)))
        st.enter_context(patch("backend.gate.chain.l3_score_evaluate",
                               return_value=LockResult.fail(lock_id=3, reason="x", data={"effective_threshold": 0.7})))
        cr = chain.evaluate_chain("TOL", "Homebuilders", 0.80, {}, CFG)
    row = gate_runner._chain_to_gate_result({"id": 1, "ticker": "TOL", "signal_score": 0.8}, cr)
    assert row["days_to_earnings"] == 5 and row["earnings_near"] == 0       # recorded, no penalty flag
    assert cr.rule_states[lock_codes.rule_key(2, "earnings")] == PASS
