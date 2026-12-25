"""S23's engine option (vault 2026-11-10-apex-s23-add-to-held-card.md): a held name that is a candidate again is bought once more.
Off by default: every existing unit unchanged. Run on the parity test's synthetic prices."""
import inspect

import pytest

from backend.backtest import engine_fast
from tests.test_engine_flag_off_parity import END, RUN_KW, START, synthetic_precomputed

PRE = synthetic_precomputed()
CAP = engine_fast.HISTORICAL_DEMO_MAX_POSITION_SIZE


def run(**x):
    return engine_fast.run(START.isoformat(), END.isoformat(), precomputed=PRE, **{**RUN_KW, **x})


def adds(log: list[dict]) -> list[tuple[dict, dict]]:
    """(first trade, the one added while it was open), from the log alone."""
    out = []
    for a in log:
        for f in log:
            if f["ticker"] == a["ticker"] and f["entry_date"] < a["entry_date"] and (a["entry_date"] < f["exit_date"] or f["exit_reason"] == "END_OF_BACKTEST"):
                out.append((f, a))
    return out


def test_off_by_default_and_a_limit_of_none_is_the_engine_as_before():
    p = inspect.signature(engine_fast.run).parameters
    assert p["add_to_held"].default is None and p["add_limit"].default == 1
    base = run()
    assert adds(base["trade_log"]) == []
    for side in ("up", "down"):
        assert run(add_to_held=side, add_limit=0)["trade_log"] == base["trade_log"]
    with pytest.raises(ValueError, match="'up', 'down' or None"):
        run(add_to_held="both")


@pytest.mark.parametrize("side", ["up", "down"])
def test_an_add_is_a_later_trade_on_its_side_once_a_position_and_under_the_cap(side):
    kw = {"size_fixed": CAP / 3}                                                   # room under the cap for a second trade
    got = adds(run(add_to_held=side, **kw)["trade_log"])
    assert got, "the synthetic prices give no add: the option is not wired"
    for f, a in got:
        assert (a["entry_price"] > f["entry_price"]) == (side == "up")
        assert f["amount"] + a["amount"] <= CAP * 10_500                            # of the account at cost, 10,000 at the start
    firsts = [(f["ticker"], f["entry_date"]) for f, _ in got]
    assert len(firsts) == len(set(firsts))                                         # one add a position


def test_an_add_takes_no_place():
    """Two places: with the add counted as a trade a third name would meet the full book's raised bar earlier."""
    first, second = ({"ticker": t, "entry_date": "2025-03-03", "entry_price": 10.0, "amount": 1.0} for t in ("AAA", "BBA"))
    added = {**first, "entry_date": "2025-03-05", "add": True}
    book = [first, second, added]
    assert len({t["ticker"] for t in book}) == 2
    pick = engine_fast.trade_to_add_to
    assert pick(book, "AAA", "2025-03-06", 11.0, "up", 2) is first and pick(book, "AAA", "2025-03-06", 11.0, "down", 2) is None
    assert pick([{**first, "adds": 1}], "AAA", "2025-03-06", 11.0, "up", 1) is None                      # one add a position
    assert pick([first], "AAA", "2025-03-03", 11.0, "up", 1) is None and pick([added], "AAA", "2025-03-06", 11.0, "up", 1) is None
    assert pick([first], "AAA", "2025-03-06", 11.0, None, 1) is None and pick([first], "AAA", "2025-03-06", None, "up", 1) is None
    src = inspect.getsource(engine_fast.run)
    assert 'len(open_tickers), max_pos' in src and 'len(open_trades), max_pos' not in src
