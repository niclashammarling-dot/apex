"""
Alpaca broker client — wraps alpaca-py SDK for live order execution.

All public functions return plain dicts so callers don't need to import
Alpaca SDK types. Requires ALPACA_API_KEY, ALPACA_SECRET_KEY, ALPACA_BASE_URL
in .env.

Paper trading:  ALPACA_BASE_URL=https://paper-api.alpaca.markets
Live trading:   ALPACA_BASE_URL=https://api.alpaca.markets
"""
import time

from loguru import logger

# Imported once at module load — not per-call. alpaca-py is a hard dependency
# (requirements.txt), and importing lazily inside functions let concurrent
# threads (gate runner's ThreadPoolExecutor + FastAPI request threads) race to
# import the same submodule for the first time, which deadlocks CPython's
# per-module import lock (observed 2026-06-23: "deadlock detected by
# _ModuleLock('alpaca.trading.enums')" — once that happens the process is
# poisoned and every subsequent broker call hangs until restart).
from alpaca.common.exceptions import APIError
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderClass, OrderSide, OrderStatus, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import (
    GetOrdersRequest,
    GetPortfolioHistoryRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    ReplaceOrderRequest,
    StopLossRequest,
    TakeProfitRequest,
)

from backend.brokers.limits import limited


class OrderTerminalError(Exception):
    """Order is already in a terminal state (filled, cancelled, expired).
    Callers should stop managing the leg and let the exit-reconciliation cycle
    record the close."""


def _client():
    """Return a TradingClient built from current config."""
    from backend.config import ALPACA_API_KEY, ALPACA_BASE_URL, ALPACA_SECRET_KEY
    paper = "paper-api" in ALPACA_BASE_URL
    return limited(TradingClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, paper=paper))


# ── Account ───────────────────────────────────────────────────────────────────

def get_account(client=None) -> dict:
    """Return account summary (equity, cash, buying_power, day P&L). `client`: another account's TradingClient
    (the REAL tab's read-only client, backend/brokers/alpaca_real.py); default this process's."""
    try:
        acct = (client or _client()).get_account()
        return {
            "equity":            float(acct.equity),
            "cash":              float(acct.cash),
            "buying_power":      float(acct.buying_power),
            "last_equity":       float(acct.last_equity),
            "day_pnl":           round(float(acct.equity) - float(acct.last_equity), 2),
            "day_pnl_pct":       round((float(acct.equity) - float(acct.last_equity)) / float(acct.last_equity), 4)
                                 if float(acct.last_equity) > 0 else 0.0,
            "pattern_day_trader": acct.pattern_day_trader,
            "trading_blocked":   acct.trading_blocked,
            "account_blocked":   acct.account_blocked,
            "status":            _enum_value(acct.status),
        }
    except Exception as e:
        logger.error(f"Alpaca get_account failed: {e}")
        raise


# ── Positions ─────────────────────────────────────────────────────────────────

def get_positions(client=None) -> list[dict]:
    """Return all open positions (`client` as get_account's)."""
    try:
        positions = (client or _client()).get_all_positions()
        return [
            {
                "ticker":           p.symbol,
                "qty":              float(p.qty),
                "side":             _enum_value(p.side),
                "avg_entry_price":  float(p.avg_entry_price),
                "current_price":    float(p.current_price) if p.current_price else None,
                "market_value":     float(p.market_value) if p.market_value else None,
                "cost_basis":       float(p.cost_basis),
                "unrealized_pnl":   float(p.unrealized_pl) if p.unrealized_pl else None,
                "unrealized_pct":   float(p.unrealized_plpc) if p.unrealized_plpc else None,
                # Since-entry P&L (unrealized_pnl above) is the wrong term for a
                # daily comparison on a position more than one day old — this is
                # Alpaca's own daily figure (today's mark vs. prior close), the
                # field _compute_apex_day_pnl needs instead. See
                # 2026-08-12-apex-dual-logging-daily-pnl-conflation-prefix-reference.
                "unrealized_intraday_pnl": float(p.unrealized_intraday_pl) if p.unrealized_intraday_pl else None,
                "change_today":     float(p.change_today) if p.change_today else None,
            }
            for p in positions
        ]
    except Exception as e:
        logger.error(f"Alpaca get_positions failed: {e}")
        raise


# ── Orders ────────────────────────────────────────────────────────────────────

def get_orders(limit: int = 50, nested: bool = False, client=None) -> list[dict]:
    """Return recent orders (all statuses). Pass nested=True to include bracket legs (`client` as get_account's)."""
    try:
        req = GetOrdersRequest(status=QueryOrderStatus.ALL, limit=limit, nested=nested)
        orders = (client or _client()).get_orders(filter=req)
        return [
            {
                "id":           str(o.id),
                "ticker":       o.symbol,
                "side":         _enum_value(o.side),
                "type":         _enum_value(o.order_type),
                "qty":          float(o.qty) if o.qty else None,
                "filled_qty":   float(o.filled_qty) if o.filled_qty else None,
                "filled_price": float(o.filled_avg_price) if o.filled_avg_price else None,
                "status":       _enum_value(o.status),
                "submitted_at": o.submitted_at.isoformat() if o.submitted_at else None,
                "filled_at":    o.filled_at.isoformat() if o.filled_at else None,
                "legs": [
                    {
                        "id":               str(leg.id),
                        "side":             _enum_value(leg.side),
                        "order_type":       _enum_value(leg.order_type),
                        "status":           _enum_value(leg.status),
                        "qty":              float(leg.qty) if leg.qty else None,
                        "filled_qty":       float(leg.filled_qty) if leg.filled_qty else None,
                        "filled_avg_price": float(leg.filled_avg_price) if leg.filled_avg_price else None,
                        "filled_at":        leg.filled_at.isoformat() if leg.filled_at else None,
                    }
                    for leg in (o.legs or [])
                ] if nested else [],
            }
            for o in orders
        ]
    except Exception as e:
        logger.error(f"Alpaca get_orders failed: {e}")
        raise


# The raw keys get_activities reads (CHECK 72, built 2026-12-09; Niclas: "bygg den nu, och lås versionen"). The call
# goes through the REST client's generic .get(), so no SDK model holds the response shape: a renamed key read with
# .get() would map every ticker to None, the sell fills would come back empty, and _find_exit_from_orders would
# record a false "both_feeds_empty" (CONFIRMED ABSENT). A row missing one of these raises instead, naming the keys,
# and the caller takes its visible "activities_unavailable" path. `id` is the next page's token for every type.
ACTIVITY_PAGE_KEY = "id"
FILL_REQUIRED_KEYS = ("id", "symbol", "side", "qty", "price", "transaction_time", "order_id", "leaves_qty")
CONTRACT_ERROR = "activities contract"


class ActivitiesContractError(ValueError):
    """An activities row lacks a key get_activities reads (CHECK 72)."""


def activities_contract_missing(rows: list[dict], activity_type: str) -> list[str]:
    """The required keys absent from at least one row, in FILL_REQUIRED_KEYS order (only the page key for other
    types). Empty when the contract holds."""
    required = FILL_REQUIRED_KEYS if activity_type == "FILL" else (ACTIVITY_PAGE_KEY,)
    return [k for k in required if any(k not in a for a in rows)]


def get_activities(activity_type: str = "FILL", after: str | None = None,
                    page_size: int = 100) -> list[dict]:
    """
    Raw account-activities read, account-wide — the ledger feed, not the
    orders feed. No SDK method exists for this on TradingClient (only
    BrokerClient.get_account_activities, a different Alpaca product hitting
    /accounts/activities, plural); this calls the underlying REST client's
    generic .get() against the Trading API's /account/activities/{type}
    directly, same auth session as every other call in this module. That
    generic .get() carries no SDK-level contract for this endpoint — a
    response-shape change on a future alpaca-py upgrade breaks this call
    silently, not with an exception a test would catch.

    No ticker/symbol filter of any kind exists on this endpoint — confirmed
    2026-08-23 against alpaca-py 0.44.0's GetAccountActivitiesRequest field
    list (account_id, activity_types, date, until, after, direction,
    page_size, page_token — no symbol field, even on the Broker API's
    request model for the same underlying activities system). Callers must
    filter by ticker client-side, same as get_orders() above already does.

    Manually paginated via page_token (that field's semantics: the `id` of
    the last activity returned, not an opaque cursor — direction=DESC, the
    default, ends the next page *before* that id). Terminates on an empty
    page, mirroring BrokerClient's own iterator termination condition
    exactly — a short-page break was tried first and rejected because
    nothing in the docs guarantees a non-final page can't be short.
    `date` is mutually exclusive with `after`/`until` (the SDK's own request
    model raises on both being set) — `after` is passed instead, scoping
    the read to the trade's own entry timestamp and keeping the page count
    small, which also enforces the postdate-entry invariant at the source.

    `page_size` defaults to 100 in normal use but is exposed as a parameter
    (2026-09-10, design review) so a test can force pagination deterministically
    against the real endpoint without waiting for the paper account to
    naturally accumulate a deep-fill history — see
    test_pagination_and_field_mapping_against_real_endpoint in
    tests/test_live_reconciliation.py, gated on ALPACA_API_KEY being set.

    Run 2026-09-10 against page_size=2: 108 FILL activities walked back
    across ~54 real pages via page_token, every row correctly mapped
    (symbol→ticker, qty/price/leaves_qty coerced to float). No longer
    unverified against a live response — confirmed against this account's
    real activity history, not just the SDK's documented contract.
    """
    activities: list[dict] = []
    page_token: str | None = None
    try:
        while True:
            params: dict = {"page_size": page_size}
            if after:
                params["after"] = after
            if page_token:
                params["page_token"] = page_token
            page = _client().get(f"/account/activities/{activity_type}", params) or []
            if not page:
                break
            missing = activities_contract_missing(page, activity_type)
            if missing:
                import alpaca
                raise ActivitiesContractError(
                    f"{CONTRACT_ERROR}: /account/activities/{activity_type} rows lack {missing} "
                    f"(alpaca-py {getattr(alpaca, '__version__', '?')}; keys seen {sorted(set().union(*map(set, page)))})")
            activities.extend(page)
            page_token = page[-1][ACTIVITY_PAGE_KEY]
        return [
            {
                # alpaca-py's TradeActivity pydantic model has no alias
                # config (checked 2026-08-23 — no alias_generator, no
                # per-field Field(alias=...)), so the raw wire key really is
                # "symbol", matching the model attribute name exactly. Not
                # "ticker" — every other function in this module renames
                # symbol->ticker at this same boundary; this is that
                # boundary for activities.
                "ticker":     a.get("symbol"),
                "side":       (a.get("side") or "").lower(),
                "qty":        float(a["qty"]) if a.get("qty") else None,
                "price":      float(a["price"]) if a.get("price") else None,
                "filled_at":  a.get("transaction_time"),
                "order_id":   a.get("order_id"),
                # 0 once the order is fully filled; >0 means this row is one
                # slice of a still-filling order (TradeActivity carries this
                # because a single sell order can generate several partial-
                # fill rows before completion — see _find_exit_from_orders'
                # grouping logic, which needs this to avoid booking one
                # slice's price as if it were the whole exit).
                "leaves_qty": float(a["leaves_qty"]) if a.get("leaves_qty") is not None else None,
            }
            for a in activities
        ]
    except Exception as e:
        logger.warning(f"Alpaca get_activities: {e}")
        raise


# ── Order placement ───────────────────────────────────────────────────────────

def get_fee_activities(after: str) -> list[dict]:
    """FEE activities since `after` (2026-10-31, for the fill reconcile): date, sub_type and the signed
    net_amount. Same paged raw read as get_activities, which maps FILL rows and would drop net_amount.
    Seen 2026-10-31 on the paper account: daily CAT fees of -$0.01 for each day with trades."""
    out: list[dict] = []
    page_token: str | None = None
    while True:
        params: dict = {"page_size": 100, "after": after}
        if page_token:
            params["page_token"] = page_token
        page = _client().get("/account/activities/FEE", params) or []
        if not page:
            break
        out.extend({"date": a.get("date"), "sub_type": a.get("activity_sub_type"),
                    "net_amount": float(a.get("net_amount") or 0)} for a in page)
        page_token = page[-1].get("id")
    return out


def client_order_id(book: str, ticker: str, cycle: str, side: str, kind: str | None = None) -> str:
    """apex-<book>-<ticker>-<cycle>-<side>[-<kind>] (2026-11-14, Saturday order item 7c): the same decision in the same
    cycle always carries the same id, so Alpaca refuses a second submit of it. Alpaca's limit is 128 characters."""
    return "-".join(x for x in ("apex", book, ticker, cycle, side, kind) if x)[:128]


# An entry order read back in one of these right after its submit was not taken by Alpaca (E1, R102 d). Alpaca's own
# vocabulary through the enum ("canceled", never "cancelled": the 2026-08-06 HON misread).
ENTRY_NOT_RECEIVED = frozenset({OrderStatus.REJECTED.value, OrderStatus.CANCELED.value, OrderStatus.EXPIRED.value})


def get_open_orders(ticker: str) -> list[dict]:
    """The ticker's open orders at Alpaca, any side (E1, Saturday 2026-11-28; vault scope
    raw/notes/2026-11/2026-11-27-apex-e1-pre-submit-broker-read-scope.md). Read before an entry is submitted: an
    accepted but unfilled buy has no position yet, so the serial phase's get_positions() cannot see it, and a resubmit
    after the 4-hour broker_unknown cooling carries a new client order id that Alpaca's uniqueness does not stop.
    Raises on any failure: the caller fails closed (Niclas 2026-11-27)."""
    try:
        req = GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[ticker], limit=50)
        orders = _client().get_orders(filter=req)
    except Exception as e:
        logger.error(f"Alpaca get_open_orders({ticker}) failed: {e}")
        raise
    return [{"id": str(o.id), "ticker": o.symbol, "side": _enum_value(o.side), "type": _enum_value(o.order_type),
             "status": _enum_value(o.status), "client_order_id": getattr(o, "client_order_id", None)}
            for o in orders]


def get_order_by_client_id(client_id: str) -> dict | None:
    """The order submitted under client_id, or None when Alpaca has none (404). Any other failure raises: the
    caller cannot tell 'not placed' from 'unknown' then, and records broker_unknown (order item 7c)."""
    try:
        order = _client().get_order_by_client_id(client_id)
    except Exception as e:
        if getattr(e, "status_code", None) == 404 or "not found" in str(e).lower():
            return None
        raise
    return {"id": str(order.id), "status": _enum_value(order.status),
            "filled_qty": float(order.filled_qty) if order.filled_qty else None,
            "client_order_id": getattr(order, "client_order_id", client_id)}


def place_bracket_order(
    ticker: str,
    notional: float,
    current_price: float,
    take_profit_pct: float,
    stop_loss_pct: float,
    client_order_id: str | None = None,
) -> str:
    """
    Place a market bracket order (entry + TP limit + SL stop).
    Returns the Alpaca order ID string.

    Uses notional → qty conversion because Alpaca bracket orders require qty.
    Alpaca bracket orders do not support fractional shares — qty is floored to
    the nearest whole share. Prices rounded to 2dp (sufficient for US equities).
    """
    qty = int(notional / current_price)  # floor to whole shares — bracket orders require integer qty
    # Ruled 2026-10-28 (Niclas, lock labels phase 2: "L1 måste kontrollera först att beloppet räcker"): L1 refuses
    # before the chain when the notional cannot buy one share (rule notional_too_small, no Claude call); built on
    # lock-labels-phase2, merges 2026-10-31. Counted: 11 rows 2026-10-12..10-16, all LLY (PRODUCTION_GAP row 34).
    # This raise stays as the last guard.
    if qty <= 0:
        raise ValueError(f"Computed qty={qty} for {ticker} @ ${current_price:.2f} notional=${notional:.2f}")

    tp_price = round(current_price * (1 + take_profit_pct), 2)
    sl_price = round(current_price * (1 - stop_loss_pct), 2)

    req = MarketOrderRequest(
        symbol=ticker,
        qty=qty,
        side=OrderSide.BUY,
        time_in_force=TimeInForce.GTC,
        order_class=OrderClass.BRACKET,
        take_profit=TakeProfitRequest(limit_price=tp_price),
        stop_loss=StopLossRequest(stop_price=sl_price),
        client_order_id=client_order_id,
    )

    order = _client().submit_order(req)
    logger.info(
        f"Alpaca bracket order placed [{ticker}]: qty={qty} @ ~${current_price:.2f} "
        f"TP=${tp_price:.2f} SL=${sl_price:.2f} order_id={order.id}"
    )
    return str(order.id)


def place_oco_exit(ticker: str, qty: float, tp_price: float, sl_price: float,
                   client_order_id: str | None = None) -> str:
    """
    Place a standalone OCO exit pair (TP limit + SL stop, linked — either leg
    filling cancels the other) on a position that is already held, with no
    entry leg. Use this to (re)arm broker-side protection on a position whose
    original bracket legs are gone (cancelled/expired) but the shares are
    still held — e.g. reopen_unreconciled(). Returns the Alpaca order ID.
    """
    req = LimitOrderRequest(
        symbol=ticker,
        qty=qty,
        side=OrderSide.SELL,
        time_in_force=TimeInForce.GTC,
        order_class=OrderClass.OCO,
        take_profit=TakeProfitRequest(limit_price=round(tp_price, 2)),
        stop_loss=StopLossRequest(stop_price=round(sl_price, 2)),
        client_order_id=client_order_id,
    )
    order = _client().submit_order(req)
    logger.info(
        f"Alpaca OCO exit placed [{ticker}]: qty={qty} "
        f"TP=${tp_price:.2f} SL=${sl_price:.2f} order_id={order.id}"
    )
    return str(order.id)


def _enum_value(x) -> str | None:
    """
    alpaca-py's OrderStatus/OrderSide/OrderType are str-mixin Enums, but
    str(member) still returns Enum's "ClassName.MEMBER_NAME" repr, not the
    plain value ("OrderStatus.CANCELED", not "canceled") — a well-known
    Python str-Enum gotcha. Every consumer expects Alpaca's real lowercase
    status vocabulary; .value gives that. getattr() falls through cleanly
    if x is already a plain string (or None).
    """
    if x is None:
        return None
    return getattr(x, "value", x)


def get_order_by_id(order_id: str) -> dict:
    """Return a single order with its bracket legs."""
    import uuid
    try:
        order = _client().get_order_by_id(uuid.UUID(order_id))
        legs = []
        for leg in (order.legs or []):
            legs.append({
                "id":               str(leg.id),
                "side":             _enum_value(leg.side),
                "order_type":       _enum_value(leg.order_type),
                "status":           _enum_value(leg.status),
                "limit_price":      float(leg.limit_price)      if leg.limit_price      else None,
                "stop_price":       float(leg.stop_price)       if leg.stop_price       else None,
                "qty":              float(leg.qty)              if leg.qty              else None,
                "filled_qty":       float(leg.filled_qty)       if leg.filled_qty       else None,
                "filled_avg_price": float(leg.filled_avg_price) if leg.filled_avg_price else None,
                "filled_at":        leg.filled_at.isoformat()   if leg.filled_at        else None,
            })
        return {
            "id":               str(order.id),
            "ticker":           order.symbol,
            "status":           _enum_value(order.status),
            "filled_avg_price": float(order.filled_avg_price) if order.filled_avg_price else None,
            "filled_qty":       float(order.filled_qty)       if order.filled_qty       else None,
            "filled_at":        order.filled_at.isoformat()   if order.filled_at        else None,
            "legs":             legs,
        }
    except Exception as e:
        logger.error(f"Alpaca get_order_by_id [{order_id}] failed: {e}")
        raise


def get_portfolio_history(period: str = "1M", client=None) -> list[dict]:
    """
    Return daily equity curve from Alpaca portfolio history.
    Returns list of {ts, balance} dicts compatible with the demo EquityCurve format.
    Filters out zero-equity days (pre-activity on a fresh account). Each point is labelled with the New York date of
    its stamp, the session it closes (2026-12-18: the stamp is 01:00 UTC, 20:00 ET of that session; the UTC date
    labelled every point one day late, found 2026-11-25 and fixed when the REAL tab became the first caller).
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    try:
        req  = GetPortfolioHistoryRequest(period=period, timeframe="1D")
        hist = (client or _client()).get_portfolio_history(history_filter=req)
        base = float(hist.base_value) if hist.base_value else 0.0

        points = [{"ts": "Start", "balance": base}]
        for ts, eq in zip(hist.timestamp or [], hist.equity or []):
            if not eq or eq == 0.0:
                continue
            date_str = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
            points.append({"ts": date_str, "balance": round(float(eq), 2)})

        return points
    except Exception as e:
        logger.error(f"Alpaca get_portfolio_history failed: {e}")
        raise


def get_prior_close(ticker: str) -> float | None:
    """
    Most recent completed trading session's closing price for ticker, as of
    now — the reference point for computing a same-day exit's *daily* P&L
    contribution (exit_price - prior_close) rather than its lifetime one
    (exit_price - entry_price). Needed only for positions that were opened
    on an earlier calendar day and exited today; a position opened and
    exited same-day has no prior-close leg to subtract (entry price already
    is today's reference).

    Returns None on any data-fetch failure rather than raising — callers
    must treat None as "cannot compute daily realized for this exit," not
    silently fall back to a wrong number. See
    2026-08-12-apex-dual-logging-daily-pnl-conflation-prefix-reference.
    """
    from datetime import datetime, timedelta, timezone

    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY

    try:
        client = limited(StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY))
        now = datetime.now(timezone.utc)
        # The free data plan rejects any SIP query whose window touches the
        # last 15 minutes ("subscription does not permit querying recent SIP
        # data"). We only need the last *completed* session, so end the
        # window 16 minutes back — keeps consolidated SIP closes rather than
        # switching to the IEX-only feed. Observed live 2026-09-14.
        req = StockBarsRequest(
            symbol_or_symbols=ticker,
            timeframe=TimeFrame.Day,
            start=now - timedelta(days=10),
            end=now - timedelta(minutes=16),
        )
        bars = client.get_stock_bars(req)
        rows = bars[ticker] if ticker in bars.data else []
        if len(rows) < 2:
            logger.warning(f"Alpaca get_prior_close [{ticker}]: fewer than 2 daily bars returned")
            return None
        # Most recent complete session strictly before today — the last bar
        # is often today's still-forming session, not yesterday's close.
        today = now.date()
        prior_bars = [b for b in rows if b.timestamp.date() < today]
        if not prior_bars:
            logger.warning(f"Alpaca get_prior_close [{ticker}]: no bar dated before today")
            return None
        return float(prior_bars[-1].close)
    except Exception as e:
        logger.error(f"Alpaca get_prior_close [{ticker}] failed: {e}")
        return None


def get_daily_open(ticker: str, day) -> float | None:
    """
    Official open of `day`'s regular session (daily SIP bar). Read by audit CHECK 93 to class a
    stop fill in the opening minutes as a gap (open at or below the stop) the way EXIT_PARITY R7
    measured it. Returns None on any failure or when no bar is dated `day`; the caller reports
    the missing open, never guesses a class.
    """
    from datetime import datetime, time as dtime, timedelta, timezone

    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY

    try:
        client = limited(StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY))
        start = datetime.combine(day, dtime(0), tzinfo=timezone.utc)
        # The free plan rejects a SIP window touching the last 15 minutes (see get_prior_close).
        end = min(start + timedelta(days=1), datetime.now(timezone.utc) - timedelta(minutes=16))
        bars = client.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=ticker, timeframe=TimeFrame.Day, start=start, end=end))
        rows = bars[ticker] if ticker in bars.data else []
        for b in rows:
            if b.timestamp.date() == day:
                return float(b.open)
        logger.warning(f"Alpaca get_daily_open [{ticker}]: no daily bar dated {day}")
        return None
    except Exception as e:
        logger.error(f"Alpaca get_daily_open [{ticker}] {day} failed: {e}")
        return None


def cancel_open_orders(ticker: str) -> int:
    """Cancel all open orders for ticker. Returns count cancelled."""
    try:
        req = GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[ticker])
        orders = _client().get_orders(filter=req)
        count = 0
        for o in orders:
            try:
                _client().cancel_order_by_id(o.id)
                count += 1
            except Exception as e:
                logger.warning(f"Alpaca cancel_order [{ticker}] order_id={o.id} failed: {e}")
        if count:
            logger.info(f"Alpaca cancel_open_orders [{ticker}]: cancelled {count} order(s)")
        return count
    except Exception as e:
        logger.error(f"Alpaca cancel_open_orders [{ticker}] failed: {e}")
        raise


def replace_stop_leg(leg_id: str, new_stop_price: float, qty: int, ticker: str) -> str:
    """
    Move a bracket SL stop leg to a higher stop price. Returns the new order ID.

    Primary path: PATCH (replace_order_by_id). On Alpaca's side this is a single
    server-side operation — the old leg transitions directly to REPLACED and the
    new leg appears as HELD in one round-trip with no observable gap state.
    Confirmed against paper trading on 2026-05-31: HELD stop leg, PATCH issued,
    old_id → OrderStatus.REPLACED, new_id → OrderStatus.HELD atomically.

    No fallback (2026-11-09, ruling R024): a PATCH failure raises and the caller retries next
    cycle with the old stop and the take-profit still resting. The cancel + standalone stop that
    stood here since 2026-05-31 (a12af72) cancelled the take-profit too, since Alpaca cancels the
    rest of a bracket group when one of its orders is cancelled (docs, Bracket Orders: "If any one
    of the orders is canceled, any remaining open order in the group is canceled"), and its stop
    sat outside the bracket, where the ratchet and protection_health do not look.
    """
    import uuid as _uuid

    try:
        result = _client().replace_order_by_id(
            order_id=_uuid.UUID(leg_id),
            order_data=ReplaceOrderRequest(stop_price=new_stop_price),
        )
        new_id = str(result.id)
        logger.info(
            f"Alpaca replace_stop_leg [{ticker}]: {leg_id[:8]} → {new_id[:8]} "
            f"stop=${new_stop_price:.2f} (PATCH)"
        )
        return new_id
    except APIError as patch_err:
        if patch_err.status_code == 422:
            raise OrderTerminalError(
                f"replace_stop_leg [{ticker}] leg={leg_id[:8]}: "
                f"order in terminal state — {patch_err}"
            ) from patch_err
        raise


# A cancel is acknowledged before the broker releases the qty its legs held: a close sent
# straight after cancel_open_orders() was refused 40310000 "insufficient qty available …
# held_for_orders" at both live time stops (VTR 2026-12-11, TMO 2026-12-15), and the position
# stood with its stop leg cancelled and no close for the 5 min to the next exit cycle. The
# close is retried on that refusal until the legs have released it, within this bound.
CLOSE_QTY_HELD_WAIT_S = 8.0
CLOSE_QTY_HELD_STEP_S = 0.5


def _qty_held_by_orders(e: Exception) -> bool:
    return "40310000" in str(e) or "held_for_orders" in str(e)


def close_position(ticker: str) -> dict:
    """Cancel open bracket legs then close the entire position for ticker.

    A refusal because the cancelled legs still hold the qty is retried every
    CLOSE_QTY_HELD_STEP_S until CLOSE_QTY_HELD_WAIT_S has passed; any other error,
    or the refusal past the bound, raises as before."""
    cancelled = cancel_open_orders(ticker)
    deadline = time.monotonic() + CLOSE_QTY_HELD_WAIT_S
    tries = 0
    while True:
        tries += 1
        try:
            order = _client().close_position(ticker)
            logger.info(f"Alpaca close_position [{ticker}]: order_id={order.id}"
                        + (f" (attempt {tries}, legs releasing the qty)" if tries > 1 else ""))
            return {
                "order_id":         str(order.id),
                "ticker":           ticker,
                "filled_avg_price": float(order.filled_avg_price) if order.filled_avg_price else None,
            }
        except Exception as e:
            if cancelled and _qty_held_by_orders(e) and time.monotonic() < deadline:
                time.sleep(CLOSE_QTY_HELD_STEP_S)
                continue
            logger.error(f"Alpaca close_position [{ticker}] failed"
                         + (f" after {tries} attempts" if tries > 1 else "") + f": {e}")
            raise
