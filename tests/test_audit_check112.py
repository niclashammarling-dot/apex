"""CHECK 112, the wake of R205 (d) (2026-12-21; R205 a, Niclas 2026-12-18: "men spara idén tills någon sektor stängt 30
affärer då"). The drift monitor was retired; its per-sector outcome parity idea waits until a sector has 30 closed trades
in both books. First run 12-21 on production: nearest Healthcare, live 21 / demo 21."""
import sqlite3

from audit import _audit_core as core
from audit import checks_gate as cg
from backend import db as bdb


def _run(tmp_path, monkeypatch, live, demo, path=None):
    p = tmp_path / "apex.db"
    conn = sqlite3.connect(p)
    conn.execute("CREATE TABLE live_trades (sector TEXT, outcome TEXT, timestamp TEXT)")
    conn.execute("CREATE TABLE trades (sector TEXT, outcome TEXT)")
    for sector, n in live.items():
        conn.executemany("INSERT INTO live_trades VALUES (?, 'WIN', '2026-08-01')", [(sector,)] * n)
        conn.execute("INSERT INTO live_trades VALUES (?, 'WIN', '2026-01-01')", (sector,))   # before the reset
        conn.execute("INSERT INTO live_trades VALUES (?, 'OPEN', '2026-08-01')", (sector,))  # not closed
    for sector, n in demo.items():
        conn.executemany("INSERT INTO trades VALUES (?, 'LOSS')", [(sector,)] * n)
        conn.execute("INSERT INTO trades VALUES (?, 'OPEN')", (sector,))
    conn.commit()
    conn.close()
    monkeypatch.setattr(bdb, "live_sample_since", lambda: "2026-07-07")
    monkeypatch.setattr(bdb, "live_sample_predicate", lambda: "outcome IN ('WIN', 'LOSS', 'EXPIRED')")
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check112(path or p)
    return [(f[2], f[4]) for f in core.findings if f[0] == 112]


def test_a_sector_at_30_in_both_books_wakes_and_is_named(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, {"Healthcare": 30, "Technology": 40}, {"Healthcare": 31, "Technology": 29})
    assert len(out) == 1 and out[0][0] == "INFO" and out[0][1].startswith("WAKE: Healthcare has 30 closed live")


def test_below_the_bar_it_shows_the_nearest_sector(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, {"Healthcare": 21, "Technology": 19}, {"Healthcare": 21, "Technology": 29})
    assert out == [("INFO", "nearest: Healthcare, live 21 / demo 21 closed (bar 30 in both)")]


def test_an_unreadable_database_did_not_evaluate(tmp_path, monkeypatch):
    bad = tmp_path / "not.db"
    bad.write_text("not a database")
    out = _run(tmp_path, monkeypatch, {}, {}, path=bad)
    assert out[0][0] == "WARNING" and "did not evaluate" in out[0][1]
