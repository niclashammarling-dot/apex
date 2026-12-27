"""What the audit would say of this tree that its last published run did not (2026-12-27; vault apex Monday 12-28 order, item 6).

On the night to 2026-12-23 six new warnings stood in the audit, and five of them were made by the day's own commits: two checks took a
research module and a test's fixture for the product, two test files had changed unread, a prompt had never been judged with. The noon run
would have brought them back as news. So the local run before a push ends with the audit (scripts/ci_local.sh), held against the published
state. A new finding on a file changed since BASE is this change's and fails the run; any other new one is told and stops nothing, since
data ages by itself. CHECK 32 (commits not pushed) is left out: before a push there always are some.

The same run watches what the checks look for in the code (audit/pattern_reach.py): something that stood there and does not any more
means that the code moved and its check says nothing of it, and fails the run too.

Usage: python -m audit.against_published BASE [--now STATE.json --published STATE.json]
  exit 0 nothing new on a changed file; 1 there is, or a check has gone blind; 2 the two could not be held against each other, with the reason
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BEFORE_ANY_PUSH = {32}


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout


def said(state: dict) -> dict[tuple, list]:
    """{what a finding is about: the finding}: its check, its file and its words without the numbers, which move from run to run."""
    return {(num, _file(where), re.sub(r"\d+(?:[.:-]\d+)*", "#", text)[:90]): [num, sev, where, text]
            for num, _name, sev, where, text in state["findings"] if sev != "INFO" and num not in BEFORE_ANY_PUSH}


def _file(where: str) -> str:
    return where.split(":", 1)[0].strip()


def new_findings(now: dict, published: dict, changed: set[str]) -> tuple[list, list]:
    """(new on a changed file, new elsewhere)."""
    known, by_change, other = said(published), [], []
    for key, f in said(now).items():
        if key not in known:
            (by_change if key[1] in changed else other).append(f)
    return by_change, other


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="new audit findings against the last published run")
    ap.add_argument("base")
    ap.add_argument("--now", type=Path)
    ap.add_argument("--published", type=Path)
    args = ap.parse_args(argv)
    try:
        published = json.loads(args.published.read_text() if args.published else _git("show", "origin/audit-state:latest.json"))
        changed = set(_git("diff", "--name-only", args.base).split())
        if args.now:
            now = json.loads(args.now.read_text())
        else:
            with tempfile.TemporaryDirectory() as d:
                out = Path(d) / "state.json"
                r = subprocess.run([sys.executable, "-m", "audit.mechanical_checks", "--emit-state", str(out), "--reach"], cwd=REPO, capture_output=True, text=True)
                if r.returncode or not out.exists():
                    raise RuntimeError(f"the audit did not run: {(r.stderr or r.stdout).strip()[-200:]}")
                now = json.loads(out.read_text())
    except (subprocess.CalledProcessError, OSError, ValueError, RuntimeError) as e:
        print(f"AUDIT: not compared — {type(e).__name__}: {str(e)[:200]}")
        return 2
    by_change, other = new_findings(now, published, changed)
    for num, sev, where, text in by_change:
        print(f"AUDIT: NEW BY THIS CHANGE — CHECK {num} {sev} {where}: {text[:300]}")
    for num, sev, where, text in other:
        print(f"AUDIT: new, on no file changed here — CHECK {num} {sev} {where}: {text[:160]}")
    blind = now.get("blind", [])
    for check, what in blind:
        print(f"AUDIT: BLIND — {check} looks for {what[:140]!r}, which stood in the code and does not any more: aim it at where the code went, "
              "or, when it went on purpose, python -m audit.pattern_reach --write")
    print(f"AUDIT: {len(by_change)} new by this change, {len(other)} new elsewhere, {len(blind)} blind, against the run of {published['generated_at'][:16]}")
    return 1 if by_change or blind else 0


if __name__ == "__main__":
    sys.exit(main())
