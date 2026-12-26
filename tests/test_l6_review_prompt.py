"""L6 REVIEW's system prompt describes the pipeline as the code runs it (2026-10-17).
Until then it said "allocation weighting is handled downstream": the allocation acts
upstream (Lock 1 admits only sectors with allocation > 0, l1_eligibility.py) and
downstream only as a sector-cap weight; the post-L5 multiplier is score-relative
(RegimeBayes.size_multipliers, n·s/Σs). Niclas 10-17: L5 makes the overall judgment,
so it needs the right definitions. The binding no-Bayesian-sizing sentence is pinned
verbatim: a prompt edit can move L5's sizing."""
from backend.gate.l6_review import SYSTEM_PROMPT
from tests.book_cfg import live_cfg

BINDING = ("Do NOT factor regime_bayes_allocation, regime_bayes_posterior, regime_bayes_adjusted_score, "
           "regime_bayes_qualified, regime_bayes_rank, or any Bayesian allocation field into your size")


def test_binding_sizing_instruction_is_unchanged():
    assert BINDING in SYSTEM_PROMPT


def test_prompt_places_the_allocation_upstream_and_the_multiplier_on_the_score():
    assert "handled downstream" not in SYSTEM_PROMPT
    assert "Lock 1 admits only sectors with allocation > 0" in SYSTEM_PROMPT
    assert "signal score relative to the other trades queued in its sector" in SYSTEM_PROMPT


def test_the_claims_hold_in_code():
    """The prompt's two claims, checked against the code they describe."""
    import inspect
    from backend.gate import l1_eligibility
    from backend.gate.gate_runner import _compute_bayesian_multipliers
    from backend.regime.regime_bayes import RegimeResult
    assert "if allocation == 0:" in inspect.getsource(l1_eligibility)
    ev = [({"ticker": t, "sector": "Tech", "signal_score": s}, {"outcome": "TRADE_QUEUED"})
          for t, s in (("A", 0.8), ("B", 0.4))]
    for alloc in (0.2, 0.9):                         # the allocation level does not move it
        rr = RegimeResult(date="2026-10-16", leaderboard=[], allocation={"Tech": alloc},
                          leader="Tech", qualifiers=["Tech"])
        m = _compute_bayesian_multipliers(ev, rr)
        assert m["A"] > 1 > m["B"]                   # relative to the sector's queued mean
        assert abs(m["A"] - 2 * 0.8 / 1.2) < 1e-3


def test_the_review_does_not_judge_the_position_count():
    """R177 a (Niclas 2026-12-03, directions 12-04): no reject rule on the count, no smaller size near the limit, no old
    rejection carried forward on it, and Claude is not shown the number."""
    for gone in ("open_positions", "max_positions", "Reject if positions", "near position limit"):
        assert gone not in SYSTEM_PROMPT
    assert "The number of open positions: L2 risk decided it before you were asked" in SYSTEM_PROMPT
    assert "gives the number of open positions or the account's drawdown as its reason, which are no longer judged at this stage" in SYSTEM_PROMPT
    ctx = _ctx({"Technology": 0.45})
    assert "open_positions" not in ctx and "max_positions" not in ctx["risk_limits"] and "sector_exposure" in ctx


def test_the_review_does_not_judge_how_far_the_account_has_fallen():
    """R242 c (Niclas 2026-12-24), as his word of 12-23 on 4b-2 ("Claude gör en samlad bedömning, inte upprepad"): the last stop is
    L0's, before any name is asked about. Told to count it from the starting balance, Claude would go on refusing every name after a
    person had lifted it. So there is no rule, no smaller size, and no number to reason from, in any book's instruction."""
    from backend.gate import l6_review
    for text in l6_review._INSTRUCTIONS.values():
        assert "not yours to judge and are not given to you. How far the account has fallen: L0 portfolio stops the" in text
        assert "wallet_balance" not in text
        for gone in ("max_drawdown_pct", "starting_balance", "high drawdown", "compute drawdown", "Reject if drawdown"):
            assert gone not in text, gone
    ctx = _ctx({"Technology": 0.45})
    assert "wallet_balance" not in ctx and not {"starting_balance", "max_drawdown_pct", "drawdown"} & set(ctx["risk_limits"])


def test_the_count_is_decided_before_the_review_in_both_runners():
    """The prompt's claim, in code: with the book full, a score under the raised bar stops at L2 before Claude is called."""
    import inspect

    from backend.gate import gate_runner, gate_runner_live
    for src in (inspect.getsource(gate_runner._execute), inspect.getsource(gate_runner_live._run)):
        full = src.index("open_count >= l2_risk_max_positions_count")
        assert src.index("_overflow_state(result, signal[\"signal_score\"] < overflow_threshold)", full) < src.index("_run_l6_review_for_result(signal, result, cfg)", full)


def _ctx(dynamic_caps):
    from backend.gate.chain import build_base_context
    wallet = {"balance": 10_000.0, "open_positions": 2, "sector_exposure": {"Technology": 0.2},
              "dynamic_caps": dynamic_caps}
    cfg = live_cfg({"l2_risk_max_positions_count": 9, "l2_risk_sector_cap_max": 0.30, "max_position_size": 0.15,
                    "l0_portfolio_loss_cap_max": 500})
    return build_base_context({"ticker": "AAPL", "sector": "Technology"}, wallet, cfg, gate_history_fn=lambda t, limit: [])


def test_lock5_is_given_the_cap_execution_enforces():
    """Until 2026-10-17 L5 judged the flat l2_risk_sector_cap_max (0.30) while execution
    enforced the dynamic cap (0.15–0.45; 0.45 on the last live row read)."""
    rl = _ctx({"Technology": 0.45})["risk_limits"]
    assert rl["sector_cap"] == 0.45 and rl["sector_cap_source"] == "dynamic"
    assert rl["max_sector_exposure"] == 0.30                          # the base, still shown (Claude's name)
    rl = _ctx({})["risk_limits"]                                    # execution's fallback
    assert rl["sector_cap"] == 0.30 and rl["sector_cap_source"] == "flat_fallback"
    assert "against risk_limits.sector_cap" in SYSTEM_PROMPT
    assert "Reject if at or near risk_limits.sector_cap" in SYSTEM_PROMPT


def test_both_runners_hand_the_enforced_caps_to_the_context():
    import inspect
    from backend.gate import gate_runner, gate_runner_live
    assert 'wallet_ctx["dynamic_caps"] = dynamic_caps_live' in inspect.getsource(gate_runner_live._run)
    assert '"dynamic_caps": dynamic_caps' in inspect.getsource(gate_runner)



# 2026-10-26 (lock labels, prompt ruled by Niclas: "godkänd prompt"; review 2026-11-09): the prompt and
# the lock_results keys use the chain's names, and the gate history it explains is read by stage label.
def test_lock_results_keys_are_the_chain_names():
    from backend.gate.l6_review import _build_context_payload
    from backend.gate.types import LockResult
    results = {i: LockResult.pass_(lock_id=i, score=1.0, reason="ok") for i in (1, 3, 4, 5)}
    keys = set(_build_context_payload("AAPL", "Technology", results, {})["lock_results"])
    assert keys == {"l1_eligibility", "l3_score", "l4_sentiment", "l5_positioning"}
    for k in keys:
        assert k in SYSTEM_PROMPT


def test_prompt_has_no_module_numbering_left():
    for old in ("four independent filters", "Lock 2 (quantitative", "from Lock 3", "Repeated L3 fails",
                "Repeated L4 fails", "TRADE_EXECUTED"):
        assert old not in SYSTEM_PROMPT


def test_gate_history_labels_in_the_prompt_are_the_ones_the_reader_writes():
    """The prompt names stages by the label db._ticker_gate_fails writes into `stage`; a label the
    table does not carry would be a sentence about rows Claude never sees."""
    import inspect

    from backend import db
    from backend.gate import lock_codes
    from backend.gate.types import L5_UNAVAILABLE_PREFIX
    labels = {lock_codes.lock_label(n) for n in lock_codes.LOCKS} | {"Executed"}
    for named in ("L4 · Sentiment", "L5 · Positioning", "L6 · Review", "Executed"):
        assert named in SYSTEM_PROMPT and named in labels
    assert "lock_label(owner)" in inspect.getsource(db._ticker_gate_fails)     # the reader writes these labels
    # A fail-closed row is L6's `unavailable`, named by its detail text. The old guard's rows read L0 · Portfolio since lock labels
    # phase 2, so the clause that excepted them from Claude's own rejections left with the guard (R242 c, 2026-12-24).
    assert "guard" not in SYSTEM_PROMPT and lock_codes.lock_label(0) == "L0 · Portfolio"
    assert L5_UNAVAILABLE_PREFIX.startswith("anthropic_unavailable") and "anthropic_unavailable" in SYSTEM_PROMPT


def test_dependency_note_is_in_the_prompt():
    assert "agreement among them is one piece of evidence, not three" in SYSTEM_PROMPT


def test_the_words_have_a_name_of_their_own():
    """Answers to two wordings are not one sample. If this falls, the instruction was reworded: give l6_review.FORM the day it ships, write the new
    digest here, and add the change to CHECK 90's _C90_CHANGES."""
    import hashlib

    from backend.gate import l6_review
    every = "\n".join(l6_review._INSTRUCTIONS[k] for k in sorted(l6_review._INSTRUCTIONS))
    assert (l6_review.FORM, hashlib.sha256(every.encode()).hexdigest()[:12]) == ("2026-12-28", "aebfe0770c89")


def test_claude_answers_whether_the_price_can_rise_so_far_before_its_verdict(monkeypatch):
    """R245: a question before the verdict, with the numbers the book sells at, and not a sentence that gives the verdict. Tried 2026-12-25 on six
    names and eight kinds of news: 42 right of 42, where the sentence was right in 30 and stopped five rumours of six."""
    import json

    from backend.gate import chain, l6_review
    wallet = {"balance": 10_000.0, "sector_exposure": {}, "dynamic_caps": {}}
    cfg = live_cfg(l0_portfolio_loss_cap_max=500.0)
    ctx = chain.build_base_context({"ticker": "GD", "sector": "Defense", "signal_score": 0.7}, wallet, cfg, gate_history_fn=lambda t, limit: [])
    text = l6_review.instruction(ctx)
    asked = f"can the price rise {100 * cfg['take_profit_pct']:g} % within {cfg['max_hold_days']} sessions?"
    assert asked in text and text.index(asked) < text.index('"decision"') and "{target}" not in text and "{sessions}" not in text and "agreed to be bought" not in text
    assert all(t.count("{target}") == t.count("{sessions}") == 1 for t in l6_review._INSTRUCTIONS.values())

    def said(**more):
        return l6_review._parse_to_result(json.dumps({"decision": "BUY", "confidence": 0.8, "position_size_pct": 0.1, "reasoning": "r", **more}), 0.6, "GD", "m")
    assert said(room="no").data["room"] == "no" and said(room="no").passed                                # it is kept; the verdict is the decision's
    assert said().data["room"] is None and said(room="perhaps").data["room"] is None
