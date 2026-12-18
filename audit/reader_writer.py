"""Readers with no writer: the frontend fields no backend source can produce (reader-writer CI gate, part (b)).

Moved 2026-12-18 from scripts/reader_writer_inventory.py (inventory A, 2026-11-07), which imports it from here, so the
inventory and the CI test (tests/test_frontend_fields_have_source.py) read one definition. Vault scope:
raw/notes/2026-11/2026-11-02-apex-saturday-scopes-11-07.md § 12 (Niclas 2026-11-05: "alla writers behöver en reader").

A union-level test: a name some endpoint returns is not an orphan here even when the card reads it off another
endpoint; per-endpoint tests stay beside it for SELECT * cards (tests/test_trade_log_fields.py) and named dicts
(tests/test_regime_trace_fields.py). Reach (11-07): both blanks of 05-09 (etf_consecutive_days) and 05-12
(timestamp_exit) would have failed at birth.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY_DIRS = ("backend", "audit")
IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")

# JS built-ins and DOM/React members read off non-API objects.
JS = set("""length map filter reduce forEach find findIndex some every includes indexOf slice splice push pop shift
unshift concat join sort reverse keys values entries toFixed toString toLocaleString toLowerCase toUpperCase trim split
replace replaceAll match startsWith endsWith padStart padEnd substring charAt current target value checked preventDefault
stopPropagation then catch finally json ok status statusText headers body log warn error info debug max min abs round floor
ceil sqrt pow log10 random now parse stringify isArray from assign freeze getTime getDate getMonth getFullYear getHours
getMinutes getSeconds getDay toISOString toLocaleDateString toLocaleTimeString setTimeout clearTimeout setInterval
clearInterval addEventListener removeEventListener clientX clientY innerWidth innerHeight style width height left top right
bottom getBoundingClientRect scrollTo focus blur key href location pathname search hash env mode prototype call apply bind
size has get set add delete clear flat flatMap fill at lastIndexOf name message stack code type data default props children
""".split())

# Read names that are not API fields, each with its reason (the bundle's EXCEPTIONS idiom).
NOT_API = {
    "changed": "CSS selector td.changed in App.jsx's style string", "saved": "CSS selector .settings-save-btn.saved",
    "critical": "CSS selector .audit-badge.critical in NightLog.jsx", "cos": "Math.cos", "sin": "Math.sin",
    "msg": "FastAPI's 422 validation detail (e.msg), produced by the framework",
    "md": "the file name audit/QUESTIONS.md in OverviewPyramid.jsx's text",
    "warning": "CSS selector .audit-badge.warning in NightLog.jsx (12-18)",
    "reject": "Promise.reject in fetch chains (12-18: the gate's first run; seven cards)",
    "resolve": "Promise.resolve in the vitest fetch stub (frontend/src/__tests__)",
    "fn": "vi.fn in the vitest tests (frontend/src/__tests__)",
}


def frontend_reads(src: str) -> set[str]:
    src = re.sub(r"//[^\n]*|/\*.*?\*/", " ", src, flags=re.S)
    src = re.sub(r"^\s*import\b[^\n]*", " ", src, flags=re.M)                  # module paths (./x.jsx)
    reads = {m.group(1) for m in re.finditer(r"(?<![\w$.])(?:[A-Za-z_$][\w$]*(?:\?\.|\.))+?([a-z][a-z0-9_]*)\b", src)}
    reads |= set(re.findall(r"\[\s*[\"']([a-z][a-z0-9_]*)[\"']\s*\]", src))
    return reads


def frontend_defined(src: str) -> set[str]:
    keys = set(re.findall(r"[{,]\s*([a-z][a-z0-9_]*)\s*:", src))           # object-literal keys
    keys |= set(re.findall(r"\.([a-z][a-z0-9_]*)\s*=(?!=)", src))         # assignments
    keys |= set(re.findall(r"[{,]\s*([a-z][a-z0-9_]*)\s*(?=[,}])", src))   # shorthand keys / destructuring
    return keys


def backend_universe(cols: dict[str, set[str]], root: Path = ROOT) -> set[str]:
    names = set().union(*cols.values())
    for d in PY_DIRS:
        for p in (root / d).rglob("*.py"):
            try:
                tree = ast.parse(p.read_text())
            except SyntaxError:
                continue
            docs = {id(b.body[0].value) for b in ast.walk(tree)
                    if isinstance(b, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and b.body
                    and isinstance(b.body[0], ast.Expr) and isinstance(b.body[0].value, ast.Constant)}
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                    if IDENT.match(n.value):
                        names.add(n.value)
                    names |= set(re.findall(r"\bAS\s+([a-z_][a-z0-9_]*)", n.value, re.I))
                elif isinstance(n, ast.keyword) and n.arg:
                    names.add(n.arg)
                elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                    names.add(n.target.id)
    return names


def inventory_a(universe: set[str], root: Path = ROOT) -> dict[str, list[str]]:
    files = sorted((root / "frontend/src").rglob("*.js*"))
    srcs = {str(p.relative_to(root)): p.read_text() for p in files}
    defined = set().union(*(frontend_defined(s) for s in srcs.values()))
    out = {}
    for f, s in srcs.items():
        orphans = sorted(frontend_reads(s) - JS - set(NOT_API) - defined - universe)
        if orphans:
            out[f] = orphans
    return out
