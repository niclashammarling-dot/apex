"""L0's M4 drawdown halt modelled in the fast engine (Niclas 2026-12-20: "Därför behöver stoppet modelleras i
motorn … Gör så"). Off by default: every existing unit and its key unchanged. On: no new entry while realised equity
(start + closed P&L) is the share or more under its peak, as l0_portfolio.realised_drawdown; open trades keep running."""
import inspect

from backend.backtest import engine_fast
from tests.test_engine_flag_off_parity import END, RUN_KW, START, synthetic_precomputed

PRE = synthetic_precomputed()


def run(**x):
    return engine_fast.run(START.isoformat(), END.isoformat(), precomputed=PRE, **{**RUN_KW, **x})


def test_off_by_default_and_identical_to_the_engine_before():
    p = inspect.signature(engine_fast.run).parameters
    assert p["l0_portfolio_halt_m4_drawdown"].default is None and p["m4_reset_sessions"].default is None
    base = run()
    assert "m4" not in base
    assert run(l0_portfolio_halt_m4_drawdown=1.0)["trade_log"] == base["trade_log"]   # a line never reached


def test_a_reached_line_stops_entries_and_reports_the_halt():
    base = run()
    assert base["total_trades"] > 0
    halted = run(l0_portfolio_halt_m4_drawdown=1e-9)       # any realised loss halts
    m4 = halted["m4"]
    first_loss_exit = min(t["exit_date"] for t in base["trade_log"] if t["pnl"] < 0)
    assert m4["halts"]
    h = m4["halts"][0]
    assert h["start"] >= first_loss_exit                   # exits are booked before entries on the same day
    assert [t for t in halted["trade_log"] if t["entry_date"] >= h["start"]
            and (h["end"] is None or t["entry_date"] < h["end"])] == []   # nothing opened while halted
    assert m4["halted_sessions"] == sum(x["sessions"] for x in m4["halts"]) > 0
    assert halted["total_trades"] < base["total_trades"]   # positive control: the halt changed the path


def test_a_reset_lifts_the_halt_after_the_named_sessions():
    never = run(l0_portfolio_halt_m4_drawdown=1e-9)
    reset = run(l0_portfolio_halt_m4_drawdown=1e-9, m4_reset_sessions=3)
    assert reset["m4"]["reset_sessions"] == 3
    assert any(h["reset"] for h in reset["m4"]["halts"])
    assert reset["total_trades"] > never["total_trades"]
