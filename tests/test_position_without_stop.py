"""
A live position whose stop is gone in the middle of a session (2026-12-30, from Niclas's question on R256: "Vad betyder: ingen position utan stop loss?").

close_position cancels the resting legs and then sells. Twice the sale was refused (VTR 2026-12-11, TMO 2026-12-15) and the shares stood five
minutes with nothing at the broker to sell them; the first cycle's read was made seconds before and the night's hours after, so nothing said it.
"""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

import backend.live_trades_tracker as ltt
from backend import alerts
from backend.db import get_db, init_db, insert_live_trade
from tests.book_cfg import live_cfg

init_db()
REFUSED = Exception('{"available":"0","code":40310000,"existing_qty":"5","held_for_orders":"5","message":"insufficient qty available for order"}')
STOP = {"id": "s1", "ticker": "VTR", "side": "sell", "type": "stop", "status": "held", "client_order_id": None}
TARGET = {**STOP, "id": "t1", "type": "limit", "status": "new"}


class _Broker:
    def __init__(self, orders):
        self.orders = orders

    def get_open_orders(self, ticker):
        if isinstance(self.orders, Exception):
            raise self.orders
        return self.orders


def _latches():
    conn = get_db()
    try:
        return [r[0] for r in conn.execute("SELECT key FROM alert_latches WHERE key LIKE 'without_stop:%'")]
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _clean():
    yield
    conn = get_db()
    try:
        conn.execute("DELETE FROM live_trades")
        conn.execute("DELETE FROM alert_latches")
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("orders", [
    [],                                              # both legs cancelled: the two real cases
    [TARGET],                                        # a target is no stop
    [{**STOP, "status": "pending_cancel"}],          # a leg on its way out is no stop
    [{**STOP, "side": "buy"}],
])
def test_a_refused_close_with_no_stop_left_is_told_once(orders):
    with patch("backend.alerts._dispatch") as sent:
        ltt._tell_if_without_stop("VTR", REFUSED, _Broker(orders))
        ltt._tell_if_without_stop("VTR", REFUSED, _Broker(orders))       # the next cycle, refused again
    assert sent.call_count == 1 and "VTR" in sent.call_args[0][0] and "no stop order rests" in sent.call_args[0][1]
    assert _latches() == [f"without_stop:VTR:{datetime.now(ZoneInfo('America/New_York')).date()}"]


@pytest.mark.parametrize(("refused", "orders"), [
    (REFUSED, [TARGET, STOP]),                                           # the cancel did not take: the stop still rests
    (Exception("position not found"), []),                               # nothing is held
    (Exception('{"code":40410000,"message":"position does not exist"}'), []),
])
def test_a_position_that_is_protected_or_gone_is_not_told_of(refused, orders):
    with patch("backend.alerts._dispatch") as sent:
        ltt._tell_if_without_stop("VTR", refused, _Broker(orders))
    assert not sent.called and _latches() == []


def test_a_broker_that_does_not_answer_is_told_as_such_and_never_raises():
    with patch("backend.alerts._dispatch") as sent:
        ltt._tell_if_without_stop("TMO", REFUSED, _Broker(RuntimeError("503")))
    assert "could not be read (RuntimeError: 503)" in sent.call_args[0][1] and len(_latches()) == 1
    with patch("backend.alerts._dispatch", side_effect=RuntimeError("mail")):
        ltt._tell_if_without_stop("AAA", REFUSED, _Broker([]))


def _open(ticker):
    return insert_live_trade({"timestamp": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(), "ticker": ticker, "sector": "RealEstate", "alpaca_order_id": f"ord-{ticker}",
                              "entry_price": 100.0, "qty": 5.0, "notional": 500.0, "tp_price": 106.0, "sl_price": 94.0})


def test_the_time_stop_asks_when_its_close_is_refused():
    _open("VTR")
    with patch("backend.live_trades_tracker.LIVE_ENABLED", True), \
         patch("backend.live_config.get_live_config", return_value=live_cfg({"max_hold_days": 0})), \
         patch("backend.brokers.alpaca.get_positions", return_value=[{"ticker": "VTR", "qty": 5.0, "side": "long", "current_price": 90.0}]), \
         patch("backend.brokers.alpaca.get_order_by_id", return_value={"status": "filled", "filled_qty": 5, "legs": []}), \
         patch("backend.brokers.alpaca.close_position", side_effect=REFUSED), \
         patch("backend.brokers.alpaca.get_orders", return_value=[]), \
         patch("backend.brokers.alpaca.get_open_orders", return_value=[]), \
         patch("backend.live_trades_tracker._current_price", return_value=90.0), \
         patch("backend.alerts._dispatch") as sent:
        assert ltt.check_live_exits() == []
    assert [c[0][0] for c in sent.call_args_list if "without its stop" in c[0][0]] and len(_latches()) == 1


def test_the_regime_exit_asks_too():
    import inspect
    source = inspect.getsource(ltt.check_live_regime_exits)
    assert source.count("broker.close_position(") == source.count("_tell_if_without_stop(") == 1


def test_the_alert_is_no_ledger_item_of_its_own_since_the_nightly_check_is(tmp_path, monkeypatch):
    monkeypatch.setattr(alerts, "RUNTIME_CRITICALS", tmp_path / "r.jsonl")
    alerts.alert_position_without_stop("VTR", "no stop order rests at the broker", "refused")
    assert not (tmp_path / "r.jsonl").exists()
    alerts.alert_position_untracked("VTR")                                # the control: a ledger alert is written
    assert json.loads((tmp_path / "r.jsonl").read_text())["alert"].endswith("alert_position_untracked")
