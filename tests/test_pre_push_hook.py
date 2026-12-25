"""
The pre-push hook (2026-10-15, after CI run #139): runs the parameter-registry ratchet
before a push. Its source is tracked in scripts/git-hooks/pre-push; .git/hooks/pre-push
is a symlink on the host (untracked, like post-commit). The failing path was induced
once by hand at install (a probe constant blocked a dry-run push, named in the output);
this test pins that the tracked script runs the ratchet and passes on a green tree.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "scripts" / "git-hooks" / "pre-push"


@pytest.fixture(autouse=True)
def _stub_ci_local(tmp_path, monkeypatch):
    """The hook calls scripts/ci_local.sh --changed for a code push (2026-12-12, R180 d). These tests pin the hook, not
    the selection (tests/test_ci_local.py), so a stub stands in; a real run here would start pytest inside pytest."""
    stub = tmp_path / "ci_local_stub.sh"
    stub.write_text('#!/bin/sh\necho "$@" > "$(dirname "$0")/ci_local_args"\necho "ci_local: changed rc=${STUB_RC:-0}, stub"\n'
                    'exit ${STUB_RC:-0}\n')
    stub.chmod(0o755)
    monkeypatch.setenv("APEX_CI_LOCAL", str(stub))
    monkeypatch.setenv("APEX_CI_LOCAL_LAST", str(tmp_path / "ci_local_last"))   # never the host's logs/
    monkeypatch.setenv("APEX_GREEN", str(tmp_path / "apex-green"))              # nor the clone's own record
    monkeypatch.delenv("APEX_CI_LOCAL_ACTIVE", raising=False)
    return stub


def test_hook_is_executable_and_runs_the_ratchet():
    assert os.access(HOOK, os.X_OK)
    assert "tests/test_parameter_registry.py" in HOOK.read_text()


def test_hook_passes_on_a_green_tree_and_records_the_run(tmp_path):
    # 2026-10-18: each run appends one history line; the path is redirected so the test never
    # writes the production logs/ (feedback_apex_test_isolation)
    hist = tmp_path / "hist.log"
    env = dict(os.environ, APEX_PRE_PUSH_HISTORY=str(hist))
    for _ in range(2):
        r = subprocess.run([str(HOOK)], cwd=HOOK.parent, capture_output=True, text=True, timeout=120, env=env,
                           input="")
        assert r.returncode == 0, r.stderr
    lines = hist.read_text().splitlines()
    assert len(lines) == 2                              # appended, not overwritten
    assert all(" | rc=0 | " in l and "passed" in l for l in lines), lines


def test_a_failing_ratchet_is_recorded_as_blocked(tmp_path):
    # the induced failure: a python that exits 1 stands in for a red ratchet
    fake = tmp_path / "repo"
    (fake / "venv" / "bin").mkdir(parents=True)
    py = fake / "venv" / "bin" / "python"
    py.write_text("#!/bin/sh\necho '1 failed in 0.1s'\nexit 1\n")
    py.chmod(0o755)
    subprocess.run(["git", "init", "-q", str(fake)], check=True)
    hist = tmp_path / "hist.log"
    env = dict(os.environ, APEX_PRE_PUSH_HISTORY=str(hist))
    r = subprocess.run(["bash", str(HOOK)], cwd=fake, capture_output=True, text=True, timeout=60, env=env, input="")
    assert r.returncode == 1 and "push blocked" in r.stderr
    assert " | rc=1 | " in hist.read_text() and "1 failed" in hist.read_text()



# The CI guard (2026-11-07, after CI runs 291-294 stacked four commits on a red master).
RED, GREEN, RUNNING = "a" * 40, "b" * 40, "c" * 40


def _guard(tmp_path, tip: str, **extra):
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    for sha, concl, status, n in ((RED, "failure", "completed", 290), (GREEN, "success", "completed", 288),
                                  (RUNNING, None, "in_progress", 297)):
        (runs / f"{sha}.json").write_text(json.dumps({"workflow_runs": [
            {"name": "APEX Tests", "run_number": n, "conclusion": concl, "status": status},
            {"name": "other workflow", "run_number": n + 1, "conclusion": "success", "status": "completed"}]}))
    hist = tmp_path / "hist.log"
    env = dict(os.environ, APEX_PRE_PUSH_HISTORY=str(hist), APEX_CI_API=str(runs), **extra)
    env.pop("APEX_CI_RED_OK", None) if "APEX_CI_RED_OK" not in extra else None
    r = subprocess.run([str(HOOK)], cwd=HOOK.parent, capture_output=True, text=True, timeout=120, env=env,
                       input=f"refs/heads/master {'d' * 40} refs/heads/master {tip}\n")
    return r, hist.read_text() if hist.exists() else ""


def test_a_push_on_top_of_a_red_tip_is_blocked_and_named(tmp_path):
    r, hist = _guard(tmp_path, RED)
    assert r.returncode == 1 and "CI run 290" in r.stderr and "push blocked" in r.stderr
    assert "APEX_CI_RED_OK=290" in r.stderr and "CI guard: blocked on red run 290" in hist


def test_what_github_found_red_and_what_stands_on_it_leave_the_record_of_green_trees(tmp_path):
    """Run 596 (2026-12-25): a selection missed a test, and the next one would have been made against the commit it called green."""
    root = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    shas = []
    for n in range(3):
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", str(n)], check=True)
        shas.append(subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip())
    runs, green = tmp_path / "runs", tmp_path / "apex-green"
    runs.mkdir()
    env = dict(os.environ, APEX_PRE_PUSH_HISTORY=str(tmp_path / "h.log"), APEX_CI_API=str(runs))
    env.pop("APEX_CI_RED_OK", None)

    def push_on(conclusion):
        green.write_text("".join(f"{s} changed 2026-12-25\n" for s in shas))
        (runs / f"{shas[1]}.json").write_text(json.dumps({"workflow_runs": [{"name": "APEX Tests", "run_number": 596, "conclusion": conclusion, "status": "completed"}]}))
        subprocess.run(["bash", str(HOOK)], cwd=root, capture_output=True, text=True, timeout=60, env=env, input=f"refs/heads/master {shas[2]} refs/heads/master {shas[1]}\n")
        return [ln.split()[0] for ln in green.read_text().splitlines()]

    assert push_on("failure") == [shas[0]]
    assert push_on("cancelled") == shas and push_on("success") == shas              # neither says a test fell


def test_a_fix_on_top_of_red_passes_when_it_names_the_run(tmp_path):
    r, hist = _guard(tmp_path, RED, APEX_CI_RED_OK="290")
    assert r.returncode == 0, r.stderr
    assert "pushed on red run 290 (acknowledged)" in hist
    r, _ = _guard(tmp_path, RED, APEX_CI_RED_OK="289")           # naming another run does not unlock it
    assert r.returncode == 1


def test_a_green_tip_passes_silently_and_a_running_one_warns(tmp_path):
    r, _ = _guard(tmp_path, GREEN)
    assert r.returncode == 0 and "CI" not in r.stderr
    r, _ = _guard(tmp_path, RUNNING)
    assert r.returncode == 0 and "still running" in r.stderr


def test_an_unknown_ci_state_warns_and_does_not_block(tmp_path):
    r, _ = _guard(tmp_path, "e" * 40)                           # no fixture: the API answered nothing
    assert r.returncode == 0 and "CI state unknown" in r.stderr


def test_both_warnings_are_recorded_and_a_green_tip_records_none(tmp_path):
    """R123 a (2026-11-24 build): the two warnings reached stderr only, so a push stacked on a running tip (CI 328 ->
    329, 2026-11-14) left no history line. Positive control: a green tip writes no guard line."""
    _, hist = _guard(tmp_path, RUNNING)
    assert f"CI guard: warned, run 297 on {RUNNING[:7]} still running" in hist
    (tmp_path / "u").mkdir(), (tmp_path / "g").mkdir()
    _, hist = _guard(tmp_path / "u", "e" * 40)
    assert f"CI guard: warned, CI state unknown for {'e' * 7}" in hist
    _, hist = _guard(tmp_path / "g", GREEN)
    assert "CI guard" not in hist and " | rc=0 | " in hist          # the ratchet's own line still lands


def test_data_branches_are_not_read_and_the_list_matches_their_writers(tmp_path):
    """2026-11-24: heartbeat and audit-state tips are orphan JSON commits with no CI run, so once warnings were
    recorded every 14:25 heartbeat push would have logged "CI state unknown". Control: master on the same unknown
    tip still warns."""
    import re
    runs = tmp_path / "runs"
    runs.mkdir()
    hist = tmp_path / "hist.log"
    env = dict(os.environ, APEX_PRE_PUSH_HISTORY=str(hist), APEX_CI_API=str(runs))
    env.pop("APEX_CI_RED_OK", None)
    tip = "f" * 40
    refs = [f"refs/heads/{b} {'d' * 40} refs/heads/{b} {tip}" for b in ("heartbeat", "heartbeat-watch", "audit-state")]
    r = subprocess.run([str(HOOK)], cwd=HOOK.parent, capture_output=True, text=True, timeout=120, env=env,
                       input="\n".join(refs) + "\n")
    assert r.returncode == 0 and "CI" not in r.stderr and "CI guard" not in hist.read_text()
    r = subprocess.run([str(HOOK)], cwd=HOOK.parent, capture_output=True, text=True, timeout=120, env=env,
                       input=f"refs/heads/master {'d' * 40} refs/heads/master {tip}\n")
    assert "CI state unknown" in r.stderr and f"CI guard: warned, CI state unknown for {tip[:7]}" in hist.read_text()
    listed = set(re.search(r'^DATA_BRANCHES="([^"]*)"', HOOK.read_text(), re.M).group(1).split())
    repo = HOOK.parent.parent.parent
    writers = {m for f, pat in (("scripts/push_heartbeat.py", r'^BRANCH\s*=\s*"([^"]+)"'),
                                ("audit/publish_state.py", r'^(?:WATCH_)?BRANCH\s*=\s*"([^"]+)"'))
               for m in re.findall(pat, (repo / f).read_text(), re.M)}
    assert listed == writers == {"heartbeat", "heartbeat-watch", "audit-state"}


def test_a_new_branch_has_no_remote_tip_to_read(tmp_path):
    r, _ = _guard(tmp_path, "0" * 40)
    assert r.returncode == 0 and "CI" not in r.stderr


# ci_local --changed in the hook (2026-12-12, R180 d)

def test_a_code_push_runs_ci_local_on_the_remote_tip_and_records_its_line(tmp_path, _stub_ci_local):
    tip = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=HOOK.parent, capture_output=True, text=True).stdout.strip()
    runs = tmp_path / "runs"; runs.mkdir()
    (runs / f"{tip}.json").write_text(json.dumps({"workflow_runs": [
        {"name": "APEX Tests", "run_number": 1, "conclusion": "success", "status": "completed"}]}))
    hist = tmp_path / "hist.log"
    env = dict(os.environ, APEX_PRE_PUSH_HISTORY=str(hist), APEX_CI_API=str(runs))
    r = subprocess.run([str(HOOK)], cwd=HOOK.parent, capture_output=True, text=True, timeout=120, env=env,
                       input=f"refs/heads/master {'d' * 40} refs/heads/master {tip}\n")
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "ci_local_args").read_text().split() == ["--changed", tip, "--no-full"]
    assert "ci_local: changed rc=0, stub" in hist.read_text()


def test_a_red_ci_local_blocks_the_push(tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_RC", "1")
    r, hist = _guard(tmp_path, GREEN)
    assert r.returncode == 1 and "ci_local --changed" in r.stderr and "push blocked" in r.stderr
    assert " | rc=1 | " in hist and "ci_local: changed rc=1" in hist


def test_ci_local_is_not_run_for_data_branches_or_inside_a_ci_local_run(tmp_path, monkeypatch):
    hist = tmp_path / "hist.log"
    env = dict(os.environ, APEX_PRE_PUSH_HISTORY=str(hist))
    r = subprocess.run([str(HOOK)], cwd=HOOK.parent, capture_output=True, text=True, timeout=120, env=env,
                       input=f"refs/heads/heartbeat {'d' * 40} refs/heads/heartbeat {'e' * 40}\n")
    assert r.returncode == 0 and not (tmp_path / "ci_local_args").exists()
    monkeypatch.setenv("APEX_CI_LOCAL_ACTIVE", "1")
    r, _ = _guard(tmp_path, GREEN)
    assert r.returncode == 0 and not (tmp_path / "ci_local_args").exists()


def test_a_whole_suite_selection_refuses_at_once_and_names_the_command(tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_RC", "3")
    r, hist = _guard(tmp_path, GREEN)
    assert r.returncode == 1 and "rc 3" in r.stderr and "push blocked" in r.stderr


def test_a_green_run_at_this_head_is_reused_and_another_head_is_not(tmp_path, monkeypatch):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=HOOK.parent, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=HOOK.parent,
                           capture_output=True, text=True).stdout.strip()
    (tmp_path / "ci_local_last").write_text(f"{head} full \n")
    r, hist = _guard(tmp_path, GREEN)
    assert r.returncode == 0, r.stderr
    if dirty:   # a dirty working tree is never covered by a recorded run: the stub runs
        assert (tmp_path / "ci_local_args").exists()
    else:
        assert "ci_local: reused green full run" in hist and not (tmp_path / "ci_local_args").exists()
    (tmp_path / "ci_local_last").write_text(f"{'0' * 40} full \n")
    r, hist = _guard(tmp_path, GREEN)
    assert (tmp_path / "ci_local_args").exists()
