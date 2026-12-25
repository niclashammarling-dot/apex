"""audit/clock_calls.py: which backend function a call reaches, and which functions hold a clock value against something (CHECK 74).

Founding case, 2026-12-24: two test files with nothing but fixed prices in them were WARNINGs, since a dict's `.update(...)` was
read as RegimeBayes.update, which stamps a row, and `_draw(...) <` as `draw(...) <`, a function of another file.
"""
import ast

import pytest

from audit.clock_calls import Calls


def _tree(tmp_path, **files):
    for name, text in files.items():
        p = tmp_path / "backend" / (name.replace("__", "/") + ".py")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return Calls(tmp_path)


CAL = ("from datetime import datetime\n"
       "def today():\n    return datetime.now(NY).date()\n"
       "def held_since(ts):\n    return between(ts, today())\n")


def test_the_founding_case_a_dicts_update_and_another_files_draw(tmp_path):
    files = dict(regime="from datetime import datetime\nclass RegimeBayes:\n    def update(self, row):\n        self.at = datetime.now(UTC)\n",
                 target="def _rows(d):\n    d.update(a=1)\n    return d\ndef draw(t, day):\n    return _rows({})[t]\n",
                 path="def _draw(t, day):\n    return hash((t, day)) % 1\ndef sells(t, day):\n    return _draw(t, day) < 0.5\n")
    calls = _tree(tmp_path, **files)
    assert calls.clock_readers() == {"backend.regime.RegimeBayes.update"}          # nobody who only fills a dict
    assert calls.decaying() == {}
    files["path"] = files["path"].replace("hash((t, day)) % 1", "RegimeBayes().age(t)")       # control: the draw reads the clock after all
    files["regime"] += "    def age(self, t):\n        return datetime.now(UTC) - self.at\n"
    assert _tree(tmp_path, **files).decaying() == {"backend.path.sells": {"backend.path._draw"}}


def test_a_read_two_files_away_is_followed_by_the_imports(tmp_path):
    calls = _tree(tmp_path, cal=CAL, book="from backend import cal as c\ndef stops(t, most):\n    return c.held_since(t) >= most\n",
                  other="def held_since(ts):\n    return 3\ndef stops(t, most):\n    return held_since(t) >= most\n")
    assert calls.decaying() == {"backend.book.stops": {"backend.cal.held_since"}}             # the other file's own function of the same name reads none


@pytest.mark.parametrize("body, holds", [
    ("return date.today() > d", True), ("return d <= datetime.now(UTC).date()", True), ("return (datetime.now(UTC) - d).days >= 5", True),
    ("return datetime.now(UTC) - timedelta(days=3)", True), ("return int((datetime.now(UTC) - d).total_seconds()) > 60", True),
    ("return date.today() == d", False), ("return {'at': datetime.now(UTC)}", False), ("return summary()['open'] >= d", False),
    ("return datetime(2026, 1, 2) > d", False)])
def test_what_counts_as_held_against_the_clock(tmp_path, body, holds):
    calls = _tree(tmp_path, m=f"def summary():\n    return {{'open': 1, 'at': date.today()}}\ndef f(d):\n    {body}\n")
    assert ("backend.m.f" in calls.decaying()) is holds


def _reach(calls, code, **ctx):
    call = next(n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Call))
    return calls.reached(call, "backend.m", calls.names["backend.m"], **ctx)


def test_what_a_call_reaches(tmp_path):
    calls = _tree(tmp_path, m="import numpy as np\nfrom backend import n as other\nfrom backend.n import f as g\n"
                              "class A:\n    def go(self):\n        return self.step()\n    def step(self):\n        return 1\n"
                              "def outer(page):\n    def inner():\n        return 1\n    return inner() + page()\n",
                  n="from backend import deep\ndef f():\n    return 1\ndef page():\n    return 1\ndef mean():\n    return 1\nclass B:\n    def step(self):\n        return 2\n",
                  deep="def pick():\n    return 1\n")
    assert _reach(calls, "g()") == _reach(calls, "other.f()") == {"backend.n.f"}
    assert _reach(calls, "other.deep.pick()") == {"backend.deep.pick"}             # through the other file's own alias
    assert _reach(calls, "np.mean()") == set()                                     # a library's, though a function here has the name
    assert _reach(calls, "self.step()", cls="backend.m.A") == {"backend.m.A.step"}
    assert _reach(calls, "thing.step()") == {"backend.m.A.step", "backend.n.B.step"}          # an object nobody knows: every one of the name
    assert _reach(calls, "thing.append(1)") == _reach(calls, "len(x)") == _reach(calls, "f()()") == set()
    assert _reach(calls, "page()", own={"page"}) == set() and _reach(calls, "page()") == {"backend.n.page"}
    outer = calls.functions["backend.m.outer"]
    assert calls.reached(ast.parse("inner()").body[0].value, "backend.m", {}, None, outer["own"], outer["inside"]) == {"backend.m.outer.inner"}


def test_a_test_files_calls_by_its_own_imports(tmp_path):
    calls = _tree(tmp_path, cal=CAL, book="from backend.cal import held_since\ndef stops(t, most):\n    return held_since(t) >= most\ndef free():\n    return 1\n")
    t = tmp_path / "test_x.py"
    t.write_text("from backend import book\ndef stops():\n    return 1\ndef test_a(run):\n    run()\n    stops()\n    book.free()\n")
    assert calls.called_from(t) == {"backend.book.free"}                            # its own stops, and a fixture's run, are not ours
    t.write_text("import backend.book as b\ndef test_a():\n    b.stops('2026-01-02', 5)\n")
    assert calls.called_from(t) & calls.decaying().keys() == {"backend.book.stops"}


def test_a_file_that_does_not_parse_and_a_relative_import(tmp_path):
    calls = _tree(tmp_path, cal=CAL, pkg____init__="", pkg__a="from ..cal import today\nfrom . import b\ndef old(d):\n    return today() > d or b.f()\n",
                  pkg__b="def f():\n    return 1\n", broken="def (:\n")
    assert calls.decaying() == {"backend.pkg.a.old": {"backend.cal.today"}}
    assert _reach_in(calls, "backend.pkg.a", "b.f()") == {"backend.pkg.b.f"}


def _reach_in(calls, module, code):
    return calls.reached(ast.parse(code).body[0].value, module, calls.names[module])


def test_the_real_code_holds_the_known_ones_and_not_the_two_of_12_24():
    from audit._audit_core import REPO
    held = Calls(REPO).decaying()
    assert held["backend.live_trades_tracker.check_live_exits"] == {"backend.live_trades_tracker._trading_days_since"}
    assert "backend.wallet._catch_up" in held                                       # `(now - since).total_seconds() / 60 <= gap`: unseen until 2026-12-25
    assert not {k for k in held if k.startswith("backend.backtest.") and k.rsplit(".", 1)[-1] in ("sells_the_same_day", "simple_book", "turns_away")}
