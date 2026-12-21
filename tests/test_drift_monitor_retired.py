"""R205 a (2026-12-18, built 2026-12-21): the drift monitor is retired. A database that still holds its two tables loses
them at the next start (both were 0 rows on production 12-21, read-only). The idea it carried waits on CHECK 112 (tests/test_audit_check112.py)."""
import sqlite3

import backend.db as db


def test_init_db_drops_the_drift_tables(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE drift_baselines (parameter TEXT, computed_at TEXT)")
    conn.execute("CREATE TABLE drift_alerts (id INTEGER PRIMARY KEY, severity TEXT)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "DB_PATH", path)          # a temp file, never production (conftest)
    db.init_db()
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    conn.close()
    assert not names & {"drift_baselines", "drift_alerts", "idx_drift_alerts_severity", "idx_drift_alerts_ack"}

