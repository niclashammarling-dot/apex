"""The last stop (R242 c, Niclas 2026-12-24: "242: c tar vi"): 20 % under the highest the account has had, in both books, on closed trades,
moved by no automatic lift and lifted by a person alone. Until then it was counted from the starting balance, for each name in the chain.
The trades are planted (synthetic)."""
import json
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest

from backend.gate import l0_portfolio as l0
from backend.gate import lock_codes
from backend.gate.lock_codes import FAIL, PASS
from backend.gate.lock_codes import rule_key as K
from tests.book_cfg import demo_cfg, live_cfg
from tests.test_m4_reset import (  # noqa: F401 — its fixtures
    ACCT,
    _live,
    _t,
    client,
    fresh_db,
)

GUARD = 0.2


def _read(rows, reset=None, lifted=None):
    return l0.evaluate(ACCT, rows, 10_000.0, l0.LIVE, reset, guard_max=GUARD, guard_lifted=lifted)


def test_it_follows_the_account_up_and_is_not_counted_from_the_start():
    up = _t(4_000.0, "2026-08-01T15:00:00+00:00")
    at, above = [up, _t(-2_800.0)], [up, _t(-2_799.0)]                          # 20 % under 14,000 is 11,200, over what the account began with
    assert _read(at)["reason"] == l0.HALT_GUARD and _read(at)["guard"] == {"equity": 11_200.0, "peak": 14_000.0, "drawdown": 0.2, "max": GUARD, "failed": True}
    assert _read(above)["reason"] == l0.HALT_DRAWDOWN                          # M4's own halt at 16 %, which lifts itself
    assert _read([up, _t(-2_000.0)])["reason"] is None


def test_a_halt_that_lifted_itself_does_not_move_it():
    first, then = _t(-1_600.0, "2026-10-01T15:00:00+00:00"), _t(-400.0, "2026-10-20T15:00:00+00:00")
    lifted = {"id": 1, "reset_at": "2026-10-08T15:00:00+00:00", "equity": 8_400.0}
    assert _read([first], lifted)["reason"] is None                              # 16 % under, lifted: buys again
    v = _read([first, then], lifted)
    assert v["drawdown"]["drawdown"] < 0.05 and v["reason"] == l0.HALT_GUARD    # 4.8 % on, the account is 20 % under its highest
    assert l0.rule_verdicts(v)[l0.HALT_GUARD] == FAIL and l0.rule_verdicts(v)[l0.HALT_DRAWDOWN] == PASS


def test_a_persons_lift_begins_it_anew_from_where_the_account_stands():
    rows = [_t(-2_500.0, "2026-10-01T15:00:00+00:00")]
    person = {"id": 1, "reset_at": "2026-10-08T15:00:00+00:00", "equity": 7_500.0}
    assert _read(rows)["reason"] == l0.HALT_GUARD and _read(rows, person, person)["reason"] is None
    later = [*rows, _t(-1_500.0, "2026-10-20T15:00:00+00:00")]                   # 20 % under 7,500
    assert _read(later, person, person)["reason"] == l0.HALT_GUARD


def test_the_cycles_reason_is_the_stop_its_verdicts_name():
    for rows, reason in (([_t(-2_000.0)], l0.HALT_GUARD), ([_t(-1_600.0)], l0.HALT_DRAWDOWN)):
        v, states = _read(rows), {}
        for ident, verdict in l0.rule_verdicts(v).items():
            assert lock_codes.put(states, ident, verdict)
        assert v["reason"] == reason and lock_codes.stop_of(states) == (0, reason)


def test_nothing_lifts_it_but_a_person_and_the_button_says_whose_the_row_is(client, fresh_db):  # noqa: F811
    c, hdr, _ = client
    rows = [_t(-2_000.0, "2026-10-01T15:00:00+00:00")]
    with _live(rows):
        now = l0.rule1_now("live")
        assert now["guard"]["failed"] and now["failed"] and now["lifts_itself_on"] is None and now["guard"]["room"] == 0
        assert l0.lift_if_due("live", date(2027, 6, 1)) is None and fresh_db.list_m4_resets() == []
        r = c.post("/api/ops/m4-reset", json={"book": "live", "reason": "read the trades, the orders are right"}, headers=hdr)
        assert r.status_code == 200, r.text
        rec = r.json()
        assert (rec["rule"], rec["equity"], rec["peak"], round(rec["drawdown"], 6)) == (l0.HALT_GUARD, 8_000.0, 10_000.0, 0.2)
        after = l0.evaluate_live(ACCT, 10_000.0, GUARD)
        assert after["reason"] is None and after["guard"]["peak"] == after["drawdown"]["peak"] == 8_000.0       # both counts begin anew
        assert fresh_db.latest_guard_lift("live")["id"] == rec["id"] and fresh_db.latest_guard_lift("demo") is None
        again = c.post("/api/ops/m4-reset", json={"book": "live", "reason": "again"}, headers=hdr)
        assert again.status_code == 409 and "nor does the last stop" in again.json()["detail"]


def test_a_row_of_the_halts_own_is_not_a_lift_of_the_last_stop(fresh_db):  # noqa: F811
    now = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()                          # a minute's room: this computer's clock steps back
    fresh_db.insert_m4_reset("live", l0.HALT_DRAWDOWN, 8_400.0, 10_000.0, 0.16, l0.LIFTED_ITSELF, "abc", False)
    assert fresh_db.latest_guard_lift("live") is None and fresh_db.latest_m4_reset("live")["reset_at"] >= now
    with _live([_t(-1_600.0, "2026-10-01T15:00:00+00:00"), _t(-400.0, "2099-01-01T15:00:00+00:00")]):
        assert l0.evaluate_live(ACCT, 10_000.0, GUARD)["reason"] == l0.HALT_GUARD
        assert l0.rule1_now("live")["guard"]["failed"] and not l0.rule1_now("live")["failed"]


def test_both_runners_stop_before_any_name_and_live_says_that_somebody_has_to(fresh_db):  # noqa: F811
    from backend.gate import gate_runner, gate_runner_live
    from backend.gate.cycle import GateCycle
    from tests.test_gate_runners import (
        _demo_cfg,
        _demo_patches,
        _live_cfg,
        _live_patches,
        _signal,
    )
    fell = {"exit_price": 1.0, "exited_at": datetime.now(UTC).isoformat(), "timestamp": "2026-12-28T14:31:00+00:00", "notional": 1000.0, "signal_class": "in_session"}
    for run, patches, planted, cfg in ((gate_runner.run, _demo_patches, "backend.db.demo_m4_rows", _demo_cfg), (gate_runner_live.run, _live_patches, "backend.db.live_sample_rows", _live_cfg)):
        start = cfg()["starting_balance"]
        cycle, rows = GateCycle.unrecorded(), [{**fell, "pnl": -0.2 * start}]
        with ExitStack() as st:
            mocks = [st.enter_context(p) for p in patches(candidates=[_signal()])]
            st.enter_context(patch(planted, return_value=(rows, 0.0, -0.2 * start) if run is gate_runner.run else rows))
            st.enter_context(patch("backend.wallet._daily_realized_loss", return_value=0.0))
            st.enter_context(patch("backend.gate.gate_runner_live.set_alert_latch", return_value=True))
            mail = st.enter_context(patch("backend.alerts.alert_gate_blocked"))
            assert run(cycle) == [] and mocks
        assert cycle.reason == l0.HALT_GUARD
        if run is gate_runner_live.run:
            said = mail.call_args.args[0]
            assert mail.call_count == 1 and "drawdown_guard" in said and "20.00%" in said and "peak $10,000.00" in said and "somebody has to, in Settings, M4 reset" in said
        else:
            mail.assert_not_called()


def test_the_page_says_that_the_book_waits_for_somebody(fresh_db):  # noqa: F811
    from backend import cockpit
    with _live([_t(-2_000.0, "2026-10-01T15:00:00+00:00")]):
        halt = cockpit.risk("live")["halt"]
    assert halt["halted"] and halt["lifts_itself_on"] is None and halt["room"] <= 0
    with _live([_t(-1_600.0, "2026-10-01T15:00:00+00:00")]):
        assert cockpit.risk("live")["halt"]["lifts_itself_on"]                    # M4's own says the day
    assert "somebody has to lift it" in cockpit.WORDS[(0, "drawdown_guard")]


def test_a_row_of_before_reads_as_it_did():
    """The chain's guard of before 2026-12-28 stopped one name after L5; M4's three had passed for the cycle."""
    states = {K(0, "halt_m4_drawdown"): PASS, K(0, "loss_cap"): PASS, K(0, "halt_m4_expectancy"): PASS, K(1, "regime"): PASS,
              K(5, "leading"): PASS, K(2, "etf"): PASS, K(0, "drawdown_guard"): FAIL}
    assert lock_codes.codes_for(states, executed=False) == ("FILTERED_L0_PORTFOLIO", "FILTERED_L0_PORTFOLIO_DRAWDOWN_GUARD")
    row = {"rule_states": json.dumps(states), "timestamp": "2026-07-02T16:42:00+00:00", "stop_code": "FILTERED_L0_PORTFOLIO_DRAWDOWN_GUARD"}
    got = lock_codes.decorate_rows([row], "live")[0]
    assert got["lock_states"][0] == "fail" and got["badge"] == "L0 DRAWDOWN GUARD"
    assert "FILTERED_L0_PORTFOLIO_DRAWDOWN_GUARD" in lock_codes.COOLOFF_STOPS      # the set history's cooloff is read by


@pytest.mark.parametrize("cfg", [demo_cfg, live_cfg])
def test_both_files_hold_the_ruled_limit(cfg):
    assert cfg()["l0_portfolio_drawdown_guard_max"] == GUARD
