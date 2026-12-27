"""
Handled-exception census and CHECK 108 (INDEX "APEX handled-exception census", built 2026-12-18): the serving process
counts exceptions handled inside backend/ per site and New York day; CHECK 108 reads the counts against
audit/exception_register.json (unregistered → WARNING, fault → CRITICAL, no rows in 7 days → WARNING).
"""
import json
from datetime import datetime, timezone

import pytest

from backend import exception_census as ec


@pytest.fixture
def census():
    ec.take()
    assert ec.start()
    yield
    ec.stop()
    ec.take()


def _catch_in(filename: str):
    src = "def site():\n    try:\n        {}['missing']\n    except KeyError:\n        return 'default'\n"
    ns: dict = {}
    exec(compile(src, filename, "exec"), ns)
    return ns["site"]


def test_a_catch_inside_backend_is_counted_and_one_outside_is_not(census):
    inside = _catch_in(ec.BACKEND + "planted_site.py")
    outside = _catch_in(ec.REPO + "tests/planted_site.py")
    backtest = _catch_in(ec.BACKEND + "backtest/planted_site.py")
    for _ in range(3):
        inside()
    outside()
    backtest()
    got = ec.take()
    assert got == {("backend/planted_site.py", "site", "KeyError"): 3}


def test_stop_frees_the_tool_and_counts_nothing_after():
    ec.take()
    assert ec.start()
    ec.stop()
    _catch_in(ec.BACKEND + "planted_site.py")()
    assert ec.take() == {}
    assert ec.start()      # the tool id was freed: it starts again
    ec.stop()


def test_flush_adds_to_the_day_and_a_failed_write_keeps_the_counts(monkeypatch):
    from backend import db
    db.init_db()
    ec.take()
    now = datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc)          # 22:00 ET on 12-17
    with ec._lock:
        ec._counts[("backend/x.py", "f", "KeyError")] += 2
    assert ec.flush(now) == 1
    with ec._lock:
        ec._counts[("backend/x.py", "f", "KeyError")] += 5
    ec.flush(now)
    rows = db.exception_census_rows("2026-12-17")
    assert [(r["day"], r["site"], r["qualname"], r["exc_type"], r["n"]) for r in rows] == \
        [("2026-12-17", "backend/x.py", "f", "KeyError", 7)]
    with ec._lock:
        ec._counts[("backend/x.py", "f", "KeyError")] += 1
    monkeypatch.setattr(db, "add_exception_counts", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    assert ec.flush(now) == 0
    assert ec.take() == {("backend/x.py", "f", "KeyError"): 1}          # kept for the next flush


# ── CHECK 108 ────────────────────────────────────────────────────────────────

def _run108(monkeypatch, rows, sites, today="2026-12-18", tmp_path=None):
    from audit import _audit_core as core
    from audit import checks_code as cc
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    reg = tmp_path / "register.json"
    reg.write_text(json.dumps({"sites": sites}))
    cc.check108(rows=rows, register=reg, today=today)
    return [(f[2], f[3], f[4]) for f in core.findings if f[0] == 108]


def _row(site, qual, typ, n, day="2026-12-17"):
    return {"day": day, "site": site, "qualname": qual, "exc_type": typ, "n": n}


def test_an_unregistered_site_that_fired_warns_a_fault_is_critical_expected_is_info(monkeypatch, tmp_path):
    rows = [_row("backend/db.py", "_add_column_if_missing", "OperationalError", 40),
            _row("backend/sector_caps.py", "compute_dynamic_caps", "Exception", 2),
            _row("backend/wallet.py", "_batch_prices", "RuntimeError", 1)]
    sites = {"backend/db.py:_add_column_if_missing:OperationalError": {"treatment": "expected", "why": "probe"},
             "backend/sector_caps.py:compute_dynamic_caps:Exception": {"treatment": "fault", "why": "planted"}}
    out = _run108(monkeypatch, rows, sites, tmp_path=tmp_path)
    sev = {(s, w) for s, w, _ in out}
    assert ("CRITICAL", "backend/sector_caps.py") in sev
    assert ("WARNING", "backend/wallet.py") in sev
    assert any(s == "INFO" and "40 expected" in m for s, _, m in out)
    assert not any(s != "INFO" and w == "backend/db.py" for s, w, _ in out)


def test_no_rows_in_seven_days_warns_that_the_census_is_not_running(monkeypatch, tmp_path):
    old = [_row("backend/db.py", "_add_column_if_missing", "OperationalError", 40, day="2026-12-01")]
    out = _run108(monkeypatch, old, {}, tmp_path=tmp_path)
    assert any(s == "WARNING" and "not running" in m for s, _, m in out)


def test_a_registered_function_gone_from_its_file_is_info(monkeypatch, tmp_path):
    rows = [_row("backend/db.py", "_add_column_if_missing", "OperationalError", 1)]
    sites = {"backend/db.py:_add_column_if_missing:OperationalError": {"treatment": "expected"},
             "backend/db.py:no_such_function:KeyError": {"treatment": "expected"}}
    out = _run108(monkeypatch, rows, sites, tmp_path=tmp_path)
    assert any(s == "INFO" and "no_such_function is gone" in m for s, _, m in out)


def test_what_fired_in_code_that_has_been_taken_out_has_nothing_left_to_read(monkeypatch, tmp_path):
    """2026-12-26: 134 timeouts of a feed reader removed the day before stood as a WARNING for the rest of its week, its register row gone with it."""
    rows = [_row("backend/sentiment/sentiment_prefetch.py", "_fetch_rss_feed", "ReadTimeout", 134), _row("backend/db.py", "no_such_function", "KeyError", 2), _row("backend/wallet.py", "_batch_prices", "RuntimeError", 1)]
    out = _run108(monkeypatch, rows, {}, tmp_path=tmp_path)
    assert [(s, w) for s, w, _ in out] == [("INFO", "backend/sentiment/sentiment_prefetch.py"), ("INFO", "backend/db.py"), ("WARNING", "backend/wallet.py")]
    assert "its file is gone" in out[0][2] and "function no_such_function is gone" in out[1][2]


def test_an_unreadable_register_did_not_evaluate(monkeypatch, tmp_path):
    from audit import _audit_core as core
    from audit import checks_code as cc
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    bad = tmp_path / "r.json"
    bad.write_text("{not json")
    cc.check108(rows=[], register=bad, today="2026-12-18")
    assert any(f[2] == "WARNING" and "did not evaluate" in f[4] for f in core.findings if f[0] == 108)


def test_the_real_register_names_live_functions_and_the_serving_start_runs_the_census(monkeypatch, tmp_path):
    from audit import _audit_core as core
    from audit import checks_code as cc
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    rows = [_row("backend/db_schema.py", "_add_column_if_missing", "OperationalError", 1)]
    cc.check108(rows=rows, register=cc.EXCEPTION_REGISTER, today="2026-12-18")
    assert not [f for f in core.findings if f[0] == 108 and "gone" in f[4]]
    import ast
    main = (ec.REPO and __import__("pathlib").Path(ec.REPO) / "backend" / "main.py").read_text()
    serving = main[main.index("# Handled-exception census"):main.index("    yield\n")]
    assert "exception_census.start()" in serving and "start_scheduler()" in serving
    sched = (__import__("pathlib").Path(ec.REPO) / "backend" / "scheduler.py").read_text()
    body = sched[sched.index("def start_scheduler()"):]
    nxt = body.find("\ndef ", 1)
    assert 'id="exception_census_flush"' in (body if nxt < 0 else body[:nxt])
    ast.parse(main)


def test_the_ops_endpoint_sums_per_site_with_the_register_treatment_unregistered_first(monkeypatch):
    from backend import db
    from backend.routers import signals_router as sr
    db.init_db()
    today = datetime.now(timezone.utc)
    day = ec._ny_day(today)
    db.add_exception_counts(day, [("backend/db_schema.py", "_add_column_if_missing", "OperationalError", 9),
                                  ("backend/wallet.py", "_batch_prices", "RuntimeError", 1),
                                  ("backend/db.py", "_ticker_gate_fails", "KeyError", 3)])               # counted before the function moved to db_gate.py
    out = sr.get_exception_census(days=7)
    moved = next(s for s in out["sites"] if s["site"] == "backend/db.py")
    assert (moved["treatment"], moved["why"]) == ("gone", "function _ticker_gate_fails is gone from backend/db.py") and moved is out["sites"][-1]
    mine = [(s["site"], s["treatment"], s["n"]) for s in out["sites"] if s["site"] in ("backend/wallet.py", "backend/db_schema.py")]
    assert mine == [("backend/wallet.py", "unregistered", 1), ("backend/db_schema.py", "expected", 9)]   # the test DB is shared
    treatments = [s["treatment"] for s in out["sites"]]
    assert treatments == sorted(treatments, key={"fault": 0, "unregistered": 1, "expected": 2, "gone": 3}.get)


def test_a_site_is_gone_with_its_function_or_its_file_and_not_before(tmp_path):
    (tmp_path / "a.py").write_text("class C:\n    def f(self): ...\nasync def g(): ...\n")
    assert [ec.gone("a.py", q, tmp_path) for q in ("C.f", "g")] == [None, None]
    assert ec.gone("a.py", "h", tmp_path) == "function h is gone from a.py"
    assert ec.gone("b.py", "g", tmp_path) == "its file is gone or unreadable"


def test_the_probe_summary_splits_backend_from_library_counts():
    from collections import Counter
    from scripts import exception_census_probe as probe
    c = Counter({("/r/backend/db.py", 1, "f", "KeyError"): 3, ("/usr/lib/python3.12/pathlib.py", 1, "p", "AttributeError"): 10,
                 ("/r/audit/checks_code.py", 1, "c", "OSError"): 1})
    s = probe.summarise(c, repo="/r/")
    assert s["total"] == 14 and s["backend_total"] == 4
    assert s["by_site"] == {"backend/db.py:f:KeyError": 3, "audit/checks_code.py:c:OSError": 1}
    assert s["top_library"] == [["/usr/lib/python3.12/pathlib.py:p:AttributeError", 10]]



def test_ny_today_is_new_yorks_date():
    from audit.checks_code import _ny_today
    from zoneinfo import ZoneInfo
    assert _ny_today() == datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date().isoformat()


def test_the_callback_itself_filters_and_counts():
    """Called directly too: a sys.monitoring callback runs with monitoring off, so the call recorder cannot see it."""
    ec.take()
    code_in = compile("pass", ec.BACKEND + "direct.py", "exec")
    code_bt = compile("pass", ec.BACKEND + "backtest/direct.py", "exec")
    code_out = compile("pass", "/elsewhere/direct.py", "exec")
    for c in (code_in, code_in, code_bt, code_out):
        ec._handled(c, 0, ValueError("x"))
    assert ec.take() == {("backend/direct.py", "<module>", "ValueError"): 2}
