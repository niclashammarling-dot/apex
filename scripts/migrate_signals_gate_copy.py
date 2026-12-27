"""The locks' verdicts leave the table of scores, their rows kept in a file first (2026-12-27; lock labels phase 4b M7).

Until 2026-12-23 demo's gate wrote its verdicts on `signals` a second time. The columns left the schema that day, not the production table: every
row since got a 0 in four of them, which reads as a no from the sentiment and from Claude, and it misled a reader on 12-25. Nothing in the app
reads them; demo_gate_history holds every verdict (a row evaluated twice kept only its last one here).

    venv/bin/python scripts/migrate_signals_gate_copy.py --db PATH --out FILE.csv.gz [--production]

Writes every row that holds a verdict (id, timestamp, ticker and the columns) to FILE and reads it back, then drops the columns in one
transaction, which is undone unless every other column of every row is as it was. data/apex.db asks for --production and a silent port 8000.
A database without the columns is left alone. exit 0; 1 when undone; 2 when refused.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import socket
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ("l3_score_pass", "l4_sentiment_pass", "l5_positioning_pass", "l6_review_pass")                                      # 0 where nothing was written
COLUMNS = (*FLAGS, "gate_decision", "stop_code", "rule_states", "decision_reason", "l5_positioning_checks", "l4_sentiment_summary",
           "l4_sentiment_score", "l4_sentiment_conviction", "l1_eligibility_reason")


def columns(conn: sqlite3.Connection) -> list[str]:
    return [r[1] for r in conn.execute("PRAGMA table_info(signals)")]


def digest(conn: sqlite3.Connection, names: list[str]) -> str:
    """Every row's values in `names`, as one hash."""
    h = hashlib.sha256()
    for row in conn.execute(f"SELECT {', '.join(names)} FROM signals ORDER BY id"):
        h.update(repr(tuple(row)).encode())
    return h.hexdigest()


def keep(conn: sqlite3.Connection, gone: list[str], out: Path) -> int:
    """The rows that hold a verdict, in FILE; returns how many, after reading them back."""
    said = " OR ".join(f"COALESCE({c}, 0) != 0" if c in FLAGS else f"{c} IS NOT NULL" for c in gone)
    head = ["id", "timestamp", "ticker", *gone]
    rows = [["" if v is None else str(v) for v in r] for r in conn.execute(f"SELECT {', '.join(head)} FROM signals WHERE {said} ORDER BY id")]
    text = io.StringIO()
    csv.writer(text).writerows([head, *rows])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(gzip.compress(text.getvalue().encode("utf-8")))
    back = list(csv.reader(io.StringIO(gzip.decompress(out.read_bytes()).decode("utf-8"), newline="")))
    if back != [head, *rows]:
        raise ValueError(f"{out} does not read back as it was written")
    return len(rows)


def drop(conn: sqlite3.Connection, gone: list[str]) -> bool:
    """The columns out in one transaction; False, and nothing done, when another column changed."""
    rest = [c for c in columns(conn) if c not in gone]
    before = digest(conn, rest)
    conn.execute("BEGIN IMMEDIATE")
    try:
        for c in gone:
            conn.execute(f"ALTER TABLE signals DROP COLUMN {c}")
        same = columns(conn) == rest and digest(conn, rest) == before
    except BaseException:
        conn.rollback()
        raise
    conn.commit() if same else conn.rollback()
    return same


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--production", action="store_true")
    a = ap.parse_args(argv)
    if a.db.resolve() == (ROOT / "data/apex.db").resolve():
        with socket.socket() as s:
            served = s.connect_ex(("127.0.0.1", 8000)) == 0
        if served or not a.production:
            print("refused: " + ("the backend answers on port 8000" if served else "data/apex.db asks for --production"))
            return 2
    if a.out.exists():
        print(f"refused: {a.out} exists")
        return 2
    conn = sqlite3.connect(a.db, timeout=30, isolation_level=None)
    try:
        gone = [c for c in COLUMNS if c in columns(conn)]
        if not gone:
            print("nothing to do: the columns are gone")
            return 0
        kept = keep(conn, gone, a.out)
        total = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
        same = drop(conn, gone)
    finally:
        conn.close()
    print(f"{kept} of {total} rows kept in {a.out}; " + (f"{len(gone)} columns dropped, every other value as it was" if same else "undone: another column changed"))
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
