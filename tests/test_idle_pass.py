"""The biweekly pass over checks that stand by (scripts/idle_pass.py): the history, the chain's verdict and the empty subject,
each against a known case; and check 97 and 111 followed through the whole chain on a copy."""
import json
import sqlite3
from datetime import date, datetime

import pytest

from scripts import idle_pass as ip


def test_the_history_counts_runs_that_were_idle():
    states = {"a1": {"generated_at": "2026-12-17T21:35", "findings": []},                              # before the field
              "b2": {"generated_at": "2026-12-18T21:35", "idle": [[97, "Exit checks", "x.py", "too early"]]},
              "c3": {"generated_at": "2026-12-19T21:35", "idle": [[97, "Exit checks", "x.py", "not a session day"], [111, "Midday", "x.py", "no day due"]]}}

    def show(what, ref, *_):
        return "c3\nb2\na1\n" if what == "log" else json.dumps(states[ref.split(":")[0]])
    got = ip.idle_nights(ip.history(show))
    assert (got[97]["idle"], got[97]["of"], got[97]["first"], got[97]["last"]) == (2, 2, "2026-12-18T21:35", "2026-12-19T21:35")
    assert got[97]["reasons"] == {"too early", "not a session day"} and got[111]["idle"] == 1


def _chain(**kw):
    return {"called_by_the_audit": True, "idle": [], "state": [[1, "n", "WARNING", "w", "text"]], "bundle": ["CHECK 1 n: text"], **kw}


QUIET = _chain(state=[], bundle=[])


@pytest.mark.parametrize("fired, quiet, says", [
    (_chain(), QUIET, None),
    (_chain(called_by_the_audit=False), QUIET, "no run() calls"),
    (_chain(idle=[[1, "n", "w", "a weekend"]], state=[], bundle=[]), QUIET, "idle with the fault in place: a weekend"),
    (_chain(state=[], bundle=[]), QUIET, "gave no finding"),
    (_chain(bundle=[]), QUIET, "did not reach the bundle"),
    (_chain(), _chain(), "fires without the fault too"),
    (_chain(), _chain(state=[], bundle=[], idle=[[1, "n", "w", "a weekend"]]), "quiet says nothing"),
])
def test_the_verdict_names_the_link_that_broke(fired, quiet, says):
    got = ip.verdict(fired, quiet)
    assert got == [] if says is None else says in "; ".join(got)


def test_a_check_without_a_fault_written_for_it_fails_the_pass(monkeypatch, tmp_path):
    from contextlib import nullcontext
    monkeypatch.setattr(ip, "copy_of_the_repository", lambda: nullcontext(tmp_path))
    said = []
    assert ip.run([9999], log=said.append) == 1 and "NO FAULT WRITTEN" in said[0]


def test_an_empty_subject_is_told_from_a_quiet_one():
    none = {"rows": 0, "files": {}, "tables": {}}
    seen = {"1": {**none, "rows": 5}, "2": {**none, "files": {"a.py": 900}}, "3": {**none, "tables": {"t": 40}}, "4": {**none, "tables": {"gone": 0}},
            "5": {**none, "files": {"empty.log": 0}}, "6": none, "7": none}
    assert [ip.rests_on(seen[k]) for k in "123"] == ["rows", "files", "a table with nothing it looks for"]
    assert ip.without_a_subject({"seen": seen, "found": [6], "skipped": [], "idle": [7]}) == [4, 5]     # a finding or an idle word is not silence


def test_the_faults_change_the_copy_and_nothing_else(tmp_path):
    (tmp_path / "data").mkdir()
    db = sqlite3.connect(tmp_path / "data/apex.db")
    with db:
        db.execute("CREATE TABLE trades (id INTEGER, ticker TEXT, outcome TEXT, timestamp TEXT, exited_at TEXT, exits_checked_at TEXT)")
        db.executemany("INSERT INTO trades VALUES (?, ?, ?, ?, ?, ?)", [(1, "A", "OPEN", "x", None, "x"), (2, "B", "WIN", "x", "y", "x")])
    now = ip.exit_checks_stopped(tmp_path, True)["now"]
    rows = db.execute("SELECT id, outcome, exits_checked_at FROM trades ORDER BY id").fetchall()
    assert [r[:2] for r in rows] == [(1, "WIN"), (2, "OPEN")] and (now - datetime.fromisoformat(rows[1][2])).total_seconds() == 3.5 * 3600
    ip.exit_checks_stopped(tmp_path, False)
    assert (now - datetime.fromisoformat(db.execute("SELECT exits_checked_at FROM trades WHERE id = 2").fetchone()[0])).total_seconds() == 1800
    db.close()
    assert isinstance(ip.midday_run_missing(tmp_path, True)["today"], date) and len(list((tmp_path / "logs").glob("*.log"))) == 6
    ip.midday_run_missing(tmp_path, False)
    assert len(list((tmp_path / "logs").glob("*.log"))) == 7
