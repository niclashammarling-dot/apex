"""
Money-path rule census and CHECK 109 (INDEX "APEX money-path rule census", built 2026-12-18): per book, every
registered gate rule's fail verdicts (since its `since`) and every exit's closed trades; a rule or required exit that
never fired needs a stated reason (audit/rule_census_reasons.json), else WARNING.
"""
import json
import sqlite3

from audit import rule_census as rcen
from backend.gate import lock_codes as lc


def _db(tmp_path, live_rows=(), demo_rows=(), live_exits=(), demo_exits=()):
    path = tmp_path / "apex.db"
    conn = sqlite3.connect(path)
    for t in ("live_gate_history", "demo_gate_history"):
        conn.execute(f"CREATE TABLE {t} (timestamp TEXT, rule_states TEXT)")
    conn.execute("CREATE TABLE live_trades (exit_reason TEXT, exited_at TEXT)")
    conn.execute("CREATE TABLE trades (exit_reason TEXT, exited_at TEXT)")
    conn.executemany("INSERT INTO live_gate_history VALUES (?, ?)", [(ts, json.dumps(st)) for ts, st in live_rows])
    conn.executemany("INSERT INTO demo_gate_history VALUES (?, ?)", [(ts, json.dumps(st)) for ts, st in demo_rows])
    conn.executemany("INSERT INTO live_trades VALUES (?, ?)", live_exits)
    conn.executemany("INSERT INTO trades VALUES (?, ?)", demo_exits)
    conn.commit()
    conn.close()
    return path


def test_census_counts_fails_since_the_rule_s_placement_and_exits_per_book(tmp_path):
    mt = next(r for r in lc.RULES if r.name == "market_trend")
    key = lc.rule_key(mt.owner, mt.name)
    path = _db(tmp_path,
               live_rows=[("2026-12-01T15:00", {key: "fail"}),            # before its since: not counted
                          ("2026-12-17T15:00", {key: "fail", "L1_ELIGIBILITY_REGIME": "pass"})],
               demo_exits=[("SL", "2026-12-16T15:00"), ("SL", "2026-12-17T15:00"), ("MANUAL", "2026-12-01")])
    conn = sqlite3.connect(path)
    live, demo = rcen.census(conn, "live"), rcen.census(conn, "demo")
    assert live["rules"][key] == {"fails": 1, "last": "2026-12-17", "since": mt.since, "waits": False}
    assert demo["exits"]["EXIT_SL"] == {"fails": 2, "last": "2026-12-17"}
    assert demo["exits"]["EXIT_TP"]["fails"] == 0 and "EXIT_MANUAL" in demo["exits"]
    assert all(book in r.books and not r.history_only for book in ("live", "demo") for r in rcen.rules_for(book))
    assert "L1_ELIGIBILITY_BLOCKLIST" in live["rules"] and "L1_ELIGIBILITY_BLOCKLIST" not in demo["rules"]


def _run109(monkeypatch, tmp_path, db, reasons):
    from audit import _audit_core as core
    from audit import checks_code as cc
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    reg = tmp_path / "reasons.json"
    reg.write_text(json.dumps({"reasons": reasons}))
    cc.check109(db_path=db, reasons=reg)
    return [(f[2], f[3], f[4]) for f in core.findings if f[0] == 109]


def test_a_never_fired_rule_without_a_reason_warns_and_a_stated_one_does_not(monkeypatch, tmp_path):
    db = _db(tmp_path)                                                   # nothing has ever fired
    out = _run109(monkeypatch, tmp_path, db, {"live:L1_ELIGIBILITY_VIX": {"why": "planted"}})
    warned = [m for s, _, m in out if s == "WARNING"]
    assert any(m.startswith("live L1_ELIGIBILITY_REGIME has never fired") for m in warned)
    assert any(m.startswith("demo EXIT_TP has never fired") for m in warned)
    assert not any(m.startswith("live L1_ELIGIBILITY_VIX ") for m in warned)
    assert any(s == "INFO" and m.startswith("go-live line, live: 0 of") for s, _, m in out)


BAR = lc.rule_key(3, "threshold")


def _cycles(path, rows, column=True):
    conn = sqlite3.connect(path)
    conn.execute(f"CREATE TABLE gate_cycles (job TEXT, started_at TEXT{', l3_score_threshold_refused TEXT' if column else ''})")
    if rows:
        conn.executemany("INSERT INTO gate_cycles VALUES (?, ?, ?)", rows)
    conn.commit()
    conn.close()


def test_a_rule_that_stops_before_any_row_is_counted_on_its_cycles(monkeypatch, tmp_path):
    """2026-12-23: the score's bar moved to the candidate query, which writes no row per ticker. Read from the rows
    alone it would have been a WARNING every night, in both books, for a rule that stops 69 of 83 names at a look."""
    db = _db(tmp_path, live_rows=[("2026-12-23T15:00", {})], demo_rows=[("2026-12-23T15:00", {})])
    _cycles(db, [("run_live_gate", "2026-12-22T15:00", '{"Energy": 9}'),               # before its placement: not counted
                 ("run_live_gate", "2026-12-23T15:00", '{"Energy": 3, "Financials": 2}'),
                 ("run_live_gate", "2026-12-24T15:00", "{}"), ("run_gate", "2026-12-23T15:00", None)])
    conn = sqlite3.connect(db)
    assert rcen.census(conn, "live")["rules"][BAR] == {"fails": 5, "last": "2026-12-23", "since": "2026-12-23", "waits": False}
    warned = [m for s, _, m in _run109(monkeypatch, tmp_path, db, {}) if s == "WARNING"]
    assert not any(m.startswith(f"live {BAR} ") for m in warned)
    assert any(m.startswith(f"demo {BAR} has never fired since 2026-12-23") for m in warned)       # its cycles counted none


def test_a_rule_placed_after_the_latest_row_waits_for_its_first_session(monkeypatch, tmp_path):
    """The audit runs at noon and the session in the afternoon, so the day a rule moves its first audit has nothing to
    read, and the database has not yet got the column either."""
    db = _db(tmp_path, live_rows=[("2026-12-22T20:49", {})], demo_rows=[("2026-12-23T20:49", {})])
    _cycles(db, [], column=False)
    out = _run109(monkeypatch, tmp_path, db, {})
    assert any(s == "INFO" and m.startswith(f"live {BAR} was placed 2026-12-23, after the book's latest row") for s, _, m in out)
    assert not any(s == "WARNING" and m.startswith(f"live {BAR} ") for s, _, m in out)
    assert any(s == "WARNING" and m.startswith(f"demo {BAR} has never fired") for s, _, m in out)


def test_every_counted_rule_has_its_column_on_the_cycles_table(tmp_path, monkeypatch):
    from backend import db as dbm
    monkeypatch.setattr(dbm, "DB_PATH", tmp_path / "new.db")
    dbm.init_db()
    conn = sqlite3.connect(tmp_path / "new.db")
    columns = {r[1] for r in conn.execute("PRAGMA table_info(gate_cycles)")}
    counted = {r.counted for r in lc.RULES if r.counted}
    assert counted == {"l3_score_threshold_refused"} and counted <= columns


def test_a_reason_for_a_rule_that_now_fires_is_info_to_remove(monkeypatch, tmp_path):
    db = _db(tmp_path, live_rows=[("2026-12-17T15:00", {"L1_ELIGIBILITY_VIX": "fail"})])
    out = _run109(monkeypatch, tmp_path, db, {"live:L1_ELIGIBILITY_VIX": {"why": "stale"}})
    assert any(s == "INFO" and "L1_ELIGIBILITY_VIX now fires (1, last 2026-12-17)" in m for s, _, m in out)


def test_an_unreadable_register_did_not_evaluate(monkeypatch, tmp_path):
    from audit import _audit_core as core
    from audit import checks_code as cc
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    bad = tmp_path / "r.json"
    bad.write_text("[")
    cc.check109(db_path=_db(tmp_path), reasons=bad)
    assert any(f[2] == "WARNING" and "did not evaluate" in f[4] for f in core.findings if f[0] == 109)


def test_every_reason_row_names_a_book_and_a_registered_rule_or_exit():
    from audit.checks_code import RULE_REASONS
    rows = json.loads(RULE_REASONS.read_text())["reasons"]
    for key, row in rows.items():
        book, item = key.split(":", 1)
        assert book in rcen.GATE_TABLE, key
        known = {lc.rule_key(r.owner, r.name) for r in rcen.rules_for(book)} | {f"EXIT_{e}" for e in rcen.EXITS}
        assert item in known, key
        assert row.get("why") and row.get("read"), key
