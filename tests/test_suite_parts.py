"""The suite in parts at once (tests/coverage/parts.py) and the nearest green tree (selection.py --nearest), 2026-12-25."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.coverage import parts
from tests.coverage import selection as sel

APEX = Path(__file__).resolve().parent.parent


def test_the_longest_file_goes_first_and_a_file_is_never_split():
    took = {"tests/test_a.py": 100, "tests/test_b.py": 60, "tests/test_c.py": 50, "tests/test_d.py": 5}
    ids = ["tests/test_d.py", "tests/test_a.py::one", "tests/test_b.py", "tests/test_a.py::two", "tests/test_c.py", "tests/test_new.py"]
    hands = parts.deal(ids, 2, took)
    assert hands == [["tests/test_a.py::one", "tests/test_a.py::two", "tests/test_c.py"], ["tests/test_b.py", "tests/test_new.py", "tests/test_d.py"]]
    assert sorted(i for h in hands for i in h) == sorted(ids)                       # every id once; the untimed file counted as an ordinary one
    assert parts.deal(ids[:1], 4, {}) == [["tests/test_d.py"]] and len(parts.deal(["a", "b", "c"], 9, {})) == 3
    assert parts.deal(["a", "b", "c"], 3, {"a": 0.0, "b": 0.0, "c": 0.0}) == [["a"], ["b"], ["c"]]           # no part is left without a file


def test_the_recordings_are_laid_together_as_one_process_would_have_written_them(tmp_path):
    a = {"tests": ["t1", "t3"], "map": {"f": [0, 1]}, "reads": {"x.json": [1]}, "lists": {}}
    b = {"tests": ["t2"], "map": {"f": [0], "g": [0]}, "reads": {}, "lists": {"data": [0]}}
    for name, d in (("a", a), ("b", b)):
        (tmp_path / name).write_text(json.dumps(d))
    parts.lay_together([tmp_path / "a", tmp_path / "b", tmp_path / "gone"], tmp_path / "out", as_map=True)
    assert json.loads((tmp_path / "out").read_text()) == {"tests": ["t1", "t2", "t3"], "map": {"f": [0, 1, 2], "g": [1]}, "reads": {"x.json": [2]}, "lists": {"data": [1]}}
    (tmp_path / "s1").write_text('[["a.py", "f"], ["b.py", "g"]]')
    (tmp_path / "s2").write_text('[["a.py", "f"]]')
    parts.lay_together([tmp_path / "s1", tmp_path / "s2"], tmp_path / "seen", as_map=False)
    assert json.loads((tmp_path / "seen").read_text()) == [["a.py", "f"], ["b.py", "g"]]


def test_the_tests_files_lie_in_memory_where_there_is_room_and_nothing_is_left(small, tmp_path):
    root, run = small
    assert parts.workplace(tmp_path / "none") is None and parts.workplace(tmp_path, room=0) == str(tmp_path) and parts.workplace(tmp_path, room=10 ** 18) is None
    (root / "tests/test_a.py").write_text("def test_where(tmp_path):\n    open('where.txt', 'w').write(str(tmp_path))\n")
    assert run("2", "tests/test_a.py", "tests/test_b.py").returncode == 0
    where = Path((root / "where.txt").read_text())
    assert "apex_parts_" in str(where) and not where.exists() and str(where).startswith(parts.workplace() or "/")


def test_a_stopped_runs_folder_is_swept_and_a_running_ones_is_left(tmp_path):
    for name in (f"apex_parts_{os.getpid()}_a", "apex_parts_4194999_b", "apex_parts_old", "other"):
        (tmp_path / name).mkdir()
    assert sorted(parts.sweep(tmp_path)) == ["apex_parts_4194999_b", "apex_parts_old"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"apex_parts_{os.getpid()}_a", "other"]


def test_the_times_are_read_by_file_and_the_slowest_are_told(tmp_path, monkeypatch):
    took = {"tests/a.py::one": 30.0, "tests/a.py::two": 10.0, "tests/b.py::one": 10.0}
    assert parts.by_file(took) == {"tests/a.py": 40.0, "tests/b.py": 10.0} == parts.by_file({"tests/a.py": 40.0, "tests/b.py": 10.0})
    assert parts.slowest(took, 1) == ["slowest: 1 of 3 tests took 30 of 50 seconds (60%)", "    30.0  tests/a.py::one"] and parts.slowest({}) == []
    monkeypatch.setattr(parts, "LAST", tmp_path / "none.json")
    monkeypatch.setattr(parts, "TIMES", tmp_path / "t.json")
    assert parts.times() == {}
    (tmp_path / "t.json").write_text(json.dumps(took))
    assert parts.times()["tests/a.py"] == 40.0


def test_one_summary_line_over_the_parts():
    line = parts.summary(["..\n10 passed, 1 skipped, 1 warning in 3.10s\n", "F\n1 failed, 4 passed, 2 warnings in 61.00s (0:01:01)\n", "Killed\n"], 65.2)
    assert line == "1 failed, 14 passed, 1 skipped, 3 warnings in 65.20s (0:01:05), 3 parts at once"


@pytest.fixture
def small(tmp_path):
    """A repository of four test files with the real runner in it."""
    for f in ("tests/coverage/parts.py", "tests/coverage/callmon.py"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(APEX / f, tmp_path / f)
    for k in "abcd":
        (tmp_path / f"tests/test_{k}.py").write_text("def test_one():\n    pass\ndef test_two():\n    pass\n")

    def run(*args, **env):
        return subprocess.run([sys.executable, "-m", "tests.coverage.parts", *args], cwd=tmp_path, capture_output=True, text=True, check=False,
                              env={**{k: v for k, v in os.environ.items() if not k.startswith("APEX_")}, "PYTHONPATH": str(tmp_path), **env})
    return tmp_path, run


def test_green_red_and_dead_parts(small):
    root, run = small
    r = run("3")
    assert r.returncode == 0 and r.stdout.splitlines()[-1].startswith("8 passed in ") and r.stdout.splitlines()[-1].endswith("3 parts at once"), r.stdout + r.stderr
    assert set(json.loads((root / "logs/test_times.json").read_text())) == {f"tests/test_{k}.py::test_{n}" for k in "abcd" for n in ("one", "two")}
    assert run("--write-times").returncode == 0 and set(json.loads((root / "tests/coverage/test_times.json").read_text())) == {f"tests/test_{k}.py" for k in "abcd"}
    (root / "tests/test_b.py").write_text("def test_one():\n    assert False, 'planted'\n")
    r = run("3")
    assert r.returncode == 1 and "FAILED tests/test_b.py::test_one" in r.stdout and "1 failed, 6 passed" in r.stdout.splitlines()[-1]
    (root / "tests/test_b.py").write_text("import os\nos._exit(9)\n")
    r = run("3")
    assert r.returncode == 9 and "ended with code 9 and no summary: tests/test_" in r.stdout                  # a part that dies is never green
    r = run("3", "tests/test_a.py::test_one", "tests/test_c.py")
    assert r.returncode == 0 and r.stdout.splitlines()[-1].startswith("3 passed in ") and "2 parts" in r.stdout.splitlines()[-1]
    assert run().returncode == 2


def _git(root, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True, env=env).stdout.strip()


def test_the_nearest_green_tree_whatever_branch_it_stood_on(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "master")

    def commit(**files):
        for k, v in files.items():
            (root / f"{k}.py").write_text(v)
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "x")
        return _git(root, "rev-parse", "HEAD")
    base = commit(a="1", b="1", c="1", d="1")
    _git(root, "checkout", "-qb", "work")
    far = commit(a="2", b="2", c="2")
    assert sel.nearest(base, root) == base                                             # nothing recorded yet
    sel.green_file(root).write_text(f"{base} full 2026-12-25\n{'0' * 40} full 2026-12-25\n{far} changed 2026-12-25\n")
    commit(d="2")
    assert sel.nearest(base, root) == far                                              # one file apart, against four from the base; a commit gone from the clone is passed over
    _git(root, "checkout", "-q", "master")
    (root / "a.py").write_text("3")
    assert sel.nearest(base, root) == base                                             # on another branch the base is nearer
    _git(root, "worktree", "add", "-q", str(tmp_path / "w"), "work")
    assert sel.green_file(tmp_path / "w") == sel.green_file(root)                      # one record for every worktree


def test_a_line_in_a_list_does_not_ask_for_the_whole_suite():
    assert sel.full_reason("tests/coverage/unexercised.txt") is None and sel.full_reason("tests/coverage/test_times.json") is None
    assert "the selection or the recorder" in sel.full_reason("tests/coverage/parts.py") and sel.full_reason("tests/conftest.py")


def test_github_and_the_local_script_run_the_same_runner():
    for f in (".github/workflows/tests.yml", ".github/workflows/tests-ahead.yml"):
        assert 'python -m tests.coverage.parts "$(nproc)"' in (APEX / f).read_text(encoding="utf-8"), f
    text = (APEX / "scripts/ci_local.sh").read_text(encoding="utf-8")
    assert text.count("-m tests.coverage.parts") == 3 and "--nearest" in text and "apex-green" in text and sel.GREEN == "apex-green"
