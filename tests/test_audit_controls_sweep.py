"""Positive controls for the checks that had none (Saturday 12-19 sweep, run 12-18; riktning, Niclas 12-16: "Vi kan
inte ta bort en check enbart för att ingen läser den. Då är läsaren problemet").

Each control copies the real files a check reads into a scratch repo and plants the founding defect as a text
mutation. Two assertions per check: the planted defect fires, and the unmutated copy is clean. The mutation's anchor
must be present in the real file (`_mutate` asserts it), so a check whose subject has left the code fails here
instead of reading clean: that is the retirement condition (12-16: retire only when what a check watches is gone).
"""
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

REAL = Path(__file__).resolve().parent.parent


def _mutate(text: str, old: str, new: str) -> str:
    assert old in text, f"anchor not in the real file (the check's subject moved or left the code): {old!r}"
    return text.replace(old, new)


@pytest.fixture
def run(tmp_path, monkeypatch):
    """run(module, num, copy=[rel...], mutate={rel: [(old, new), ...]}, write={rel: text}) -> [(sev, where, msg)]"""
    import importlib

    from audit import _audit_core as core

    def _run(module, num, copy=(), mutate=None, write=None, call=None):
        repo = tmp_path / f"repo{len(list(tmp_path.iterdir()))}"
        repo.mkdir()
        for rel in copy:
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            text = (REAL / rel).read_text()
            for old, new in (mutate or {}).get(rel, ()):
                text = _mutate(text, old, new)
            (repo / rel).write_text(text)
        for rel, text in (write or {}).items():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(text)
        mod = importlib.import_module(f"audit.{module}")
        monkeypatch.setattr(core, "REPO", repo)
        monkeypatch.setattr(mod, "REPO", repo)
        monkeypatch.setattr(core, "findings", [])
        monkeypatch.setattr(core, "skipped", [])
        monkeypatch.setattr(mod, "flag", core.flag)
        (call or getattr(mod, f"check{num}"))()
        return [(f[2], f[3], f[4]) for f in core.findings if f[0] == num]
    return _run


# ── checks_code ──────────────────────────────────────────────────────────────

ALPACA = "backend/brokers/alpaca.py"
L5 = "backend/gate/l5_positioning.py"


def test_check3_fires_on_a_fractional_qty(run):
    assert run("checks_code", 3, [ALPACA]) == []
    out = run("checks_code", 3, [ALPACA], {ALPACA: [("qty = int(notional / current_price)",
                                                     "qty = notional / current_price")]})
    assert [s for s, _, _ in out] == ["WARNING"] and "without int()" in out[0][2], out


def test_check6_fires_on_a_test_opening_the_production_db(run):
    assert run("checks_code", 6, write={"tests/test_ok.py": "# not data/apex.db, a mention\n"}) == []
    out = run("checks_code", 6, write={"tests/test_bad.py": 'import sqlite3\nc = sqlite3.connect("data/apex.db")\n'})
    assert out == [("CRITICAL", "tests/test_bad.py:2", "hardcoded reference to production DB path")], out


def test_check10_fires_on_a_short_signal_window(run):
    files = ["backend/db.py", "backend/sector_regime.py"]
    assert run("checks_code", 10, files) == []
    out = run("checks_code", 10, files, {"backend/sector_regime.py": [("get_ticker_daily_scores(days=180)",
                                                                       "get_ticker_daily_scores(days=60)")]})
    assert [s for s, _, _ in out] == ["WARNING"] and "days=60" in out[0][2], out


def test_check16_fires_on_iloc_on_a_yfinance_close_slice(run):
    src = 'import yfinance as yf\nd = yf.download("SPY")\nx = d["Close"].iloc[-1]\n'
    out = run("checks_code", 16, write={"backend/x.py": src})
    assert [(s, w) for s, w, _ in out] == [("WARNING", "backend/x.py:3")], out
    assert run("checks_code", 16, write={"backend/x.py": src.replace('.iloc[-1]', '.values.flatten()[-1]')}) == []


def test_check30_fires_when_the_startup_exit_check_runs_before_the_regime(run):
    sch = "backend/scheduler.py"
    assert run("checks_code", 30, [sch]) == []
    text = (REAL / sch).read_text()
    i, j = text.find("_check_missed_eod_regime()"), text.find("_check_missed_live_exits()")
    assert -1 < i < j
    out = run("checks_code", 30, write={sch: text.replace("_check_missed_live_exits()", "_check_missed_live_exits_x()")})
    assert [s for s, _, _ in out] == ["CRITICAL"] and "never called" in out[0][2], out


def test_check31_fires_on_day_tif_brackets(run):
    files = [ALPACA, "backend/live_trades_tracker.py"]
    assert run("checks_code", 31, files) == []
    out = run("checks_code", 31, files, {ALPACA: [("TimeInForce.GTC", "TimeInForce.DAY")]})
    assert [s for s, _, _ in out] == ["CRITICAL"] and "GTC not found" in out[0][2], out


def test_check48_fires_on_a_lost_retry_loop(run):
    assert run("checks_code", 48, [L5]) == []
    out = run("checks_code", 48, [L5], {L5: [("for attempt in range(3):", "for attempt in range(1):")]})
    assert [s for s, _, _ in out] == ["CRITICAL"] and "_fetch_options_chains" in out[0][2], out


def test_check49_fires_on_a_flat_min_pass(run):
    assert run("checks_code", 49, [L5]) == []
    out = run("checks_code", 49, [L5], {L5: [("options_group_pass", "opt_ok")]})
    assert [s for s, _, _ in out] == ["CRITICAL"] and "options_group_pass" in out[0][2], out


def _gate_db(path: Path, live=(), demo=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path)
    for t in ("live_gate_history", "demo_gate_history"):
        c.execute(f"CREATE TABLE {t} (ticker TEXT, timestamp TEXT, gate_decision TEXT, l5_positioning_pass INTEGER, "
                  "l5_positioning_checks TEXT)")
    c.executemany("INSERT INTO live_gate_history VALUES (?,?,'TRADE_EXECUTED',1,?)", live)
    c.executemany("INSERT INTO demo_gate_history VALUES (?,?,'TRADE_EXECUTED',1,?)", demo)
    c.commit()
    c.close()


def _l5(rs, va, pcr, uc):
    return json.dumps({"relative_strength": {"pass": rs}, "volume_accumulation": {"pass": va},
                       "put_call_ratio": {"pass": pcr}, "unusual_calls": {"pass": uc}})


def test_check50_fires_on_a_one_group_entry_in_either_book(run, tmp_path):
    # Both books since 12-18 (it read live only); the 06-02 shapes: NVDA RS+VA failing, FDX PCR+UC failing.
    def go(live, demo):
        def call():
            from audit import checks_code
            _gate_db(checks_code.REPO / "data/apex.db", live, demo)
            checks_code.check50()
        return run("checks_code", 50, call=call)
    ok = [("OK", "2026-12-01T15:00:00", _l5(True, False, False, True))]
    assert go(ok, ok) == []
    out = go([("NVDA", "2026-12-01T15:00:00", _l5(False, False, True, True))],
             [("FDX", "2026-12-02T15:00:00", _l5(True, True, False, False))])
    assert sorted((s, m.split(":")[0]) for s, _, m in out) == [("CRITICAL", "demo FDX @ 2026-12-02"),
                                                                ("CRITICAL", "live NVDA @ 2026-12-01")], out


def test_check58_fires_on_a_call_site_missing_a_field(run):
    files = ["backend/gate/gate_runner.py", "backend/gate/gate_runner_live.py"]
    assert run("checks_code", 58, files) == []
    out = run("checks_code", 58, files, {"backend/gate/gate_runner.py": [('"days_to_earnings"', '"days_to_earn"')]})
    assert out and all(s == "CRITICAL" and "days_to_earnings" in m for s, _, m in out), out


def test_check59_fires_on_a_function_level_alpaca_import(run):
    assert run("checks_code", 59, [ALPACA]) == []
    out = run("checks_code", 59, [ALPACA], {ALPACA: [("def place_bracket_order(",
                                                      "def _x():\n    from alpaca.trading.enums import OrderSide\n\n\n"
                                                      "def place_bracket_order(")]})
    assert [s for s, _, _ in out] == ["CRITICAL"], out


def test_check60_fires_on_a_result_without_timeout(run):
    assert run("checks_code", 60, [L5]) == []
    out = run("checks_code", 60, [L5], {L5: [("fut_rs.result(timeout=_YF_CALL_TIMEOUT_S)", "fut_rs.result()")]})
    assert [s for s, _, _ in out] == ["CRITICAL"], out


def test_check61_fires_on_a_breakeven_loss_in_either_book(run):
    files = ["backend/wallet.py", "backend/live_trades_tracker.py"]
    assert run("checks_code", 61, files) == []
    # Live classifies on dollar pnl: its five `pnl > 0` sites read clean to the pnl_pct-only pattern until 12-18.
    out = run("checks_code", 61, files, {"backend/live_trades_tracker.py": [('"WIN" if pnl >= 0', '"WIN" if pnl > 0')],
                                         "backend/wallet.py": [('"WIN" if pnl_pct >= 0', '"WIN" if pnl_pct > 0')]})
    where = sorted({w.split(":")[0] for _, w, _ in out})
    assert where == ["backend/live_trades_tracker.py", "backend/wallet.py"] and len(out) == 5 + 2, out


def test_check62_fires_on_a_bare_result_index(run):
    assert run("checks_code", 62, [L5]) == []
    out = run("checks_code", 62, [L5], {L5: [("v and v.get(", "v.get(")]})
    assert [s for s, _, _ in out] == ["CRITICAL"] and "v and v.get() guard absent" in out[0][2], out


def test_check76_fires_on_an_undocumented_run_parameter(run):
    files = ["backend/backtest/engine.py", "backend/backtest/engine_fast.py"]
    clean = [o for o in run("checks_code", 76, files) if o[0] != "WARNING" or "layer 3" not in o[2]]
    assert clean == [], clean
    out = run("checks_code", 76, files, {"backend/backtest/engine_fast.py": [(") -> BacktestResult:", "    planted_x=None,\n) -> BacktestResult:")]})
    assert any(s == "CRITICAL" and "planted_x" in m for s, _, m in out), out
