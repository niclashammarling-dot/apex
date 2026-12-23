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
  3. Expectancy: once L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT in-session trades have closed after the
     reference was frozen, their mean return on notional below the reference's one-sided 95 % lower bound
     → "halt_m4_expectancy".

Both books (R067 a, 2026-11-14; demo since 2026-11-21): the shares and the count are live's; demo reads its own
window and frozen reference (DEMO_L0_PORTFOLIO_M4_SINCE, DEMO_L0_PORTFOLIO_HALT_M4_EXPECTANCY_REF; R127 a). Intended
differences, from what each book can measure: live's equity and day P&L are the broker's (marked to market, net of
gains); demo's equity is its realised equity (positions at cost) and its day loss today's realised losses
(wallet._daily_realized_loss, the measure demo's cap read before). Live's expectancy counts in-session trades only;
demo has no signal_class, so every closed demo trade counts. A live halt mails; a demo halt does not, and the Friday
bundle names a week in which demo stood halted.

A halt holds until the condition clears (rules 1 and 3 do not clear on their own: realised equity
and closed trades only change by trading) — resetting is a human decision, by design.

Reset (R174 a, built 2026-12-07; vault raw/notes/2026-12/2026-12-03-apex-m4-reset-button-prep.md): a human resets
rule 1 only, per book, through POST /api/ops/m4-reset, while rule 1 stands failed. The book's newest m4_resets row
is the drawdown's window start: its computed equity is the new peak and only trades closed after it fold in. Rules 2
and 3 read the same rows as without a reset; an expectancy halt clears only through a new frozen reference with its
own ruling. The 20 % drawdown guard (chain.py, from the starting balance) is not lifted by a reset.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from backend.config import (
    DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX,
    DEMO_L0_PORTFOLIO_HALT_M4_EXPECTANCY_REF,
    L0_PORTFOLIO_LOSS_CAP_MAX,
    LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX,
    L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT,
    LIVE_L0_PORTFOLIO_HALT_M4_EXPECTANCY_REF,
)

HALT_DRAWDOWN = "halt_m4_drawdown"
HALT_LOSS_CAP = "loss_cap"
HALT_EXPECTANCY = "halt_m4_expectancy"
REASONS = (HALT_DRAWDOWN, HALT_LOSS_CAP, HALT_EXPECTANCY)


@dataclass(frozen=True)
class Book:
    name: str
    expectancy_ref: dict          # the frozen reference rule 3 compares against
    in_session_only: bool         # rule 3 counts only signal_class == "in_session" rows
    drawdown_max: float           # rule 1's limit


LIVE = Book("live", LIVE_L0_PORTFOLIO_HALT_M4_EXPECTANCY_REF, True, LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX)
DEMO = Book("demo", DEMO_L0_PORTFOLIO_HALT_M4_EXPECTANCY_REF, False, DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX)
BOOKS = {b.name: b for b in (LIVE, DEMO)}


def _closed(rows: list[dict]) -> list[dict]:
    return sorted((r for r in rows if r.get("exit_price") is not None and r.get("exited_at")),
                  key=lambda r: r["exited_at"])


def realised_drawdown(rows: list[dict], starting_balance: float, reset: dict | None = None) -> dict:
    """Peak-to-current drawdown of realised equity (closed trades in exit order). With `reset` (an m4_resets row)
    the fold starts at its equity as the peak and reads only trades closed after its reset_at."""
    closed = _closed(rows)
    if reset:
        eq = peak = float(reset["equity"])
        closed = [r for r in closed if r["exited_at"] > reset["reset_at"]]
    else:
        eq = peak = float(starting_balance)
    for r in closed:
        eq += float(r.get("pnl") or 0.0)
        peak = max(peak, eq)
    dd = (peak - eq) / peak if peak > 0 else 0.0
    return {"equity": round(eq, 2), "peak": round(peak, 2), "drawdown": dd}


def l0_portfolio_loss_cap_max(equity: float) -> float:
    return float(equity) * L0_PORTFOLIO_LOSS_CAP_MAX


def expectancy(rows: list[dict], book: Book = LIVE) -> dict:
    """Trades closed after the book's frozen reference (live: in-session only), their mean return on notional,
    and the bound."""
    ref = book.expectancy_ref
    after = [r for r in _closed(rows) if (not book.in_session_only or r.get("signal_class") == "in_session")
             and r["exited_at"] > ref["frozen_after_exit"] and r.get("notional")]
    x = [float(r["pnl"] or 0.0) / float(r["notional"]) for r in after]
    bound = ref["mean"] - 1.645 * ref["sd"] / math.sqrt(ref["n"])
    mean = sum(x) / len(x) if x else None
    n_min = L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT
    return {"n": len(x), "needed": n_min, "mean": mean, "lower_bound": bound,
            "breached": len(x) >= n_min and mean is not None and mean < bound}


def evaluate(acct: dict, rows: list[dict], starting_balance: float, book: Book = LIVE,
             reset: dict | None = None) -> dict:
    """The L0 verdict for one cycle: reason (None = pass), the effective dollar cap, and the evidence. `reset`
    moves rule 1's window only (R174 a)."""
    dd = realised_drawdown(rows, starting_balance, reset)
    cap = l0_portfolio_loss_cap_max(acct["equity"])
    day_loss = abs(min(float(acct["day_pnl"]), 0.0))
    exp = expectancy(rows, book)
    reason = None
    if dd["drawdown"] >= book.drawdown_max:
        reason = HALT_DRAWDOWN
    elif day_loss >= cap:
        reason = HALT_LOSS_CAP
    elif exp["breached"]:
        reason = HALT_EXPECTANCY
    return {"reason": reason, "l0_portfolio_loss_cap_max": round(cap, 2), "day_loss": round(day_loss, 2),
            "drawdown": dd, "expectancy": exp, "book": book.name,
            "reset": {"id": reset["id"], "reset_at": reset["reset_at"]} if reset else None}


def evaluate_live(acct: dict, starting_balance: float) -> dict:
    """The live verdict with the newest live reset: the one call the live gate and the dashboard both make, so they
    cannot disagree after a reset."""
    from backend.db import latest_m4_reset, live_sample_rows
    return evaluate(acct, live_sample_rows(), starting_balance, LIVE, latest_m4_reset("live"))


def evaluate_demo(starting_balance: float) -> dict:
    """The demo book's verdict: realised equity as equity, today's realised losses as the day loss, and the window
    from DEMO_L0_PORTFOLIO_M4_SINCE for the drawdown (starting from the equity the window opened at) and rule 3."""
    from backend.config import DEMO_L0_PORTFOLIO_M4_SINCE
    from backend.db import demo_m4_rows, latest_m4_reset
    from backend.wallet import _daily_realized_loss
    rows, pnl_before, pnl_all = demo_m4_rows(DEMO_L0_PORTFOLIO_M4_SINCE)
    acct = {"equity": float(starting_balance) + pnl_all, "day_pnl": -_daily_realized_loss()}
    return evaluate(acct, rows, float(starting_balance) + pnl_before, DEMO, latest_m4_reset("demo"))


def rule_verdicts(v: dict) -> dict[str, str]:
    """Each M4 rule's verdict for the cycle, by its identifier (lock_codes.put maps it to L0's rule): every rule
    runs every cycle; expectancy is no_data until its sample reaches L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT
    (lock labels phase 2)."""
    from backend.gate.lock_codes import FAIL, NO_DATA, PASS
    exp = v["expectancy"]
    return {
        HALT_DRAWDOWN:   FAIL if v["drawdown"]["drawdown"] >= BOOKS[v["book"]].drawdown_max else PASS,
        HALT_LOSS_CAP:   FAIL if v["day_loss"] >= v["l0_portfolio_loss_cap_max"] else PASS,
        HALT_EXPECTANCY: FAIL if exp["breached"] else NO_DATA if exp["n"] < exp["needed"] else PASS,
    }


def rule1_now(book: str) -> dict:
    """Rule 1 for `book` as the gate would read it now, with its newest reset, and the 20 % guard's room. No broker
    call: rule 1 reads realised rows and the starting balance only. Read by the M4 reset routes (R174 a)."""
    from backend.db import demo_m4_rows, latest_m4_reset, live_sample_rows
    if book == "live":
        from backend.live_config import get_live_config
        cfg = get_live_config()
        rows, start = live_sample_rows(), float(cfg["starting_balance"])
        base = start
    elif book == "demo":
        from backend.config import DEMO_L0_PORTFOLIO_M4_SINCE
        from backend.demo_config import get_demo_config
        cfg = get_demo_config()
        rows, pnl_before, _ = demo_m4_rows(DEMO_L0_PORTFOLIO_M4_SINCE)
        base = float(cfg["starting_balance"])
        start = base + pnl_before
    else:
        raise ValueError(f"unknown book {book!r}")
    reset = latest_m4_reset(book)
    dd = realised_drawdown(rows, start, reset)
    guard_max = float(cfg["l0_portfolio_drawdown_guard_max"])
    guard_dd = (base - dd["equity"]) / base if base > 0 else 0.0
    limit = BOOKS[book].drawdown_max
    return {"book": book, "rule": HALT_DRAWDOWN, "drawdown": dd, "max": limit,
            "failed": dd["drawdown"] >= limit, "reset": reset,
            "guard": {"max": guard_max, "drawdown": round(guard_dd, 4), "room": round(guard_max - guard_dd, 4),
                      "basis": "realised equity against the starting balance (the gate reads the wallet balance)"}}
