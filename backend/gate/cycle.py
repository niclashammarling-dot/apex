"""
One gate cycle, recorded whether or not it writes a gate row (2026-10-04).

Coverage counted cycles from gate rows, and a cycle with no L3 SCORE candidates,
every candidate skipped, or a live halt writes none: quiet days read as
outages (CHECK 80, 85), a quiet second scheduler left no fingerprint (CHECK
83). Every cycle now goes through run_recorded(), from the scheduler and from
the manual /gate/run endpoints alike, and gets a gate_cycles row with its
trigger, so readers count scheduler cycles only.

The runner receives the GateCycle: its started_at is the cycle_started_at on
every gate row the cycle writes (one clock for both sources, so a cycle cannot
count twice), and the runner sets .reason at each exit. run()'s return value
is unchanged — the manual endpoints and tests consume it.

Reasons: no_candidates, no_fresh_candidates, all_skipped, all_excluded, evaluated,
evaluated_some_raised, all_raised; live adds disabled, halt_unreconciled,
broker_unreachable, account_blocked, halt_data_quality, loss_cap (L0, a share of
equity since 2026-10-24), halt_m4_drawdown, halt_m4_expectancy, drawdown_guard (L0 Portfolio, backend/gate/l0_portfolio.py; both books).
busy (2026-10-31, Finding 2): another live gate run held the runner's lock, nothing was placed.
demo adds data_unreachable (2026-11-14): its data host refused the pre-flight connection, nothing was evaluated; and, in a book
without a score bar, book_full (every place taken, nobody asked) and order_unavailable (no order could be given, nobody asked; the cause is in the walk).
A runner that exits without setting one records None.

stale_excluded (Finding 1, 2026-10-10): distinct tickers refused by the session
bound this cycle (get_l3_score_candidates stale_out), main and pre-rotation
candidates together. no_fresh_candidates = every would-be candidate was refused, at least one of them as late; where the only names
over the bar are outside the book's universe nobody was a candidate, and the cycle ends no_candidates (2026-12-27).
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from loguru import logger


@dataclass
class GateCycle:
    job: str
    trigger: str
    started_at: str
    reason: str | None = None
    stale_excluded: int | None = None
    held_at_start: int | None = None                  # the serial phase's open count at its start (2026-11-07, Job 1)
    l2_risk_max_positions_count: int | None = None    # the cap in force for this cycle
    l3_refused: dict[str, int] | None = None          # tickers under their sector's bar, per sector (4b M6)
    walk: dict | None = None                          # a book without a bar: how far down its order it asked (gate_runner._walk)

    @classmethod
    def unrecorded(cls) -> "GateCycle":
        """A runner called directly (tests): same clock, no row."""
        return cls("unrecorded", "direct", datetime.now(timezone.utc).isoformat())


def evaluated_reason(n_candidates: int, n_evaluated: int) -> str:
    if n_evaluated == 0:
        return "all_raised"
    return "evaluated" if n_evaluated == n_candidates else "evaluated_some_raised"


def run_recorded(job: str, trigger: str, run: Callable[..., list]) -> list:
    """Run one gate cycle between gate_cycles stamps; returns run()'s results.

    A stamp failure is logged and never stops the cycle; the cycle's own
    exception is recorded as the outcome and re-raised.
    """
    from backend.db import finish_gate_cycle, insert_gate_cycle

    cycle = GateCycle(job, trigger, datetime.now(timezone.utc).isoformat())
    cycle_id = None
    try:
        cycle_id = insert_gate_cycle(job, trigger, cycle.started_at)
    except Exception as e:
        logger.warning(f"gate_cycles start failed for {job}: {e!r}")

    def _finish(outcome: str) -> None:
        if cycle_id is None:
            return
        try:
            finish_gate_cycle(cycle_id, outcome, cycle.reason, cycle.stale_excluded,
                              cycle.held_at_start, cycle.l2_risk_max_positions_count, cycle.l3_refused, cycle.walk)
        except Exception as e:
            logger.warning(f"gate_cycles finish failed for {job}: {e!r}")

    try:
        results = run(cycle=cycle)
    except Exception as e:
        _finish(f"error: {e!r}"[:300])
        if trigger == "scheduler":
            _mail_first_raise(job, cycle_id, cycle.started_at, e)
        raise
    _finish("ok")
    return results


def _mail_first_raise(job: str, cycle_id: int | None, started_at: str, err: Exception) -> None:
    """Mail the first scheduled raise of the book's UTC day (2026-12-07; CHECK 105 only read raises at the evening
    audit). The latch is gate_cycles itself: an earlier raise of the job today means it has mailed. An unreadable
    latch mails anyway, saying so (fail loud: a duplicate mail is cheaper than a missed one). Never raises: the
    cycle's own exception is what the scheduler must see."""
    from backend.alerts import alert_gate_cycle_raised
    from backend.db import earlier_cycle_errors
    book = "live" if job == "run_live_gate" else "demo"
    note = ""
    try:
        if earlier_cycle_errors(job, started_at[:10], cycle_id):
            return
    except Exception as e:
        logger.warning(f"first-raise latch for {job} unreadable ({type(e).__name__}: {e}); mailing anyway")
        note = f"\n\nThe one-a-day latch could not be read ({type(e).__name__}: {e}); this may repeat."
    try:
        alert_gate_cycle_raised(book, job, f"{type(err).__name__}: {err}"[:600], started_at, note)
    except Exception as e:
        logger.error(f"first-raise mail for {job} failed: {type(e).__name__}: {e}")


def record_refused(cycle: GateCycle, refused: list[dict], admitted: set[str] = frozenset()) -> None:
    """L3 SCORE's threshold stops of the cycle, counted per sector for its gate_cycles row (lock labels phase 4b M6,
    R193 a): the tickers the candidate query found under their bar, less those the pre-rotation path then let in at its
    lower bar (`admitted`), so a ticker is counted once and never both stopped and evaluated."""
    out: dict[str, int] = {}
    for sector in (r["sector"] or "" for r in refused if r["ticker"] not in admitted):
        out[sector] = out.get(sector, 0) + 1
    cycle.l3_refused = out


def record_stale(cycle: GateCycle, stale: list[dict], runner: str, start: int = 0) -> None:
    """Count the cycle's tickers refused by the session bound and log stale[start:] with their reasons.
    A refusal for staleness logs its own label, never silence (Finding 1). NOT_IN_UNIVERSE (a ticker outside the
    tradable universe, an excluded sector's included since 2026-11-28) is logged with its label and not counted:
    stale_excluded is the session bound's count, as the module docstring defines it, and CHECK 87 reads it so."""
    from backend.gate.freshness import NOT_IN_UNIVERSE
    cycle.stale_excluded = len({s["ticker"] for s in stale if s.get("reason") != NOT_IN_UNIVERSE})
    new = stale[start:]
    if not new:
        return
    by_reason: dict[str, set[str]] = {}
    for s in new:
        by_reason.setdefault(s["reason"], set()).add(s["ticker"])
    detail = "; ".join(f"{r}: {', '.join(sorted(t))}" for r, t in sorted(by_reason.items()))
    logger.info(f"{runner}: skipped-for-staleness {len({s['ticker'] for s in new})} "
                f"candidate(s) — {detail}")
