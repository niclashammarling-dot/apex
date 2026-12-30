"""audit/against_published.py: the audit's new findings before a push, held against its last published run (2026-12-27). Founding case:
five of the six warnings new on the night to 2026-12-23 were made by the day's own commits."""
import json
import subprocess

import pytest

from audit import against_published as ap


def state(*findings):
    return {"generated_at": "2026-12-26T11:01:54+00:00", "findings": [[n, f"check {n}", sev, where, text] for n, sev, where, text in findings]}


STOOD = (65, "WARNING", "data/regime_signal_trace.jsonl", "Communication: ceiling pin, session 1 — pre_clamp=0.9548 > 0.95")
UNREAD = (74, "WARNING", "tests/test_x.py:12", "hardcoded absolute date(s) beside a call")


def test_a_new_finding_on_a_changed_file_is_the_changes_own():
    now = state(STOOD, UNREAD, (22, "WARNING", "data/apex.db:sector_snapshots", "none in the session of 2026-12-24"),
                (99, "INFO", "tests/test_x.py", "told and nothing more"), (32, "WARNING", ".git/", "2 commit(s) ahead"))
    by_change, other = ap.new_findings(now, state(STOOD), {"tests/test_x.py"})
    assert [f[0] for f in by_change] == [74] and [f[0] for f in other] == [22]


def test_a_finding_whose_numbers_have_moved_is_the_same_one():
    moved = (65, "WARNING", "data/regime_signal_trace.jsonl", "Communication: ceiling pin, session 3 — pre_clamp=0.9711 > 0.95")
    assert ap.new_findings(state(moved), state(STOOD), {"data/regime_signal_trace.jsonl"}) == ([], [])
    other_sector = (65, "WARNING", "data/regime_signal_trace.jsonl", "Healthcare: ceiling pin, session 1 — pre_clamp=0.9548 > 0.95")
    assert len(ap.new_findings(state(other_sector), state(STOOD), set())[1]) == 1


@pytest.fixture
def files(tmp_path, monkeypatch):
    def write(now, published):
        (tmp_path / "now.json").write_text(json.dumps(now))
        (tmp_path / "pub.json").write_text(json.dumps(published))
        return ["HEAD", "--now", str(tmp_path / "now.json"), "--published", str(tmp_path / "pub.json")]
    monkeypatch.setattr(ap, "_git", lambda *a: "tests/test_x.py\n")
    return write


def test_the_run_fails_on_the_changes_own_and_on_nothing_else(files, capsys):
    assert ap.main(files(state(STOOD, UNREAD), state(STOOD))) == 1
    assert "NEW BY THIS CHANGE — CHECK 74 WARNING tests/test_x.py:12" in capsys.readouterr().out
    assert ap.main(files(state(STOOD, (22, "WARNING", "data/apex.db", "x")), state(STOOD))) == 0
    assert "0 new by this change, 1 new elsewhere, 0 blind, against the run of 2026-12-26T11:01" in capsys.readouterr().out


def test_a_check_that_does_not_find_its_code_any_more_fails_the_run(files, capsys):
    assert ap.main(files({**state(STOOD), "blind": [["check10", "def get_ticker_daily_scores"]]}, state(STOOD))) == 1
    out = capsys.readouterr().out
    assert "BLIND — check10 looks for 'def get_ticker_daily_scores'" in out and "1 blind" in out


def test_no_published_state_is_said_and_never_read_as_clean(monkeypatch, capsys):
    def gone(*a):
        raise subprocess.CalledProcessError(128, "git show")
    monkeypatch.setattr(ap, "_git", gone)
    assert ap.main(["HEAD"]) == 2 and "AUDIT: not compared" in capsys.readouterr().out


def test_the_local_run_ends_with_it():
    sh = (ap.REPO / "scripts/ci_local.sh").read_text()
    assert sh.count("audit_start \"$1\"") == 1 and sh.count("audit_start \"$base\"") == 2 and sh.count("\n    audit_gate\n") == 1 and sh.count("\n        audit_gate\n") == 1


def test_it_reads_the_repository_it_stands_in():
    assert ap._git("rev-parse", "--show-toplevel").strip() == str(ap.REPO)
    with pytest.raises(subprocess.CalledProcessError):
        ap._git("show", "origin/no-such-branch:latest.json")
