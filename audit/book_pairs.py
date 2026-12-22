"""Book-pair check (vault INDEX "APEX book-pair check: a change in one book checks the other two"; Niclas 2026-12-18:
"varje gång en funktion testas eller modifieras i ena boken så bör motsvarande funktion kontrolleras i de andra
böckerna för att säkerställa att det är korrekt data för just den boken. Inget får förväxlas mellan de 3").

audit/book_pairs.json maps each book-dependent function to its counterparts. Between --base and HEAD, a member whose
body changed (ast.dump of its def at base and at HEAD; a def new since base counts as changed) needs every counterpart
in its group changed in the same range, or a commit in the range carrying the trailer
`Book-pair: <counterpart path::function>: <what was checked>`. A comment or formatting edit is not a change (ast.dump).
Every member must exist at HEAD: a rename or removal fails until the map follows it.

Run by scripts/ci_local.sh (beside the reader-writer gate) and by CI after the ratchet. Founding cases: LockChain showed
demo's funnel in live mode (2026-07-07); twelve dashboard ternaries sent REAL to demo's data (until 2026-12-18).

Usage: python -m audit.book_pairs --base REF
  Prints `FAIL book-pair: …` per missing counterpart or member, then `BOOK-PAIRS: …`; exit 0 clean, 1 on a FAIL, 2 when
  the base or the map cannot be read.
"""
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP = "audit/book_pairs.json"
TRAILER = re.compile(r"^Book-pair:\s*(\S+::\S+?):\s+\S", re.M)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def body(source: str | None, qualname: str) -> str | None:
    """ast.dump of the def named `qualname` (Class.method allowed) in `source`, or None when absent or unparsable."""
    if source is None:
        return None
    try:
        node: ast.AST = ast.parse(source)
    except SyntaxError:
        return None
    for part in qualname.split("."):
        hit = next((n for n in getattr(node, "body", []) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                    ast.ClassDef)) and n.name == part), None)
        if hit is None:
            return None
        node = hit
    return ast.dump(node, include_attributes=False)


def source_at(root: Path, ref: str | None, path: str) -> str | None:
    if ref is None:
        p = root / path
        return p.read_text(encoding="utf-8") if p.exists() else None
    r = _git(root, "show", f"{ref}:{path}")
    return r.stdout if r.returncode == 0 else None


def check(root: Path, base: str) -> tuple[list[str], dict]:
    groups = json.loads((root / MAP).read_text(encoding="utf-8"))["groups"]
    msgs = _git(root, "log", "--format=%B", f"{base}..HEAD").stdout
    trailers = set(TRAILER.findall(msgs))
    fails, changed_n = [], 0
    for g in groups:
        members = g["members"]
        changed = {}
        for book, m in members.items():
            path, fn = m.split("::")
            now = body(source_at(root, "HEAD", path), fn)
            if now is None:
                fails.append(f"FAIL book-pair: {g['name']}: {m} ({book}) is not at HEAD; update {MAP}")
                continue
            changed[m] = now != body(source_at(root, base, path), fn)
        hit = [m for m, c in changed.items() if c]
        changed_n += len(hit)
        for m in hit:
            for book, other in members.items():
                if other != m and not changed.get(other) and other not in trailers:
                    fails.append(f"FAIL book-pair: {g['name']}: {m} changed, its {book} counterpart {other} neither "
                                 f"changed nor named by a trailer `Book-pair: {other}: <what was checked>`")
    return fails, {"groups": len(groups), "changed": changed_n, "trailers": len(trailers)}


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv:
        print("Usage:" + __doc__.split("Usage:")[1])
        return 0
    if "--base" not in argv or argv.index("--base") + 1 >= len(argv):
        print("Usage: python -m audit.book_pairs --base REF", file=sys.stderr)
        return 2
    base = argv[argv.index("--base") + 1]
    if _git(ROOT, "cat-file", "-e", f"{base}^{{commit}}").returncode != 0:
        print(f"BOOK-PAIRS: BROKEN — base {base} is not a commit here")
        return 2
    try:
        fails, n = check(ROOT, base)
    except (OSError, ValueError, KeyError) as e:
        print(f"BOOK-PAIRS: BROKEN — {MAP} unreadable: {e}")
        return 2
    for f in fails:
        print(f)
    print(f"BOOK-PAIRS: {len(fails)} fail(s); {n['groups']} groups, {n['changed']} member(s) changed since {base[:10]}, "
          f"{n['trailers']} trailer(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
