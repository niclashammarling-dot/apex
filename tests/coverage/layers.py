"""Which layer a function acts in (tests/coverage/layers.txt says how that is decided), and which layers a change touches.

Readers: `scripts/ci_local.sh --changed` prints the layers beside the ratchet's line, with the lowest unclean layer when the change stands
above it (R187 a: the lowest layer first; it informs and refuses nothing, since a live-money defect goes first in any layer); the vault's
Vault/scripts/finding_lines.py says in which layer a finding's mend lies when that is not the layer the check stands in.

Usage: python -m tests.coverage.layers BASE
"""
from __future__ import annotations

import collections
import json
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import Path

from tests.coverage import ratchet as r

LIST = Path(__file__).parent / "layers.txt"
ORDER = ("Q-OPS", "Q-DAT", "Q-SIG", "Q-PAR", "Q-EXE")
Key = tuple[str, str]


def load(path: Path = LIST) -> list[tuple[str, str]]:
    rules = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            layer, pattern = line.split(None, 1)
            assert layer in ORDER, line
            rules.append((layer, pattern.strip()))
    return rules


def _rule(key: Key, rules: list[tuple[str, str]]) -> int | None:
    name = f"{key[0]}::{key[1]}"
    return next((i for i, (_, p) in enumerate(rules) if fnmatchcase(name, p if "::" in p else f"{p}::*")), None)


def layer_of(key: Key, rules: list[tuple[str, str]]) -> str | None:
    i = _rule(key, rules)
    return None if i is None else rules[i][0]


def misses(funcs, rules: list[tuple[str, str]]) -> tuple[list[Key], list[str]]:
    """(functions no line places, lines that place none)."""
    hit = {k: _rule(k, rules) for k in funcs}
    used = set(hit.values())
    return sorted(k for k, i in hit.items() if i is None), [f"{q} {p}" for i, (q, p) in enumerate(rules) if i not in used]


def of_file(path: str, funcs, rules: list[tuple[str, str]]) -> list[str]:
    """The layers a file's functions act in, the lowest first."""
    return sorted({q for k in funcs if k[0] == path and (q := layer_of(k, rules))}, key=ORDER.index)


def unclean(root: Path = r.ROOT) -> dict[str, list[int]]:
    """{layer: its checks with a warning or a critical} in the newest published audit state (origin/audit-state)."""
    from backend.ops_layers import check_layers
    raw = subprocess.run(["git", "-C", str(root), "show", "origin/audit-state:latest.json"], capture_output=True, text=True, check=True).stdout
    where = check_layers((root / "audit" / "QUESTIONS.md").read_text(encoding="utf-8"))
    out: dict[str, set[int]] = collections.defaultdict(set)
    for f in json.loads(raw)["findings"]:
        if f[2] in ("WARNING", "CRITICAL"):
            out[where.get(int(f[0]), "Q-OPS")].add(int(f[0]))
    return {q: sorted(n) for q, n in out.items()}


def line(changed, rules: list[tuple[str, str]], dirty: dict[str, list[int]] | None) -> str:
    """`LAYERS: Q-OPS 1, Q-SIG 2`, and what is unclean under the highest layer the change touches."""
    c = collections.Counter(layer_of(k, rules) or "unplaced" for k in changed)
    if not c:
        return "LAYERS: no function changed"
    said = ", ".join(f"{q} {c[q]}" for q in (*ORDER, "unplaced") if c[q])
    top = max((ORDER.index(q) for q in c if q in ORDER), default=0)
    if dirty is None:
        return f"LAYERS: {said} (the published audit state could not be read)"
    under = [f"{q} (CHECK {', '.join(map(str, dirty[q]))})" for q in ORDER[:top] if dirty.get(q)]
    return f"LAYERS: {said}" + (f"; unclean below it: {'; '.join(under)}" if under else "")


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip().split("Usage:")[-1].strip())
        return 2
    try:
        dirty = unclean()
    except (subprocess.CalledProcessError, ValueError, KeyError, OSError):
        dirty = None
    print(line(r.changed_functions(argv[0], r.defined()), load(), dirty))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
