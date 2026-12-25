"""
audit/clock_calls.py — which backend functions compare something with today's clock, and which of them a test calls (CHECK 74).

Until 2026-12-25 CHECK 74 followed calls by their bare name over the whole of backend/. A dict's `.update(...)` was then
RegimeBayes.update, which stamps a row with the time, and `_draw(...) <` was read as `draw(...) <`: 633 of 1,813 functions read
the clock by that reckoning, and two test files with nothing but fixed prices in them stood as WARNINGs (12-24). A call is
followed here by the file's own names and imports instead.

A call reaches, in this order: a function defined inside the caller; one in the same file; the one the file imports, also
through a module's own alias (`rb.wh.pick`); a method of the caller's own class. What is left is a name the file neither
defines nor imports, or a call on an object, and there every backend function of that name counts, but for the names that a
dict, a list, a string, a table or a database connection has of its own. A parameter or a variable that is called is not followed.

  Calls(root).clock_readers()   functions whose run reads date.today() / datetime.now(), themselves or through a call
  Calls(root).decaying()        functions that hold such a value, their own or a callee's result, against something with
                                < <= > >=, or move the clock by a timedelta (a cutoff)
  Calls(root).called_from(path) the backend functions a test file calls
"""
from __future__ import annotations

import ast
import builtins
import re
import sqlite3
from pathlib import Path

CLOCK = re.compile(r"(?:date\.today|datetime\.(?:now|utcnow)|Timestamp\.(?:now|today))$")
_ORDERED = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_THROUGH = {"int", "float", "abs", "round", "min", "max", "str"}      # what they return is still the value put in


def _others_names() -> set[str]:
    """Method names an object that is not ours has: a call on an unknown object by one of these is not followed."""
    import logging
    import threading

    import pandas as pd
    kinds = (dict, list, set, str, tuple, bytes, Path, sqlite3.Connection, sqlite3.Cursor, pd.DataFrame, pd.Series, pd.Timestamp,
             logging.Logger, threading.Thread, threading.Event)
    return {n for k in kinds for n in dir(k)}


def _values(e):
    """The calls whose result an operand is: itself, through arithmetic, an attribute or a method on it. An item of a result
    (`summary()["open"] >= n`) is not followed: what the function reads the clock for may be another item."""
    if isinstance(e, ast.Call):
        yield e
        if isinstance(e.func, ast.Attribute):
            yield from _values(e.func.value)
        elif isinstance(e.func, ast.Name) and e.func.id in _THROUGH:
            for a in e.args:
                yield from _values(a)
    elif isinstance(e, ast.BinOp):
        yield from _values(e.left)
        yield from _values(e.right)
    elif isinstance(e, ast.UnaryOp):
        yield from _values(e.operand)
    elif isinstance(e, ast.Attribute):
        yield from _values(e.value)


def _is_clock(call: ast.Call) -> bool:
    return isinstance(call.func, ast.Attribute) and bool(CLOCK.search(ast.unparse(call.func)))


def _imports(tree: ast.AST, module: str, is_package: bool) -> dict[str, str]:
    """{name in the file: dotted target} for every import in it, those inside a function too."""
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level:
                parts = module.split(".")
                up = parts[: len(parts) - n.level + (1 if is_package else 0)]
                base = ".".join(up + ([n.module] if n.module else []))
            for a in n.names:
                out[a.asname or a.name] = f"{base}.{a.name}" if base else a.name
    return out


def _own_names(fn: ast.AST) -> set[str]:
    """A function's parameters and the names it assigns: what is called through one of them is not known here."""
    a = fn.args
    out = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, *(y for y in (a.vararg, a.kwarg) if y))}
    return out | {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}


class Calls:
    def __init__(self, root: Path, package: str = "backend"):
        self.root, self.names, self.modules = root, {}, set()
        self.functions: dict[str, dict] = {}                       # dotted name -> {"node", "module", "cls", "own", "inside"}
        self.by_name: dict[str, set[str]] = {}
        self.not_ours, self._read = _others_names(), {}
        for p in sorted((root / package).rglob("*.py")):
            try:
                tree = ast.parse(p.read_text(errors="ignore"))
            except (SyntaxError, ValueError):
                continue
            parts = list(p.relative_to(root).with_suffix("").parts)
            package_file = parts[-1] == "__init__"
            module = ".".join(parts[:-1] if package_file else parts)
            self.modules.add(module)
            self.names[module] = _imports(tree, module, package_file)
            self._collect(tree, module, module, None, set(), {})

    def _collect(self, node, module, prefix, cls, own, inside):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                key = f"{prefix}.{child.name}"
                names = own | _own_names(child)
                nested = {n.name: f"{key}.{n.name}" for n in ast.walk(child)
                          if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n is not child}
                self.functions[key] = {"node": child, "module": module, "cls": cls, "own": names, "inside": {**inside, **nested}}
                self.by_name.setdefault(child.name, set()).add(key)
                self._collect(child, module, key, cls, names, {**inside, **nested})
            elif isinstance(child, ast.ClassDef):
                self._collect(child, module, f"{prefix}.{child.name}", f"{prefix}.{child.name}", own, inside)
            else:
                self._collect(child, module, prefix, cls, own, inside)

    def _follow(self, dotted: str | None, depth: int = 0) -> str | None:
        """A dotted name with every module's own alias on the way put in place (`a.b.wh.pick` where b imports x as wh)."""
        if dotted is None or dotted in self.functions or dotted in self.modules or depth > 5:
            return dotted
        parts = dotted.split(".")
        for k in range(len(parts) - 1, 0, -1):
            head = ".".join(parts[:k])
            if head in self.modules:
                target = self.names[head].get(parts[k])
                return self._follow(".".join([target, *parts[k + 1:]]), depth + 1) if target else dotted
        return dotted

    def _dotted(self, e, names: dict[str, str]) -> str | None:
        if isinstance(e, ast.Name):
            return names.get(e.id)
        if isinstance(e, ast.Attribute):
            base = self._dotted(e.value, names)
            return f"{base}.{e.attr}" if base else None
        return None

    def reached(self, call: ast.Call, module: str, names: dict[str, str], cls: str | None = None, own: set[str] = frozenset(),
                inside: dict[str, str] | None = None) -> set[str]:
        f = call.func
        if isinstance(f, ast.Name):
            here = (inside or {}).get(f.id) or f"{module}.{f.id}"
            if here in self.functions:
                return {here}
            if f.id in names:
                target = self._follow(names[f.id])
                return {target} if target in self.functions else set()
            if f.id in own or hasattr(builtins, f.id):
                return set()
            return set(self.by_name.get(f.id, ()))
        if not isinstance(f, ast.Attribute):
            return set()
        if isinstance(f.value, ast.Name) and f.value.id in ("self", "cls") and f"{cls}.{f.attr}" in self.functions:
            return {f"{cls}.{f.attr}"}
        target = self._follow(self._dotted(f, names))
        if target is not None and not (isinstance(f.value, ast.Name) and f.value.id in own):
            return {target} if target in self.functions else set()      # a module's name, ours or another's: known either way
        return set() if f.attr in self.not_ours else set(self.by_name.get(f.attr, ()))

    def _of(self, key: str):
        """(the calls in a function, a reader of what each reaches)"""
        fn = self.functions[key]
        names = self.names[fn["module"]]
        return (n for n in ast.walk(fn["node"]) if isinstance(n, ast.Call)), lambda c: self.reached(
            c, fn["module"], names, fn["cls"], fn["own"], fn["inside"])

    def clock_readers(self) -> set[str]:
        """Functions whose run reads the clock: in their own body, or in one they call, to a fixed point."""
        if not hasattr(self, "_readers"):
            callers: dict[str, set[str]] = {}
            found = []
            for key in self.functions:
                calls, reach = self._of(key)
                own = False
                for c in calls:
                    own = own or _is_clock(c)
                    for t in reach(c):
                        callers.setdefault(t, set()).add(key)
                if own:
                    found.append(key)
            self._readers = set()
            while found:
                k = found.pop()
                if k not in self._readers:
                    self._readers.add(k)
                    found += callers.get(k, ())
        return self._readers

    def decaying(self) -> dict[str, set[str]]:
        """{function: the functions whose result it holds against something}; an empty set where it is its own clock read."""
        if hasattr(self, "_decaying"):
            return self._decaying
        readers, out = self.clock_readers(), {}
        for key in self.functions:
            _, reach = self._of(key)
            for n in ast.walk(self.functions[key]["node"]):
                if isinstance(n, ast.Compare) and any(isinstance(o, _ORDERED) for o in n.ops):
                    held = [c for e in (n.left, *n.comparators) for c in _values(e)]
                    if any(_is_clock(c) for c in held):
                        out.setdefault(key, set())
                    for c in held:
                        hit = reach(c) & readers
                        if hit:
                            out.setdefault(key, set()).update(hit)
                elif isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
                    sides = [list(_values(n.left)), list(_values(n.right))]
                    if any(_is_clock(c) for s in sides for c in s) and any(ast.unparse(c.func).endswith("timedelta") for s in sides for c in s):
                        out.setdefault(key, set())
        self._decaying = out
        return out

    def called_from(self, test: Path) -> set[str]:
        """The backend functions a file outside the package calls."""
        text = test.read_text(errors="ignore")
        if (test, text) in self._read:
            return self._read[test, text]
        tree = ast.parse(text)
        names = _imports(tree, test.stem, False)
        own = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        own |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        own |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.arguments) for a in (*n.posonlyargs, *n.args, *n.kwonlyargs)}
        self._read[test, text] = set().union(*(self.reached(c, test.stem, names, None, own - set(names)) for c in ast.walk(tree) if isinstance(c, ast.Call)), set())
        return self._read[test, text]
