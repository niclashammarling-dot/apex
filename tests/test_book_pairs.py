"""audit/book_pairs.py (vault INDEX "APEX book-pair check", 2026-12-22). The map's members all exist at HEAD; a change to
one member without its counterparts or a trailer fails; a counterpart changed, a trailer, or a comment-only edit passes.
Positive control: a planted repo with a one-sided change (founding shape: a demo route changed, its live twin not)."""
import json
import os
import subprocess
from pathlib import Path

from audit import book_pairs as bp

ROOT = Path(__file__).resolve().parent.parent


def test_every_member_exists_at_head_and_nothing_changed_against_head():
    fails, n = bp.check(ROOT, "HEAD")
    assert fails == [] and n["changed"] == 0 and n["groups"] >= 20


def _long_unmapped(groups, root=ROOT, longest=100):
    """(member, callee) where a member hands its work to a function of its own module that is longer than itself and over
    `longest` lines, and neither mapped nor called by its counterparts: a change there would ask nothing of the other book."""
    import ast
    trees: dict = {}

    def defs(path):
        if path not in trees:
            trees[path] = {n.name: n for n in ast.parse((root / path).read_text()).body if isinstance(n, ast.FunctionDef)}
        return trees[path]
    mapped = {m for g in groups for m in g["members"].values()}
    out = []
    for g in groups:
        callees = {}
        for m in g["members"].values():
            path, fn = m.split("::")
            names = {c.func.id for c in ast.walk(defs(path)[fn]) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)} if fn in defs(path) else set()
            size = {n: d.end_lineno - d.lineno for n, d in defs(path).items()}
            callees[m] = {n for n in names if size.get(n, 0) >= max(longest, size[fn])}
        for m, mine in callees.items():
            shared = set().union(*(c for k, c in callees.items() if k != m))
            out += [(m, c) for c in sorted(mine - shared) if f"{m.split('::')[0]}::{c}" not in mapped]
    return out


def test_a_member_is_the_function_that_does_the_work():
    groups = json.loads((ROOT / bp.MAP).read_text())["groups"]
    assert _long_unmapped(groups) == []
    wrapper = [{"name": "gate runner", "members": {"demo": "backend/gate/gate_runner.py::run", "live": "backend/gate/gate_runner_live.py::run"}}]
    assert _long_unmapped(wrapper) == [("backend/gate/gate_runner_live.py::run", "_run")]       # as the map stood on 2026-12-22


def _git(r, *a, msg=None):
    env = {**os.environ, "GIT_AUTHOR_DATE": "2026-12-22T10:00:00", "GIT_COMMITTER_DATE": "2026-12-22T10:00:00"}
    subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True,
                   capture_output=True, env=env)


def _repo(tmp_path):
    r = tmp_path / "r"
    (r / "audit").mkdir(parents=True)
    (r / "backend").mkdir()
    (r / bp.MAP).write_text(json.dumps({"groups": [{"name": "stats", "members": {
        "demo": "backend/demo.py::stats", "live": "backend/live.py::stats"}}]}))
    (r / "backend/demo.py").write_text("def stats():\n    return 1\n")
    (r / "backend/live.py").write_text("def stats():\n    return 2\n")
    _git(tmp_path, "init", "-q", str(r))
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "base")
    return r


def _commit(r, msg, **files):
    for name, text in files.items():
        (r / "backend" / f"{name}.py").write_text(text)
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", msg)


def test_positive_control_a_one_sided_change_fails(tmp_path):
    r = _repo(tmp_path)
    _commit(r, "demo only", demo="def stats():\n    return 10\n")
    fails, n = bp.check(r, "HEAD~1")
    assert n["changed"] == 1 and len(fails) == 1 and "backend/live.py::stats neither changed" in fails[0]


def test_counterpart_changed_or_trailer_or_comment_only_passes(tmp_path):
    r = _repo(tmp_path)
    _commit(r, "both", demo="def stats():\n    return 10\n", live="def stats():\n    return 20\n")
    assert bp.check(r, "HEAD~1")[0] == []
    _commit(r, "demo only\n\nBook-pair: backend/live.py::stats: live reads its own rows, unchanged",
            demo="def stats():\n    return 11\n")
    assert bp.check(r, "HEAD~1")[0] == []
    _commit(r, "comment", demo="def stats():\n    # why\n    return 11\n")
    assert bp.check(r, "HEAD~1") == ([], {"groups": 1, "changed": 0, "trailers": 0})


def test_a_member_gone_from_head_fails_and_main_reads_base(tmp_path, monkeypatch, capsys):
    r = _repo(tmp_path)
    _commit(r, "rename", live="def stats_v2():\n    return 2\n")
    fails, _ = bp.check(r, "HEAD~1")
    assert fails and "is not at HEAD" in fails[0]
    monkeypatch.setattr(bp, "ROOT", r)
    assert bp.main(["--base", "HEAD~1"]) == 1 and "BOOK-PAIRS: 1 fail(s)" in capsys.readouterr().out
    assert bp.main(["--base", "nosuchref"]) == 2
    assert bp.main([]) == 2
    assert bp.main(["--help"]) == 0
