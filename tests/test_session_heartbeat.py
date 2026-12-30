"""
Session heartbeat (2026-09-26): launcher readiness → push, the off-host
watcher's decision, and the host counter-watch. Nothing here touches origin:
pushes go to a temp bare repo, the watcher is tested as a pure function.
"""
import json
import os
import socket
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import heartbeat_watch as hw  # noqa: E402
from audit.publish_state import watcher_gap  # noqa: E402

UTC = timezone.utc


def _hb(d: str) -> dict:
    return {"session_date": d, "pushed_at_utc": f"{d}T12:25:00+00:00",
            "pushed_at_et": "08:25:00", "host_commit": "abcdef1234"}


# ── which day a run judges, whenever GitHub runs it ─────────────────────────

HOLIDAYS = {date(2026, 11, 26), date(2026, 12, 25)}
NY = hw.NY


def _open(d):
    return d.weekday() < 5 and d not in HOLIDAYS


def _at(*a):
    return datetime(*a, tzinfo=NY).astimezone(UTC)


@pytest.mark.parametrize("at, day", [
    ((2026, 12, 24, 14, 13), "2026-12-24"),      # the first run of 12-24, five and a half hours late
    ((2026, 12, 11, 1, 8), "2026-12-10"),        # delivered after midnight: yesterday's
    ((2026, 12, 12, 1, 7), "2026-12-11"),        # a Friday's slot delivered on Saturday
    ((2026, 12, 24, 8, 45), "2026-12-24"),       # on time
    ((2026, 12, 24, 8, 44), "2026-12-23"),       # not due yet
    ((2026, 12, 25, 14, 0), "2026-12-24"),       # a holiday judges the session before it
    ((2026, 12, 28, 7, 45), "2026-12-24"),       # Monday's early slot, over the long weekend
])
def test_a_run_judges_the_newest_session_that_is_due(at, day):
    """The runs GitHub delivered in December, at the times it delivered them: none was judged before 2026-12-25."""
    action, _, judged = hw.evaluate(_at(*at), _hb(day), _open)
    assert (action, judged.isoformat()) == ("ok", day)


def test_a_session_is_judged_once_and_a_dropped_run_is_made_good_by_the_next():
    late, later = _at(2026, 12, 24, 14, 13), _at(2026, 12, 24, 14, 39)
    assert hw.evaluate(late, None, _open, judged="2026-12-23")[0] == "alert"
    assert hw.evaluate(later, None, _open, judged="2026-12-24")[0] == "skip-judged"
    assert hw.evaluate(_at(2026, 12, 28, 7, 45), _hb("2026-12-24"), _open, judged="2026-12-23")[0] == "ok"


NOW = _at(2026, 9, 28, 8, 45)


def test_missing_heartbeat_alerts():
    assert hw.evaluate(NOW, None, _open)[0] == "alert"


def test_stale_heartbeat_alerts():
    action, detail, _ = hw.evaluate(NOW, _hb("2026-09-25"), _open)
    assert action == "alert" and "2026-09-25" in detail


def test_a_heartbeat_the_next_session_wrote_over_is_no_miss():
    """Delivered between the next day's push, about 08:20, and its 08:45: yesterday's can no longer be told."""
    assert hw.evaluate(_at(2026, 9, 29, 8, 30), _hb("2026-09-29"), _open)[0] == "skip-late"


def test_no_session_for_ten_days_is_quiet():
    assert hw.evaluate(NOW, None, lambda d: False) == ("skip-holiday", "no NYSE session in the last ten days", None)


def test_calendar_failure_is_checked_as_a_session():
    action, detail, day = hw.evaluate(NOW, None, lambda d: None)
    assert action == "alert" and "lookup failed" in detail and day == date(2026, 9, 28)


def test_forced_date_is_judged_whatever_was_judged_before():
    saturday = _at(2026, 9, 26, 14, 0)
    assert hw.evaluate(saturday, None, _open, date(2026, 9, 25), "2026-09-25")[0] == "alert"
    assert hw.evaluate(saturday, _hb("2026-09-25"), _open, date(2026, 9, 25))[0] == "ok"
    assert hw.evaluate(saturday, _hb("2026-09-25"), _open, date(2026, 11, 26))[0] == "skip-holiday"


@pytest.mark.parametrize("day, made, says", [
    ("2026-12-30", "2026-12-29T21:35:05+00:00", None),                                    # the evening before
    ("2026-12-28", "2026-12-24T21:35:05+00:00", None),                                    # over a holiday and a weekend with the computer off
    ("2026-12-28", "2026-12-24T11:02:00+00:00", "2026-12-24 06:02 ET: none has run since the session of 2026-12-24 closed"),
    ("2026-12-30", "2026-12-28T21:35:05+00:00", "none has run since the session of 2026-12-29 closed"),
])
def test_an_audit_that_has_not_run_since_the_session_before_closed_is_told(day, made, says):
    """2026-12-30: every alarm is read by the audit, and nobody outside the computer asked whether it had run."""
    gap = hw.audit_gap(date.fromisoformat(day), {"generated_at": made}, _open)
    assert gap is None if says is None else says in gap


def test_an_audit_nobody_finds_or_can_date_is_told():
    assert "no published audit" in hw.audit_gap(date(2026, 12, 30), None, _open)
    assert "does not say when" in hw.audit_gap(date(2026, 12, 30), {}, _open)
    assert hw.audit_gap(date(2026, 12, 30), None, lambda d: False) is None               # no session to have run after


def _branch(repo, branch, name, text):
    """`branch` in `repo` holds one file, as the launcher and the workflow write theirs."""
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo, input=text, capture_output=True, text=True, check=True).stdout.strip()
    tree = subprocess.run(["git", "mktree"], cwd=repo, input=f"100644 blob {blob}\t{name}\n", capture_output=True, text=True, check=True).stdout.strip()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    commit = subprocess.run(["git", "commit-tree", tree, "-m", "x"], cwd=repo, capture_output=True, text=True, check=True, env=env).stdout.strip()
    subprocess.run(["git", "update-ref", f"refs/heads/{branch}", commit], cwd=repo, check=True)


def test_a_scheduled_run_reads_both_branches_and_says_which_day_it_judged(tmp_path, monkeypatch):
    """main() as the workflow runs it, on a clone: the record on heartbeat-watch decides whether the day is judged again."""
    bare, clone, out = tmp_path / "o.git", tmp_path / "c", tmp_path / "out"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _branch(bare, "heartbeat", "heartbeat.json", json.dumps(_hb("2026-12-24")))
    _branch(bare, "audit-state", "latest.json", json.dumps({"generated_at": "2026-12-23T21:35:02+00:00"}))
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True, capture_output=True)
    monkeypatch.chdir(clone)
    monkeypatch.setattr(hw, "session_status", _open)
    monkeypatch.setattr(sys, "argv", ["heartbeat_watch.py"])
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return _at(2026, 12, 24, 14, 13).astimezone(tz)
    monkeypatch.setattr(hw, "datetime", Clock)

    def said():
        out.write_text("")
        assert hw.main() == 0
        return dict(x.split("=", 1) for x in out.read_text().splitlines())

    assert (said()["action"], said()["day"]) == ("ok", "2026-12-24")                     # no record yet
    _branch(bare, "heartbeat-watch", "watch.json", json.dumps({"checked_date": "2026-12-24"}))
    assert said()["action"] == "skip-judged"
    _branch(bare, "heartbeat-watch", "watch.json", "{no json")
    assert said()["action"] == "ok"                                                      # judged again, never skipped
    _branch(bare, "heartbeat", "heartbeat.json", json.dumps(_hb("2026-12-23")))
    s = said()
    assert s["action"] == "alert" and s["subject"].startswith("[APEX] No session heartbeat — 2026-12-24") and "audit" not in s["subject"]
    _branch(bare, "audit-state", "latest.json", json.dumps({"generated_at": "2026-12-23T11:02:00+00:00"}))
    s = said()
    assert s["action"] == "alert" and s["subject"].endswith("not confirmed started, and the audit has stopped")
    _branch(bare, "heartbeat", "heartbeat.json", json.dumps(_hb("2026-12-24")))
    s = said()
    assert (s["action"], s["day"], s["subject"]) == ("alert", "2026-12-24", "[APEX] CRITICAL — the nightly audit has stopped")
    assert "none has run since the session of 2026-12-23 closed" in Path(s["body_file"]).read_text()


# ── host counter-watch ───────────────────────────────────────────────────────

def test_counter_watch():
    due = "2026-12-23"                                      # asked at 16:33 on 12-24
    assert "has never recorded a run" in watcher_gap(due, None)
    assert "2026-12-22" in watcher_gap(due, {"checked_date": "2026-12-22"})
    assert watcher_gap(due, {"checked_date": due}) is None
    assert watcher_gap(due, {"checked_date": "2026-12-24"}) is None                      # today's run came before this did


# ── push: orphan, one commit, one file, never grows ─────────────────────────

def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def remote(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    return bare


def _push(remote, session_date):
    # The push runs without the repo's hooks (2026-12-12, INDEX "APEX test_session_heartbeat runs the real pre-push
    # guard"): a test whose result depended on the hook's CI read (CI 329) or its .venv ratchet is not isolated.
    # core.hooksPath=/dev/null through git's env config; the history path stays in tmp so a regression shows as a file.
    env = {**os.environ, "APEX_HEARTBEAT_REMOTE": str(remote), "APEX_HEARTBEAT_DATE": session_date,
           "APEX_PRE_PUSH_HISTORY": str(Path(remote).parent / "pre-push-history.log"),
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/dev/null",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run([sys.executable, str(REPO / "scripts" / "push_heartbeat.py")],
                          env=env, capture_output=True, text=True, timeout=60)


def test_push_is_a_single_orphan_commit(remote):
    assert _push(remote, "2026-09-25").returncode == 0
    assert _push(remote, "2026-09-28").returncode == 0
    assert not (Path(remote).parent / "pre-push-history.log").exists()   # the hook was not reached
    assert _git(remote, "rev-list", "--count", "heartbeat") == "1"
    assert _git(remote, "ls-tree", "--name-only", "heartbeat") == "heartbeat.json"
    hb = json.loads(_git(remote, "show", "heartbeat:heartbeat.json"))
    assert hb["session_date"] == "2026-09-28"


# ── launcher: push only after scheduler_owner=true, bounded wait ────────────

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _launch(tmp_path, remote, owner, timeout="20", with_remote=True):
    env = {**os.environ, "APEX_ROOT": str(REPO), "APEX_PYTHON": sys.executable,
           "APEX_LOG_DIR": str(tmp_path), "APEX_SESSION_DATE": "2026-11-27",
           "APEX_PORT": str(_free_port()), "APEX_READY_TIMEOUT": timeout,
           "APEX_UVICORN": str(REPO / "tests" / "fixtures" / "fake_uvicorn.sh"),
           # Never the production lock (found 2026-10-21): with the default, these tests exited on
           # "launcher lock held" whenever the real backend ran, and took the real lock otherwise,
           # so a scheduled launch during the suite would have exited on the test's lock.
           "APEX_LAUNCH_LOCK": str(tmp_path / "launcher.lock"),
           "APEX_PRE_PUSH_HISTORY": str(tmp_path / "pre-push-history.log"),
           # the push runs without the repo's hooks (2026-12-12, as _push above)
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/dev/null",
           "MARKET_WINDOW_TEST_SECONDS": "1", "FAKE_DELAY": "1", "FAKE_OWNER": owner,
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    env.pop("APEX_WINDOW_DRY_RUN", None)
    env.pop("APEX_HEARTBEAT_REMOTE", None)
    if with_remote:
        env["APEX_HEARTBEAT_REMOTE"] = str(remote)
    subprocess.run(["bash", str(REPO / "scripts" / "market_window.sh")], env=env,
                   capture_output=True, text=True, timeout=120)
    log = "".join(p.read_text() for p in tmp_path.glob("market_window_*.log"))
    assert str(REPO / "data" / "launcher.lock") not in log                    # isolation, every launch
    return log


def _has_branch(remote):
    return subprocess.run(["git", "rev-parse", "-q", "--verify", "refs/heads/heartbeat"],
                          cwd=remote, capture_output=True).returncode == 0


def test_ready_launch_pushes(tmp_path, remote):
    log = _launch(tmp_path, remote, owner="1")
    assert "ready: scheduler owner confirmed" in log
    assert "heartbeat" in log and "pushed @" in log
    assert _has_branch(remote)


def test_no_lock_pushes_nothing(tmp_path, remote):
    # 12 s = polls at ~0, 5, 10 s against a server up at 1 s. A timeout shorter
    # than the 5 s poll interval passed vacuously (one poll, before the server
    # was up) — found by loosening the grep, 2026-09-26.
    log = _launch(tmp_path, remote, owner="0", timeout="12")
    assert "not ready: no scheduler_owner=true from /health within 12s" in log
    assert "pushed @" not in log
    assert not _has_branch(remote)


def test_test_hold_never_pushes_to_origin(tmp_path, remote):
    log = _launch(tmp_path, remote, owner="1", with_remote=False)
    assert "test hold — heartbeat not pushed" in log


def test_launch_lock_is_isolated_from_production(tmp_path):
    """Positive control: a held lock at the test's path makes the launcher exit, so the launcher
    reads APEX_LAUNCH_LOCK and the production lock is not what the tests contend on."""
    import fcntl
    with open(tmp_path / "launcher.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        log = _launch(tmp_path, tmp_path / "none.git", "1", with_remote=False)
    assert f"launcher lock held ({tmp_path / 'launcher.lock'})" in log


# ── the watch loop's sleep: min(30, remaining) (2026-12-12) ─────────────────

def _hold_seconds(offset):
    script = REPO / "scripts" / "market_window.sh"
    body = subprocess.run(["sed", "-n", "/^hold_seconds() {/,/^}/p", str(script)],
                          capture_output=True, text=True, check=True).stdout
    assert body.strip(), "hold_seconds() not found in market_window.sh"
    r = subprocess.run(["bash", "-c", body + f'\nhold_seconds $(( $(date +%s) + {offset} ))'],
                       capture_output=True, text=True, check=True)
    return int(r.stdout)


def test_a_short_hold_ends_on_time_and_a_long_one_still_sleeps_30_a_turn():
    """Niclas 2026-12-04's two conditions for the production change: a short remaining time is slept, not 30 s; a long
    one still sleeps 30 s a turn, so the loop does not spin; a passed end sleeps 1 s, never 0 or negative."""
    assert 3 <= _hold_seconds(5) <= 5
    assert _hold_seconds(500) == 30
    assert _hold_seconds(-10) == 1
