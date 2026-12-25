"""CHECK 114: every score of the day was reckoned on a series with every finished session in it (2026-12-23: Yahoo left out 12-22 on 107 of 107
names; backend/data/daily_bars.py)."""
import sqlite3

import pytest

from audit import _audit_core as core
from audit import checks_data as cd


def _run(tmp_path, monkeypatch, polls, columns="bars_put_back INTEGER, bars_lacking INTEGER"):
    (tmp_path / "data").mkdir(exist_ok=True)
    c = sqlite3.connect(tmp_path / "data" / "apex.db")
    c.execute(f"CREATE TABLE signals (timestamp TEXT, ticker TEXT, {columns})")
    for ts, laid, lacking, n in polls:
        for k in range(n):
            row = (ts, f"N{k}", None if laid is None else int(k < laid), None if lacking is None else int(k < lacking))
            c.execute("INSERT INTO signals VALUES (?,?,?,?)", row)
    c.commit()
    c.close()
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    for m in (core, cd):
        monkeypatch.setattr(m, "REPO", tmp_path)
    monkeypatch.setattr(cd, "flag", core.flag)
    cd.check114()
    return [(f[2], f[4]) for f in core.findings if f[0] == 114]


IN, LATER, BEFORE = "2026-12-23T14:45:00+00:00", "2026-12-23T15:00:00+00:00", "2026-12-23T13:15:00+00:00"


def test_a_day_whose_series_were_whole_is_one_line(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [(IN, 0, 0, 20), (LATER, 0, 0, 20)])
    assert out == [("INFO", "2026-12-23: 2 polls; Yahoo's series held every finished session")]


def test_a_session_laid_in_is_told_and_is_no_warning(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [(IN, 20, 0, 20), (LATER, 0, 0, 20)])
    assert [s for s, _ in out] == ["INFO"] and "laid in from Alpaca in 1 of them, on at most 20 names" in out[0][1]


def test_a_hole_alpaca_did_not_fill_is_a_warning_that_counts_the_polls(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [(IN, 0, 20, 20), (LATER, 18, 1, 20)])               # one halted name of twenty is no hole in the source
    assert [s for s, _ in out] == ["WARNING", "INFO"] and "1 of 2 polls" in out[0][1] and "20 of 20 names" in out[0][1]


def test_scores_that_stopped_saying_are_a_warning_and_the_poll_before_the_open_is_not_read(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [(BEFORE, 0, 20, 20), (IN, None, None, 20)])
    assert len(out) == 1 and out[0][0] == "WARNING" and "none of 20 scores says" in out[0][1]


@pytest.mark.parametrize("polls", [[], [(BEFORE, 0, 20, 20)]])
def test_without_a_poll_in_a_session_there_is_nothing_to_judge(tmp_path, monkeypatch, polls):
    assert [s for s, _ in _run(tmp_path, monkeypatch, polls)] in ([], ["INFO"])


def test_a_table_without_the_columns_did_not_evaluate(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [(IN, 0, 0, 3)], columns="a INTEGER, b INTEGER")
    assert len(out) == 1 and out[0][0] == "WARNING" and "did not evaluate" in out[0][1]


def test_the_card_gets_each_days_polls_and_a_day_that_does_not_say_is_told_apart(tmp_path, monkeypatch):
    """/api/ops/freshness, the SIGNAL FRESHNESS card's last column (its words: frontend/src/__tests__/names.test.jsx)."""
    from datetime import datetime, timedelta, timezone

    from backend import db
    from backend.routers.signals_router import get_signal_freshness
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "f.db")
    db.init_db()
    at = datetime.now(timezone.utc) - timedelta(days=2)
    c = db.get_db()
    for back, laid, lacking in ((0, 1, 0), (0, 0, 0), (1, 0, 1), (2, None, None)):
        ts = (at - timedelta(days=back, minutes=5 * (laid or 0))).isoformat()
        for t in ("AAA", "BBB"):
            c.execute("INSERT INTO signals (timestamp, ticker, sector, price, signal_score, bars_put_back, bars_lacking) VALUES (?,?,'Technology',1.0,0.5,?,?)", (ts, t, laid, lacking))
        c.execute("INSERT INTO gate_cycles (job, started_at, trigger, reason, outcome) VALUES ('run_gate', ?, 'scheduler', 'evaluated', 'ok')", (ts,))
    c.commit()
    c.close()
    got = [s["series"] for s in get_signal_freshness(days=10)["sessions"]]
    assert got == [{"polls": 2, "laid": 1, "lacking": 0}, {"polls": 1, "laid": 0, "lacking": 1}, {"polls": 0, "laid": 0, "lacking": 0}]


def test_the_two_sources_are_told_and_a_week_without_the_added_prices_is_a_warning(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from backend import db
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "data" / "apex.db")
    db.init_db()
    at = (datetime.now(timezone.utc) - timedelta(days=3)).replace(hour=15, minute=0)
    for k in range(3):
        db.insert_price_poll({"at": (at + timedelta(minutes=15 * k)).isoformat(), "source": "yahoo", "added": 78, "added_scored": 70, "beside": 93, "first_same": 13, "other_side": 1})
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "elsewhere.db")
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    for m in (core, cd):
        monkeypatch.setattr(m, "REPO", tmp_path)
    monkeypatch.setattr(cd, "flag", core.flag)
    cd.check114()
    out = [(f[2], f[4]) for f in core.findings if f[0] == 114]
    assert [s for s, _ in out][:2] == ["WARNING", "INFO"] and "210 of 234 prices of the added names" in out[0][1] and "in 3 of 3 polls, 3 of 279 names" in out[1][1]
    assert db.DB_PATH == tmp_path / "elsewhere.db"                                          # the check reads the file it was given and leaves the module as it was



def test_no_poll_with_demos_order_is_told_as_nothing_to_judge(tmp_path, monkeypatch, capsys):
    """12-24: "the same but for one in 0 of 0 polls … not within R235's limits", a verdict on nothing (found 12-25 among the INFO lines)."""
    from datetime import datetime, timedelta, timezone

    from backend import db
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "data" / "apex.db")
    db.init_db()
    at = (datetime.now(timezone.utc) - timedelta(days=3)).replace(hour=15, minute=0)
    db.insert_price_poll({"at": at.isoformat(), "source": "yahoo", "added": 0, "added_scored": 0, "beside": 83, "first_same": None, "other_side": 0})
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    for m in (core, cd):
        monkeypatch.setattr(m, "REPO", tmp_path)
    monkeypatch.setattr(cd, "flag", core.flag)
    cd.check114()
    said = next(f[4] for f in core.findings if f[0] == 114)
    assert "not laid side by side yet" in said and "within" not in said and "0 of 83 names" in said
    from scripts import price_sources
    lines = []
    assert price_sources.beside_since(None, log=lines.append) == 0
    assert "no poll with demo's order in it yet, so no verdict" in lines[0]
