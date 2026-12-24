"""backend/backtest/archive.py, and the rule that a new research script writes its result through it (vault INDEX "APEX one
archive writer"). The scan reads the source: a script that writes JSON and never calls the writer is refused, unless it stood
on the list frozen 2026-12-23 (results archived at their own commits; rewriting them would change what reproduces them)."""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from backend.backtest import archive

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "tests/fixtures/archive_writers_frozen.txt"


# ── the rule ─────────────────────────────────────────────────────────────────────────────────────────────────────

def writes_json(source: str) -> bool:
    """json.dump(…), or json.dumps(…) inside a write_text or write call."""
    for n in ast.walk(ast.parse(source)):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
            continue
        if n.func.attr == "dump" and getattr(n.func.value, "id", "") == "json":
            return True
        if n.func.attr in ("write_text", "write") and any(isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "dumps" for c in ast.walk(n)):
            return True
    return False


def uses_the_writer(source: str) -> bool:
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "write" and getattr(n.func.value, "id", "") == "archive"
               for n in ast.walk(ast.parse(source)))


def scan(root: Path) -> dict[str, bool]:
    """Every research script that writes JSON -> whether it goes through the writer."""
    files = [p for d in ("backend/backtest", "scripts") for p in sorted((root / d).glob("*.py")) if p.name != "archive.py"]
    return {str(p.relative_to(root)): uses_the_writer(s) for p in files if writes_json(s := p.read_text(encoding="utf-8")) or uses_the_writer(s)}


# Writes JSON that is no result: the book's own list, which the backend and the config guards read as it stands.
NOT_A_RESULT = {"backend/backtest/releases_2026_12.py": "the companies' own releases as they are fetched; what is read from them goes through the writer (new_each_day_2026_12)",
                "scripts/ask_l6_again.py": "the model's answers a line at a time, the material its own --compare reads",
                "scripts/demo_apply.py": "data/config_book_differences.json, what demo differs on and is about to get",
                "scripts/index_names.py": "data/index_names.json, the index's members outside the roster, which a widened book may buy",
                "scripts/company_numbers.py": "data/company_numbers.json, each name's number at the SEC, which demo's exits ask by (R241 a)",
                "backend/backtest/market_fear_2026_12.py": "the exchange's own sessions as they are fetched, a line a session; what is read from them goes through the writer (falls_2026_12, option_forms_2026_12)"}


def test_a_new_script_writes_its_result_through_the_writer():
    found = {f: through for f, through in scan(ROOT).items() if f not in NOT_A_RESULT}
    assert set(NOT_A_RESULT) <= set(scan(ROOT)), "gone or no longer writing: take it out of NOT_A_RESULT"
    frozen = set(FROZEN.read_text().split())
    past = {f for f, through in found.items() if not through}
    assert past - frozen == set(), "writes a result without backend/backtest/archive.py: call archive.write, which names the commit, the script and why"
    assert frozen - past == set(), "ported, or gone: take these lines out of tests/fixtures/archive_writers_frozen.txt"
    assert any(found.values()), "nothing uses the writer"


def test_the_scan_sees_a_planted_script(tmp_path):
    (tmp_path / "backend/backtest").mkdir(parents=True)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/by_hand.py").write_text('import json\nfrom pathlib import Path\nPath("x").write_text(json.dumps({"producer": {}}))\n')
    (tmp_path / "scripts/dumped.py").write_text('import json\njson.dump({}, open("x", "w"))\n')
    (tmp_path / "scripts/through.py").write_text('import json\nfrom pathlib import Path\nfrom backend.backtest import archive\nPath("part").write_text(json.dumps([]))\narchive.write("x", {}, why="y")\n')
    (tmp_path / "scripts/prints.py").write_text('import json\nprint(json.dumps({}))\n')
    assert scan(tmp_path) == {"scripts/by_hand.py": False, "scripts/dumped.py": False, "scripts/through.py": True}


# ── the writer ───────────────────────────────────────────────────────────────────────────────────────────────────

def _git(r, *a):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True, text=True, env=env).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """A repository with one committed, pushed script, and a vault with the note that says why."""
    r, far, vault = tmp_path / "r", tmp_path / "far.git", tmp_path / "vault"
    (r / "backend").mkdir(parents=True)
    (r / "backend/cell.py").write_text("X = 1\n")
    (vault / "raw/notes/2026-12").mkdir(parents=True)
    (vault / "raw/notes/2026-12/why.md").write_text("why")
    _git(tmp_path, "init", "-q", "--bare", str(far))
    _git(tmp_path, "init", "-q", str(r))
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "c")
    _git(r, "remote", "add", "origin", str(far))
    _git(r, "push", "-q", "origin", "HEAD:refs/heads/master")
    _git(r, "fetch", "-q", "origin")
    return r, vault


def _write(r, path, result, **kw):
    return archive.write(path, result, why="raw/notes/2026-12/why.md", script=r / "backend/cell.py", run="venv/bin/python -m backend.cell OUT", root=r, **kw)


def test_the_producer_is_read_from_git(repo, tmp_path):
    r, _ = repo
    block = _write(r, tmp_path / "out/a.json", {"gain": np.float64(0.25), "n": np.int64(3)})
    kept = json.loads((tmp_path / "out/a.json").read_text())
    assert kept["producer"] == block and (kept["gain"], kept["n"]) == (0.25, 3)
    assert (block["commit"], block["script"]) == (_git(r, "rev-parse", "HEAD"), "backend/cell.py") and "pushed" not in block


def test_a_tree_that_is_not_what_head_holds_is_refused(repo, tmp_path):
    r, _ = repo
    (r / "backend/other.py").write_text("Y = 1\n")                                       # untracked: the import that would be lost
    with pytest.raises(archive.DirtyTree, match="backend/other.py"):
        _write(r, tmp_path / "a.json", {})
    (r / "backend/other.py").unlink()
    (r / "backend/cell.py").write_text("X = 2\n")
    with pytest.raises(archive.DirtyTree, match="backend/cell.py"):
        _write(r, tmp_path / "a.json", {})
    assert not (tmp_path / "a.json").exists()
    _git(r, "checkout", "-q", "--", "backend/cell.py")
    (r / "notes.txt").write_text("not code")
    _write(r, tmp_path / "a.json", {})


def test_a_script_outside_the_repository_is_refused(repo, tmp_path):
    stray = tmp_path / "scratch.py"
    stray.write_text("")
    with pytest.raises(archive.NotArchivable, match="needs a committed script"):
        archive.write(tmp_path / "a.json", {}, why="raw/notes/2026-12/why.md", script=stray, root=repo[0])


def test_the_command_line_is_the_running_ones(repo, tmp_path):
    block = archive.producer("raw/notes/2026-12/why.md", script=repo[0] / "backend/cell.py", root=repo[0])
    assert block["run"] == " ".join(["venv/bin/python", *sys.orig_argv[1:]])


def test_a_result_with_a_producer_of_its_own_and_a_value_nobody_can_read_are_refused(repo, tmp_path):
    with pytest.raises(archive.NotArchivable, match="a producer of its own"):
        _write(repo[0], tmp_path / "a.json", {"producer": {"commit": "typed"}})
    with pytest.raises(TypeError, match="set is not a value"):
        _write(repo[0], tmp_path / "a.json", {"names": {"A"}})


def test_two_arms_that_came_out_the_same_are_refused_until_explained(repo, tmp_path):
    from backend.backtest.archive_guard import IdenticalArms
    arms = {"a": ({"stop": 6}, [1, 2]), "b": ({"stop": 8}, [1, 2])}
    with pytest.raises(IdenticalArms):
        _write(repo[0], tmp_path / "a.json", {}, arms=arms)
    block = _write(repo[0], tmp_path / "a.json", {}, arms=arms, explained={frozenset(("a", "b")): "no trade reached either stop"})
    assert block["identical arms"]


def test_into_the_vault_with_its_producer_and_only_once(repo, tmp_path):
    r, vault = repo
    _write(r, tmp_path / "a.json", {"x": 1})
    to = archive.to_vault(tmp_path / "a.json", "a-cell", "2026-12-23", vault, r)
    assert to == vault / "raw/notes/2026-12/data/2026-12-23-apex-a-cell.json" and json.loads(to.read_text())["producer"]["repo"] == "apex"
    with pytest.raises(archive.NotArchivable, match="in the vault already"):
        archive.to_vault(tmp_path / "a.json", "apex-a-cell", "2026-12-23", vault, r)      # the same name, prefix and all
    _write(r, tmp_path / "rows.csv", "a,b\n1,2\n")                                        # not JSON: the producer beside it
    to = archive.to_vault(tmp_path / "rows.csv", "rows", "2026-12-23", vault, r)
    assert to.read_text() == "a,b\n1,2\n" and json.loads((to.parent / (to.name + ".producer.json")).read_text())["script"] == "backend/cell.py"


def test_the_vault_takes_no_result_nobody_can_trace(repo, tmp_path):
    r, vault = repo
    (tmp_path / "typed.json").write_text(json.dumps({"x": 1}))
    with pytest.raises(archive.NotArchivable, match="names no producer"):
        archive.to_vault(tmp_path / "typed.json", "a", "2026-12-23", vault, r)
    (r / "backend/cell.py").write_text("X = 3\n")
    _git(r, "commit", "-qam", "not pushed")
    _write(r, tmp_path / "a.json", {})
    with pytest.raises(archive.NotArchivable, match="is not pushed"):
        archive.to_vault(tmp_path / "a.json", "a", "2026-12-23", vault, r)
    _git(r, "push", "-q", "origin", "HEAD:refs/heads/master")
    _git(r, "fetch", "-q", "origin")
    (vault / "raw/notes/2026-12/why.md").unlink()
    with pytest.raises(archive.NotArchivable, match="the vault has no raw/notes/2026-12/why.md"):
        archive.to_vault(tmp_path / "a.json", "a", "2026-12-23", vault, r)
