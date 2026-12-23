"""One writer for a research result, so that every archived figure names the code that made it (vault INDEX "APEX one archive
writer"; Niclas 2026-11-05: "Kan vi göra en streamline på återkommande eller generella jobb så är det positivt").

In a script:
    from backend.backtest import archive
    archive.write(out / "result.json", result, why="raw/notes/2026-12/….md")
From the shell, once the commit is pushed:
    venv/bin/python -m backend.backtest.archive RESULT NAME [--date YYYY-MM-DD]     # into the vault's data folder

The producer is read from git and from the running process, never typed: the commit, the script, its command line, the note
that says why. A changed or untracked Python file under CODE is refused, since the commit would then name code that did not
run. A result that is not JSON gets its producer in a file beside it, the form the vault's data_provenance_check reads.

Why it exists: until 2026-12-23 every script typed its own block (23 of them called git themselves, one looked at the tree), and
eight results were archived by hand in one evening, one of them under the wrong commit.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VAULT = Path("/mnt/c/Users/Nix/Niclas-KB")
CODE = ("backend", "scripts", "audit")
FIELDS = ("repo", "commit", "script", "run", "why")


class DirtyTree(RuntimeError):
    """The code that ran is not the code HEAD holds."""


class NotArchivable(RuntimeError):
    """The result cannot be traced: no producer, a commit nobody else has, or a note that is not there."""


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if r.returncode:
        raise NotArchivable(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.rstrip("\n")


def dirty(root: Path = ROOT) -> list[str]:
    """Python files under CODE that differ from HEAD or are not in it."""
    there = [d for d in CODE if (root / d).is_dir()]
    return [ln[3:] for ln in _git(root, "status", "--porcelain", "--untracked-files=all", "--", *there).split("\n") if ln.endswith(".py")]


def is_pushed(commit: str, root: Path = ROOT) -> bool:
    return bool(_git(root, "branch", "-r", "--contains", commit).strip())


def producer(why: str, script: str | Path | None = None, run: str | None = None, root: Path = ROOT) -> dict:
    """The block that names the code: refuses a dirty tree. Whether the commit is pushed is asked by to_vault, the only time it
    matters: written here it would be wrong by then."""
    if changed := dirty(root):
        raise DirtyTree(f"commit first: {', '.join(changed)} would not be the code the archive names")
    path = Path(script or sys.modules["__main__"].__file__).resolve()
    if not path.is_relative_to(root):
        raise NotArchivable(f"{path} is not in the repository: a result needs a committed script")
    line = run or " ".join(["venv/bin/python", *sys.orig_argv[1:]])
    return {"repo": "apex", "commit": _git(root, "rev-parse", "HEAD"), "script": str(path.relative_to(root)), "run": line,
            "why": why, "run_at": datetime.now(UTC).isoformat(timespec="seconds")}


def write(path: Path, result, *, why: str, arms: dict | None = None, explained: dict | None = None,
          script: str | Path | None = None, run: str | None = None, root: Path = ROOT) -> dict:
    """`result` to `path` with its producer: inside it when it is a JSON object, else (`result` as text, a CSV) in a file beside
    it. `arms` (name -> (settings, result)): two arms that came out the same are refused unless explained (archive_guard)."""
    block = producer(why, script, run, root)
    if arms is not None:
        from backend.backtest.archive_guard import refuse_identical
        block["identical arms"] = refuse_identical(arms, explained)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(result, dict):
        if "producer" in result:
            raise NotArchivable("the result holds a producer of its own: the writer's is the one that counts")
        path.write_text(json.dumps({"producer": block, **result}, indent=1, default=_plain))
    else:
        path.write_text(str(result))
        _beside(path).write_text(json.dumps(block, indent=2) + "\n")
    return block


def _plain(v):
    """numpy scalars and paths; anything else is a fault in the result, never its str()."""
    if hasattr(v, "item"):
        return v.item()
    if isinstance(v, Path):
        return str(v)
    raise TypeError(f"{type(v).__name__} is not a value an archive can hold")


def _beside(path: Path) -> Path:
    return path.with_name(path.name + ".producer.json")


def to_vault(path: Path, name: str, day: str | None = None, vault: Path = VAULT, root: Path = ROOT) -> Path:
    """A written result into raw/notes/<month>/data/<day>-apex-<name>, once its commit is pushed and its note exists."""
    path = Path(path)
    side = _beside(path)
    try:
        block = json.loads(side.read_text()) if side.exists() else json.loads(path.read_text())["producer"]
    except (ValueError, KeyError, TypeError):
        raise NotArchivable(f"{path.name} names no producer: write it with archive.write") from None
    if missing := [f for f in FIELDS if not block.get(f)]:
        raise NotArchivable(f"its producer lacks {', '.join(missing)}")
    if not is_pushed(block["commit"], root):
        raise NotArchivable(f"{block['commit'][:7]} is not pushed: push it, a lost machine must not take the script")
    if not (vault / block["why"]).is_file():
        raise NotArchivable(f"the vault has no {block['why']}")
    day = day or date.today().isoformat()
    to = vault / "raw/notes" / day[:7] / "data" / f"{day}-apex-{name.removeprefix('apex-')}{path.suffix}"
    if to.exists():
        raise NotArchivable(f"{to.name} is in the vault already: an archived result is not overwritten")
    to.parent.mkdir(parents=True, exist_ok=True)
    to.write_bytes(path.read_bytes())
    if side.exists():
        _beside(to).write_bytes(side.read_bytes())
    return to


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="a written result into the vault")
    ap.add_argument("result", type=Path)
    ap.add_argument("name")
    ap.add_argument("--date")
    a = ap.parse_args(argv)
    try:
        print(to_vault(a.result, a.name, a.date))
    except NotArchivable as e:
        print(f"ARCHIVE: refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
