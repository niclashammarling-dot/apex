"""init_db changes the production schema only at the backend's start or behind an explicit flag (OT-apex-113, its second
case; 2026-11-29).

Founding case (2026-11-28): a read-only probe of sector_transitions, run outside pytest, called init_db(). With no conftest
DB_PATH was production, and E1's migration added live_trades.entry_order_status to data/apex.db ahead of the next backend
start (0 of 110 rows touched). Niclas: "Ett mer hållbart skydd är att migreringen bara körs när backend startar, eller
kräver en uttrycklig flagga". The control is that call: production path, no flag → refused before a connection opens.
"""
import sqlite3

import pytest

from backend import db


@pytest.fixture
def production(tmp_path, monkeypatch):
    """A stand-in production path: PRODUCTION_DB_PATH and DB_PATH both point at it, as in a script outside pytest."""
    p = tmp_path / "data" / "apex.db"
    monkeypatch.setattr(db, "PRODUCTION_DB_PATH", p)
    monkeypatch.setattr(db, "DB_PATH", p)
    monkeypatch.delenv(db.PRODUCTION_MIGRATION_ENV, raising=False)
    return p


def test_the_founding_case_a_script_call_on_production_is_refused(production):
    with pytest.raises(RuntimeError, match="would create or migrate the production schema"):
        db.init_db()
    assert not production.exists()          # refused before a connection opened: no file, no column


def test_the_backend_start_migrates_production(production):
    db.init_db(allow_production=True)
    cols = {r[1] for r in sqlite3.connect(production).execute("PRAGMA table_info(live_trades)")}
    assert "entry_order_status" in cols


def test_the_operator_flag_allows_a_migrating_script(production, monkeypatch):
    monkeypatch.setenv(db.PRODUCTION_MIGRATION_ENV, "1")
    db.init_db()
    assert production.exists()
    monkeypatch.setenv(db.PRODUCTION_MIGRATION_ENV, "yes")   # only "1" is the flag
    with pytest.raises(RuntimeError):
        db.init_db()


def test_a_temp_schema_needs_no_flag(production, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "temp" / "schema.db")
    db.init_db()
    assert (tmp_path / "temp" / "schema.db").exists() and not production.exists()


def test_main_is_the_one_caller_that_passes_the_flag():
    # read as text: importing backend.main builds the app (memory rule on verification scripts)
    callers = {p.relative_to(db.BASE_DIR).as_posix() for d in ("backend", "scripts", "audit")
               for p in (db.BASE_DIR / d).rglob("*.py") if "allow_production=True" in p.read_text(encoding="utf-8")}
    assert callers == {"backend/main.py", "backend/db_schema.py"}
    assert "init_db(allow_production=True)" in (db.BASE_DIR / "backend" / "main.py").read_text(encoding="utf-8")
    assert db.PRODUCTION_DB_PATH == db.BASE_DIR / "data" / "apex.db"
