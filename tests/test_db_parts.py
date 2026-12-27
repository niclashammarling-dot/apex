"""backend/db.py and the three files whose code stood in it until 2026-12-27 (R228 a): the old way of asking stands, in every order of import, and
no part keeps a connection of its own. What the split could break without a sound: a script that imports a part first, a name nobody gives on,
and a test's database that one part does not see."""
import ast
import importlib
import subprocess
import sys
from pathlib import Path

import pytest

from backend import db

ROOT = Path(__file__).resolve().parent.parent
PARTS = ("db_gate", "db_market", "db_schema")
ASKS = {"get_db", "_assert_insert_fields"}                     # a part's own way to backend.db's


def _names(part: str) -> set[str]:
    """What a file defines at its top."""
    out = set()
    for n in ast.parse((ROOT / f"backend/{part}.py").read_text(encoding="utf-8")).body:
        out |= {n.name} if isinstance(n, (ast.FunctionDef, ast.ClassDef)) else {t.id for t in getattr(n, "targets", []) if isinstance(t, ast.Name)}
    return out


@pytest.mark.parametrize("part", PARTS)
def test_every_name_a_part_holds_is_given_on_and_is_the_same_object(part):
    mod, names = importlib.import_module(f"backend.{part}"), _names(part) - ASKS
    assert len(names) >= 6
    assert [n for n in sorted(names) if getattr(db, n, None) is not getattr(mod, n)] == []


def test_no_name_stands_in_two_files():
    held = [n for p in ("db", *PARTS) for n in _names(p) - (ASKS if p != "db" else set())]
    assert sorted(n for n in set(held) if held.count(n) > 1) == []


@pytest.mark.parametrize("first", ("db", *PARTS))
def test_any_of_the_files_can_be_the_first_one_imported(first):
    code = f"import backend.{first}; from backend.db import init_db, insert_live_gate_result, get_sector_posteriors, close_trade; print('ok')"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.stdout.strip() == "ok", out.stderr[-600:]


def test_a_database_put_under_db_is_the_one_every_part_writes_and_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "other.db")
    db.init_db()                                                                                          # db_schema
    db.upsert_watchlist("AAPL", "Technology")                                                             # db_market
    cycle = db.insert_gate_cycle("run_gate", "test", "2026-12-28T14:30:00+00:00")                         # db_gate
    import sqlite3
    c = sqlite3.connect(tmp_path / "other.db")
    assert c.execute("SELECT ticker FROM watchlist").fetchall() == [("AAPL",)]
    assert c.execute("SELECT id, job FROM gate_cycles").fetchall() == [(cycle, "run_gate")]
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "third.db")                                             # asked for at each call, never kept
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        db.get_watchlist()


def test_a_connection_put_under_db_reaches_the_parts(monkeypatch):
    def none():
        raise RuntimeError("the test's own")
    monkeypatch.setattr(db, "get_db", none)
    for ask in (db.get_watchlist, db.get_demo_gate_history, db.get_open_trades):
        with pytest.raises(RuntimeError, match="the test's own"):
            ask()


def test_a_field_a_gate_row_lacks_is_said_by_the_one_that_says_it_for_trades(tmp_path, monkeypatch):
    said = []
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "x.db")
    db.init_db()
    monkeypatch.setattr(db, "_assert_insert_fields", lambda fn, sql, row: said.append((fn, "INSERT INTO" in sql, row["ticker"])))
    for insert in (db.insert_demo_gate_result, db.insert_live_gate_result):
        with pytest.raises(Exception, match="signal_score|binding"):                                      # the row lacks most of its fields
            insert({"timestamp": "2026-12-28T15:00:00+00:00", "ticker": "AAPL", "sector": "Technology", "rule_states": None})
    assert said == [("insert_demo_gate_result", True, "AAPL"), ("insert_live_gate_result", True, "AAPL")]
