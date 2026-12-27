"""
Handled-exception census (INDEX "APEX handled-exception census", built 2026-12-18; design riktning 2026-12-07).

Fail-loud assumes the thrower knows it failed. The week of 12-07 found catches that turned a correct raise into a
default (sqlite3, json, get_sectors). This counts every exception handled inside backend/ in the serving process,
per site (file, function, exception type) and New York day, into `exception_census`. CHECK 108 compares the counts
with audit/exception_register.json, which states each site's treatment: an unregistered site that fired is a
WARNING, a site registered as a fault that fired is CRITICAL.

Cost (probe 2026-12-18, scripts/exception_census_probe.py, measured):
- EXCEPTION_HANDLED is not a local event, so it fires for library code too: 19,875 callbacks in an identity replay of
  the gate path, 51 of them in backend/.
- Wall time 2.80 s with the census against 2.72-2.89 s without (within noise). Estimated: the replay stubs every
  network read.
- In the test suite, pathlib's own handled AttributeErrors make it +26 %, which is why tests do not run it.

Started only by the serving process (APEX_SERVE=1 with the scheduler lock); flushed every 10 minutes and at shutdown.
"""
from __future__ import annotations

import os
import sys
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from loguru import logger

REPO = str(Path(__file__).resolve().parents[1]) + os.sep
BACKEND = REPO + "backend" + os.sep
NY = ZoneInfo("America/New_York")
_TOOL_NAME = "apex_exception_census"

_counts: Counter = Counter()
_lock = threading.Lock()
_tool: int | None = None


def _ny_day(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(NY).date().isoformat()


def gone(site: str, qualname: str, root: Path | str = REPO) -> str | None:
    """What is gone of a counted site's code, None when its function stands. CHECK 108 and its card ask the same: a count from code that has been
    moved or taken out since leaves nothing to read, so it is no unregistered catch (2026-12-26; one function since 2026-12-27)."""
    import ast
    try:
        tree = ast.parse((Path(root) / site).read_text())
    except (OSError, SyntaxError):
        return "its file is gone or unreadable"
    names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return None if qualname.split(".")[-1] in names else f"function {qualname} is gone from {site}"


def _handled(code, offset, exc) -> None:
    f = code.co_filename
    if not f.startswith(BACKEND) or os.sep + "backtest" + os.sep in f:
        return
    key = (f[len(REPO):], code.co_qualname, type(exc).__name__)
    with _lock:
        _counts[key] += 1


def start() -> bool:
    """Register the callback. False (and a warning) when no sys.monitoring tool id is free."""
    global _tool
    if _tool is not None:
        return True
    M = sys.monitoring
    free = next((t for t in (4, 3, 2) if M.get_tool(t) is None), None)
    if free is None:
        logger.warning("exception census not started: no free sys.monitoring tool id (CHECK 108 reads no rows)")
        return False
    M.use_tool_id(free, _TOOL_NAME)
    M.register_callback(free, M.events.EXCEPTION_HANDLED, _handled)
    M.set_events(free, M.events.EXCEPTION_HANDLED)
    _tool = free
    logger.info(f"exception census started (sys.monitoring tool {free})")
    return True


def stop() -> None:
    global _tool
    if _tool is None:
        return
    M = sys.monitoring
    M.set_events(_tool, 0)
    M.register_callback(_tool, M.events.EXCEPTION_HANDLED, None)
    M.free_tool_id(_tool)
    _tool = None


def take() -> Counter:
    """The counts since the last take, cleared."""
    with _lock:
        out = Counter(_counts)
        _counts.clear()
    return out


def flush(now: datetime | None = None) -> int:
    """Add the counts since the last flush to today's rows. Returns the number of sites written. A failed write puts
    the counts back, so they are not lost, and says so."""
    taken = take()
    if not taken:
        return 0
    from backend.db import add_exception_counts
    day = _ny_day(now)
    try:
        add_exception_counts(day, [(site, qual, typ, n) for (site, qual, typ), n in taken.items()])
    except Exception as e:
        with _lock:
            _counts.update(taken)
        logger.warning(f"exception census flush failed, {len(taken)} site(s) kept for the next flush: {e!r}")
        return 0
    return len(taken)
