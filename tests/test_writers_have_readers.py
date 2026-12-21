"""Writers with no reader are listed (2026-12-21; Niclas: "skrivare utan läsare bör listas. Det kan vara jag ibland
men knappast för alla"; ruled (a), a CI test). Inventory B (11-07) as a test: every schema column no code reads (B1)
and every tracked top-level data/ file no module names (B2) is either given a reader or listed in
audit/reader_writer.READ_ELSEWHERE with the reader it has outside the code. A listed name that has gained a code
reader, or is gone, fails too, so the list stays the list of what it claims."""
import sqlite3
import subprocess

import pytest

from audit import reader_writer as rw


def _schema(tmp_path, extra_sql=""):
    import backend.db as db
    path = tmp_path / "schema.db"
    old = db.DB_PATH
    db.DB_PATH = path
    try:
        db.init_db()
    finally:
        db.DB_PATH = old
    conn = sqlite3.connect(path)
    if extra_sql:
        conn.execute(extra_sql)
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    cols = {t: {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in tables}
    conn.close()
    return cols


@pytest.fixture(scope="module")
def cols(tmp_path_factory):
    return _schema(tmp_path_factory.mktemp("schema"))


def test_every_writer_has_a_reader_or_is_listed(cols):
    found = rw.writers_with_no_reader(cols)
    listed = set(rw.READ_ELSEWHERE)
    assert found - listed == set(), "writers with no reader: give each a reader in the code, remove it, or list it " \
                                    "in audit/reader_writer.READ_ELSEWHERE with who reads it"
    assert listed - found == set(), "READ_ELSEWHERE names that now have a code reader or are gone: delete their lines"


def test_a_planted_column_is_listed_and_a_read_one_is_not(tmp_path):
    cols = _schema(tmp_path, "ALTER TABLE live_trades ADD COLUMN zz_planted_column TEXT")
    b1 = rw.inventory_b1(cols)
    assert "zz_planted_column" in b1.get("live_trades", [])
    assert "exited_at" not in b1.get("trades", []) + b1.get("live_trades", [])


def test_an_unnamed_tracked_data_file_is_listed(tmp_path):
    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)
    git("init", "-q")
    (tmp_path / "data").mkdir()
    (tmp_path / "data/zz_orphan.json").write_text("{}")
    (tmp_path / "data/read.json").write_text("{}")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/m.py").write_text('P = "data/read.json"\n')
    git("add", "-A")
    assert rw.inventory_b2(tmp_path) == {"read.json": ["backend/m.py"], "zz_orphan.json": []}


def test_each_listed_writer_names_its_reader():
    assert all(isinstance(v, str) and v for v in rw.READ_ELSEWHERE.values())
