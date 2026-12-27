"""A check still sees the code it watches (2026-12-27; vault apex Wednesday 12-30 order, the week's exploring row).

A check that searches the code for a pattern says nothing when the code has moved, and a quiet check reads as a clean one. The open
question stood since 2026-12-22 (vault [[2026-12-22-apex-a-row-that-waits-has-no-reader-…]]): 59 checks had not fired since 09-12, and a
blind one looks the same as a clean one. Asked of all on 2026-12-27: of 220 patterns 211 hit something in today's repository, and the
nine that hit nothing look for a fault that is not there. So none was blind that day, and this keeps it so: what hit the code then stands in
audit/pattern_reach.json, and the local run before a push (audit/against_published.py) fails when something of it, still in its check,
hits nothing any more. Founding control: CHECK 10 looks for `get_ticker_daily_scores` in backend/db.py and says nothing when it is not
there, and that file is split in the same week (R228 a). The nightly run is not watched: code moves in a push and not at night.

What is watched: every search a check makes with `re` in a text of its own code (whole files and function bodies, not single lines), and
every fixed string it asks for with `in`. Patterns put together at run time are not, nor what a check reads in logs or the database.

Usage: python -m audit.pattern_reach [--write]    list what is blind; --write takes today's reach as the new measure, after a check or the
code it watches was changed on purpose, or a fault that a pattern had found was mended
"""
import ast
import contextlib
import inspect
import io
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MEASURE = REPO / "audit/pattern_reach.json"
CODE = ("backend", "frontend/src", "scripts", "tests", ".github")
A_BODY = 400                                      # characters: a file or a function, not a line of one


class _Pattern:
    """A compiled pattern that writes down what it hit."""

    def __init__(self, pattern: re.Pattern, reach: "Reach"):
        self._p, self._r = pattern, reach

    def __getattr__(self, name):
        return getattr(self._p, name)

    def _told(self, hit, text):
        if len(text) > A_BODY:
            self._r.told(self._p.pattern, bool(hit), text)
        return hit

    def search(self, text, *a):
        return self._told(self._p.search(text, *a), text)

    def match(self, text, *a):
        return self._told(self._p.match(text, *a), text)

    def fullmatch(self, text, *a):
        return self._told(self._p.fullmatch(text, *a), text)

    def findall(self, text, *a):
        return self._told(self._p.findall(text, *a), text)

    def finditer(self, text, *a):
        return iter(self._told(list(self._p.finditer(text, *a)), text))


class _Re:
    """The `re` a module of checks sees while it is watched."""

    def __init__(self, reach: "Reach"):
        self._r = reach

    def __getattr__(self, name):
        if name in ("search", "match", "fullmatch", "findall", "finditer"):
            return lambda p, text, flags=0: getattr(self.compile(p, flags), name)(text)
        if name in ("sub", "subn", "split"):
            return lambda p, *a, **k: getattr(re, name)(p._p if isinstance(p, _Pattern) else p, *a, **k)
        return getattr(re, name)

    def compile(self, p, flags=0):
        return p if isinstance(p, _Pattern) else _Pattern(re.compile(p, flags), self._r)


class Reach:
    def __init__(self, modules, repo: Path = REPO):
        self.modules, self.repo, self.now, self.hits, self._files = modules, repo, None, {}, None

    def files(self) -> list[str]:
        if self._files is None:
            names = subprocess.run(["git", "-C", str(self.repo), "ls-files", *CODE], capture_output=True, text=True, check=True).stdout.split("\n")
            self._files = [(self.repo / n).read_text(encoding="utf-8", errors="replace") for n in names if n and (self.repo / n).is_file()]
        return self._files

    def told(self, pattern: str, hit: bool, text: str) -> None:
        key = (self.now, pattern)
        if hit and not self.hits.get(key):
            self.hits[key] = any(text in f for f in self.files())
        else:
            self.hits.setdefault(key, False)

    @contextlib.contextmanager
    def watch(self):
        """Every check of the modules runs with its patterns watched; what stood there is put back."""
        old = []
        for m in self.modules:
            for name, v in list(vars(m).items()):
                new = (_Re(self) if v is re else _Pattern(v, self) if isinstance(v, re.Pattern) else
                       self._named(v) if inspect.isfunction(v) and re.fullmatch(r"check\d+", name) and v.__module__ == m.__name__ else None)
                if new is not None:
                    old.append((m, name, v))
                    setattr(m, name, new)
        try:
            yield self
        finally:
            for m, name, v in old:
                setattr(m, name, v)

    def _named(self, check):
        def run(*a, **k):
            before, self.now = self.now, check.__name__
            try:
                return check(*a, **k)
            finally:
                self.now = before
        return run

    def asked(self) -> tuple[set[str], dict[str, set[str]]]:
        """(every string in the modules' source, {check: the fixed strings it asks for with `in`})."""
        strings, fixed = set(), {}
        for m in self.modules:
            for f in ast.parse(Path(m.__file__).read_text(encoding="utf-8")).body:
                for n in ast.walk(f):
                    if isinstance(n, ast.Constant) and isinstance(n.value, str):
                        strings.add(n.value)
                    if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn)) and isinstance(n.left, ast.Constant) \
                            and isinstance(n.left.value, str) and len(n.left.value) > 5 and getattr(f, "name", "").startswith("check"):
                        fixed.setdefault(f.name, set()).add(n.left.value)
        return strings, fixed

    def measure(self) -> dict[str, dict[str, list[str]]]:
        """{check: {"re": the patterns that hit the code, "in": the fixed strings that stand in it}}, those written out in the source alone."""
        strings, fixed = self.asked()
        out: dict[str, dict[str, list[str]]] = {}
        for (check, p), hit in self.hits.items():
            if hit and check and p in strings:
                out.setdefault(check, {}).setdefault("re", []).append(p)
        code = [f for f in self.files()]
        for check, those in fixed.items():
            if there := sorted(s for s in those if any(s in f for f in code)):
                out.setdefault(check, {})["in"] = there
        return {c: {k: sorted(v) for k, v in sorted(d.items())} for c, d in sorted(out.items(), key=lambda x: int(x[0][5:]))}

    def blind(self, measured: dict) -> list[tuple[str, str]]:
        """(check, what it looked for) that hit the code when it was measured, still stands in the check, and hits nothing now."""
        strings, _ = self.asked()
        now = self.measure()
        return [(c, s) for c, kinds in measured.items() for k, those in kinds.items() for s in those
                if s in strings and s not in now.get(c, {}).get(k, [])]


def modules():
    from audit import checks_code, checks_config, checks_data, checks_gate, checks_sector
    return [checks_config, checks_gate, checks_data, checks_sector, checks_code]


def main(argv: list[str]) -> int:
    from audit import _audit_core as core
    reach = Reach(modules())
    with reach.watch(), contextlib.redirect_stdout(io.StringIO()):
        for m in reach.modules:
            m.run()
    core.findings.clear()
    if "--write" in argv:
        MEASURE.write_text(json.dumps(reach.measure(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    now = json.loads(MEASURE.read_text(encoding="utf-8")) if MEASURE.exists() else {}
    for check, what in reach.blind(now):
        print(f"BLIND: {check}: {what[:140]!r} hits nothing in the code any more")
    print(f"PATTERN-REACH: {sum(len(v) for d in now.values() for v in d.values())} of {len(now)} checks, {len(reach.blind(now))} blind")
    return 1 if reach.blind(now) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
