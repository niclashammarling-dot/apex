"""The biweekly pass over checks that stand by (riktning, Niclas 2026-12-16: "idle bör stå och vakta, ungefär som standing by.
Inte sleeping … en aktiv kontrollant. Vi testar varannan vecka och ser om det blir för sällan").

    venv/bin/python scripts/idle_pass.py --list               # which checks were idle in the published history, how often and why
    venv/bin/python scripts/idle_pass.py --run [97 111 …]     # each idle check on a copy with its fault put in, through the whole chain
    venv/bin/python scripts/idle_pass.py --subjects           # every check on a copy: what it read, and which read nothing at all

An idle check says that it had nothing to judge. Nothing shows that it would fire the day it has. --run puts the fault into a
copy of the repository and its database and follows it: the data, the check, the flag, the published state, the bundle's
item. The same copy without the fault must stay quiet. A check that is idle and has no fault written for it here is named and
fails the pass. --subjects is the other half: a check whose tables and files are all empty reads clean because there is
nothing left to read. The real repository and database are only read.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
BRANCH, STATE = "origin/audit-state", "latest.json"
STOCKHOLM = ZoneInfo("Europe/Stockholm")


# ── the published history ─────────────────────────────────────────────────────

def _git(*argv: str, cwd: Path = ROOT) -> str:
    r = subprocess.run(["git", *argv], cwd=cwd, capture_output=True, text=True, timeout=120, check=False)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(argv[:3])}: {r.stderr.strip()[-200:]}")
    return r.stdout


def history(show: Callable[..., str] = _git) -> list[dict]:
    """Every published state, oldest first, that carries the idle field (since 2026-12-16)."""
    out = []
    for h in reversed(show("log", "--format=%h", BRANCH, "--", STATE).split()):
        d = json.loads(show("show", f"{h}:{STATE}"))
        if "idle" in d:
            out.append(d)
    return out


def idle_nights(states: list[dict]) -> dict[int, dict]:
    """{check: runs idle, of how many, first and last, its reasons}."""
    out: dict[int, dict] = {}
    for d in states:
        for num, name, _, why in d["idle"]:
            x = out.setdefault(num, {"name": name, "idle": 0, "of": len(states), "first": d["generated_at"], "reasons": set()})
            x["idle"], x["last"] = x["idle"] + 1, d["generated_at"]
            x["reasons"].add(why)
    return out


# ── the faults ────────────────────────────────────────────────────────────────

def _last_session_evening() -> datetime:
    """Half an hour after the close of the last session day before today: inside check 97's reading."""
    from backend.scheduler import _nyse_session_bounds
    d = datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)
    while (b := _nyse_session_bounds(d.isoformat())) is None:
        d -= timedelta(days=1)
    return b[1].astimezone(timezone.utc) + timedelta(minutes=30)


def exit_checks_stopped(copy: Path, put_in: bool) -> dict:
    """An open demo trade whose exit checks stopped three hours before the close; without the fault they ran to it."""
    evening = _last_session_evening()
    stamp = (evening - timedelta(hours=3 if put_in else 0, minutes=30)).isoformat()
    db = sqlite3.connect(copy / "data/apex.db")
    with db:
        db.execute("UPDATE trades SET outcome = 'WIN' WHERE outcome = 'OPEN'")
        db.execute("UPDATE trades SET outcome = 'OPEN', exited_at = NULL, timestamp = ?, exits_checked_at = ? WHERE id = (SELECT MAX(id) FROM trades)",
                   ((evening - timedelta(days=5)).isoformat(), stamp))
    db.close()
    return {"now": evening}


def midday_run_missing(copy: Path, put_in: bool) -> dict:
    """Seven days of midday logs that end well, one of them gone; the week is moved past the task's first day."""
    from audit.checks_gate import _C111_DAYS, _C111_SINCE
    today = date.fromisoformat(_C111_SINCE) + timedelta(days=_C111_DAYS)
    logs = copy / "logs"
    logs.mkdir(exist_ok=True)
    for k in range(_C111_DAYS, 0, -1):
        log = logs / f"audit_publish_{today - timedelta(days=k)}.log"
        if put_in and k == 2:
            log.unlink(missing_ok=True)
        else:
            log.write_text("end: rc=0\n")
    return {"today": today}


FAULTS: dict[int, Callable[[Path, bool], dict]] = {97: exit_checks_stopped, 111: midday_run_missing}

# Runs in the copy, so that REPO, the state file and the bundle are the copy's.
_CHAIN = """
import json, sys
from datetime import date, datetime
from audit import _audit_core as core, bundle, checks_code, checks_config, checks_data, checks_gate, checks_sector, mechanical_checks as mc
num, kw = int(sys.argv[1]), {k: (datetime if "T" in v else date).fromisoformat(v) for k, v in json.loads(sys.argv[2]).items()}
check = next(getattr(m, f"check{num}") for m in (checks_gate, checks_data, checks_config, checks_code, checks_sector) if hasattr(m, f"check{num}"))
check(**kw)
mc.emit_state(bundle.LATEST)
state = json.loads(bundle.LATEST.read_text())
print("CHAIN " + json.dumps({
    "called_by_the_audit": num in mc._executed_checks(),
    "idle": [i for i in state["idle"] if i[0] == num],
    "state": [f for f in state["findings"] if f[0] == num],
    "bundle": [i["text"] for i in bundle.findings_items() if i["text"].startswith(f"CHECK {num} ")]}))
"""


@contextmanager
def copy_of_the_repository():
    """A worktree of HEAD in a temporary folder with a copy of the database, removed again."""
    with tempfile.TemporaryDirectory(prefix="apex-idle-pass-") as tmp:
        there = Path(tmp) / "apex"
        _git("worktree", "add", "--detach", str(there), "HEAD")
        try:
            (there / "data").mkdir(exist_ok=True)
            src, dst = sqlite3.connect(f"file:{ROOT / 'data/apex.db'}?mode=ro", uri=True), sqlite3.connect(there / "data/apex.db")
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
            yield there
        finally:
            _git("worktree", "remove", "--force", str(there))


def follow(copy: Path, num: int, put_in: bool) -> dict:
    kw = {k: v.isoformat() for k, v in FAULTS[num](copy, put_in).items()}
    r = subprocess.run([sys.executable, "-c", _CHAIN, str(num), json.dumps(kw)], cwd=copy, capture_output=True, text=True, timeout=300, check=False)
    line = next((x for x in r.stdout.splitlines() if x.startswith("CHAIN ")), None)
    if line is None:
        raise RuntimeError(f"check {num}: the chain gave no answer: {r.stderr.strip()[-400:]}")
    return json.loads(line[6:])


def verdict(fired: dict, quiet: dict) -> list[str]:
    """What broke along the chain; nothing when the fault arrived and the copy without it stayed quiet."""
    out = []
    if not fired["called_by_the_audit"]:
        out.append("no run() calls the check")
    if fired["idle"]:
        out.append(f"idle with the fault in place: {fired['idle'][0][3]}")
    elif not fired["state"]:
        out.append("the fault gave no finding")
    elif not fired["bundle"]:
        out.append("the finding did not reach the bundle")
    if quiet["state"]:
        out.append(f"fires without the fault too: {quiet['state'][0][4][:120]}")
    if quiet["idle"]:
        out.append(f"still idle without the fault, so quiet says nothing: {quiet['idle'][0][3]}")
    return out


# ── what each check read ──────────────────────────────────────────────────────

_SUBJECTS = """
import builtins, json, re, sqlite3, sys
from collections import defaultdict
from pathlib import Path
seen, now = defaultdict(lambda: {"queries": 0, "rows": 0, "files": {}, "tables": {}}), [None]
plain_connect, plain_open = sqlite3.connect, builtins.open
class Rows(sqlite3.Cursor):
    def _n(self, k):
        if now[0] is not None: seen[now[0]]["rows"] += k
    def execute(self, sql, *a):
        if now[0] is not None and re.match(r"\\s*(SELECT|WITH)", sql, re.I):
            seen[now[0]]["queries"] += 1
            for t in re.findall(r"\\b(?:FROM|JOIN)\\s+(\\w+)", sql, re.I): seen[now[0]]["tables"].setdefault(t, 0)
        return super().execute(sql, *a)
    def fetchone(self):
        r = super().fetchone(); self._n(r is not None and any(x not in (None, 0) for x in tuple(r))); return r
    def fetchall(self):
        r = super().fetchall(); self._n(len(r)); return r
    def fetchmany(self, *a):
        r = super().fetchmany(*a); self._n(len(r)); return r
    def __next__(self):
        r = super().__next__(); self._n(1); return r
class Db(sqlite3.Connection):
    def cursor(self, factory=Rows): return super().cursor(factory)
    def execute(self, sql, *a): return self.cursor().execute(sql, *a)
def connect(*a, **kw):
    kw.setdefault("factory", Db); return plain_connect(*a, **kw)
sqlite3.connect = connect
def opened(f, *a, **kw):
    h = plain_open(f, *a, **kw)
    if now[0] is not None and isinstance(f, (str, Path)):
        try: seen[now[0]]["files"][str(f)] = Path(f).stat().st_size
        except OSError: pass
    return h
builtins.open = opened
plain_read = Path.read_text
def read_text(self, *a, **kw):
    t = plain_read(self, *a, **kw)
    if now[0] is not None: seen[now[0]]["files"][str(self)] = len(t)
    return t
Path.read_text = read_text
from audit import _audit_core as core, checks_code, checks_config, checks_data, checks_gate, checks_sector
ran = set()
def told(num, f):
    def g(*a, **kw):
        now[0] = num; ran.add(num)
        try: return f(*a, **kw)
        finally: now[0] = None
    return g
for m in (checks_gate, checks_data, checks_config, checks_code, checks_sector):
    for n in [n for n in vars(m) if re.fullmatch(r"check\\d+", n)]:
        setattr(m, n, told(int(n[5:]), getattr(m, n)))
for m in (checks_config, checks_gate, checks_data, checks_sector, checks_code):
    m.run()
db = plain_connect("file:data/apex.db?mode=ro", uri=True)
real = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
size = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in {t for v in seen.values() for t in v["tables"]} & real}
print("SUBJECTS " + json.dumps({"seen": {k: {**v, "tables": {t: size.get(t, 0) for t in v["tables"]}} for k, v in seen.items()},
      "found": sorted({f[0] for f in core.findings}), "skipped": sorted({s[0] for s in core.skipped}), "idle": sorted({s[0] for s in core.idle}), "ran": sorted(ran)}))
"""


def rests_on(v: dict) -> str:
    """What a check stood on: rows it was given, files it read, tables it asked and that hold rows (it looks for something that
    has not happened), or nothing."""
    if v["rows"]:
        return "rows"
    if any(v["files"].values()):
        return "files"
    return "a table with nothing it looks for" if any(v["tables"].values()) else "nothing"


def without_a_subject(d: dict) -> list[int]:
    """Checks that ran, found nothing, and rest on nothing."""
    heard = set(d["found"]) | set(d["skipped"]) | set(d["idle"])
    return sorted(int(k) for k, v in d["seen"].items() if int(k) not in heard and rests_on(v) == "nothing")


def subjects(copy: Path) -> dict:
    r = subprocess.run([sys.executable, "-c", _SUBJECTS], cwd=copy, capture_output=True, text=True, timeout=1800, check=False)
    line = next((x for x in r.stdout.splitlines() if x.startswith("SUBJECTS ")), None)
    if line is None:
        raise RuntimeError(f"the checks gave no answer: {r.stderr.strip()[-600:]}")
    return json.loads(line[9:])


# ── the pass ──────────────────────────────────────────────────────────────────

def run(nums: list[int], log=print) -> int:
    bad = 0
    with copy_of_the_repository() as copy:
        for n in nums:
            if n not in FAULTS:
                log(f"CHECK {n}: NO FAULT WRITTEN: put one in FAULTS, or nothing shows that it would fire")
                bad += 1
                continue
            quiet, fired = follow(copy, n, False), follow(copy, n, True)
            wrong = verdict(fired, quiet)
            bad += bool(wrong)
            log(f"CHECK {n}: " + (f"FAILED: {'; '.join(wrong)}" if wrong else f"fires, all the way to the bundle: {fired['bundle'][0][:200]}"))
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--run", nargs="*", type=int, metavar="CHECK")
    ap.add_argument("--subjects", action="store_true")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(ROOT))
    if not (a.list or a.subjects or a.run is not None):
        ap.print_help()
        return 2
    bad = 0
    if a.list or a.run == []:
        states = history()
        found = idle_nights(states)
        print(f"{len(states)} published runs with the idle field; {len(found)} check(s) idle in some of them")
        for n, x in sorted(found.items()):
            print(f"  CHECK {n} {x['name']}: {x['idle']} of {x['of']}, last {x['last'][:16]}: {'; '.join(sorted(x['reasons']))}")
    if a.run is not None:
        bad += run(a.run or sorted(found))
    if a.subjects:
        with copy_of_the_repository() as copy:
            for f in ("logs", "data"):                                 # what the checks read beside the database, untracked files included
                for p in (ROOT / f).glob("*"):
                    if p.is_file() and p.name != "apex.db" and not re.search(r"-(shm|wal)$", p.name) and not (copy / f / p.name).exists():
                        (copy / f).mkdir(exist_ok=True)
                        shutil.copy(p, copy / f / p.name)
            d = subjects(copy)
        empty = without_a_subject(d)
        print(f"{len(d['seen'])} checks ran and read something; {len(d['found'])} with a finding, {len(d['skipped'])} skipped, {len(d['idle'])} idle")
        by = defaultdict(list)
        for k, v in d["seen"].items():
            by[rests_on(v)].append(int(k))
        print("what they rest on: " + "; ".join(f"{what} {len(ks)}" for what, ks in sorted(by.items(), key=lambda kv: -len(kv[1]))))
        print(f"looking for what has not happened: {sorted(by['a table with nothing it looks for'])}")
        print(f"read only through git or a module, so not judged here: {sorted(set(d['ran']) - {int(k) for k in d['seen']})}")
        print(f"quiet and without a subject: {empty or 'none'}")
        bad += len(empty)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
