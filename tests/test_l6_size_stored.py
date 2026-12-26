"""
L6 REVIEW's own position_size_pct is stored per row in both books (lock labels 4b part 0, vault scope
raw/notes/2026-12/2026-12-14-apex-lock-labels-phase4b-scope.md, Measured 3; built 2026-12-15). The Bayesian scale
rewrites l6_review["position_size_pct"] in place before the order is sized, and until this build neither history
table nor the log (only when the scale != 1) kept L6's own figure, so the sizing move (4b-2, R192) could not be
replayed. Both runners defer L6 in production (defer_l6_review=True), so these tests run the deferred path.
"""
import sqlite3
from contextlib import ExitStack
from unittest.mock import patch

from backend.gate.chain import ChainResult
from tests.test_gate_runners import (CHAIN, _chain_fail_at, _demo_patches, _live_patches, _lr_pass, _signal,
                                     _states)


def _chain_pending(ticker="NVDA", sector="Technology") -> ChainResult:
    """L1-L5 passed, L6 deferred to the serial phase (what both runners get in production)."""
    lr = {i: _lr_pass(i) for i in CHAIN if i < 6}
    return ChainResult(ticker=ticker, sector=sector, approved=False, l6_review_pending=True,
                       lock_results=lr, final_score=0.8, summary="deferred", rule_states=_states(5))


def _l6(size):
    return _lr_pass(6, data={"position_size_pct": size, "room": "yes"})


def _live_rows(chain_result, scale, l6_size=0.10):
    with ExitStack() as st:
        mocks = [st.enter_context(p) for p in _live_patches(candidates=[_signal()], chain_result=chain_result)]
        st.enter_context(patch("backend.gate.l6_review.evaluate", return_value=_l6(l6_size)))
        st.enter_context(patch("backend.gate.gate_runner_live._compute_bayesian_multipliers",
                               return_value={"NVDA": scale}))
        from backend.gate import gate_runner_live
        gate_runner_live.run()
    return [c.args[0] for c in mocks[9].call_args_list]


def _demo_rows(chain_result, scale, l6_size=0.10):
    with ExitStack() as st:
        mocks = [st.enter_context(p) for p in _demo_patches(candidates=[_signal()], chain_result=chain_result)]
        st.enter_context(patch("backend.gate.l6_review.evaluate", return_value=_l6(l6_size)))
        st.enter_context(patch("backend.gate.gate_runner._compute_bayesian_multipliers",
                               return_value={"NVDA": scale}))
        from backend.gate import gate_runner
        gate_runner.run()
    return [c.args[0] for c in mocks[8].call_args_list]


def test_live_row_stores_l6_size_before_the_bayesian_scale():
    rows = _live_rows(_chain_pending(), scale=0.5)
    assert len(rows) == 1
    assert rows[0]["l6_review_size_pct"] == 0.10          # L6's own figure, not the scaled 0.05


def test_demo_row_stores_l6_size_before_the_bayesian_scale():
    rows = _demo_rows(_chain_pending(), scale=0.5)
    assert len(rows) == 1
    assert rows[0]["l6_review_size_pct"] == 0.10


def test_both_books_keep_what_claude_answered_before_its_verdict():
    """R245: can the price rise as far as the book sells at? Kept on the row, so that the answer can be read against what the price did."""
    import backend.db as db
    for rows, insert, table in ((_live_rows, db.insert_live_gate_result, "live_gate_history"), (_demo_rows, db.insert_demo_gate_result, "demo_gate_history")):
        row = rows(_chain_pending(), scale=1.0)[0]
        assert row["l6_review_room"] == "yes" and rows(_chain_fail_at(4), scale=1.0)[0]["l6_review_room"] is None
        insert({**row, "ticker": "ROOM"})
        conn = sqlite3.connect(db.DB_PATH)
        assert conn.execute(f"SELECT l6_review_room FROM {table} WHERE ticker = 'ROOM'").fetchone() == ("yes",)
        conn.close()


def test_the_purchase_is_booked_with_how_sure_claude_was():
    """trades.claude_confidence was empty on every demo purchase from 2026-07 to 12 (measured 2026-12-26: 0 of 91): the deferred review never set it."""
    with ExitStack() as st:
        mocks = [st.enter_context(p) for p in _demo_patches(candidates=[_signal()], chain_result=_chain_pending())]
        st.enter_context(patch("backend.gate.l6_review.evaluate", return_value=_lr_pass(6, data={"confidence": 0.83})))
        from backend.gate import gate_runner
        gate_runner.run()
    assert mocks[10].call_args.args[0]["claude_confidence"] == 0.83


def test_a_row_stopped_before_l6_stores_none_not_zero():
    assert _live_rows(_chain_fail_at(4), scale=1.0)[0]["l6_review_size_pct"] is None
    assert _demo_rows(_chain_fail_at(4), scale=1.0)[0]["l6_review_size_pct"] is None


def test_the_column_exists_in_both_books_and_takes_the_value():
    import backend.db as db
    conn = sqlite3.connect(db.DB_PATH)
    for t in ("live_gate_history", "demo_gate_history"):
        assert "l6_review_size_pct" in {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}
    conn.close()
    base = {"timestamp": "2026-12-15T15:00:00+00:00", "ticker": "ZZL", "sector": "Energy", "signal_score": 0.7,
            "l3_score_pass": 1, "l4_sentiment_pass": 1, "l5_positioning_pass": 1, "l5_positioning_checks": None,
            "l6_review_pass": 1, "gate_decision": "TRADE_EXECUTED", "decision_reason": None,
            "l4_sentiment_summary": None, "l1_eligibility_reason": None, "l6_review_size_pct": 0.0725}
    db.insert_live_gate_result({**base, "alpaca_order_id": None})
    db.insert_demo_gate_result({**base, "ticker": "ZZD"})
    conn = sqlite3.connect(db.DB_PATH)
    try:
        assert conn.execute("SELECT l6_review_size_pct FROM live_gate_history WHERE ticker='ZZL'").fetchone() == (0.0725,)
        assert conn.execute("SELECT l6_review_size_pct FROM demo_gate_history WHERE ticker='ZZD'").fetchone() == (0.0725,)
    finally:
        conn.execute("DELETE FROM live_gate_history WHERE ticker='ZZL'")
        conn.execute("DELETE FROM demo_gate_history WHERE ticker='ZZD'")
        conn.commit()
        conn.close()
