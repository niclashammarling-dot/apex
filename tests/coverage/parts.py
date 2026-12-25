"""
The suite in parts at once (2026-12-25; Niclas 2026-12-24: "En sak vi behöver fundera över är testsviten. Den ökar markant nu både i
storlek och tidsåtgång. Alternativ?"). N pytest processes share the test files; a file is never split, so what its tests share is built
once. The files are dealt by the time they took the last run, longest first, each to the part with least to do. Nothing is installed.

  python -m tests.coverage.parts N [test files or node ids ...]        (none given: every tests/test_*.py)

  Recording   APEX_CALLMON_OUT and APEX_CALLMAP_OUT mean what they mean for one process (tests/coverage/callmon.py): each part writes
              its own file, and they are laid together here.
  Times       logs/test_times.json, written after every run of the whole suite; without it TIMES, the copy GitHub deals by.
  Output      the parts' output one after another, then one summary line in pytest's own form, with the number of parts.
  Exit        0 when every part is green, else the worst part's code. A part that dies without a summary is a failure and says so.

As a pytest plugin (-p tests.coverage.parts) it writes the seconds each file took to APEX_TIMES_OUT.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAST = ROOT / "logs" / "test_times.json"
TIMES = Path(__file__).with_name("test_times.json")
_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|deselected|xfailed|xpassed|warnings?)")
_seconds: Counter = Counter()


def pytest_runtest_logreport(report):
    _seconds[report.nodeid.split("::")[0]] += report.duration


def pytest_sessionfinish(session, exitstatus):
    if os.environ.get("APEX_TIMES_OUT"):
        Path(os.environ["APEX_TIMES_OUT"]).write_text(json.dumps(_seconds))


def times() -> dict[str, float]:
    for f in (LAST, TIMES):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


def deal(ids: list[str], n: int, took: dict[str, float]) -> list[list[str]]:
    """The ids in n hands, a file's ids together: the longest file first, to the hand with least to do. A file nobody has timed counts
    as an ordinary one (the middle of those that have been)."""
    by_file: dict[str, list[str]] = {}
    for i in ids:
        by_file.setdefault(i.split("::")[0], []).append(i)
    known = sorted(took[f] for f in by_file if f in took)
    ordinary = known[len(known) // 2] if known else 1.0
    hands: list[list[str]] = [[] for _ in range(max(1, min(n, len(by_file))))]
    load = [0.0] * len(hands)
    for f in sorted(by_file, key=lambda f: (-took.get(f, ordinary), f)):
        k = min(range(len(hands)), key=lambda k: (load[k], len(hands[k])))        # an even deal where the times say nothing: a part
        hands[k] += by_file[f]                                                    # with no file would run them all
        load[k] += took.get(f, ordinary)
    return hands


def lay_together(files: list[Path], out: Path, as_map: bool) -> None:
    """The parts' recordings as one process would have written them."""
    got = [json.loads(f.read_text()) for f in files if f.exists()]
    if not as_map:
        out.write_text(json.dumps(sorted({tuple(x) for g in got for x in g})))
        return
    tests = sorted({t for g in got for t in g["tests"]})
    at = {t: i for i, t in enumerate(tests)}
    whole = {name: {} for name in ("map", "reads", "lists")}
    for g in got:
        for name, d in whole.items():
            for k, hits in g[name].items():
                d.setdefault(k, set()).update(at[g["tests"][i]] for i in hits)
    out.write_text(json.dumps({"tests": tests, **{name: {k: sorted(v) for k, v in sorted(d.items())} for name, d in whole.items()}}))


def summary(texts: list[str], seconds: float) -> str:
    """One line in pytest's form, counted over the parts."""
    total: Counter = Counter()
    for t in texts:
        last = [ln for ln in t.splitlines() if re.search(r"\d+ (?:passed|failed|errors?)\b.* in [\d.]+s", ln)]
        for k, what in _COUNT.findall(last[-1]) if last else ():
            total[{"error": "errors", "warning": "warnings"}.get(what, what)] += int(k)
    order = ("failed", "passed", "skipped", "deselected", "xfailed", "xpassed", "warnings", "errors")
    m, s = divmod(int(seconds), 60)
    return ", ".join(f"{total[w]} {w}" for w in order if total[w]) + f" in {seconds:.2f}s (0:{m:02d}:{s:02d}), {len(texts)} parts at once"


def main(argv: list[str]) -> int:
    if not argv or not argv[0].isdigit():
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    n, ids = int(argv[0]), argv[1:]
    whole = not ids
    ids = ids or sorted(str(p.relative_to(ROOT)) for p in (ROOT / "tests").rglob("test_*.py"))
    hands, began = deal(ids, n, times()), time.monotonic()
    with tempfile.TemporaryDirectory(prefix="apex_parts_") as tmp:
        runs = []
        for k, hand in enumerate(hands):
            env = {**os.environ, "APEX_TIMES_OUT": f"{tmp}/times{k}"}
            env.pop("APEX_CALLMON_OWNER", None)                                   # each part owns its own recording
            for name in ("APEX_CALLMON_OUT", "APEX_CALLMAP_OUT"):
                if os.environ.get(name):
                    env[name] = f"{tmp}/{name}{k}"
            log = open(f"{tmp}/out{k}", "w", encoding="utf-8")
            runs.append((subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-rsfE", "-p", "no:cacheprovider", "-p", "tests.coverage.parts", *hand],
                                          cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT), log))
        codes = [p.wait() for p, _ in runs]
        for _, log in runs:
            log.close()
        texts = [Path(f"{tmp}/out{k}").read_text(encoding="utf-8", errors="replace") for k in range(len(hands))]
        for k, (t, code) in enumerate(zip(texts, codes)):
            print(t, end="" if t.endswith("\n") else "\n")
            if not _COUNT.search(t) and code != 5:
                print(f"ERROR part {k + 1} of {len(hands)} ended with code {code} and no summary: {', '.join(hands[k][:4])} …")
        for name, as_map in (("APEX_CALLMON_OUT", False), ("APEX_CALLMAP_OUT", True)):
            if os.environ.get(name):
                lay_together([Path(f"{tmp}/{name}{k}") for k in range(len(hands))], Path(os.environ[name]), as_map)
        if whole:
            took = {f: round(s, 2) for k in range(len(hands)) if Path(f"{tmp}/times{k}").exists()
                    for f, s in json.loads(Path(f"{tmp}/times{k}").read_text()).items()}
            LAST.parent.mkdir(exist_ok=True)
            LAST.write_text(json.dumps(took, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    print(summary(texts, time.monotonic() - began))
    left = [c for c in codes if c not in (0, 5)]                                  # 5: a part where every id was deselected
    return max(left) if left else 0 if 0 in codes else 5


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
