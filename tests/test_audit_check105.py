"""CHECK 105 — a gate cycle that raised (2026-12-07). Until then gate_cycles.outcome = 'error: …' had no reader, so a
live runner raising every cycle stopped trading with no mail. The positive control drives the real writer
(run_recorded) with the failure R176 a made explicit: get_sectors() raising RosterUnavailable."""
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from backend import db as db_module
from backend import ticker_config as tc
from backend.gate.cycle import run_recorded


def _run105(monkeypatch, db, now):
    from audit import _audit_core as core
    from audit import checks_gate as cg
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check105(db=db, now=now)
    return [(f[2], f[3], f[4]) for f in core.findings if f[0] == 105]


def _clear():
    with db_module.get_db() as conn:
        conn.execute("DELETE FROM gate_cycles")
        conn.commit()


def _raise_roster(cycle):
    raise tc.RosterUnavailable("tickers.json unreadable: induced; tickers.last_good.json missing")


def test_a_live_cycle_raising_on_the_roster_is_critical(monkeypatch):
    _clear()
    for _ in range(2):
        with pytest.raises(tc.RosterUnavailable):
            run_recorded("run_live_gate", "scheduler", _raise_roster)
    run_recorded("run_gate", "scheduler", lambda cycle: [])
    out = _run105(monkeypatch, db_module.DB_PATH, datetime.now(UTC))
    crit = [o for o in out if o[0] == "CRITICAL"]
    day = datetime.now(UTC).date().isoformat()
    assert len(crit) == 1 and crit[0][1] == f"data/apex.db:gate_cycles:run_live_gate:{day}"
    assert f"live {day}: 2 cycle(s) raised" in crit[0][2] and "RosterUnavailable" in crit[0][2]
    assert any(o[0] == "INFO" and "3 scheduler cycle(s)" in o[2] and "2 raised" in o[2] for o in out)


def test_a_demo_raise_warns_and_clean_cycles_are_quiet(monkeypatch):
    _clear()
    run_recorded("run_live_gate", "scheduler", lambda cycle: [])
    out = _run105(monkeypatch, db_module.DB_PATH, datetime.now(UTC))
    assert [o[0] for o in out] == ["INFO"]
    with pytest.raises(tc.RosterUnavailable):
        run_recorded("run_gate", "scheduler", _raise_roster)
    out = _run105(monkeypatch, db_module.DB_PATH, datetime.now(UTC))
    assert [o[0] for o in out if o[0] != "INFO"] == ["WARNING"]


def test_an_unfinished_cycle_warns_after_an_hour(monkeypatch):
    _clear()
    now = datetime.now(UTC)
    with db_module.get_db() as conn:
        conn.execute("INSERT INTO gate_cycles (job, trigger, started_at) VALUES ('run_live_gate', 'scheduler', ?)",
                     ((now - timedelta(minutes=90)).isoformat(),))
        conn.execute("INSERT INTO gate_cycles (job, trigger, started_at) VALUES ('run_live_gate', 'scheduler', ?)",
                     ((now - timedelta(minutes=5)).isoformat(),))          # still running: not flagged
        conn.commit()
    warn = [o for o in _run105(monkeypatch, db_module.DB_PATH, now) if o[0] == "WARNING"]
    assert len(warn) == 1 and "has no outcome after 60 min" in warn[0][2]


def test_an_unreadable_table_warns_did_not_evaluate(monkeypatch, tmp_path):
    bare = tmp_path / "apex.db"
    sqlite3.connect(bare).close()                                           # a database without gate_cycles
    out = _run105(monkeypatch, bare, datetime.now(UTC))
    assert len(out) == 1 and out[0][0] == "WARNING" and out[0][2].startswith("did not evaluate: gate_cycles unreadable")
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database" * 100)
    out = _run105(monkeypatch, junk, datetime.now(UTC))
    assert len(out) == 1 and out[0][0] == "WARNING" and "DatabaseError" in out[0][2]
