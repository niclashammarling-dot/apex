"""scripts/allocation_lag_probe.py on fixtures: movement counts and write timing (2026-11-30)."""
import json
import sqlite3
from datetime import datetime, timezone

from scripts import allocation_lag_probe as probe


def _trace(tmp_path, rows):
    p = tmp_path / "trace.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return p


def _r(d, s, alloc, post):
    return {"date": d, "sector": s, "allocation": alloc, "posterior": post}


def test_movement_counts_set_changes_and_the_last_record_wins(tmp_path):
    p = _trace(tmp_path, [
        _r("2026-11-24", "A", 0.5, 0.40), _r("2026-11-24", "B", 0.5, 0.40),
        _r("2026-11-25", "A", 1.0, 0.60), _r("2026-11-25", "B", 0.0, 0.30),
        _r("2026-11-27", "A", 0.0, 0.60), _r("2026-11-27", "B", 0.0, 0.30),
        _r("2026-11-27", "A", 1.0, 0.65),   # a replay appended later: this one counts
    ])
    m = probe.movement(probe.read_trace(p))
    assert (m["sessions"], m["pairs"]) == (3, 2)
    assert m["set_changes"] == 1          # {A,B} -> {A}, then {A} -> {A}
    assert m["any_change"] == 1           # 11-25 -> 11-27 moves nothing once the replay wins
    assert m["invested"] == 2
    assert m["move_median"] == 0.5 and m["move_max"] == 0.5


def test_write_timing_flags_a_row_written_after_the_next_open(tmp_path):
    db = tmp_path / "apex.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE sector_posterior_history (date TEXT, sector TEXT, posterior REAL, written_at TEXT)")
    conn.executemany("INSERT INTO sector_posterior_history VALUES (?,?,?,?)", [
        ("2026-11-25", "A", 0.5, "2026-11-27T13:17:45+00:00"),
        ("2026-11-27", "A", 0.5, "2026-11-30T15:00:00+00:00"),   # after the 14:30 UTC open
        ("2026-11-27", "B", 0.5, "2026-11-30T13:17:58+00:00"),
        ("2026-11-28", "A", 0.5, None),
    ])
    conn.commit()
    conn.close()
    opens = [("2026-11-25", datetime(2026, 11, 25, 14, 30, tzinfo=timezone.utc)),
             ("2026-11-27", datetime(2026, 11, 27, 14, 30, tzinfo=timezone.utc)),
             ("2026-11-30", datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc))]
    t = probe.write_timing(db, opens)
    assert [(x["session"], x["before_open"]) for x in t] == [("2026-11-25", True), ("2026-11-27", False)]


def test_main_prints_both_counts(tmp_path, capsys, monkeypatch):
    p = _trace(tmp_path, [_r("2026-11-25", "A", 0.0, 0.4), _r("2026-11-27", "A", 0.0, 0.4)])
    db = tmp_path / "apex.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE sector_posterior_history (date TEXT, sector TEXT, posterior REAL, written_at TEXT)")
    conn.execute("INSERT INTO sector_posterior_history VALUES ('2026-11-25','A',0.4,'2026-11-27T13:17:45+00:00')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(probe, "nyse_opens", lambda s, e: [("2026-11-27", datetime(2026, 11, 27, 14, 30, tzinfo=timezone.utc))])
    assert probe.main(["--trace", str(p), "--db", str(db)]) == 0
    out = capsys.readouterr().out
    assert "MOVEMENT: 2 sessions" in out and "WRITE-TIMING: 1 sessions with written_at; 0 written" in out
