"""CHECK 120: demo knows whether each company it holds has reported, and sells what a report has held when its time is out (R241 a, 2026-12-24)."""
import sqlite3
from datetime import UTC, datetime

import pytest

from audit import _audit_core as core
from audit import checks_data as cd
from tests.book_cfg import demo_cfg

FRIDAY = datetime(2026, 11, 20, 21, 33, tzinfo=UTC)
MORNING = "2026-11-20T14:25:00+00:00"


def _run(tmp_path, monkeypatch, trades, asks, reports=(), hold=20, now=FRIDAY, tables=True):
    (tmp_path / "data").mkdir(exist_ok=True)
    c = sqlite3.connect(tmp_path / "data" / "apex.db")
    c.execute(f"CREATE TABLE trades (id INTEGER PRIMARY KEY, ticker TEXT, timestamp TEXT, outcome TEXT{', exit_due TEXT' if tables else ''})")
    for t, bought, due in trades:
        c.execute("INSERT INTO trades (ticker, timestamp, outcome, exit_due) VALUES (?, ?, 'OPEN', ?)", (t, bought, due)) if tables else c.execute("INSERT INTO trades (ticker, timestamp, outcome) VALUES (?, ?, 'OPEN')", (t, bought))
    if tables:
        c.execute("CREATE TABLE company_report_asks (ticker TEXT, asked_at TEXT, error TEXT)")
        c.execute("CREATE TABLE company_reports (ticker TEXT, answered_on TEXT)")
        c.executemany("INSERT INTO company_report_asks VALUES (?, ?, ?)", asks)
        c.executemany("INSERT INTO company_reports VALUES (?, ?)", reports)
    c.commit()
    c.close()
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    for m in (core, cd):
        monkeypatch.setattr(m, "REPO", tmp_path)
    monkeypatch.setattr(cd, "flag", core.flag)
    monkeypatch.setattr("backend.demo_config.get_demo_exit_config", lambda: demo_cfg({"report_hold_days": hold}))
    cd.check120(now)
    return [(f[2], f[4]) for f in core.findings if f[0] == 120]


OLD = "2026-11-16T15:00:00+00:00"


def test_names_that_were_asked_about_are_one_line_and_so_is_what_a_report_holds(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [("A", OLD, None), ("B", OLD, "TP")], [("A", MORNING, None), ("B", MORNING, None)], [("B", "2026-11-18")])
    assert out == [("INFO", "2026-11-20: 2 of 2 names asked, 1 trade(s) held by a report: B to 2026-12-17")]


def test_a_name_nobody_asked_about_is_a_warning(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [("A", OLD, None), ("B", OLD, None), ("C", OLD, None), ("D", OLD, None)],
               [("A", MORNING, None), ("B", "2026-11-19T14:25:00+00:00", None), ("C", MORNING, "TimeoutError: no answer")])
    assert [s for s, _ in out] == ["WARNING", "INFO"] and "3 of the names demo holds" in out[0][1]
    for said in ("B (last 2026-11-19T14:25)", "C (TimeoutError: no answer)", "D (never)"):
        assert said in out[0][1]
    assert "1 of 4 names asked" in out[1][1]


def test_the_days_question_is_not_missed_before_the_open(tmp_path, monkeypatch):
    """The audit also runs at noon in Stockholm, when the backend has not started: the day before is then the last one that could be asked."""
    asked = [("A", "2026-11-19T21:42:00+00:00", None)]
    early, opened = datetime(2026, 11, 20, 11, 6, tzinfo=UTC), datetime(2026, 11, 20, 14, 30, tzinfo=UTC)
    assert _run(tmp_path, monkeypatch, [("A", OLD, None)], asked, now=early) == [("INFO", "2026-11-19: 1 of 1 names asked, 0 trade(s) held by a report")]
    (tmp_path / "data" / "apex.db").unlink()
    assert _run(tmp_path, monkeypatch, [("A", OLD, None)], asked, now=opened)[0][0] == "WARNING"


def test_a_trade_that_stands_past_its_day_is_a_warning(tmp_path, monkeypatch):
    late = datetime(2026, 12, 18, 21, 33, tzinfo=UTC)
    out = _run(tmp_path, monkeypatch, [("B", OLD, "TP")], [("B", "2026-12-18T14:25:00+00:00", None)], [("B", "2026-11-18")], now=late)
    assert out[0][0] == "WARNING" and "still stand open: B #1 (TP)" in out[0][1]
    (tmp_path / "data" / "apex.db").unlink()
    assert _run(tmp_path, monkeypatch, [("B", OLD, "TP")], [("B", MORNING, None)], [("B", "2026-11-18")], hold=0)[0][0] == "WARNING"            # the key set back, and nothing sold it


@pytest.mark.parametrize("trades,tables", [([], True), ([("A", "2026-11-20T15:00:00+00:00", None)], True), ([("A", OLD, None)], False)])
def test_without_an_older_trade_or_before_the_tables_there_is_nothing_to_judge(tmp_path, monkeypatch, trades, tables):
    assert all(s == "INFO" for s, _ in _run(tmp_path, monkeypatch, trades, [], tables=tables))


def test_a_table_of_another_form_did_not_evaluate(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    c = sqlite3.connect(tmp_path / "data" / "apex.db")
    c.execute("CREATE TABLE trades (id INTEGER)")
    c.commit()
    c.close()
    monkeypatch.setattr(core, "findings", [])
    for m in (core, cd):
        monkeypatch.setattr(m, "REPO", tmp_path)
    monkeypatch.setattr(cd, "flag", core.flag)
    cd.check120(FRIDAY)
    assert [(f[2], "did not evaluate" in f[4]) for f in core.findings if f[0] == 120] == [("WARNING", True)]
