"""
requirements.lock (INDEX "APEX test suite refuses the wrong interpreter", scope 1; 2026-12-18): production venv/'s
freeze is what CI installs, what the hooks run, and what tests/conftest.py checks versions against. Founding case: the
hooks ran .venv/ (yfinance 0.2.66) and CI installed requirements.txt unpinned, while production served venv/
(yfinance 1.2.2), so a green suite did not test what production runs (also 2026-10-07, 2026-11-02, 2026-11-24).
"""
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement

REPO = Path(__file__).resolve().parent.parent
LOCK = REPO / "requirements.lock"
_spec = importlib.util.spec_from_file_location("apex_conftest_lock_guard", REPO / "tests" / "conftest.py")
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)
_wspec = importlib.util.spec_from_file_location("apex_write_lock", REPO / "scripts" / "write_requirements_lock.py")
writer = importlib.util.module_from_spec(_wspec)
_wspec.loader.exec_module(writer)


def _pins() -> dict[str, str]:
    out = {}
    for raw in LOCK.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            name, sep, ver = line.partition("==")
            assert sep, f"lock line not pinned: {raw!r}"
            out[guard._canon(name)] = ver
    return out


def _requirements() -> list[Requirement]:
    lines = [l.split("#", 1)[0].strip() for l in (REPO / "requirements.txt").read_text().splitlines()]
    return [Requirement(l) for l in lines if l and not l.startswith("-")]


def test_every_requirement_is_pinned_in_the_lock_within_its_specifier():
    pins = _pins()
    assert len(pins) > len(_requirements())                # the lock holds the transitive set too
    for req in _requirements():
        ver = pins.get(guard._canon(req.name))
        assert ver is not None, f"{req.name} in requirements.txt, absent from requirements.lock"
        assert req.specifier.contains(ver, prereleases=True), f"{req.name}=={ver} outside {req.specifier}"


def test_ci_installs_the_lock_on_productions_python():
    wf = REPO / ".github" / "workflows"
    for name in ("tests.yml", "nightly-audit.yml"):
        text = (wf / name).read_text()
        assert "pip install -r requirements.lock" in text and "pip install -r requirements.txt" not in text, name
        assert re.search(r"python-version: '3\.12'", text), name      # venv/ is 3.12 (the lock's header)
    hb = (wf / "session-heartbeat.yml").read_text()
    assert "requirements.lock" in hb and ">=4.0.0" not in hb           # the calendar at the lock's version
    assert "Python 3.12." in LOCK.read_text()


def test_the_hooks_run_productions_venv():
    for rel in ("scripts/git-hooks/pre-push", "scripts/git-hooks/pre-commit", "scripts/ci_local.sh"):
        text = (REPO / rel).read_text()
        assert 'py="$repo/venv/bin/python"' in text and 'py="$repo/.venv/bin/python"' not in text, rel


def test_lock_mismatches_split_runtime_and_dev(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text("yfinance>=0.2.40\npandas_market_calendars>=4\nruff>=0.16\nfastapi>=0.1\nnot-installed>=1\n")
    lock = tmp_path / "requirements.lock"
    lock.write_text("# header\nyfinance==1.2.2\npandas-market-calendars==5.3.2\nruff==0.16.8\n")
    have = {"yfinance": "0.2.66", "pandas_market_calendars": "5.3.2", "ruff": "0.17.4", "fastapi": "0.135.3"}
    runtime, dev = guard.lock_mismatches(req, lock, version=lambda n: have.get(n))
    assert runtime == ["yfinance installed 0.2.66, lock 1.2.2", "fastapi installed 0.135.3, lock absent"]
    assert dev == ["ruff installed 0.17.4, lock 0.16.8"]                 # named, never refused
    have.update(yfinance="1.2.2", fastapi=None)
    assert guard.lock_mismatches(req, lock, version=lambda n: have.get(n))[0] == []


def test_writer_refuses_an_unpinned_line():
    assert writer.render(["a==1", "b==2"], "venv/bin/python", "3.12.3").endswith("a==1\nb==2\n")
    with pytest.raises(SystemExit):
        writer.render(["a==1", "-e git+https://example.invalid/x#egg=x"], "venv/bin/python", "3.12.3")
    with pytest.raises(SystemExit):
        writer.render(["x @ file:///tmp/x"], "venv/bin/python", "3.12.3")


def _pytest(env_extra: dict) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("APEX_CALLMON_OUT", "APEX_CALLMON_OWNER",
                                                            "APEX_REQUIREMENTS_FILE", "APEX_REQUIREMENTS_LOCK")}
    env.update(env_extra)
    target = "tests/test_requirements_lock.py::test_lock_mismatches_split_runtime_and_dev"
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", target], cwd=REPO,
                          env=env, capture_output=True, text=True, timeout=120, check=False)


def test_a_version_off_the_lock_refuses_the_run_before_collection(tmp_path):
    """Induced through the real launcher: a lock whose yfinance pin differs from what is installed."""
    from importlib import metadata
    have = metadata.version("yfinance")
    lock = tmp_path / "requirements.lock"
    lock.write_text(re.sub(r"(?mi)^yfinance==.*$", "yfinance==0.0.1", LOCK.read_text()))
    r = _pytest({"APEX_REQUIREMENTS_LOCK": str(lock)})
    assert r.returncode == 3, (r.stdout[-500:], r.stderr[-500:])
    assert f"yfinance installed {have}, lock 0.0.1" in r.stderr and "venv/bin/python" in r.stderr
    assert "passed" not in r.stdout
    r = _pytest({"APEX_REQUIREMENTS_LOCK": str(tmp_path / "absent.lock")})
    assert r.returncode == 3 and "is missing" in r.stderr
    # positive control: the real lock runs the test
    r = _pytest({})
    assert r.returncode == 0 and "1 passed" in r.stdout, (r.stdout[-500:], r.stderr[-500:])


def test_writer_freezes_this_interpreter_into_a_pinned_file(tmp_path):
    lines = writer.freeze_lines()
    assert lines and all("==" in l for l in lines) and not any(l.startswith(("pip==", "setuptools==")) for l in lines)
    out = tmp_path / "requirements.lock"
    assert writer.main([str(out)]) == 0
    text = out.read_text()
    assert text.startswith("# The lock") and f"Python {sys.version_info[0]}.{sys.version_info[1]}." in text
    assert [l for l in text.splitlines() if not l.startswith("#")] == lines
