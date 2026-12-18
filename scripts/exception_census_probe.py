"""Handled-exception census probe (INDEX "APEX handled-exception census", 2026-12-18; planned 12-07).

A pytest plugin: sys.monitoring EXCEPTION_HANDLED counts every handled exception by (file, line, type) during a run.
EXCEPTION_HANDLED is not a local event (it cannot be DISABLEd per site), so it fires for library code too; the probe
reports the total callback count beside the backend/ share, to price running it permanently in the serving backend.

Usage: APEX_EXC_OUT=OUT.json venv/bin/python -m pytest -p scripts.exception_census_probe [pytest args]
Writes OUT.json: {"total": n, "by_site": {"file:line:Type": n}, "backend_total": n, "seconds": s}.
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

REPO = str(Path(__file__).resolve().parents[1]) + os.sep
M = sys.monitoring
counts: Counter = Counter()
TOOL = next(t for t in (4, 3, 2) if M.get_tool(t) is None)
_t0 = time.time()


def _handled(code, offset, exc):
    counts[(code.co_filename, code.co_firstlineno, code.co_qualname, type(exc).__name__)] += 1


def pytest_configure(config):
    M.use_tool_id(TOOL, "apex_exc_census")
    M.register_callback(TOOL, M.events.EXCEPTION_HANDLED, _handled)
    M.set_events(TOOL, M.events.EXCEPTION_HANDLED)


def summarise(c: Counter, repo: str = REPO) -> dict:
    by_site, backend = Counter(), 0
    for (f, line, qual, typ), n in c.items():
        rel = f[len(repo):] if f.startswith(repo) else f
        if rel.startswith("backend/") or rel.startswith("audit/"):
            backend += n
            by_site[f"{rel}:{qual}:{typ}"] += n
    return {"total": sum(c.values()), "backend_total": backend,
            "by_site": dict(by_site.most_common()),
            "top_library": [[f"{f.rsplit('/site-packages/', 1)[-1]}:{q}:{t}", n] for (f, _l, q, t), n in c.most_common(15)
                            if not f.startswith(repo)]}


def pytest_unconfigure(config):
    M.set_events(TOOL, 0)
    M.free_tool_id(TOOL)
    out = os.environ.get("APEX_EXC_OUT")
    if out:
        s = summarise(counts)
        s["seconds"] = round(time.time() - _t0, 1)
        Path(out).write_text(json.dumps(s, indent=1))
