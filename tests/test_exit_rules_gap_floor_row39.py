"""PRODUCTION_GAP row 39 (fixed 2026-12-07): a slipped stop fill never leaves the bar. R7's gap fill is the open less
0.5 %; on a bar whose low sits above that, the engine booked a price that never traded. Live's market sell fills inside
the day's range."""
import pytest

from backend.backtest.exit_rules import STOP_SLIP_GAP_PCT, Bar, check_intraday_bracket

TRADE = {"entry_price": 100.0, "peak_price": 100.0}


def test_a_gap_fill_below_the_low_is_floored_at_the_low():
    # Fails on the parent: 92.0 x 0.995 = 91.54, under the low of 91.8.
    bar = Bar(open=92.0, high=92.5, low=91.8, close=92.0)
    fill, reason, _ = check_intraday_bracket(TRADE, bar, 0.06, 0.06)
    assert reason == "SL" and fill == pytest.approx(91.8)


def test_a_gap_fill_inside_the_bar_keeps_the_slip():
    bar = Bar(open=92.0, high=92.5, low=91.0, close=92.0)
    assert check_intraday_bracket(TRADE, bar, 0.06, 0.06)[0] == pytest.approx(92.0 * (1 - STOP_SLIP_GAP_PCT))


def test_an_intraday_fill_is_floored_too():
    # Fails on the parent: the stop at 94 less 2 % slip is 92.12, under the low of 93.9.
    bar = Bar(open=99.0, high=99.5, low=93.9, close=95.0)
    fill, _, _ = check_intraday_bracket(TRADE, bar, 0.06, 0.06, stop_slip=(0.02, 0.005))
    assert fill == pytest.approx(93.9)


def test_the_revert_is_the_unfloored_fill():
    bar = Bar(open=92.0, high=92.5, low=91.8, close=92.0)
    fill, _, _ = check_intraday_bracket(TRADE, bar, 0.06, 0.06, fill_floor_low=False)
    assert fill == pytest.approx(92.0 * (1 - STOP_SLIP_GAP_PCT))

