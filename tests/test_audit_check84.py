"""CHECK 84 — L6 REVIEW judges the position count again (re-aimed 2026-12-23 as the reader of R177 a; until then: a stale
count at execution)."""
import sqlite3
from datetime import date

import pytest

TODAY = date(2026, 12, 29)
CLAUDE, OVERFLOW = "FILTERED_L6_REVIEW_CLAUDE", "FILTERED_L2_RISK_OVERFLOW"
FULL = "Portfolio is at the maximum position limit (9/9 open positions), making entry mechanically impossible."


def _run84(tmp_path, monkeypatch, live=(), demo=(), today=TODAY):
    """Rows: (timestamp, ticker, l6_review_pass, stop_code, reasoning)."""
    from audit import _audit_core as core
    from audit import checks_gate as cg
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True, exist_ok=True)
    (repo / "data/apex.db").unlink(missing_ok=True)
    conn = sqlite3.connect(repo / "data/apex.db")
    for table, rows in (("live_gate_history", live), ("demo_gate_history", demo)):
        conn.execute(f"CREATE TABLE {table} (timestamp TEXT, ticker TEXT, l6_review_pass INTEGER, stop_code TEXT, decision_reason TEXT)")
        conn.executemany(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?)", rows)
    conn.commit()
    conn.close()
    monkeypatch.setattr(cg, "REPO", repo)
    monkeypatch.setattr(core, "REPO", repo)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check84(today)
    return [(f[2], f[4]) for f in core.findings if f[0] == 84]


@pytest.mark.parametrize("book", ["live", "demo"])
def test_a_rejection_that_names_the_count_is_a_warning_in_either_book(tmp_path, monkeypatch, book):
    out = _run84(tmp_path, monkeypatch, **{book: [("2026-12-28T15:00:00+00:00", "ODFL", 0, CLAUDE, FULL)]})
    assert [s for s, _ in out] == ["WARNING", "INFO"]
    assert f"1 {book} rejection(s)" in out[0][1] and 'ODFL "maximum position"' in out[0][1]


def test_other_rejections_and_approvals_are_only_counted(tmp_path, monkeypatch):
    live = [("2026-12-28T15:00:00+00:00", "PSA", 0, CLAUDE, "Four consecutive L5 positioning failures on the same date."),
            ("2026-12-28T15:20:00+00:00", "DLR", 1, "TRADE_EXECUTED", "All gates clear: 5 open positions vs limit of 9."),
            ("2026-12-28T15:40:00+00:00", "MSFT", 1, "TRADE_EXECUTED", "Drawdown is negative; the sector has room."),
            ("2026-12-28T15:50:00+00:00", "HWM", None, OVERFLOW, None)]                    # Claude was never asked
    assert _run84(tmp_path, monkeypatch, live=live) == [
        ("INFO", "since 2026-12-27: live 3 judged, 1 approval(s) name the count; demo 0 judged, 0 approval(s) name the count")]


def test_a_rejection_from_before_the_change_is_not_read(tmp_path, monkeypatch):
    row = ("2026-12-22T15:00:00+00:00", "ODFL", 0, CLAUDE, FULL)
    assert [s for s, _ in _run84(tmp_path, monkeypatch, live=[row], today=date(2026, 12, 23))] == ["INFO"]


def test_every_wording_of_the_count_on_record_is_recognised():
    from audit.checks_gate import _C84_CITED
    for said in ("7 of 8 max positions used (one slot available)", "open_positions (8) equals max_positions (8)", "4 open positions vs 9 max",
                 "Open positions are at the hard limit (9/9)", "at the maximum position limit of 10", "equal to risk_limits.max_positions",
                 "9/9 positions"):
        assert _C84_CITED.search(said), said
    for other in ("four consecutive L5 positioning failures", "Position sized modestly below maximum", "sector risk limits have adequate headroom",
                  "a full-size entry at risk_limits.max_position_size", "the maximum position size"):
        assert not _C84_CITED.search(other), other
