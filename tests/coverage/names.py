"""What reads a name a module gives at its own level: a constant, an import, a class's own part (2026-12-25).

The selection (tests/coverage/selection.py) went by functions: a changed function takes the tests the call map lists for it. A constant is
no function, so an edit of backend/config.py took the tests that name its path and no other. The day it lost 34 names the selected tests were
green here and one fell on GitHub (run 596), the one that asked for the name through getattr. The same hole let a changed value through: the
functions that read it had not changed.

A name is told by its module (`backend.config.GATE_INTERVAL`), followed through imports and through the names a module builds from it
(`LIVE = Book("live", LIVE_..._MAX)`). Limit: a name asked for by text is not seen, so the tests that import a module of constants alone are
taken whole (selection.select).
"""
from __future__ import annotations

import ast
from pathlib import Path

from audit.clock_calls import imports


def _statements(body: list[ast.stmt]):
    """A module's own statements, those under its `if` and `try` with them."""
    for s in body:
        inner = [getattr(s, part, []) for part in ("body", "orelse", "finalbody")] if isinstance(s, (ast.If, ast.Try, ast.With, ast.For, ast.While)) else []
        if isinstance(s, ast.Try):
            inner += [h.body for h in s.handlers]
        if inner:
            for block in inner:
                yield from _statements(block)
        else:
            yield s


def _targets(s: ast.stmt) -> list[str]:
    tops = s.targets if isinstance(s, ast.Assign) else [s.target] if isinstance(s, (ast.AnnAssign, ast.AugAssign)) else []
    return [n.id for t in tops for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]


class Module:
    """One file: the names it gives at its own level, and what a piece of its code reads, told by module."""

    def __init__(self, path: str, source: str):
        parts = path[:-3].split("/")
        package = parts[-1] == "__init__"
        self.path, self.name, self.tree = path, ".".join(parts[:-1] if package else parts), ast.parse(source)
        self.alias = imports(self.tree, self.name, package)
        self.given: dict[str, list[tuple[str, set[str]]]] = {}          # name -> (the statement as text, what it reads)
        for s in _statements(self.tree.body):
            if isinstance(s, (ast.Import, ast.ImportFrom)):
                for a in s.names:
                    n = a.asname or a.name.split(".")[0]
                    self._give(n, f"import {self.alias[n]}" if n in self.alias else ast.dump(s), {self.alias.get(n, n)})
            elif isinstance(s, ast.ClassDef):
                own = [x for x in s.body if not isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))]
                bare = ast.ClassDef(name=s.name, bases=s.bases, keywords=s.keywords, body=own, decorator_list=s.decorator_list, type_params=[])
                self._give(s.name, ast.dump(bare), self.reads(bare))
            else:
                for n in _targets(s):
                    self._give(n, ast.dump(s), self.reads(s))

    def _give(self, name: str, text: str, reads: set[str]) -> None:
        self.given.setdefault(name, []).append((text, reads))

    def _dotted(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            return self.alias.get(node.id)
        if isinstance(node, ast.Attribute):
            base = self._dotted(node.value)
            return f"{base}.{node.attr}" if base else None
        return None

    def reads(self, node: ast.AST) -> set[str]:
        out = set()
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                out.add(self.alias.get(n.id, f"{self.name}.{n.id}"))
            elif isinstance(n, ast.Attribute) and (d := self._dotted(n)):
                out.add(d)
        return out


def changed_names(path: str, old: str | None, new: str | None) -> set[str]:
    """The names of `path` whose statement is another than it was, or that came or went."""
    a, b = (Module(path, s) if s is not None else None for s in (old, new))
    texts = [{n: [t for t, _ in g] for n, g in m.given.items()} if m else {} for m in (a, b)]
    return {f"{(a or b).name}.{n}" for n in texts[0].keys() | texts[1].keys() if texts[0].get(n) != texts[1].get(n)}


def with_built(changed: set[str], modules: list[Module]) -> set[str]:
    """`changed`, and every name some module builds from one of them, imports it on, or builds from what was built."""
    given = [(f"{m.name}.{n}", set().union(*(r for _, r in g))) for m in modules for n, g in m.given.items()]
    out = set(changed)
    while more := {n for n, r in given if n not in out and r & out}:
        out |= more
    return out


def modules(paths, root: Path) -> list[Module]:
    out = []
    for p in paths:
        try:
            out.append(Module(p, (root / p).read_text(encoding="utf-8", errors="replace")))
        except (OSError, SyntaxError, ValueError):
            continue
    return out
