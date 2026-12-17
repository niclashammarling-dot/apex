"""
scripts/ci_local.sh and its parts (2026-12-12, R180 d; prep vault raw/notes/2026-12/2026-12-08-apex-r180-ci-local-prep.md
build list a-c2; R185.3; R186 a). The selection and the changed-only ratchet run against a throwaway git repository, so
no test reads this repo's diff or writes its logs/.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.coverage import ratchet as r
from tests.coverage import selection as sel

APEX = Path(__file__).resolve().parent.parent
CI_LOCAL = APEX / "scripts" / "ci_local.sh"


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    files = {
        "backend/mod.py": "def a():\n    return 1\n\n\ndef b():\n    return 2\n",
        "backend/other.py": "def c():\n    return 3\n",
        "audit/CHECKS.md": "| 1 | x |\n",
        "tests/__init__.py": "",
        "tests/book_cfg.py": "CFG = 1\n",
        "tests/test_mod.py": "from backend.mod import a\n\ndef test_a():\n    assert a() == 1\n",
        "tests/test_other.py": "import backend.other\n\ndef test_c():\n    assert backend.other.c() == 3\n",
        "tests/test_cfg_user.py": "from tests import book_cfg\n\ndef test_cfg():\n    assert book_cfg.CFG\n",
        "tests/test_checks_doc.py": "def test_doc():\n    assert open('audit/CHECKS.md')  # reads audit/CHECKS.md\n",
        "tests/fixtures/case.json": "{}\n",
        "tests/test_fixture_user.py": "def test_f():\n    open('tests/fixtures/case.json')\n",
        "tests/conftest.py": "",
    }
    for p, t in files.items():
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text(t)
    _git(tmp_path, "init", "-q", str(root))
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return root


def _select(repo, cmap=None):
    mp = repo / "map.json"
    if cmap is not None:
        mp.write_text(json.dumps(cmap))
    return sel.select("HEAD", mp, root=repo)


def test_pre_push_selects_a_test_naming_a_changed_path(repo):
    """R185.3: a test that reads a register as data is selected when the register changes."""
    (repo / "audit/CHECKS.md").write_text("| 1 | y |\n")
    s, _ = _select(repo)
    assert s == ["tests/test_checks_doc.py"]


def test_a_conftest_change_selects_the_whole_suite(repo):
    (repo / "tests/conftest.py").write_text("# changed\n")
    s, _ = _select(repo)
    assert s and s[0].startswith("FULL tests/conftest.py")


def test_a_shared_helper_change_selects_its_importers(repo):
    (repo / "tests/book_cfg.py").write_text("CFG = 2\n")
    s, _ = _select(repo)
    assert s == ["tests/test_cfg_user.py"]


def test_a_fixture_named_by_no_test_runs_the_whole_suite_and_a_named_one_its_readers(repo):
    (repo / "tests/fixtures/case.json").write_text("{\"x\": 1}\n")
    s, _ = _select(repo)
    assert s == ["tests/test_fixture_user.py"]
    (repo / "tests/fixtures/orphan.json").write_text("{}\n")
    _git(repo, "add", "tests/fixtures/orphan.json")
    s, _ = _select(repo)
    assert s[0].startswith("FULL tests/fixtures/orphan.json")


def test_a_changed_function_takes_its_mapped_tests_and_an_unmapped_one_its_importers(repo):
    (repo / "backend/mod.py").write_text("def a():\n    return 10\n\n\ndef b():\n    return 2\n")
    cmap = {"tests": ["tests/test_mod.py::test_a", "tests/test_other.py::test_c"],
            "map": {"backend/mod.py::a": [0], "backend/other.py::c": [1]}}
    s, info = _select(repo, cmap)
    assert s == ["tests/test_mod.py::test_a"]                      # mapped: the node id, not the file
    (repo / "backend/other.py").write_text("def c():\n    return 3\n\n\ndef d():\n    return 4\n")
    s, _ = _select(repo, cmap)
    assert "tests/test_other.py" in s                              # d is unmapped: the module's importers


def test_a_missing_map_is_said_and_importers_stand_in(repo):
    (repo / "backend/mod.py").write_text("def a():\n    return 10\n\n\ndef b():\n    return 2\n")
    s, info = _select(repo)
    assert any(l.startswith("MAP: missing") for l in info)
    assert s == ["tests/test_mod.py"]


def test_nothing_changed_selects_nothing(repo):
    s, info = _select(repo)
    assert s == [] and "changed functions 0" in info[-1]


def test_changed_only_ratchet_judges_changed_functions_and_the_whole_baseline_for_exercised(repo):
    """Prep item 4: the 581 false FAILs of a partial run are gone, the CI 453 class still fails."""
    funcs = r.defined(repo)
    baseline = {("backend/other.py", "c"): "money"}
    # partial recording: reaches nothing; b is unchanged and untested -> not judged
    res = r.changed_only(r.evaluate(funcs, set(), baseline, []), set())
    assert not r.failing(res)
    # the partial recording reaches a baseline function -> fails (drop it from the baseline)
    res = r.changed_only(r.evaluate(funcs, {("backend/other.py", "c")}, baseline, []), set())
    assert res["now_exercised"] == [("backend/other.py", "c")] and r.failing(res)
    # a changed money function nothing reached -> fails
    (repo / "backend/mod.py").write_text("def a():\n    return 1\n\n\ndef b():\n    return 20\n")
    funcs = r.defined(repo)
    ch = r.changed_functions("HEAD", funcs, repo)
    assert ch == {("backend/mod.py", "b")}
    res = r.changed_only(r.evaluate(funcs, set(), baseline, []), ch)
    assert res["new_money"] == [("backend/mod.py", "b")] and r.failing(res)


def test_callmap_lists_both_tests_that_reach_one_function(tmp_path):
    """Build item a: two tests reaching one function are both listed; .venv-like paths outside are not mapped."""
    (tmp_path / "lib.py").write_text("def shared():\n    return 1\n")
    (tmp_path / "test_two.py").write_text(
        "from lib import shared\n\ndef test_one():\n    assert shared()\n\ndef test_two():\n    assert shared()\n")
    out = tmp_path / "map.json"
    env = dict(os.environ, APEX_CALLMAP_OUT=str(out), APEX_CALLMON_REPO=str(tmp_path) + os.sep,
               PYTHONPATH=f"{tmp_path}{os.pathsep}{APEX / 'tests' / 'coverage'}")
    env.pop("APEX_CALLMON_OUT", None)
    env.pop("APEX_CALLMON_OWNER", None)
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "callmon",
                        "--rootdir", str(tmp_path), "test_two.py"],
                       cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    d = json.loads(out.read_text())
    assert sorted(d["tests"][i] for i in d["map"]["lib.py::shared"]) == ["test_two.py::test_one", "test_two.py::test_two"]


def test_every_opt_in_marker_has_a_runner_in_ci_local():
    """R186 a: a marker whose variable nothing sets is a test that never runs (real_broker, unrun 10-08..12-10)."""
    import ast
    tree = ast.parse((APEX / "tests" / "conftest.py").read_text())
    script = CI_LOCAL.read_text()
    texts = [n.args[1].value for n in ast.walk(tree)
             if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "addinivalue_line"
             and len(n.args) == 2 and getattr(n.args[0], "value", None) == "markers" and isinstance(n.args[1], ast.Constant)]
    markers = [m.groups() for t in texts if (m := re.match(r"(\w+): .*?(APEX_\w+)=1", t, re.S))]
    assert {m for m, _ in markers} >= {"real_broker", "real_yahoo"}, markers
    for name, var in markers:
        assert f"{var}=1" in script or f"no runner: {name}" in script, (name, var)
    # and only outside the recorded pass (2026-12-12: under the recorder the real-broker test reached alpaca._client,
    # which CI never runs, and the ratchet failed "exercised now")
    assert "unset APEX_REAL_BROKER_TESTS APEX_REAL_YAHOO_TESTS" in script
    assert "APEX_CALLMON_OUT= APEX_CALLMAP_OUT=" in script


def test_ci_local_refuses_without_a_mode_or_a_base():
    p = subprocess.run(["bash", str(CI_LOCAL)], cwd=APEX, capture_output=True, text=True, timeout=30)
    assert p.returncode == 2 and "Usage" in p.stderr
    p = subprocess.run(["bash", str(CI_LOCAL), "--changed"], cwd=APEX, capture_output=True, text=True, timeout=30)
    assert p.returncode == 2 and "needs BASE" in p.stderr
    p = subprocess.run(["bash", str(CI_LOCAL), "--changed", "f" * 40], cwd=APEX, capture_output=True, text=True, timeout=30)
    assert p.returncode == 2 and "not a commit" in p.stderr


def test_an_edit_to_a_hashed_file_selects_the_hash_readers(repo):
    """2026-12-17 (vault 12-17 order Inkommet 7): engine_fast.py's bytes enter _signal_code_hash and so NOISE_FLOOR's
    validity; a change there selects the tests that read the hash, though no call reaches them. Control: an edit to a
    file the hash does not read selects no hash reader."""
    for path, text in {"backend/backtest/engine_fast.py": "def run():\n    return 0\n",
                       "backend/signals/momentum.py": "def m():\n    return 0\n",
                       "backend/signals/deep/x.py": "def x():\n    return 0\n",
                       "tests/test_floor.py": "from backend.backtest.optimizer import noise_floor_valid\n\n"
                                              "def test_floor():\n    assert noise_floor_valid()\n"}.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "hashed")
    (repo / "backend/backtest/engine_fast.py").write_text("def run():\n    return 0  # a comment no decision reads\n")
    s, _ = _select(repo)
    assert "tests/test_floor.py" in s
    _git(repo, "checkout", "--", "backend/backtest/engine_fast.py")
    (repo / "backend/signals/momentum.py").write_text("def m():\n    return 1\n")
    assert "tests/test_floor.py" in _select(repo)[0]
    _git(repo, "checkout", "--", "backend/signals/momentum.py")
    (repo / "backend/signals/deep/x.py").write_text("def x():\n    return 1\n")      # not hashed (glob is one level)
    assert "tests/test_floor.py" not in _select(repo)[0]


def test_hashed_files_mirror_what_the_signal_code_hash_reads(monkeypatch):
    """The selection's rule and the hash's file list cannot drift: record every file _signal_code_hash reads."""
    from pathlib import Path as P
    import backend.backtest.engine_fast as ef
    root = P(sel.ROOT)
    read = []
    real = P.read_bytes

    def rec(self):
        read.append(str(self.resolve().relative_to(root)))
        return real(self)

    monkeypatch.setattr(P, "read_bytes", rec)
    ef._signal_code_hash()
    assert read and all(sel.hashed_by_signal_code(f) for f in read), read
    on_disk = ["backend/backtest/engine_fast.py"] + sorted(
        str(f.relative_to(root)) for f in (root / "backend/signals").glob("*.py"))
    assert sorted(read) == sorted(on_disk)
