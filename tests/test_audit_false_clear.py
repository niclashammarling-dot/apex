"""The false-clear review (2026-12-16; guard-return list of 2026-12-08, form ruled that day: "bygg A, B och D i den här
formen"). A check that returned before it evaluated read as clean in the pyramid. Now:
  A  a tracked file it reads is gone      -> WARNING "did not evaluate" (require_source, or inline)
  B  nothing was due to judge             -> `idle` in the published state, its own pyramid state, never clean
  D  evaluated and found nothing          -> `return  # clean: <why>`, the only bare return the guard accepts
The guard below refuses a new bare return in any checkNN function. Vault note:
raw/notes/2026-12/2026-12-08-apex-check-guard-returns-list.md."""
import ast
import re
from datetime import date
from pathlib import Path

import pytest

AUDIT = Path(__file__).resolve().parent.parent / "audit"

# A call in the statement before the return that records a state.
RECORDS = {"flag", "nothing_to_judge", "skip"}
# A helper in the `if` test that records a state itself before it returns False or None.
RECORDING_GUARDS = {"require_data_file", "require_source", "run_tool", "_roster", "_c17_35_session_day"}


def _calls(node) -> set[str]:
    out = set()
    for c in ast.walk(node):
        if isinstance(c, ast.Call):
            if isinstance(c.func, ast.Name):
                out.add(c.func.id)
            elif isinstance(c.func, ast.Attribute):
                out.add(c.func.attr)
                if isinstance(c.func.value, ast.Name) and c.func.value.id == "skipped":
                    out.add("skip")             # skipped.append(...)
    return out


def bare_returns(src: str) -> list[tuple[str, int]]:
    """(function, line) for each `return` in a checkNN function that records no state before it."""
    lines, tree, out = src.splitlines(), ast.parse(src), []
    for fn in ast.walk(tree):
        if not (isinstance(fn, ast.FunctionDef) and re.fullmatch(r"check\d+", fn.name)):
            continue
        guarded_vars = {t.id for a in ast.walk(fn) if isinstance(a, ast.Assign) and _calls(a.value) & RECORDING_GUARDS
                        for t in a.targets if isinstance(t, ast.Name)}

        def visit(body, test=None):
            for i, st in enumerate(body):
                if isinstance(st, ast.Return) and st.value is None:
                    prev = body[i - 1] if i else None
                    ok = ("# clean:" in lines[st.lineno - 1]
                          or (prev is not None and _calls(prev) & RECORDS)
                          or (test is not None and (_calls(test) & RECORDING_GUARDS
                                                    or {n.id for n in ast.walk(test) if isinstance(n, ast.Name)}
                                                    & guarded_vars)))
                    if not ok:
                        out.append((fn.name, st.lineno))
                if isinstance(st, (ast.FunctionDef, ast.ClassDef)):
                    continue
                for fld in ("body", "orelse", "finalbody"):
                    sub = getattr(st, fld, None)
                    if isinstance(sub, list) and sub:
                        visit(sub, st.test if isinstance(st, (ast.If, ast.While)) and fld == "body" else None)
                for h in getattr(st, "handlers", []) or []:
                    visit(h.body)
        visit(fn.body)
    return out


def test_no_check_returns_without_recording_a_state():
    hits = {f.name: bare_returns(f.read_text()) for f in sorted(AUDIT.glob("checks_*.py"))}
    hits = {k: v for k, v in hits.items() if v}
    assert not hits, ("a bare return in a check reads as clean: flag a WARNING (blind), call nothing_to_judge "
                      f"(nothing due), or mark `return  # clean: <why>` (evaluated, found nothing): {hits}")


def test_the_guard_catches_a_bare_return_and_accepts_the_three_forms():
    src = '''
def check1():
    if not path.exists():
        return
def check2():
    if not require_source(2, "n", path):
        return
    if x is None:
        nothing_to_judge(2, "n", "w", "why")
        return
    if not hits:
        return  # clean: nothing found
def check3():
    try:
        t = parse()
    except SyntaxError:
        return
'''
    assert bare_returns(src) == [("check1", 4), ("check3", 17)]


@pytest.fixture
def core(monkeypatch, tmp_path):
    from audit import _audit_core as c
    monkeypatch.setattr(c, "REPO", tmp_path)
    monkeypatch.setattr(c, "findings", [])
    monkeypatch.setattr(c, "skipped", [])
    monkeypatch.setattr(c, "idle", [])
    monkeypatch.setattr(c, "triggered", set())
    return c


def test_require_source_warns_that_the_check_did_not_evaluate(core, tmp_path):
    present = tmp_path / "a.py"
    present.write_text("x = 1\n")
    assert core.require_source(3, "n", present) is True and core.findings == []
    assert core.require_source(3, "n", tmp_path / "gone.py") is False
    (num, name, sev, where, text), = core.findings
    assert (num, sev, where) == (3, "WARNING", "gone.py") and "did not evaluate" in text


def test_check60_without_its_function_is_a_warning_not_clean(core, monkeypatch, tmp_path):
    from audit import checks_code as cc
    monkeypatch.setattr(cc, "REPO", tmp_path)
    monkeypatch.setattr(cc, "flag", core.flag)
    monkeypatch.setattr(cc, "require_source", core.require_source)
    f = tmp_path / "backend/gate/l5_positioning.py"
    f.parent.mkdir(parents=True)
    f.write_text("def evaluate_renamed():\n    pass\n")
    cc.check60()
    assert [(x[0], x[2]) for x in core.findings] == [(60, "WARNING")]
    assert "no function named evaluate" in core.findings[0][4]
    core.findings.clear()
    f.unlink()
    cc.check60()
    assert [(x[0], x[2]) for x in core.findings] == [(60, "WARNING")]     # file gone: blind, said


def test_a_holiday_is_idle_for_check17_and_35_and_a_session_day_runs(core, monkeypatch):
    from audit import checks_data as cd
    monkeypatch.setattr(cd, "flag", core.flag)
    monkeypatch.setattr(cd, "nothing_to_judge", core.nothing_to_judge)
    assert cd._c17_35_session_day(date(2027, 1, 18), 17, "Sentiment cache freshness") is False   # MLK day, a Monday
    assert cd._c17_35_session_day(date(2026, 12, 19), 35, "PCR collection freshness") is False   # Saturday
    assert [x[0] for x in core.idle] == [17, 35] and core.findings == []
    assert cd._c17_35_session_day(date(2026, 12, 16), 17, "Sentiment cache freshness") is True


def test_idle_is_published_and_the_pyramid_never_reads_it_as_clean(core, monkeypatch, tmp_path):
    import json
    from audit import mechanical_checks as mc
    from audit import question_map as qm
    monkeypatch.setattr(mc, "idle", core.idle)
    monkeypatch.setattr(mc, "findings", core.findings)
    monkeypatch.setattr(mc, "skipped", core.skipped)
    monkeypatch.setattr(mc, "_git_stdout_or_raise", lambda argv: "abc1234\n")
    core.nothing_to_judge(90, "L6 REVIEW output after the prompt change", "w", "no prompt change started yet")
    out = tmp_path / "state.json"
    mc.emit_state(out)
    state = json.loads(out.read_text())
    assert state["idle"] == [[90, "L6 REVIEW output after the prompt change", "w", "no prompt change started yet"]]
    states = qm.check_states(state, [90])
    assert states == {"CHECK-90": "idle"} and not qm.answered("CHECK-90", "idle")


@pytest.mark.parametrize("module, fn", [
    ("checks_code", "check3"), ("checks_code", "check12"), ("checks_code", "check59"), ("checks_code", "check62"),
    ("checks_code", "check76"), ("checks_config", "check4"), ("checks_config", "check9"),
])
def test_a_check_whose_source_is_gone_warns_it_did_not_evaluate(core, monkeypatch, tmp_path, module, fn):
    # Class A: before 2026-12-16 each of these returned bare on a missing tracked file and read as clean.
    import importlib
    mod = importlib.import_module(f"audit.{module}")
    monkeypatch.setattr(mod, "REPO", tmp_path)
    getattr(mod, fn)()
    num = int(fn[5:])
    assert core.findings and {(f[0], f[2]) for f in core.findings} == {(num, "WARNING")}
    assert all("did not evaluate" in f[4] for f in core.findings)


def test_check64_with_one_sector_per_date_warns_and_an_empty_window_is_idle(core, monkeypatch, tmp_path):
    import sqlite3
    from datetime import date, timedelta
    from audit import checks_gate as cg
    monkeypatch.setattr(cg, "REPO", tmp_path)
    (tmp_path / "data").mkdir()
    db = tmp_path / "data/apex.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE sector_posterior_history (date TEXT, sector TEXT, posterior REAL)")
    con.commit()
    con.close()
    cg.check64()
    assert core.findings == [] and [x[0] for x in core.idle] == [64]       # nothing due: idle, not clean
    con = sqlite3.connect(db)
    for i in range(5):
        con.execute("INSERT INTO sector_posterior_history VALUES (?, 'Energy', 0.5)",
                    ((date.today() - timedelta(days=i)).isoformat(),))
    con.commit()
    con.close()
    cg.check64()
    assert [(f[0], f[2]) for f in core.findings] == [(64, "WARNING")] and "one-sector writer" in core.findings[0][4]


# ── The registry and the layer map (2026-12-16, Niclas: "Detta måste redas ut för att kartan ska vara ärlig";
#    "ja gör a": one CHECKS.md parser every reader imports; AST rules as tests, not a periodic audit) ──────────

REPO = AUDIT.parent
STATE_CALLS = {"flag", "nothing_to_judge", "require_source", "require_data_file", "run_tool"}


def wrong_numbers(src: str) -> list[tuple[str, int, str]]:
    """(function, line, first argument) for each state call inside checkNN whose number is not NN."""
    out = []
    for fn in ast.walk(ast.parse(src)):
        if isinstance(fn, ast.FunctionDef) and re.fullmatch(r"check\d+", fn.name):
            n = int(fn.name[5:])
            for c in ast.walk(fn):
                if (isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in STATE_CALLS and c.args
                        and not (isinstance(c.args[0], ast.Constant) and c.args[0].value == n)):
                    out.append((fn.name, c.lineno, ast.unparse(c.args[0])))
    return out


def test_every_state_call_in_a_check_carries_its_own_number():
    bad = [(f.name, *w) for f in sorted(AUDIT.glob("checks_*.py")) for w in wrong_numbers(f.read_text())]
    assert not bad, f"a finding or state filed under another check's number: {bad}"


def test_a_state_call_under_another_number_is_caught():
    src = "def check12():\n    flag(13, 'x', 'WARNING', 'f', 'y')\n    nothing_to_judge(12, 'x', 'f', 'r')\n"
    assert wrong_numbers(src) == [("check12", 2, "13")]


def _sections():
    from audit._audit_core import registry_sections
    return registry_sections((AUDIT / "CHECKS.md").read_text())


def test_every_executed_check_has_an_active_row_and_every_active_row_runs():
    import audit.mechanical_checks as mc
    executed = set(mc._executed_checks())
    active = {int(c[1]) for c in _sections()["active"]}
    assert executed - active == set(), f"checks that run with no active CHECKS.md row: {sorted(executed - active)}"
    assert active - executed == set(), f"active rows no run() calls (retire or move to Pending): {sorted(active - executed)}"
    pending = {int(c[1]) for c in _sections()["pending"]}
    assert not pending & executed, f"a Pending number is already a running check: {sorted(pending & executed)}"


def test_every_active_check_is_placed_in_a_layer_by_name():
    from audit import question_map as qm
    text = (REPO / "audit/QUESTIONS.md").read_text()
    named = {int(n) for n in re.findall(r"CHECK-(\d+)", text.split("## Layers")[1].split("\n## ")[0])}
    unplaced = sorted({int(c[1]) for c in _sections()["active"]} - named)
    assert not unplaced, f"active checks placed in no layer (name them in QUESTIONS.md § Layers): {unplaced}"
    assert set(qm.check_ids((AUDIT / "CHECKS.md").read_text())) == {int(c[1]) for c in _sections()["active"]}


def test_the_parser_keeps_pending_out_of_the_active_readers():
    """Founding case 2026-12-16: Pending 64 (lr_ticker_balance) sat above "## Retired", so question_map read it
    active, and `_registry_names` named the built CHECK 64's findings after it."""
    from audit._audit_core import registry_sections, RegistryUnreadable
    from audit import question_map as qm
    doc = ("| # | Name |\n|---|---|\n| 64 | bayes_margin drift | a | b | c | — | — |  |\n"
           "## Pending Checks\n| 64 | lr_ticker_balance | 2026-07-01 | t | d |\n| 72 | contract | x | y | z | — | — |  |\n"
           "## Retired Checks\n| 23 | wiring | a | b | c | d |\n")
    s = registry_sections(doc)
    assert [c[1] for c in s["active"]] == ["64"] and [c[1] for c in s["pending"]] == ["64", "72"]
    assert qm.check_ids(doc) == [64]
    with pytest.raises(RegistryUnreadable):
        registry_sections(doc.replace("## Pending Checks", "## Pending"))
    import audit.mechanical_checks as mc
    assert mc._registry_names()[64] == "bayes_margin drift"
