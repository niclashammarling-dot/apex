"""
audit/register_dates.py — a dated forward reference in a register points to the INDEX line that carries it
(built 2026-11-29; vault INDEX "APEX register dates must point to an INDEX line that exists", R154 (b), R155 (b)).

Founding cases (2026-11-23): QUESTIONS.md M5 carried "scope 2026-10-31" with no INDEX line; SIGNAL_REGISTER S22 said
"Scope vault INDEX 2026-12-05", a line that never existed. Third case (2026-11-27): QUESTIONS.md M14 said "build APEX
Saturday 2026-12-05", true when written (11-19) and stale once R137 a parked the trial store (11-23). A check on the
lines a commit adds cannot see drift on the INDEX side, so the whole registers are also read every night (CHECK 103).

Rule (R154 (b), the pointer form): a date later than today on a register line is a forward reference. It holds only
when the same line quotes a vault INDEX entry by its title (`INDEX "<title or a prefix>"`), that entry stands in
Pending Commitments, and one of its open [ready|watching|blocked …] tags carries the date. Dates up to today are
records and pass, and so does a date inside a `~~…~~` span (struck: what the line once said). Measured before the
ruling: pairing by row id passed 3 of the registers' 9 forward dates against the wrong entry, because ids collide
across registers (lock labels' M2/M4/M8, the codebase audit's M9 beside QUESTIONS.md's M9).

The INDEX is read with the vault's own reader (`Vault/scripts/entries.py`: section_entries, open_text, bracket_spans),
so "an open tag" has one reading in both repos. The vault is $APEX_VAULT, else /mnt/c/Users/Nix/Niclas-KB. Where it
is absent (CI) both readers say so by name: the CLI prints "skipped: no vault at …", CHECK 103 records SKIPPED.
The vault is only loaded when a line holds a forward date, so a commit that adds none never depends on it.

CLI (scripts/git-hooks/pre-commit runs the first form):
  python -m audit.register_dates --staged    the register lines the staged diff adds
  python -m audit.register_dates --all       every line of the registers (what CHECK 103 reads)
  [--today YYYY-MM-DD]
exit 0 clean or skipped, 1 a forward date without its INDEX tag (each printed), 2 the vault's reader failed.
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REGISTERS = ("audit/QUESTIONS.md", "backend/backtest/SIGNAL_REGISTER.md", "backend/backtest/PRODUCTION_GAP.md",
             "backend/shadows.py")      # the days the shadows are read (2026-12-26)
DEFAULT_VAULT = Path("/mnt/c/Users/Nix/Niclas-KB")
INDEX_REL = "wiki/_index/INDEX.md"
SECTION = "Pending Commitments"

DATE = re.compile(r"20\d\d-\d\d-\d\d")
STRUCK = re.compile(r"~~.*?~~", re.DOTALL)
POINTER = re.compile(r'INDEX\s+(?:(?:row|line|entry)\s+)?"([^"\n]+)"')
OPEN_TAG = re.compile(r"^\[(?:ready|watching|blocked)\b")
TITLE = re.compile(r"-\s+\*\*(.+?)\*\*")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def vault_root() -> Path:
    return Path(os.environ.get("APEX_VAULT") or DEFAULT_VAULT)


def index_path(vault: Path) -> Path:
    return vault / INDEX_REL


def load_vault_lib(vault: Path):
    """The vault's entries module, loaded from its file. Its scripts directory goes to the END of sys.path, so
    its own lazy imports (past_dated_tags, match_window) resolve without shadowing an apex module."""
    scripts = vault / "Vault" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.append(str(scripts))
    spec = importlib.util.spec_from_file_location("vault_entries", scripts / "entries.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"no entries.py under {scripts}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _norm(s: str) -> str:
    return " ".join(s.replace("`", "").split()).casefold()


def index_entries(vault: Path, lib) -> list[tuple[str, list[str]]]:
    """(title, open status tags) for each Pending Commitments entry, closed tags removed by the vault's open_text."""
    text = index_path(vault).read_text(encoding="utf-8")
    ents = lib.section_entries(text, SECTION)
    if ents is None:
        raise ValueError(f"{INDEX_REL}: no '## {SECTION}' section")
    out = []
    for e in ents:
        m = TITLE.match(e)
        if not m:
            continue
        tags = [s for ln in lib.open_text(e, vault).split("\n") for s in lib.bracket_spans(ln) if OPEN_TAG.match(s)]
        out.append((m.group(1), tags))
    return out


def forward_dates(line: str, today: date) -> list[str]:
    """Dates later than today on the line, outside struck spans, in order of first appearance."""
    live = STRUCK.sub(" ", line)
    seen: list[str] = []
    for d in DATE.findall(live):
        if d > today.isoformat() and d not in seen:
            seen.append(d)
    return seen


def pointers(line: str) -> list[str]:
    return POINTER.findall(STRUCK.sub(" ", line))


def row_id(rel: str, line: str) -> str:
    cells = line.split("|")
    c = cells[1].strip() if line.lstrip().startswith("|") and len(cells) > 2 else ""
    if rel.endswith("PRODUCTION_GAP.md") and c.isdigit():
        return f"GAP-{c}"
    return c or "(no row id)"


def line_problems(rel: str, line: str, today: date, ents: list[tuple[str, list[str]]]) -> list[str]:
    """One message per forward date on the line that its quoted INDEX entries do not carry in an open tag."""
    out = []
    ptrs = pointers(line)
    matched = [(p, [(t, tags) for t, tags in ents if _norm(t).startswith(_norm(p))]) for p in ptrs]
    rid = row_id(rel, line)
    for d in forward_dates(line, today):
        if not ptrs:
            out.append(f"{rid}: {d} is a forward date and the line quotes no INDEX title "
                       f"(write `vault INDEX \"<title>\"` beside it, or strike or correct the date)")
            continue
        if any(any(d in tag for tag in tags) for _, hits in matched for _, tags in hits):
            continue
        missing = [p for p, hits in matched if not hits]
        if missing and len(missing) == len(matched):
            out.append(f"{rid}: {d}: INDEX \"{missing[0]}\" names no {SECTION} entry")
        else:
            named = "; ".join(t for _, hits in matched for t, _ in hits)
            out.append(f"{rid}: {d} is in no open tag of the quoted INDEX entry ({named[:120]})")
    return out


def register_lines(repo: Path = REPO) -> list[tuple[str, int, str]]:
    out = []
    for rel in REGISTERS:
        p = repo / rel
        if not p.exists():
            raise FileNotFoundError(f"register missing: {rel}")
        out += [(rel, n, ln) for n, ln in enumerate(p.read_text(encoding="utf-8").split("\n"), 1)]
    return out


def staged_added_lines(repo: Path = REPO) -> list[tuple[str, int, str]]:
    """(register, new line number, text) of every line the staged diff adds to a register."""
    diff = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "-U0", "--no-color", "--", *REGISTERS],
                          capture_output=True, text=True, check=True).stdout
    out, rel, n = [], None, 0
    for ln in diff.split("\n"):
        if ln.startswith("+++ "):
            rel = ln[6:] if ln.startswith("+++ b/") else None
        elif m := HUNK.match(ln):
            n = int(m.group(1))
        elif ln.startswith("+") and rel:
            out.append((rel, n, ln[1:]))
            n += 1
    return out


def problems(lines: list[tuple[str, int, str]], today: date, vault: Path, lib=None) -> tuple[list[tuple[str, int, str]], str | None]:
    """(problems as (register, line, message), skip reason or None). The vault is read only if a line holds a
    forward date; absent, the result is skipped by name, never clean."""
    dated = [(r, n, ln) for r, n, ln in lines if forward_dates(ln, today)]
    if not dated:
        return [], None
    if not index_path(vault).exists():
        return [], f"no vault at {vault} ({len(dated)} register line(s) with a forward date not checked)"
    ents = index_entries(vault, lib or load_vault_lib(vault))
    return [(r, n, msg) for r, n, ln in dated for msg in line_problems(r, ln, today, ents)], None


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    today = date.fromisoformat(argv[argv.index("--today") + 1]) if "--today" in argv else date.today()
    if "--staged" in argv:
        lines, what = staged_added_lines(), "staged register lines"
    elif "--all" in argv:
        lines, what = register_lines(), "register lines"
    else:
        print(__doc__.split("CLI")[1].strip(), file=sys.stderr)
        return 2
    try:
        found, skipped = problems(lines, today, vault_root())
    except Exception as e:  # noqa: BLE001 — any failure of the vault's reader is reported (exit 2), never passed
        print(f"register-dates: the vault INDEX could not be read ({type(e).__name__}: {e}); "
              f"commit with --no-verify only if you say so in the message", file=sys.stderr)
        return 2
    if skipped:
        print(f"register-dates: skipped: {skipped}", file=sys.stderr)
        return 0
    for rel, n, msg in found:
        print(f"register-dates: {rel}:{n}: {msg}", file=sys.stderr)
    if found:
        print(f"register-dates: refused, {len(found)} forward date(s) without an INDEX tag in the {what} "
              f"(R154 (b): the line quotes the INDEX title, and that entry's open tag carries the date)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
