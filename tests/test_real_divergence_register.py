"""REAL divergence register gate (INDEX "APEX REAL divergence register: real checked at every step"; Niclas 2026-12-18:
"vi behöver noga kontrollera real för varje steg … missar där har riktiga kostnader").

A commit from START that touches a real writer adds a row of audit/REAL_DIVERGENCE.md dated that day in the same
commit, or carries `Real-divergence: none reached — <why>`. Phase 1 (a4a54a7, 2026-12-18) predates the gate and is
back-filled as RD-6. Positive control: a planted repo where a one-sided real commit is refused.
"""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REGISTER = "audit/REAL_DIVERGENCE.md"
START = "2026-12-22"
REAL_WRITER = re.compile(r"^backend/(?:brokers/alpaca_real\.py|routers/real_router\.py|(?:.+/)?real_[a-z0-9_]+\.py|"
                         r"(?:.+/)?[a-z0-9_]+_real\.py)$")
TRAILER = re.compile(r"^Real-divergence: none reached\s+[—-]\s+\S", re.M)
STATUS = {"suspected", "verified-same", "verified-differs", "unverifiable-yet"}
ROW = re.compile(r"^\| (RD-\d+) \|")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def violations(repo: Path, start: str = START) -> list[str]:
    """Commits from `start` touching a real writer with neither a register row dated that day nor the trailer."""
    out = []
    log = _git(repo, "log", "--format=%H %cs", f"--since={start} 00:00", "--", "backend")
    for line in log.splitlines():
        sha, day = line.split()
        if day < start:
            continue
        files = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha).split()
        if not any(REAL_WRITER.match(f) for f in files):
            continue
        if TRAILER.search(_git(repo, "log", "-1", "--format=%B", sha)):
            continue
        diff = _git(repo, "show", "--format=", "-U0", sha, "--", REGISTER) if REGISTER in files else ""
        added = [ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
        if not any(ROW.match(ln) and ln.rstrip().rstrip("|").rstrip().endswith(day) for ln in added):
            out.append(f"{sha[:7]} {day}: touches a real writer without a {REGISTER} row dated {day} "
                       f"or a `Real-divergence: none reached — <why>` trailer")
    return out


def test_register_rows_are_complete():
    rows = [ln for ln in (ROOT / REGISTER).read_text(encoding="utf-8").splitlines() if ROW.match(ln)]
    assert len(rows) >= 7
    ids = [ROW.match(r).group(1) for r in rows]
    assert len(ids) == len(set(ids)), ids
    for r in rows:
        cells = [c.strip() for c in r.strip().strip("|").split("|")]
        assert len(cells) == 7 and all(cells), r[:80]
        assert cells[2] in STATUS, (cells[0], cells[2])
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells[6]), (cells[0], cells[6])


def test_every_real_writer_commit_since_start_dates_a_row():
    if _git(ROOT, "rev-parse", "--is-shallow-repository").strip() == "true":
        pytest.fail("shallow clone: the REAL register gate needs full history (fetch-depth: 0)")
    assert violations(ROOT) == []


def _repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    (r / "backend/brokers").mkdir(parents=True)
    (r / "audit").mkdir()
    (r / REGISTER).write_text("| ID | Behaviour | Status | First phase | Check | Result | Dated |\n|---|---|---|---|---|---|---|\n")
    _git(r.parent, "init", "-q", str(r))
    return r


def _commit(r: Path, msg: str, when: str, files: dict) -> None:
    for path, text in files.items():
        p = r / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    env = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    import os
    subprocess.run(["git", "-C", str(r), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg],
                   check=True, env={**os.environ, **env})


def test_positive_control_a_one_sided_real_commit_is_refused(tmp_path):
    r = _repo(tmp_path)
    _commit(r, "base", "2026-12-20T10:00:00", {"backend/brokers/alpaca_real.py": "v0\n"})
    _commit(r, "phase 2 orders", "2026-12-23T10:00:00", {"backend/brokers/alpaca_real.py": "v1\n"})
    assert len(violations(r, "2026-12-22")) == 1                             # one-sided: refused
    reg = (r / REGISTER).read_text()
    _commit(r, "phase 2 with its row", "2026-12-24T10:00:00", {"backend/brokers/alpaca_real.py": "v2\n",
            REGISTER: reg + "| RD-1 | fees | suspected | 2 | c | r | 2026-12-24 |\n"})
    _commit(r, "rename only\n\nReal-divergence: none reached — a rename, no call changes", "2026-12-25T10:00:00",
            {"backend/brokers/alpaca_real.py": "v3\n"})
    _commit(r, "stale row", "2026-12-26T10:00:00", {"backend/routers/real_router.py": "x\n",
            REGISTER: reg + "| RD-1 | fees | suspected | 2 | c | r | 2026-12-24 |\n"
            "| RD-2 | pdt | suspected | 2 | c | r | 2026-12-20 |\n"})
    got = violations(r, "2026-12-22")
    assert [v.split()[1] for v in got] == ["2026-12-26:", "2026-12-23:"]    # dated row and trailer pass
    _commit(r, "new writer", "2026-12-27T10:00:00", {"backend/execution/real_orders.py": "x\n"})
    assert violations(r, "2026-12-22")[0].split()[1] == "2026-12-27:"       # a later real_* writer is read too
