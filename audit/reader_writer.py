"""Reader-writer CI gate. Part (b): readers with no writer, the frontend fields no backend source can produce. Part (a),
below (2026-12-21): a writer removed since a base ref fails while a reader of its name remains.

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
import subprocess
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
    "click": "fireEvent.click in the vitest tests (frontend/src/__tests__)",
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


# ── Part (a): a removed writer fails while a reader remains (2026-12-21) ────────────────────────────────────────────
# Design (vault scope § 12 result, 11-07): the writer names at the base and at HEAD are compared: schema columns and
# whole-identifier dict keys, read in backend/, scripts/ and audit/ (backend/ alone until the 12-21 corpus run, whose
# one hit was a write that moved to scripts/). A name written at the base and nowhere at HEAD, with a reader left in
# backend/, audit/, frontend/src or tests/ (R007: a test counts as a reader; one whose target is gone fails and goes with
# its code), fails, unless LEGACY names it with its reason. The 10-29 reader-writer ledger, made automatic. Writers with
# no reader are not failed (the reader can be Niclas at the dashboard). Both sides are read from git refs, never the
# working tree, so the founding case can be replayed on its own commits. Limit: union level, like (b): a name still
# written anywhere is not removed, even when the reader reads it off another object.
WRITER_DIRS = ("backend", "scripts", "audit")
READER_DIRS = ("backend", "audit", "frontend/src", "tests")
_WORD = re.compile(r"\b[a-z_][a-z0-9_]*\b")
_CONSTRAINT = {"primary", "unique", "foreign", "check", "constraint"}

# A removed writer name whose remaining readers are intended, each with its reason.
LEGACY: dict[str, str] = {
    "medium": "a conviction Grok answers with (the prompt in backend/gate/l4_sentiment.py), written by no code; the key that went "
              "was a colour table in scripts/batch_sentiment_test.py, removed 2026-12-25",
    "success": "GitHub's word for a run that went well, read off its answer; the key that went was a count in the morning's fetch of news, removed 2026-12-25",
    "slowest": "a function of tests/coverage/parts.py; the key that went was a column of scripts/grok_forms_2026_12.py, removed 2026-12-25",
}


def _ref_files(ref: str, dirs: tuple[str, ...], root: Path = ROOT,
               exts: tuple[str, ...] = (".py", ".js", ".jsx", ".ts", ".tsx")) -> dict[str, str]:
    names = subprocess.run(["git", "-C", str(root), "ls-tree", "-r", "-z", "--name-only", ref, "--", *dirs],
                           capture_output=True, text=True, check=True).stdout.split("\0")
    names = [n for n in names if n.endswith(exts)]
    if not names:
        return {}
    inp = "".join(f"{ref}:{n}\n" for n in names).encode()
    out = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"], input=inp, capture_output=True,
                         check=True).stdout
    files, i = {}, 0
    for n in names:
        nl = out.index(b"\n", i)
        size = int(out[i:nl].split()[2])
        files[n] = out[nl + 1:nl + 1 + size].decode("utf-8", "replace")
        i = nl + 1 + size + 1
    return files


def _schema_columns(sql: str) -> set[str]:
    cols = set()
    for m in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\w+\s*\(", sql, re.I):
        depth, start, parts = 1, m.end(), []
        for j in range(m.end(), len(sql)):
            c = sql[j]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    parts.append(sql[start:j])
                    break
            elif c == "," and depth == 1:
                parts.append(sql[start:j])
                start = j + 1
        for p in parts:
            w = p.split()
            if w and IDENT.match(w[0].lower()) and w[0].lower() not in _CONSTRAINT:
                cols.add(w[0])
    cols |= set(re.findall(r"ADD\s+COLUMN\s+([a-z_][a-z0-9_]*)", sql, re.I))
    return cols


def writers_in(src: str) -> set[str]:
    """Schema columns and whole-identifier dict keys one backend module writes."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return set()
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Dict):
            out |= {k.value for k in n.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)
                    and IDENT.match(k.value)}
        elif isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store) and isinstance(n.slice, ast.Constant) \
                and isinstance(n.slice.value, str) and IDENT.match(n.slice.value):
            out.add(n.slice.value)
        elif isinstance(n, ast.Call):
            f = n.func
            fname = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            if fname == "dict":
                out |= {k.arg for k in n.keywords if k.arg and IDENT.match(k.arg)}
            if fname == "_add_column_if_missing" and len(n.args) > 2 and isinstance(n.args[2], ast.Constant):
                out.add(n.args[2].value)
            if fname in ("put", "setdefault"):   # a key set through a helper: lock_codes.put(states, "earnings", v)
                out |= {a.value for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
                        and IDENT.match(a.value)}
        elif isinstance(n, ast.ClassDef):
            out |= {s.target.id for s in n.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)
                    and IDENT.match(s.target.id)}
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and ("CREATE" in n.value or "ADD" in n.value):
            out |= _schema_columns(n.value)
    return out


_SQL = re.compile(r"\b(SELECT|UPDATE|INSERT|DELETE|WHERE|FROM)\b")


def reads_in(path: str, src: str) -> set[str]:
    """Names a module reads. Python: attribute loads, strings that are one whole identifier (row["x"], .get("x")) and
    the words of SQL strings; prose (docstrings, messages, comments) is not a read. JS: member reads (a.x, a?.x,
    a["x"]) and destructured names ({ x, y } = ...), JS built-ins left out (Math.floor). Found by the 12-21 corpus run."""
    if path.endswith(".py"):
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return set()
        # Not reads: a value compared (== "executed"), an absence asserted ("x" not in row), an f-string fragment.
        skip = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Compare) and all(isinstance(o, (ast.Eq, ast.NotEq, ast.NotIn)) for o in n.ops):
                skip |= {id(c) for c in [n.left, *n.comparators] if isinstance(c, ast.Constant)}
            elif isinstance(n, ast.JoinedStr):
                skip |= {id(v) for v in n.values if isinstance(v, ast.Constant)}
        out = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
                out.add(n.attr)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip:
                if IDENT.match(n.value):
                    out.add(n.value)
                elif _SQL.search(n.value):
                    out |= set(_WORD.findall(n.value))
        return out
    src = re.sub(r"//[^\n]*|/\*.*?\*/", " ", src, flags=re.S)
    src = re.sub(r"^\s*import\b[^\n]*", " ", src, flags=re.M)
    out = frontend_reads(src)
    for body in re.findall(r"\{([^{}]*)\}\s*=(?!=)", src):
        out |= set(re.findall(r"(?:^|,)\s*([a-z_][a-z0-9_]*)\s*(?=[,:=]|$)", body))
    return out - JS


def _json_keys(obj) -> set[str]:
    if isinstance(obj, dict):
        return {k for k in obj if isinstance(k, str) and IDENT.match(k)}.union(*(_json_keys(v) for v in obj.values()))
    if isinstance(obj, list):
        return set().union(*(_json_keys(v) for v in obj))
    return set()


def writers_at(ref: str, root: Path = ROOT) -> set[str]:
    """Writer names at a ref: the Python writers of WRITER_DIRS, and the keys of the tracked top-level data/*.json
    files (the config books, whose keys moved out of Python dicts at M12, b3406dad)."""
    import json
    out = set().union(*(writers_in(s) for p, s in _ref_files(ref, WRITER_DIRS, root).items() if p.endswith(".py")))
    for p, s in _ref_files(ref, ("data",), root, (".json",)).items():
        if p.count("/") == 1:
            try:
                out |= _json_keys(json.loads(s))
            except ValueError:
                pass
    return out


def removed_writers(base: str, head: str = "HEAD", root: Path = ROOT) -> dict[str, list[str]]:
    """{removed writer name: [files at head still reading it]}, LEGACY names left out."""
    gone = writers_at(base, root) - writers_at(head, root) - set(LEGACY)
    if not gone:
        return {}
    out: dict[str, list[str]] = {}
    for p, s in sorted(_ref_files(head, READER_DIRS, root).items()):
        for name in gone & reads_in(p, s):
            out.setdefault(name, []).append(p)
    return out


def _gate(argv: list[str], root: Path = ROOT) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m audit.reader_writer")
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", default="HEAD")
    a = ap.parse_args(argv)
    hits = removed_writers(a.base, a.head, root)
    for name, files in sorted(hits.items()):
        print(f"FAIL reader-writer: '{name}' is no longer written (backend/, scripts/, audit/, data/*.json) since {a.base[:9]}, read in: "
              + ", ".join(files))
    if hits:
        print("Port or remove each reader in the same change, or name the name in audit/reader_writer.LEGACY "
              "with its reason.")
        return 1
    print(f"reader-writer: no removed writer with a remaining reader ({a.base[:9]}..{a.head})")
    return 0



# ── Writers with no reader (2026-12-21) ──────────────────────────────────────────────────────────────────────────────
# Niclas 2026-12-21: "skrivare utan läsare bör listas. Det kan vara jag ibland men knappast för alla" (ruled (a): a CI
# test, not a nightly CHECK). Inventory B (11-07) moved here from scripts/reader_writer_inventory.py, which imports it:
# B1 schema columns no code reads, B2 tracked top-level data/ files no module names. tests/test_writers_have_readers.py
# keeps both sets equal to READ_ELSEWHERE, where each name says who reads it outside the code. Limits: dict keys in API
# responses are not covered (not measured; its own Inkommet line), nor untracked runtime files under data/ (their
# writer is code, which (a) above follows).
B_READ_DIRS = ("backend", "audit", "scripts", "frontend/src")
# The inventory's own files name its controls and READ_ELSEWHERE's entries; neither is a reader.
B_SELF = ("audit/reader_writer.py", "scripts/reader_writer_inventory.py")

# A writer whose reader is outside the code, each with that reader: "table.column" or "data/<file>".
READ_ELSEWHERE: dict[str, str] = {
    "data/entry_fill_backfill_2026-09-23.json": "a pulled record: vault raw/notes/2026-09/2026-09-23-... and idea "
                                                "2026-09-24-entry-fill-reconciliation-and-backfill (11-07 inventory)",
    "data/objective_walkforward_2026-09-15_6c8c16d.json": "a pulled record: vault raw/notes/2026-09/2026-09-15-apex-"
                                                          "optimizer-cap-walk-forward-preregistration.md (11-07)",
}


def _write_spans(text: str) -> list[str]:
    """Column-bearing text of write contexts in a Python file: CREATE/ALTER/INSERT constants, UPDATE SET lists,
    _add_column_if_missing(...) calls."""
    spans = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return spans
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            s = n.value.strip()
            head = s[:12].upper()
            if head.startswith(("CREATE", "ALTER", "INSERT")):
                spans.append(s)
            elif head.startswith("UPDATE"):
                m = re.search(r"\bSET\b(.*?)(\bWHERE\b|$)", s, re.S | re.I)
                if m:
                    spans.append(m.group(1))
        elif isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "_add_column_if_missing":
            spans.append(ast.get_source_segment(text, n) or "")
    return spans


def inventory_b1(cols: dict[str, set[str]], root: Path = ROOT) -> dict[str, list[str]]:
    """{table: [columns whose name occurs nowhere outside a write context]}."""
    from collections import defaultdict
    total, written = defaultdict(int), defaultdict(int)
    allcols = set().union(*cols.values())
    pat = re.compile(r"\b(" + "|".join(sorted(map(re.escape, allcols), key=len, reverse=True)) + r")\b")
    for d in B_READ_DIRS:
        for p in (root / d).rglob("*"):
            if p.suffix not in (".py", ".js", ".jsx") or "node_modules" in p.parts \
                    or p.relative_to(root).as_posix() in B_SELF:
                continue
            text = p.read_text(errors="replace")
            for m in pat.finditer(text):
                total[m.group(1)] += 1
            if p.suffix == ".py":
                for span in _write_spans(text):
                    for m in pat.finditer(span):
                        written[m.group(1)] += 1
    out = {}
    for t, cs in sorted(cols.items()):
        if t.startswith("sqlite_"):
            continue
        cand = sorted(c for c in cs if total[c] - written[c] <= 0)
        if cand:
            out[t] = cand
    return out


def inventory_b2(root: Path = ROOT) -> dict[str, list[str]]:
    """{tracked top-level data/ file: [modules naming it]}."""
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "data"], capture_output=True, text=True,
                             check=True).stdout.split("\0")
    names = sorted(Path(t).name for t in tracked if t.count("/") == 1)
    refs: dict[str, list[str]] = {n: [] for n in names}
    for d in B_READ_DIRS + ("tests",):
        for p in (root / d).rglob("*"):
            if p.suffix not in (".py", ".js", ".jsx", ".ps1", ".bat", ".sh") or "node_modules" in p.parts \
                    or p.relative_to(root).as_posix() in B_SELF:
                continue
            text = p.read_text(errors="replace")
            for n in names:
                if n in text:
                    refs[n].append(str(p.relative_to(root)))
    return refs


def writers_with_no_reader(cols: dict[str, set[str]], root: Path = ROOT) -> set[str]:
    out = {f"{t}.{c}" for t, cs in inventory_b1(cols, root).items() for c in cs}
    return out | {f"data/{n}" for n, r in inventory_b2(root).items() if not r}


if __name__ == "__main__":
    import sys
    sys.exit(_gate(sys.argv[1:]))
