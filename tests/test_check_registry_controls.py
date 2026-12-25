"""Every audit CHECK names a control: a pytest node that makes it FIRE (2026-09-30).

"Tested" is an event, not a build-time property. A control written only to fail
against the parent proves the check worked the day it was built; living as a test,
CI re-runs it on every push, so a check that stops being able to fire is caught at
the next push. That is the "armed" state. It is not "evaluates the real population"
(the 09-16 fixture-vs-corpus lesson) — that is a separate column, not built yet.

Ratchet: the number of registry rows WITHOUT a control is pinned below. More → a new
check arrived without its control. Fewer → lower the baseline, so every improvement
locks in and the backlog cannot drift back up. The backlog is a list, not a blocker.
"""
import ast
from pathlib import Path

from audit.mechanical_checks import registry_cells
from audit._audit_core import registry_sections

REPO = Path(__file__).resolve().parent.parent
UNCONTROLLED_BASELINE = 0


def _rows():
    return registry_sections((REPO / "audit/CHECKS.md").read_text())["active"]


def _node_exists(node: str) -> bool:
    path, *names = node.split("::")
    f = REPO / path
    if not f.is_file() or not names:
        return False
    scope = ast.parse(f.read_text()).body
    for name in names:
        match = next((n for n in scope if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == name), None)
        if match is None:
            return False
        scope = getattr(match, "body", [])
    return names[-1].startswith("test")


def test_every_registry_row_has_the_control_column():
    bad = [r[1] for r in _rows() if len(r) != 10]
    assert not bad, f"registry rows without exactly 8 columns (a pipe in prose must be escaped as \\|): {bad}"


def test_named_controls_are_real_test_nodes():
    broken = [(r[1], r[8]) for r in _rows() if r[8] and not _node_exists(r[8])]
    assert not broken, f"control names a test that does not exist: {broken}"


def test_uncontrolled_count_is_pinned_both_ways():
    missing = [int(r[1]) for r in _rows() if not r[8]]
    n = len(missing)
    assert n <= UNCONTROLLED_BASELINE, (
        f"{n} checks without a control, baseline {UNCONTROLLED_BASELINE}: a new check needs a "
        f"test that makes it fire, named in its CHECKS.md control cell. Uncontrolled: {missing}")
    assert n >= UNCONTROLLED_BASELINE, (
        f"{n} checks without a control — lower UNCONTROLLED_BASELINE to {n} "
        f"in tests/test_check_registry_controls.py so the improvement locks in")


def _retired_in_active(rows) -> list[str]:
    """Active-table rows with a cell starting "Retired": a retirement written in prose but not moved."""
    return [r[1] for r in rows if any(c.strip().startswith("Retired") for c in r[2:])]


def test_no_retired_row_stays_in_the_active_table():
    """2026-11-23: CHECK 7 read "Retired 2026-11-21 into M9" in the active table, so the question map counted it
    open ("not run") for two days. A retired check moves to § Retired Checks; the readers read the structure."""
    assert not _retired_in_active(_rows()), _retired_in_active(_rows())
    founding = registry_cells("| 7 | Demo/live gate runner parity | 2026-03-25 | Retired 2026-11-21 into M9 | f "
                              "| 2026-11-21 | | t |")
    assert _retired_in_active([founding]) == ["7"]


def test_no_two_checks_share_a_number_and_each_has_its_row():
    """Two functions were CHECK 49 until 2026-12-25; the one without a row had stood unread and untested since 2026-06-03."""
    import re
    root = Path(__file__).resolve().parent.parent
    found: dict[int, list[str]] = {}
    for p in sorted((root / "audit").glob("*.py")):
        for n in re.findall(r"^def check(\d+)\(", p.read_text(encoding="utf-8"), re.M):
            found.setdefault(int(n), []).append(p.name)
    assert len(found) > 90 and {n: f for n, f in found.items() if len(f) > 1} == {}
    rows = {int(n) for n in re.findall(r"^\| (\d+) \|", (root / "audit/CHECKS.md").read_text(encoding="utf-8").split("## Retired Checks")[0], re.M)}
    assert set(found) - rows == set() and rows - set(found) == {116, 117}           # the publisher's own (stamp_alert_channel, stamp_clock)
