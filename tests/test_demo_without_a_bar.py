"""Demo without a score bar (S29's entries; vault 2026-12-23-apex-demo-gets-the-packages-entries-scope.md): every name is a candidate, the
day's order decides who is asked, five at a time, and the asking stops at the last place; and L5 without its price group. With the
switches on, as both files have them, nothing differs: tests/test_gate_runners.py and the identity replay hold that."""
import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend import db, entry_order, live_config
from backend.config import SECTOR_THRESHOLD_FLOORS
from backend.gate import gate_runner, l3_score, l5_positioning, l6_review
from backend.gate.cycle import GateCycle
from backend.gate.lock_codes import FAIL
from tests.book_cfg import demo_cfg, live_cfg
from tests.test_gate_runners import _chain_fail_at, _chain_pass, _demo_cfg, _demo_patches, _signal, _states

KEY = "l3_score_threshold_on"
OFF = {KEY: False, "l1_eligibility_regime_on": False}
NAMES = [f"N{k:02d}" for k in range(12)]                       # N00 is first in the order


def _stopped(ticker: str, rule: str):
    """A name stopped by L1's own rule of the market (vix) or by a lock's verdict or silence."""
    lock = {"vix": 1, "grok": 4, "no sentiment": 4, "no Claude": 6}[rule]
    got = _chain_fail_at(lock, ticker)
    states = _states(lock, stop=lock)
    failed = next(k for k, v in states.items() if v == FAIL)
    del states[failed]
    states[{"vix": "L1_ELIGIBILITY_VIX", "grok": "L4_SENTIMENT_GROK", "no sentiment": "L4_SENTIMENT_UNAVAILABLE", "no Claude": "L6_REVIEW_UNAVAILABLE"}[rule]] = FAIL
    got.rule_states = states
    return got


def _cycle(names=NAMES, places=3, open_=(), stops=None, cooled=(), order=None, cash=None, raises=(), **cfg):
    """One demo cycle: N00 first in the order unless `order` says otherwise; `stops` {ticker: the rule that stops it}."""
    ranked = order or {t: 1 - k / 100 for k, t in enumerate(names)}
    book = {**OFF, "l2_risk_max_positions_count": places, **cfg}
    signals = [_signal(t, score=0.30 + k / 100, sid=k) for k, t in enumerate(names)]                    # today's score the other way round

    def chain(ticker, *a, **kw):
        if ticker in raises:
            raise ValueError("a planted fault")
        return _stopped(ticker, stops[ticker]) if ticker in (stops or {}) else _chain_pass(ticker)
    with ExitStack() as st:
        m = [st.enter_context(p) for p in _demo_patches(signals, open_tickers=set(open_), failed_tickers=set(cooled), cfg_overrides=book)]
        m[9].side_effect = chain
        asked = st.enter_context(patch.object(gate_runner.entry_order, "order", side_effect=ranked if callable(ranked) else lambda *a, **k: ranked))
        if cash is not None:
            st.enter_context(patch("backend.db.get_portfolio_summary", return_value={"cash": cash}))
        cycle = GateCycle.unrecorded()
        out = gate_runner.run(cycle)
        rows = {c.args[0]["ticker"]: c.args[0] for c in m[8].call_args_list}
        return SimpleNamespace(out=out, rows=rows, cycle=cycle, walk=cycle.walk, query=m[4], chain=m[9], order=asked,
                               asked=sorted(c.args[0] for c in m[9].call_args_list), bought=[c.args[0]["ticker"] for c in m[10].call_args_list])


def test_with_the_switch_on_nobody_asks_for_an_order():
    c = _cycle(**{KEY: True, "l1_eligibility_regime_on": True})
    assert not c.order.called and c.walk is None and c.asked == NAMES
    assert c.query.call_args_list[0].kwargs["threshold"] == _demo_cfg()["l3_score_threshold_min"] > 0
    assert all(r["l3_score_place"] is None for r in c.rows.values())


def test_every_name_is_a_candidate_and_the_order_buys_until_the_places_are_gone():
    c = _cycle()
    assert c.query.call_args.kwargs["threshold"] == 0.0 and c.query.call_args.kwargs["sector_thresholds"] == {} and c.query.call_args.kwargs["shadow_thresholds"] is None
    assert c.query.call_count == 1                                                    # no watchlist asks again: there is no lower bar to give
    assert c.asked == NAMES[:5] and c.bought == NAMES[:3]                             # one round, in the order's turn and not the score's
    assert c.walk == {"asked": 5, "bought": 3, "held": 0, "cooled": 0, "left": 7, "ended": "filled"} and c.cycle.reason == "evaluated"
    assert [c.rows[t]["stop_code"] for t in NAMES[3:5]] == ["FILTERED_L2_RISK_OVERFLOW"] * 2 and set(c.rows) == set(NAMES[:5])
    assert [c.rows[t]["l3_score_place"] for t in NAMES[:2]] == [1.0, 0.99] and [c.rows[t]["exec_rank"] for t in NAMES[:5]] == [1, 2, 3, 4, 5]
    assert all(c.rows[t]["l2_risk_overflow_threshold"] is None for t in NAMES[:5])


def test_a_name_refused_leaves_its_place_to_the_next_in_the_order():
    c = _cycle(stops=dict.fromkeys([t for t in NAMES if t not in ("N03", "N08")], "grok"), places=2)
    assert c.asked == NAMES[:10] and c.bought == ["N03", "N08"] and c.walk["ended"] == "filled" and c.walk["left"] == 2
    assert c.rows["N08"]["exec_rank"] == 9
    c = _cycle(stops=dict.fromkeys(NAMES, "grok"))
    assert c.asked == NAMES and c.walk == {"asked": 12, "bought": 0, "held": 0, "cooled": 0, "left": 0, "ended": "all_asked"}


def test_a_full_book_asks_nobody():
    c = _cycle(open_=("A", "B", "N04"))
    assert c.asked == [] and c.rows == {} and not c.order.called and c.cycle.reason == "book_full"
    assert c.walk == {"asked": 0, "bought": 0, "held": 1, "cooled": 0, "left": 11, "ended": "book_full"} and (c.cycle.held_at_start, c.cycle.l2_risk_max_positions_count) == (3, 3)


def test_held_and_cooled_names_are_passed_and_counted():
    c = _cycle(open_=("N00",), cooled=("N01", "N02"), places=2)
    assert c.asked == NAMES[3:8] and c.bought == ["N03"] and "N00" not in c.rows and "N01" not in c.rows
    assert (c.walk["held"], c.walk["cooled"], c.walk["left"]) == (1, 2, 4)
    c = _cycle(names=NAMES[:2], cooled=NAMES[:2])
    assert c.asked == [] and c.cycle.reason == "all_skipped" and c.walk["ended"] == "all_asked"


@pytest.mark.parametrize("rule", ["vix", "no sentiment"])
def test_a_round_that_learns_nothing_is_the_last(rule):
    c = _cycle(stops=dict.fromkeys(NAMES, rule))
    assert c.asked == NAMES[:5] and c.walk["ended"] == "nothing_learned" and len(c.rows) == 5
    c = _cycle(stops=dict.fromkeys(NAMES[1:], rule) | {"N00": "grok"})                 # one verdict in the round: the next is asked
    assert c.asked == NAMES[:10]


def test_a_silent_claude_ends_the_walk_whatever_the_others_said():
    c = _cycle(stops=dict.fromkeys(NAMES[1:], "grok") | {"N00": "no Claude"})
    assert c.asked == NAMES[:5] and c.walk["ended"] == "nothing_learned"


def test_a_round_that_raised_for_every_name_ends_the_walk():
    c = _cycle(raises=NAMES)
    assert c.asked == NAMES[:5] and c.walk["ended"] == "nothing_learned" and c.cycle.reason == "all_raised"
    assert {r["stop_code"] for r in c.rows.values()} == {"FILTERED_UNKNOWN"}


def test_without_money_the_first_name_says_it_and_nobody_is_asked():
    c = _cycle(cash=100.0)
    assert c.asked == [] and list(c.rows) == ["N00"] and c.rows["N00"]["stop_code"] == "FILTERED_L1_ELIGIBILITY_NOTIONAL_TOO_SMALL"
    assert c.walk["ended"] == "notional_too_small" and c.cycle.reason == "all_skipped"


def test_without_an_order_nobody_is_asked_and_the_cycle_says_why():
    def none(*a, **k):
        raise entry_order.OrderUnavailable("closes: ValueError: the download gave no rows; none stored for these names")
    c = _cycle(order=none)
    assert c.asked == [] and c.rows == {} and c.cycle.reason == c.walk["ended"] == "order_unavailable" and c.walk["cause"].startswith("closes: ValueError")
    from audit.gate_cycles import NOT_ACTIONABLE
    assert "order_unavailable" in NOT_ACTIONABLE                                      # such a cycle is not coverage, so the coverage checks see it


def test_a_name_the_order_cannot_place_is_asked_last_by_its_score():
    order = {t: 1 - k / 100 for k, t in enumerate(NAMES) if t not in ("N01", "N05")}
    c = _cycle(order=order, stops=dict.fromkeys(NAMES, "grok"))
    by = sorted(c.rows, key=lambda t: c.rows[t]["exec_rank"])
    assert by[-2:] == ["N05", "N01"] and c.rows["N05"]["l3_score_place"] is None


def test_claude_is_told_of_the_order_and_not_of_a_bar():
    c = _cycle()
    ctx = c.chain.call_args_list[0].args[3]
    assert ctx["score_bar"] == "off" and ctx["order_place"] == pytest.approx(1 - NAMES.index(c.chain.call_args_list[0].args[0]) / 100)
    c = _cycle(**{KEY: True, "l1_eligibility_regime_on": True})
    assert not {"score_bar", "order_place"} & set(c.chain.call_args.args[3])
    for flags in ({}, {"regime_layer": "off"}):
        with_bar, without = l6_review.instruction(flags), l6_review.instruction({**flags, "score_bar": "off"})
        assert "sector\nthreshold" in with_bar and "raised bar" in with_bar and "re-test of the score" in with_bar
        assert not [w for w in ("sector\nthreshold", "raised bar", "re-test") if w in without] and "order_place" in without
    assert l6_review.instruction({}) == l6_review.SYSTEM_PROMPT and l6_review.instruction({"regime_layer": "off"}) == l6_review.SYSTEM_PROMPT_NO_LAYER


def test_no_penalty_and_no_floor_bring_a_bar_back(monkeypatch):
    monkeypatch.setitem(SECTOR_THRESHOLD_FLOORS, "Technology", 0.75)
    assert l3_score.bar("Technology", {}, 0.0) == 0.0 and l3_score.bar("Technology", {}, 0.6) == 0.75
    got = l3_score.evaluate("NVDA", "Technology", 0.31 * 0.95, sector_thresholds={}, fallback=0.0)
    assert got.passed and "no threshold" in got.reason
    assert "threshold 0.6000" in l3_score.evaluate("NVDA", "Energy", 0.61, sector_thresholds={}, fallback=0.6).reason


def test_the_walk_and_the_place_are_stored():
    cid = db.insert_gate_cycle("run_gate", "scheduler", "2026-12-29T15:00:00+00:00")
    walk = {"asked": 5, "bought": 1, "held": 2, "cooled": 0, "left": 7, "ended": "filled"}
    db.finish_gate_cycle(cid, "ok", "evaluated", walk=walk)
    row = db.get_db().execute("SELECT * FROM gate_cycles WHERE id = ?", (cid,)).fetchone()
    assert json.loads(row["l3_score_walk"]) == walk
    db.finish_gate_cycle(cid, "ok", "evaluated")
    assert db.get_db().execute("SELECT l3_score_walk FROM gate_cycles WHERE id = ?", (cid,)).fetchone()[0] is None


PRICE = "l5_positioning_leading_price"


def test_live_keeps_its_bar_and_its_price_checks():
    from backend.config_types import ConfigTypeError
    for key, why in ((KEY, "live has a bar"), (PRICE, "a ruling of its own")):
        assert live_cfg()[key] is True and demo_cfg()[key] is True
        with pytest.raises(ConfigTypeError, match=why):
            live_config.set_live_config({key: False})
        assert key not in live_config.demo_thresholds()


# ── L5 without its price group ────────────────────────────────────────────────

def _l5(monkeypatch, rs, va, pcr, calls, price_on=True):
    said = {True: {"pass": True, "reason": "yes"}, False: {"pass": False, "reason": "no"}, "error": {"pass": False, "error": True, "reason": "Yahoo 429 rate limit"}}
    for name, answer in (("_check_relative_strength", rs), ("_check_volume_accumulation", va), ("_check_put_call_ratio", pcr), ("_check_unusual_call_volume", calls)):
        monkeypatch.setattr(l5_positioning, name, lambda *a, answer=answer, **k: dict(said[answer]))
    monkeypatch.setattr(l5_positioning, "_fetch_options", lambda t: ([], [], {}))
    return l5_positioning.evaluate("NVDA", "Technology", price_on=price_on)


@pytest.mark.parametrize("rs, va, pcr, calls, with_price, without, unavailable", [
    (True, False, True, False, True, True, False),
    (False, False, True, False, False, True, False),                 # the name the order wants: behind its sector, bought in the options
    ("error", False, True, False, False, True, False),               # a price that could not be read judges nothing either
    (True, True, False, False, False, False, False),
    (False, False, "error", "error", False, False, True),            # nobody answered about the options: the source, not a verdict
])
def test_l5_judges_the_options_alone_where_the_price_does_not(monkeypatch, rs, va, pcr, calls, with_price, without, unavailable):
    assert _l5(monkeypatch, rs, va, pcr, calls).passed is with_price
    got = _l5(monkeypatch, rs, va, pcr, calls, price_on=False)
    assert got.passed is without and got.data["unavailable"] is unavailable
    checks = got.data["checks"]
    assert [bool(checks[c].get("recorded_only")) for c in ("relative_strength", "volume_accumulation", "put_call_ratio", "unusual_calls")] == [True, True, False, False]
    assert not [c for c in _l5(monkeypatch, rs, va, pcr, calls).data["checks"].values() if "recorded_only" in c]


def test_the_chain_asks_l5_as_the_book_says_and_claude_is_told():
    from backend.gate import chain
    from backend.gate.types import LockResult
    for on in (True, False):
        cfg = {**demo_cfg(**{PRICE: on}), "l0_portfolio_loss_cap_max": 100.0}
        ctx = chain.build_base_context({"ticker": "NVDA", "sector": "Technology"}, {"balance": 2000.0, "sector_exposure": {}}, cfg,
                                       starting_balance=2000.0, gate_history_fn=lambda t, limit: [])
        assert (ctx.get("price_group") == "off") is (not on)
        assert ("judge nothing in this book" in l6_review.instruction(ctx)) is (not on)
        ok = LockResult.pass_(lock_id=1, score=1.0, reason="", data={"rule_states": {}})
        with patch("backend.gate.chain.l1_eligibility_evaluate", return_value=ok), \
             patch("backend.gate.chain.l2_risk.earnings_lock", return_value=(ok, "pass")), \
             patch("backend.gate.chain.l3_score_evaluate", return_value=LockResult.pass_(lock_id=3, score=1.0, reason="", data={"effective_threshold": 0.5})), \
             patch("backend.gate.chain.l4_sentiment_evaluate", return_value=ok), \
             patch("backend.gate.chain.l5_positioning_evaluate", return_value=LockResult.fail(lock_id=5, reason="x", data={})) as l5:
            chain.evaluate_chain("NVDA", "Technology", 0.9, ctx, cfg)
        assert l5.call_args.kwargs["price_on"] is on


def test_check_50_takes_the_row_s_word_for_a_price_that_judged_nothing(tmp_path, monkeypatch):
    import sqlite3

    from audit import checks_code
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data/apex.db")
    no, yes, noted = {"pass": False}, {"pass": True}, {"pass": False, "recorded_only": True}
    for table in ("live_gate_history", "demo_gate_history"):
        con.execute(f"CREATE TABLE {table} (ticker, timestamp, l5_positioning_checks, gate_decision, l5_positioning_pass)")
    for table, name, price in (("demo_gate_history", "RECORDED", noted), ("demo_gate_history", "PASSED_BY", no), ("live_gate_history", "LIVE", no)):
        con.execute(f"INSERT INTO {table} VALUES (?, '2026-12-29T15:00:00+00:00', ?, 'TRADE_EXECUTED', 1)",
                    (name, json.dumps({"relative_strength": price, "volume_accumulation": price, "put_call_ratio": yes, "unusual_calls": no})))
    con.commit()
    flags = []
    monkeypatch.setattr(checks_code, "REPO", tmp_path)
    monkeypatch.setattr(checks_code, "flag", lambda n, name, sev, where, text: flags.append((sev, text.split(" @ ")[0])))
    checks_code.check50()
    assert flags == [("CRITICAL", "live LIVE"), ("CRITICAL", "demo PASSED_BY")]


def test_a_place_is_a_name_s_own_turn_only_while_one_is_free():
    assert gate_runner._needs(3, 4, 0.0, 0.05) == 0.0 and gate_runner._needs(4, 4, 0.0, 0.05) == float("inf")
    assert gate_runner._needs(4, 4, 0.6, 0.05) == 0.63 and gate_runner._needs(5, 4, 0.6, 0.05) == 0.66
