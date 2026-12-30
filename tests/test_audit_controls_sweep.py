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
    # Assembled, so CHECK 6 over the real tests/ does not read this control as a test opening production (12-18 bundle).
    prod = "data/" + "apex.db"
    out = run("checks_code", 6, write={"tests/test_bad.py": f'import sqlite3\nc = sqlite3.connect("{prod}")\n'})
    assert out == [("WARNING", "tests/test_bad.py:2", "hardcoded reference to production DB path")], out


def test_check10_fires_on_a_short_signal_window(run):
    files = ["backend/db_market.py", "backend/sector_regime.py"]
    assert run("checks_code", 10, files) == []
    out = run("checks_code", 10, files, {"backend/sector_regime.py": [("get_ticker_daily_scores(days=180)",
                                                                       "get_ticker_daily_scores(days=60)")]})
    assert [s for s, _, _ in out] == ["WARNING"] and "days=60" in out[0][2], out


def test_check16_fires_on_iloc_on_a_yfinance_close_slice(run):
    # Assembled, so CHECK 16 over the real tree does not read this control as code (12-18 bundle).
    src = 'import yfinance as yf\nd = yf.download("SPY")\nx = d["Close"].' + 'iloc[-1]\n'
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
    assert [s for s, _, _ in out] == ["WARNING"] and "never called" in out[0][2], out


def test_check31_fires_on_day_tif_brackets(run):
    files = [ALPACA, "backend/live_trades_tracker.py"]
    assert run("checks_code", 31, files) == []
    out = run("checks_code", 31, files, {ALPACA: [("TimeInForce.GTC", "TimeInForce.DAY")]})
    assert [s for s, _, _ in out] == ["CRITICAL"] and "GTC not found" in out[0][2], out


def test_check48_fires_on_a_lost_retry_loop(run):
    assert run("checks_code", 48, [L5]) == []
    out = run("checks_code", 48, [L5], {L5: [("for attempt in range(3):", "for attempt in range(1):")]})
    assert [s for s, _, _ in out] == ["WARNING"] and "_fetch_options_chains" in out[0][2], out


def test_check49_fires_on_a_flat_min_pass(run):
    assert run("checks_code", 49, [L5]) == []
    out = run("checks_code", 49, [L5], {L5: [("options_group_pass", "opt_ok")]})
    assert [s for s, _, _ in out] == ["WARNING"] and "options_group_pass" in out[0][2], out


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
    assert sorted((s, m.split(":")[0]) for s, _, m in out) == [("WARNING", "demo FDX @ 2026-12-02"),
                                                                ("WARNING", "live NVDA @ 2026-12-01")], out


def test_check58_fires_on_a_call_site_missing_a_field(run):
    files = ["backend/gate/gate_runner.py", "backend/gate/gate_runner_live.py"]
    assert run("checks_code", 58, files) == []
    out = run("checks_code", 58, files, {"backend/gate/gate_runner.py": [('"days_to_earnings"', '"days_to_earn"')]})
    assert out and all(s == "WARNING" and "days_to_earnings" in m for s, _, m in out), out


def test_check59_fires_on_a_function_level_alpaca_import(run):
    assert run("checks_code", 59, [ALPACA]) == []
    out = run("checks_code", 59, [ALPACA], {ALPACA: [("def place_bracket_order(",
                                                      "def _x():\n    from alpaca.trading.enums import OrderSide\n\n\n"
                                                      "def place_bracket_order(")]})
    assert [s for s, _, _ in out] == ["WARNING"], out


def test_check60_fires_on_a_result_without_timeout(run):
    assert run("checks_code", 60, [L5]) == []
    out = run("checks_code", 60, [L5], {L5: [("fut_rs.result(timeout=_YF_CALL_TIMEOUT_S)", "fut_rs.result()")]})
    assert [s for s, _, _ in out] == ["WARNING"], out


def test_check61_fires_on_a_breakeven_loss_in_either_book(run):
    files = ["backend/wallet.py", "backend/live_trades_tracker.py"]
    assert run("checks_code", 61, files) == []
    # Live classifies on dollar pnl: its five `pnl > 0` sites read clean to the pnl_pct-only pattern until 12-18.
    out = run("checks_code", 61, files, {"backend/live_trades_tracker.py": [('"WIN" if pnl >= 0', '"WIN" if pnl > 0')],
                                         "backend/wallet.py": [('"WIN" if pnl_pct >= 0', '"WIN" if pnl_pct > 0')]})
    where = sorted({w.split(":")[0] for _, w, _ in out})
    assert where == ["backend/live_trades_tracker.py", "backend/wallet.py"] and len(out) == 5 + 2, out


def test_every_finding_has_a_severity_its_readers_count():
    # CHECK 61 said "HIGH" from 2026-06-25 to 2026-12-27: no mail, no ledger, no layer and no count in the bundle takes that word.
    import ast
    known, seen, odd = {"CRITICAL", "WARNING", "INFO", "SUPPRESSED"}, 0, []
    for f in sorted((REAL / "audit").glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("flag", "_dilution_flag") and len(n.args) > 2:
                said = [c.value for c in ast.walk(n.args[2]) if isinstance(c, ast.Constant) and isinstance(c.value, str) and c.value.isupper()]
                seen += bool(said)
                odd += [f"{f.name}:{n.lineno} {w}" for w in said if w not in known]
    assert odd == [] and seen > 150


def test_check62_fires_on_a_bare_result_index(run):
    assert run("checks_code", 62, [L5]) == []
    out = run("checks_code", 62, [L5], {L5: [("v and v.get(", "v.get(")]})
    assert [s for s, _, _ in out] == ["WARNING"] and "v and v.get() guard absent" in out[0][2], out


def test_check76_fires_on_an_undocumented_run_parameter(run):
    files = ["backend/backtest/engine.py", "backend/backtest/engine_fast.py"]
    clean = [o for o in run("checks_code", 76, files) if o[0] != "WARNING" or "layer 3" not in o[2]]
    assert clean == [], clean
    out = run("checks_code", 76, files, {"backend/backtest/engine_fast.py": [(") -> BacktestResult:", "    planted_x=None,\n) -> BacktestResult:")]})
    assert any(s == "WARNING" and "planted_x" in m for s, _, m in out), out


# ── checks_config ────────────────────────────────────────────────────────────

CFGS = ["data/demo_config.json", "data/live_config.json"]


def test_check9_fires_on_a_value_that_is_not_the_one_its_tests_were_read_at(run):
    """Demo's fourteen places stand on a plateau the tests read, and the page warned over them by a bound of six from the spring (2026-12-30)."""
    files = [*CFGS, "audit/PARAMETERS.json"]
    assert [o for o in run("checks_config", 9, files) if o[0] != "INFO"] == []
    out = run("checks_config", 9, files, {"data/demo_config.json": [('"l2_risk_max_positions_count": 14', '"l2_risk_max_positions_count": 13')],
                                          "data/live_config.json": [('"take_profit_pct": 0.06', '"take_profit_pct": 0.07')]})
    assert [(s, w) for s, w, _ in out] == [("WARNING", "data/demo_config.json:l2_risk_max_positions_count"), ("WARNING", "data/live_config.json:take_profit_pct")], out
    assert "is 13, and what is known of it was read at 14" in out[0][2]


def test_check9_asks_each_changed_value_for_its_reason(tmp_path, monkeypatch):
    """Founding case (2026-12-27): five commits that explained every key in their message stood as INFO, since their subject line lacked a word like pct."""
    from audit import _audit_core as core
    from audit import checks_config as cc
    monkeypatch.setattr(cc, "REPO", tmp_path)
    monkeypatch.setattr(core, "REPO", tmp_path)
    for name in ("findings", "skipped"):
        monkeypatch.setattr(core, name, [])
    monkeypatch.setattr(core, "triggered", set())
    _git(tmp_path, "init", "-q")
    (tmp_path / "data").mkdir()

    def commit(message, listed=(), **demo):
        (tmp_path / "data/demo_config.json").write_text(json.dumps({"tp": 6, **demo}))
        (tmp_path / "data/live_config.json").write_text(json.dumps({"tp": 6}))
        (tmp_path / "data/config_book_differences.json").write_text(json.dumps({"differences": {k: {} for k in listed}, "next": [{"key": "names_added"}]}))
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", message)
        core.findings.clear()
        cc._unsaid_values()
        return [(f[2], f[4].split(" ", 1)[1]) for f in core.findings]
    assert commit("The first pct value: tp is six") == []
    assert commit("Demo may hold two\n\nhold_two: measured twice", hold_two=1) == []                     # the message names it, below the subject
    assert commit("Demo again", listed=("cap",), hold_two=1, cap=0.5, names_added=0) == []                 # demo's list holds the one, its next rows the other
    out = commit("A pct value in the config", listed=("cap",), hold_two=1, cap=0.5, names_added=0, secret=3)
    assert out == [("WARNING", "changes secret, and neither its message nor demo's list says why")]
    assert core.skipped == []


def test_check11_fires_on_parse_float_of_an_input_without_a_guard(run):
    app = "frontend/src/App.jsx"
    assert run("checks_config", 11, [app]) == []
    out = run("checks_config", 11, [app], {app: [('raw === "" ? NaN : parseFloat(raw)', 'parseFloat(raw)')]})
    assert [(s, w.split(":")[0]) for s, w, _ in out] == [("WARNING", app)] and "parseFloat(raw)" in out[0][2], out


def _git(repo, *argv, env=None):
    import os
    import subprocess
    e = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
         "GIT_COMMITTER_EMAIL": "t@t", **(env or {})}
    subprocess.run(["git", *argv], cwd=repo, check=True, capture_output=True, env=e)


def test_check13_fires_on_an_unacknowledged_change_and_clears_on_its_ack(run):
    def call(ack: str = "", own: str = "tweak"):
        def go():
            from audit import checks_config
            repo = checks_config.REPO
            _git(repo, "init", "-q")
            cfg = repo / "data/live_config.json"
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text(json.dumps({"take_profit_pct": 0.06}))
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "first")
            cfg.write_text(json.dumps({"take_profit_pct": 0.08}))
            _git(repo, "commit", "-qam", own)
            if ack:
                _git(repo, "commit", "-q", "--allow-empty", "-m", ack)
            checks_config.check13()
        return run("checks_config", 13, call=go)
    out = call()
    assert [s for s, _, _ in out] == ["WARNING"] and "take_profit_pct: 0.06 → 0.08" in out[0][2], out
    assert call(ack="config: take_profit_pct 0.06 -> 0.08 (ruled)") == []
    # 2026-12-23: c66e02a named its seven keys itself and warned seven times; a later "config: none changed" silenced them.
    assert call(own="Demo's config: one key\n\n  take_profit_pct  0.06 -> 0.08") == []
    assert [s for s, _, _ in call(ack="L6 REVIEW stops judging the count\n\nconfig: none changed")] == ["WARNING"]


def test_check21_fires_on_a_missing_or_wild_overflow_step(run):
    assert run("checks_config", 21, CFGS) == []
    out = run("checks_config", 21, CFGS, {"data/demo_config.json": [('"l2_risk_overflow_step": 0.05', '"l2_risk_overflow_stepx": 0.05')],
                                          "data/live_config.json": [('"l2_risk_overflow_step": 0.05', '"l2_risk_overflow_step": 0.5')]})
    assert sorted(s for s, _, _ in out) == ["WARNING", "WARNING"], out


def test_check37_fires_when_starting_balance_becomes_promotable(run):
    lc = "backend/live_config.py"
    assert run("checks_config", 37, [lc]) == []
    out = run("checks_config", 37, [lc], {lc: [('_PROMOTE_EXCLUDE = {"starting_balance", ', '_PROMOTE_EXCLUDE = {"x", ')]})
    assert [s for s, _, _ in out] == ["WARNING"] and "starting_balance" in out[0][2], out


# ── checks_data ──────────────────────────────────────────────────────────────

def _fixed_today(monkeypatch, mod, day):
    from datetime import date as _date

    class Fixed(_date):
        @classmethod
        def today(cls):
            return day
    monkeypatch.setattr(mod, "date", Fixed)


def _db_with(repo, ddl, rows_sql=()):
    p = repo / "data/apex.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p)
    c.execute(ddl)
    for sql in rows_sql:
        c.execute(sql)
    c.commit()
    c.close()


def _et(*a):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime(*a, tzinfo=ZoneInfo("America/New_York"))


def test_check14_fires_on_a_stale_regime(run):
    # Real distance 12-18: last update 2026-12-17 21:42 UTC, alarm at 3 days.
    def go(ts):
        def call():
            from audit import checks_data
            _db_with(checks_data.REPO, "CREATE TABLE sector_posteriors (sector TEXT, posterior REAL, updated_at TEXT)",
                     [f"INSERT INTO sector_posteriors VALUES ('Technology', 0.5, '{ts}')"])
            checks_data.check14(now_et=now)
        return run("checks_data", 14, call=call)
    now = _et(2026, 12, 28, 6)                                           # the noon run on a Monday after Christmas
    assert go("2026-12-24T21:42:20+00:00") == [], "Thursday's regime was written the same evening; nothing has been due since"
    now = _et(2026, 12, 28, 16, 33)
    assert go("2026-12-24T21:42:20+00:00") == [], "Monday's own is due on Tuesday morning"
    now = _et(2026, 12, 29, 9, 40)
    out = go("2026-12-24T21:42:20+00:00")
    assert [s for s, _, _ in out] == ["WARNING"] and "before the close of 2026-12-28" in out[0][2], out
    out = go("2026-01-02T21:00:00+00:00")
    assert [s for s, _, _ in out] == ["WARNING"] and "catch-up may have failed" in out[0][2], out


def test_check15_fires_on_last_weeks_marker(run):
    from audit import checks_data

    def go(label, now):
        return run("checks_data", 15, write={"data/calibration_done.txt": label + "\n"}, call=lambda: checks_data.check15(now_et=now))
    assert go("2026-W52", _et(2026, 12, 28, 6)) == [], "Monday noon in Stockholm: week 53's run is not due before 17:00"
    assert go("2026-W53", _et(2027, 1, 4, 6)) == [], "and the year turns between two weeks"
    out = go("2026-W52", _et(2026, 12, 28, 16, 34))
    assert [s for s, _, _ in out] == ["WARNING"] and "2026-W52" in out[0][2] and "2026-W53" in out[0][2], out
    assert len(go("2026-W53", _et(2027, 1, 4, 16, 34))) == 1


def test_check22_fires_on_stale_snapshots_and_an_old_cache(run):
    from audit import checks_data
    now = _et(2026, 12, 16, 16, 33)                                       # a Wednesday's evening

    def go(ts, cache_day):
        def call():
            _db_with(checks_data.REPO, "CREATE TABLE sector_snapshots (timestamp TEXT)",
                     [f"INSERT INTO sector_snapshots VALUES ('{ts}')"])
            (checks_data.REPO / "data/regime_result_cache.json").write_text(json.dumps({"date": cache_day}))
            checks_data.check22(now_et=now)
        return run("checks_data", 22, call=call)
    assert go("2026-12-16T20:40:00+00:00", "2026-12-15") == []
    out = go("2026-01-02T21:00:00+00:00", "2026-12-01")
    assert sorted(w for _, w, _ in out) == ["data/apex.db:sector_snapshots", "data/regime_result_cache.json"], out
    for now in (_et(2026, 12, 27, 6), _et(2026, 12, 28, 6)):              # Sunday and Monday noon after Christmas: nothing has been due
        assert go("2026-12-24T21:40:00+00:00", "2026-12-24") == []
    assert len(go("2026-12-23T21:40:00+00:00", "2026-12-24")) == 1, "a session without snapshots is told on the Sunday too"


def test_check33_fires_on_all_unity_multipliers(run, monkeypatch):
    from datetime import date as _date
    from audit import checks_data
    _fixed_today(monkeypatch, checks_data, _date(2026, 12, 16))
    import backend.config as cfg
    monkeypatch.setattr(cfg, "LIVE_ENABLED", True)

    def stats(sus):
        return json.dumps({"date": "2026-12-16", "cycles": [{"runner": "demo"}, {"runner": "live"}, {"runner": "live"}],
                           "suspicious_cycles": sus})
    assert run("checks_data", 33, write={"data/bayesian_multiplier_stats.json": stats({"demo": 0, "live": 0})}) == []
    out = run("checks_data", 33, write={"data/bayesian_multiplier_stats.json": stats({"demo": 0, "live": 2})})
    assert [s for s, _, _ in out] == ["WARNING"] and out[0][2].startswith("[live] 2/2"), out


def _cycles_db(path, rows):
    """A database with the gate's cycles alone: (job, started_at, reason)."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE gate_cycles (job TEXT, trigger TEXT, started_at TEXT, reason TEXT)")
        conn.executemany("INSERT INTO gate_cycles VALUES (?, 'scheduler', ?, ?)", rows)
    return path.read_bytes()


@pytest.mark.parametrize("wrote, ended, said", [
    (["live"], {"run_gate": "halt_m4_drawdown", "run_live_gate": "evaluated"}, None),       # demo halted, live at work: nothing is missing
    (["live"], {"run_gate": "evaluated", "run_live_gate": "evaluated"}, "No cycles recorded today for runner(s) ['demo']"),
    (["live"], {"run_live_gate": "evaluated"}, "No cycles recorded today for runner(s) ['demo']"),       # demo's gate never ran
    ([], {"run_gate": "drawdown_guard", "run_live_gate": "loss_cap"}, None),                # both halted: the file is yesterday's
    ([], {"run_gate": "drawdown_guard", "run_live_gate": "evaluated"}, "Stats file is from 2026-12-29"),
])
def test_check33_a_book_that_l0_has_halted_weighs_no_trade(run, monkeypatch, tmp_path, wrote, ended, said):
    from datetime import date as _date
    from audit import _audit_core as core
    from audit import checks_data
    _fixed_today(monkeypatch, checks_data, _date(2026, 12, 31))
    import backend.config as cfg
    monkeypatch.setattr(cfg, "LIVE_ENABLED", True)
    monkeypatch.setattr(core, "idle", [])
    kept = _cycles_db(tmp_path / "cycles.db", [(job, "2026-12-30T15:35:00+00:00", why) for job, why in ended.items()])
    stats = json.dumps({"date": "2026-12-30" if wrote else "2026-12-29", "cycles": [{"runner": r} for r in wrote or ["demo", "live"]], "suspicious_cycles": {}})

    def call():
        (checks_data.REPO / "data/apex.db").write_bytes(kept)
        checks_data.check33()
    out = run("checks_data", 33, write={"data/bayesian_multiplier_stats.json": stats}, call=call)
    assert [t[:len(said or "")] for _, _, t in out] == ([said] if said else []), out
    assert len(core.idle) == (not wrote and not said)


def test_check33_and_35_know_a_closed_friday(run, monkeypatch, tmp_path):
    # Monday 2026-12-28 at noon: the last session was Thursday, Christmas Day was a Friday.
    from datetime import date as _date
    from audit import checks_data
    _fixed_today(monkeypatch, checks_data, _date(2026, 12, 28))

    def asked(day):
        db = tmp_path / f"{day}.db"
        with sqlite3.connect(db) as conn:
            for table in ("lock4_pcr_history", "pcr_history_alpaca"):
                conn.execute(f"CREATE TABLE {table} (date TEXT)")
                conn.execute(f"INSERT INTO {table} VALUES (?)", (day,))
        kept = db.read_bytes()

        def call():
            (checks_data.REPO / "data/apex.db").write_bytes(kept)
            checks_data.check35()
        stats = json.dumps({"date": day, "cycles": [{"runner": "demo"}, {"runner": "live"}], "suspicious_cycles": {}})
        return (run("checks_data", 33, write={"data/bayesian_multiplier_stats.json": stats}),
                run("checks_data", 35, write={"data/x.txt": ""}, call=call))
    assert asked("2026-12-24") == ([], [])
    missed = asked("2026-12-23")
    assert len(missed[0]) == 1 and len(missed[1]) == 2 and "last trading day was 2026-12-24" in missed[1][0][2], missed


def test_check47_says_a_gain_it_cannot_know(run, tmp_path):
    # A raise here stops the whole night's audit: every check after it, and the publishing.
    from audit import checks_data
    db = tmp_path / "trades.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE live_trades (id INTEGER, ticker TEXT, entry_price REAL, exit_price REAL, peak_price REAL, signal_price REAL, outcome TEXT, "
                     "exit_reason TEXT, profit_lock_activated INTEGER, timestamp TEXT, exited_at TEXT)")
        conn.executemany("INSERT INTO live_trades VALUES (?, ?, 100, 99, ?, 100, 'LOSS', 'SL', 1, datetime('now', '-3 days'), datetime('now', '-1 day'))",
                         [(1, "AAA", 104.0), (2, "BBB", None)])
    kept = db.read_bytes()

    def call():
        (checks_data.REPO / "data/apex.db").write_bytes(kept)
        checks_data.check47()
    out = run("checks_data", 47, write={"data/live_config.json": json.dumps({"profit_lock_trigger_pct": 0.025, "profit_lock_trail_pct": 0.01})}, call=call)
    assert [t.split("(")[1].split(")")[0] for _, _, t in out] == ["peak_gain=4.0%", "peak_gain=unknown"], out


def test_check55_fires_on_three_zero_days(run, monkeypatch):
    from backend.regime import regime_bayes
    monkeypatch.setattr(regime_bayes, "IPO_LR_NEUTRAL", False)
    rows = [{"date": f"2026-12-1{i}", "total_ipos": n} for i, n in enumerate([2, 0, 0, 1])]
    assert run("checks_data", 55, write={"data/ipo_sentiment_history.json": json.dumps(rows)}) == []
    rows[-1]["total_ipos"] = 0
    out = run("checks_data", 55, write={"data/ipo_sentiment_history.json": json.dumps(rows)})
    assert [s for s, _, _ in out] == ["WARNING"] and "2026-12-11, 2026-12-12, 2026-12-13" in out[0][2], out
    from audit import _audit_core as core
    monkeypatch.setattr(core, "idle", [])
    monkeypatch.setattr(regime_bayes, "IPO_LR_NEUTRAL", True)                                    # no decision reads it: nothing to judge, no line every night
    assert run("checks_data", 55, write={"data/ipo_sentiment_history.json": json.dumps(rows)}) == []
    assert [(i[0], "no decision reads it" in i[3]) for i in core.idle] == [(55, True)]


def test_check56_fires_on_zero_hits_and_on_a_failed_request(run, monkeypatch):
    from audit import checks_data

    class Resp:
        def __init__(self, n):
            self.n = n

        def raise_for_status(self):
            if self.n is None:
                raise RuntimeError("HTTP 500")

        def json(self):
            return {"hits": {"total": {"value": self.n}}}
    for n, want in ((212, []), (0, ["WARNING"]), (None, ["WARNING"])):
        monkeypatch.setattr(checks_data.requests, "get", lambda *a, _n=n, **k: Resp(_n))
        assert [s for s, _, _ in run("checks_data", 56)] == want, n


def test_check75_fires_on_prior_close_fallbacks(run):
    ok = "prior-close legs processed=2 fallbacks=0\n"
    assert run("checks_data", 75, write={"logs/apex_2026-12-16.log": ok, "logs/apex_2026-12-17.log": ok}) == []
    out = run("checks_data", 75, write={"logs/apex_2026-12-16.log": "prior-close legs processed=2 fallbacks=1\n",
                                        "logs/apex_2026-12-17.log": "prior-close legs processed=3 fallbacks=2\n"})
    assert [s for s, _, _ in out] == ["WARNING"] and "2026-12-16 1/2, 2026-12-17 2/3" in out[0][2], out


# ── checks_gate ──────────────────────────────────────────────────────────────

RUNNERS = ["backend/gate/gate_runner.py", "backend/gate/gate_runner_live.py"]
CHAIN = "backend/gate/chain.py"


def test_check24_fires_when_a_lock_drops_from_the_chain(run):
    files = [CHAIN, *RUNNERS]
    assert run("checks_gate", 24, files) == []
    out = run("checks_gate", 24, files, {CHAIN: [("l5_positioning_evaluate", "l5_x")]})
    assert [s for s, _, _ in out] == ["CRITICAL"] and "l5_positioning_evaluate" in out[0][2], out


def test_check24_fires_when_a_runner_does_not_stop_on_the_whole_accounts_brakes(run):
    """2026-12-30: the five locks were checked and L0 PORTFOLIO, which stands before them, was not."""
    files, live = [CHAIN, *RUNNERS], RUNNERS[1]
    ask = "l0_portfolio.evaluate_live("
    for edit, says in (([(ask, "l0_portfolio.look_at(")], "is not called"),
                       ([('if l0["reason"]:', 'if l0["reasons"]:')], "its answer stops nothing"),
                       ([("get_l3_score_candidates(", "x("), ("def run(", "C = get_l3_score_candidates(1)\ndef run(")], "called after the candidates")):
        out = run("checks_gate", 24, files, {live: edit})
        assert [(s, w) for s, w, _ in out] == [("CRITICAL", live)] and says in out[0][2], (edit, out)
    out = run("checks_gate", 24, files, {RUNNERS[0]: [("l0_portfolio.evaluate_demo(", "l0_portfolio.look_at(")]})
    assert [(s, w) for s, w, _ in out] == [("WARNING", RUNNERS[0])], out                # demo's money is not real


def test_check25_fires_on_a_ticker_signal_no_consumer_maps(run):
    files = [*RUNNERS, "backend/db_gate.py", "backend/sector_regime.py", "frontend/src/App.jsx",
             "frontend/src/components/ApexTerminal.jsx", "frontend/src/components/Watchlist.jsx",
             "frontend/src/components/RotationForecast.jsx", "frontend/src/meaning.js"]
    assert run("checks_gate", 25, files) == []
    out = run("checks_gate", 25, files, {"backend/sector_regime.py": [('signal = "extended"', 'signal = "surging"')]})
    assert out and all(s == "WARNING" and '"surging"' in m for s, _, m in out), out
    # 2026-12-22: the three maps became one file, and the check as it stood then read nothing and said nothing
    watch = "frontend/src/components/Watchlist.jsx"
    out = run("checks_gate", 25, files, {watch: [('from "../meaning.js"', 'from "../elsewhere.js"')]})
    assert [(s, w) for s, w, _ in out] == [("WARNING", watch)] and "without the shared map" in out[0][2], out
    out = run("checks_gate", 25, files[:-1])
    assert [(s, w) for s, w, _ in out] == [("WARNING", "frontend/src/meaning.js")], out


def test_check26_fires_when_a_runner_stops_reading_calibrated_thresholds(run):
    files = [*RUNNERS, "backend/gate/l3_score.py"]
    assert run("checks_gate", 26, files) == []
    out = run("checks_gate", 26, files, {"backend/gate/gate_runner_live.py": [("get_ticker_thresholds", "get_x")]})
    assert [(s, w) for s, w, _ in out] == [("WARNING", "backend/gate/gate_runner_live.py")], out


def test_check28_fires_when_an_excluded_sector_is_dropped(run):
    files = ["backend/config.py", "backend/gate/l1_eligibility.py", "backend/gate/l3_score.py"]
    assert run("checks_gate", 28, files) == []
    out = run("checks_gate", 28, files, {"backend/config.py": [('"Utilities"', '"Utilitie"')]})
    assert [s for s, _, _ in out] == ["WARNING"] and '"Utilities" missing' in out[0][2], out


def test_check51_fires_on_a_bayesian_field_the_prompt_does_not_scope_out(run):
    files = [CHAIN, "backend/gate/l6_review.py"]
    assert run("checks_gate", 51, files) == []
    out = run("checks_gate", 51, files, {CHAIN: [('ctx["regime_bayes_rank"]', 'ctx["regime_bayes_planted"] = 1\n        ctx["regime_bayes_rank"]')]})
    assert [s for s, _, _ in out] == ["WARNING"] and "regime_bayes_planted" in out[0][2], out


# ── checks_sector ────────────────────────────────────────────────────────────

def test_check27_fires_on_a_ticker_in_the_wrong_gics_sector(run):
    roster = json.loads((REAL / "data/tickers.json").read_text())
    assert run("checks_sector", 27, write={"data/tickers.json": json.dumps(roster)}) == []
    moved = json.loads(json.dumps(roster))
    moved["Technology"]["tickers"].remove("V")
    moved["Financials"]["tickers"].append("V")                 # the 05-06 V/MA shape
    out = run("checks_sector", 27, write={"data/tickers.json": json.dumps(moved)})
    assert [(s, m.split(" is in")[0]) for s, _, m in out] == [("WARNING", "V")], out
    moved["Technology"]["tickers"].append("ZZZZ")
    out = run("checks_sector", 27, write={"data/tickers.json": json.dumps(moved)})
    assert ("WARNING", "ZZZZ") in [(s, m.split(" ")[0]) for s, _, m in out], out


@pytest.mark.parametrize("num, sector, original, added, avg", [
    (63, "Healthcare", ("LLY", "UNH", "JNJ", "ABT", "MRK"), ("ISRG", "TMO"), 0.50),
    (68, "Defense", ("LMT", "RTX", "NOC", "GD", "HII"), ("AXON", "HWM"), 0.55),
    (69, "Technology", ("AAPL", "MSFT", "NVDA", "AMD", "V"), ("ANET",), 0.48),
])
def test_dilution_monitor_fires_when_the_additions_cause_the_breach(run, monkeypatch, num, sector, original, added, avg):
    # Originals at 0.70, additions at 0.05: the composite breaches the critical floor and clears it without them.
    from datetime import datetime, timedelta, timezone
    from audit import checks_sector
    monkeypatch.setattr(checks_sector, "_decline_cache", {"v": (False, "test: no market-wide decline")})

    def call():
        p = checks_sector.REPO / "data/apex.db"
        p.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(p)
        con.execute("CREATE TABLE sector_snapshots (sector TEXT, avg_score REAL, timestamp TEXT)")
        con.execute("CREATE TABLE signals (ticker TEXT, sector TEXT, signal_score REAL, timestamp TEXT)")
        now = datetime.now(timezone.utc)
        con.execute("INSERT INTO sector_snapshots VALUES (?, ?, ?)", (sector, avg, now.isoformat()))
        ts = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        con.executemany("INSERT INTO signals VALUES (?, ?, ?, ?)",
                        [(t, sector, 0.70, ts) for t in original] + [(t, sector, 0.05, ts) for t in added])
        con.commit()
        con.close()
        getattr(checks_sector, f"check{num}")()
    out = run("checks_sector", num, call=call)
    assert [s for s, _, _ in out] == ["WARNING"] and "Action: remove" in out[0][2], out


# ── mechanical_checks ────────────────────────────────────────────────────────

def test_check32_fires_on_an_unpushed_commit(run, tmp_path):
    def call(unpushed: int):
        def go():
            from audit import mechanical_checks
            repo = mechanical_checks.REPO
            origin = repo.parent / f"{repo.name}-origin.git"
            _git(repo.parent, "init", "-q", "--bare", "-b", "master", str(origin))
            _git(repo, "init", "-q", "-b", "master")
            _git(repo, "remote", "add", "origin", str(origin))
            (repo / "a.txt").write_text("a")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "first")
            _git(repo, "push", "-q", "origin", "master")
            for i in range(unpushed):
                _git(repo, "commit", "-q", "--allow-empty", "-m", f"local {i}")
            mechanical_checks.check32()
        return run("mechanical_checks", 32, call=go)
    assert call(0) == []
    out = call(1)
    assert [s for s, _, _ in out] == ["WARNING"] and "1 commit(s) ahead" in out[0][2], out
    out = call(4)
    assert [s for s, _, _ in out] == ["WARNING"] and "4 commit(s) ahead" in out[0][2], out
