"""
Live position protection health (2026-10-18, CHECK 92).

Every open live position must be protected by a resting STOP leg at Alpaca that
sits below the last trade. Two failure shapes were silent until this:

  - A split or other corporate action: Alpaca does not adjust resting legs, so
    the stop lands at or above the price and is no longer a protection.
  - Both bracket legs filled in a fast market: the account ends up short.

The ratchet's leg lookup and GTC legs were checked against the code on 10-18
and are not risks as built (raw note 2026-10-18-apex-tp-sl-document-checked-
against-code). One evaluator, two readers: the nightly host audit (CHECK 92)
and the first live exit cycle of each session, so a split effective at the open
is caught in the first cycle rather than the next night.

Price is the position's `current_price` from Alpaca (its last trade), never a
daily close. A broker failure is a finding ("did not evaluate"), never silence.

A stop at or above the last trade is not always a mis-levelled leg (2026-11-07, from OXY 11-04: the first cycle
ran 54 s into the session, the price had crossed a correctly levelled stop inside the first minute, the stop-market
leg filled four minutes later, and the mail said "unprotected"). When the leg sits at the level the trade expects
(the ratchet's last logged stop, else the row's sl_price) and the market is open, it is "price through the stop,
fill pending": a WARNING, re-read next cycle by the caller, which escalates a second sighting to CRITICAL. A level
matching neither, or a crossed leg still resting with the market closed, stays CRITICAL.

A position whose bracket has no resting take-profit leg is a WARNING (2026-11-09, R024): the stop still protects,
but the exit the strategy expects is gone.

A stop that rests is not yet a stop that protects (2026-12-30, Niclas: "Vilka larm får aldrig stå mer än ett dygn innan det
är katastrof?"). Over fewer shares than are held it leaves the rest without one; over more it sells the account short when it
fills; far under the trade's own level it lets the trade lose more than it was bought to. Until then the first resting stop
was read and its shares were not. All 11 positions held that day had their stop over exactly their shares, at their own level.

One class, three cases: a leg that triggers cancels its sibling before it has filled, and in the session's first
minutes the fill can lag by minutes. Read in that gap, the bracket looks broken and is not.
  - OXY 2026-11-04 (live_trades 94): the stop crossed, its fill 287 s after the sibling was cancelled (above).
  - MRNA 2026-11-13 (live_trades 109): the same, and the cancelled take-profit raised "no resting take-profit leg"
    beside the fill-pending line; that WARNING is not raised beside it (R091 a).
  - WELL 2026-12-07 (live_trades 105): the mirror. The take-profit triggered, the stop was cancelled, the fill came
    310 s later, and the mail said "unprotected". A cancelled stop with the take-profit leg still live is "take-profit
    triggered, fill pending" while the market is open, on the same re-read and escalation. Cancelling a stop by
    hand takes the take-profit with it (R024), so a live take-profit is what tells the two apart.
"""
from __future__ import annotations

from typing import Callable


_LEVEL_TOL = 0.005   # dollars: a leg at the expected stop to the cent (Alpaca prices to 0.01)
_QTY_TOL   = 1e-6    # shares
_UNDER_OWN = 0.02    # share of the trade's own stop: Alpaca lowers a resting order by an ordinary dividend, which is less than this


def evaluate(positions: list[dict], open_trades: list[dict],
             fetch_order: Callable[[str], dict], ratchet_levels: dict[int, float] | None = None,
             market_open: bool = True) -> list[dict]:
    """[{severity, ticker, what[, kind]}] for every protection fault; [] when all hold.

    positions:      broker.get_positions() rows (ticker, qty, side, current_price)
    open_trades:    live_trades rows at outcome 'OPEN' (ticker, alpaca_order_id; id and sl_price for the level)
    fetch_order:    broker.get_order_by_id
    ratchet_levels: {trade_id: last logged new_stop} (db.stop_ratchet_summary), the level a ratcheted leg expects
    market_open:    a crossed leg at its expected level is "fill pending" only while the market is open
    """
    # The one enumeration of terminal statuses (live_trades_tracker, "exactly one place").
    from backend.live_trades_tracker import _TERMINAL_ORDER_STATUSES as TERMINAL

    out: list[dict] = []
    held: dict[str, dict] = {}
    for p in positions:
        qty = p.get("qty") or 0.0
        if qty < 0 or (p.get("side") or "").lower() == "short":
            out.append({"severity": "CRITICAL", "ticker": p["ticker"],
                        "what": f"short position (qty {qty:g}): both bracket legs filled, or an oversell"})
        held[p["ticker"]] = p

    for t in open_trades:
        ticker = t["ticker"]
        p = held.get(ticker)
        if p is None or (p.get("qty") or 0.0) <= 0:
            continue    # vanished or short: CHECK 66 / reconciliation and the line above own it
        try:
            order = fetch_order(t["alpaca_order_id"])
        except Exception as e:
            out.append({"severity": "WARNING", "ticker": ticker,
                        "what": f"did not evaluate: bracket {t['alpaca_order_id']} not fetched — {e}"})
            continue
        stops = [leg for leg in (order.get("legs") or [])
                 if "stop" in (leg.get("order_type") or "").lower()
                 and leg.get("status") not in TERMINAL]
        tps = [leg for leg in (order.get("legs") or [])
               if "limit" == (leg.get("order_type") or "").lower() and leg.get("status") not in TERMINAL]
        stop_cancelled = any("stop" in (leg.get("order_type") or "").lower() and leg.get("status") == "canceled"
                             for leg in (order.get("legs") or []))
        if not stops and stop_cancelled and tps and market_open:
            out.append({"severity": "WARNING", "ticker": ticker, "kind": "fill_pending", "leg": "take-profit",
                        "what": f"take-profit triggered, fill pending: its limit {tps[0].get('limit_price')}, last "
                                f"trade {p.get('current_price')}; the bracket cancelled the stop, so no stop rests "
                                f"until it fills; re-read next cycle"})
            continue
        if not stops:
            out.append({"severity": "CRITICAL", "ticker": ticker,
                        "what": f"no resting STOP leg on order {t['alpaca_order_id']}: the position is unprotected"})
            continue
        fill_pending = False
        stop, price = stops[0].get("stop_price"), p.get("current_price")
        if stop is None or price is None:
            out.append({"severity": "WARNING", "ticker": ticker,
                        "what": f"did not evaluate: stop {stop} / last trade {price} missing"})
        elif stop >= price:
            levels = ratchet_levels or {}
            expected = levels.get(t.get("id"), t.get("sl_price"))
            levelled = expected is not None and abs(stop - expected) < _LEVEL_TOL
            if levelled and market_open:
                fill_pending = True
                out.append({"severity": "WARNING", "ticker": ticker, "kind": "fill_pending",
                            "what": f"price through the stop, fill pending: last trade {price:.2f} under the stop "
                                    f"{stop:.2f}, which is the trade's levelled stop; re-read next cycle"})
            elif levelled:
                out.append({"severity": "CRITICAL", "ticker": ticker,
                            "what": f"stop {stop:.2f} crossed (last trade {price:.2f}) and still resting with the "
                                    f"market closed: the stop did not fill"})
            else:
                out.append({"severity": "CRITICAL", "ticker": ticker,
                            "what": f"stop {stop:.2f} at or above the last trade {price:.2f}, and not the trade's "
                                    f"stop ({expected}): a split or corporate action, or a mis-levelled leg"})
        left = [None if leg.get("qty") is None else leg["qty"] - (leg.get("filled_qty") or 0.0) for leg in stops]
        if None in left:
            out.append({"severity": "WARNING", "ticker": ticker, "what": "did not evaluate: the stop leg carries no number of shares"})
        elif abs(sum(left) - p["qty"]) > _QTY_TOL:
            out.append({"severity": "CRITICAL", "ticker": ticker,
                        "what": f"the stop covers {sum(left):g} of the {p['qty']:g} shares held: "
                                + ("the rest stand without one" if sum(left) < p["qty"] else "when it fills the account is short")})
        own = t.get("sl_price")
        if stop is not None and own and stop < own * (1 - _UNDER_OWN):
            out.append({"severity": "CRITICAL", "ticker": ticker,
                        "what": f"the stop rests at {stop:.2f}, {1 - stop / own:.1%} under the trade's own {own:.2f}: it can lose more "
                                f"than it was bought to"})
        # The take-profit leg (2026-11-09, R024): Alpaca cancels the rest of a bracket group when one order is
        # cancelled, so a cancelled stop leg took the TP with it; the stop-move fallback that did so is removed.
        # Not beside a fill-pending stop, whose trigger is what cancelled the TP (R091 a, MRNA 11-13).
        if not tps and not fill_pending:
            out.append({"severity": "WARNING", "ticker": ticker,
                        "what": f"no resting take-profit leg on order {t['alpaca_order_id']}: the stop protects, "
                                f"nothing takes the profit"})
    return out
