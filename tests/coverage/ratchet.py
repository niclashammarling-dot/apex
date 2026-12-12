"""
Function ratchet and change gate (2026-11-07; vault raw/notes/2026-11/2026-11-02-apex-saturday-scopes-11-07.md § 3,
the every-object-tested rule, Niclas 2026-10-14: no rule, function or object exists untested).

Found 2026-11-05: two live stop-ratchet inputs (db.update_live_trade_peak_price, live_trades_tracker._current_price)
lost their test between 10-14 and 11-05 and nothing noticed. This makes the next one fail CI the day it happens.

Inputs: the functions defined in backend/, audit/ and scripts/ (AST, keyed file::qualname as co_qualname spells it),
the set the suite started (tests/coverage/callmon.py, APEX_CALLMON_OUT), the baseline of known-unexercised functions
(tests/coverage/unexercised.txt) and the tier patterns (tests/coverage/money_path.txt; unmatched is `money`, so a
new module fails closed).

check fails when
  - a `money` function is unexercised and not in the baseline (a new untested function, or a regression);
  - a `money` baseline function is exercised now, or no longer exists (the file only shrinks: drop the line);
  - change gate: a `money` baseline function's body differs from the base revision (AST, docstring and line
    numbers ignored) while it is still unexercised (an edit with no test).
`other` is reported, never failed.

Changed-only mode (2026-12-12, R180 d: the tests that reach the changed functions before each push; prep vault
raw/notes/2026-12/2026-12-08-apex-r180-ci-local-prep.md item 4): `check --changed --base REV` reads a partial recording.
`new_money` and `edited_untested` are judged only for functions whose body differs from REV (or that REV lacks);
`now_exercised` and `gone` stay judged over the whole baseline, since a partial recording is a subset of the full one, so
a baseline function it reaches is truly exercised now (the CI 453/455/456 class is still caught before the push). An
empty recording is accepted in this mode: 19 of 40 measured pushes changed no function. Measured at the prep: 581
false new_money FAILs from the whole ratchet on a selective run, 0 from this reading.

CLI:  python -m tests.coverage.ratchet baseline --seen SEEN.json        (writes unexercised.txt)
      python -m tests.coverage.ratchet check --seen SEEN.json [--base REV] [--changed]
"""
from __future__ import annotations

import argparse
import os
import ast
import fnmatch
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BASELINE = HERE / "unexercised.txt"
TIERS = HERE / "money_path.txt"
SCOPE = ("backend/", "audit/", "scripts/")
Key = tuple[str, str]


def functions_in(source: str) -> dict[str, ast.AST]:
    """qualname → def node, spelled as co_qualname (Class.method, outer.<locals>.inner)."""
    out: dict[str, ast.AST] = {}

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                walk(child, prefix + [child.name])
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = ".".join(prefix + [child.name])
                out[q] = child
                walk(child, prefix + [child.name, "<locals>"])
            else:
                walk(child, prefix)

    walk(ast.parse(source), [])
    return out


def defined(root: Path = ROOT) -> dict[Key, ast.AST]:
    files = subprocess.run(["git", "-C", str(root), "ls-files", "*.py"], capture_output=True, text=True).stdout.split()
    out = {}
    for f in files:
        if f.startswith(SCOPE):
            for q, node in functions_in((root / f).read_text()).items():
                out[(f, q)] = node
    return out


def load_tiers(path: Path = TIERS) -> list[tuple[str, str]]:
    rules = []
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            tier, pattern = line.split(None, 1)
            assert tier in ("money", "other"), line
            rules.append((tier, pattern.strip()))
    return rules


def tier_of(key: Key, rules: list[tuple[str, str]]) -> str:
    for tier, pattern in rules:
        if fnmatch.fnmatch(key[0], pattern):
            return tier
    return "money"   # fail closed: a module no pattern names is on the money path


def load_baseline(path: Path = BASELINE) -> dict[Key, str]:
    out = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, tier = line.split("\t")
            f, q = name.split("::", 1)
            out[(f, q)] = tier
    return out


def body_hash(node: ast.AST) -> str:
    node = ast.parse(ast.unparse(node)).body[0]          # a copy, positions dropped
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        node.body = body[1:] or [ast.Pass()]              # a docstring edit is not a code change
    return hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()


def source_at(rev: str, path: str, root: Path = ROOT) -> str | None:
    r = subprocess.run(["git", "-C", str(root), "show", f"{rev}:{path}"], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def evaluate(funcs: dict[Key, ast.AST], seen: set[Key], baseline: dict[Key, str], rules,
             base_source=None) -> dict[str, list]:
    """The check's verdicts. base_source(path) returns the file at the base revision (None: no change gate)."""
    unexercised = {k for k in funcs if k not in seen}
    res = {"new_money": [], "new_other": [], "now_exercised": [], "gone": [], "edited_untested": []}
    for k in sorted(unexercised - set(baseline)):
        res["new_money" if tier_of(k, rules) == "money" else "new_other"].append(k)
    for k, tier in sorted(baseline.items()):
        if tier != "money":
            continue
        if k not in funcs:
            res["gone"].append(k)
        elif k not in unexercised:
            res["now_exercised"].append(k)
    if base_source is not None:
        cache: dict[str, dict | None] = {}
        for k, tier in sorted(baseline.items()):
            if tier != "money" or k not in funcs or k not in unexercised:
                continue
            if k[0] not in cache:
                src = base_source(k[0])
                cache[k[0]] = functions_in(src) if src is not None else None
            old = (cache[k[0]] or {}).get(k[1])
            if old is not None and body_hash(old) != body_hash(funcs[k]):
                res["edited_untested"].append(k)
    return res


def changed_functions(base: str, funcs: dict[Key, ast.AST], root: Path = ROOT) -> set[Key]:
    """Functions in scope whose body differs from `base`, or that `base` lacks (the working tree against base)."""
    files = subprocess.run(["git", "-C", str(root), "diff", "--name-only", base, "--", "*.py"],
                           capture_output=True, text=True, check=True).stdout.split()
    out: set[Key] = set()
    for f in files:
        if not f.startswith(SCOPE):
            continue
        src = source_at(base, f, root)
        old = functions_in(src) if src else {}
        for (ff, q), node in funcs.items():
            if ff == f and (q not in old or body_hash(old[q]) != body_hash(node)):
                out.add((ff, q))
    return out


def changed_only(res: dict[str, list], changed: set[Key]) -> dict[str, list]:
    return {"new_money": [k for k in res["new_money"] if k in changed], "new_other": [k for k in res["new_other"] if k in changed],
            "now_exercised": res["now_exercised"], "gone": res["gone"],
            "edited_untested": [k for k in res["edited_untested"] if k in changed]}


def failing(res: dict[str, list]) -> bool:
    return bool(res["new_money"] or res["now_exercised"] or res["gone"] or res["edited_untested"])


def _fmt(k: Key) -> str:
    return f"{k[0]}::{k[1]}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("baseline", "check"))
    ap.add_argument("--seen", required=True)
    ap.add_argument("--base")
    ap.add_argument("--changed", action="store_true")
    a = ap.parse_args(argv)
    if a.changed and (a.cmd != "check" or not a.base):
        print("RATCHET: --changed needs check and --base")
        return 2
    seen = {tuple(x) for x in json.loads(Path(a.seen).read_text())} if Path(a.seen).exists() or not a.changed else set()
    funcs, rules = defined(), load_tiers()
    if not seen and not a.changed:
        print("RATCHET: the recorder saw nothing — the suite did not run under tests/coverage/callmon.py")
        return 2
    if a.cmd == "baseline":
        rows = sorted((k, tier_of(k, rules)) for k in funcs if k not in seen)
        BASELINE.write_text("# Known-unexercised functions (tests/coverage/ratchet.py). Only shrinks: test one, drop its line.\n"
                            + "".join(f"{_fmt(k)}\t{t}\n" for k, t in rows))
        n_money = sum(1 for _, t in rows if t == "money")
        print(f"baseline: {len(rows)} unexercised of {len(funcs)} ({n_money} money)")
        return 0
    res = evaluate(funcs, seen, load_baseline(), rules,
                   (lambda p: source_at(a.base, p)) if a.base else None)
    if a.changed:
        ch = changed_functions(a.base, funcs)
        res = changed_only(res, ch)
        print(f"RATCHET (changed-only, base {a.base[:10]}): {len(ch)} changed functions judged")
    for line in report(res, a.base, annotate=os.environ.get("GITHUB_ACTIONS") == "true"):
        print(line)
    print(f"RATCHET: {len(funcs)} functions, {len(funcs) - len([k for k in funcs if k not in seen])} exercised; "
          + ", ".join(f"{k} {len(v)}" for k, v in res.items()))
    return 1 if failing(res) else 0


def report(res: dict[str, list], base: str | None, annotate: bool = False) -> list[str]:
    """The check's finding lines. annotate (2026-11-14, set under GitHub Actions): each FAIL line is also
    written as an ::error:: workflow command, so the run's check-run annotations carry it. Annotations are
    readable without a token and the job log is not: CI 326's cause could not be read from the session."""
    labels = {"new_money": "FAIL new or regressed untested money-path function",
              "now_exercised": "FAIL exercised now: drop it from tests/coverage/unexercised.txt",
              "gone": "FAIL no longer defined: drop it from tests/coverage/unexercised.txt",
              "edited_untested": f"FAIL edited since {base} with no test (change gate)",
              "new_other": "REPORT untested, tier other"}
    out = []
    for kind, label in labels.items():
        for k in res[kind]:
            out.append(f"{label}: {_fmt(k)}")
            if annotate and label.startswith("FAIL"):
                out.append(f"::error title=function ratchet::{label}: {_fmt(k)}")
    return out


if __name__ == "__main__":
    sys.exit(main())
