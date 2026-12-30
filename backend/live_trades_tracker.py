"""
Live trades tracker — polls Alpaca bracket order legs for fills
and closes live_trades records with real P&L.

Also enforces a time-stop: if a position has been open longer than
max_hold_days (from live_config.json), it cancels the bracket order
and closes the position at market.

Called by the scheduler every EXIT_CHECK_INTERVAL minutes during market hours.
Only runs when LIVE_ENABLED=true.
"""
import threading
import time
from datetime import datetime, timezone

import yfinance as yf
from alpaca.trading.enums import OrderStatus
from loguru import logger

from backend.brokers.alpaca import OrderTerminalError
from backend.config import LIVE_ENABLED
from backend.data.daily_bars import whole
from backend.db import (
    QUOTE_EXIT,
    append_stop_ratchet,
    clear_alert_latch,
    close_live_trade,
    get_alert_latch_age_hours,
    get_open_live_trades,
    get_sector_score,
    mark_live_trade_unreconciled,
    record_entry_fill,
    set_alert_latch,
    set_live_trade_profit_lock_activated,
    update_live_trade_peak_price,
)

# Membership tests against Alpaca's real OrderStatus enum values (imported, not
# hand-typed) — a typo here (e.g. OrderStatus.CANCELLED) raises AttributeError
# at import time instead of silently compiling into a substring check that
# never matches. Pending = order could still receive a fill. Terminal = it
# can't; anything reaching the position-reconciliation branch with a terminal
# or unrecognized status should proceed to reconciliation, not wait forever.
# One live exit pass at a time in this process (2026-10-01). Two callers reach
# check_live_exit_conditions: the 5-min interval job and the startup catch-up
# _check_missed_live_exits, which since bdbedb2 (09-30) runs alongside the jobs.
# On a mid-session restart both can be inside the same pass, each holding its own
# OPEN snapshot, both calling close_position() and close_live_trade() on one row.
# Blocking, not skip: the second caller re-reads OPEN rows after the first has
# booked, so it does no harm and no protection pass is dropped. In-process only —
# across processes close_live_trade's OPEN predicate is the guard.
EXIT_LOCK = threading.Lock()

_PENDING_ORDER_STATUSES = {
    OrderStatus.NEW.value,
    OrderStatus.PARTIALLY_FILLED.value,
    OrderStatus.ACCEPTED.value,
    OrderStatus.PENDING_NEW.value,
    OrderStatus.PENDING_CANCEL.value,
    OrderStatus.PENDING_REPLACE.value,
    OrderStatus.PENDING_REVIEW.value,
    OrderStatus.ACCEPTED_FOR_BIDDING.value,
    OrderStatus.HELD.value,
    OrderStatus.STOPPED.value,
    OrderStatus.CALCULATED.value,
}
_TERMINAL_ORDER_STATUSES = {
    OrderStatus.FILLED.value,
    OrderStatus.CANCELED.value,
    OrderStatus.EXPIRED.value,
    OrderStatus.REPLACED.value,
    OrderStatus.DONE_FOR_DAY.value,
    OrderStatus.REJECTED.value,
}

# Wall-clock cap on how long "exit_in_progress" (a sell order actively
# filling per /account/activities, evidence of the exit happening rather
# than of nothing) can suppress the freeze path — 2026-09-10, added at
# design review. A genuinely stuck partial fill must eventually surface as
# UNRECONCILED rather than retry silently forever; 24h covers several
# cycles of ordinary lag while still catching a same-day stall.
EXIT_IN_PROGRESS_MAX_AGE_HOURS = 24.0


def _trading_days_since(iso_timestamp: str) -> int:
    """NYSE sessions held since iso_timestamp (holidays skipped since 2026-11-14, audit finding 7)."""
    from backend.market_calendar import trading_days_since
    return trading_days_since(iso_timestamp)


def _ticker_consecutive_down_days(ticker: str, n: int) -> bool:
    """Return True if ticker has closed down for n consecutive trading days."""
    try:
        hist = whole(yf.Ticker(ticker).history(period=f"{n + 5}d"), ticker).bars
        if hist.empty or len(hist) < n + 1:
            return False
        returns = hist["Close"].pct_change().dropna().values
        return len(returns) >= n and all(r < 0 for r in returns[-n:])
    except Exception as e:
        logger.warning(f"live regime exit [{ticker}]: down-day history not fetched, counted as not down — {e}")
        return False



# Audit finding 5 (R064 a, Niclas 2026-11-14): close_position returns before its market order fills, so a
# time-stop or regime close reads its own order back for up to CLOSE_FILL_READBACK_S before it falls back to
# the quote. A market order in a liquid name usually fills within a second; a fast market can take longer.
CLOSE_FILL_READBACK_S = 3.0
CLOSE_FILL_POLL_S = 0.5


def _book_close(broker, ticker: str, close: dict, quote: float) -> tuple[float, str, str | None]:
    """(exit_price, exited_at, exit_confidence) for a time-stop or regime close: the close order's fill, read
    back by its id. Still unfilled after the window: the quote, as every such close was booked before
    2026-11-14, with exit_confidence = QUOTE_EXIT naming the close order, so CHECK 89 counts the row and the
    broker's fill can be reconciled against it."""
    price, at = close.get("filled_avg_price"), close.get("filled_at")
    order_id = close.get("order_id")
    deadline = time.monotonic() + CLOSE_FILL_READBACK_S
    while not price and order_id:
        try:
            o = broker.get_order_by_id(order_id) or {}
        except Exception as e:
            logger.warning(f"Close readback [{ticker}]: order {order_id} not read — {e}")
            o = {}
        if o.get("filled_avg_price") and not _partially_filled(o):
            price, at = o["filled_avg_price"], o.get("filled_at")
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(CLOSE_FILL_POLL_S)
    now = datetime.now(timezone.utc).isoformat()
    if price:
        return float(price), at or now, None
    logger.warning(f"Close readback [{ticker}]: close order {order_id} unfilled after {CLOSE_FILL_READBACK_S:g}s — "
                   f"booked at the quote ${float(quote):.2f} ({QUOTE_EXIT}, CHECK 89)")
    return (float(quote), now,
            f"{QUOTE_EXIT}: close order {order_id} unfilled after {CLOSE_FILL_READBACK_S:g}s readback, booked at the quote")


def _exit_anchor(trade: dict) -> float:
    """The price the exit rules measure from: the signal quote the bracket TP/SL were
    set from. Moves to the fill only with the TP/SL re-anchor ruling (2026-10-13:
    bookkeeping moved to the fill, exit behaviour unchanged)."""
    return trade.get("signal_price") or trade["entry_price"]


def _capture_entry_fill(trade: dict, order: dict | None) -> None:
    """
    Replace the recorded entry (the signal quote) with the entry order's fill the
    first time the parent order reads filled. Updates the trade dict in place so this
    cycle's P&L uses the fill. A partial or unfilled parent is left for a later cycle;
    one that never fills shows in CHECK 89 (entry_filled_at still NULL).
    """
    if trade.get("entry_filled_at") or not order:
        return
    fill = order.get("filled_avg_price")
    if order.get("status") != "filled" or not fill:
        return
    filled_at = order.get("filled_at") or datetime.now(timezone.utc).isoformat()
    if record_entry_fill(trade["id"], float(fill), filled_at):
        quote = trade.get("signal_price") or trade["entry_price"]
        logger.info(f"Entry fill [{trade['ticker']}]: ${float(fill):.2f} "
                    f"(signal ${quote:.2f}, slip {float(fill) / quote - 1:+.2%})")
    trade["entry_price"]     = float(fill)
    trade["entry_filled_at"] = filled_at


def _maybe_ratchet_bracket_sl(trade: dict, peak: float, cfg: dict, broker) -> None:
    """
    When peak gain >= profit_lock_trigger_pct, trail the bracket SL up to
    peak * (1 - profit_lock_trail_pct) on every cycle.

    Gates (cheapest first — network call deferred until gate 3 passes):
    1. Config guard: skip when the file is unavailable (cfg is {}, _exit_config says so) or a value is 0.
    2. Territory: skip if peak gain < trigger_pct.
    3. Leg fetch: find the open STOP leg on the bracket; warn and skip if absent.
    4. Direction: skip if the computed new_sl would not move the stop upward.
       This is the idempotency gate — no broker call when SL is already current.
    5. Execute: PATCH the leg via replace_stop_leg; set profit_lock_activated on
       first confirmed success (used for audit/display only, not as a gate).
    Every confirmed move appends a row to stop_ratchet_log (append-only, ruling 2026-10-21).
    """
    # Gate 1 — config guard. {} only when the file is unavailable (R090 a); a file that lacks either key is unavailable
    # too (R150 b, 2026-11-28), so a present cfg always holds both and a missing one is a KeyError, never "off".
    if not cfg:
        return
    trigger_pct = cfg["profit_lock_trigger_pct"]
    lock_trail  = cfg["profit_lock_trail_pct"]
    if not trigger_pct or not lock_trail:
        return

    # Gate 2 — territory check (no network call before this passes)
    anchor = _exit_anchor(trade)
    if (peak - anchor) / anchor < trigger_pct:
        return

    # Gate 4 — fetch bracket legs, find the open STOP leg
    ticker    = trade["ticker"]
    trade_id  = trade["id"]
    parent_id = trade["alpaca_order_id"]
    try:
        order = broker.get_order_by_id(parent_id)
    except Exception as e:
        logger.warning(
            f"Profit-lock ratchet [{ticker}] trade_id={trade_id} parent={parent_id}: "
            f"could not fetch bracket order — {e}"
        )
        return

    # Same defect family as commit 49dfe30: exact-match against a hand-typed
    # tuple containing "cancelled" (never a real Alpaca status) instead of
    # membership against the real vocabulary. Reuses the module-level set so
    # there's exactly one place that enumerates "terminal" going forward.
    sl_leg = next(
        (
            leg for leg in (order.get("legs") or [])
            if "stop" in (leg.get("order_type") or "").lower()
            and leg.get("status") not in _TERMINAL_ORDER_STATUSES
        ),
        None,
    )
    if sl_leg is None:
        # A filled sell leg on the same bracket explains the missing stop:
        # the stop itself filled (COP 2026-09-16, TSL) or the TP filled and
        # the OCO cancelled it (QCOM 2026-09-25). Either way the exit is
        # real and booking is pending — not a warning. Anything else (no
        # filled leg at all) is still an unexplained disappearance.
        filled = _find_filled_sell_leg(order)
        if filled is not None:
            logger.info(
                f"Profit-lock ratchet [{ticker}] trade_id={trade_id}: no open STOP leg — "
                f"{_leg_reason(filled, anchor)} leg filled at "
                f"${filled['filled_avg_price']:.2f}; exit booking pending"
            )
            return
        logger.warning(
            f"Profit-lock ratchet [{ticker}] trade_id={trade_id} parent={parent_id}: "
            f"no open STOP leg found and no filled sell leg explains it"
        )
        return

    # Gate 4 (direction) — ratchet only moves stop upward; no broker call if already current
    current_sl = sl_leg.get("stop_price") or 0.0
    new_sl     = round(peak * (1 - lock_trail), 2)
    if new_sl <= current_sl:
        return

    # Gate 5 — execute; set profit_lock_activated on first move (audit/display only)
    leg_id = sl_leg["id"]
    qty    = int(trade["qty"])
    try:
        new_leg_id = broker.replace_stop_leg(leg_id, new_sl, qty, ticker)
    except OrderTerminalError as e:
        # Leg filled or cancelled between our fetch and the PATCH — exit check
        # will record the close on this cycle; nothing to ratchet.
        logger.debug(
            f"Profit-lock ratchet [{ticker}] trade_id={trade_id}: "
            f"leg already terminal — exit check will reconcile ({e})"
        )
        return
    except Exception as e:
        logger.error(
            f"Profit-lock ratchet [{ticker}] trade_id={trade_id} parent={parent_id}: "
            f"replace_stop_leg failed — {e}; will retry next cycle"
        )
        return

    set_live_trade_profit_lock_activated(trade_id)
    try:   # the record must never block the ratchet; a missed row is caught by CHECK 93
        append_stop_ratchet(trade_id, ticker, current_sl or None, new_sl, peak, leg_id,
                            str(new_leg_id) if new_leg_id else None)
    except Exception as e:
        logger.error(f"Profit-lock ratchet [{ticker}] trade_id={trade_id}: stop_ratchet_log insert failed — {e}")
    logger.info(
        f"Profit-lock ratchet [{ticker}] trade_id={trade_id}: "
        f"SL moved ${current_sl:.2f} → ${new_sl:.2f} "
        f"(peak={peak:.2f} trigger={trigger_pct:.1%} trail={lock_trail:.1%})"
    )


def _log_vol_slope(trade: dict) -> None:
    """
    For positions held 3+ trading days, log trailing vol_score slope and hold_days.
    Prospective data collection only — no gate logic. Co-located here so the signal
    and any future action point are in the same function.
    Log both slope and hold_days so duration-correlation can be tested retrospectively.
    """
    hold_days = _trading_days_since(trade["timestamp"])
    if hold_days < 3:
        return
    ticker = trade["ticker"]
    from contextlib import closing

    from backend.db import get_db
    try:
        with closing(get_db()) as conn:   # sqlite3's own context manager never closes (CHECK 45)
            cur = conn.cursor()
            cur.execute("""
                SELECT DATE(timestamp), AVG(volume_score)
                FROM signals
                WHERE ticker = ? AND timestamp >= ?
                GROUP BY DATE(timestamp)
                ORDER BY DATE(timestamp)
            """, (ticker, trade["timestamp"]))
            path = [(d, v) for d, v in cur.fetchall() if v is not None]
    except Exception as e:
        logger.debug(f"Vol slope [{ticker}]: db fetch failed — {e}")
        return
    if len(path) < 3:
        return
    vols = [v for _, v in path]
    slope = (vols[-1] - vols[0]) / (len(vols) - 1)
    logger.info(
        f"Vol slope [{ticker}] trade_id={trade['id']}: "
        f"hold_days={hold_days} slope={slope:+.4f}/day "
        f"vol_path={[round(v, 3) for v in vols]}"
    )


_protection_checked_on: str | None = None
_fill_pending: dict[str, str] = {}   # ticker → session day of its last "fill pending" sighting


def _position_not_found(e: Exception) -> bool:
    return "position not found" in str(e).lower() or "40410000" in str(e)


def _tell_if_without_stop(ticker: str, refused: Exception, broker) -> None:
    """After a close that raised: does a stop still rest at the broker? close_position cancels the legs before it sells, so a refusal can leave
    the position with nothing that sells it until the next cycle (VTR 2026-12-11, TMO 2026-12-15). Asked of the broker and not inferred: a
    leg on its way out is no stop, and a read that fails is told as such. Told once per ticker and session, logged every time. Never raises."""
    if _position_not_found(refused):
        return                      # nothing is held, so nothing needs a stop
    from zoneinfo import ZoneInfo
    try:
        orders = broker.get_open_orders(ticker)
        if any(o["side"] == "sell" and "stop" in (o["type"] or "") and o["status"] not in _TERMINAL_ORDER_STATUSES | {OrderStatus.PENDING_CANCEL.value}
               for o in orders):
            return
        told = "no stop order rests at the broker"
    except Exception as e:
        told = f"whether a stop order rests at the broker could not be read ({type(e).__name__}: {e})"
    logger.error(f"Live position without its stop [{ticker}]: {told}; the close was refused: {refused}")
    try:
        if set_alert_latch(f"without_stop:{ticker}:{datetime.now(ZoneInfo('America/New_York')).date().isoformat()}"):
            from backend.alerts import alert_position_without_stop
            alert_position_without_stop(ticker, told, str(refused))
    except Exception as e:
        logger.error(f"Live position without its stop [{ticker}]: alert not sent — {type(e).__name__}: {e}")


def _protection_first_cycle(positions: list[dict], open_trades: list[dict], broker) -> None:
    """CHECK 92's evaluator in the first exit cycle of each session (2026-10-18), so a
    split effective at the open is caught then rather than at the nightly audit.
    Read-only: logs and alerts, never touches an order. Marked done for the day only
    after a full evaluation; a failure is logged as an error and retried next cycle.
    A "price through the stop, fill pending" WARNING (2026-11-07) keeps the check open: it is re-read next cycle,
    and the same ticker still pending then is escalated to CRITICAL (a crossed stop that did not fill). Since
    2026-12-11 (WELL 12-07) the same holds for a triggered take-profit whose stop the bracket cancelled."""
    global _protection_checked_on
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    from backend.scheduler import is_market_open
    today = _dt.now(ZoneInfo("America/New_York")).date().isoformat()
    if _protection_checked_on == today or not is_market_open():
        return
    try:
        from backend.db import stop_ratchet_summary
        from backend.protection_health import evaluate
        found = evaluate(positions, open_trades, broker.get_order_by_id,
                         ratchet_levels=stop_ratchet_summary()[1], market_open=True)
    except Exception as e:
        logger.error(f"Protection health: did not evaluate — {type(e).__name__}: {e}")
        return
    pending_now = {f["ticker"] for f in found if f.get("kind") == "fill_pending"}
    for f in found:
        if f.get("kind") == "fill_pending" and _fill_pending.get(f["ticker"]) == today:
            f["severity"] = "CRITICAL"
            what = "triggered take-profit" if f.get("leg") == "take-profit" else "crossed stop"
            f["what"] = f"{what} still unfilled at the next cycle — " + f["what"].split(": ", 1)[1]
    for t in list(_fill_pending):
        if t not in pending_now:
            del _fill_pending[t]
    for t in pending_now:
        _fill_pending[t] = today
    for f in found:
        logger.error(f"Protection health [{f['ticker']}] {f['severity']}: {f['what']}")
    critical = [f for f in found if f["severity"] == "CRITICAL"]
    if critical:
        try:
            from backend.alerts import _dispatch
            _dispatch("Live position unprotected",
                      "\n".join(f"{f['ticker']}: {f['what']}" for f in critical))
        except Exception as e:
            logger.error(f"Protection health: alert not sent — {e}")
    if not any(f["what"].startswith("did not evaluate") for f in found) and not pending_now:
        _protection_checked_on = today
    logger.info(f"Protection health: {len(open_trades)} open trades, {len(found)} findings")


def _check_untracked_positions(alpaca_positions: set[str], open_trades: list[dict]) -> None:
    """
    Mirror of the reconciliation fallback: a ticker held at the broker with no
    matching internal OPEN row. Covers a wiped position quietly reappearing
    (the live theory for the 2026-08-06 HON incident), a manual dashboard
    trade, or partial-fill drift. One alert per ticker while the mismatch
    persists — re-alerts if it clears and recurs.

    Dedup is a DB-backed latch (backend.db.set_alert_latch), not a module-level
    set: 2026-08-07 confirmed a plain in-memory set gets cleared by any process
    restart (a deploy, uvicorn --reload), which re-sent an already-latched
    alert on every restart during a live incident rather than staying silent.
    """
    from backend.alerts import alert_position_untracked
    from backend.db import clear_alert_latches_except, set_alert_latch
    open_tickers = {t["ticker"] for t in open_trades}
    untracked = alpaca_positions - open_tickers
    for ticker in untracked:
        if set_alert_latch(f"untracked:{ticker}"):
            logger.error(f"Live exit check [{ticker}]: held at broker with no matching OPEN row")
            alert_position_untracked(ticker)
    # Clear the latch for tickers no longer mismatched, so a future recurrence re-alerts.
    clear_alert_latches_except("untracked:", {f"untracked:{t}" for t in untracked})


def _exit_config() -> dict:
    """live_config.json for the exit pass, or {} when the file is missing, unreadable (R090 a, 2026-11-21) or gives no
    value for a runtime key (R150 b, 2026-11-28): exits
    keep running on the broker legs and stored per-trade levels; the time stop and the profit-lock ratchet, whose
    parameters live only in the file, are off and said so. No default stands in for the file."""
    from backend.live_config import LiveConfigUnavailable, get_live_config
    try:
        return get_live_config()
    except LiveConfigUnavailable as e:
        logger.error(f"Live exit check: {e} — time stop and profit-lock ratchet off this cycle; "
                     f"broker legs and stored levels keep protecting")
        return {}


UNFILLED_BOUND_MINUTES = 10   # Niclas 2026-11-27 (riktning): against fills' p95 61 s, max 104 s since 07-07 (measured)


def _reread_broker_unknown(broker) -> None:
    """Re-read each broker_unknown entry by its client order id (E1 remainder, 2026-11-28; vault
    raw/notes/2026-11/2026-11-28-apex-e1-remainder-reread-and-unfilled-bound-scope.md; R102 d, R152 b). The id is rebuilt
    from the gate row's cycle_started_at and ticker exactly as _submit_entry built it. 404 → "not placed" (the cooling
    ends); a terminal status Alpaca did not take → "not placed: <status>"; the read raises → "failed <n>", the second
    failure overall (the submit's readback was the first), one WARNING per row, the ticker stays cooled and the next
    pass reads it again; standing (pending or filled) → "found <id> <status>", one WARNING per row naming the procedure,
    and the live gate halts until resolve_broker_unknown. Runs in the exit pass, which runs even while the gate halts."""
    from backend.db import get_broker_unknown_rows, set_alert_latch, set_broker_reread
    for row in get_broker_unknown_rows("to_reread"):
        ticker, cycle = row["ticker"], row["cycle_started_at"] or ""
        stamp = cycle[:19].replace("-", "").replace(":", "")
        cid = broker.client_order_id("live", ticker, stamp, "buy")
        prior = row["broker_reread"] or ""
        try:
            found = broker.get_order_by_client_id(cid)
        except Exception as e:
            n = int(prior.split()[1].rstrip(":")) + 1 if prior.startswith("failed") else 1   # "failed <n>: …"
            set_broker_reread(row["id"], f"failed {n}: {e}")
            logger.error(f"Live exit check [{ticker}]: broker_unknown re-read of {cid} failed again ({e}) — still cooled")
            if set_alert_latch(f"broker_unknown_reread:{row['id']}"):
                from backend import alerts
                alerts.alert_broker_unknown_reread(ticker, row["id"], cycle, "failed", str(e)[:200])
            continue
        if not found:
            set_broker_reread(row["id"], "not placed")
            logger.info(f"Live exit check [{ticker}]: broker_unknown re-read — no order under {cid}: not placed")
            continue
        status = found.get("status") or ""
        if status in broker.ENTRY_NOT_RECEIVED:
            set_broker_reread(row["id"], f"not placed: {status}")
            logger.info(f"Live exit check [{ticker}]: broker_unknown re-read — {found['id']} {status}: nothing stands")
            continue
        detail = f"{found['id']} {status}" + (f" filled_qty {found['filled_qty']}" if found.get("filled_qty") else "")
        set_broker_reread(row["id"], f"found {detail}")
        logger.error(f"Live exit check [{ticker}]: broker_unknown re-read found {detail} standing with no row — "
                     f"the live gate halts until resolve_broker_unknown({row['id']}, ...)")
        if set_alert_latch(f"broker_unknown_reread:{row['id']}"):
            from backend import alerts
            alerts.alert_broker_unknown_reread(ticker, row["id"], cycle, "found", detail)


def _entry_unfilled_past_bound(trade: dict, status: str, order_id: str, now: datetime | None = None) -> bool:
    """True when a booked entry's buy order is still unfilled UNFILLED_BOUND_MINUTES after the later of its submit and
    today's session open (a pre-open submit cannot fill before the open); mails once per trade (DB latch). False outside
    a session, where pending is expected (E1 remainder, 2026-11-28)."""
    from backend.db import set_alert_latch
    from backend.gate.freshness import session_for
    now = now or datetime.now(timezone.utc)
    session = session_for(now)
    if session is None:
        return False
    submitted = datetime.fromisoformat(trade["timestamp"])
    if submitted.tzinfo is None:
        submitted = submitted.replace(tzinfo=timezone.utc)
    start = max(submitted, session[1])
    minutes = (now - start).total_seconds() / 60
    if minutes <= UNFILLED_BOUND_MINUTES:
        return False
    logger.warning(f"Live exit check [{trade['ticker']}]: entry {order_id} still {status} {minutes:.0f} min after it "
                   f"could fill (bound {UNFILLED_BOUND_MINUTES} min)")
    if set_alert_latch(f"entry_unfilled:{trade['id']}"):
        from backend import alerts
        alerts.alert_entry_unfilled(trade["ticker"], trade["id"], status, minutes, order_id)
    return True


def _clear_unfilled_latches(keep: set[str]) -> None:
    """Release the entry_unfilled latches of trades no longer pending past the bound (filled, closed or reconciled), so
    a later recurrence mails again."""
    from backend.db import clear_alert_latches_except
    try:
        clear_alert_latches_except("entry_unfilled:", keep)
    except Exception as e:
        logger.warning(f"Live exit check: could not release entry_unfilled latches — {e}")


def check_live_exits() -> list[dict]:
    """
    For each open live trade:
    1. Check Alpaca for filled TP/SL bracket legs.
    2. Updates peak_price in DB each run; profit-lock ratchet moves bracket SL upward.
    3. If held longer than max_hold_days, cancel the bracket and close at market.
    4. If position no longer exists in Alpaca, find the most recent filled sell
       order for that ticker and record the exit (covers manual closes and TP/SL
       fills on positions whose bracket legs are no longer visible).
    Returns list of closed trade dicts.
    """
    if not LIVE_ENABLED:
        return []

    open_trades = get_open_live_trades()

    from backend.brokers import alpaca as broker
    cfg           = _exit_config()
    max_hold_days = cfg["max_hold_days"] if cfg else None   # None only when the file is unavailable (R090 a, R150 b)

    # Snapshot of tickers currently held in Alpaca — used for the reconciliation
    # fallback below AND the untracked-position check (the mirror direction:
    # broker holds a ticker with no matching internal OPEN row — a position
    # restored after a wipe, a manual dashboard trade, partial-fill drift).
    # Computed even when open_trades is empty, so a restored/untracked position
    # is still caught on a cycle where nothing else needs polling.
    try:
        position_rows    = broker.get_positions()
        alpaca_positions = {p["ticker"] for p in position_rows}
    except Exception as e:
        logger.warning(f"Live exit check: could not fetch Alpaca positions — skipping reconciliation: {e}")
        position_rows, alpaca_positions = None, None

    if alpaca_positions is not None:
        try:
            _check_untracked_positions(alpaca_positions, open_trades)
        except Exception as e:
            logger.warning(f"Live exit check: untracked-position check failed — {e}")
        _protection_first_cycle(position_rows, open_trades, broker)

    try:
        _reread_broker_unknown(broker)
    except Exception as e:                           # the re-read must never stop the exit pass
        logger.error(f"Live exit check: broker_unknown re-read failed — {e}")

    if not open_trades:
        _clear_unfilled_latches(set())
        return []

    closed = []
    unfilled_keys: set[str] = set()

    for trade in open_trades:
        ticker      = trade["ticker"]
        order_id    = trade["alpaca_order_id"]
        entry_price = trade["entry_price"]

        try:
            order = broker.get_order_by_id(order_id)
        except Exception as e:
            logger.warning(f"Live exit check [{ticker}]: could not fetch order {order_id} — {e}")
            order = None

        _capture_entry_fill(trade, order)
        entry_price = trade["entry_price"]

        # ── Peak price tracking ─────────────────────────────────────────────
        current = _current_price(ticker)
        if current is not None:
            peak = trade.get("peak_price") or entry_price
            if current > peak:
                peak = current
                update_live_trade_peak_price(trade["id"], peak)
        else:
            peak = trade.get("peak_price") or entry_price

        filled_leg = _find_filled_sell_leg(order) if order else None

        # ── Profit-lock ratchet ─────────────────────────────────────────────
        # Skipped once a leg has filled — the position is exiting and there
        # is no stop left to move (2026-09-25: the ratchet used to run first
        # and warn "no open STOP leg" on every bracket exit).
        if not filled_leg:
            _maybe_ratchet_bracket_sl(trade, peak, cfg, broker)

        # ── Vol slope observation (prospective data collection) ──────────────
        _log_vol_slope(trade)

        exit_confidence = None   # set only by a time-stop close booked at the quote (_book_close)

        # ── Check TP/SL bracket legs ────────────────────────────────────────
        if filled_leg:
            exit_price  = filled_leg["filled_avg_price"]
            pnl         = round((exit_price - entry_price) * trade["qty"], 2)
            exit_reason = _leg_reason(filled_leg, _exit_anchor(trade))
            outcome     = "WIN" if pnl >= 0 else "LOSS"
            exited_at   = filled_leg["filled_at"] or datetime.now(timezone.utc).isoformat()

        # ── Time-stop ───────────────────────────────────────────────────────
        elif max_hold_days is not None and _trading_days_since(trade["timestamp"]) >= max_hold_days:
            logger.info(f"Live time-stop [{ticker}]: {max_hold_days} trading days elapsed — closing")
            try:
                result = broker.close_position(ticker)
                exit_price, exited_at, exit_confidence = _book_close(broker, ticker, result, current or entry_price)
            except Exception as e:
                if _position_not_found(e):
                    # alpaca_positions is a snapshot taken at the top of this
                    # cycle, before this trade's close_position() call. Two
                    # broker reads disagreeing about one symbol is named
                    # explicitly (2026-08-23) because it's stronger evidence of
                    # a genuine fault than either read alone.
                    #
                    # 2026-10-01 (item 6): the snapshot alone no longer counts
                    # as the second read. A bracket leg can fill between the
                    # snapshot and close_position() — the race no lock closes —
                    # and the snapshot then turned a clean exit into a
                    # CONTRADICTION freeze. A fresh get_positions() decides:
                    #   still held                        → CONTRADICTION (09-01 rule, unchanged)
                    #   gone + a fill covering the whole  → book
                    #   gone + no fill / a partial fill   → UNRECONCILED
                    # A fresh read that fails leaves the snapshot standing.
                    snapshot_held = alpaca_positions is not None and ticker in alpaca_positions
                    contradiction, held_by = False, ""
                    if snapshot_held:
                        try:
                            contradiction = ticker in {p["ticker"] for p in broker.get_positions()}
                            held_by = "this cycle's positions snapshot and a fresh re-read after close_position()"
                        except Exception as _pe:
                            logger.warning(f"Live time-stop [{ticker}]: fresh positions re-read failed "
                                           f"({_pe}) — the cycle snapshot stands")
                            contradiction = True
                            held_by = "this cycle's positions snapshot (fresh re-read failed)"
                    if contradiction:
                        logger.error(f"Live time-stop [{ticker}]: CONTRADICTION — {held_by} show "
                                      f"{ticker} held, but close_position() just reported it not found")
                    elif snapshot_held:
                        logger.warning(f"Live time-stop [{ticker}]: snapshot showed it held, fresh re-read "
                                       f"shows it gone — exited between the two reads; corroborating")
                    else:
                        logger.warning(f"Live time-stop [{ticker}]: position not found on broker — reconciling")
                    fill = find_exit_fill(ticker, broker, trade["timestamp"], anchor=_exit_anchor(trade))
                    exit_price, exit_reason, exited_at, evidence = \
                        fill["price"], fill["reason"], fill["exited_at"], fill["evidence"]
                    if snapshot_held and not contradiction and exit_price is not None \
                            and float(fill["qty"] or 0) + 1e-6 < float(trade["qty"]):
                        evidence = (f"PARTIAL — position gone between the cycle snapshot and close_position(), "
                                    f"but the fill found covers {fill['qty'] or 0:g} of {trade['qty']:g} "
                                    f"(candidate ${exit_price:.2f} at {exited_at}, NOT booked)")
                        exit_price = None

                    # A contradiction is never resolved by a third feed
                    # silently (2026-08-23) — even a corroborating fill from
                    # activities would book an exit while the position may
                    # still sit in the broker's own current-positions view,
                    # running the HON shape in the opposite direction (APEX
                    # goes flat in the DB while the broker still reports the
                    # row held). Two broker feeds directly disagreeing about
                    # whether a position exists is a human question, not
                    # something _find_exit_from_orders' evidence — however
                    # strong — gets to settle on its own.
                    if contradiction:
                        note = (
                            f"CONTRADICTION: {held_by} showed {ticker} held, "
                            f"but close_position() reported it not found at "
                            f"{datetime.now(timezone.utc).isoformat()}. "
                            f"_find_exit_from_orders evidence={evidence}"
                            + (f", candidate exit=${exit_price:.2f} at {exited_at} "
                               f"(NOT booked — contradiction overrides corroboration)"
                               if exit_price is not None else ", no candidate fill either")
                            + f". entry ${trade['entry_price']:.2f} x {trade['qty']:g} on order {order_id}. "
                            "Two broker reads disagree about whether this position exists — resolve manually."
                        )
                        logger.error(f"Live time-stop [{ticker}]: UNRECONCILED (contradiction) — {note}")
                        clear_alert_latch(f"exit_in_progress:{trade['id']}")
                        if not mark_live_trade_unreconciled(trade["id"], note):
                            continue    # booked or frozen by another path first; no alert
                        try:
                            from backend.alerts import alert_position_unreconciled
                            alert_position_unreconciled(ticker, trade["entry_price"], trade["qty"], note)
                        except Exception as _ae:
                            logger.warning(f"Live time-stop [{ticker}]: alert failed — {_ae}")
                        continue

                    if evidence == "exit_in_progress":
                        # Positive evidence the exit is actually happening,
                        # not evidence of nothing — freezing the whole
                        # account over an order doing exactly what it should
                        # is the freeze-isn't-free cost paid for no reason.
                        # Bounded retry: leave the trade OPEN, no alert, the
                        # completing fill row should show up next cycle —
                        # bounded by EXIT_IN_PROGRESS_MAX_AGE_HOURS (2026-09-10,
                        # design review), not open-ended; a genuinely stuck
                        # partial fill still has to surface eventually.
                        if not _exit_in_progress_escalate(trade["id"]):
                            logger.info(f"Live time-stop [{ticker}]: sell order still filling per "
                                        f"account-activities — retrying next cycle, not freezing")
                            continue
                        logger.warning(f"Live time-stop [{ticker}]: exit_in_progress exceeded "
                                        f"{EXIT_IN_PROGRESS_MAX_AGE_HOURS:.0f}h cap — escalating to freeze")
                        evidence = "exit_in_progress_stale"
                        clear_alert_latch(f"exit_in_progress:{trade['id']}")
                    else:
                        clear_alert_latch(f"exit_in_progress:{trade['id']}")

                    if exit_price is None:
                        # 2026-08-23: this used to warn and continue, retrying
                        # silently next cycle — the weaker response of the two
                        # call sites despite having the stronger evidence (APEX
                        # itself just attempted a destructive close against a
                        # position of uncertain state). Site 2's freeze/alert
                        # is symmetric with this outcome.
                        note = (
                            f"time-stop close_position() reported {ticker} not found at "
                            f"{datetime.now(timezone.utc).isoformat()}; {_evidence_clause(evidence)} "
                            f"(entry ${trade['entry_price']:.2f} x {trade['qty']:g} on order {order_id})"
                        )
                        logger.error(f"Live time-stop [{ticker}]: UNRECONCILED — {note}")
                        if not mark_live_trade_unreconciled(trade["id"], note):
                            continue    # booked or frozen by another path first; no alert
                        try:
                            from backend.alerts import alert_position_unreconciled
                            alert_position_unreconciled(ticker, trade["entry_price"], trade["qty"], note)
                        except Exception as _ae:
                            logger.warning(f"Live time-stop [{ticker}]: alert failed — {_ae}")
                        continue
                    clear_alert_latch(f"exit_in_progress:{trade['id']}")
                    pnl     = round((exit_price - entry_price) * trade["qty"], 2)
                    outcome = "WIN" if pnl >= 0 else "LOSS"
                    logger.info(f"Live exit reconciliation [{ticker}]: time-stop found position gone externally, exit=${exit_price:.2f}")
                    if not close_live_trade(
                        trade_id    = trade["id"],
                        exit_price  = exit_price,
                        pnl         = pnl,
                        outcome     = outcome,
                        exit_reason = exit_reason,
                        exited_at   = exited_at,
                    ):
                        continue
                    logger.info(
                        f"Live exit [{ticker}]: {exit_reason} "
                        f"entry=${trade['entry_price']:.2f} exit=${exit_price:.2f} "
                        f"pnl={pnl:+.2f} → {outcome}"
                    )
                    closed.append({"ticker": ticker, "outcome": outcome, "exit_reason": exit_reason, "pnl": pnl})
                    continue
                logger.warning(f"Live time-stop [{ticker}]: close_position failed — {e}")
                _tell_if_without_stop(ticker, e, broker)
                continue
            exit_reason = "TIME"
            pnl         = round((exit_price - entry_price) * trade["qty"], 2)
            outcome     = "WIN" if pnl >= 0 else "LOSS"

        # ── Position-reconciliation fallback ─────────────────────────────────
        # Position gone from Alpaca but our DB still says OPEN. Covers:
        #   - Manual closes via Alpaca UI or external tooling
        #   - TP/SL fills on brackets placed with DAY TIF (legs expired; fill
        #     is not visible on the original order but position is gone)
        elif alpaca_positions is not None and ticker not in alpaca_positions:
            # Parent order buy leg not yet filled (e.g. placed on a market holiday,
            # pending next session). Position will appear once the order fills.
            # Membership test against Alpaca's real order-status vocabulary — not
            # a substring check on a hand-typed word. A substring check on
            # "cancelled" (never a real Alpaca status; they use "canceled")
            # against a get_order_by_id() status is what let a canceled parent
            # order be silently misread as "still pending" forever in the
            # 2026-08-06 HON incident's diagnosis. An unrecognized status is
            # logged, not silently sorted into either bucket.
            status = (order.get("status") if order else None) or ""
            if (order is not None
                    and (order.get("filled_qty") or 0) == 0
                    and status in _PENDING_ORDER_STATUSES):
                logger.debug(f"Live exit check [{ticker}]: buy order pending (status={status}) — waiting for fill")
                if _entry_unfilled_past_bound(trade, status, order_id):
                    unfilled_keys.add(f"entry_unfilled:{trade['id']}")
                continue
            if order is not None and status and status not in _TERMINAL_ORDER_STATUSES \
                    and status not in _PENDING_ORDER_STATUSES:
                logger.warning(f"Live exit check [{ticker}]: unrecognized order status {status!r} "
                                f"— treating as terminal (proceeding to reconciliation) rather than "
                                f"silently waiting on it")
            # Corroborate before cancelling anything. get_positions() reporting
            # a ticker absent is a single unverified read — the same class of
            # input that produced the fabricated -$4.04 exit (2026-08-04) and,
            # uncorroborated, would later cancel a live protective order on a
            # genuinely-held position twice (2026-08-04, 2026-08-11 — see
            # cancel_orphan_brackets and the HON incident cluster). A filled
            # sell order in get_orders() is independent, positive evidence the
            # position actually closed; only then is cancelling the remaining
            # bracket leg safe (it prevents a double-exit, not an orphan-risk
            # cancellation on a position we still hold). No fill found means
            # this is a suspected bad read, not a confirmed close — leave the
            # resting order in place (harmless: it can't fill against nothing)
            # and fall through to the freeze/alert below instead of acting.
            exit_price, exit_reason, exited_at, evidence = _find_exit_from_orders(
                ticker, broker, trade["timestamp"], anchor=_exit_anchor(trade))
            if exit_price is not None:
                try:
                    cancelled = broker.cancel_open_orders(ticker)
                    if cancelled:
                        logger.info(f"Live exit reconciliation [{ticker}]: cancelled {cancelled} bracket order(s) "
                                    f"remaining after confirmed exit")
                except Exception as _ce:
                    logger.warning(f"Live exit reconciliation [{ticker}]: could not cancel orders — {_ce}")
            if exit_price is None and evidence == "exit_in_progress":
                # Positive evidence the exit is actually happening, not
                # evidence of nothing — see the time-stop path's identical
                # branch above. Bounded retry, no freeze, no alert — bounded
                # by EXIT_IN_PROGRESS_MAX_AGE_HOURS (2026-09-10, design
                # review), same cap and same persisted-latch mechanism.
                if not _exit_in_progress_escalate(trade["id"]):
                    logger.info(f"Live exit reconciliation [{ticker}]: sell order still filling per "
                                f"account-activities — retrying next cycle, not freezing")
                    continue
                logger.warning(f"Live exit reconciliation [{ticker}]: exit_in_progress exceeded "
                                f"{EXIT_IN_PROGRESS_MAX_AGE_HOURS:.0f}h cap — escalating to freeze")
                evidence = "exit_in_progress_stale"
                clear_alert_latch(f"exit_in_progress:{trade['id']}")
            elif exit_price is not None:
                clear_alert_latch(f"exit_in_progress:{trade['id']}")
            if exit_price is None:
                # Position gone from the broker but no fill, order, or account
                # activity anywhere explains it (order history exhausted, bracket
                # leg not visible, or the position value simply vanished — see
                # 2026-08-06 HON incident: position gone, zero transaction trail
                # on either side of the ledger, real equity loss, not a mis-book).
                # Do NOT fabricate an exit at current market price — that silently
                # mislabels an unexplained loss as a small approximate one. Freeze
                # the trade as UNRECONCILED and alert; a human must resolve it via
                # broker support/dashboard before this trade record is touched again.
                note = (
                    f"position gone from broker at {datetime.now(timezone.utc).isoformat()}; "
                    f"{_evidence_clause(evidence)} (entry ${trade['entry_price']:.2f} "
                    f"x {trade['qty']:g} on order {order_id})"
                )
                logger.error(f"Live exit reconciliation [{ticker}]: UNRECONCILED — {note}")
                clear_alert_latch(f"exit_in_progress:{trade['id']}")
                if not mark_live_trade_unreconciled(trade["id"], note):
                    continue    # booked or frozen by another path first; no alert
                try:
                    from backend.alerts import alert_position_unreconciled
                    alert_position_unreconciled(ticker, trade["entry_price"], trade["qty"], note)
                except Exception as _ae:
                    logger.warning(f"Live exit reconciliation [{ticker}]: alert failed — {_ae}")
                continue
            # Known gap (2026-09-25, deferred): books the whole qty at one
            # order's fill price. A split exit (part TP leg, rest another
            # sell) books wrong P&L. Fix spec, not "same shape as the gate":
            # sum every sell fill since entry, book at the VWAP only when
            # the summed qty equals the position, otherwise flag.
            logger.info(f"Live exit reconciliation [{ticker}]: position closed externally, exit=${exit_price:.2f}")
            pnl     = round((exit_price - trade["entry_price"]) * trade["qty"], 2)
            outcome = "WIN" if pnl >= 0 else "LOSS"

        else:
            continue

        if not close_live_trade(
            trade_id        = trade["id"],
            exit_price      = exit_price,
            pnl             = pnl,
            outcome         = outcome,
            exit_reason     = exit_reason,
            exited_at       = exited_at,
            exit_confidence = exit_confidence,
        ):
            continue    # another exit path booked or froze it first; close_live_trade warned

        logger.info(
            f"Live exit [{ticker}]: {exit_reason} "
            f"entry=${trade['entry_price']:.2f} exit=${exit_price:.2f} "
            f"pnl={pnl:+.2f} → {outcome}"
        )
        closed.append({
            "ticker":      ticker,
            "outcome":     outcome,
            "exit_reason": exit_reason,
            "pnl":         pnl,
        })

    _clear_unfilled_latches(unfilled_keys)
    return closed


def check_live_regime_exits() -> list[dict]:
    """
    Exit open live positions whose sector has dropped out of the leaderboard
    AND the ticker has closed down for TICKER_RECOVERY_DAYS consecutive trading days.

    Mirrors wallet.check_regime_exits() for live trades.
    Cancels the Alpaca bracket order and closes at market before recording the exit.
    Not run while the book has the regime layer off (R225 a's switch; on in live). A file that cannot be read is no
    ruling to stop selling, so the exit runs then as it did before the switch.
    """
    if not LIVE_ENABLED:
        return []

    from datetime import date

    from backend.live_config import LiveConfigUnavailable, get_live_config
    try:
        if not get_live_config()["l1_eligibility_regime_on"]:
            return []
    except LiveConfigUnavailable:
        pass

    from backend.regime.regime_bayes import TICKER_RECOVERY_DAYS
    from backend.scheduler import _get_regime_bayes

    rb = _get_regime_bayes()
    if rb is None:
        return []

    result = rb.last_result()
    if result is None:
        return []

    try:
        result_date = date.fromisoformat(result.date)
        from backend.market_calendar import sessions_since
        if sessions_since(result_date) > 1:   # NYSE sessions since 2026-11-14 (audit finding 7)
            logger.debug(f"Live regime exit check: result is stale ({result.date}) — skipping")
            return []
    except ValueError:
        return []

    leaderboard_sectors: set[str] = {e.sector for e in result.leaderboard}

    open_trades = get_open_live_trades()
    if not open_trades:
        return []

    flagged = [
        t for t in open_trades
        if t["sector"] not in leaderboard_sectors
        and _ticker_consecutive_down_days(t["ticker"], TICKER_RECOVERY_DAYS)
    ]
    if not flagged:
        return []

    from backend.brokers import alpaca as broker
    closed = []

    for trade in flagged:
        ticker = trade["ticker"]
        sector = trade["sector"]

        price_now = _current_price(ticker)
        # The entry fill, if the exit-check cycle has not captured it yet, so this
        # exit's P&L is booked against the fill.
        try:
            _capture_entry_fill(trade, broker.get_order_by_id(trade["alpaca_order_id"]))
        except Exception as e:
            logger.warning(f"Live regime exit [{ticker}]: entry fill not read — {e}")
        try:
            result_close = broker.close_position(ticker)
            exit_price, exited_at, exit_confidence = _book_close(
                broker, ticker, result_close, price_now or trade["entry_price"])
        except Exception as e:
            logger.warning(f"Live regime exit [{ticker}]: close_position failed — {e}")
            _tell_if_without_stop(ticker, e, broker)
            continue

        pnl     = round((exit_price - trade["entry_price"]) * trade["qty"], 2)
        outcome = "WIN" if pnl >= 0 else "LOSS"
        pnl_pct = (exit_price - trade["entry_price"]) / trade["entry_price"]

        if not close_live_trade(
            trade_id    = trade["id"],
            exit_price  = exit_price,
            pnl         = pnl,
            outcome     = outcome,
            exit_reason = "REGIME",
            exited_at   = exited_at,
            exit_confidence = exit_confidence,
        ):
            continue

        logger.info(
            f"Live regime exit [{ticker}] sector={sector} "
            f"off leaderboard + {TICKER_RECOVERY_DAYS}d down | "
            f"entry=${trade['entry_price']:.2f} exit=${exit_price:.2f} pnl={pnl:+.2f} ({pnl_pct:+.1%})"
        )
        closed.append({
            "ticker":           ticker,
            "sector":           sector,
            "outcome":          outcome,
            "exit_reason":      "REGIME",
            "entry_price":      trade["entry_price"],
            "exit_price":       exit_price,
            "notional":         trade["notional"],
            "held_days":        _trading_days_since(trade["timestamp"]),
            "sector_avg_score": get_sector_score(sector),
            "pnl":              pnl,
            "pnl_pct":          pnl_pct,
        })

    if closed:
        from backend.alerts import alert_regime_exits
        alert_regime_exits(closed, mode="LIVE")

    return closed


def cancel_orphan_brackets() -> int:
    """
    Scan all open sell orders in Alpaca and cancel any whose ticker has no
    open position AND has a filled sell order corroborating the position
    genuinely closed. Prevents bracket legs from creating short exposure
    after a position is closed externally (margin call, manual close, etc.).

    Position-absence-from-get_positions() alone is not treated as sufficient
    evidence — it's a single unverified read, the same input class that
    (uncorroborated) cancelled a live protective order on a still-held HON
    position twice (2026-08-04, 2026-08-11 — see the HON incident cluster).
    A resting sell order left in place on a genuinely-closed position is
    harmless (nothing to fill against); cancelling the stop on a position
    still actually held is real exposure. The asymmetry means the corrobo-
    ration check only needs to gate the cancel, not the leave-alone.

    Recency (2026-11-07, codebase audit 2026-11-02 finding 1): the corroboration was any filled sell on the ticker
    in the last 200 orders, so for any ticker traded before, an old trade's fill "proved" the close of the current
    position and one bad positions read cancelled its TP and SL again (reproduced 11-02: a CVX sell of 10-14
    cleared a 10-28 bracket). Now (a) a ticker with an OPEN live_trades row is left to check_live_exits, which
    has the entry time and find_exit_fill's invariants; (b) for any other ticker the filled sell must postdate
    the ticker's latest filled buy and the resting order's own submission. With no reference time the order is
    left in place, the harmless side of the asymmetry above.

    Returns number of orders cancelled.
    """
    if not LIVE_ENABLED:
        return 0
    from backend.brokers import alpaca as broker
    try:
        positions  = {p["ticker"] for p in broker.get_positions()}
        all_orders = broker.get_orders(limit=200, nested=True)
    except Exception as e:
        logger.warning(f"cancel_orphan_brackets: could not fetch broker state — {e}")
        return 0

    try:
        in_ledger = {t["ticker"] for t in get_open_live_trades()}
    except Exception as e:
        logger.warning(f"cancel_orphan_brackets: could not read open live trades — {e}; not cancelling")
        return 0

    # Flatten to include bracket legs; a leg carries its parent's submission time (legs have none of their own)
    flat: list[dict] = []
    for o in all_orders:
        flat.append(o)
        for leg in (o.get("legs") or []):
            flat.append({**leg, "ticker": o["ticker"], "submitted_at": o.get("submitted_at")})

    def _ts(v):
        try:
            return datetime.fromisoformat(v) if v else None
        except (TypeError, ValueError):
            return None

    last_buy: dict[str, datetime] = {}
    sell_fills: dict[str, list[datetime]] = {}
    for o in flat:
        at = _ts(o.get("filled_at"))
        if at is None or not (o.get("filled_price") or o.get("filled_avg_price")):
            continue
        side = (o.get("side") or "").lower()
        if "buy" in side:
            last_buy[o["ticker"]] = max(at, last_buy.get(o["ticker"], at))
        elif "sell" in side:
            sell_fills.setdefault(o["ticker"], []).append(at)

    cancelled = 0
    seen: set[str] = set()
    for o in flat:
        ticker = o.get("ticker")
        status = (o.get("status") or "").lower()
        side   = (o.get("side") or "").lower()
        if (ticker
                and ticker not in positions
                and "sell" in side
                and status in {"new", "held", "accepted", "pending_new", "partially_filled"}
                and ticker not in seen):
            seen.add(ticker)
            if ticker in in_ledger:
                logger.warning(f"cancel_orphan_brackets [{ticker}]: absent from positions but OPEN in live_trades — "
                               f"check_live_exits owns it (entry-dated fill search); not cancelling")
                continue
            refs = [t for t in (last_buy.get(ticker), _ts(o.get("submitted_at"))) if t is not None]
            ref = max(refs) if refs else None
            if ref is None or not any(f > ref for f in sell_fills.get(ticker, [])):
                logger.warning(f"cancel_orphan_brackets [{ticker}]: absent from positions but no filled sell after "
                               f"the current entry ({ref.isoformat() if ref else 'entry time unknown'}) corroborates "
                               f"a genuine close — suspected bad broker read, leaving resting order in place")
                continue
            try:
                n = broker.cancel_open_orders(ticker)
                if n:
                    logger.warning(f"cancel_orphan_brackets [{ticker}]: cancelled {n} orphaned sell order(s) "
                                    f"(no open position, confirmed closed via filled sell)")
                    cancelled += n
            except Exception as e:
                logger.warning(f"cancel_orphan_brackets [{ticker}]: cancel failed — {e}")

    return cancelled


def _exit_in_progress_escalate(trade_id: int) -> bool:
    """
    Returns True once "exit_in_progress" has been standing on this trade for
    longer than EXIT_IN_PROGRESS_MAX_AGE_HOURS — the caller should stop
    retrying and fall through to the freeze path. False means keep retrying.

    Persisted via alert_latches' (key, set_at) shape rather than an
    in-memory counter — 2026-09-10, design review. A per-process retry
    count resets to zero on restart, which is exactly the 2026-08-07
    alert-latch-flood failure mode (an in-memory set couldn't tell a real
    recurrence from a redeploy) applied to this cap instead of an alert.
    A stuck partial fill that happens to coincide with a restart must not
    get its clock reset back to zero by that restart.

    First call for a given trade_id latches "now" as first-seen and
    returns False (age 0h); every call after that reads the persisted
    first-seen time back. Caller is responsible for clearing the latch via
    clear_alert_latch() once the trade leaves this state (found, or this
    function itself returns True and the trade freezes) — see both
    check_live_exits() call sites.
    """
    key = f"exit_in_progress:{trade_id}"
    set_alert_latch(key)  # no-op if already latched; records first-seen once
    age_hours = get_alert_latch_age_hours(key)
    return age_hours is not None and age_hours >= EXIT_IN_PROGRESS_MAX_AGE_HOURS


def _evidence_clause(evidence: str) -> str:
    """
    Human-readable clause for an UNRECONCILED note's evidence field —
    2026-08-23. "Confirmed absent" and "couldn't check" both freeze the
    trade but are not the same fact, and whoever triages this cold (the
    time-stop path has never fired in production as of this writing —
    max_hold_days=25 against a 33-trading-day-old account — so its first
    real firing may be weeks out, long after this session is forgotten)
    needs the distinction spelled out in the note itself, not re-derived
    from the code.
    """
    return {
        "both_feeds_empty":       "CONFIRMED ABSENT — both the orders feed and the account-activities "
                                   "feed were read successfully and neither shows a corroborating fill",
        "orders_unavailable":     "UNVERIFIED — the orders feed itself could not be read; "
                                   "account-activities was never reached to check either",
        "activities_unavailable": "PARTIALLY VERIFIED — the orders feed was empty but account-activities "
                                   "could not be read to corroborate that; treat as unconfirmed, not absent",
        "exit_in_progress":       "EXIT IN PROGRESS, not absent — a sell order for this ticker is actively "
                                   "filling per account-activities (leaves_qty > 0); this should not have "
                                   "reached a freeze path at all — see the calling code",
        "exit_in_progress_stale": f"STUCK — a sell order for this ticker was actively filling per "
                                   f"account-activities but never completed within "
                                   f"{EXIT_IN_PROGRESS_MAX_AGE_HOURS:.0f}h of first being seen; escalated "
                                   f"from bounded retry to freeze (2026-09-10 cap) — check whether the "
                                   f"order is genuinely stuck or activities stopped reflecting it",
    }.get(evidence, evidence)


def _find_filled_sell_leg(order: dict) -> dict | None:
    """
    Return the first fully filled sell leg from a bracket order, or None.

    Exact equality against OrderStatus.FILLED.value (2026-09-25). The old
    substring test ("filled" in status) also matched "partially_filled", so
    a partial TP/SL fill booked the whole position CLOSED at the partial's
    price while the remaining shares were still held at the broker — the
    ledger-behind-broker divergence in the opposite direction, which the
    gate's fill lookup doesn't cover. get_order_by_id() already normalises
    statuses via _enum_value, so the dict form is the plain value "filled"
    (confirmed against QCOM's real bracket f70e1dc0 on 2026-09-25 — the raw
    SDK str() form is "OrderStatus.FILLED", which an equality against the
    plain value would never match).
    """
    for leg in order.get("legs") or []:
        if "sell" in (leg.get("side") or "") and leg.get("status") == OrderStatus.FILLED.value:
            if leg.get("filled_avg_price"):
                return leg
    return None


def _find_exit_from_orders(ticker: str, broker, entry_timestamp: str,
                           anchor: float | None = None) -> tuple[float | None, str, str, str]:
    """(exit_price, exit_reason, exited_at, evidence) — see find_exit_fill."""
    f = find_exit_fill(ticker, broker, entry_timestamp, anchor=anchor)
    return f["price"], f["reason"], f["exited_at"], f["evidence"]


def find_exit_fill(ticker: str, broker, entry_timestamp: str, allow_partial: bool = False,
                   anchor: float | None = None) -> dict:
    """
    Search recent Alpaca orders, then /account/activities, for the most
    recent filled sell for ticker. Returns a dict with keys price, qty,
    reason, exited_at, evidence. qty is the filled quantity of the matched
    fill (None when the feed doesn't report it) — the live gate compares it
    against the trade's qty so a partial fill can't explain a whole
    position (2026-09-25). Read-only apart from logging; shared by the exit
    tracker (via _find_exit_from_orders) and the live gate's day-P&L check.

    allow_partial (2026-10-31): the orders feed skips an order still filling,
    since booking it would record one slice's price (TER 2026-09-23). The
    day-P&L check passes True: it counts a partial's filled quantity and flags
    the remainder, so for it a partial is evidence, not a booking.

    anchor (2026-11-14, audit finding 7): the trade's exit anchor (`_exit_anchor`).
    The orders feed labels a stop fill by `_leg_reason`, so a stop filled above the
    anchor is TSL (168 h cooloff), as on the bracket-leg path; until then every stop
    fill found here was SL (24 h). Without an anchor a stop fill stays SL.

    `evidence` names which state produced the result, because a None here
    is not one thing (2026-08-23 — the "empty/failed read indistinguishable
    from a genuine zero" class, re-identified inside this function's own
    degradation path once its None started triggering a freeze):
      - "found"                — a fill cleared both invariants; exit_price
        is set.
      - "both_feeds_empty"     — orders AND activities were both read
        successfully and neither had a usable fill. Two independent
        confirmations of absence — the strongest form of "no fill."
      - "orders_unavailable"   — get_orders() itself failed; nothing
        checked at all.
      - "activities_unavailable" — orders was empty but the activities
        corroboration call failed; only one feed was actually checked.
      - "exit_in_progress"     — activities shows a sell order for this
        ticker actively filling (leaves_qty > 0 on its latest row) but not
        yet complete. Positive evidence the position is genuinely closing,
        not evidence of nothing — callers must NOT freeze on this the way
        they freeze on the other None states; bounded retry next cycle
        instead (2026-08-23: freezing the whole account over an order
        doing exactly what it should is the freeze-isn't-free cost paid
        for no reason). This function never returns "exit_in_progress_stale"
        itself — that value is assigned by the caller (2026-09-10, design
        review) when _exit_in_progress_escalate() finds this state has
        outlasted EXIT_IN_PROGRESS_MAX_AGE_HOURS; the wall-clock cap lives
        at the call sites because they're what "bounded" retry needs
        bounding, not this function's own read.
    Callers must not treat "orders_unavailable"/"activities_unavailable"
    the same as "both_feeds_empty" in an alert or note — "couldn't verify"
    and "confirmed absent" call for different confidence language even
    though both freeze the trade.

    Two invariants added 2026-08-18 after the LLY incident (row 25, entered
    2026-06-26, silently assigned row 8's real exit — same ticker, a fill
    from a *different* trade closed 2026-05-28, a month before row 25's own
    entry — because this function matched on ticker alone with no check that
    the fill postdated the trade it was being attached to, or that it hadn't
    already been consumed by an earlier-closed trade for the same ticker),
    applied identically to both feeds:

    1. The fill must be timestamped after this trade's own entry. A fill that
       predates entry cannot possibly be this trade's exit, no matter how
       plausible the price looks.
    2. The fill must not already be recorded as another live_trades row's
       exit (same exit_price + exited_at pair) — Alpaca's paper-account order
       history can be thin enough to return a stale fill already consumed by
       a prior trade for the same ticker.
    """
    try:
        orders = broker.get_orders(limit=100, nested=True)
    except Exception as e:
        logger.warning(f"_find_exit_from_orders [{ticker}]: get_orders failed — {e}")
        return _no_fill("orders_unavailable")

    # Flatten: include top-level orders + nested bracket legs so TP/SL fills are visible
    flat: list[dict] = []
    for o in orders:
        flat.append(o)
        for leg in (o.get("legs") or []):
            flat.append({**leg, "ticker": o["ticker"]})

    filled_sells = [
        o for o in flat
        if o.get("ticker") == ticker
        and "sell" in (o.get("side") or "").lower()
        and (o.get("filled_price") or o.get("filled_avg_price"))
        and (allow_partial or not _partially_filled(o))
    ]

    # Invariant 1: fill must postdate this trade's own entry.
    filled_sells = [
        o for o in filled_sells
        if (o.get("filled_at") or o.get("submitted_at") or "") > entry_timestamp
    ]

    # Invariant 2: fill must not already be consumed by another trade's
    # recorded exit. Sorted newest-first so the first candidate that clears
    # both invariants is used; a stale/consumed fill doesn't disqualify a
    # genuinely newer one for the same ticker.
    filled_sells.sort(key=lambda o: o.get("filled_at") or o.get("submitted_at") or "", reverse=True)

    for candidate in filled_sells:
        exit_price = candidate.get("filled_price") or candidate.get("filled_avg_price")
        exited_at  = candidate.get("filled_at") or datetime.now(timezone.utc).isoformat()

        from backend.db import get_db
        conn = get_db()
        try:
            already_consumed = conn.execute(
                "SELECT 1 FROM live_trades WHERE exit_price = ? AND exited_at = ? LIMIT 1",
                (exit_price, exited_at),
            ).fetchone()
        finally:
            conn.close()
        if already_consumed:
            logger.warning(
                f"_find_exit_from_orders [{ticker}]: candidate fill "
                f"(price={exit_price}, at={exited_at}) already recorded as "
                f"another trade's exit — skipping, not reusing"
            )
            continue

        order_type = (candidate.get("type") or candidate.get("order_type") or "").lower()
        exit_reason = _leg_reason({"order_type": order_type, "filled_avg_price": exit_price}, anchor)

        return {"price": exit_price, "qty": candidate.get("filled_qty"), "reason": exit_reason,
                "exited_at": exited_at, "evidence": "found"}

    # Orders feed found nothing usable. Before declaring "no fill" —
    # corroborate against /account/activities, an independent read of the
    # same account (2026-08-23, both call sites of this function). The
    # HON arc's founding lesson (2026-08-06) is that orders is exactly the
    # feed that can go empty while a position genuinely closed cleanly — a
    # canceled OCO leg carries null fill fields in the orders feed, while
    # activities stayed correct to the penny throughout that whole incident.
    # Both feeds agreeing on empty is materially stronger evidence than
    # orders alone; a fill visible in activities but not orders means the
    # orders feed was the one that was empty, not the account.
    #
    # No ticker filter exists on this Alpaca endpoint (confirmed against the
    # SDK's own request model — see get_activities()'s docstring), so this
    # reads account-wide and filters by ticker here, same as the orders
    # flatten step above. `after=entry_timestamp` both scopes the read and
    # enforces invariant 1 at the source.
    try:
        activities = broker.get_activities("FILL", after=entry_timestamp)
    except Exception as e:
        logger.warning(f"_find_exit_from_orders [{ticker}]: activities corroboration unavailable — {e}")
        return _no_fill("activities_unavailable")

    sell_fills = [
        a for a in activities
        if a.get("ticker") == ticker
        and a.get("side") == "sell" and a.get("price")
        and (a.get("filled_at") or "") > entry_timestamp
    ]

    # Group by order — a single sell order can produce several partial-fill
    # rows before it's done (2026-08-23; TradeActivity carries leaves_qty/
    # cum_qty precisely because of this). Taking the first matching row's
    # price would book one slice's price instead of the volume-weighted
    # average across the whole exit; a row with leaves_qty > 0 means the
    # order hasn't finished filling yet, not that it produced no evidence.
    by_order: dict[str, list[dict]] = {}
    for a in sell_fills:
        by_order.setdefault(a.get("order_id") or a.get("filled_at"), []).append(a)

    # Newest order group first, by its most recent row's timestamp.
    groups = sorted(
        by_order.values(),
        key=lambda rows: max(r.get("filled_at") or "" for r in rows),
        reverse=True,
    )

    saw_in_progress = False
    for rows in groups:
        latest = max(rows, key=lambda r: r.get("filled_at") or "")
        if (latest.get("leaves_qty") or 0) > 0:
            # Positive evidence the position is genuinely closing, not lost
            # — a materially different state from "nothing explains this."
            # Not booked (the price isn't final yet) and not the trigger for
            # the both-feeds-empty freeze either; see "exit_in_progress"
            # below.
            saw_in_progress = True
            logger.info(f"_find_exit_from_orders [{ticker}]: sell order "
                        f"{latest.get('order_id')} still filling "
                        f"(leaves_qty={latest['leaves_qty']}) — not a completed exit yet")
            continue

        total_qty = sum(r.get("qty") or 0 for r in rows)
        if total_qty <= 0:
            continue
        exit_price = round(sum((r.get("qty") or 0) * (r.get("price") or 0) for r in rows) / total_qty, 4)
        exited_at  = latest.get("filled_at")

        from backend.db import get_db
        conn = get_db()
        try:
            already_consumed = conn.execute(
                "SELECT 1 FROM live_trades WHERE exit_price = ? AND exited_at = ? LIMIT 1",
                (exit_price, exited_at),
            ).fetchone()
        finally:
            conn.close()
        if already_consumed:
            continue

        logger.info(f"_find_exit_from_orders [{ticker}]: orders feed empty, activities feed "
                    f"found a corroborating fill (${exit_price}, {len(rows)} slice(s)) — using it")
        return {"price": exit_price, "qty": total_qty, "reason": "MANUAL",
                "exited_at": exited_at, "evidence": "found"}

    if saw_in_progress:
        # A sell order for this ticker is actively filling — this is not an
        # absence of evidence, it's evidence the exit hasn't finished. Freezing
        # the whole account (CHECK 66) over an order that's in the middle of
        # doing exactly what it should is the "the freeze isn't free" cost
        # named at review, paid for no reason: the next cycle will very likely
        # see the completing row. Callers must not freeze on this — bounded
        # retry, not UNRECONCILED.
        return _no_fill("exit_in_progress")

    # No candidate cleared both invariants in either feed, and both feeds
    # were actually read successfully — two independent confirmations of
    # absence, not one. Freeze and alert, don't fabricate.
    logger.warning(f"_find_exit_from_orders [{ticker}]: orders and activities both show "
                    f"no corroborating fill since entry")
    return _no_fill("both_feeds_empty")


def _partially_filled(o: dict) -> bool:
    """An order still filling is not a completed exit: its filled_avg_price is one slice's (2026-10-31).

    The leg path got exact FILLED equality on 2026-09-25; this orders-feed path kept accepting any order with
    a fill price. TER 2026-09-23 (order 6025e192, two slices 395.94 then 391.30) was booked at the first
    slice's price and time, $4.64 above the VWAP; MSFT row 47 the same shape, $0.20. A partial order is
    left to the activities path, which aggregates the slices or reports exit_in_progress."""
    status = o.get("status")
    if status is not None and status != OrderStatus.FILLED.value:
        return True
    qty, filled = o.get("qty"), o.get("filled_qty")
    return bool(qty and filled is not None and float(filled) + 1e-9 < float(qty))


def _no_fill(evidence: str) -> dict:
    return {"price": None, "qty": None, "reason": "MANUAL",
            "exited_at": datetime.now(timezone.utc).isoformat(), "evidence": evidence}


def _current_price(ticker: str) -> float | None:
    """Fetch latest close price for a single ticker via yfinance."""
    try:
        hist = yf.Ticker(ticker).history(period="2d")
        if hist.empty:
            return None
        return float(hist["Close"].iloc[-1])
    except Exception as e:
        logger.warning(f"_current_price [{ticker}]: {e}")
        return None


def _leg_reason(leg: dict, entry_price: float | None = None) -> str:
    order_type = (leg.get("order_type") or "").lower()
    if "limit" in order_type:
        return "TP"
    if "stop" in order_type:
        fill = leg.get("filled_avg_price")
        if entry_price and fill and float(fill) > entry_price:
            return "TSL"
        return "SL"
    return "MANUAL"
