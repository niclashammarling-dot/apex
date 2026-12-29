"""
Wallet — demo trade execution and exit management.

Starting balance: data/demo_config.json's starting_balance (demo_config.starting_balance(); one source since
2026-11-30).
All trades are simulated — no real money involved.

Execute flow:
  gate_runner calls execute_trade() when outcome == TRADE_QUEUED
  → validates position limits and sector exposure
  → inserts BUY trade into DB

Exit flow (scheduler every 5 min during market hours):
  check_exits() fetches all open trades
  → gets current price via yfinance
  → closes on TP, SL, trailing stop, or time-stop (all configurable via demo_config)
"""
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import yfinance as yf
from loguru import logger

from backend.config import EXIT_CHECK_INTERVAL
from backend.data import yahoo_bars
from backend.data.daily_bars import whole
from backend.market_calendar import NY
from backend.db import (
    close_trade,
    get_open_trades,
    get_portfolio_summary,
    get_sector_score,
    insert_trade,
    reports_answered,
    set_trade_exit_due,
    set_trade_exits_checked,
    update_trade_peak_price,
)
from backend.demo_config import DemoConfigUnavailable, get_demo_config, get_demo_exit_config, starting_balance
from backend.gate.lock_codes import FAIL, PASS, put

# The smallest demo order (L1 notional_too_small): checked here at execution and by the gate runner before the
# chain on the largest possible notional.
MIN_ORDER = 50.0

# ── Execution ────────────────────────────────────────────────────────────────

def may_add(open_trades: list[dict], candidates: list[dict], count: int, had: dict[int, int], now: datetime | None = None) -> dict[str, dict]:
    """{ticker: the trade it would be added to}: a held candidate whose first trade is from an earlier New York day, was paid at least
    what the name costs now, and has made fewer than `count` trades with its adds, `had` (db.get_added_to) counting those that are sold
    too (S23, Niclas 2026-12-23: "Troligt är värt att agera på"; vault 2026-11-10-apex-s23-add-to-held-card.md). A name whose first
    trade was sold while its add runs on gets no other. The rule the test read: engine_fast.trade_to_add_to."""
    today = (now or datetime.now(timezone.utc)).astimezone(NY).date()
    firsts = {t["ticker"]: t for t in open_trades if not t.get("added_to")}
    out = {}
    for c in candidates:
        first = firsts.get(c["ticker"])
        if first is None or 1 + had.get(first["id"], 0) >= count or not c.get("price") or not first.get("price"):
            continue
        bought = datetime.fromisoformat(first["timestamp"]).astimezone(NY).date()
        if bought < today and c["price"] <= first["price"]:
            out[c["ticker"]] = first
    return out


def would_refuse(sector: str, position: float, price: float | None, dynamic_caps: dict | None, cfg: dict, add_to: dict | None = None) -> str | None:
    """The check of execute_trade's that would stop a purchase of `position` of the cash, which is not made; None when it would be booked. For what
    Claude has refused (review_answers): was it Claude alone? Held to execute_trade's own answers by tests/test_review_answers.py."""
    p, most = get_portfolio_summary(), cfg["max_position_size"]
    amount = p["cash"] * min(position, most)
    if add_to is not None:
        amount = min(amount, max(most * (p["cash"] + sum(t["amount"] for t in get_open_trades())) - add_to["amount"], 0.0))
    if p["sector_exposure"].get(sector, 0.0) + amount / float(cfg["starting_balance"]) > (dynamic_caps or {}).get(sector, cfg["l2_risk_sector_cap_max"]):
        return "sector_cap"
    return "notional_too_small" if amount < MIN_ORDER else None if price else "price_missing"


def execute_trade(gate_result: dict, price: float, dynamic_caps: dict | None = None,
                  overflow: bool = False, cfg: dict | None = None, add_to: dict | None = None) -> dict | None:
    """
    Open a BUY position for a gate-approved ticker.
    Returns the trade record dict, or None if rejected by risk checks.

    dynamic_caps: optional {sector: cap_fraction} from sector_caps.compute_dynamic_caps().
    If provided, the per-sector cap is used instead of the flat l2_risk_sector_cap_max.

    overflow: if True, skip the l2_risk_max_positions_count check. The gate runner has already
    verified that the ticker cleared the escalating overflow quant threshold.

    add_to: the open trade this one is added to (may_add). It takes no place and the name is held, so neither of those two checks
    can refuse it, and the two together stay under max_position_size of the account at cost.

    cfg: the demo config the gate cycle read (R162 a, 2026-11-30: one read per cycle, so a file that breaks mid-cycle
    cannot give this trade levels the gate did not see); None reads the file.

    Every check that runs is recorded in gate_result["rule_states"] (lock_codes.put), and a refusal sets
    gate_result["outcome_reason"] to its rule's identifier, as the live runner does (lock labels phase 2,
    2026-10-28: "demo = live except trading"): l2_risk_max_positions_count and sector_cap (L2), position_open,
    notional_too_small and price_missing (L1). loss_cap moved to L0 at the cycle's start on 2026-11-21 (R067 a).
    """
    states = gate_result.setdefault("rule_states", {})

    def _check(ident: str, refused: bool) -> bool:
        put(states, ident, FAIL if refused else PASS)
        if refused:
            gate_result["outcome_reason"] = ident
        return refused

    ticker   = gate_result["ticker"]
    sector   = gate_result["sector"]
    position = gate_result["l6_review"]["position_size_pct"]          # no size of its own when the review is missing: that raises
    portfolio = get_portfolio_summary()

    cfg = cfg if cfg is not None else get_demo_config()
    base_cap       = cfg["l2_risk_sector_cap_max"]
    max_sector_exp = dynamic_caps.get(sector, base_cap) if dynamic_caps else base_cap
    l2_risk_max_positions_count  = cfg["l2_risk_max_positions_count"]

    # Risk checks
    if add_to is None and not overflow and _check("max_positions", portfolio["open_position_count"] >= l2_risk_max_positions_count):
        logger.warning(f"Trade rejected [{ticker}]: max positions ({l2_risk_max_positions_count}) reached")
        return None

    # Check projected sector exposure (current + this trade).
    # sector_exposure fractions are stored as amount / the starting balance,
    # so compute the new trade's contribution on the same denominator (the cycle's config).
    open_trades = get_open_trades()
    max_position_size = cfg["max_position_size"]
    new_amount = portfolio["cash"] * position
    if add_to is not None:                     # what is left under the cap for the two together
        room = max_position_size * (portfolio["cash"] + sum(t["amount"] for t in open_trades)) - add_to["amount"]
        new_amount = min(new_amount, max(room, 0.0))
    new_trade_exposure = new_amount / float(cfg["starting_balance"])
    projected_exp = portfolio["sector_exposure"].get(sector, 0.0) + new_trade_exposure
    if _check("sector_cap", projected_exp > max_sector_exp):
        logger.warning(
            f"Trade rejected [{ticker}]: {sector} projected at {projected_exp:.0%} "
            f"(cap {max_sector_exp:.0%})"
        )
        return None

    # The daily loss cap is L0's since 2026-11-21 (l0_portfolio.evaluate_demo at the cycle's start, R067 a): a cap hit
    # halts the cycle before any candidate reaches here. Realised losses change only when an exit job books one, so
    # the start-of-cycle verdict is the one this check gave per trade.

    # Already holding this ticker?
    if _check("position_open", add_to is None and ticker in {t["ticker"] for t in open_trades}):
        logger.info(f"Trade skipped [{ticker}]: position already open")
        return None

    amount = portfolio["cash"] * min(position, max_position_size)
    if add_to is not None:
        amount = min(amount, room)
    if _check("notional_too_small", amount < MIN_ORDER):
        logger.warning(f"Trade rejected [{ticker}]: insufficient cash (${portfolio['cash']:.2f})")
        return None

    if _check("price_missing", not price):
        logger.warning(f"Trade rejected [{ticker}]: price is {price!r}")
        return None

    shares = amount / price
    now    = datetime.now(timezone.utc).isoformat()

    trade_id = insert_trade({
        "timestamp":          now,
        "ticker":             ticker,
        "sector":             sector,
        "action":             "BUY",
        "price":              price,
        "shares":             shares,
        "amount":             amount,
        "signal_score":       gate_result["l3_score"]["score"],
        "sentiment_score":    gate_result.get("sentiment_score"),
        "claude_confidence":  gate_result.get("claude_confidence"),
        "claude_reasoning":   gate_result.get("claude_reasoning"),
        "outcome":            "OPEN",
        "pnl":                None,
        "added_to":           add_to["id"] if add_to else None,
    })

    logger.info(
        f"Trade executed [{ticker}]: BUY {shares:.4f} shares @ ${price:.2f} "
        f"= ${amount:.2f} ({position:.0%} of cash)" + (f", added to trade {add_to['id']} bought at ${add_to['price']:.2f}" if add_to else "")
    )
    return {"id": trade_id, "ticker": ticker, "amount": amount, "shares": shares}


# ── Exit checks ──────────────────────────────────────────────────────────────

FAR = 99.0                                   # a target no share reaches: what a held trade's is while bars are walked
LAST_MINUTES = 10                            # before the close: two checks fall in them, and the first sells what is due


def held_to(trade: dict, answered: list[str], sessions: int, today: date) -> date | None:
    """The session a company's report holds a trade to (R241 a): the `sessions`:th after the one that answered the newest report since the
    trade was bought. None when no report stands in its life, or the time is out. A trade bought on the day of the answer stood in no
    report; a second filing within a week belongs to the first."""
    from backend.data.company_reports import apart
    from backend.market_calendar import session_after
    bought = datetime.fromisoformat(trade["timestamp"]).astimezone(NY).date()
    mine = [d for d in map(date.fromisoformat, apart(answered)) if bought < d <= today]
    end = session_after(mine[-1], sessions) if mine else None
    return end if end and today <= end else None


def _closing(now: datetime) -> bool:
    """Whether the session's last LAST_MINUTES have begun (an early close's too)."""
    from backend.scheduler import _nyse_session_bounds
    bounds = _nyse_session_bounds(now.astimezone(NY).date().isoformat())
    return bounds is not None and now >= bounds[1] - timedelta(minutes=LAST_MINUTES)


def check_exits() -> list[dict]:
    """
    Check all open positions against TP, SL, profit-lock trail, and time-stop.
    Reads thresholds from demo_config.json at call time so UI changes take effect immediately.
    Returns list of closed trade records.

    Exit priority:
      1. TP: pnl >= take_profit_pct
      2. SL: pnl <= -stop_loss_pct (hard floor, always active)
      3. Profit-lock trail: once peak gain >= profit_lock_trigger_pct, fires when
         drawdown from peak >= profit_lock_trail_pct
      4. Time-stop: held >= max_hold_days trading days

    A trade its company's report holds (held_to; report_hold_days 0: none) is sold by the stop loss alone. The first of the others that
    comes is written on it (exit_due), and sells it in the last minutes of the session it is held to; one with nothing due goes on under
    its own exits. One whose session passed without a check, or whose key is back at 0, is sold at the next check.
    """
    open_trades = get_open_trades()
    if not open_trades:
        return []

    # Demo has no broker legs: these levels are its only protection. A bad demo file leaves them to the last good
    # config; with none, demo exits halt and say so (R162 a, 2026-11-30). exits_checked_at stays, so CHECK 97 sees it.
    try:
        cfg = get_demo_exit_config()
    except DemoConfigUnavailable as e:
        logger.error(f"Demo exit check: {e} — demo exits halted: no config to compute TP, SL, the ratchet or the time "
                     f"stop from; {len(open_trades)} open position(s) unmanaged until data/demo_config.json is restored")
        return []
    tp_pct            = cfg["take_profit_pct"]
    sl_pct            = cfg["stop_loss_pct"]
    trigger_pct       = cfg["profit_lock_trigger_pct"]
    lock_trail        = cfg["profit_lock_trail_pct"]
    max_hold_days     = cfg["max_hold_days"]
    hold              = cfg["report_hold_days"]
    now               = datetime.now(timezone.utc)
    today             = now.astimezone(NY).date()

    tickers        = list({t["ticker"] for t in open_trades})
    answered       = reports_answered(tickers) if hold else {}
    current_prices = _batch_prices(tickers)
    closed         = []

    for trade in open_trades:
        ticker      = trade["ticker"]
        entry_price = trade["price"]
        current     = current_prices.get(ticker)

        if current is None:
            # A skipped check cannot fire a stop (10-12: yfinance "no price data", 6 tickers, 2 cycles; 10-22: a DNS
            # outage, every demo position about 21 cycles). exits_checked_at stays where it was: CHECK 97 reads its
            # age, and the next check with a price walks the 5-minute bars of the gap (_catch_up).
            logger.warning(f"Exit check [{ticker}]: could not fetch price — skipping")
            continue

        end = held_to(trade, answered.get(ticker, []), hold, today) if hold else None

        # Update peak price
        peak = trade.get("peak_price") or entry_price

        caught = _catch_up(trade, peak, FAR if end else tp_pct, sl_pct, None if end else trigger_pct, lock_trail)
        if caught is not None:
            peak = max(peak, caught["peak"])
            if caught["peak"] > (trade.get("peak_price") or entry_price):
                update_trade_peak_price(trade["id"], caught["peak"])
            if caught["exit"]:
                ex = caught["exit"]
                pnl_pct = (ex["price"] - entry_price) / entry_price
                pnl = trade["amount"] * pnl_pct
                close_trade(trade_id=trade["id"], price_exit=ex["price"], pnl=pnl, outcome=ex["outcome"],
                            exit_reason=ex["reason"], exited_at=ex["at"], catch_up=True)
                logger.warning(f"Exit [{ticker}]: {ex['reason']} caught up from the 5-minute bars of a missed "
                               f"interval at {ex['at']} — exit=${ex['price']:.2f} pnl={pnl:+.2f} ({pnl_pct:+.1%})")
                closed.append({"ticker": ticker, "outcome": ex["outcome"], "exit_reason": ex["reason"],
                               "pnl": pnl, "pnl_pct": pnl_pct})
                continue

        if current > peak:
            peak = current
            update_trade_peak_price(trade["id"], peak)
        set_trade_exits_checked(trade["id"], datetime.now(timezone.utc).isoformat())

        pnl_pct = (current - entry_price) / entry_price

        if pnl_pct >= tp_pct:
            reason  = "TP"
            outcome = "WIN"
        elif pnl_pct <= -sl_pct:
            reason  = "SL"
            outcome = "LOSS"
        elif (
            trigger_pct and lock_trail
            and (peak - entry_price) / entry_price >= trigger_pct
            and (peak - current) / peak >= lock_trail
        ):
            reason  = "TSL"
            outcome = "WIN" if pnl_pct >= 0 else "LOSS"
        elif _trading_days_since(trade["timestamp"]) >= max_hold_days:
            reason  = "TIME"
            outcome = "EXPIRED"
        else:
            reason = outcome = None

        due = trade.get("exit_due")
        if end is not None and reason != "SL":
            if reason and not due:
                due = reason
                set_trade_exit_due(trade["id"], reason, now.isoformat(), current)
                logger.info(f"Exit [{ticker}]: {reason} has come at ${current:.2f} ({pnl_pct:+.1%}); held to {end} by its company's report")
            reason = due if today == end and _closing(now) else None
        elif end is None and due:
            reason = reason if reason == "SL" else due
        if reason is None:
            continue
        if outcome is None or reason != "SL":
            outcome = "EXPIRED" if reason == "TIME" else "WIN" if pnl_pct >= 0 else "LOSS"

        pnl = trade["amount"] * pnl_pct
        close_trade(
            trade_id  = trade["id"],
            price_exit = current,
            pnl        = pnl,
            outcome    = outcome,
            exit_reason = reason,
            exited_at  = datetime.now(timezone.utc).isoformat(),
        )

        logger.info(
            f"Exit [{ticker}]: {reason} entry=${entry_price:.2f} "
            f"peak=${peak:.2f} exit=${current:.2f} pnl={pnl:+.2f} ({pnl_pct:+.1%})"
        )
        closed.append({
            "ticker":      ticker,
            "outcome":     outcome,
            "exit_reason": reason,
            "pnl":         pnl,
            "pnl_pct":     pnl_pct,
        })

    return closed


# ── Regime-driven exits ───────────────────────────────────────────────────────

def check_regime_exits() -> list[dict]:
    """
    Exit open demo positions whose sector has dropped out of the leaderboard
    AND the ticker has closed down for TICKER_RECOVERY_DAYS consecutive trading days.

    Rationale: sector displacement alone can be relative noise (another sector
    improved); ticker deterioration alone may be idiosyncratic. Together they are
    high-conviction — macro and micro both confirming weakness.

    The fixed SL / trailing stop handle sharp moves. This catches slow grinding
    deterioration that neither fires on early enough.

    Guards:
      - Regime result must be ≤ 1 NYSE session old (a calendar-day guard fails over
        weekends, a weekday count over holidays). Stale result = no action.
      - Only fires during market hours (caller's responsibility).
      - Not run while the book has the regime layer off (R225 a): a layer that lets nobody in sells nobody.
    """
    from datetime import date
    try:
        if not get_demo_exit_config()["l1_eligibility_regime_on"]:
            return []
    except DemoConfigUnavailable:
        return []                       # demo exits are halted, and check_exits has said so in the same pass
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
            logger.debug(f"Regime exit check: result is stale ({result.date}) — skipping")
            return []
    except ValueError:
        return []

    leaderboard_sectors: set[str] = {e.sector for e in result.leaderboard}

    open_trades = get_open_trades()
    if not open_trades:
        return []

    flagged = [
        t for t in open_trades
        if t["sector"] not in leaderboard_sectors
        and _ticker_consecutive_down_days(t["ticker"], TICKER_RECOVERY_DAYS)
    ]
    if not flagged:
        return []

    tickers        = list({t["ticker"] for t in flagged})
    current_prices = _batch_prices(tickers)
    closed         = []

    for trade in flagged:
        ticker      = trade["ticker"]
        sector      = trade["sector"]
        entry_price = trade["price"]
        current     = current_prices.get(ticker)

        if current is None:
            logger.warning(f"Regime exit [{ticker}]: could not fetch price — skipping")
            continue

        pnl_pct = (current - entry_price) / entry_price
        pnl     = trade["amount"] * pnl_pct
        outcome = "WIN" if pnl_pct >= 0 else "LOSS"

        close_trade(
            trade_id    = trade["id"],
            price_exit  = current,
            pnl         = pnl,
            outcome     = outcome,
            exit_reason = "REGIME",
            exited_at   = datetime.now(timezone.utc).isoformat(),
        )

        logger.info(
            f"Regime exit [{ticker}] sector={sector} "
            f"off leaderboard + {TICKER_RECOVERY_DAYS}d down | "
            f"entry=${entry_price:.2f} exit=${current:.2f} pnl={pnl:+.2f} ({pnl_pct:+.1%})"
        )
        closed.append({
            "ticker":           ticker,
            "sector":           sector,
            "outcome":          outcome,
            "exit_reason":      "REGIME",
            "entry_price":      entry_price,
            "exit_price":       current,
            "notional":         trade["amount"],
            "held_days":        _trading_days_since(trade["timestamp"]),
            "sector_avg_score": get_sector_score(sector),
            "pnl":              pnl,
            "pnl_pct":          pnl_pct,
        })

    if closed:
        from backend.alerts import alert_regime_exits
        alert_regime_exits(closed, mode="DEMO")

    return closed


# ── Portfolio snapshot ────────────────────────────────────────────────────────

def get_portfolio() -> dict:
    """
    Full portfolio snapshot with live unrealized P&L on open positions.
    Used by /api/wallet endpoint.
    """
    from backend.db import get_all_trades

    trades        = get_all_trades()
    open_trades   = [t for t in trades if t["outcome"] == "OPEN"]
    closed_trades = [t for t in trades if t["outcome"] in ("WIN", "LOSS", "EXPIRED")]

    invested     = sum(t["amount"] for t in open_trades)
    realized_pnl = sum(t["pnl"] or 0 for t in closed_trades)
    start        = starting_balance()
    cash         = start - invested + realized_pnl

    # Enrich open positions with live prices
    tickers        = [t["ticker"] for t in open_trades]
    current_prices = _batch_prices(tickers) if tickers else {}

    positions = []
    unrealized_total = 0.0
    for t in open_trades:
        current = current_prices.get(t["ticker"])
        if current is not None:
            unreal     = t["amount"] * ((current - t["price"]) / t["price"])
            unreal_pct = (current - t["price"]) / t["price"]
        else:
            unreal     = None
            unreal_pct = None
        unrealized_total += 0 if pd.isna(unreal) else unreal
        positions.append({
            **t,
            "current_price":    current,
            "unrealized_pnl":   round(unreal, 2)    if unreal is not None     else None,
            "unrealized_pct":   round(unreal_pct, 4) if unreal_pct is not None else None,
            "days_held":        _trading_days_since(t["timestamp"]),
        })

    total_pnl     = realized_pnl + unrealized_total
    wins          = sum(1 for t in closed_trades if t["outcome"] == "WIN")
    win_rate      = wins / len(closed_trades) if closed_trades else None

    return {
        "balance":          round(cash + invested + unrealized_total, 2),
        "cash":             round(cash, 2),
        "invested":         round(invested, 2),
        "starting_balance": start,
        "total_pnl":        round(total_pnl, 2),
        "total_pnl_pct":    round(total_pnl / start, 4),
        "realized_pnl":     round(realized_pnl, 2),
        "unrealized_pnl":   round(unrealized_total, 2),
        "open_positions":   positions,
        "closed_trades":    closed_trades[-20:],  # last 20
        "win_rate":         round(win_rate, 3) if win_rate is not None else None,
        "total_trades":     len(closed_trades),
    }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _daily_realized_loss() -> float:
    """Absolute value of today's realized losses (losses only, not gains)."""
    import sqlite3

    from backend.db import DB_PATH
    today = datetime.now(timezone.utc).date().isoformat()
    conn  = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("""
            SELECT COALESCE(SUM(pnl), 0) AS total
            FROM trades
            WHERE outcome IN ('LOSS', 'EXPIRED')
              AND pnl < 0
              AND DATE(exited_at) = ?
        """, (today,)).fetchone()
        return abs(row["total"])
    finally:
        conn.close()


def _ticker_consecutive_down_days(ticker: str, n: int) -> bool:
    """Return True if ticker has closed down for n consecutive trading days."""
    try:
        hist = whole(yf.Ticker(ticker).history(period=f"{n + 5}d"), ticker).bars
        if hist.empty or len(hist) < n + 1:
            return False
        returns = hist["Close"].pct_change().dropna().values
        return len(returns) >= n and all(r < 0 for r in returns[-n:])
    except Exception as e:
        logger.warning(f"demo regime exit [{ticker}]: down-day history not fetched, counted as not down — {e}")
        return False


# Demo exit catch-up (2026-11-07; vault scope raw/notes/2026-10/2026-10-31-apex-saturday-scopes.md § 1, option (a),
# Niclas 2026-10-31: "bygg ikappkörning. Scope först"). A gap above 1.5 exit cycles since the last check with a price
# is walked over its 5-minute bars, so a stop or target touched while no price could be read still fires, at its level
# and time. Live's stops rest at the broker; this is the demo book's equivalent.
CATCH_UP_GAP_MIN = 1.5 * EXIT_CHECK_INTERVAL


def _bars_since(ticker: str, since: datetime) -> list[dict] | None:
    """5-minute bars (ts, open, high, low) after `since`, oldest first; None when they cannot be read."""
    try:
        df = yahoo_bars.download(ticker, start=since.date().isoformat(), interval="5m")
        if df is None or df.empty:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        out = []
        for ts, row in df.iterrows():
            t = ts.to_pydatetime()
            t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
            if t > since and not any(pd.isna(row[c]) for c in ("Open", "High", "Low")):
                out.append({"ts": t.isoformat(), "open": float(row["Open"]), "high": float(row["High"]),
                            "low": float(row["Low"])})
        return out
    except Exception as e:
        logger.warning(f"Exit catch-up [{ticker}]: 5-minute bars unavailable — {e}")
        return None


def _walk_bars(entry: float, peak: float, bars: list[dict], tp_pct: float, sl_pct: float,
               trigger_pct: float | None, lock_trail: float | None) -> dict:
    """The first bar that reaches a stop or the target decides, in order. A stop (the higher of SL and an armed
    profit-lock trail) is checked before the target, so a bar reaching both closes at the stop; the fill is the level,
    or the bar's open when it gapped through. Peak moves to each bar's high after that bar is checked, so a bar cannot
    arm the trail against itself. Returns {"exit": {reason, outcome, price, at} | None, "peak": the walked peak}."""
    sl_level, tp_level = entry * (1 - sl_pct), entry * (1 + tp_pct)
    for b in bars:
        armed = bool(trigger_pct and lock_trail and (peak - entry) / entry >= trigger_pct)
        stop, reason = (peak * (1 - lock_trail), "TSL") if armed and peak * (1 - lock_trail) > sl_level else (sl_level, "SL")
        if b["low"] <= stop:
            price = min(b["open"], stop)
            outcome = "LOSS" if reason == "SL" or price < entry else "WIN"
            return {"exit": {"reason": reason, "outcome": outcome, "price": price, "at": b["ts"]}, "peak": peak}
        if b["high"] >= tp_level:
            return {"exit": {"reason": "TP", "outcome": "WIN", "price": max(b["open"], tp_level), "at": b["ts"]},
                    "peak": max(peak, b["high"])}
        peak = max(peak, b["high"])
    return {"exit": None, "peak": peak}


def _catch_up(trade: dict, peak: float, tp_pct: float, sl_pct: float, trigger_pct, lock_trail) -> dict | None:
    """Walk the missed interval when the last check with a price is more than CATCH_UP_GAP_MIN old; None when there
    is no gap (or no stamp yet). Unreadable bars are a visible warning and leave the current-price check to decide."""
    checked = trade.get("exits_checked_at")
    if not checked:
        return None
    since = datetime.fromisoformat(checked)
    if (datetime.now(timezone.utc) - since).total_seconds() / 60 <= CATCH_UP_GAP_MIN:
        return None
    bars = _bars_since(trade["ticker"], since)
    if bars is None:
        logger.warning(f"Exit catch-up [{trade['ticker']}]: gap since {checked} not walked (no bars)")
        return None
    return _walk_bars(trade["price"], peak, bars, tp_pct, sl_pct, trigger_pct, lock_trail)


def _batch_prices(tickers: list[str]) -> dict[str, float]:
    """Fetch latest close prices for a list of tickers."""
    if not tickers:
        return {}
    try:
        if len(tickers) == 1:
            hist = yf.Ticker(tickers[0]).history(period="2d")
            if hist.empty:
                return {}
            v = hist["Close"].iloc[-1]
            if pd.isna(v):
                return {}
            return {tickers[0]: float(v)}
        data   = yahoo_bars.download(tickers, period="1d")
        closes = data["Close"]
        result = {}
        for t in tickers:
            if t not in closes.columns:
                continue
            v = closes[t].iloc[-1]
            if not pd.isna(v):
                result[t] = float(v)
        return result
    except Exception as e:
        logger.warning(f"Batch price fetch failed: {e}")
        return {}


def _trading_days_since(timestamp_iso: str) -> int:
    """NYSE sessions held since the entry (holidays skipped since 2026-11-14, audit finding 7;
    the same count as the live book)."""
    from backend.market_calendar import trading_days_since
    return trading_days_since(timestamp_iso)
