"""PRODUCTION_GAP row 37 (R178 b, fixed 2026-12-07): engine_fast's sector cap reads exposure over the starting balance,
as live does, not over the cash left after open positions. The cash denominator shrinks as positions open, so the cap
bound earlier than live's. Synthetic fixture (tests/test_engine_flag_off_parity's 12-ticker frame), no download."""
import math
from collections import defaultdict

import pytest

import backend.backtest.engine_fast as ef
from tests.test_engine_flag_off_parity import END, RUN_KW, START, synthetic_precomputed

CAP = 0.15


def _run(**x):
    kw = {k: v for k, v in RUN_KW.items() if k != "exposure_on_start"}
    return ef.run(START.isoformat(), END.isoformat(), precomputed=_PRE, l2_risk_sector_cap_max=CAP, **kw, **x)


_PRE = synthetic_precomputed()


@pytest.fixture(scope="module")
def fixed():
    return _run()


def _replay(log: list[dict], initial: float = 10_000.0) -> list[tuple[float, float]]:
    """Per entry, in the engine's order (exits first each day, then entries by score): the sector's open amount with
    this entry, over the starting balance and over the day's cash after exits. The parent's ratio (opening exposure
    over that day's cash, each later entry over the cash left then) is at least the second, so the parent admits no
    entry whose second figure passes the cap."""
    cash, held, out = initial, defaultdict(list), []
    days = sorted({t["entry_date"] for t in log} | {t["exit_date"] for t in log})
    for d in days:
        for t in log:
            if t["exit_date"] == d and t["exit_reason"] != "END_OF_BACKTEST":
                cash += t["amount"] + t["pnl"]
                held[t["sector"]].remove(t["amount"])
        day_cash = cash
        for t in sorted((t for t in log if t["entry_date"] == d), key=lambda t: -t["signal_score"]):
            open_amt = sum(held[t["sector"]]) + t["amount"]
            out.append((open_amt / initial, open_amt / day_cash))
            cash -= t["amount"]
            held[t["sector"]].append(t["amount"])
    return out


def test_every_entry_is_within_the_cap_over_the_starting_balance(fixed):
    assert fixed["total_trades"] > 10
    assert all(over_start <= CAP + 1e-9 for over_start, _ in _replay(fixed["trade_log"]))


def test_the_fix_admits_entries_the_cash_denominator_refused(fixed):
    # Fails on the parent: over the day's cash, no entry it admits exceeds the cap.
    assert any(over_cash > CAP + 1e-9 for _, over_cash in _replay(fixed["trade_log"]))


def test_the_revert_is_the_cash_denominator(fixed):
    reverted = _run(exposure_on_start=False)
    assert all(over_cash <= CAP + 1e-9 for _, over_cash in _replay(reverted["trade_log"]))
    assert not math.isclose(fixed["final_balance"], reverted["final_balance"])
