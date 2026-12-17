"""
The pre-push test selection (2026-12-12, R180 d; prep vault raw/notes/2026-12/2026-12-08-apex-r180-ci-local-prep.md,
build items c and c2; R185.3). Read by scripts/ci_local.sh --changed BASE.

What runs, for the working tree against BASE:
  - the whole suite when a change reaches every test while the call map ties it to none: any conftest.py, pytest.ini,
    pyproject.toml, setup.cfg, tox.ini, requirements*.txt, or tests/coverage/ (Niclas 2026-12-08: a selective run would
    be green without having tried anything);
  - a changed test file, whole;
  - a shared helper under tests/ (tests/book_cfg.py: 27 importers at the prep): the test files that import it;
  - a tests/fixtures/ data file: the test files that name it, else the whole suite;
  - a changed function under backend/, audit/, scripts/: the tests the call map (logs/callmap.json, written by
    ci_local.sh --full) lists for it, old key included when it was removed; a changed function the map does not know
    (new, or the map is older): the test files that import its module. A function nothing reaches is then the
    ratchet's (check --changed), which fails it if it is a money function;
  - any changed path: the test files that name it (R185.3, 2026-12-10: a test reading CHECKS.md, PARAMETERS.json or
    QUESTIONS.md as data is selected).
  - a file whose bytes engine_fast._signal_code_hash reads (engine_fast.py and backend/signals/*.py): the test files that
    name a reader of that hash (HASH_READERS). The hash enters the optimizer's objective hash, so any edit there, even
    one no decision reads, invalidates NOISE_FLOOR; the call map cannot see a byte read (2026-12-17, vault 12-17 order
    Inkommet 7: an engine_fast edit pushed green locally and CI 500 failed test_audit_check98).
A missing or unreadable map is said on stderr (MAP: missing), never skipped silently; the importers stand in.

Output on stdout: `FULL <reason>`, or one selection (test file or node id) per line. A summary line goes to stderr.
Usage: python -m tests.coverage.selection BASE [MAP.json]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from tests.coverage import ratchet as r

ROOT = r.ROOT
FULL_NAMES = {"conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"}
# engine_fast._signal_code_hash hashes engine_fast.py and backend/signals/*.py (kept in step by
# tests/test_ci_local.py::test_hashed_files_mirror_what_the_signal_code_hash_reads, which records the hash's reads).
HASH_READERS = ("_signal_code_hash", "noise_floor_valid", "_objective_hash")


def hashed_by_signal_code(path: str) -> bool:
    if path == "backend/backtest/engine_fast.py":
        return True
    return path.startswith("backend/signals/") and path.endswith(".py") and path.count("/") == 2


def changed_paths(base: str, root: Path = ROOT) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "diff", "--name-only", base], capture_output=True, text=True, check=True)
    return out.stdout.split()


def full_reason(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    if name in FULL_NAMES:
        return f"{path} reaches every test"
    if "/" not in path and re.fullmatch(r"requirements.*\.txt", name):
        return f"{path} changes the environment"
    if path.startswith("tests/coverage/"):
        return f"{path} is the selection or the recorder itself"
    return None


def test_files(root: Path = ROOT) -> dict[str, str]:
    return {str(p.relative_to(root)): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted((root / "tests").rglob("test_*.py"))}


def importers(module_path: str, tests: dict[str, str]) -> set[str]:
    """Test files that import the module at module_path (backend/gate/l6_review.py, tests/book_cfg.py)."""
    dotted = module_path[:-3].replace("/", ".")
    parent, _, name = dotted.rpartition(".")
    pats = [re.compile(rf"\b{re.escape(dotted)}\b")]
    if parent:
        pats.append(re.compile(rf"from\s+{re.escape(parent)}\s+import\s+(\([^)]*|[^\n]*)\b{re.escape(name)}\b"))
    if module_path.startswith("tests/"):
        pats.append(re.compile(rf"^\s*(from|import)\s+{re.escape(name)}\b", re.M))
    return {f for f, text in tests.items() if any(p.search(text) for p in pats)}


def naming(path: str, tests: dict[str, str]) -> set[str]:
    return {f for f, text in tests.items() if path in text and f != path}


def load_map(path: Path) -> tuple[dict | None, str]:
    try:
        d = json.loads(path.read_text())
        return d, f"MAP: {path} ({len(d['map'])} functions, {len(d['tests'])} tests)"
    except FileNotFoundError:
        return None, f"MAP: missing ({path}); run scripts/ci_local.sh --full once; importers stand in"
    except (OSError, ValueError, KeyError) as e:
        return None, f"MAP: unreadable ({path}: {e}); importers stand in"


def select(base: str, map_path: Path, root: Path = ROOT) -> tuple[list[str], list[str]]:
    """(selection, info lines). selection[0] starting with FULL means the whole suite."""
    paths = changed_paths(base, root)
    info: list[str] = []
    for p in paths:
        why = full_reason(p)
        if why:
            return [f"FULL {why}"], [f"changed paths {len(paths)}"]
    tests = test_files(root)
    cmap, line = load_map(map_path)
    info.append(line)
    sel: set[str] = set()
    for p in paths:
        exists = (root / p).exists()
        if p.startswith("tests/"):
            if p in tests and exists:
                sel.add(p)
            elif p.startswith("tests/fixtures/"):
                hits = naming(p.rsplit("/", 1)[-1], tests) | naming(p, tests)
                if not hits:
                    return [f"FULL {p} is named by no test file"], info
                sel |= hits
            elif p.endswith(".py") and exists:
                sel |= importers(p, tests)
        sel |= naming(p, tests)
        if hashed_by_signal_code(p):
            sel |= {f for f, text in tests.items() if any(k in text for k in HASH_READERS)}
    funcs = r.defined(root)
    ch = r.changed_functions(base, funcs, root)
    removed: set[tuple[str, str]] = set()
    for p in paths:
        if p.endswith(".py") and p.startswith(r.SCOPE):
            src = r.source_at(base, p, root)
            old = r.functions_in(src) if src else {}
            removed |= {(p, q) for q in old if (p, q) not in funcs}
    nomap = []
    for f, q in sorted(ch | removed):
        hits = (cmap or {}).get("map", {}).get(f"{f}::{q}") if cmap else None
        if hits:
            sel |= {cmap["tests"][i] for i in hits}
        elif (f, q) in funcs:
            nomap.append(f)
            sel |= importers(f, tests)
    sel = {x for x in sel if (root / x.split("::")[0]).exists()}   # a map entry for a test file since removed
    info.append(f"changed paths {len(paths)}, changed functions {len(ch)}, removed {len(removed)}, "
                f"without a map entry {len(nomap)}, selected {len(sel)}")
    return sorted(sel), info


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip().split("Usage:")[-1].strip())
        return 0 if argv else 2
    base = argv[0]
    map_path = Path(argv[1]) if len(argv) > 1 else ROOT / "logs" / "callmap.json"
    sel, info = select(base, map_path)
    for line in info:
        print(line, file=sys.stderr)
    for s in sel:
        print(s)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
