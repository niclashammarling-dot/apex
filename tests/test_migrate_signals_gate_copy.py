"""scripts/migrate_signals_gate_copy.py: the verdicts' columns leave the table of scores, and nothing else does (2026-12-27)."""
import csv
import gzip
import importlib.util
import io
import socket
import sqlite3
from pathlib import Path

import pytest

from backend import db

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("migrate_signals_gate_copy", ROOT / "scripts/migrate_signals_gate_copy.py")
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)


@pytest.fixture
def old(tmp_path, monkeypatch):
    """A database as production stood: today's schema, the old columns beside it, one row judged, one from after the copy ended."""
    p = tmp_path / "old.db"
    monkeypatch.setattr(db, "DB_PATH", p)
    db.init_db()
    c = sqlite3.connect(p)
    for col in mig.COLUMNS:
        c.execute(f"ALTER TABLE signals ADD COLUMN {col} {'INTEGER DEFAULT 0' if col in mig.FLAGS else 'TEXT'}")
    c.execute("INSERT INTO signals (id, timestamp, ticker, sector, price, signal_score, l3_score_pass, gate_decision, decision_reason) "
              "VALUES (1, '2026-12-01T15:00:00', 'AAPL', 'Technology', 201.5, 0.71, 1, 'FILTERED_L6_REVIEW', 'too dear,\nsaid \"Claude\"')")
    c.execute("INSERT INTO signals (id, timestamp, ticker, sector, price, signal_score) VALUES (2, '2026-12-24T15:00:00', 'MSFT', 'Technology', 402.25, 0.66)")
    c.commit()
    c.close()
    return p


def _rows(p, what="id, ticker, price, signal_score"):
    with sqlite3.connect(p) as c:
        return c.execute(f"SELECT {what} FROM signals ORDER BY id").fetchall()


def test_the_columns_go_their_rows_stay_in_a_file_and_the_scores_are_as_they_were(old, tmp_path, capsys):
    before, out = _rows(old), tmp_path / "kept" / "verdicts.csv.gz"
    assert mig.main(["--db", str(old), "--out", str(out)]) == 0
    assert "1 of 2 rows kept" in capsys.readouterr().out and _rows(old) == before
    with sqlite3.connect(old) as c:
        assert not set(mig.COLUMNS) & set(mig.columns(c))
    kept = list(csv.DictReader(io.StringIO(gzip.decompress(out.read_bytes()).decode(), newline="")))
    assert [(r["id"], r["ticker"], r["l3_score_pass"], r["gate_decision"], r["decision_reason"]) for r in kept] == [
        ("1", "AAPL", "1", "FILTERED_L6_REVIEW", 'too dear,\nsaid "Claude"')]                 # the row that only holds zeros says nothing
    db.insert_signals([{**dict.fromkeys(db._SIGNAL), "timestamp": "2026-12-28T15:00:00", "ticker": "NVDA", "sector": "Technology", "signal_score": 0.8}])
    assert _rows(old, "ticker")[-1] == ("NVDA",)                                             # the poll writes on
    assert mig.main(["--db", str(old), "--out", str(tmp_path / "again.gz")]) == 0 and not (tmp_path / "again.gz").exists()


def test_a_change_in_another_column_undoes_it_all(old, tmp_path, monkeypatch, capsys):
    real, seen = mig.digest, []
    monkeypatch.setattr(mig, "digest", lambda c, names: seen.append(1) or real(c, names) + ("x" if len(seen) == 2 else ""))
    assert mig.main(["--db", str(old), "--out", str(tmp_path / "k.gz")]) == 1
    assert "undone" in capsys.readouterr().out and _rows(old, "gate_decision") == [("FILTERED_L6_REVIEW",), (None,)]


def test_an_error_midway_undoes_it_all_and_is_told(old, tmp_path):
    with sqlite3.connect(old) as c:
        c.execute("CREATE INDEX ix_reason ON signals(decision_reason)")                      # sqlite refuses to drop an indexed column
    with pytest.raises(sqlite3.OperationalError):
        mig.main(["--db", str(old), "--out", str(tmp_path / "k.gz")])
    assert _rows(old, "l3_score_pass, gate_decision") == [(1, "FILTERED_L6_REVIEW"), (0, None)]


def test_production_asks_for_its_flag_and_a_backend_that_is_down(old, tmp_path, monkeypatch, capsys):
    (tmp_path / "data").mkdir()
    old.rename(tmp_path / "data/apex.db")
    monkeypatch.setattr(mig, "ROOT", tmp_path)
    ask = ["--db", str(tmp_path / "data/apex.db"), "--out", str(tmp_path / "k.gz")]

    class Port:
        up = True
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def connect_ex(self, at): return 0 if Port.up else 111
    monkeypatch.setattr(socket, "socket", Port)
    assert mig.main([*ask, "--production"]) == 2 and "port 8000" in capsys.readouterr().out
    Port.up = False
    assert mig.main(ask) == 2 and "--production" in capsys.readouterr().out
    assert mig.main([*ask, "--production"]) == 0
    assert mig.main([*ask, "--production"]) == 2 and "exists" in capsys.readouterr().out      # a kept file is never written over


def test_a_file_that_does_not_read_back_stops_before_the_table_is_touched(old, tmp_path, monkeypatch):
    monkeypatch.setattr(mig.gzip, "decompress", lambda b: b"id\r\n")
    with pytest.raises(ValueError, match="does not read back"):
        mig.main(["--db", str(old), "--out", str(tmp_path / "k.gz")])
    assert "gate_decision" in {r[1] for r in sqlite3.connect(old).execute("PRAGMA table_info(signals)")}
