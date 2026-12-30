"""CHECK 83 — two schedulers on one book: off-phase gate cycles on either table."""
import sqlite3
from datetime import date


def _run83(tmp_path, monkeypatch, live_minutes, demo_minutes):
    from audit import _audit_core as core
    from audit import checks_gate as cg
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    conn = sqlite3.connect(repo / "data/apex.db")
    for t, mins in (("live_gate_history", live_minutes), ("demo_gate_history", demo_minutes)):
        conn.execute(f"CREATE TABLE {t} (timestamp TEXT, ticker TEXT)")
        conn.executemany(f"INSERT INTO {t} VALUES (?, ?)",
                         [(f"{date.today().isoformat()}T{m}:{s}+00:00", "X") for m in mins for s in ("05", "44")])
    conn.commit(); conn.close()
    monkeypatch.setattr(cg, "REPO", repo)
    monkeypatch.setattr(core, "REPO", repo)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check83()
    return [(f[2], f[4]) for f in core.findings if f[0] == 83 and f[2] != "INFO"]   # alarms only; INFO is the denominator


ONE = ["14:34", "14:54", "15:14", "15:34"]                       # one 20-min scheduler
TWO = ["14:34", "14:37", "14:54", "14:57", "15:14", "15:17"]     # a second phase 3 min behind


def test_single_scheduler_is_silent(tmp_path, monkeypatch):
    assert _run83(tmp_path, monkeypatch, ONE, ONE) == []


def test_cycle_straddling_a_minute_boundary_is_not_a_second_phase(tmp_path, monkeypatch):
    assert _run83(tmp_path, monkeypatch, ["14:34", "14:35", "14:54"], ONE) == []


def test_second_phase_is_critical_and_names_the_table(tmp_path, monkeypatch):
    out = _run83(tmp_path, monkeypatch, ONE, TWO)
    assert [s for s, _ in out] == ["CRITICAL"]
    assert out[0][1].startswith("demo:") and "3 off-phase" in out[0][1] and "14:34→14:37 (3m)" in out[0][1]


def test_each_day_is_a_finding_of_its_own_and_rests_once_the_ledger_says_what_was_done(tmp_path, monkeypatch):
    """2026-12-30: a critical may stand a day, and this one is read back over three. Acted on, its day is told as INFO; a later day is new."""
    from datetime import timedelta

    from audit import _audit_core as core
    from audit import critical_ledger as cl
    from audit import checks_gate as cg
    monkeypatch.setattr(cl, "LEDGER", tmp_path / "ledger.json")
    assert [s for s, _ in _run83(tmp_path, monkeypatch, TWO, ONE)] == ["CRITICAL"]
    found = [f for f in core.findings if f[0] == 83 and f[2] == "CRITICAL"]
    today = date.today().isoformat()
    assert found[0][3] == f"backend/main.py:_acquire_scheduler_lock:live:{today}"
    led = cl.update([list(f) for f in found], today)
    next(iter(led["items"].values()))["disposition"] = {"action": "fixed", "ref": "abc1234 the second server is stopped"}
    cl.save(led)

    def read():
        core.findings.clear()
        cg.check83()
        return [(f[2], f[3][-10:]) for f in core.findings if f[0] == 83 and "off-phase cycle pair(s) on" in f[4]]
    assert read() == [("INFO", today)] and "Acted on: fixed abc1234" in core.findings[0][4]
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    conn = sqlite3.connect(tmp_path / "repo/data/apex.db")
    conn.executemany("INSERT INTO live_gate_history VALUES (?, 'X')", [(f"{yesterday}T{m}:05+00:00",) for m in TWO])
    conn.commit()
    conn.close()
    assert read() == [("CRITICAL", yesterday), ("INFO", today)]


def test_both_tables_flag_separately(tmp_path, monkeypatch):
    out = _run83(tmp_path, monkeypatch, TWO, TWO)
    assert [m[:4] for _, m in out] == ["live", "demo"]


def _run83_cycles(tmp_path, monkeypatch, rows):
    """rows: (table, row timestamp, cycle_started_at or None)."""
    from audit import _audit_core as core
    from audit import checks_gate as cg
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    conn = sqlite3.connect(repo / "data/apex.db")
    for t in ("live_gate_history", "demo_gate_history"):
        conn.execute(f"CREATE TABLE {t} (timestamp TEXT, ticker TEXT, cycle_started_at TEXT)")
    for t, ts, cyc in rows:
        conn.execute(f"INSERT INTO {t} VALUES (?, 'X', ?)", (ts, cyc))
    conn.commit(); conn.close()
    monkeypatch.setattr(cg, "REPO", repo)
    monkeypatch.setattr(core, "REPO", repo)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check83()
    return [(f[2], f[4]) for f in core.findings if f[0] == 83 and f[2] != "INFO"]   # alarms only; INFO is the denominator


def test_one_slow_cycle_is_one_cycle_when_stamped(tmp_path, monkeypatch):
    """09-28: skips at 15:01, evaluations at 15:03, one cycle started 15:01:20."""
    d = date.today().isoformat()
    cyc = f"{d}T15:01:20+00:00"
    rows = [("demo_gate_history", f"{d}T15:01:20+00:00", cyc), ("demo_gate_history", f"{d}T15:03:04+00:00", cyc)]
    assert _run83_cycles(tmp_path, monkeypatch, rows) == []


def test_unstamped_rows_keep_the_old_minute_key(tmp_path, monkeypatch):
    d = date.today().isoformat()
    rows = [("demo_gate_history", f"{d}T15:01:20+00:00", None), ("demo_gate_history", f"{d}T15:03:04+00:00", None)]
    assert [s for s, _ in _run83_cycles(tmp_path, monkeypatch, rows)] == ["CRITICAL"]


def test_two_stamped_cycles_three_minutes_apart_still_flag(tmp_path, monkeypatch):
    d = date.today().isoformat()
    rows = [("live_gate_history", f"{d}T14:54:05+00:00", f"{d}T14:54:00+00:00"),
            ("live_gate_history", f"{d}T14:57:05+00:00", f"{d}T14:57:00+00:00")]
    assert [s for s, _ in _run83_cycles(tmp_path, monkeypatch, rows)] == ["CRITICAL"]


def test_clean_run_reports_its_denominator(tmp_path, monkeypatch):
    """2026-10-01: 'nothing flagged' must be distinguishable from 'nothing judged'."""
    from audit import _audit_core as core
    d = date.today().isoformat()
    stamped = [("demo_gate_history", f"{d}T{m}:05+00:00", f"{d}T{m}:00+00:00") for m in ONE]
    unstamped = [("live_gate_history", f"{d}T{m}:05+00:00", None) for m in ONE]
    assert _run83_cycles(tmp_path, monkeypatch, stamped + unstamped) == []
    info = [f[4] for f in core.findings if f[0] == 83 and f[2] == "INFO"]
    assert info == [f"examined over the last 3 days: live 3 pair(s), 0 from gate_cycles, 0 between stamped row starts, "
                    f"0 off-phase; demo 3 pair(s), 0 from gate_cycles, 3 between stamped row starts, 0 off-phase"]
