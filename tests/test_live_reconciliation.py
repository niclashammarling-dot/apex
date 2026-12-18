"""
Sanity tests for the UNRECONCILED position-wipe path (2026-08-06 HON incident,
CHECK 66). Confirms the full chain fires before the mechanism is relied on
for real: freeze (no fabricated exit) → alert → gate refusal → audit CRITICAL.
Also covers the mirror direction (broker holds an untracked position) and
the resolve_unreconciled() sign-off path.
"""
import os
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from backend.config import L0_PORTFOLIO_LOSS_CAP_MAX
from backend.db import (
    close_live_trade,
    get_db,
    get_open_live_trades,
    get_unreconciled_live_trades,
    init_db,
    insert_live_trade,
    mark_live_trade_unreconciled,
    reopen_unreconciled,
    resolve_unreconciled,
)
from tests.book_cfg import live_cfg

init_db()


@pytest.fixture(autouse=True)
def _clean_live_trades_between_tests():
    """
    2026-09-10, design review: conftest.py's DB redirect is session-scoped
    with no per-test reset, so every _open_trade() row this file's tests
    create stayed OPEN for the rest of the suite — confirmed directly: the
    escalation and contradiction tests below pass individually and fail
    under the full suite with extra alert_mock calls traced to leftover
    rows from earlier tests being swept up by a later check_live_exits().
    Function-scoped, this file only — the temp DB file itself stays shared
    (that part is fine and cheap), only the rows this file's own tests
    create get cleared between tests so they can't leak into each other.
    """
    yield
    conn = get_db()
    try:
        conn.execute("DELETE FROM live_trades")
        conn.execute("DELETE FROM alert_latches")
        conn.commit()
    finally:
        conn.close()


class TestOrderStatusExtraction:
    """
    Regression coverage for the str(enum) gotcha: alpaca-py's OrderStatus is a
    str-mixin Enum, but str(member) returns "OrderStatus.CANCELED" (Enum's
    __str__), not the plain "canceled" value every consumer expects. This is
    what let a canceled parent order be silently misread as "still pending"
    forever in the reconciliation branch (2026-08-06 HON incident diagnosis).
    """

    def test_enum_value_helper_unwraps_alpaca_enums(self):
        from alpaca.trading.enums import OrderStatus, OrderSide
        from backend.brokers.alpaca import _enum_value

        assert _enum_value(OrderStatus.CANCELED) == "canceled"
        assert str(OrderStatus.CANCELED) != "canceled"  # pin the gotcha itself
        assert _enum_value(OrderSide.SELL) == "sell"
        assert _enum_value(None) is None
        assert _enum_value("already-plain") == "already-plain"  # passthrough

    def test_get_order_by_id_returns_plain_values_not_enum_repr(self):
        from alpaca.trading.enums import OrderStatus, OrderSide, OrderType
        import uuid as uuid_mod

        class _FakeOrder:
            id = uuid_mod.uuid4()
            symbol = "HON"
            status = OrderStatus.CANCELED
            filled_avg_price = None
            filled_qty = 0
            filled_at = None   # alpaca-py Order always carries it (Optional[datetime])
            legs = []

        with patch("backend.brokers.alpaca._client") as client_mock:
            client_mock.return_value.get_order_by_id.return_value = _FakeOrder()
            from backend.brokers.alpaca import get_order_by_id
            result = get_order_by_id(str(_FakeOrder.id))

        assert result["status"] == "canceled"
        assert "OrderStatus" not in result["status"]

    def test_get_account_get_positions_get_orders_return_plain_values(self):
        """
        2026-08-07 audit sweep: get_order_by_id() was fixed for this gotcha on
        2026-08-06, but get_account()/get_positions()/get_orders() — same
        module, same enum fields — were not. That left "status": "AccountStatus.ACTIVE"
        and "side": "PositionSide.LONG" flowing to every consumer, silently
        breaking cancel_orphan_brackets()'s exact-match status guard (the
        mechanism added 2026-07-07 specifically to stop orphaned bracket legs
        creating short exposure — it could never match and had been a no-op
        since it was written) and the frontend order-side buy/sell coloring.
        """
        from alpaca.trading.enums import AccountStatus, OrderSide, OrderStatus, OrderType
        from alpaca.trading.enums import PositionSide
        import uuid as uuid_mod

        class _FakeAccount:
            equity = "1000.0"
            cash = "500.0"
            buying_power = "2000.0"
            last_equity = "990.0"
            pattern_day_trader = False
            trading_blocked = False
            account_blocked = False
            status = AccountStatus.ACTIVE

        class _FakePosition:
            symbol = "HON"
            qty = "4"
            side = PositionSide.LONG
            avg_entry_price = "249.42"
            current_price = "245.0"
            market_value = "980.0"
            cost_basis = "997.68"
            unrealized_pl = "-17.68"
            unrealized_plpc = "-0.0177"
            unrealized_intraday_pl = "-3.20"
            change_today = "0.01"

        class _FakeLeg:
            id = uuid_mod.uuid4()
            side = OrderSide.SELL
            order_type = OrderType.STOP
            status = OrderStatus.CANCELED
            qty = "4"
            filled_qty = None
            filled_avg_price = None
            filled_at = None

        class _FakeOrder:
            id = uuid_mod.uuid4()
            symbol = "HON"
            side = OrderSide.BUY
            order_type = OrderType.MARKET
            qty = "4"
            filled_qty = "4"
            filled_avg_price = "249.42"
            status = OrderStatus.FILLED
            submitted_at = None
            filled_at = None
            legs = [_FakeLeg()]

        with patch("backend.brokers.alpaca._client") as client_mock:
            client_mock.return_value.get_account.return_value = _FakeAccount()
            client_mock.return_value.get_all_positions.return_value = [_FakePosition()]
            client_mock.return_value.get_orders.return_value = [_FakeOrder()]

            from backend.brokers.alpaca import get_account, get_orders, get_positions
            acct  = get_account()
            poss  = get_positions()
            ords  = get_orders(nested=True)

        for value in (acct["status"], poss[0]["side"], ords[0]["side"],
                      ords[0]["type"], ords[0]["status"],
                      ords[0]["legs"][0]["side"], ords[0]["legs"][0]["order_type"],
                      ords[0]["legs"][0]["status"]):
            assert "." not in value, f"leaked Enum repr: {value!r}"

        # AccountStatus's own vocabulary is uppercase ("ACTIVE"); every other
        # enum here (side/type/order status) is lowercase — both are .value
        # as Alpaca defines it, not a normalization this helper should impose.
        assert acct["status"] == "ACTIVE"
        assert poss[0]["side"] == "long"
        assert ords[0]["side"] == "buy"
        assert ords[0]["status"] == "filled"
        assert ords[0]["legs"][0]["status"] == "canceled"

    def test_place_oco_exit_submits_linked_tp_sl_no_entry_leg(self):
        """
        place_oco_exit() (added alongside reopen_unreconciled(), 2026-08-10 HON
        incident) places a standalone TP/SL pair on an already-held position —
        no entry leg, order_class=OCO. First call went straight to a live
        broker with no test coverage; this pins the request shape so a second
        use doesn't repeat that.
        """
        import uuid as uuid_mod
        from alpaca.trading.enums import OrderClass

        fake_id = uuid_mod.uuid4()

        with patch("backend.brokers.alpaca._client") as client_mock:
            submitted = {}

            def _fake_submit_order(req):
                submitted["req"] = req
                order = MagicMock()
                order.id = fake_id
                return order

            client_mock.return_value.submit_order.side_effect = _fake_submit_order

            from backend.brokers.alpaca import place_oco_exit
            order_id = place_oco_exit("HON", 4, 264.39, 234.45)

        assert order_id == str(fake_id)
        req = submitted["req"]
        assert req.symbol == "HON"
        assert req.qty == 4
        assert req.side.value == "sell"
        assert req.order_class == OrderClass.OCO
        assert req.take_profit.limit_price == 264.39
        assert req.stop_loss.stop_price == 234.45
        # No entry leg — this must not be a bracket order (which would try to
        # buy more shares on top of the position already held).
        assert req.order_class != OrderClass.BRACKET

    def test_cancel_orphan_brackets_actually_matches_now(self):
        """
        Direct regression for the silenced mechanism: with real Alpaca-shaped
        status/side strings (not the mangled Enum repr), an orphaned sell leg
        on a ticker with no open position, corroborated by a filled sell on
        the same ticker, must be recognized and cancelled.
        """
        from backend.live_trades_tracker import cancel_orphan_brackets

        with patch("backend.live_trades_tracker.LIVE_ENABLED", True), \
             patch("backend.brokers.alpaca.get_positions", return_value=[]), \
             patch("backend.brokers.alpaca.get_orders", return_value=[
                 {"ticker": "TOL", "side": "buy", "status": "filled", "filled_price": 40.0,
                  "filled_at": "2026-07-01T14:00:00+00:00", "submitted_at": "2026-07-01T13:59:00+00:00", "legs": []},
                 {"ticker": "TOL", "side": "sell", "status": "new", "submitted_at": "2026-07-01T14:00:05+00:00",
                  "legs": []},
                 {"ticker": "TOL", "side": "sell", "status": "filled", "filled_price": 42.0,
                  "filled_at": "2026-07-06T15:00:00+00:00", "legs": []},
             ]), \
             patch("backend.brokers.alpaca.cancel_open_orders", return_value=1) as cancel_mock:
            n = cancel_orphan_brackets()

        assert n == 1
        cancel_mock.assert_called_once_with("TOL")

    # 2026-11-07 (codebase audit 2026-11-02 finding 1): the corroborating sell must postdate the current entry,
    # and a ticker the ledger holds is check_live_exits's. Reproduced 11-02: a CVX sell filled 10-14 (an earlier
    # trade) "proved" the close of the bracket placed 10-28, and one empty positions read cancelled both legs.
    CVX_BRACKET = {"ticker": "CVX", "side": "buy", "status": "filled", "filled_price": 150.0,
                   "filled_at": "2026-10-28T14:00:00+00:00", "submitted_at": "2026-10-28T13:59:58+00:00",
                   "legs": [{"side": "sell", "order_type": "limit", "status": "new"},
                            {"side": "sell", "order_type": "stop", "status": "held"}]}
    CVX_OLD_SELL = {"ticker": "CVX", "side": "sell", "status": "filled", "filled_price": 155.0,
                    "filled_at": "2026-10-14T15:30:00+00:00", "legs": []}

    def _sweep(self, orders, ledger=()):
        from backend.live_trades_tracker import cancel_orphan_brackets
        with patch("backend.live_trades_tracker.LIVE_ENABLED", True), \
             patch("backend.live_trades_tracker.get_open_live_trades",
                   return_value=[{"ticker": t} for t in ledger]), \
             patch("backend.brokers.alpaca.get_positions", return_value=[]), \
             patch("backend.brokers.alpaca.get_orders", return_value=orders), \
             patch("backend.brokers.alpaca.cancel_open_orders", return_value=2) as cancel_mock:
            n = cancel_orphan_brackets()
        return n, cancel_mock

    def test_an_earlier_trades_sell_fill_does_not_cancel_the_current_bracket(self):
        n, cancel_mock = self._sweep([self.CVX_BRACKET, self.CVX_OLD_SELL])
        assert n == 0
        cancel_mock.assert_not_called()

    def test_a_sell_fill_after_the_current_entry_still_cancels_the_leftover_leg(self):
        # positive control: a genuine close after the 10-28 entry, legs left resting, ticker not in the ledger
        new_sell = {**self.CVX_OLD_SELL, "filled_at": "2026-11-03T16:00:00+00:00"}
        n, cancel_mock = self._sweep([self.CVX_BRACKET, self.CVX_OLD_SELL, new_sell])
        assert n == 2
        cancel_mock.assert_called_once_with("CVX")

    def test_a_ticker_open_in_the_ledger_is_left_to_check_live_exits(self):
        new_sell = {**self.CVX_OLD_SELL, "filled_at": "2026-11-03T16:00:00+00:00"}
        n, cancel_mock = self._sweep([self.CVX_BRACKET, new_sell], ledger=("CVX",))
        assert n == 0
        cancel_mock.assert_not_called()

    def test_no_reference_time_leaves_the_order_in_place(self):
        # a resting sell with no visible entry or submission time: recency cannot be shown
        n, cancel_mock = self._sweep([{"ticker": "XYZ", "side": "sell", "status": "new", "legs": []},
                                      {"ticker": "XYZ", "side": "sell", "status": "filled", "filled_price": 9.0,
                                       "filled_at": "2026-11-03T16:00:00+00:00", "legs": []}])
        assert n == 0
        cancel_mock.assert_not_called()

    def test_cancel_orphan_brackets_leaves_uncorroborated_order_in_place(self):
        """
        2026-08-11 HON: absence from get_positions() alone, with no filled
        sell anywhere corroborating an actual close, is a suspected bad
        broker read, not a confirmed orphan. Must NOT cancel — the resting
        order is the only protection left on a position that may still be
        genuinely held.
        """
        from backend.live_trades_tracker import cancel_orphan_brackets

        with patch("backend.live_trades_tracker.LIVE_ENABLED", True), \
             patch("backend.brokers.alpaca.get_positions", return_value=[]), \
             patch("backend.brokers.alpaca.get_orders", return_value=[
                 {"ticker": "HON", "side": "sell", "status": "new", "legs": []},
             ]), \
             patch("backend.brokers.alpaca.cancel_open_orders") as cancel_mock:
            n = cancel_orphan_brackets()

        assert n == 0
        cancel_mock.assert_not_called()

    def test_terminal_and_pending_status_sets_pin_exact_alpaca_values(self):
        """
        Pins the exact strings so a future edit (or an Alpaca SDK bump renaming
        a member) is a visible test failure, not a silent reclassification.
        """
        from backend.live_trades_tracker import (
            _PENDING_ORDER_STATUSES, _TERMINAL_ORDER_STATUSES,
        )

        assert _TERMINAL_ORDER_STATUSES == {
            "filled", "canceled", "expired", "replaced", "done_for_day", "rejected",
        }
        assert _PENDING_ORDER_STATUSES == {
            "new", "partially_filled", "accepted", "pending_new", "pending_cancel",
            "pending_replace", "pending_review", "accepted_for_bidding", "held",
            "stopped", "calculated",
        }
        # The two sets must never overlap — a status can't be simultaneously
        # "still might fill" and "definitely won't fill again".
        assert _PENDING_ORDER_STATUSES & _TERMINAL_ORDER_STATUSES == set()
        # The exact typo that caused the incident must not be present anywhere.
        assert "cancelled" not in _TERMINAL_ORDER_STATUSES
        assert "cancelled" not in _PENDING_ORDER_STATUSES


class TestGetActivities:
    """
    2026-08-23 review: _find_exit_from_orders' activities-corroboration
    tests mock broker.get_activities() directly and assert against dicts
    shaped by the code's own assumption ("ticker" key) — that can't catch
    get_activities() itself mapping the wrong raw field. This exercises the
    real function against raw JSON shaped like Alpaca's documented
    TradeActivity fields (id, account_id, activity_type, transaction_time,
    type, price, qty, side, symbol, leaves_qty, order_id, cum_qty,
    order_status — confirmed against alpaca-py 0.44.0's TradeActivity
    pydantic model, which has no alias config, so the raw wire key equals
    the model attribute name: "symbol", not "ticker").
    """

    def _raw_fill(self, symbol="AAPL", side="sell", qty="4", price="200.50",
                   transaction_time="2026-08-20T15:00:00Z", leaves_qty="0",
                   order_id="ord-raw-1", activity_id="20260820000000000::abc123"):
        return {
            "id": activity_id,
            "account_id": "11111111-1111-1111-1111-111111111111",
            "activity_type": "FILL",
            "transaction_time": transaction_time,
            "type": "fill",
            "price": price,
            "qty": qty,
            "side": side,
            "symbol": symbol,
            "leaves_qty": leaves_qty,
            "order_id": order_id,
            "cum_qty": qty,
            "order_status": "filled",
        }

    def test_symbol_field_maps_to_ticker_key(self):
        """
        The exact bug shape flagged at review: if get_activities() read
        a["ticker"] instead of a["symbol"], this would silently return None
        for every row's ticker field, forever, on real Alpaca data.
        """
        with patch("backend.brokers.alpaca._client") as client_mock:
            # Real Alpaca (confirmed against BrokerClient's own iterator,
            # alpaca-py 0.44.0: "the api returns [] when it's done") only
            # terminates on an empty page, never on a short-but-nonempty
            # one — so even a single-row response needs a trailing []
            # here, or a Mock's fixed return_value would make get_activities'
            # while-True loop spin forever against its own correct logic.
            # (Caught exactly this way, 2026-08-23: the first version of
            # this test hung the suite.)
            client_mock.return_value.get.side_effect = [[self._raw_fill(symbol="AAPL")], []]
            from backend.brokers.alpaca import get_activities
            result = get_activities("FILL")

        assert len(result) == 1
        assert result[0]["ticker"] == "AAPL"
        assert result[0]["side"] == "sell"
        assert result[0]["price"] == 200.50
        assert result[0]["qty"] == 4.0
        assert result[0]["leaves_qty"] == 0.0
        assert result[0]["order_id"] == "ord-raw-1"

    def test_pagination_follows_page_token_until_empty_page(self):
        """
        Confirmed against the real SDK's own iterator (alpaca-py 0.44.0,
        BrokerClient._get_account_activities_iterator: "the api returns []
        when it's done") — termination is on an empty page, not a short
        one. A full page followed by a short-but-nonempty page must NOT
        terminate the loop; only the trailing [] does.
        """
        with patch("backend.brokers.alpaca._client") as client_mock:
            full_page  = [self._raw_fill(activity_id=f"id-{i}", symbol="AAPL") for i in range(100)]
            short_page = [self._raw_fill(activity_id="id-last", symbol="MSFT")]
            client_mock.return_value.get.side_effect = [full_page, short_page, []]

            from backend.brokers.alpaca import get_activities
            result = get_activities("FILL")

        assert len(result) == 101
        assert client_mock.return_value.get.call_count == 3
        second_call_params = client_mock.return_value.get.call_args_list[1][0][1]
        assert second_call_params["page_token"] == "id-99"
        third_call_params = client_mock.return_value.get.call_args_list[2][0][1]
        assert third_call_params["page_token"] == "id-last"

    def test_after_param_passed_through_no_symbol_param_sent(self):
        """
        Confirms the endpoint is called with after= and never with a
        symbol/symbols param — no such filter exists on this Alpaca
        endpoint (see get_activities()'s docstring); sending one would
        silently do nothing and hide that ticker filtering is required
        client-side.
        """
        with patch("backend.brokers.alpaca._client") as client_mock:
            client_mock.return_value.get.side_effect = [[]]
            from backend.brokers.alpaca import get_activities
            get_activities("FILL", after="2026-08-18T00:00:00+00:00")

        path, params = client_mock.return_value.get.call_args[0]
        assert path == "/account/activities/FILL"
        assert params["after"] == "2026-08-18T00:00:00+00:00"
        assert "symbol" not in params
        assert "symbols" not in params


def _has_alpaca_credentials() -> bool:
    """
    Checked via backend.config (which runs load_dotenv() at import) rather
    than os.getenv() directly — 2026-09-10, caught while writing this gate:
    a bare os.getenv() here can read an empty environment if backend.config
    hasn't been imported by anything else yet at collection time, silently
    skipping this test even when .env has real credentials.
    """
    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY
    return bool(ALPACA_API_KEY and ALPACA_SECRET_KEY)


@pytest.mark.real_broker
@pytest.mark.skipif(
    not (_has_alpaca_credentials() and os.environ.get("APEX_REAL_BROKER_TESTS") == "1"),
    reason="reads the real paper account: opt in with APEX_REAL_BROKER_TESTS=1 (credentials alone are on every host run via .env)",
)
class TestGetActivitiesLivePagination:
    """
    2026-09-10, design review: get_activities()'s own docstring named this
    exact gap — verified against the SDK's documented parameter contract,
    never against a live response, because this paper account (~70 total
    activities) may not naturally hold enough history to force a second
    page at the default page_size=100. Waiting for it to grow one is an
    open-ended precondition; forcing a small page_size against the real
    endpoint turns it into a five-minute test that exercises the exact
    code path the docstring flags — pagination via page_token AND the
    symbol->ticker field mapping, together, against Alpaca's real response
    shape, not a hand-built mock of it.

    Skipped unless APEX_REAL_BROKER_TESTS=1 and real credentials are set
    (2026-10-08). The old gate was credentials alone, and .env supplies them on
    the host, so this ran in every local suite there while this docstring said
    it never did. Marked real_broker: only under the opt-in is it exempt from
    the conftest broker guard.
    """

    def test_pagination_and_field_mapping_against_real_endpoint(self):
        from backend.brokers.alpaca import get_activities

        # page_size=2 all but guarantees a real multi-page walk against an
        # account holding dozens of FILL activities — the point is to force
        # the page_token loop to actually execute at least once against the
        # live endpoint, not to assert a specific count (this account's
        # history is out of this test's control and will keep growing).
        result = get_activities("FILL", page_size=2)

        assert isinstance(result, list)
        if not result:
            pytest.skip("paper account has zero FILL activities — nothing to verify field mapping against")

        for row in result:
            # The exact bug shape the mocked test_symbol_field_maps_to_ticker_key
            # covers, here against a real response instead of a hand-built one.
            assert "ticker" in row and row["ticker"], f"row missing ticker: {row}"
            assert row["side"] in ("buy", "sell"), f"unexpected side value: {row}"
            assert isinstance(row["price"], float) or row["price"] is None
            assert isinstance(row["qty"], float) or row["qty"] is None


class TestProfitLockRatchetLegSelection:
    """
    _maybe_ratchet_bracket_sl operates on existing open positions (BA, CVX,
    PFE — not new entries, which the gate halt already covers), so a wrong
    belief about whether the SL leg is alive here is a live-position risk,
    not just a bookkeeping one. Same defect family as the reconciliation
    fallback fixed in 49dfe30: exact-match against a hand-typed tuple
    containing "cancelled" (never a real Alpaca status) instead of
    membership against the real vocabulary — inert before that commit
    (str(enum) never matched any tuple member regardless of spelling),
    live afterward.
    """

    def _trade(self, peak=110.0, entry_price=100.0):
        return {"ticker": "TEST", "id": 1, "alpaca_order_id": "parent-1",
                "entry_price": entry_price, "qty": 10}

    def _cfg(self):
        return live_cfg(profit_lock_trigger_pct=0.05, profit_lock_trail_pct=0.02)

    def test_canceled_stop_leg_not_selected_as_open(self):
        """
        Only stop leg present is genuinely canceled (real Alpaca spelling).
        Before the fix, "cancelled" (typo) never matched "canceled" so this
        leg was wrongly treated as still open — the ratchet believed a dead
        leg was live protection.
        """
        from backend.live_trades_tracker import _maybe_ratchet_bracket_sl

        order = {"legs": [
            {"id": "leg-dead", "order_type": "stop", "status": "canceled",
             "stop_price": 95.0},
        ]}
        broker = MagicMock()
        broker.get_order_by_id.return_value = order

        with patch("backend.live_trades_tracker.logger.warning") as warn_mock:
            _maybe_ratchet_bracket_sl(self._trade(), peak=110.0, cfg=self._cfg(), broker=broker)

        broker.replace_stop_leg.assert_not_called()
        assert any("no open stop leg" in str(c.args[0]).lower()
                   for c in warn_mock.call_args_list)

    def test_live_stop_leg_selected_over_canceled_one(self):
        """A dead leg and a live leg both present — the live one must be picked."""
        from backend.live_trades_tracker import _maybe_ratchet_bracket_sl

        order = {"legs": [
            {"id": "leg-dead", "order_type": "stop", "status": "canceled",
             "stop_price": 95.0},
            {"id": "leg-live", "order_type": "stop", "status": "new",
             "stop_price": 96.0},
        ]}
        broker = MagicMock()
        broker.get_order_by_id.return_value = order
        broker.replace_stop_leg.return_value = "new-order-id"

        with patch("backend.live_trades_tracker.set_live_trade_profit_lock_activated"):
            _maybe_ratchet_bracket_sl(self._trade(), peak=110.0, cfg=self._cfg(), broker=broker)

        broker.replace_stop_leg.assert_called_once()
        called_leg_id = broker.replace_stop_leg.call_args[0][0]
        assert called_leg_id == "leg-live"

    def test_oco_exit_stop_leg_selected_after_order_id_repoint(self):
        """
        2026-08-10 HON reopen: place_oco_exit() replaces canceled bracket legs
        with a standalone OCO pair, and update_live_trade_order_id() repoints
        alpaca_order_id at it so this gate can find the leg at all — before
        the repoint, get_order_by_id(parent_id) returns the old canceled
        bracket order and finds nothing (warns, silently never ratchets).

        Fixture below is the verbatim get_order_by_id() response captured
        live for HON's actual OCO order (id ec9b01a9-...) on 2026-08-10, not
        a hand-typed guess at the shape — pins the ratchet against what
        Alpaca actually returns (SL leg nested under `legs`, status "held",
        not "new") rather than against our belief about it.
        """
        from backend.live_trades_tracker import _maybe_ratchet_bracket_sl

        order = {
            "id": "ec9b01a9-dc04-463c-9473-2c384b881b03",
            "ticker": "HON",
            "status": "new",
            "filled_avg_price": None,
            "filled_qty": 0.0,
            "legs": [
                {
                    "id": "d9c160d8-b2af-4a77-96d5-d9003b17ebe8",
                    "side": "sell",
                    "order_type": "stop",
                    "status": "held",
                    "limit_price": None,
                    "stop_price": 234.45,
                    "filled_avg_price": None,
                    "filled_at": None,
                },
            ],
        }
        broker = MagicMock()
        broker.get_order_by_id.return_value = order
        broker.replace_stop_leg.return_value = "new-order-id"

        trade = self._trade(entry_price=249.42)
        trade["alpaca_order_id"] = "ec9b01a9-dc04-463c-9473-2c384b881b03"  # post-repoint
        with patch("backend.live_trades_tracker.set_live_trade_profit_lock_activated"):
            _maybe_ratchet_bracket_sl(trade, peak=270.0, cfg=self._cfg(), broker=broker)

        broker.get_order_by_id.assert_called_once_with("ec9b01a9-dc04-463c-9473-2c384b881b03")
        broker.replace_stop_leg.assert_called_once()
        called_leg_id = broker.replace_stop_leg.call_args[0][0]
        assert called_leg_id == "d9c160d8-b2af-4a77-96d5-d9003b17ebe8"


class TestProfitLockRatchetExplainedMissingStop:
    """
    "no open STOP leg found" is a WARNING only when nothing explains it
    (2026-09-25). A filled sell leg on the same bracket does: the TP filled
    and the OCO cancelled the stop (QCOM 09-25), or the stop itself filled
    (COP 09-16, TSL). Those log INFO; a missing stop with no filled leg
    stays a WARNING.
    """

    def _trade(self):
        return {"ticker": "QCOM", "id": 66, "alpaca_order_id": "parent-66",
                "entry_price": 193.65, "qty": 6}

    def _cfg(self):
        return live_cfg(profit_lock_trigger_pct=0.04, profit_lock_trail_pct=0.01)

    def _ratchet(self, legs):
        from backend.live_trades_tracker import _maybe_ratchet_bracket_sl
        broker = MagicMock()
        broker.get_order_by_id.return_value = {"legs": legs}
        with patch("backend.live_trades_tracker.logger.warning") as warn_mock, \
             patch("backend.live_trades_tracker.logger.info") as info_mock:
            _maybe_ratchet_bracket_sl(self._trade(), peak=205.43, cfg=self._cfg(), broker=broker)
        broker.replace_stop_leg.assert_not_called()
        return warn_mock, info_mock

    def test_filled_tp_leg_explains_missing_stop_logs_info(self):
        warn_mock, info_mock = self._ratchet([
            {"id": "tp", "side": "sell", "order_type": "limit", "status": "filled",
             "filled_avg_price": 205.28, "filled_at": "2026-09-25T16:06:35+00:00"},
            {"id": "sl", "side": "sell", "order_type": "stop", "status": "canceled",
             "stop_price": 203.05, "filled_avg_price": None},
        ])
        warn_mock.assert_not_called()
        assert any("TP leg filled" in str(c.args[0]) for c in info_mock.call_args_list)

    def test_filled_stop_leg_explains_missing_stop_logs_info(self):
        warn_mock, info_mock = self._ratchet([
            {"id": "tp", "side": "sell", "order_type": "limit", "status": "canceled",
             "filled_avg_price": None},
            {"id": "sl", "side": "sell", "order_type": "stop", "status": "filled",
             "stop_price": 203.05, "filled_avg_price": 203.01,
             "filled_at": "2026-09-25T16:06:35+00:00"},
        ])
        warn_mock.assert_not_called()
        assert any("TSL leg filled" in str(c.args[0]) for c in info_mock.call_args_list)

    def test_missing_stop_without_filled_leg_still_warns(self):
        warn_mock, _ = self._ratchet([
            {"id": "tp", "side": "sell", "order_type": "limit", "status": "canceled",
             "filled_avg_price": None},
            {"id": "sl", "side": "sell", "order_type": "stop", "status": "canceled",
             "stop_price": 203.05, "filled_avg_price": None},
        ])
        assert any("no open stop leg" in str(c.args[0]).lower()
                   for c in warn_mock.call_args_list)


def _clear_dq_latches():
    """Clear the whole data_quality: latch family rather than guessing keys."""
    from backend.db import clear_alert_latches_except
    clear_alert_latches_except("data_quality:", set())


class TestFilledLegStatusAgainstRealSdkOrder:
    """
    _find_filled_sell_leg must match a fully filled leg by exact status and
    must not match "partially_filled" (2026-09-25). Driven through the real
    alpaca-py Order model, rebuilt from QCOM's actual bracket (f70e1dc0,
    TP filled 6/6 @ 205.28, stop canceled) captured on 2026-09-25, then
    through get_order_by_id's own normalisation — so the status string
    compared is whatever the SDK + _enum_value really produce, not a
    hand-typed guess at it. An equality against the wrong form ("OrderStatus.FILLED")
    would match nothing and leave every bracket exit unbooked.
    """

    def _order_dict(self, mutate=None):
        import json
        import pathlib

        from alpaca.trading.models import Order

        from backend.brokers import alpaca as broker
        raw = json.loads((pathlib.Path(__file__).parent / "fixtures" /
                          "alpaca_order_qcom_bracket_tp_filled.json").read_text())
        if mutate:
            mutate(raw)
        client = MagicMock()
        client.get_order_by_id.return_value = Order.model_validate(raw)
        with patch("backend.brokers.alpaca._client", return_value=client):
            return broker.get_order_by_id(raw["id"])

    def test_real_filled_tp_leg_is_found(self):
        from backend.live_trades_tracker import _find_filled_sell_leg
        leg = _find_filled_sell_leg(self._order_dict())
        assert leg is not None
        assert leg["order_type"] == "limit"
        assert leg["filled_avg_price"] == pytest.approx(205.28)
        assert leg["filled_qty"] == 6.0

    def test_partially_filled_leg_is_not_found(self):
        from backend.live_trades_tracker import _find_filled_sell_leg

        def partial(raw):
            for leg in raw["legs"]:
                if leg["order_type"] == "limit":
                    leg["status"] = "partially_filled"
                    leg["filled_qty"] = "3"
        assert _find_filled_sell_leg(self._order_dict(partial)) is None


def _open_trade(ticker="HON", entry_price=249.13, qty=4.0, order_id="ord-hon-1",
                 timestamp="2026-08-04T17:14:31+00:00"):
    """
    `timestamp` is a real absolute date, not a fixture — kept fixed rather
    than relative-to-now because several tests' own `get_activities()` mock
    fixtures pin fill dates in the same neighborhood (e.g. "2026-08-2x") and
    must postdate whatever this default is (invariant 1) for those tests to
    mean what they say. See `_open_trade_recent()` below for the tests that
    need this to stay young relative to real elapsed time instead.
    """
    trade_id = insert_live_trade({
        "timestamp":       timestamp,
        "ticker":          ticker,
        "sector":          "Industrials",
        "alpaca_order_id": order_id,
        "entry_price":     entry_price,
        "qty":             qty,
        "notional":        entry_price * qty,
        "tp_price":        entry_price * 1.06,
        "sl_price":        entry_price * 0.94,
    })
    return trade_id


def _recent_timestamp():
    """
    2026-09-10, design review: the four `max_hold_days=25` tests in
    TestReconciliationFreeze below need an entry timestamp that stays
    *young* relative to whenever the suite actually runs, so they keep
    landing in the reconciliation-fallback branch (elapsed < max_hold_days)
    they were written to test instead of drifting into the time-stop branch
    as real calendar days pass. Confirmed directly: three of the four had
    drifted past 25 elapsed trading days from their old fixed 2026-08-04
    default and were calling the real, unmocked close_position() against
    the paper-account Alpaca endpoint — genuine API responses in the
    failure logs, not a mock's. The fourth (ZOMB) was doing the same thing
    but happened to still pass, because Alpaca's real "symbol not found"
    error for a fake ticker also matches the "40410000" substring this
    code treats as "position not found" — an accident of two different
    real error conditions sharing an error code, not the mocked behavior
    the test was written against.
    """
    return (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()


class TestReconciliationFreeze:
    """
    check_live_exits(): a position gone from the broker with no fill found
    anywhere must freeze, not fabricate an exit at market price.
    """

    def test_no_fill_found_freezes_not_fabricates(self):
        trade_id = _open_trade(timestamp=_recent_timestamp())

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 25})))
            get_positions_mock = stack.enter_context(
                patch("backend.brokers.alpaca.get_positions", return_value=[]))  # HON gone
            # Parent buy order filled normally (mirrors the real HON order) — the
            # bracket TP/SL legs are what's gone; get_orders() below (used by
            # _find_exit_from_orders) is what actually returns nothing.
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            cancel_mock = stack.enter_context(patch("backend.brokers.alpaca.cancel_open_orders", return_value=2))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))  # no fill anywhere
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[]))  # nor here
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=248.12))
            close_mock = stack.enter_context(patch("backend.live_trades_tracker.close_live_trade"))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))

            from backend.live_trades_tracker import check_live_exits
            closed = check_live_exits()

        # No exit was fabricated — the trade is not in the returned closed list
        # and close_live_trade (which would write a real exit_price/pnl) was
        # never called for it.
        assert closed == []
        close_mock.assert_not_called()
        # The premise was read: the broker's position list (empty, HON gone) is what started this path (CHECK 45
        # scope 2, 2026-12-18: the mock was created and never asserted, so a path that skipped the read passed).
        get_positions_mock.assert_called()

        # No fill corroborates the position actually closed — this is a
        # suspected bad broker read, not a confirmed close. The resting
        # order must be left alone, not cancelled (2026-08-11 HON: cancelling
        # here is what stripped protection off a still-held position).
        cancel_mock.assert_not_called()

        # It fired the alert exactly once...
        alert_mock.assert_called_once()
        ticker_arg = alert_mock.call_args[0][0]
        assert ticker_arg == "HON"

        # ...and froze the DB row as UNRECONCILED, not LOSS.
        unreconciled = get_unreconciled_live_trades()
        assert len(unreconciled) == 1
        assert unreconciled[0]["id"] == trade_id
        assert unreconciled[0]["outcome"] == "UNRECONCILED"
        assert unreconciled[0]["exit_price"] is None  # nothing fabricated
        assert unreconciled[0]["pnl"] is None

    def test_corroborated_exit_still_cancels_remaining_leg(self):
        """
        The corroboration requirement gates cancellation on evidence, not on
        disabling it outright — when a filled sell genuinely explains the
        close, the leftover bracket leg must still be cancelled (prevents a
        stale TP/SL firing against a position that no longer exists).

        close_live_trade runs for real here (not mocked) — mocking it would
        leave the row permanently OPEN in the shared test DB and pollute
        every later test's get_open_live_trades() with a phantom MSFT row.
        """
        trade_id = _open_trade(ticker="MSFT", order_id="ord-msft-1", timestamp=_recent_timestamp())

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 25})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            cancel_mock = stack.enter_context(patch("backend.brokers.alpaca.cancel_open_orders", return_value=1))
            # Peak tracking's price, as the sibling tests stub it (found 2026-10-31 by the Finding 5 Yahoo guard:
            # this test fetched MSFT's real chart on every run).
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            # A genuine filled TP sell corroborates the position actually closed.
            # filled_at must postdate the trade's own entry (invariant 1) — computed
            # relative to now, same reasoning as _recent_timestamp() above, rather
            # than a fixed historical date that would eventually predate entry too.
            fill_time = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat()
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[
                {"ticker": "MSFT", "side": "sell", "type": "limit",
                 "filled_price": 270.0, "filled_at": fill_time, "legs": []},
            ]))

            from backend.live_trades_tracker import check_live_exits
            closed = check_live_exits()

        cancel_mock.assert_called_once_with("MSFT")
        assert any(c["ticker"] == "MSFT" for c in closed)
        assert not any(t["id"] == trade_id for t in get_unreconciled_live_trades())

    def test_canceled_parent_order_does_not_wait_forever(self):
        """
        The exact bug scenario: the *parent* buy order itself was canceled
        (filled_qty=0, status="canceled" — real Alpaca spelling), and the
        position never opened. Before the enum-vocabulary fix, the substring
        check for "cancelled" (typo) never matched real Alpaca's "canceled",
        so this order was misread as "still pending" and the trade would
        `continue` (skip reconciliation) on every cycle, forever. It must
        instead proceed straight to reconciliation and freeze/alert.
        """
        trade_id = _open_trade(ticker="ZOMB", order_id="ord-zombie-1", timestamp=_recent_timestamp())

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 25})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "canceled", "filled_qty": 0, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.cancel_open_orders", return_value=0))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))

            from backend.live_trades_tracker import check_live_exits
            check_live_exits()

        # Reached reconciliation and froze — did NOT `continue` and wait forever.
        alert_mock.assert_called_once()
        assert any(t["id"] == trade_id for t in get_unreconciled_live_trades())

    def test_unrecognized_status_warns_and_proceeds(self):
        """
        A status Alpaca might add in the future that isn't in either known
        set must log a warning and proceed to reconciliation — not silently
        fall into "still pending" (the exact failure mode being fixed) or
        get misclassified without a trace.
        """
        trade_id = _open_trade(ticker="NEWSTAT", order_id="ord-newstatus-1", timestamp=_recent_timestamp())

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 25})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "some_future_status", "filled_qty": 0, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.cancel_open_orders", return_value=0))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))
            warn_mock = stack.enter_context(patch("backend.live_trades_tracker.logger.warning"))

            from backend.live_trades_tracker import check_live_exits
            check_live_exits()

        assert any("unrecognized order status" in str(c.args[0]).lower()
                   for c in warn_mock.call_args_list)
        assert any(t["id"] == trade_id for t in get_unreconciled_live_trades())


class TestTimeStopReconciliationEscalation:
    """
    2026-08-23: the time-stop path's own "position not found" branch used to
    warn and continue on a "no fill anywhere" result — the weaker of the two
    _find_exit_from_orders call sites despite having the stronger evidence
    (APEX itself just attempted a destructive close_position() against a
    position of uncertain state). Must now freeze/alert symmetrically with
    the position-reconciliation call site.
    """

    def test_time_stop_no_fill_freezes_not_silently_retries(self):
        trade_id = _open_trade(ticker="TSTOP", order_id="ord-tstop-1")

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 0})))  # force time-stop path
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[{"ticker": "TSTOP"}]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.close_position",
                                       side_effect=Exception("position not found")))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))

            from backend.live_trades_tracker import check_live_exits
            closed = check_live_exits()

        assert closed == []
        alert_mock.assert_called_once()
        assert alert_mock.call_args[0][0] == "TSTOP"
        unreconciled = get_unreconciled_live_trades()
        assert any(t["id"] == trade_id for t in unreconciled)

    def test_time_stop_contradiction_logged_when_positions_snapshot_disagrees(self):
        """
        The cycle's own positions snapshot showed the ticker held, then
        close_position() reported it not found — two broker reads
        disagreeing within one cycle. Must be logged as the distinct
        CONTRADICTION case, not the ordinary lag warning.
        """
        _open_trade(ticker="CONTRA", order_id="ord-contra-1")

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 0})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[{"ticker": "CONTRA"}]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.close_position",
                                       side_effect=Exception("position not found")))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))
            error_mock = stack.enter_context(patch("backend.live_trades_tracker.logger.error"))

            from backend.live_trades_tracker import check_live_exits
            check_live_exits()

        assert any("CONTRADICTION" in str(c.args[0]) for c in error_mock.call_args_list)

    def test_contradiction_with_corroborating_fill_still_freezes_not_books(self):
        """
        The dangerous case named at review (2026-08-23): positions snapshot
        shows the ticker held, close_position() says not found, AND
        activities produces what looks like a genuine corroborating fill.
        Booking that exit would run the HON shape in the opposite direction
        — APEX goes flat in the DB while the broker's own positions read
        still reports the row held. A contradiction must freeze
        unconditionally; a third feed doesn't get to resolve it silently.
        """
        trade_id = _open_trade(ticker="CONTRAFILL", entry_price=100.0, order_id="ord-contrafill-1")

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 0})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions",
                                       return_value=[{"ticker": "CONTRAFILL"}]))  # broker says held
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.close_position",
                                       side_effect=Exception("position not found")))  # broker says gone
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[
                {"ticker": "CONTRAFILL", "side": "sell", "price": 105.0, "qty": 4.0,
                 "filled_at": "2026-08-23T14:00:00+00:00"},   # third feed says "here's your exit"
            ]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))
            close_mock = stack.enter_context(patch("backend.live_trades_tracker.close_live_trade"))

            from backend.live_trades_tracker import check_live_exits
            closed = check_live_exits()

        # No exit booked despite the corroborating fill — the contradiction
        # overrides it.
        assert closed == []
        close_mock.assert_not_called()

        # Froze and alerted instead.
        alert_mock.assert_called_once()
        assert alert_mock.call_args[0][0] == "CONTRAFILL"
        note = alert_mock.call_args[0][3]
        assert "CONTRADICTION" in note
        assert "NOT booked" in note
        assert "105" in note   # the candidate fill is recorded for triage, not silently dropped

        unreconciled = get_unreconciled_live_trades()
        assert any(t["id"] == trade_id for t in unreconciled)
        assert unreconciled[0]["exit_price"] is None   # still nothing fabricated/booked

    def test_time_stop_corroborated_by_activities_still_books_exit(self):
        """
        Orders feed empty, but activities corroborates a genuine sell fill —
        the position closed cleanly and the orders feed was the empty one,
        not the account. Must book the exit, not freeze.
        """
        trade_id = _open_trade(ticker="ACTFILL", entry_price=100.0, order_id="ord-actfill-1")

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 0})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.close_position",
                                       side_effect=Exception("position not found")))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[
                {"ticker": "ACTFILL", "side": "sell", "price": 105.0, "qty": 4.0,
                 "filled_at": "2026-08-23T14:00:00+00:00"},
            ]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))
            # close_live_trade runs for real here (not mocked) — mocking it
            # would leave the row permanently OPEN in the shared test DB and
            # pollute every later test's get_open_live_trades() with a
            # phantom ACTFILL row (same reasoning as
            # test_corroborated_exit_still_cancels_remaining_leg above).

            from backend.live_trades_tracker import check_live_exits
            closed = check_live_exits()

        alert_mock.assert_not_called()
        assert any(c["ticker"] == "ACTFILL" for c in closed)
        assert any(c["ticker"] == "ACTFILL" and c["pnl"] == round((105.0 - 100.0) * 4, 2) for c in closed)
        assert trade_id not in [t["id"] for t in get_open_live_trades()]
        assert trade_id not in [t["id"] for t in get_unreconciled_live_trades()]

    def test_time_stop_exit_in_progress_retries_bounded_does_not_freeze(self):
        """
        2026-08-23 review: a sell order actively filling (leaves_qty > 0,
        no completing row yet) is positive evidence the exit is happening,
        not evidence of nothing. Must not freeze the account over it —
        bounded retry, trade stays OPEN, no alert.
        """
        trade_id = _open_trade(ticker="INPROG", entry_price=100.0, order_id="ord-inprog-1")

        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 0})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.close_position",
                                       side_effect=Exception("position not found")))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[
                {"ticker": "INPROG", "side": "sell", "price": 100.0, "qty": 2.0,
                 "filled_at": "2026-08-23T14:00:00+00:00", "order_id": "ord-x", "leaves_qty": 2.0},
            ]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))
            close_mock = stack.enter_context(patch("backend.live_trades_tracker.close_live_trade"))

            from backend.live_trades_tracker import check_live_exits
            closed = check_live_exits()

        assert closed == []
        close_mock.assert_not_called()
        alert_mock.assert_not_called()
        assert trade_id not in [t["id"] for t in get_unreconciled_live_trades()]

    def test_time_stop_exit_in_progress_escalates_past_wall_clock_cap(self):
        """
        2026-09-10, design review: the bounded retry above must actually be
        bounded. Simulates the cap having elapsed by backdating the
        persisted exit_in_progress latch directly (the same mechanism a
        real multi-day stall would produce) rather than sleeping in the
        test — confirms escalation reads real elapsed wall-clock time, not
        an in-memory counter that a process restart would reset to zero.
        """
        from backend.db import get_db
        from backend.live_trades_tracker import EXIT_IN_PROGRESS_MAX_AGE_HOURS

        trade_id = _open_trade(ticker="STUCK", entry_price=100.0, order_id="ord-stuck-1")

        # First cycle: latches first-seen "now", retries, no alert — same
        # path as the bounded-retry test above.
        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 0})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.close_position",
                                       side_effect=Exception("position not found")))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[
                {"ticker": "STUCK", "side": "sell", "price": 100.0, "qty": 2.0,
                 "filled_at": "2026-08-23T14:00:00+00:00", "order_id": "ord-y", "leaves_qty": 2.0},
            ]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))

            from backend.live_trades_tracker import check_live_exits
            check_live_exits()

        alert_mock.assert_not_called()

        # Backdate the latch past the cap — simulates a stall that has
        # outlasted several cycles (and possibly a restart) without ever
        # producing a completing fill row.
        conn = get_db()
        try:
            stale_time = (datetime.now(timezone.utc)
                          - timedelta(hours=EXIT_IN_PROGRESS_MAX_AGE_HOURS + 1)).isoformat()
            conn.execute("UPDATE alert_latches SET set_at = ? WHERE key = ?",
                         (stale_time, f"exit_in_progress:{trade_id}"))
            conn.commit()
        finally:
            conn.close()

        # Second cycle: same still-filling evidence, but the cap has now
        # elapsed — must escalate to freeze/alert instead of retrying again.
        with ExitStack() as stack:
            stack.enter_context(patch("backend.live_trades_tracker.LIVE_ENABLED", True))
            stack.enter_context(patch("backend.live_config.get_live_config",
                                       return_value=live_cfg({"max_hold_days": 0})))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_order_by_id",
                                       return_value={"status": "filled", "filled_qty": 4, "legs": []}))
            stack.enter_context(patch("backend.brokers.alpaca.close_position",
                                       side_effect=Exception("position not found")))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=[]))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities", return_value=[
                {"ticker": "STUCK", "side": "sell", "price": 100.0, "qty": 2.0,
                 "filled_at": "2026-08-23T14:00:00+00:00", "order_id": "ord-y", "leaves_qty": 2.0},
            ]))
            stack.enter_context(patch("backend.live_trades_tracker._current_price", return_value=None))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_position_unreconciled"))
            stack.enter_context(patch("backend.alerts.alert_position_untracked"))

            from backend.live_trades_tracker import check_live_exits
            check_live_exits()

        alert_mock.assert_called_once()
        note = alert_mock.call_args[0][3]
        assert "STUCK" in note.upper() and "24" in note
        unreconciled = get_unreconciled_live_trades()
        assert any(t["id"] == trade_id for t in unreconciled)

        # Latch cleared on escalation — a future reopen of this trade
        # starts its own clock rather than inheriting a stale first-seen.
        conn = get_db()
        try:
            latch = conn.execute(
                "SELECT 1 FROM alert_latches WHERE key = ?",
                (f"exit_in_progress:{trade_id}",),
            ).fetchone()
        finally:
            conn.close()
        assert latch is None


class TestAlertLatches:
    """Direct coverage of the persisted latch primitives (backend.db)."""

    def test_set_alert_latch_is_one_shot_and_persists(self):
        from backend.db import clear_alert_latch, set_alert_latch
        clear_alert_latch("test:one-shot")
        assert set_alert_latch("test:one-shot") is True   # newly set → caller alerts
        assert set_alert_latch("test:one-shot") is False  # already set → caller doesn't
        assert set_alert_latch("test:one-shot") is False  # still latched, no expiry
        clear_alert_latch("test:one-shot")
        assert set_alert_latch("test:one-shot") is True   # cleared → re-arms

    def test_clear_alert_latches_except_keeps_only_named_keys(self):
        from backend.db import clear_alert_latch, clear_alert_latches_except, set_alert_latch
        for t in ("AAA", "BBB", "CCC"):
            clear_alert_latch(f"untracked:{t}")
            set_alert_latch(f"untracked:{t}")

        # Only BBB is still mismatched — AAA and CCC should clear, BBB should not.
        clear_alert_latches_except("untracked:", {"untracked:BBB"})

        assert set_alert_latch("untracked:AAA") is True   # cleared → re-arms
        assert set_alert_latch("untracked:BBB") is False  # kept latched → still suppressed
        assert set_alert_latch("untracked:CCC") is True   # cleared → re-arms

        for t in ("AAA", "BBB", "CCC"):
            clear_alert_latch(f"untracked:{t}")


class TestUntrackedPosition:
    """The mirror direction: broker holds a ticker with no matching internal OPEN row.

    Dedup is a DB-persisted latch (backend.db.alert_latches), not a module-level
    set — 2026-08-07 confirmed a plain in-memory set gets wiped by any process
    restart (uvicorn --reload, a deploy), re-sending an already-latched alert
    with no relation to whether the mismatch actually recurred. These tests
    exercise the persisted table directly so a restart can't silently
    reintroduce that failure mode.
    """

    def test_broker_position_with_no_open_row_alerts(self):
        from backend.db import clear_alert_latch
        from backend.live_trades_tracker import _check_untracked_positions
        clear_alert_latch("untracked:XOM")

        with patch("backend.alerts.alert_position_untracked") as alert_mock:
            _check_untracked_positions({"XOM"}, open_trades=[])
            alert_mock.assert_called_once_with("XOM")

        # Second call with the same mismatch does not re-alert (latch persists
        # across calls — and would persist across a process restart too,
        # since it's read from the DB each time, not a process-lifetime set).
        with patch("backend.alerts.alert_position_untracked") as alert_mock2:
            _check_untracked_positions({"XOM"}, open_trades=[])
            alert_mock2.assert_not_called()

        # Once it clears, a future recurrence re-alerts.
        _check_untracked_positions(set(), open_trades=[])
        with patch("backend.alerts.alert_position_untracked") as alert_mock3:
            _check_untracked_positions({"XOM"}, open_trades=[])
            alert_mock3.assert_called_once_with("XOM")

        clear_alert_latch("untracked:XOM")

    def test_latch_survives_simulated_process_restart(self):
        """
        The exact defect class the in-memory set had: a restart between two
        checks of the same still-standing mismatch must NOT re-alert. Simulated
        by reloading live_trades_tracker (fresh module globals) between calls —
        the old _untracked_alerted set would have reset to empty here and
        re-alerted; the DB latch must not.
        """
        import importlib
        from backend.db import clear_alert_latch
        import backend.live_trades_tracker as ltt

        clear_alert_latch("untracked:BA")
        with patch("backend.alerts.alert_position_untracked") as alert_mock:
            ltt._check_untracked_positions({"BA"}, open_trades=[])
            alert_mock.assert_called_once_with("BA")

        importlib.reload(ltt)  # fresh module-level state, as a restart would produce

        with patch("backend.alerts.alert_position_untracked") as alert_mock2:
            ltt._check_untracked_positions({"BA"}, open_trades=[])
            alert_mock2.assert_not_called()

        clear_alert_latch("untracked:BA")


class TestGateRefusal:
    """gate_runner_live.run() must refuse all new entries while UNRECONCILED rows exist."""

    def test_gate_halts_on_unreconciled(self):
        """
        2026-08-11 (second review pass): the UNRECONCILED halt still blocks
        every trading action, but broker.get_account()/get_positions() are
        now called before it — dual P&L logging deliberately sits above this
        early return (read-only observability, not a trading action), so it
        keeps collecting broker-vs-ledger divergence data during exactly the
        incident it exists to measure. account_mock is asserted called, not
        uncalled — the inverse of this test's pre-move assertion.
        """
        from backend.db import clear_alert_latch
        clear_alert_latch("unreconciled:2026-08-07")

        with ExitStack() as stack:
            stack.enter_context(patch("backend.gate.gate_runner_live.LIVE_ENABLED", True))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_unreconciled_live_trades",
                return_value=[{"ticker": "HON", "id": 1}],
            ))
            stack.enter_context(patch("backend.gate.gate_runner_live._ny_today", return_value="2026-08-07"))
            alert_mock = stack.enter_context(patch("backend.alerts.alert_gate_blocked"))
            account_mock = stack.enter_context(patch(
                "backend.brokers.alpaca.get_account",
                return_value={"trading_blocked": False, "account_blocked": False, "day_pnl": -978.32}))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.gate.gate_runner_live._compute_apex_day_pnl",
                                       return_value=(0.0, [], {})))
            candidates_mock = stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_l3_score_candidates"))

            from backend.gate import gate_runner_live
            result = gate_runner_live.run()

        assert result == []
        alert_mock.assert_called_once()
        account_mock.assert_called_once()  # dual logging reads the broker even while halted
        # ...but the halt still fires before anything past it — no candidates
        # were ever evaluated, which is the actual guarantee this test protects.
        candidates_mock.assert_not_called()
        clear_alert_latch("unreconciled:2026-08-07")

    def test_unreconciled_alert_is_day_capped_not_permanently_suppressed(self):
        """
        The dedup key must include the NY trading date. Without it, a
        DB-persisted latch (unlike the old in-memory set, which reset on every
        restart) would suppress this alert forever after the first firing —
        the next day's genuine halt would alert zero times instead of once.
        """
        from backend.db import clear_alert_latch
        from backend.gate import gate_runner_live
        clear_alert_latch("unreconciled:2026-08-07")
        clear_alert_latch("unreconciled:2026-08-08")

        def run_on(day: str):
            with ExitStack() as stack:
                stack.enter_context(patch("backend.gate.gate_runner_live.LIVE_ENABLED", True))
                stack.enter_context(patch(
                    "backend.gate.gate_runner_live.get_unreconciled_live_trades",
                    return_value=[{"ticker": "HON", "id": 1}],
                ))
                stack.enter_context(patch("backend.gate.gate_runner_live._ny_today", return_value=day))
                alert_mock = stack.enter_context(patch("backend.alerts.alert_gate_blocked"))
                # Dual P&L logging now reads the broker even during this halt
                # (see test_gate_halts_on_unreconciled) — needs a real dict,
                # not a bare Mock, for acct["day_pnl"] etc. to work.
                stack.enter_context(patch(
                    "backend.brokers.alpaca.get_account",
                    return_value={"trading_blocked": False, "account_blocked": False, "day_pnl": 0.0}))
                stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
                stack.enter_context(patch("backend.gate.gate_runner_live._compute_apex_day_pnl",
                                           return_value=(0.0, [], {})))
                gate_runner_live.run()
                return alert_mock.call_count

        assert run_on("2026-08-07") == 1  # first firing on day 1: alerts
        assert run_on("2026-08-07") == 0  # same day, still halted: latched, no re-alert
        assert run_on("2026-08-08") == 1  # new trading day, still halted: alerts again

        clear_alert_latch("unreconciled:2026-08-07")
        clear_alert_latch("unreconciled:2026-08-08")

    def test_loss_cap_alert_is_day_capped_not_permanently_suppressed(self):
        from backend.db import clear_alert_latch
        from backend.gate import gate_runner_live
        clear_alert_latch("loss_cap:2026-08-07")
        clear_alert_latch("loss_cap:2026-08-08")

        def run_on(day: str):
            with ExitStack() as stack:
                stack.enter_context(patch("backend.gate.gate_runner_live.LIVE_ENABLED", True))
                stack.enter_context(patch(
                    "backend.gate.gate_runner_live.get_unreconciled_live_trades", return_value=[],
                ))
                stack.enter_context(patch(
                    "backend.brokers.alpaca.get_account",
                    return_value={"trading_blocked": False, "account_blocked": False, "day_pnl": -500.0,
                                  "equity": 100.0 / L0_PORTFOLIO_LOSS_CAP_MAX},   # L0: a $100 cap
                ))
                stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
                # APEX-side reconstruction agrees with the broker (within the
                # data-quality threshold) — this is a genuine loss, not a
                # divergence, so it must classify as a loss-cap halt, not a
                # data-quality halt (see TestGateRefusal's data-quality tests).
                stack.enter_context(patch("backend.gate.gate_runner_live._compute_apex_day_pnl",
                                           return_value=(-480.0, [], {})))
                stack.enter_context(patch(
                    "backend.live_config.get_live_config",
                    return_value=live_cfg({"l0_portfolio_loss_cap_max": 100.0, "starting_balance": 10000.0}),
                ))
                stack.enter_context(patch("backend.db.get_ticker_thresholds", return_value={}))
                stack.enter_context(patch("backend.gate.gate_runner_live._ny_today", return_value=day))
                alert_mock = stack.enter_context(patch("backend.alerts.alert_daily_loss_cap"))
                gate_runner_live.run()
                return alert_mock.call_count

        assert run_on("2026-08-07") == 1
        assert run_on("2026-08-07") == 0
        assert run_on("2026-08-08") == 1

        clear_alert_latch("loss_cap:2026-08-07")
        clear_alert_latch("loss_cap:2026-08-08")


class TestDataQualityDivergence:
    """
    2026-08-11 HON third snapshot-omission: broker day P&L hit the loss cap
    on a phantom $978 drop while APEX's own ledger (realized+unrealized) said
    $0. gate_runner_live must relabel a divergent loss-cap trip as a
    data-quality halt instead of a genuine one — same halt, honest reason.

    The gate is evaluated every cycle, independent of the loss-cap threshold
    (post-review fix, same day): a sub-cap divergence still corrupts position
    sizing (which reads acct["equity"]/acct["cash"] directly) and must not
    wait for the cap to be tripped before it's noticed.
    """

    def _run(self, day_pnl: float, apex_pnl: float, missing: list[str],
              cap: float = 100.0, latch_day: str = "2026-08-11"):
        """Runs gate_runner_live.run() once under the given inputs. Does not
        touch alert latches — callers own latch setup/teardown so day-capping
        can be exercised across repeated calls (see test_data_quality_alert_is_day_capped)."""
        from backend.gate import gate_runner_live

        with ExitStack() as stack:
            stack.enter_context(patch("backend.gate.gate_runner_live.LIVE_ENABLED", True))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_unreconciled_live_trades", return_value=[],
            ))
            stack.enter_context(patch(
                "backend.brokers.alpaca.get_account",
                return_value={"trading_blocked": False, "account_blocked": False, "day_pnl": day_pnl,
                              # L0 (2026-10-24): the cap is a share of equity; this equity makes it `cap`
                              "equity": cap / L0_PORTFOLIO_LOSS_CAP_MAX},
            ))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch("backend.gate.gate_runner_live._compute_apex_day_pnl",
                                       return_value=(apex_pnl, missing, {})))
            stack.enter_context(patch(
                "backend.live_config.get_live_config", return_value=live_cfg({"l0_portfolio_loss_cap_max": cap, "starting_balance": 10000.0}),
            ))
            stack.enter_context(patch("backend.db.get_ticker_thresholds", return_value={}))
            stack.enter_context(patch("backend.gate.gate_runner_live._ny_today", return_value=latch_day))
            loss_cap_mock = stack.enter_context(patch("backend.alerts.alert_daily_loss_cap"))
            dq_mock = stack.enter_context(patch("backend.alerts.alert_data_quality_divergence"))
            result = gate_runner_live.run()

        return result, loss_cap_mock, dq_mock

    def test_large_divergence_reclassifies_as_data_quality(self):
        """Broker says -$978 loss, APEX's own ledger says $0 — HON's exact shape."""
        from backend.db import clear_alert_latch
        _clear_dq_latches()
        result, loss_cap_mock, dq_mock = self._run(day_pnl=-978.32, apex_pnl=0.0, missing=[])
        _clear_dq_latches()
        assert result == []
        dq_mock.assert_called_once_with(-978.32, 0.0, [], {})
        loss_cap_mock.assert_not_called()

    def test_missing_from_broker_forces_data_quality_even_if_dollar_gap_small(self):
        """A DB-open ticker absent from the broker snapshot is itself the
        defect signature, independent of how large the dollar divergence is."""
        from backend.db import clear_alert_latch
        _clear_dq_latches()
        result, loss_cap_mock, dq_mock = self._run(day_pnl=-110.0, apex_pnl=-100.0, missing=["HON"])
        _clear_dq_latches()
        assert result == []
        dq_mock.assert_called_once_with(-110.0, -100.0, ["HON"], {})
        loss_cap_mock.assert_not_called()

    def test_agreeing_ledger_stays_a_genuine_loss_cap_halt(self):
        """Broker and APEX agree (within threshold) — this is a real loss,
        must not be relabeled as a data-quality event."""
        from backend.db import clear_alert_latch
        clear_alert_latch("loss_cap:2026-08-11")
        result, loss_cap_mock, dq_mock = self._run(day_pnl=-500.0, apex_pnl=-480.0, missing=[])
        clear_alert_latch("loss_cap:2026-08-11")
        assert result == []
        loss_cap_mock.assert_called_once_with(500.0, 100.0)
        dq_mock.assert_not_called()

    def test_data_quality_alert_is_day_capped(self):
        from backend.db import clear_alert_latch
        _clear_dq_latches()
        _clear_dq_latches()

        _, _, dq_mock1 = self._run(day_pnl=-978.32, apex_pnl=0.0, missing=[], latch_day="2026-08-11")
        assert dq_mock1.call_count == 1
        _, _, dq_mock2 = self._run(day_pnl=-978.32, apex_pnl=0.0, missing=[], latch_day="2026-08-11")
        assert dq_mock2.call_count == 0  # same day, still halted: latched, no re-alert
        _, _, dq_mock3 = self._run(day_pnl=-978.32, apex_pnl=0.0, missing=[], latch_day="2026-08-12")
        assert dq_mock3.call_count == 1  # new trading day: alerts again

        _clear_dq_latches()
        _clear_dq_latches()

    def test_distinct_problems_same_day_each_alert_once(self):
        """2026-09-25: a false QCOM alert must not use up the day's alert —
        a genuine HON-shaped disappearance later the same day still emails.
        Per ticker: QCOM re-flagged the same day does not re-alert."""
        _clear_dq_latches()
        _, _, first = self._run(day_pnl=0.0, apex_pnl=0.0, missing=["QCOM"])
        _, _, second = self._run(day_pnl=0.0, apex_pnl=0.0, missing=["HON"])
        _, _, repeat = self._run(day_pnl=0.0, apex_pnl=0.0, missing=["QCOM"])
        _, _, grown = self._run(day_pnl=0.0, apex_pnl=0.0, missing=["QCOM", "HON"])
        _clear_dq_latches()
        assert first.call_count == 1
        assert second.call_count == 1   # new problem, same day: alerts
        assert repeat.call_count == 0   # same ticker, same day: already reported
        assert grown.call_count == 0    # set changed, but no new ticker in it

    def test_subcap_divergence_still_triggers_data_quality(self):
        """
        Broker day loss ($50) is well under the $500 cap, but the broker
        number still disagrees with APEX's own ledger by more than the
        divergence threshold. Must halt — waiting for the cap to trip first
        would let a wrong broker number keep sizing new positions in the
        meantime.
        """
        from backend.db import clear_alert_latch
        _clear_dq_latches()
        result, loss_cap_mock, dq_mock = self._run(
            day_pnl=-50.0, apex_pnl=200.0, missing=[], cap=500.0)
        _clear_dq_latches()
        assert result == []
        dq_mock.assert_called_once_with(-50.0, 200.0, [], {})
        loss_cap_mock.assert_not_called()

    def test_positions_read_failure_triggers_data_quality_not_a_crash(self):
        """
        broker.get_positions() itself throwing — not just disagreeing — must
        halt conservatively rather than silently defaulting to "no positions,
        nothing missing" (which, with zero OPEN live_trades rows, would look
        identical to a genuinely quiet day and pass through unnoticed).
        """
        from backend.db import clear_alert_latch
        from backend.gate import gate_runner_live
        _clear_dq_latches()

        with ExitStack() as stack:
            stack.enter_context(patch("backend.gate.gate_runner_live.LIVE_ENABLED", True))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_unreconciled_live_trades", return_value=[]))
            stack.enter_context(patch(
                "backend.brokers.alpaca.get_account",
                return_value={"trading_blocked": False, "account_blocked": False, "day_pnl": -10.0}))
            stack.enter_context(patch(
                "backend.brokers.alpaca.get_positions", side_effect=Exception("timeout")))
            stack.enter_context(patch(
                "backend.live_config.get_live_config", return_value=live_cfg({"l0_portfolio_loss_cap_max": 500.0})))
            stack.enter_context(patch("backend.db.get_ticker_thresholds", return_value={}))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live._ny_today", return_value="2026-08-11"))
            dq_mock = stack.enter_context(patch("backend.alerts.alert_data_quality_divergence"))
            # No OPEN live_trades rows in the (real, temp) test DB → the
            # missing-ticker mechanism alone would see nothing wrong here;
            # positions_read_ok is what has to catch it.
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_open_live_trades", return_value=[]))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_live_trades_exited_since", return_value=[]))
            result = gate_runner_live.run()

        _clear_dq_latches()
        assert result == []
        dq_mock.assert_called_once()

    def test_apex_pnl_computation_failure_triggers_data_quality_with_none(self):
        """A DB error inside _compute_apex_day_pnl must not crash run() —
        caught, treated as a data-quality halt, apex_day_pnl passed as None
        rather than a fabricated number."""
        from backend.db import clear_alert_latch
        from backend.gate import gate_runner_live
        _clear_dq_latches()

        with ExitStack() as stack:
            stack.enter_context(patch("backend.gate.gate_runner_live.LIVE_ENABLED", True))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_unreconciled_live_trades", return_value=[]))
            stack.enter_context(patch(
                "backend.brokers.alpaca.get_account",
                return_value={"trading_blocked": False, "account_blocked": False, "day_pnl": -10.0}))
            stack.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live._compute_apex_day_pnl",
                side_effect=Exception("db locked")))
            stack.enter_context(patch(
                "backend.live_config.get_live_config", return_value=live_cfg({"l0_portfolio_loss_cap_max": 500.0})))
            stack.enter_context(patch("backend.db.get_ticker_thresholds", return_value={}))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live._ny_today", return_value="2026-08-11"))
            dq_mock = stack.enter_context(patch("backend.alerts.alert_data_quality_divergence"))
            result = gate_runner_live.run()

        _clear_dq_latches()
        assert result == []
        dq_mock.assert_called_once_with(-10.0, None, [], {})


class TestApexDayPnl:
    """_compute_apex_day_pnl: realized (booked today) + unrealized (matched
    open rows), with broker-missing tickers surfaced rather than zero-filled.

    Both terms must be genuine daily figures (fixed 2026-08-16, see
    2026-08-12-apex-dual-logging-daily-pnl-conflation-prefix-reference):
    unrealized reads unrealized_intraday_pnl, not unrealized_pnl; realized
    uses entry-to-exit pnl only for same-day entries, prior-close-to-exit
    for carried-over positions."""

    def test_realized_and_unrealized_sum_same_day_entries(self):
        """Same-day entry + exit: entry-to-exit pnl already is a daily
        figure, no prior-close lookup needed."""
        from datetime import datetime, timezone

        from backend.gate import gate_runner_live
        today_iso = datetime.now(timezone.utc).isoformat()
        with ExitStack() as stack:
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_live_trades_exited_since",
                return_value=[
                    {"pnl": 12.5, "timestamp": today_iso, "ticker": "AAA",
                     "exit_price": 0.0, "qty": 0.0},
                    {"pnl": -4.0, "timestamp": today_iso, "ticker": "BBB",
                     "exit_price": 0.0, "qty": 0.0},
                ],
            ))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_open_live_trades",
                return_value=[{"ticker": "MSFT"}, {"ticker": "CRM"}],
            ))
            pnl, missing, _ = gate_runner_live._compute_apex_day_pnl([
                {"ticker": "MSFT", "unrealized_intraday_pnl": -4.8},
                {"ticker": "CRM", "unrealized_intraday_pnl": -1.6},
            ])
        assert pnl == pytest.approx(12.5 - 4.0 - 4.8 - 1.6)
        assert missing == []

    def test_carried_over_exit_uses_prior_close_not_entry_price(self):
        """Position opened on an earlier day, exited today: realized
        contribution must be exit_price vs. prior_close, not vs. entry —
        entry-to-exit would double-count the pre-today portion of the move
        (the defect the 2026-08-12 HON reading exposed: +$16.86 true daily
        vs. -$60.84 lifetime on the same exit)."""
        from backend.gate import gate_runner_live
        with ExitStack() as stack:
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_live_trades_exited_since",
                return_value=[
                    {"pnl": -60.84, "timestamp": "2026-08-04T17:14:31+00:00",
                     "ticker": "HON", "exit_price": 234.21, "qty": 4},
                ],
            ))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_open_live_trades",
                return_value=[],
            ))
            stack.enter_context(patch(
                "backend.brokers.alpaca.get_prior_close",
                return_value=230.005,
            ))
            pnl, missing, _ = gate_runner_live._compute_apex_day_pnl([])
        assert pnl == pytest.approx((234.21 - 230.005) * 4)
        assert missing == []

    def test_carried_over_exit_falls_back_to_lifetime_pnl_when_no_prior_close(self):
        """get_prior_close returning None (data-fetch failure) must not
        crash or silently zero the leg — falls back to lifetime pnl, a
        known-imprecise but non-fatal degradation."""
        from backend.gate import gate_runner_live
        with ExitStack() as stack:
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_live_trades_exited_since",
                return_value=[
                    {"pnl": -60.84, "timestamp": "2026-08-04T17:14:31+00:00",
                     "ticker": "HON", "exit_price": 234.21, "qty": 4},
                ],
            ))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_open_live_trades",
                return_value=[],
            ))
            stack.enter_context(patch(
                "backend.brokers.alpaca.get_prior_close",
                return_value=None,
            ))
            pnl, missing, _ = gate_runner_live._compute_apex_day_pnl([])
        assert pnl == pytest.approx(-60.84)
        assert missing == []

    # ── An OPEN row absent from the broker (2026-09-25) ─────────────────────
    # Driven through the real find_exit_fill with only the broker feeds
    # mocked, so the since-entry invariant is exercised, not stubbed. QCOM
    # row 66's real numbers: entered 09-21, TP filled 09-25 16:06:35Z at
    # $205.28 x 6, prior close ~$194.29.

    _QCOM = {"id": 66, "ticker": "QCOM", "timestamp": "2026-09-21T18:57:52+00:00",
             "entry_price": 193.65, "qty": 6.0}

    def _bracket(self, filled_qty, filled_at="2026-09-25T16:06:35+00:00"):
        return {"id": "parent-66", "ticker": "QCOM", "side": "buy", "type": "market",
                "filled_qty": 6.0, "filled_price": 193.65,
                "filled_at": "2026-09-21T18:57:53+00:00",
                "legs": [
                    {"id": "tp", "side": "sell", "order_type": "limit", "status": "filled",
                     "qty": 6.0, "filled_qty": filled_qty, "filled_avg_price": 205.28,
                     "filled_at": filled_at},
                    {"id": "sl", "side": "sell", "order_type": "stop", "status": "canceled",
                     "qty": 6.0, "filled_qty": None, "filled_avg_price": None,
                     "filled_at": None},
                ]}

    def _day_pnl(self, orders, activities=()):
        from backend.gate import gate_runner_live
        with ExitStack() as stack:
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_live_trades_exited_since", return_value=[]))
            stack.enter_context(patch(
                "backend.gate.gate_runner_live.get_open_live_trades", return_value=[dict(self._QCOM)]))
            stack.enter_context(patch("backend.brokers.alpaca.get_prior_close", return_value=194.29))
            stack.enter_context(patch("backend.brokers.alpaca.get_orders", return_value=orders))
            stack.enter_context(patch("backend.brokers.alpaca.get_activities",
                                      return_value=list(activities)))
            return gate_runner_live._compute_apex_day_pnl([])  # QCOM absent from broker

    def test_filled_sell_since_entry_explains_absence_no_halt(self):
        """The 09-25 shape: broker already flat, ledger not yet booked. The
        fill is counted as realized — (205.28 - 194.29) x 6 = 65.94, the
        divergence the false halt reported — and QCOM is not flagged."""
        pnl, missing, evidence = self._day_pnl([self._bracket(filled_qty=6.0)])
        assert missing == []
        assert pnl == pytest.approx((205.28 - 194.29) * 6, abs=0.01)
        assert "not yet booked" in evidence["QCOM"]

    def test_no_fill_still_halts(self):
        """Positive control: absent from the broker, no fill in either feed
        — the HON shape. Must still be flagged, and contribute nothing.

        As of 2026-09-25 this test is the ONLY evidence the data-quality
        halt catches what it was built for: in production it has fired
        twice (09-16, 09-25), both false, and never on a real
        disappearance. Do not weaken or delete it without replacing that
        evidence."""
        pnl, missing, evidence = self._day_pnl(orders=[], activities=[])
        assert missing == ["QCOM"]
        assert pnl == 0.0
        assert "both_feeds_empty" in evidence["QCOM"]

    def test_filled_sell_before_entry_does_not_explain_absence(self):
        """A filled sell from an earlier QCOM trade (before row 66's entry)
        in both feeds must not explain a genuine disappearance — without the
        since-entry invariant, any ticker ever traded would be explained
        away."""
        earlier = self._bracket(filled_qty=6.0, filled_at="2026-09-10T15:00:00+00:00")
        earlier_activity = {"ticker": "QCOM", "side": "sell", "price": 188.0, "qty": 6.0,
                            "leaves_qty": 0.0, "order_id": "old",
                            "filled_at": "2026-09-10T15:00:00+00:00"}
        pnl, missing, _ = self._day_pnl([earlier], activities=[earlier_activity])
        assert missing == ["QCOM"]
        assert pnl == 0.0

    def test_partial_fill_counts_filled_qty_and_halts_on_remainder(self):
        """A fill covering 3 of 6 shares: the 3 are counted at their fill,
        the remaining 3 are unexplained and still flag."""
        pnl, missing, evidence = self._day_pnl([self._bracket(filled_qty=3.0)])
        assert missing == ["QCOM"]
        assert pnl == pytest.approx((205.28 - 194.29) * 3, abs=0.01)
        assert "3 sh unexplained" in evidence["QCOM"]


class TestAuditCheck66:
    """CHECK 66's dynamic sub-check flags any standing UNRECONCILED row."""

    def test_check66_flags_unreconciled_row(self):
        from backend import db as db_module
        trade_id = _open_trade(ticker="TESTX", order_id="ord-check66")
        mark_live_trade_unreconciled(trade_id, "test: simulated wipe, no fill found")

        from audit import _audit_core
        from audit import checks_gate

        _audit_core.findings.clear()
        _audit_core.triggered.clear()
        with patch("audit.checks_gate.REPO") as repo_mock:
            # Point CHECK 66's DB lookup at the same (temp) DB the rest of this
            # test file uses, and let the static file-based sub-checks run
            # against the real repo tree.
            import pathlib
            repo_mock.__truediv__ = lambda self, other: (
                db_module.DB_PATH if other == "data/apex.db"
                else pathlib.Path(__file__).resolve().parent.parent / other
            )
            checks_gate.check66()

        matches = [f for f in _audit_core.findings
                   if f[0] == 66 and "TESTX" in f[4]]
        assert len(matches) == 1
        assert matches[0][2] == "CRITICAL"

        # Clean up so this row doesn't linger in the shared test DB for other tests.
        resolve_unreconciled(trade_id, "WRITTEN_OFF", "test cleanup")

    @staticmethod
    def _run_on(db_path):
        """CHECK 66 with its DB pointed at db_path; the static sub-checks read the real tree."""
        import pathlib
        from audit import _audit_core
        from audit import checks_gate
        _audit_core.findings.clear()
        _audit_core.triggered.clear()
        with patch("audit.checks_gate.REPO") as repo_mock:
            repo_mock.__truediv__ = lambda self, other: (
                db_path if other == "data/apex.db"
                else pathlib.Path(__file__).resolve().parent.parent / other
            )
            checks_gate.check66()
        return [f for f in _audit_core.findings if f[0] == 66 and f[3] == "data/apex.db:live_trades"]

    def test_check66_flags_a_database_without_live_trades(self, tmp_path):
        """Induced: a readable database with no live_trades table. Until 2026-12-07 this returned silently."""
        import sqlite3
        db_path = tmp_path / "apex.db"
        sqlite3.connect(db_path).execute("CREATE TABLE other (x)").connection.close()
        rows = self._run_on(db_path)
        assert len(rows) == 1
        assert rows[0][2] == "CRITICAL"
        assert "did not evaluate" in rows[0][4] and "no such table: live_trades" in rows[0][4]

    def test_check66_flags_a_file_that_is_not_a_database(self, tmp_path):
        """Induced: sqlite3.DatabaseError, the case the old `except sqlite3.Error: return` swallowed as harmless."""
        db_path = tmp_path / "apex.db"
        db_path.write_bytes(b"this is not a sqlite database" * 64)
        rows = self._run_on(db_path)
        assert len(rows) == 1
        assert rows[0][2] == "CRITICAL"
        assert "DatabaseError" in rows[0][4]
        assert db_path.read_bytes() == b"this is not a sqlite database" * 64   # opened read-only, untouched


class TestResolveUnreconciled:
    def test_written_off_clears_the_halt(self):
        trade_id = _open_trade(ticker="TESTY", order_id="ord-resolve-1")
        mark_live_trade_unreconciled(trade_id, "test: simulated wipe")
        assert any(t["id"] == trade_id for t in get_unreconciled_live_trades())

        resolve_unreconciled(trade_id, "WRITTEN_OFF", "Alpaca support confirmed the wipe, ticket #123")

        assert not any(t["id"] == trade_id for t in get_unreconciled_live_trades())

    def test_confirmed_exit_requires_price(self):
        trade_id = _open_trade(ticker="TESTZ", order_id="ord-resolve-2")
        mark_live_trade_unreconciled(trade_id, "test: simulated wipe")
        with pytest.raises(ValueError):
            resolve_unreconciled(trade_id, "CONFIRMED_EXIT", "evidence without a price")

    def test_resolve_requires_evidence(self):
        trade_id = _open_trade(ticker="TESTW", order_id="ord-resolve-3")
        mark_live_trade_unreconciled(trade_id, "test: simulated wipe")
        with pytest.raises(ValueError):
            resolve_unreconciled(trade_id, "WRITTEN_OFF", "")


class TestReopenUnreconciled:
    """
    reopen_unreconciled(): a third resolution path for the case neither
    CONFIRMED_EXIT nor WRITTEN_OFF describes — the position was confirmed
    still held at the broker, so the UNRECONCILED freeze was a reporting-layer
    false alarm, not a real exit or a real loss (2026-08-06/07 HON incident).
    """

    def test_reopen_clears_halt_and_restores_open_with_no_fabricated_exit(self):
        trade_id = _open_trade(ticker="TESTR", order_id="ord-reopen-1")
        mark_live_trade_unreconciled(trade_id, "test: simulated snapshot omission")
        assert any(t["id"] == trade_id for t in get_unreconciled_live_trades())

        reopen_unreconciled(
            trade_id,
            "portfolio-history replay: position held continuously, no dip",
        )

        assert not any(t["id"] == trade_id for t in get_unreconciled_live_trades())
        reopened = next(t for t in get_open_live_trades() if t["id"] == trade_id)
        assert reopened["outcome"] == "OPEN"
        assert reopened["exit_price"] is None
        assert reopened["pnl"] is None
        assert reopened["exited_at"] is None

    def test_reopen_requires_evidence(self):
        trade_id = _open_trade(ticker="TESTQ", order_id="ord-reopen-2")
        mark_live_trade_unreconciled(trade_id, "test: simulated snapshot omission")
        with pytest.raises(ValueError):
            reopen_unreconciled(trade_id, "")

    def test_reopen_refuses_a_row_that_is_not_unreconciled(self):
        trade_id = _open_trade(ticker="TESTP", order_id="ord-reopen-3")
        # Never frozen — still plain OPEN.
        with pytest.raises(ValueError):
            reopen_unreconciled(trade_id, "should not apply to an already-open row")
