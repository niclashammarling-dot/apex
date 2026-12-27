"""Whole sessions of the server rehearsed before they are lived: both books, every job of the scheduler, every page, and the evening's checks (2026-12-27; Niclas: "Många
ändringar går live imorgon och inga fel eller misstag får finnas"; vault 2026-12-27-apex-the-whole-code-gone-through-before-the-new-form.md).

    venv/bin/python tests/rehearsal/prices.py ~/rehearsal/prices                       once, the real prices up to the last session
    venv/bin/python tests/rehearsal/rehearse.py ~/rehearsal NAME [--sessions N] [--scene JSON] [--day YYYY-MM-DD] [--evenings 0,3] [--keep]

It clones what is committed here (with --tree also what is not), copies the untracked data files and the database (read only), and runs each session in a process
of its own on the rehearsal's clock (world.py: prices, broker, judges, mail; nothing reaches the net, no key is read). --day first puts in demo's rows that wait for
that day, by scripts/demo_apply.py. After the last session the books are held to their files (rulings.py), and after each of --evenings the nightly checks are run.
The scene is world.py's: a fall, a market under its average, a judge that is silent, a source that fails. About three minutes a session.

A stub answers as the real source did when it was written, so a rehearsal says nothing of what a source has changed since.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PY = sys.executable


def clone(to: Path, tree: bool) -> None:
    """What is committed here at `to`, with production's untracked data files and a whole copy of its database; both are only read."""
    if to.exists():
        shutil.rmtree(to)
    subprocess.run(["git", "clone", "-q", str(ROOT), str(to)], check=True)
    if tree:
        diff = subprocess.run(["git", "-C", str(ROOT), "diff", "HEAD"], check=True, capture_output=True).stdout
        subprocess.run(["git", "-C", str(to), "apply", "--allow-empty"], input=diff, check=True)
    for f in [*(ROOT / "data").glob("*.json*"), *(ROOT / "data").glob("*.txt"), *(ROOT / "data").glob("*.parquet"), *(ROOT / "audit/state").glob("latest.json")]:
        there = to / f.relative_to(ROOT)
        there.parent.mkdir(parents=True, exist_ok=True)
        if not there.exists():
            shutil.copy2(f, there)
    (to / "logs").mkdir(exist_ok=True)
    source, copy = sqlite3.connect(f"file:{ROOT / 'data' / 'apex'}.db?mode=ro", uri=True), sqlite3.connect(to / "data" / "apex.db")
    source.backup(copy)
    source.close()
    copy.close()


def said(log: Path) -> list[str]:
    """The lines of a session worth reading: its counts, what raised, which page failed, what was mailed and pressed."""
    keep = ("===", "RAISED", "PAGE", "MAILS", "POSTED", "NET", "UNKNOWN", "Traceback")
    return [ln[:400] for ln in log.read_text(errors="replace").splitlines() if ln.startswith(keep) and "/api/ops/critical-ledger" not in ln and "'/health'" not in ln]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("name")
    ap.add_argument("--sessions", type=int, default=2)
    ap.add_argument("--scene", default="{}")
    ap.add_argument("--day", help="put in demo's waiting rows for this day first")
    ap.add_argument("--evenings", default="", help="the sessions whose evening is checked, 0 the first")
    ap.add_argument("--tree", action="store_true", help="with what is changed here and not committed")
    ap.add_argument("--keep", action="store_true", help="keep the clone")
    a = ap.parse_args(argv)
    place, scene = (a.folder / a.name).resolve(), {**json.loads(a.scene), "sessions": a.sessions}
    env = {**os.environ, "REHEARSAL": json.dumps(scene), "REHEARSAL_PRICES": str((a.folder / "prices").resolve())}
    clone(place, a.tree)
    if a.day and (rc := subprocess.run([PY, "scripts/demo_apply.py", "--day", a.day, "--write"], cwd=place, check=False).returncode):
        return rc
    evenings, days = {int(x) for x in a.evenings.split(",") if x}, []
    for i in range(a.sessions):
        log = a.folder / f"{a.name}_{i}.log"
        with log.open("w") as f:
            rc = subprocess.run([PY, "-W", "ignore", str(HERE / "session.py"), ".", str(i)], cwd=place, env=env, stdout=f, stderr=subprocess.STDOUT, check=False).returncode
        print("\n".join(said(log)), flush=True)
        if rc:
            print(f"session {i} ended {rc}: {log}")
            return 1
        days.append(next(ln.split()[1] for ln in log.read_text().splitlines() if ln.startswith("===")))
        if i in evenings:
            subprocess.run([PY, "-W", "ignore", str(HERE / "evening.py"), ".", f"{days[-1]}T16:50"], cwd=place, env=env, stderr=subprocess.DEVNULL, check=False)
    rc = subprocess.run([PY, str(HERE / "rulings.py"), str(place), days[0]], check=False).returncode
    if not a.keep:
        shutil.rmtree(place)
    return rc


if __name__ == "__main__":
    sys.exit(main())
