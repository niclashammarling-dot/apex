"""Every function stands in the layer it acts in (Niclas 2026-12-16; vault raw/notes/2026-12/2026-12-22-apex-functions-placed-in-layers-scope.md).

Until 2026-12-25 only checks, tests, gaps and numbers had a layer; a finding in a file said nothing of where its mend lies, and a change
nothing of which layer it worked in."""
import json

import pytest

from tests.coverage import layers
from tests.coverage import ratchet as r

RULES = layers.load()
FUNCS = r.defined()


def test_every_function_is_placed_and_every_line_places_one():
    unplaced, unused = layers.misses(FUNCS, RULES)
    assert unplaced == [], f"no line of tests/coverage/layers.txt places: {unplaced[:10]}"
    assert unused == [], f"line(s) of tests/coverage/layers.txt that place nothing: {unused}"


def test_an_unplaced_function_and_an_empty_line_are_found():
    planted = {**FUNCS, ("newdir/a.py", "f"): None}
    assert layers.misses(planted, RULES)[0] == [("newdir/a.py", "f")]
    assert layers.misses(FUNCS, [*RULES, ("Q-SIG", "backend/gone.py")])[1] == ["Q-SIG backend/gone.py"]


@pytest.mark.parametrize("file, function, layer", [
    ("backend/wallet.py", "check_exits", "Q-EXE"), ("backend/db.py", "close_trade", "Q-OPS"), ("backend/db_gate.py", "get_recently_failed_tickers", "Q-EXE"),
    ("backend/db_gate.py", "get_l3_score_candidates.<locals>.refuse", "Q-SIG"), ("backend/db_market.py", "insert_price_poll", "Q-OPS"), ("backend/db_schema.py", "init_db", "Q-OPS"),
    ("backend/gate/gate_runner.py", "run", "Q-OPS"), ("backend/gate/gate_runner.py", "_execute", "Q-EXE"), ("backend/gate/gate_runner.py", "_ask", "Q-SIG"),
    ("backend/gate/freshness.py", "stale_reason", "Q-OPS"), ("backend/gate/l5_positioning.py", "evaluate", "Q-SIG"), ("backend/data/daily_bars.py", "bars", "Q-OPS"), ("backend/brokers/alpaca.py", "place_bracket_order", "Q-OPS"),
    ("backend/protection_health.py", "evaluate", "Q-OPS"), ("backend/live_trades_tracker.py", "find_exit_fill", "Q-OPS"), ("backend/live_trades_tracker.py", "check_live_exits", "Q-EXE"),
    ("backend/sector_caps.py", "compute_dynamic_caps", "Q-EXE"), ("backend/regime/ipo_sentiment.py", "_sic_to_sector", "Q-OPS"),
    ("backend/backtest/engine_fast.py", "run", "Q-PAR"), ("backend/scheduler.py", "run_gate_candidates", "Q-OPS"), ("audit/bundle.py", "build", "Q-OPS")])
def test_a_function_stands_where_a_fault_in_it_would_give_a_wrong_answer(file, function, layer):
    assert (file, function) in FUNCS and layers.layer_of((file, function), RULES) == layer


def test_a_change_says_its_layers_and_what_is_unclean_below_it():
    ch = [("backend/wallet.py", "check_exits"), ("backend/scheduler.py", "run_gate_candidates"), ("backend/scheduler.py", "start_scheduler")]
    assert layers.line(ch, RULES, {}) == "LAYERS: Q-OPS 2, Q-EXE 1"
    assert layers.line(ch, RULES, {"Q-SIG": [36, 65], "Q-EXE": [84]}) == "LAYERS: Q-OPS 2, Q-EXE 1; unclean below it: Q-SIG (CHECK 36, 65)"
    assert layers.line(ch[1:], RULES, {"Q-SIG": [65]}) == "LAYERS: Q-OPS 2"                      # nothing lies under the lowest layer
    assert "could not be read" in layers.line(ch, RULES, None) and layers.line([], RULES, {}) == "LAYERS: no function changed"
    assert layers.of_file("backend/gate/gate_runner.py", FUNCS, RULES) == ["Q-OPS", "Q-SIG", "Q-EXE"]


def test_the_unclean_layers_are_read_from_the_published_state(monkeypatch):
    state = {"findings": [[32, "t", "WARNING", "w", "x"], [17, "t", "CRITICAL", "w", "x"], [65, "t", "INFO", "w", "x"], [9999, "t", "WARNING", "w", "x"]]}
    monkeypatch.setattr(layers.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": json.dumps(state)}))
    assert layers.unclean() == {"Q-OPS": [17, 32, 9999]}


def test_the_command_says_so_when_the_state_cannot_be_read(monkeypatch, capsys):
    monkeypatch.setattr(layers, "unclean", lambda: (_ for _ in ()).throw(ValueError("no state")))
    monkeypatch.setattr(layers.r, "changed_functions", lambda base, funcs: {("backend/wallet.py", "check_exits")})
    assert layers.main(["abc"]) == 0 and capsys.readouterr().out == "LAYERS: Q-EXE 1 (the published audit state could not be read)\n"
    assert layers.main([]) == 2
