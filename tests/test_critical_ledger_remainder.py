"""The CRITICAL ledger remainder (2026-11-29; R119, R160 a): runtime alert classes, the runtime record and its nightly
fold, reference checks on dispose, CHECK 104 (undisposed at Monday's open) and the card's endpoint.

Controls: an unclassed _dispatch caller fails the class test and is recorded as ledger at runtime; CHECK 71's
disposition (dated 2026-12-05 against an entry that R137 a parked) is refused by the dated check; an item first seen
on a Friday and undisposed is CRITICAL at Monday's open, one first seen on Saturday is not.
"""
import ast
import json
from pathlib import Path

import pytest

from audit import critical_ledger as cl
from backend import alerts

REPO = Path(__file__).resolve().parent.parent


def _dispatch_callers() -> set[str]:
    out = set()
    for d in ("backend", "audit", "scripts"):
        for p in (REPO / d).rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8"))

            rel = p.relative_to(REPO).as_posix()

            def walk(node, fn, rel=rel):
                for ch in ast.iter_child_nodes(node):
                    f = ch.name if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
                    if isinstance(ch, ast.Call):
                        c = ch.func
                        name = c.id if isinstance(c, ast.Name) else c.attr if isinstance(c, ast.Attribute) else ""
                        if name == "_dispatch" and fn:
                            out.add(f"{rel}:{fn}")
                    walk(ch, f, rel)
            walk(tree, None)
    return out


def test_every_dispatch_caller_has_a_class_and_no_row_is_stale():
    callers = _dispatch_callers()
    assert callers - set(alerts.ALERT_CLASSES) == set(), "an alert without a class (R160 a): add its row"
    assert set(alerts.ALERT_CLASSES) - callers == set(), "a class row whose caller no longer dispatches: drop it"
    assert set(alerts.ALERT_CLASSES.values()) <= {"ledger", "event", "cycle"}


@pytest.fixture
def record(tmp_path, monkeypatch):
    f = tmp_path / "runtime.jsonl"
    monkeypatch.setattr(alerts, "RUNTIME_CRITICALS", f)
    monkeypatch.setattr(alerts, "_cfg", lambda: {"slack_url": "", "email_to": "", "smtp_user": "", "smtp_pass": ""})
    return f


def test_a_ledger_alert_is_recorded_and_an_event_is_not(record):
    alerts.alert_position_untracked("ZZZ")
    alerts.alert_daily_loss_cap(520.0, 500.0)
    lines = [json.loads(x) for x in record.read_text().splitlines()]
    assert [(r["alert"], r["subject"]) for r in lines] == [("backend/alerts.py:alert_position_untracked", "ZZZ")]


def test_an_unclassed_caller_is_recorded_as_ledger(record):
    def some_new_alert():
        alerts._dispatch("[APEX] Something new — XYZ", "body")
    some_new_alert()
    r = json.loads(record.read_text().splitlines()[0])
    assert r["alert"].endswith(":some_new_alert") and r["subject"] == "XYZ"


def test_runtime_findings_fold_by_new_york_night_and_report_bad_lines(tmp_path):
    f = tmp_path / "rt.jsonl"
    f.write_text("\n".join([
        json.dumps({"at": "2026-11-30T15:00:00+00:00", "alert": "backend/alerts.py:alert_gate_blocked", "subject": "", "title": "Gate Blocked"}),
        json.dumps({"at": "2026-11-30T16:00:00+00:00", "alert": "backend/alerts.py:alert_gate_blocked", "subject": "", "title": "Gate Blocked again"}),
        json.dumps({"at": "2026-12-01T03:00:00+00:00", "alert": "backend/alerts.py:alert_position_untracked", "subject": "ZZZ", "title": "x"}),
        "not json"]) + "\n")
    rows = cl.runtime_findings("2026-11-30", f)
    assert ("runtime", "alert_gate_blocked", "CRITICAL", "backend/alerts.py:alert_gate_blocked:", "Gate Blocked again") in rows
    assert ("backend/alerts.py:alert_position_untracked:ZZZ") in {r[3] for r in rows}      # 03:00 UTC is 11-30 in New York
    assert any(r[1] == "unreadable runtime line" for r in rows)
    assert cl.runtime_findings("2026-11-30", tmp_path / "absent") == []


def test_update_opens_runtime_episodes_and_skips_check_104(tmp_path):
    led_path = tmp_path / "led.json"
    rows = [("runtime", "alert_gate_blocked", "CRITICAL", "backend/alerts.py:alert_gate_blocked:", "Gate Blocked"),
            (cl.SELF_CHECK, "CRITICAL undisposed at Monday's open", "CRITICAL", "81|x|2026-11-17", "late")]
    led = cl.update(rows, "2026-11-30", led_path)
    assert list(led["items"]) == ["runtime|backend/alerts.py:alert_gate_blocked:|2026-11-30"]


def _led(items: dict) -> dict:
    return {"items": items, "disposed": []}


def test_undisposed_at_open_reads_the_last_friday():
    led = _led({"a|x|2026-11-27": {"first_seen": "2026-11-27", "nights": ["2026-11-27"], "cleared": None, "disposition": None},
                "b|x|2026-11-28": {"first_seen": "2026-11-28", "nights": ["2026-11-28"], "cleared": None, "disposition": None},
                "c|x|2026-11-20": {"first_seen": "2026-11-20", "nights": ["2026-11-20"], "cleared": "2026-11-23",
                                   "disposition": {"action": "fixed", "ref": "abc", "date": None, "disposed_on": "2026-11-21"}}})
    assert [it["key"] for it in cl.undisposed_at_open(led, "2026-11-30")] == ["a|x|2026-11-27"]
    assert cl.undisposed_at_open(led, "2026-11-27") == []          # Friday's own run reads the Friday before


FAKE_ENTRIES = '''
import re
def section_entries(text, heading):
    m = re.search(r"^## " + re.escape(heading) + r"[^\\n]*\\n(.*?)(?=^## |\\Z)", text, re.S | re.M)
    return [ln for ln in m.group(1).split("\\n") if ln.startswith("- ")] if m else None
def open_text(entry, root=None):
    return entry
def bracket_spans(line):
    return re.findall(r"\\[[^\\]]*\\]", line)
'''


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "Vault" / "scripts").mkdir(parents=True)
    (tmp_path / "Vault" / "scripts" / "entries.py").write_text(FAKE_ENTRIES)
    (tmp_path / "wiki" / "_index").mkdir(parents=True)
    (tmp_path / "wiki" / "_index" / "INDEX.md").write_text(
        "## Pending Commitments\n\n"
        "- **APEX entry floor on P&L: the card (scope)** `[gate: parked by R137 a]`\n"
        "- **APEX M4 reset path: a Settings button** `[ready: APEX Saturday 2026-12-05; review 2026-12-05]`\n\n## Pending Review\n")
    (tmp_path / "raw" / "notes").mkdir(parents=True)
    (tmp_path / "raw" / "notes" / "n.md").write_text("x")
    return tmp_path


def test_check_ref_by_action(vault):
    T = "2026-11-29"
    assert cl.check_ref("fixed", "f1919a7 (register dates)", None, T) is None                   # on origin/master
    assert "not" in cl.check_ref("fixed", "0000000 nothing", None, T)
    assert cl.check_ref("scoped", 'INDEX "APEX M4 reset path"', None, T, vault) is None
    assert cl.check_ref("scoped", "raw/notes/n.md", None, T, vault) is None
    assert cl.check_ref("scoped", "a sentence", None, T, vault).startswith("scoped needs")
    assert cl.check_ref("dated", 'INDEX "APEX M4 reset path"', "2026-12-05", T, vault) is None
    why = cl.check_ref("dated", "R125 a; INDEX \"APEX entry floor on P&L: the card\"", "2026-12-05", T, vault)
    assert why.startswith("the quoted INDEX entry carries no open tag with 2026-12-05")   # CHECK 71's disposition
    assert cl.check_ref("dated", 'INDEX "APEX M4 reset path"', "2026-11-01", T, vault).startswith("dated needs a date after")
    assert cl.check_ref("scoped", "x", None, T, vault / "none").startswith("skipped: no vault")


def test_dispose_refuses_a_bad_reference_and_records_a_good_one(tmp_path, vault):
    p = tmp_path / "led.json"
    p.write_text(json.dumps(_led({"71|t|2026-11-20": {"first_seen": "2026-11-20", "nights": ["2026-11-20"],
                                                     "cleared": None, "disposition": None}})))
    with pytest.raises(ValueError, match="reference refused"):
        cl.dispose("71|t|2026-11-20", "dated", 'INDEX "APEX entry floor on P&L: the card"', "2026-12-05",
                   today="2026-11-29", path=p, vault=vault)
    cl.dispose("71|t|2026-11-20", "scoped", 'INDEX "APEX entry floor on P&L"', today="2026-11-29", path=p, vault=vault)
    assert cl.load(p)["items"]["71|t|2026-11-20"]["disposition"]["action"] == "scoped"


def _run104(monkeypatch, **kw):
    from audit import _audit_core as core
    from audit import checks_code as cc
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cc, "flag", core.flag)
    cc.check104(**kw)
    return [(f[2], f[3], f[4]) for f in core.findings if f[0] == 104], list(core.skipped)


def test_check104_fires_on_an_item_past_its_bundle(monkeypatch, tmp_path):
    led = _led({"a|x|2026-11-27": {"first_seen": "2026-11-27", "nights": ["2026-11-27"], "cleared": None, "disposition": None}})
    out, _ = _run104(monkeypatch, led=led, today="2026-11-30")
    assert out[0][0] == "CRITICAL" and out[0][1] == "a|x|2026-11-27"
    assert out[-1] == ("INFO", "audit/state/critical_ledger.json", "1 open item(s), 1 past the bundle they reached")
    monkeypatch.setattr(cl, "LEDGER", tmp_path / "absent.json")
    out, skipped = _run104(monkeypatch)
    assert out == [] and skipped and skipped[0][0] == 104


def test_the_card_endpoint(monkeypatch, tmp_path):
    from fastapi import HTTPException

    from backend.routers.signals_router import get_critical_ledger
    monkeypatch.setattr(cl, "LEDGER", tmp_path / "absent.json")
    with pytest.raises(HTTPException) as e:
        get_critical_ledger()
    assert e.value.status_code == 503
    p = tmp_path / "led.json"
    p.write_text(json.dumps({"updated": "2026-11-27", "disposed": [], "items": {
        "a|x|2026-11-27": {"check": 81, "name": "n", "first_seen": "2026-11-27", "nights": [], "cleared": None, "disposition": None},
        "b|y|2026-11-20": {"check": 71, "name": "m", "first_seen": "2026-11-20", "nights": [], "cleared": "2026-11-23",
                           "disposition": {"action": "dated", "ref": "R125 a", "date": "2026-12-05", "disposed_on": "2026-11-21"}}}}))
    monkeypatch.setattr(cl, "LEDGER", p)
    monkeypatch.setattr(cl, "RUNTIME", tmp_path / "rt.jsonl")
    d = get_critical_ledger()
    assert [it["key"] for it in d["open"]] == ["a|x|2026-11-27"] and d["disposed_total"] == 1 and d["runtime_lines"] == 0


def test_tests_never_write_the_production_record():
    assert alerts.RUNTIME_CRITICALS.resolve().parent != (REPO / "audit" / "state").resolve()


def test_check104_warns_when_the_ledger_missed_its_night(monkeypatch):
    """6b (2026-12-07): written 12-02 and read at Monday 12-07's run, the 12-03 and 12-04 nights are missing."""
    out, _ = _run104(monkeypatch, led={**_led({}), "updated": "2026-12-02"}, today="2026-12-07")
    warn = [o for o in out if o[0] == "WARNING"]
    assert len(warn) == 1 and warn[0][2].startswith("the ledger was last written 2026-12-02, not on 2026-12-04")
    out, _ = _run104(monkeypatch, led={**_led({}), "updated": "2026-12-04"}, today="2026-12-07")
    assert not [o for o in out if o[0] == "WARNING"]                    # Friday's night, read on Monday: current
    out, _ = _run104(monkeypatch, led=_led({}), today="2026-12-07")
    warn = [o for o in out if o[0] == "WARNING"]
    assert len(warn) == 1 and warn[0][2].startswith("the ledger was last written never (no updated stamp)")


def test_save_is_atomic_on_a_failed_write(monkeypatch, tmp_path):
    p = tmp_path / "critical_ledger.json"
    cl.save({"items": {}, "disposed": [], "updated": "2026-12-04"}, p)
    before = p.read_bytes()
    # The text cannot be encoded, so the write fails after the file is opened: in place, that truncates the ledger.
    monkeypatch.setattr(cl.json, "dumps", lambda *a, **k: '{"updated": "\ud800"}')
    with pytest.raises(UnicodeEncodeError):
        cl.save({"items": {}, "disposed": [], "updated": "2026-12-07"}, p)
    assert p.read_bytes() == before and [q.name for q in tmp_path.iterdir()] == ["critical_ledger.json"]
