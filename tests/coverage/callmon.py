"""
Opt-in call recorder for the function ratchet (tests/coverage/ratchet.py): every repo code object the suite starts,
once each, keyed (file, qualname). Loaded by tests/conftest.py only when APEX_CALLMON_OUT is set, so a plain pytest
is unchanged. Moved into apex 2026-11-07 from the vault's measurement copy (Vault/data/apex-inventory/callmon.py,
11-05), which keyed on co_name: two methods with one name in one file merged. co_qualname keeps them apart
(Class.method, outer.<locals>.inner), the key the baseline and the change gate use.
sys.monitoring (3.12+): PY_START fires once per code object and the callback disables itself, so the cost is one
call per function, not per call.

Map mode (2026-12-12, R180 d; prep vault raw/notes/2026-12/2026-12-08-apex-r180-ci-local-prep.md items 1 and 6): with
APEX_CALLMAP_OUT set, each test re-arms PY_START (restart_events in a tryfirst runtest_setup), so every code object
reports once per test, and the recorder also writes {"tests": [nodeid, ...], "map": {"file::qualname": [index, ...]}}
there. Measured at the prep: no wall-time cost on the whole suite (952.6 s against 951.9 s). Only repo code outside
.venv is mapped (the prep's 247 map-only keys: 244 site-packages, 3 tests/ objects started before registration).
scripts/ci_local.sh --full writes it to logs/callmap.json; --changed reads it.

What a test reads (2026-12-23; vault apex Wednesday 12-23 order, item 7): the map also holds {"reads": {path: [index, …]},
"lists": {folder: [index, …]}}, from the interpreter's own audit events: every file of the repository a test opened as
data, and every folder it listed. A test that reads a whole folder calls no function of the files in it, so the call map
could not tie it to them, and a push that was green here went red in CI (539, 2026-12-22). A module that reads at import is
its file's. Source read by the import system, or by pytest as it rewrites a test module, is not data.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO = os.environ.get("APEX_CALLMON_REPO") or str(Path(__file__).resolve().parents[2]) + os.sep   # override: its test only
# Both venvs are third-party code (2026-12-18: the hooks moved from .venv/ to venv/, production's; with only .venv
# excluded, every venv/ site-packages function would have entered the call map as repo code).
VENVS = (REPO + ".venv" + os.sep, REPO + "venv" + os.sep)
M = sys.monitoring
seen: set[tuple[str, str]] = set()
MAP_OUT = os.environ.get("APEX_CALLMAP_OUT")
current = ["<collect>"]
reader = ["<collect>"]                       # the test, or the test file while it is imported
callmap: dict[str, set[str]] = {}
reads: dict[str, set[str]] = {}
lists: dict[str, set[str]] = {}
NOT_DATA = (".git/", "logs/", "frontend/node_modules/", "frontend/dist/", ".pytest_cache/", ".ruff_cache/")
# The outermost session owns the output. A test that starts pytest in a subprocess passes APEX_CALLMON_OUT on to it;
# found 2026-11-07, such a nested session wrote its 93 code objects over the outer run's file mid-suite.
OWNER = os.environ.setdefault("APEX_CALLMON_OWNER", str(os.getpid()))


def _free_tool_id() -> int:
    for tool in (5, 4, 3):
        if M.get_tool(tool) is None:
            return tool
    raise RuntimeError("no free sys.monitoring tool id for the call recorder")


TOOL = _free_tool_id()


def _start(code, offset):
    f = code.co_filename
    if f.startswith(REPO) and not f.startswith(VENVS):
        key = (os.path.relpath(f, REPO), code.co_qualname)
        seen.add(key)
        if MAP_OUT:
            callmap.setdefault(f"{key[0]}::{key[1]}", set()).add(current[0])
    return M.DISABLE


def _relative(path) -> str | None:
    """The repository path of an opened file or a listed folder, None when it is not one of the repository's own."""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return None                          # an open file's number
    full = os.path.abspath(os.fsdecode(path))
    if not (full + os.sep).startswith(REPO) or full.startswith(VENVS):
        return None
    rel = os.path.relpath(full, REPO)
    return None if rel.startswith(NOT_DATA) or "__pycache__" in rel else rel


def _for_an_import() -> bool:
    """Whether the import system, or pytest's rewriting of a test module, asked for the file being opened."""
    f = sys._getframe(2)
    for _ in range(4):
        if f is None:
            return False
        if f.f_code.co_filename.startswith("<frozen importlib") or f.f_code.co_filename.endswith("_pytest/assertion/rewrite.py"):
            return True
        f = f.f_back
    return False


def _audit(event, args):
    if event == "open":
        path, mode, flags = args
        if (mode and set(mode) & set("wax+")) or (mode is None and flags & (os.O_WRONLY | os.O_RDWR)):
            return
        rel = _relative(path)
        if rel and not (rel.endswith(".py") and _for_an_import()):
            reads.setdefault(rel, set()).add(reader[0])
    elif event in ("os.listdir", "os.scandir"):
        rel = _relative(args[0] if args[0] is not None else ".")
        if rel:
            lists.setdefault(rel, set()).add(reader[0])


M.use_tool_id(TOOL, "apex_callmon")
M.register_callback(TOOL, M.events.PY_START, _start)
M.set_events(TOOL, M.events.PY_START)


if MAP_OUT:
    import pytest
    sys.addaudithook(_audit)

    @pytest.hookimpl(tryfirst=True)
    def pytest_collectstart(collector):
        if isinstance(collector, pytest.Module):
            reader[0] = collector.nodeid

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_finish(session):
        reader[0] = "<collect>"

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(item):
        current[0] = reader[0] = item.nodeid
        M.restart_events()


def write_map(path: str) -> None:
    tests = sorted({t for d in (callmap, reads, lists) for v in d.values() for t in v})
    idx = {t: i for i, t in enumerate(tests)}
    Path(path).write_text(json.dumps({"tests": tests, **{name: {k: sorted(idx[t] for t in v) for k, v in sorted(d.items())}
                                                         for name, d in (("map", callmap), ("reads", reads), ("lists", lists))}}))


def pytest_sessionfinish(session, exitstatus):
    M.set_events(TOOL, 0)
    if OWNER == str(os.getpid()):
        if os.environ.get("APEX_CALLMON_OUT"):
            Path(os.environ["APEX_CALLMON_OUT"]).write_text(json.dumps(sorted(seen)))
        if MAP_OUT:
            write_map(MAP_OUT)
