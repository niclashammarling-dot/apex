"""audit/pattern_reach.py: a check whose code has moved says nothing and reads as clean (2026-12-27). Founding control: CHECK 10 looks for
`get_ticker_daily_scores` in backend/db.py, and it stood there until that file was split the same day."""
import importlib.util
import json
import re
import subprocess

import pytest

from audit import pattern_reach as pr

CHECKS = '''
import re
from pathlib import Path
REPO = Path({repo!r})
OPEN = re.compile(r"open_position\\((\\d+)\\)")

def _source():
    p = REPO / "backend/db.py"
    return p.read_text()

def check10():
    m = re.search(r"def daily_scores.*?days=(\\d+)", _source(), re.S)
    if m and int(m[1]) < 180:
        raise AssertionError("short")
    return OPEN.findall(_source())

def check12():
    """The other ways of asking, each of the whole text."""
    whole = re.compile(r"(?s).*shadow.*")
    assert whole.pattern and whole.groups == 0
    return [bool(whole.match(_source())), bool(whole.fullmatch(_source())), len(list(re.finditer(r"lock_[a-z]+", _source())))]

def check11():
    assert "lock_codes" in _source() or True
    return [re.search(r"nothing_like_it", _source()), re.sub(OPEN, "", "x"), re.split(r",", "a,b"), re.search(r"def daily", "a line")]

def run():
    check10()
    check11()
    return check12()
'''


@pytest.fixture
def repo(tmp_path):
    """run(files) -> the reach of a small module of checks over a repository that holds them."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "checks_x.py").write_text(CHECKS.format(repo=str(tmp_path)))
    spec = importlib.util.spec_from_file_location("checks_x", tmp_path / "checks_x.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def run(**files):
        for rel, text in files.items():
            p = tmp_path / "backend" / f"{rel}.py"
            p.parent.mkdir(exist_ok=True)
            p.write_text(text + "\n# " + "x" * 500)
        subprocess.run(["git", "-C", str(tmp_path), "add", "backend"], check=True)
        r = pr.Reach([mod], tmp_path)
        with r.watch():
            r.said = mod.run()
        assert mod.re is re and isinstance(mod.OPEN, re.Pattern) and mod.check10.__name__ == "check10", "the module is put back"
        return r
    return run


def test_code_that_moved_leaves_its_check_blind_and_is_told(repo):
    db = "def daily_scores(days=200): ...\nopen_position(3)\nlock_codes"
    then = repo(db=db).measure()
    assert then == {"check10": {"re": ["def daily_scores.*?days=(\\d+)", "open_position\\((\\d+)\\)"]}, "check11": {"in": ["lock_codes"]},
                    "check12": {"re": ["lock_[a-z]+"]}}
    assert repo(db=db + "\none line more").blind(then) == []
    moved = repo(db="open_position(3)\nlock_codes", db_gate="def daily_scores(days=200): ...")
    assert moved.blind(then) == [("check10", "def daily_scores.*?days=(\\d+)")], "it stands elsewhere, and the check looks where it stood"
    assert repo(db="def daily_scores(days=200): ...\nopen_position(3)", db_gate="").blind(then) == [("check11", "lock_codes"), ("check12", "lock_[a-z]+")]


def test_a_watched_pattern_answers_as_an_unwatched_one_in_every_way_of_asking(repo):
    r = repo(db="shadow\nlock_codes\nlock_path")
    assert r.said == [True, True, 2] and r.measure()["check12"]["re"] == ["(?s).*shadow.*", "lock_[a-z]+"]


def test_the_run_by_hand_writes_the_measure_and_then_tells_what_went(repo, tmp_path, monkeypatch, capsys):
    db = "def daily_scores(days=200): ...\nopen_position(3)\nlock_codes"
    mod, = repo(db=db).modules
    monkeypatch.setattr(pr, "modules", lambda: [mod])
    monkeypatch.setattr(pr, "REPO", tmp_path)
    monkeypatch.setattr(pr, "MEASURE", tmp_path / "reach.json")
    monkeypatch.setattr(pr.Reach.__init__, "__defaults__", (tmp_path,))
    assert pr.main(["--write"]) == 0 and "4 of 3 checks, 0 blind" in capsys.readouterr().out
    (tmp_path / "backend/db.py").write_text("open_position(3)\nlock_codes\n# " + "x" * 500)
    assert pr.main([]) == 1
    out = capsys.readouterr().out
    assert "BLIND: check10: 'def daily_scores" in out and "1 blind" in out


def test_what_left_the_check_itself_is_not_blind(repo):
    r = repo(db="def daily_scores(days=200): ...\nopen_position(3)\nlock_codes")
    assert r.blind({"check10": {"re": ["a pattern the check had last week"]}}) == []


def test_the_measure_holds_nothing_that_the_checks_no_longer_say():
    measured = json.loads(pr.MEASURE.read_text(encoding="utf-8"))
    strings, _ = pr.Reach(pr.modules()).asked()
    assert sum(len(v) for d in measured.values() for v in d.values()) > 50 and "check10" in measured
    assert [s for d in measured.values() for v in d.values() for s in v if s not in strings] == [], "python -m audit.pattern_reach --write"
