"""R010 ports (2026-11-29; 11-28 order item 9; R010, R158 b, R159 b): CHECKs 1, 2, 8 (a), 18 and 20 run mechanically.

Each has a planted positive control. CHECK 18's is a fixture tree holding a module deliberately without a reader
(R184 a, 2026-12-09); before that it was the fixer module, whose only reader was the disabled nightly-audit.yml
(R010: "a test where the check fires on it today").
"""
import inspect

import pytest

from audit import checks_code as cc


def _run(monkeypatch, fn, **kw):
    from audit import _audit_core as core
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cc, "flag", core.flag)
    fn(**kw)
    return [(f[0], f[2], f[3], f[4]) for f in core.findings], list(core.skipped)


def test_check1_fires_on_a_gate_write_without_finalize(monkeypatch):
    bad = "def _write_x(r):\n    insert_live_gate_result(r)\n"
    good = "def _write_live(r):\n    _finalize(r)\n    insert_live_gate_result({'a': r})\n"
    out, _ = _run(monkeypatch, cc.check1, sources={"backend/gate/x.py": bad, "backend/gate/y.py": good})
    warn = [o for o in out if o[1] == "WARNING"]
    assert len(warn) == 1 and warn[0][2] == "backend/gate/x.py:2" and warn[0][3].startswith("_write_x() writes a gate row")
    out, _ = _run(monkeypatch, cc.check1)                           # today's runners: both write through _finalize
    assert not [o for o in out if o[1] == "WARNING"] and any(o[3].startswith("2 gate-row insert") for o in out)


def test_check2_fires_on_an_unasserted_persistence_test(monkeypatch):
    planted = ("def test_x():\n    with patch('backend.db.insert_trade') as m, patch('a.b', side_effect=RuntimeError('x')):\n"
               "        assert run() is None\n")
    read = planted.replace("assert run() is None", "assert run() is None\n        m.assert_not_called()")
    out, _ = _run(monkeypatch, cc.check2, sources={"tests/test_a.py": planted, "tests/test_b.py": read})
    assert [(o[2], o[1]) for o in out if o[1] == "WARNING"] == [("tests/test_a.py::test_x", "WARNING")]
    out, _ = _run(monkeypatch, cc.check2)
    assert not [o for o in out if o[1] == "WARNING"]


def test_check8_baseline_new_and_gone(monkeypatch):
    src = ("def f():\n    try:\n        x()\n    except Exception:\n        return None\n"
           "def g():\n    try:\n        y()\n    except Exception as e:\n        logger.warning(e)\n")
    assert cc.silent_broad_excepts(src, "backend/z.py") == ["backend/z.py::f#1"]
    out, _ = _run(monkeypatch, cc.check8, sources={"backend/z.py": src}, baseline={"backend/z.py::old#1"})
    texts = [o[3] for o in out if o[1] == "WARNING"]
    assert texts == ["backend/z.py::f#1: a broad except that neither logs nor raises (not in the baseline)",
                     "backend/z.py::old#1 no longer found: drop the line (the baseline only shrinks)"]


def test_check8_a_handler_that_uses_its_exception_records_it_and_one_that_drops_it_is_silent():
    # 2026-12-16 (R159 b's money-path read): L5's `return {"error": True, "reason": f"... {e}"}` puts the cause on the
    # gate row, so it is not silent; binding the exception and dropping it still is.
    src = ("def f():\n    try:\n        x()\n    except Exception as e:\n        return {'error': True, 'reason': str(e)}\n"
           "def g():\n    try:\n        y()\n    except Exception as e:\n        return None\n")
    assert cc.silent_broad_excepts(src, "backend/z.py") == ["backend/z.py::g#1"]


def test_check8_today_matches_its_baseline(monkeypatch):
    out, skipped = _run(monkeypatch, cc.check8)
    assert not skipped and not [o for o in out if o[1] == "WARNING"]
    # 27 until R205 a retired drift_monitor (12-21), 26 until three of the page's routes said what they could not read (12-25),
    # 23 until the morning's news fetch went the same day
    assert any(o[3].startswith("21 silent broad except(s), baseline 21") for o in out)


def test_check8_without_its_baseline_is_skipped_by_name(monkeypatch, tmp_path):
    monkeypatch.setattr(cc, "CHECK8_BASELINE", tmp_path / "absent.txt")
    out, skipped = _run(monkeypatch, cc.check8)
    assert out == [] and skipped and skipped[0][0] == 8


def test_check20_fires_on_a_bare_gate_import(monkeypatch):
    out, _ = _run(monkeypatch, cc.check20, sources={"backend/a.py": "from gate.chain import x\nimport gate\nfrom backend.gate import y\n"})
    assert [o[2] for o in out if o[1] == "WARNING"] == ["backend/a.py:1", "backend/a.py:2"]
    out, _ = _run(monkeypatch, cc.check20)
    assert not [o for o in out if o[1] == "WARNING"]


def test_check18_fires_on_the_fixture_orphan_and_not_on_a_read_module(monkeypatch):
    # R184 a: the control is a module deliberately without a reader, in a tree CHECK 18 never scans on the real repo.
    fixture = cc.REPO / "tests" / "fixtures" / "check18_repo"
    assert cc.audit_orphans(fixture) == ["audit/deliberately_unread.py"]
    out, _ = _run(monkeypatch, cc.check18)
    assert not [o for o in out if o[1] == "WARNING"]                                 # the real repo: no orphan
    assert ".github/workflows/nightly-audit.yml" in cc.DISABLED_WORKFLOWS


def test_check18_a_path_named_in_a_bundle_scope_is_not_a_reader(tmp_path):
    """2026-12-09: CHECK 18's own scope named the fixer module by path, and the scope file counted as its reader. A
    scope is prose about the item; only a module reference there counts, as in tests/."""
    (tmp_path / "audit").mkdir()
    (tmp_path / "audit" / "lonely.py").write_text("x = 1\n")
    (tmp_path / "audit" / "bundle_scopes.py").write_text('BY_CHECK = {18: "retire audit/lonely.py"}\n')
    assert cc.audit_orphans(tmp_path) == ["audit/bundle_scopes.py", "audit/lonely.py"]
    (tmp_path / "audit" / "bundle_scopes.py").write_text("from audit import lonely\n")
    assert cc.audit_orphans(tmp_path) == ["audit/bundle_scopes.py"]
    (tmp_path / "audit" / "other.py").write_text("subprocess.run(['python', 'audit/lonely.py'])\n")  # a real caller
    (tmp_path / "audit" / "bundle_scopes.py").write_text("x = 1\n")
    assert "audit/lonely.py" not in cc.audit_orphans(tmp_path)


def test_the_ports_are_in_the_nightly_run_and_the_llm_files_are_gone():
    src = inspect.getsource(cc.run)
    assert all(f"check{n}()" in src for n in (1, 2, 8, 18, 20))
    assert not (cc.REPO / "audit" / "llm_checks.py").exists() and not (cc.REPO / "audit" / "verify_llm_findings.py").exists()
    wf = (cc.REPO / ".github" / "workflows" / "nightly-audit.yml").read_text()
    assert "llm_checks.py" not in wf and "verify_llm_findings.py" not in wf


@pytest.mark.parametrize("n", [19, 34])
def test_19_and_34_are_retired_rows(n):
    text = (cc.REPO / "audit" / "CHECKS.md").read_text()
    retired = text[text.index("## Retired Checks"):]
    assert f"\n| {n} |" in retired and f"\n| {n} |" not in text[:text.index("## Retired Checks")]


def test_the_report_counts_a_check_that_read_and_found_nothing_as_read(monkeypatch, tmp_path):
    """2026-12-23: 42 information lines a night, half of them a check saying what it had read (Niclas: "Dessutom många
    info checks"). A read check that finds something keeps its warning."""
    from audit import mechanical_checks as mc
    monkeypatch.setattr(mc, "REPORT", tmp_path / "report.md")
    monkeypatch.setattr(mc, "findings", [(100, "Split exit at Alpaca", "INFO", "x", "15 brackets, 0 splits"), (93, "Slippage", "INFO", "y", "median +0.02 %"),
                                         (105, "Gate cycle raised", "WARNING", "z", "1 raised")])
    monkeypatch.setattr(mc, "triggered", {100, 93, 105})
    monkeypatch.setattr(mc, "skipped", [])
    mc.write_report([])
    text = (tmp_path / "report.md").read_text()
    assert "2 issues: 0 critical, 1 warnings, 1 info, 0 suppressed — 1 check(s) read their data and found nothing" in text
    assert "| 100 Split exit at Alpaca | ✓ | READ |" in text and "| 93 Slippage | · | INFO |" in text and "| 105 Gate cycle raised | ⚠ | WARNING |" in text


def test_the_report_no_longer_announces_llm_checks(monkeypatch, tmp_path):
    """The form change ported the report's reader line: write_report wrote "*(LLM checks 1, 2, 7, 8 appended below by
    llm_checks.py)*" under every header, a promise nothing kept after 2026-06-27."""
    from audit import mechanical_checks as mc
    monkeypatch.setattr(mc, "REPORT", tmp_path / "report.md")
    monkeypatch.setattr(mc, "findings", [(1, "Result-dict sync hazard", "WARNING", "backend/gate/x.py:2", "planted")])
    monkeypatch.setattr(mc, "triggered", {1})
    monkeypatch.setattr(mc, "skipped", [(8, "General code health", "audit/check8_baseline.txt", "absent")])
    mc.write_report([(19, "Breakout volume floor integrity", 120)])
    text = (tmp_path / "report.md").read_text()
    assert "appended below" not in text and "llm_checks" not in text
    assert "1 issues: 0 critical, 1 warnings" in text and "| 1 Result-dict sync hazard | ⚠ | WARNING |" in text
    assert "| 8 General code health | ○ |" in text and "CHECK 19 (Breakout volume floor integrity) — 120 days" in text
