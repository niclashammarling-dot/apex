"""init_db in one transaction (2026-12-03, R175 a, Niclas: "Att en misslyckad start lämnar databasen orörd är faktiskt
ett bättre läge än i dag, men bara om felet syns").

Until 12-03 every migration committed on its own, one disk sync per column ever added (73 on a fresh DB), and every
OperationalError was swallowed as "already exists". Each pytest process starts on a fresh DB, so the suite, the pre-push
hook and each test that runs the hook paid it: init_db median 11.1 s before, 2.4 s after (fresh /tmp DBs, 4 runs each).
On a copy of production's database the old and the new path gave the same schema, columns and content (one-off,
2026-12-03). Temp DBs only; production is never opened.
"""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from loguru import logger

import backend.db as db
from backend import db_schema

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "fresh.db")
    return tmp_path / "fresh.db"


def _traced(monkeypatch):
    seen = []
    real = db.get_db

    def get_db():
        conn = real()
        conn.set_trace_callback(seen.append)
        return conn
    monkeypatch.setattr(db, "get_db", get_db)
    return seen


def _columns(path, table):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    finally:
        c.close()


def test_a_fresh_db_is_created_and_migrated_in_two_commits(fresh, monkeypatch):
    seen = _traced(monkeypatch)
    db.init_db()
    stmts = [s.strip() for s in seen]
    commits = [i for i, s in enumerate(stmts) if s == "COMMIT"]
    assert len(commits) == 2                                        # the base schema, then every migration
    begin = stmts.index("BEGIN")                                    # the migrations' own BEGIN (the schema's is "BEGIN;")
    alters = [i for i, s in enumerate(stmts) if s.startswith("ALTER TABLE") and "ADD COLUMN" in s]
    assert len(alters) > 60
    assert all(begin < i < commits[1] for i in alters)
    assert "written_at" in _columns(fresh, "sector_posterior_history")


def test_a_migration_failing_midway_rolls_back_everything_raises_and_says_so(fresh, monkeypatch):
    real = db._add_column_if_missing
    calls, done = [], []                                            # done: the columns a call really added

    def failing(conn, table, column, definition):
        if len(calls) == 29:
            raise sqlite3.OperationalError("disk I/O error (injected at the 30th migration)")
        calls.append((table, column))
        existed = column in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        real(conn, table, column, definition)
        if not existed:
            done.append((table, column))
    monkeypatch.setattr(db_schema, "_add_column_if_missing", failing)
    msgs = []
    sink = logger.add(lambda m: msgs.append(str(m)), level="CRITICAL")
    try:
        with pytest.raises(sqlite3.OperationalError, match="injected at the 30th migration"):
            db.init_db()                                            # the error reaches the caller
    finally:
        logger.remove(sink)
    assert len(calls) == 29 and len(done) > 20                      # some exist in the base schema already
    for table, column in done:                                      # every column this start added, none kept
        assert column not in _columns(fresh, table), f"{table}.{column} survived the rollback"
    assert "signals" in {r[0] for r in sqlite3.connect(f"file:{fresh}?mode=ro", uri=True).execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}    # the base schema's commit came before
    assert any("every migration of this start rolled back" in m and "injected" in m for m in msgs)
    monkeypatch.setattr(db_schema, "_add_column_if_missing", real)
    db.init_db()                                                    # the next start migrates from where it was
    assert all(column in _columns(fresh, table) for table, column in done)


def test_only_an_existing_column_is_a_no_op(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    try:
        conn.execute("CREATE TABLE t (a TEXT)")
        db._add_column_if_missing(conn, "t", "a", "TEXT")           # exists: nothing happens
        db._add_column_if_missing(conn, "t", "b", "TEXT")
        assert {r[1] for r in conn.execute("PRAGMA table_info(t)")} == {"a", "b"}
        with pytest.raises(sqlite3.OperationalError, match="no such table"):
            db._add_column_if_missing(conn, "nope", "x", "TEXT")    # swallowed as "already exists" until 12-03
    finally:
        conn.close()


def test_a_pytest_run_removes_its_temp_dir(tmp_path):
    """The real lifecycle: a pytest process with this conftest leaves no apex_test_ dir behind."""
    probe = tmp_path / "test_where_probe.py"
    out = tmp_path / "where.txt"
    probe.write_text("import os\n\ndef test_where():\n"
                     "    open(os.environ['WHERE_OUT'], 'w').write(os.environ['APEX_LOG_DIR'])\n")
    env = {**os.environ, "WHERE_OUT": str(out)}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tests.conftest",
                        "--rootdir", str(tmp_path), str(probe)],
                       cwd=REPO, env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    run_tmp = Path(out.read_text()).parent
    assert run_tmp.name.startswith("apex_test_")
    assert not run_tmp.exists()
