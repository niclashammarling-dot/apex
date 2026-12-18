"""Write requirements.lock from the interpreter that runs this script (run it with venv/bin/python, production's).

INDEX "APEX test suite refuses the wrong interpreter", scope 1 (2026-12-18). The lock pins every distribution in the
serving venv; CI installs it and tests/conftest.py refuses a run whose runtime packages differ from it. An upgrade is a
choice made here: venv/bin/pip install -U <pkg>, then venv/bin/python scripts/write_requirements_lock.py, commit both.

Usage: venv/bin/python scripts/write_requirements_lock.py [OUT]   (default: requirements.lock at the repo root)
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HEADER = """\
# The lock (INDEX "APEX test suite refuses the wrong interpreter", scope 1; 2026-12-18): every distribution in venv/,
# the interpreter production serves from (scripts/market_window.sh, eod_window.sh). CI installs this file, the hooks
# run venv/bin/python, and tests/conftest.py refuses a run whose runtime packages differ from it, so a green suite
# tests what production runs. Until 12-18 CI installed requirements.txt unpinned and the hooks ran .venv/ (yfinance
# 0.2.66 against production's 1.2.2). requirements.txt stays the list of direct needs; an upgrade is a choice:
#   venv/bin/pip install -U <pkg> && venv/bin/python scripts/write_requirements_lock.py
# Written by {python} (Python {version}).
"""
_TOOLING = ("pip==", "setuptools==", "wheel==")


def freeze_lines(python: str = sys.executable) -> list[str]:
    out = subprocess.run([python, "-m", "pip", "freeze", "--all"], capture_output=True, text=True, check=True).stdout
    return sorted((l for l in out.splitlines() if l and not l.startswith(_TOOLING)), key=str.lower)


def render(lines: list[str], python: str, version: str) -> str:
    bad = [l for l in lines if "==" not in l or l.startswith("-e ") or " @ " in l]
    if bad:
        raise SystemExit(f"write_requirements_lock: not a pinned release, refused: {bad}")
    return HEADER.format(python=python, version=version) + "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    out = Path(argv[0]) if argv else REPO / "requirements.lock"
    version = ".".join(map(str, sys.version_info[:3]))
    out.write_text(render(freeze_lines(), "venv/bin/python" if "/venv/" in sys.executable else sys.executable, version))
    print(f"write_requirements_lock: {out} written from {sys.executable} (Python {version})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
