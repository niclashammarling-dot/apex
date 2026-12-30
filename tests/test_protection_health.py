"""CHECK 92 — live position protection health (2026-10-18). Each fault is held closed
by a synthetic fixture on which the check must raise; a broker failure must surface as
"did not evaluate", never as a clean row."""
import sqlite3
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from backend.live_trades_tracker import _protection_first_cycle as REAL_HOOK   # before the conftest stub
from backend.protection_health import evaluate

POS   = {"ticker": "AAA", "qty": 3.0, "side": "long", "current_price": 100.0}
TRADE = {"ticker": "AAA", "alpaca_order_id": "p1"}


def _order(stop=90.0, status="held", qty=3.0, filled=0.0):
    return {"legs": [{"order_type": "limit", "status": "new", "stop_price": None},
                     {"order_type": "stop", "status": status, "stop_price": stop, "qty": qty, "filled_qty": filled}]}


def test_protected_position_is_clean():
    assert evaluate([POS], [TRADE], lambda _id: _order()) == []


def test_stop_at_or_above_the_last_trade_raises():      # a split the legs were not adjusted for
    found = evaluate([{**POS, "current_price": 45.0}], [TRADE], lambda _id: _order(stop=90.0))
    assert [f["severity"] for f in found] == ["CRITICAL"] and "at or above" in found[0]["what"]


def test_no_resting_stop_raises():
    for order in ({"legs": [{"order_type": "limit", "status": "new"}]}, _order(status="filled"), _order(status="replaced")):
        found = evaluate([POS], [TRADE], lambda _id, o=order: o)
        assert [f["severity"] for f in found] == ["CRITICAL"] and "no resting STOP" in found[0]["what"]


def test_no_resting_take_profit_warns():             # R024: a cancelled stop leg took the TP with it
    for tp in ({"order_type": "limit", "status": "canceled", "stop_price": None}, None):
        legs = ([tp] if tp else []) + [{"order_type": "stop", "status": "held", "stop_price": 90.0, "qty": 3.0}]
        found = evaluate([POS], [TRADE], lambda _id, l=legs: {"legs": l})
        assert [f["severity"] for f in found] == ["WARNING"] and "no resting take-profit" in found[0]["what"]


def test_short_position_raises():                       # both bracket legs filled
    found = evaluate([{**POS, "qty": -3.0, "side": "short"}], [TRADE], lambda _id: _order())
    assert [f["severity"] for f in found] == ["CRITICAL"] and "short" in found[0]["what"]


def test_a_stop_over_other_shares_than_are_held_raises():
    """2026-12-30: that a stop rests was read, and not over how much. A split the broker does not carry to the order gives both shapes."""
    for stop, says in ((2.0, "covers 2 of the 3 shares held: the rest stand without one"), (6.0, "covers 6 of the 3 shares held: when it fills the account is short")):
        found = evaluate([POS], [TRADE], lambda _id, q=stop: _order(qty=q))
        assert [f["severity"] for f in found] == ["CRITICAL"] and says in found[0]["what"]
    assert evaluate([POS], [TRADE], lambda _id: _order(qty=5.0, filled=2.0, status="partially_filled")) == []     # two are sold, three are left
    found = evaluate([POS], [TRADE], lambda _id: _order(qty=None))
    assert [f["severity"] for f in found] == ["WARNING"] and found[0]["what"].startswith("did not evaluate")


def test_a_stop_far_under_the_trades_own_raises_and_a_dividends_step_does_not():
    trade = {**TRADE, "id": 7, "sl_price": 90.0}
    assert evaluate([POS], [trade], lambda _id: _order(stop=89.2)) == []           # Alpaca lowers a resting order by an ordinary dividend
    assert evaluate([POS], [trade], lambda _id: _order(stop=95.0), ratchet_levels={7: 95.0}) == []
    found = evaluate([POS], [trade], lambda _id: _order(stop=45.0))
    assert [f["severity"] for f in found] == ["CRITICAL"] and "50.0% under the trade's own 90.00" in found[0]["what"]


def test_broker_failure_is_a_finding_not_silence():
    def boom(_id):
        raise RuntimeError("503")
    found = evaluate([POS], [TRADE], boom)
    assert [f["severity"] for f in found] == ["WARNING"] and found[0]["what"].startswith("did not evaluate")


def _run92(tmp_path, monkeypatch, fetch):
    from audit import _audit_core as core
    from audit import checks_gate as cg
    (tmp_path / "data").mkdir(exist_ok=True)
    conn = sqlite3.connect(tmp_path / "data/apex.db")
    conn.execute("CREATE TABLE IF NOT EXISTS alert_latches (key TEXT PRIMARY KEY, set_at TEXT)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(cg, "REPO", tmp_path)
    monkeypatch.setattr(core, "REPO", tmp_path)
    core.findings.clear()
    cg.check92(fetch=fetch)
    return [(f[0], f[2]) for f in core.findings]


def test_check92_flags_each_fault(tmp_path, monkeypatch):
    fetch = ([{**POS, "current_price": 45.0}, {"ticker": "BBB", "qty": -1.0, "side": "short"}], [TRADE],
             lambda _id: _order(stop=90.0))
    assert _run92(tmp_path, monkeypatch, fetch) == [(92, "CRITICAL"), (92, "CRITICAL")]


def test_check92_clean_and_broken_evaluator(tmp_path, monkeypatch):
    assert _run92(tmp_path, monkeypatch, ([POS], [TRADE], lambda _id: _order())) == []
    with patch("backend.protection_health.evaluate", side_effect=KeyError("qty")):
        assert _run92(tmp_path, monkeypatch, ([POS], [TRADE], lambda _id: _order())) == [(92, "CRITICAL")]


def test_check92_a_stop_nobody_could_read_is_as_bad_as_one_that_is_gone(tmp_path, monkeypatch):
    def silent(_id):
        raise RuntimeError("503")
    assert _run92(tmp_path, monkeypatch, ([POS], [TRADE], silent)) == [(92, "CRITICAL")]


def test_check92_tells_of_a_position_the_book_has_no_row_for(tmp_path, monkeypatch):
    """HON 2026-08-06's mirror: the exit cycle asks in the session, and no night had asked."""
    from audit import _audit_core as core
    held = [POS, {"ticker": "HON", "qty": 5.0, "side": "long", "current_price": 230.0}]
    assert _run92(tmp_path, monkeypatch, (held, [TRADE], lambda _id: _order())) == [(92, "CRITICAL")]
    assert core.findings[0][3] == "Alpaca:HON:no row" and "nothing here sells it" in core.findings[0][4]


def test_check92_tells_of_a_stop_that_was_gone_in_the_middle_of_the_session(tmp_path, monkeypatch):
    """VTR 2026-12-11 and TMO 2026-12-15: whole at the first cycle and closed by night, five minutes without a stop between, nothing found."""
    from audit import checks_gate as cg
    held = ([POS], [TRADE], lambda _id: _order())
    assert _run92(tmp_path, monkeypatch, held) == []
    today = datetime.now(ZoneInfo("America/New_York")).date()
    conn = sqlite3.connect(tmp_path / "data/apex.db")
    conn.executemany("INSERT INTO alert_latches VALUES (?, ?)", [
        (f"without_stop:VTR:{today}", f"{today}T14:31:03+00:00"),
        (f"without_stop:TMO:{today - timedelta(days=1)}", f"{today - timedelta(days=1)}T14:31:09+00:00"),      # told the day before
        ("untracked:HON", f"{today}T14:31:03+00:00")])
    conn.commit()
    assert _run92(tmp_path, monkeypatch, held) == [(92, "CRITICAL")]
    from audit import _audit_core as core
    assert core.findings[0][3] == f"Alpaca:VTR:{today}" and "14:31:03" in core.findings[0][4]
    conn.execute("DROP TABLE alert_latches")
    conn.commit()
    conn.close()
    core.findings.clear()
    cg.check92(fetch=held)
    assert [(f[0], f[2]) for f in core.findings] == [(92, "CRITICAL")] and "did not evaluate" in core.findings[0][4]


class _Broker:
    def __init__(self, order):
        self.order, self.calls = order, 0

    def get_order_by_id(self, _id):
        self.calls += 1
        return self.order


@pytest.fixture
def hook(monkeypatch):
    import backend.live_trades_tracker as ltt
    monkeypatch.setattr(ltt, "_protection_checked_on", None)
    monkeypatch.setattr("backend.scheduler.is_market_open", lambda: True)
    return REAL_HOOK


def test_first_cycle_hook_alerts_once_per_session(hook):
    broker = _Broker(_order(stop=90.0))
    with patch("backend.alerts._dispatch") as dispatch:
        hook([{**POS, "current_price": 45.0}], [TRADE], broker)
        hook([{**POS, "current_price": 45.0}], [TRADE], broker)   # same session: not again
    assert dispatch.call_count == 1 and broker.calls == 1


def test_first_cycle_hook_retries_after_a_failed_evaluation(hook):
    class Flaky(_Broker):
        def get_order_by_id(self, _id):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("timeout")
            return self.order
    broker = Flaky(_order())
    hook([POS], [TRADE], broker)
    hook([POS], [TRADE], broker)
    hook([POS], [TRADE], broker)
    assert broker.calls == 2          # failed once, evaluated once, then done for the session


def test_hook_does_nothing_when_the_market_is_closed(hook, monkeypatch):
    monkeypatch.setattr("backend.scheduler.is_market_open", lambda: False)
    broker = _Broker(_order())
    hook([POS], [TRADE], broker)
    assert broker.calls == 0


# 2026-11-07, from OXY 11-04: the first cycle ran 54 s into the session, the price had crossed a correctly levelled
# stop inside the first minute, the leg filled four minutes later, and the mail said "unprotected".
LEVELLED = {"ticker": "AAA", "alpaca_order_id": "p1", "id": 94, "sl_price": 59.15}
CROSSED = {**POS, "current_price": 59.01}


def test_a_crossed_stop_at_the_trades_level_is_fill_pending_not_unprotected():
    found = evaluate([CROSSED], [LEVELLED], lambda _id: _order(stop=59.15))
    assert [(f["severity"], f.get("kind")) for f in found] == [("WARNING", "fill_pending")]
    assert "price through the stop, fill pending" in found[0]["what"]


def test_a_crossed_stop_at_neither_level_stays_critical():
    found = evaluate([CROSSED], [LEVELLED], lambda _id: _order(stop=61.00))
    assert [f["severity"] for f in found] == ["CRITICAL"] and "not the trade's stop" in found[0]["what"]


def test_the_ratchets_last_level_is_the_expected_stop():
    # the ratchet moved the leg to 60.10; the row's sl_price is the entry stop
    found = evaluate([{**POS, "current_price": 60.0}], [LEVELLED], lambda _id: _order(stop=60.10),
                     ratchet_levels={94: 60.10})
    assert [f["severity"] for f in found] == ["WARNING"]
    found = evaluate([{**POS, "current_price": 60.0}], [LEVELLED], lambda _id: _order(stop=60.10))
    assert [f["severity"] for f in found] == ["CRITICAL"]           # without the ratchet level it matches neither


def test_a_crossed_levelled_stop_still_resting_with_the_market_closed_is_critical():
    found = evaluate([CROSSED], [LEVELLED], lambda _id: _order(stop=59.15), market_open=False)
    assert [f["severity"] for f in found] == ["CRITICAL"] and "did not fill" in found[0]["what"]


def test_first_cycle_rereads_fill_pending_and_escalates_the_second_sighting(hook, monkeypatch):
    import backend.live_trades_tracker as ltt
    monkeypatch.setattr(ltt, "_fill_pending", {})
    broker = _Broker(_order(stop=59.15))
    with patch("backend.alerts._dispatch") as dispatch:
        hook([CROSSED], [LEVELLED], broker)              # first sighting: WARNING, no mail, check stays open
        assert dispatch.call_count == 0 and ltt._protection_checked_on is None
        hook([CROSSED], [LEVELLED], broker)              # next cycle, still crossed and resting: CRITICAL
        assert dispatch.call_count == 1 and "still unfilled at the next cycle" in dispatch.call_args[0][1]


def test_first_cycle_closes_once_the_stop_filled(hook, monkeypatch):
    import backend.live_trades_tracker as ltt
    monkeypatch.setattr(ltt, "_fill_pending", {})
    broker = _Broker(_order(stop=59.15))
    with patch("backend.alerts._dispatch") as dispatch:
        hook([CROSSED], [LEVELLED], broker)
        hook([], [LEVELLED], broker)                     # filled: the position is gone, nothing pending
    assert dispatch.call_count == 0 and ltt._protection_checked_on is not None and ltt._fill_pending == {}


# 2026-12-11, from WELL 12-07 (live_trades 105), the mirror of OXY 11-04: the take-profit (257.19) triggered at the
# open, the bracket cancelled the stop at 14:30:50 UTC, the check read it at 14:31:35, the fill came at 14:36:00, and
# the mail said "unprotected". The last trade is the 14:31 minute bar's close: under the limit, so the rule must not
# lean on the price. The take-profit leg's status in that read was not logged; "new" is inferred (no filled leg was
# found four seconds later).
WELL_POS = {"ticker": "WELL", "qty": 4.0, "side": "long", "current_price": 257.135}
WELL_TRADE = {"ticker": "WELL", "alpaca_order_id": "8bfb58e5", "id": 105, "sl_price": 228.07}


def _well(stop="canceled", tp="new"):
    return {"legs": [{"order_type": "limit", "status": tp, "limit_price": 257.19, "stop_price": None},
                     {"order_type": "stop", "status": stop, "limit_price": None, "stop_price": 252.34, "qty": 4.0}]}


def test_a_triggered_take_profit_is_fill_pending_not_unprotected():
    for tp in ("new", "partially_filled"):
        found = evaluate([WELL_POS], [WELL_TRADE], lambda _id, s=tp: _well(tp=s))
        assert [(f["severity"], f.get("kind")) for f in found] == [("WARNING", "fill_pending")]
        assert "take-profit triggered, fill pending" in found[0]["what"]


def test_a_cancelled_stop_stays_critical_without_a_live_take_profit_or_an_open_market():
    both_gone = evaluate([WELL_POS], [WELL_TRADE], lambda _id: _well(tp="canceled"))     # R024: a cancel takes both
    closed = evaluate([WELL_POS], [WELL_TRADE], lambda _id: _well(), market_open=False)  # the nightly read
    rejected = evaluate([WELL_POS], [WELL_TRADE], lambda _id: _well(stop="rejected"))    # never protected
    for found in (both_gone, closed, rejected):
        assert [f["severity"] for f in found] == ["CRITICAL"] and "no resting STOP" in found[0]["what"]


def test_first_cycle_escalates_a_take_profit_still_unfilled_and_closes_once_it_filled(hook, monkeypatch):
    import backend.live_trades_tracker as ltt
    monkeypatch.setattr(ltt, "_fill_pending", {})
    broker = _Broker(_well())
    with patch("backend.alerts._dispatch") as dispatch:
        hook([WELL_POS], [WELL_TRADE], broker)           # WELL's first cycle: WARNING, no mail, check stays open
        assert dispatch.call_count == 0 and ltt._protection_checked_on is None
        hook([WELL_POS], [WELL_TRADE], broker)           # still unfilled five minutes on: no stop, so CRITICAL
        assert dispatch.call_count == 1
        assert "triggered take-profit still unfilled at the next cycle" in dispatch.call_args[0][1]
        hook([], [WELL_TRADE], broker)                   # filled: the position is gone
    assert dispatch.call_count == 1 and ltt._protection_checked_on is not None and ltt._fill_pending == {}


def test_no_take_profit_warning_is_not_raised_beside_a_fill_pending_stop():
    # R091 a, MRNA 11-13 (live_trades 109): TP cancelled 14:30:02 UTC by the stop's trigger, read 14:30:56 at 224.69
    # under the 224.89 stop, filled 14:32:07
    pos = {"ticker": "MRNA", "qty": 4.0, "side": "long", "current_price": 224.69}
    trade = {"ticker": "MRNA", "alpaca_order_id": "f3c556f0", "id": 109, "sl_price": 224.89}
    legs = {"legs": [{"order_type": "limit", "status": "canceled", "stop_price": None},
                     {"order_type": "stop", "status": "new", "stop_price": 224.89, "qty": 4.0}]}
    found = evaluate([pos], [trade], lambda _id: legs)
    assert [(f["severity"], f.get("kind")) for f in found] == [("WARNING", "fill_pending")]
    # a mis-levelled stop did not trigger the cancel: both findings stand
    found = evaluate([pos], [{**trade, "sl_price": 200.0}], lambda _id: legs)
    assert [f["severity"] for f in found] == ["CRITICAL", "WARNING"]
