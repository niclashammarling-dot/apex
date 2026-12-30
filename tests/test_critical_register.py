"""What may be CRITICAL (2026-12-30, Niclas: "Vilka larm får aldrig stå mer än ett dygn innan det är katastrof? Dessa är criticals").

audit/_audit_core.MAY_BE_CRITICAL holds each check that may say it, with what a day more can cost. Until then the level was set where each check
was written, and 61 checks could say it: of 18 that did from 2026-09-12 to 12-30 one was a danger. The checks are read here as code, so that a new
one that says CRITICAL has to say in the register what it is that must not wait."""
import ast
import re
from pathlib import Path

from audit._audit_core import MAY_BE_CRITICAL

ROOT = Path(__file__).resolve().parent.parent
FILES = [*sorted((ROOT / "audit").glob("checks_*.py")), ROOT / "audit/mechanical_checks.py", ROOT / "audit/publish_state.py"]
NAMED = {"merge_state": 73, "stamp_alert_channel": 116}      # a check whose function does not carry its number
WHERE_FROM = {92: "backend/protection_health.py"}            # a level that comes from elsewhere


def says_critical(source: str) -> dict[str, set[int]]:
    """{function: lines} of each function that gives CRITICAL as a level. One that only compares with it reads the level and gives none."""
    tree = ast.parse(source)
    read = {id(c) for n in ast.walk(tree) if isinstance(n, ast.Compare) for c in ast.walk(n)}
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    out: dict[str, set[int]] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and n.value == "CRITICAL" and id(n) not in read:
            around = [f for f in functions if f.lineno <= n.lineno <= f.end_lineno]
            name = max(around, key=lambda f: f.lineno).name if around else "the module"
            out.setdefault(name, set()).add(n.lineno)
    return out


def number(function: str) -> int | None:
    m = re.match(r"_?c(?:heck)?(\d+)(?:_|$)", function)
    return int(m.group(1)) if m else NAMED.get(function)


def test_no_check_says_critical_that_the_register_does_not_hold():
    found: dict[int | None, list[str]] = {}
    for path in FILES:
        for function, lines in says_critical(path.read_text(encoding="utf-8")).items():
            found.setdefault(number(function), []).append(f"{path.name}:{function}:{min(lines)}")
    stray = {n: at for n, at in found.items() if n not in MAY_BE_CRITICAL}
    assert not stray, (f"{stray}: CRITICAL is what one more trading day can turn into money no brake stops, an order the book does not know, a purchase "
                       f"no rule let through, or a silent alarm. Say which in audit/_audit_core.MAY_BE_CRITICAL, or make it a WARNING")
    assert set(MAY_BE_CRITICAL) == set(found), "a check in the register that no longer can say CRITICAL: take its row out"


def test_each_says_what_a_day_more_can_cost():
    assert all(len(why) > 30 and not why.endswith(".") for why in MAY_BE_CRITICAL.values())
    assert says_critical((ROOT / WHERE_FROM[92]).read_text(encoding="utf-8")).keys() == {"evaluate"}


def test_the_reading_sees_a_level_given_and_not_one_compared():
    source = ('def check900():\n    flag(900, "x", "CRITICAL" if bad else "WARNING", "w", "t")\n'
              'def _c901_rows():\n    return "CRITICAL", []\n'
              'def reader(f):\n    return f[2] == "CRITICAL" or f[2] in ("WARNING", "CRITICAL")\n'
              'LEVEL = "CRITICAL"\n')
    assert says_critical(source) == {"check900": {2}, "_c901_rows": {4}, "the module": {7}}
    assert [number(n) for n in ("check900", "_c901_rows", "_check89_broker_unknown", "merge_state", "the module")] == [900, 901, 89, 73, None]


def test_the_page_of_checks_says_what_the_two_levels_are():
    head = (ROOT / "audit/CHECKS.md").read_text(encoding="utf-8").split("<!-- REGISTRY", 1)[0]
    assert "MAY_BE_CRITICAL" in head and "one more trading day" in head
