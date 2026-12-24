"""
gate/l0_portfolio.py — L0 Portfolio: the M4 stop rules, evaluated once per cycle before L1 starts.

Ruled by Niclas 2026-10-24 ("m4: då sätter vi de tre reglerna i L0 som hindrar L1 att ens starta.
Kör på live redan nu"; chain L0 PORTFOLIO → L1 ELIGIBILITY → L2 RISK → L3 SCORE → L4 SENTIMENT →
L5 POSITIONING → L6 REVIEW approved the same day). M4 itself was ruled 2026-10-24 (vault INDEX
go-criterion line; apex audit/QUESTIONS.md G7/M4). The three rules are portfolio conditions: the
answer is the same for every ticker, so they stop the cycle instead of filtering candidates.

  1. Drawdown: realised equity (starting balance + closed P&L of the canonical live sample) has
     fallen the book's limit or more from its peak (Book.drawdown_max: LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX, demo's own
     DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX since R225 a)  → "halt_m4_drawdown".
  2. Daily loss cap as a share of current equity (L0_PORTFOLIO_LOSS_CAP_MAX × broker equity); replaces
     the fixed-dollar cap  → "loss_cap" (the reason the dashboard and CHECKs already read).
  3. Expectancy: once L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT trades have closed since the book's count began, their mean
     return on notional below what one run in twenty of the book's own form falls under at that number of trades, read in
     26 years of tests (R239 b, 2026-12-24; *_EXPECTANCY_FLOOR)  → "halt_m4_expectancy".

And the last stop, read before them (R242 c, Niclas 2026-12-24: "242: c tar vi"): realised equity has fallen the book's
l0_portfolio_drawdown_guard_max (20 %) or more from the highest the account has had  → "drawdown_guard". No automatic lift moves
that highest; a person's does. Until 2026-12-27 it was counted from the starting balance, for each name in the chain, after L5: it
stood still while the account grew. It moved here with its new measure, which is phase 4b's M1 (R191 a).

Both books (R067 a, 2026-11-14; demo since 2026-11-21): the loss-cap share and the count are live's; each has its own
limit, floor and beginning of its count. Intended differences, from what each book can measure: live's equity and day P&L are the broker's (marked to market, net of
gains); demo's equity is its realised equity (positions at cost) and its day loss today's realised losses
(wallet._daily_realized_loss, the measure demo's cap read before). Live's expectancy counts in-session trades only;
demo has no signal_class, so every closed demo trade counts. A live halt mails; a demo halt does not, and the Friday
bundle names a week in which demo stood halted.

A halt holds until the condition clears; realised equity and closed trades only change by trading, so rules 1 and 3 do not
clear by waiting.

Lifted (R174 a, built 2026-12-07; vault raw/notes/2026-12/2026-12-03-apex-m4-reset-button-prep.md): rule 1 only, per book,
while it stands failed: by a person through POST /api/ops/m4-reset, or by lift_if_due after
L0_PORTFOLIO_HALT_M4_DRAWDOWN_DAYS sessions if nobody has (Niclas 2026-12-24: "Kan vi ställa in så den öppnar sig efter max
5 dagar då"). Either way it is one m4_resets row, and the book's newest is the drawdown's window start: its computed equity
is the new peak and only trades closed after it fold in. Rules 2 and 3 read the same rows as without it; an expectancy halt
clears only through a ruling. While the last stop stands nothing lifts itself: a person's row, whose rule is then "drawdown_guard",
begins both counts anew.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from itertools import pairwise

from loguru import logger

from backend.config import (
    DEMO_L0_PORTFOLIO_EXPECTANCY_SINCE_ENTRY,
    DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX,
    DEMO_L0_PORTFOLIO_HALT_M4_EXPECTANCY_FLOOR,
    L0_PORTFOLIO_HALT_M4_DRAWDOWN_DAYS,
    L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT,
    L0_PORTFOLIO_LOSS_CAP_MAX,
    LIVE_L0_PORTFOLIO_EXPECTANCY_SINCE_EXIT,
    LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX,
    LIVE_L0_PORTFOLIO_HALT_M4_EXPECTANCY_FLOOR,
)

HALT_GUARD = "drawdown_guard"
HALT_DRAWDOWN = "halt_m4_drawdown"
HALT_LOSS_CAP = "loss_cap"
HALT_EXPECTANCY = "halt_m4_expectancy"
REASONS = (HALT_GUARD, HALT_DRAWDOWN, HALT_LOSS_CAP, HALT_EXPECTANCY)
LIFTED_ITSELF = f"lifted by the system: {L0_PORTFOLIO_HALT_M4_DRAWDOWN_DAYS} sessions had passed and nobody had lifted it"


@dataclass(frozen=True)
class Book:
    name: str
    expectancy_floor: list        # rule 3: [trades, what the mean may not lie under], by number of trades
    counts: str                   # and the time of a trade that says whether it counts: when it closed, or when it was bought
    since: str                    # after this
    in_session_only: bool         # rule 3 counts only signal_class == "in_session" rows
    drawdown_max: float           # rule 1's limit


LIVE = Book("live", LIVE_L0_PORTFOLIO_HALT_M4_EXPECTANCY_FLOOR, "exited_at", LIVE_L0_PORTFOLIO_EXPECTANCY_SINCE_EXIT, True, LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX)
DEMO = Book("demo", DEMO_L0_PORTFOLIO_HALT_M4_EXPECTANCY_FLOOR, "timestamp", DEMO_L0_PORTFOLIO_EXPECTANCY_SINCE_ENTRY, False, DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX)
BOOKS = {b.name: b for b in (LIVE, DEMO)}


def _closed(rows: list[dict]) -> list[dict]:
    return sorted((r for r in rows if r.get("exit_price") is not None and r.get("exited_at")),
                  key=lambda r: r["exited_at"])


def _fold(rows: list[dict], starting_balance: float, reset: dict | None) -> Iterator[tuple[str | None, float, float]]:
    """(when, realised equity, its peak) from the window's start and after every trade closed in it, in exit order."""
    eq = peak = float(reset["equity"] if reset else starting_balance)
    yield None, eq, peak
    for r in _closed(rows):
        if reset is None or r["exited_at"] > reset["reset_at"]:
            eq += float(r.get("pnl") or 0.0)
            peak = max(peak, eq)
            yield r["exited_at"], eq, peak


def _fall(eq: float, peak: float) -> float:
    return (peak - eq) / peak if peak > 0 else 0.0


def realised_drawdown(rows: list[dict], starting_balance: float, reset: dict | None = None) -> dict:
    """Peak-to-current drawdown of realised equity (closed trades in exit order). With `reset` (an m4_resets row)
    the fold starts at its equity as the peak and reads only trades closed after its reset_at."""
    *_, (_, eq, peak) = _fold(rows, starting_balance, reset)
    return {"equity": round(eq, 2), "peak": round(peak, 2), "drawdown": _fall(eq, peak)}


def last_stop(rows: list[dict], starting_balance: float, limit: float, lifted: dict | None = None) -> dict:
    """How far realised equity stands under the highest the account has had, and whether that is the last stop. `lifted`: the newest
    m4_resets row a person lifted it with, from which the highest is counted anew; no other row moves it (R242 c)."""
    dd = realised_drawdown(rows, starting_balance, lifted)
    return {**dd, "max": limit, "failed": dd["drawdown"] >= limit}


def failed_since(rows: list[dict], starting_balance: float, limit: float, reset: dict | None = None) -> str | None:
    """The exit that began the time rule 1 has now stood failed without a break; None while it passes."""
    since = None
    for at, eq, peak in _fold(rows, starting_balance, reset):
        since = (since or at) if _fall(eq, peak) >= limit else None
    return since


def lifts_itself_on(since: str) -> date:
    """The New York day a halt that began with the exit at `since` is lifted by the system: L0_PORTFOLIO_HALT_M4_DRAWDOWN_DAYS sessions
    have then passed without a purchase, the day of the exit the first of them."""
    from backend.market_calendar import NY, session_after
    return session_after(datetime.fromisoformat(since).astimezone(NY).date(), L0_PORTFOLIO_HALT_M4_DRAWDOWN_DAYS)


def l0_portfolio_loss_cap_max(equity: float) -> float:
    return float(equity) * L0_PORTFOLIO_LOSS_CAP_MAX


def floor_at(floor: list, n: int) -> float:
    """What the mean of `n` trades may not lie under: the straight line between the two numbers of trades it was read at; the first row's
    before them and the last row's after."""
    if n <= floor[0][0]:
        return floor[0][1]
    for (a, x), (b, y) in pairwise(floor):
        if n <= b:
            return x + (y - x) * (n - a) / (b - a)
    return floor[-1][1]


def expectancy(rows: list[dict], book: Book = LIVE) -> dict:
    """The trades closed since the book's count began (live: in-session only), the newest of them up to as many as the floor was read on:
    their mean return on notional, and the floor at that number."""
    counted = [r for r in _closed(rows) if (not book.in_session_only or r.get("signal_class") == "in_session")
               and str(r.get(book.counts) or "") > book.since and r.get("notional")]
    x = [float(r["pnl"] or 0.0) / float(r["notional"]) for r in counted][-book.expectancy_floor[-1][0]:]
    bound = floor_at(book.expectancy_floor, len(x))
    mean = sum(x) / len(x) if x else None
    n_min = L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT
    return {"n": len(counted), "needed": n_min, "mean": mean, "lower_bound": bound,
            "breached": len(x) >= n_min and mean is not None and mean < bound}


def evaluate(acct: dict, rows: list[dict], starting_balance: float, book: Book = LIVE,
             reset: dict | None = None, *, guard_max: float, guard_lifted: dict | None = None) -> dict:
    """The L0 verdict for one cycle: reason (None = pass), the effective dollar cap, and the evidence. `reset`
    moves rule 1's window only (R174 a); `guard_max` is the book's own last stop, `guard_lifted` the newest row a person lifted it with."""
    guard = last_stop(rows, starting_balance, guard_max, guard_lifted)
    dd = realised_drawdown(rows, starting_balance, reset)
    cap = l0_portfolio_loss_cap_max(acct["equity"])
    day_loss = abs(min(float(acct["day_pnl"]), 0.0))
    exp = expectancy(rows, book)
    reason = None
    if guard["failed"]:
        reason = HALT_GUARD
    elif dd["drawdown"] >= book.drawdown_max:
        reason = HALT_DRAWDOWN
    elif day_loss >= cap:
        reason = HALT_LOSS_CAP
    elif exp["breached"]:
        reason = HALT_EXPECTANCY
    return {"reason": reason, "l0_portfolio_loss_cap_max": round(cap, 2), "day_loss": round(day_loss, 2),
            "guard": guard, "drawdown": dd, "expectancy": exp, "book": book.name,
            "reset": {"id": reset["id"], "reset_at": reset["reset_at"]} if reset else None}


def evaluate_live(acct: dict, starting_balance: float, guard_max: float) -> dict:
    """The live verdict with the newest live reset: the one call the live gate and the dashboard both make, so they
    cannot disagree after a reset."""
    from backend.db import latest_guard_lift, latest_m4_reset, live_sample_rows
    return evaluate(acct, live_sample_rows(), starting_balance, LIVE, latest_m4_reset("live"), guard_max=guard_max, guard_lifted=latest_guard_lift("live"))


def evaluate_demo(starting_balance: float, guard_max: float) -> dict:
    """The demo book's verdict: realised equity as equity, today's realised losses as the day loss, and the window
    from DEMO_L0_PORTFOLIO_M4_SINCE for the drawdown (starting from the equity the window opened at) and rule 3."""
    from backend.config import DEMO_L0_PORTFOLIO_M4_SINCE
    from backend.db import demo_m4_rows, latest_guard_lift, latest_m4_reset
    from backend.wallet import _daily_realized_loss
    rows, pnl_before, pnl_all = demo_m4_rows(DEMO_L0_PORTFOLIO_M4_SINCE)
    acct = {"equity": float(starting_balance) + pnl_all, "day_pnl": -_daily_realized_loss()}
    return evaluate(acct, rows, float(starting_balance) + pnl_before, DEMO, latest_m4_reset("demo"), guard_max=guard_max, guard_lifted=latest_guard_lift("demo"))


def rule_verdicts(v: dict) -> dict[str, str]:
    """Each M4 rule's verdict for the cycle, by its identifier (lock_codes.put maps it to L0's rule): every rule
    runs every cycle; expectancy is no_data until its sample reaches L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT
    (lock labels phase 2)."""
    from backend.gate.lock_codes import FAIL, NO_DATA, PASS
    exp = v["expectancy"]
    return {
        HALT_GUARD:      FAIL if v["guard"]["failed"] else PASS,
        HALT_DRAWDOWN:   FAIL if v["drawdown"]["drawdown"] >= BOOKS[v["book"]].drawdown_max else PASS,
        HALT_LOSS_CAP:   FAIL if v["day_loss"] >= v["l0_portfolio_loss_cap_max"] else PASS,
        HALT_EXPECTANCY: FAIL if exp["breached"] else NO_DATA if exp["n"] < exp["needed"] else PASS,
    }


def lift_if_due(book: str, today: date | None = None) -> dict | None:
    """A halt by rule 1 that nobody has lifted is lifted when its time is out, as the button does it: one m4_resets row, whose reason says
    that no person did it. Each book's runner calls it before it reads the rules. Returns the row, None when nothing was due. When it
    cannot be told (no calendar, no book's file) the halt stands and the log says so."""
    from backend.code_identity import serving
    from backend.db import insert_m4_reset
    from backend.market_calendar import NY
    try:
        now = rule1_now(book)
    except Exception as e:  # noqa: BLE001 — a halt that stands is safe, a gate that falls here is not
        logger.error(f"M4 ({book}): whether a halt is to be lifted could not be told, so it stands — {type(e).__name__}: {e}")
        return None
    if now["lifts_itself_on"] is None or (today or datetime.now(NY).date()) < date.fromisoformat(now["lifts_itself_on"]):
        return None                                                  # nothing stands, its time is not out, or the last stop stands
    dd, ident = now["drawdown"], serving()
    rec = insert_m4_reset(book, now["rule"], dd["equity"], dd["peak"], dd["drawdown"], LIFTED_ITSELF, ident["commit"] or "unknown", bool(ident["dirty"]))
    logger.warning(f"M4 ({book}): the halt that began {now['failed_since']} is lifted by itself; rule 1 restarts at equity ${dd['equity']:,.2f} "
                   f"(peak was ${dd['peak']:,.2f}, drawdown {dd['drawdown']:.2%})")
    return rec


def rule1_now(book: str) -> dict:
    """Rule 1 and the last stop for `book` as the gate would read them now, with the newest reset, and the day a halt lifts itself. No
    broker call: both read realised rows and the starting balance only. Read by the M4 reset routes (R174 a) and lift_if_due."""
    from backend.db import demo_m4_rows, latest_guard_lift, latest_m4_reset, live_sample_rows
    if book == "live":
        from backend.live_config import get_live_config
        cfg = get_live_config()
        rows, start = live_sample_rows(), float(cfg["starting_balance"])
    elif book == "demo":
        from backend.config import DEMO_L0_PORTFOLIO_M4_SINCE
        from backend.demo_config import get_demo_config
        cfg = get_demo_config()
        rows, pnl_before, _ = demo_m4_rows(DEMO_L0_PORTFOLIO_M4_SINCE)
        start = float(cfg["starting_balance"]) + pnl_before
    else:
        raise ValueError(f"unknown book {book!r}")
    reset = latest_m4_reset(book)
    dd = realised_drawdown(rows, start, reset)
    guard = last_stop(rows, start, float(cfg["l0_portfolio_drawdown_guard_max"]), latest_guard_lift(book))
    limit = BOOKS[book].drawdown_max
    since = failed_since(rows, start, limit, reset)
    return {"book": book, "rule": HALT_DRAWDOWN, "drawdown": dd, "max": limit,
            "failed": dd["drawdown"] >= limit, "reset": reset, "failed_since": since,
            "lifts_itself_on": lifts_itself_on(since).isoformat() if since and not guard["failed"] else None,
            "guard": {**guard, "room": guard["max"] - guard["drawdown"], "basis": "realised equity against the highest the account has had"}}
