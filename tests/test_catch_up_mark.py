"""A demo catch-up close is marked in its own column, and the Friday bundle counts them (R157 b, R105 b; 2026-11-29).

Why a column, not an exit_reason suffix: demo's win cooloff reads exit_reason IN ('TP', 'TSL') (db.py,
get_recently_exited_tickers); a suffix that reader missed would end the win cooloff after a caught-up win, silently.
The control for that reason is the cooloff reading a caught-up TP win as a win.
"""
import sqlite3
from datetime import UTC, datetime, timedelta

from audit import bundle
from backend import db

NOW = datetime(2026, 11, 27, 22, 0, tzinfo=UTC)


def _open(ticker: str) -> int:
    return db.insert_trade({"timestamp": (NOW - timedelta(days=2)).isoformat(), "ticker": ticker, "sector": "Energy",
                            "action": "BUY", "price": 100.0, "shares": 2.0, "amount": 200.0, "signal_score": 0.7,
                            "sentiment_score": 0.7, "claude_confidence": 0.8, "claude_reasoning": "t",
                            "outcome": "OPEN", "pnl": None})


def test_a_catch_up_close_is_marked_and_keeps_its_exit_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "c.db")
    db.init_db()
    a, b = _open("AAA"), _open("BBB")
    at = datetime.now(UTC).isoformat()
    db.close_trade(a, 106.0, 12.0, "WIN", "TP", at, catch_up=True)
    db.close_trade(b, 94.0, -12.0, "LOSS", "SL", at)
    rows = dict(sqlite3.connect(tmp_path / "c.db").execute("SELECT ticker, exit_catch_up FROM trades").fetchall())
    assert rows == {"AAA": 1, "BBB": 0}
    other, won = db.get_recently_exited_tickers(sl_hours=24, tp_hours=168)
    assert won == {"AAA"} and other == {"BBB"}          # the win cooloff still reads the caught-up TP as a win


def _trades_db(path, with_column=True, rows=()):
    conn = sqlite3.connect(path)
    extra = ", exit_catch_up INTEGER DEFAULT 0" if with_column else ""
    conn.execute(f"CREATE TABLE trades (ticker TEXT, exit_reason TEXT, exited_at TEXT, pnl REAL{extra})")
    for r in rows:
        conn.execute("INSERT INTO trades VALUES (?, ?, ?, ?, ?)", r)
    conn.commit()
    conn.close()
    return path


def test_the_bundle_counts_this_weeks_catch_up_closes(tmp_path):
    p = _trades_db(tmp_path / "a.db", rows=[("AAA", "TP", (NOW - timedelta(days=1)).isoformat(), 12.0, 1),
                                            ("OLD", "SL", (NOW - timedelta(days=9)).isoformat(), -5.0, 1),
                                            ("BBB", "SL", (NOW - timedelta(days=1)).isoformat(), -12.0, 0)])
    out = bundle.catch_up_items(NOW, p)
    assert len(out) == 1 and out[0]["severity"] == "WARNING"
    assert out[0]["text"].startswith("1 demo close(s) made by the exit catch-up this week: AAA TP")
    assert bundle.catch_up_items(NOW, _trades_db(tmp_path / "b.db", rows=[])) == []


def test_a_missing_column_or_database_is_a_warning_not_silence(tmp_path):
    out = bundle.catch_up_items(NOW, _trades_db(tmp_path / "c.db", with_column=False))
    assert out[0]["key"] == "book:catch_up:column_missing" and out[0]["severity"] == "WARNING"
    out = bundle.catch_up_items(NOW, tmp_path / "absent.db")
    assert out[0]["key"] == "book:catch_up:db_missing"
