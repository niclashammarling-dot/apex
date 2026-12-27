"""
The weekend bundle (2026-10-10): the reader for every APEX fault that needs a
decision. Found the same day: WARNING findings and TODO comments had no reader
since the CI audit stopped on 06-27; a 06-25 TODO ("remove Atlas entirely")
surfaced only on 10-10.
"""
import json
import sqlite3
from datetime import datetime, timezone

import pytest

import audit.bundle as bundle


def _tree(tmp_path, files: dict[str, str]):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


class TestTodoMarkers:
    def test_structured_and_unstructured(self, tmp_path, monkeypatch):
        root = _tree(tmp_path, {
            "backend/a.py": "x = 1  # TODO(bundle 2026-10-10): move knobs into Settings — Tweaks panel is dead\n",
            "frontend/src/B.jsx": "{/* TODO: remove Atlas entirely — Terminal is the only design going forward */}\n",
            "audit/c.py": 'PROMPT = "(b) TODO/FIXME/HACK comments; "\n',   # a string, not a marker
        })
        monkeypatch.setattr(bundle, "REPO", root)
        items = {i["where"]: i for i in bundle.todo_items()}
        s = items["backend/a.py:1"]
        assert s["structured"] and s["written"] == "2026-10-10" and "move knobs into Settings" in s["text"]
        u = items["frontend/src/B.jsx:1"]
        assert not u["structured"] and "unstructured" in u["text"] and "remove Atlas" in u["text"]
        assert not any(w.startswith("audit/c.py") for w in items)


class TestScopes:
    def test_todo_scope_segment_is_parsed(self, tmp_path, monkeypatch):
        root = _tree(tmp_path, {"backend/a.py":
            "# TODO(bundle 2026-10-10): drop x — no reader — scope: delete the writer in db.py, suite\n"})
        monkeypatch.setattr(bundle, "REPO", root)
        t = bundle.todo_items()[0]
        assert t["scope"] == "delete the writer in db.py, suite"

    def test_finding_gets_its_check_scope_and_unknown_check_is_flagged(self):
        known = bundle._item("finding:39:WARNING:x", "findings", "WARNING", "x", "ADI")
        unknown = bundle._item("finding:9999:WARNING:x", "findings", "WARNING", "x", "?")
        assert "ADI" in bundle._scope_for(known)
        assert bundle._scope_for(unknown) is None

    @pytest.mark.parametrize("key, section", [
        ("act:6|tests/test_audit_controls_sweep.py:69|2026-12-18", "act"), ("finding:6:CRITICAL:tests/x.py:69", "findings"),
        ("finding:16:WARNING:tests/x.py:82", "findings"), ("finding:108:WARNING:backend/db.py", "findings"), ("t7:read:2026-12", "t7")])
    def test_the_12_18_bundle_items_without_a_scope_have_one(self, key, section):
        """Six of them (CHECK 88, 2026-12-22): an open CRITICAL has its check's scope, and the T7 read says it is a record."""
        assert bundle._scope_for({"key": key, "section": section})
        assert bundle._scope_for({"key": key.replace("6|", "9999|").replace(":read:", ":act:"), "section": section}) is None or section == "findings"

    @pytest.mark.parametrize("key", ["finding:5:WARNING:backend/config.py",
                                     "finding:13:WARNING:data/live_config.json:—",
                                     "finding:71:WARNING:data/regime_signal_trace.jsonl"])
    def test_the_12_11_bundle_items_without_a_scope_have_one(self, key):
        # CHECK 88 stood 19 nights on these (bundle 2026-12-11; scoped at the Monday 12-14 planning, R188 a).
        item = bundle._item(key, "findings", "WARNING", key.split(":", 3)[3], "x")
        assert bundle._scope_for(item)


class TestBuild:
    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bundle, "STATE", tmp_path)
        monkeypatch.setattr(bundle, "BUNDLE", tmp_path / "bundle.json")
        self.items = []
        self.snap = {"SECTOR_THRESHOLD_FLOORS": {}}
        # The host's act ledger (2026-12-08): a local run read its 12-07 runtime row into these builds and 5 tests went
        # red on the host only; CI has no ledger, so CI stayed green.
        monkeypatch.setattr(bundle, "act_items", lambda ledger_path=None: [])
        monkeypatch.setattr(bundle, "findings_items", lambda: list(self.items))
        monkeypatch.setattr(bundle, "todo_items", lambda: [])
        monkeypatch.setattr(bundle, "parity_items", lambda db=None: [])
        monkeypatch.setattr(bundle, "demo_halt_items", lambda now, db=None: [])   # CI has no apex.db
        monkeypatch.setattr(bundle, "catch_up_items", lambda now, db=None: [])    # the same (R157 b)
        monkeypatch.setattr(bundle, "outside_items", lambda now: [])                   # it asks GitHub
        monkeypatch.setattr(bundle, "signal_items", lambda: [])
        monkeypatch.setattr(bundle, "go_items", lambda: [])                     # tests/test_bundle_go_progress.py
        monkeypatch.setattr(bundle, "retirement_items", lambda today: [])
        monkeypatch.setattr(bundle, "config_snapshot", lambda: dict(self.snap))
        monkeypatch.setattr(bundle, "weekly_items", lambda now: [])
        monkeypatch.setattr(bundle, "regime_window_items", lambda now: [])
        monkeypatch.setattr(bundle, "monthly_items", lambda now: [])
        monkeypatch.setattr(bundle, "retirement_items", lambda today: [])
        return tmp_path

    W1 = datetime(2031, 3, 7, 21, 33, tzinfo=timezone.utc)
    W2 = datetime(2031, 3, 14, 20, 33, tzinfo=timezone.utc)

    def test_first_seen_carries_across_weeks(self, env):
        self.items = [bundle._item("finding:39:WARNING:x", "findings", "WARNING", "x", "ADI stale peak")]
        bundle.build(write=True, now=self.W1)
        b2 = bundle.build(write=True, now=self.W2)
        assert b2["items"][0]["first_seen"] == "2031-03-07"

    def test_config_change_is_an_item(self, env):
        bundle.build(write=True, now=self.W1)
        self.snap = {"SECTOR_THRESHOLD_FLOORS": {"ConsumerDisc": 0.75}}
        b = bundle.build(write=True, now=self.W2)
        cfg = [i for i in b["items"] if i["section"] == "config"]
        assert cfg and "ConsumerDisc" in cfg[0]["text"] and "0.75" in cfg[0]["text"]

    def test_active_exception_is_held_and_expired_one_returns(self, env, monkeypatch):
        self.items = [bundle._item("parity:column:t.a", "parity", "WARNING", "t", "a"),
                      bundle._item("parity:column:t.b", "parity", "WARNING", "t", "b")]
        monkeypatch.setattr(bundle, "EXCEPTIONS", {"parity:column:t.a": ("kept: history", "2031-12-31"),
                                                   "parity:column:t.b": ("kept: until", "2031-01-01")})
        b = bundle.build(now=self.W1)
        assert [e["key"] for e in b["excepted"]] == ["parity:column:t.a"]
        assert len(b["items"]) == 1 and "exception expired 2031-01-01" in b["items"][0]["text"]

    def test_read_only_without_write(self, env):
        bundle.build(now=self.W1)
        assert not (env / "bundle.json").exists()

    def test_throughput_counts_closed_new_and_carried_against_the_previous_bundle(self, env):
        a = bundle._item("finding:39:WARNING:a", "findings", "WARNING", "a", "carried")
        b = bundle._item("finding:39:WARNING:b", "findings", "WARNING", "b", "closed by W2")
        c = bundle._item("finding:39:WARNING:c", "findings", "WARNING", "c", "new in W2")
        self.items = [a, b]
        first = bundle.build(write=True, now=self.W1)
        assert first["throughput"] == {"previous": None}
        assert "no previous bundle" in bundle.render_text(first).splitlines()[3]
        self.items = [a, c]
        t = bundle.build(write=True, now=self.W2)["throughput"]
        assert (t["closed"], t["new"], t["carried"]) == (1, 1, 1)
        assert (t["oldest_key"], t["oldest_days"]) == ("finding:39:WARNING:a", 7)
        line = bundle.render_text(json.loads((env / "bundle.json").read_text())).splitlines()[3]
        assert line == ("THROUGHPUT since 2031-03-07 (action items): closed 1, new 1, carried 1; oldest 7 d "
                        "(finding:39:WARNING:a); config changes 0 (counted apart)")   # 3b, 2026-11-21

    def test_check88_is_evaluated_on_the_bundle_being_built(self, env):
        # The 10-30 shape: latest.json's CHECK 88 row described the 10-23 bundle ("4 without a scope") while
        # every item of the new bundle had one. Niclas 2026-10-31: "utvärdering efter bygget".
        stale = bundle._item("finding:88:WARNING:audit/bundle_scopes.py", "findings", "WARNING",
                             "audit/bundle_scopes.py", "CHECK 88 weekend bundle built: 4 bundle item(s) without a "
                             "proposed scope (first: finding:82:CRITICAL:scripts/market_window.sh)")
        self.items = [stale, bundle._item("finding:39:WARNING:x", "findings", "WARNING", "x", "ADI")]
        b = bundle.build(now=self.W1)
        assert [i["key"] for i in b["items"]] == ["finding:39:WARNING:x"]
        assert b["counts"]["no_scope"] == 0
        # An item without a scope in this bundle: CHECK 88 counts it, and its own row carries a scope.
        self.items = [stale, bundle._item("finding:9999:WARNING:y", "findings", "WARNING", "y", "new check")]
        b = bundle.build(now=self.W1)
        rows = [i for i in b["items"] if i["key"].startswith("finding:88:")]
        assert len(rows) == 1 and "1 bundle item(s) without a proposed scope" in rows[0]["text"]
        assert "evaluated after the build" in rows[0]["text"] and rows[0]["scope"]
        assert b["counts"]["no_scope"] == 1


class TestParityControls:
    def test_failed_control_is_an_item_not_an_empty_section(self, tmp_path, monkeypatch):
        root = _tree(tmp_path, {"backend/db.py": "", "backend/routers/r.py": "", "frontend/src/App.jsx": ""})
        dbf = root / "data" / "apex.db"
        dbf.parent.mkdir()
        sqlite3.connect(dbf).execute("CREATE TABLE t (x_col TEXT)").connection.commit()
        monkeypatch.setattr(bundle, "REPO", root)
        keys = {i["key"] for i in bundle.parity_items(dbf)}
        assert {"parity:scan_broken:columns", "parity:scan_broken:routes",
                "parity:scan_broken:components", "parity:scan_broken:functions"} <= keys

    def test_column_read_in_db_select_is_not_flagged(self, tmp_path, monkeypatch):
        root = _tree(tmp_path, {
            "backend/db.py": 'def f(c):\n    return c.execute("SELECT read_col FROM t")\n'
                             'def g(c, v):\n    c.execute("INSERT INTO t (written_col) VALUES (?)", (v,))\n',
        })
        dbf = root / "data" / "apex.db"
        dbf.parent.mkdir()
        sqlite3.connect(dbf).execute("CREATE TABLE t (read_col TEXT, written_col TEXT)").connection.commit()
        monkeypatch.setattr(bundle, "REPO", root)
        keys = {i["key"] for i in bundle.parity_items(dbf)}
        assert "parity:column:t.written_col" in keys and "parity:column:t.read_col" not in keys


class TestBundleDay:
    @pytest.mark.parametrize("ts,expected", [
        ("2026-10-09T20:00", True),    # Friday
        ("2026-10-08T20:00", False),   # Thursday, Friday is a session
        ("2026-04-02T20:00", True),    # Thursday before Good Friday
        ("2026-11-27T20:00", True),    # half-day Friday after Thanksgiving
        ("2026-10-10T15:00", False),   # Saturday
    ])
    def test_last_session_of_the_week(self, ts, expected):
        assert bundle.is_bundle_day(datetime.fromisoformat(ts + "+00:00")) is expected


class TestCheck88:
    @pytest.fixture
    def run88(self, tmp_path, monkeypatch):
        import audit.checks_gate as cg
        (tmp_path / "audit" / "state").mkdir(parents=True)
        monkeypatch.setattr(cg, "REPO", tmp_path)
        monkeypatch.setattr(cg, "_C88_FIRST_DUE", "2000-01-01")
        found = []
        monkeypatch.setattr(cg, "flag", lambda num, name, sev, where, msg: found.append((sev, msg)))

        def run(b=None):
            f = tmp_path / "audit" / "state" / "bundle.json"
            if b is not None:
                f.write_text(json.dumps(b))
            found.clear()
            cg.check88()
            return list(found)
        return run

    def test_missing_bundle_after_due_warns(self, run88):
        f = run88()
        assert f and f[0][0] == "WARNING" and "no bundle file" in f[0][1]

    def test_old_bundle_warns(self, run88):
        f = run88({"generated_at": "2001-01-05T21:33:00+00:00", "items": [], "counts": {}})
        assert any(s == "WARNING" and "is missing" in m for s, m in f)

    def test_fresh_bundle_is_info(self, run88):
        now = datetime.now(timezone.utc).isoformat()
        f = run88({"generated_at": now, "items": [], "counts": {"findings": 3}, "excepted": []})
        assert [s for s, _ in f] == ["INFO"] and "findings 3" in f[0][1]

    def test_missing_scope_warns(self, run88):
        now = datetime.now(timezone.utc).isoformat()
        f = run88({"generated_at": now, "counts": {}, "items": [{"key": "finding:1:WARNING:x", "scope": None}]})
        assert any(s == "WARNING" and "without a proposed scope" in m for s, m in f)

    def test_scope_written_after_the_build_counts(self, run88):
        # 12-14: CHECK 5/13/71 scoped on Monday; the stored 12-11 bundle still had scope None on them.
        now = datetime.now(timezone.utc).isoformat()
        f = run88({"generated_at": now, "counts": {}, "items": [
            {"key": "finding:13:WARNING:data/live_config.json:—", "section": "findings", "scope": None}]})
        assert not any("without a proposed scope" in m for _, m in f)
        f = run88({"generated_at": now, "counts": {}, "items": [
            {"key": "finding:9999:WARNING:x", "section": "findings", "scope": None}]})
        assert any(s == "WARNING" and "without a proposed scope" in m for s, m in f)

    def test_broken_scan_warns(self, run88):
        now = datetime.now(timezone.utc).isoformat()
        f = run88({"generated_at": now, "counts": {}, "items": [
            {"key": "parity:scan_broken:routes", "text": "routes scan failed its known-present control"}]})
        assert any(s == "WARNING" and "routes scan" in m for s, m in f)


class TestWeeklyRead:
    """The weekly report's named reader (2026-10-15): a week's read is an item
    until its answers are filed; an unsent report is a WARNING, never silence."""
    FRI_W43 = datetime(2026, 10, 23, 20, 34, tzinfo=timezone.utc)

    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bundle, "REPO", tmp_path)
        monkeypatch.setattr(bundle, "WEEKLY_SENT", tmp_path / "data" / "weekly_report_sent.txt")
        monkeypatch.setattr(bundle, "VAULT", tmp_path / "vault")
        (tmp_path / "data").mkdir()
        (tmp_path / "vault" / "raw" / "notes" / "2026-10").mkdir(parents=True)
        c = sqlite3.connect(tmp_path / "data" / "apex.db")
        c.execute("CREATE TABLE weekly_report_snapshots (week TEXT PRIMARY KEY, written_at TEXT, payload TEXT)")
        c.execute("INSERT INTO weekly_report_snapshots VALUES ('2026-W43', '2026-10-23T20:05:00+00:00', '{}')")
        c.commit()
        c.close()
        return tmp_path

    def test_the_newest_report_is_asked_for_and_names_the_unread_before_it(self, env):
        """Five old weeks stood as a warning each on 2026-12-24; the newest is read against the eight before it (2026-12-25)."""
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W43")
        items = bundle.weekly_items(self.FRI_W43)
        assert [(i["key"], i["severity"], i["section"]) for i in items] == [("weekly:read:2026-W43", "TODO", "weekly")]
        assert items[0]["text"].endswith("the weeks before without one: 2026-W42")
        assert "apex-weekly-read-2026-W43.md" in items[0]["scope"] and all(q in items[0]["scope"] for q in bundle.WEEKLY_QUESTIONS)

    def test_filed_read_closes_its_week_and_the_ones_before(self, env):
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W43")
        note = env / "vault" / "raw" / "notes" / "2026-10"
        (note / "2026-10-17-apex-weekly-read-2026-W42.md").write_text("answers")
        items = bundle.weekly_items(self.FRI_W43)
        assert [i["text"] for i in items] == ["weekly report 2026-W43: read not filed"]                       # nothing unread before it
        (note / "2026-10-24-apex-weekly-read-2026-W43.md").write_text("answers")
        assert bundle.weekly_items(self.FRI_W43) == []

    def test_a_week_whose_report_did_not_go_out_still_asks_for_the_last_one(self, env):
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W42")
        items = {i["key"]: i["severity"] for i in bundle.weekly_items(self.FRI_W43)}
        assert items == {"weekly:sent:2026-W43": "WARNING", "weekly:read:2026-W42": "WARNING"}

    def test_unreachable_vault_is_one_warning_not_unfiled_weeks(self, env, monkeypatch):
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W43")
        monkeypatch.setattr(bundle, "VAULT", env / "nowhere")
        assert [(i["key"], i["severity"]) for i in bundle.weekly_items(self.FRI_W43)] == [
            ("weekly:vault-missing", "WARNING")]

    def test_sent_week_without_snapshot_is_a_warning(self, env):
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W43")
        c = sqlite3.connect(env / "data" / "apex.db")
        c.execute("DELETE FROM weekly_report_snapshots")
        c.commit()
        c.close()
        snap = [i for i in bundle.weekly_items(self.FRI_W43) if i["key"] == "weekly:snapshot:2026-W43"]
        assert len(snap) == 1 and snap[0]["severity"] == "WARNING" and "not stored" in snap[0]["text"]

    def test_unreadable_snapshot_db_is_a_warning(self, env):
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W43")
        (env / "data" / "apex.db").unlink()
        snap = [i for i in bundle.weekly_items(self.FRI_W43) if i["key"] == "weekly:snapshot:2026-W43"]
        assert len(snap) == 1 and "unreadable" in snap[0]["text"]

    def test_unsent_report_is_a_warning(self, env):
        items = bundle.weekly_items(self.FRI_W43)
        sent = [i for i in items if i["key"].startswith("weekly:sent:")]
        assert len(sent) == 1 and sent[0]["severity"] == "WARNING" and "file missing" in sent[0]["text"]
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W42")
        assert "marker reads 2026-W42" in [i for i in bundle.weekly_items(self.FRI_W43)
                                           if i["key"].startswith("weekly:sent:")][0]["text"]

    def test_nothing_due_before_the_start_week(self, env):
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W41")
        assert bundle.weekly_items(datetime(2026, 10, 9, 20, 34, tzinfo=timezone.utc)) == []

    def test_build_carries_the_section_and_render_shows_the_questions(self, env, monkeypatch):
        state = env / "audit" / "state"
        monkeypatch.setattr(bundle, "STATE", state)
        monkeypatch.setattr(bundle, "BUNDLE", state / "bundle.json")
        monkeypatch.setattr(bundle, "act_items", lambda ledger_path=None: [])   # the host's ledger (2026-12-08)
        monkeypatch.setattr(bundle, "findings_items", lambda: [])
        monkeypatch.setattr(bundle, "todo_items", lambda: [])
        monkeypatch.setattr(bundle, "parity_items", lambda db=None: [])
        monkeypatch.setattr(bundle, "outside_items", lambda now: [])                   # it asks GitHub
        monkeypatch.setattr(bundle, "signal_items", lambda: [])
        monkeypatch.setattr(bundle, "retirement_items", lambda today: [])
        monkeypatch.setattr(bundle, "demo_halt_items", lambda now, db=None: [])
        monkeypatch.setattr(bundle, "config_snapshot", lambda: {})
        (env / "data" / "weekly_report_sent.txt").write_text("2026-W43")
        b = bundle.build(now=self.FRI_W43)
        assert b["counts"]["weekly"] == 1 and b["counts"]["no_scope"] == 0
        text = bundle.render_text(b)
        assert "WEEKLY REPORT READ — 1" in text
        assert bundle.WEEKLY_QUESTIONS[-1] in text



def test_signal_register_rows_reach_the_bundle(tmp_path, monkeypatch):
    # Control: the real register in this repo parses to its open S-rows.
    real = bundle.signal_items()
    assert real and all(i["section"] == "signals" and i["scope"] for i in real)
    assert any(i["key"] == "signals:S29" for i in real)
    assert not any(i["key"] in ("signals:S11", "signals:S1") for i in real)  # discarded 2026-10-20 and 2026-12-22
    gap = tmp_path / "backend" / "backtest"
    gap.mkdir(parents=True)
    (gap / "SIGNAL_REGISTER.md").write_text(
        "| Id | Hypothesis | Information | Data | Status |\n|---|---|---|---|---|\n"
        "| S1 | one | x | have | open — measure |\n| S2 | two | y | none | adopted 2026-11-01 |\n")
    monkeypatch.setattr(bundle, "REPO", tmp_path)
    assert [i["key"] for i in bundle.signal_items()] == ["signals:S1"]       # closed rows leave the list
    (gap / "SIGNAL_REGISTER.md").write_text("# no register here\n")
    assert bundle.signal_items()[0]["severity"] == "WARNING"                 # unreadable is never empty
    (gap / "SIGNAL_REGISTER.md").unlink()
    assert bundle.signal_items()[0]["key"] == "signals:register-missing"



class TestRetirementPartB:
    ROWS = [{"num": 10, "name": "old quiet", "last": "2026-03-25", "control": None},
            {"num": 11, "name": "quiet but armed", "last": "2026-03-25", "control": "tests/t.py::test_x"},
            {"num": 12, "name": "registry stale, fired in the state history", "last": "2026-06-01", "control": None},
            {"num": 13, "name": "never fired", "last": None, "control": None}]

    @pytest.fixture(autouse=True)
    def _all_ran(self, monkeypatch):
        monkeypatch.setattr(bundle, "_evaluated_nums", lambda: {r["num"] for r in self.ROWS})

    def test_quiet_unarmed_counts_and_names_the_oldest(self, monkeypatch):
        monkeypatch.setattr(bundle, "_registry_rows", lambda: list(self.ROWS))
        monkeypatch.setattr(bundle, "_state_history_last", lambda: {12: "2026-10-20"})
        [it] = bundle.retirement_items("2026-10-31")
        assert it["section"] == "retirement" and it["scope"]
        assert it["text"].startswith("QUIET, UNARMED: 2 active checks")
        assert "CHECK 13" in it["text"] and "CHECK 10" in it["text"]
        assert "CHECK 11" not in it["text"] and "CHECK 12" not in it["text"]   # armed; and fired 10-20

    def test_unreadable_history_is_a_warning_not_an_empty_section(self, monkeypatch):
        monkeypatch.setattr(bundle, "_registry_rows", lambda: list(self.ROWS))

        def boom():
            raise RuntimeError("unknown revision origin/audit-state")
        monkeypatch.setattr(bundle, "_state_history_last", boom)
        [it] = bundle.retirement_items("2026-10-31")
        assert it["severity"] == "WARNING" and "unreadable" in it["text"]

    def test_a_row_the_host_audit_did_not_run_is_named_as_no_runner_not_quiet(self, monkeypatch):
        # Positive control (scope § 2): a registry row with no implementation appears on the NO RUNNER line.
        monkeypatch.setattr(bundle, "_registry_rows", lambda: list(self.ROWS))
        monkeypatch.setattr(bundle, "_state_history_last", lambda: {12: "2026-10-20"})
        monkeypatch.setattr(bundle, "_evaluated_nums", lambda: {10, 11, 12})      # 13 has no runner
        items = {it["key"]: it for it in bundle.retirement_items("2026-10-31")}
        assert items["retirement:no_runner"]["text"].startswith("NO RUNNER: 1 active checks")
        assert "CHECK 13 never fired" in items["retirement:no_runner"]["text"]
        assert items["retirement:quiet_unarmed"]["text"].startswith("QUIET, UNARMED: 1 active checks")
        assert "CHECK 13" not in items["retirement:quiet_unarmed"]["text"]       # not double-counted

    def test_unreadable_state_is_a_warning(self, monkeypatch):
        monkeypatch.setattr(bundle, "_registry_rows", lambda: list(self.ROWS))
        monkeypatch.setattr(bundle, "_state_history_last", lambda: {})

        def boom():
            raise FileNotFoundError("audit/state/latest.json")
        monkeypatch.setattr(bundle, "_evaluated_nums", boom)
        keys = [it["key"] for it in bundle.retirement_items("2026-10-31")]
        assert "retirement:no_runner_unreadable" in keys

    def test_registry_parser_reads_the_real_table(self):
        rows = bundle._registry_rows()
        assert len(rows) > 50 and all(isinstance(r["num"], int) for r in rows)
        nums = {r["num"] for r in rows}
        assert {79, 82} <= nums                  # rows quoting `\|` in prose (found 2026-11-07: a plain split dropped them)
        # Every active check names a control since the 12-18 sweep (UNCONTROLLED_BASELINE 0), so the real table no
        # longer shows an empty cell; until then this line also asserted one parsed to None.
        assert all(r["control"] for r in rows), [r["num"] for r in rows if not r["control"]]


def test_evaluated_nums_reads_ran_and_skipped_from_the_state(tmp_path, monkeypatch):
    state = tmp_path / "latest.json"
    state.write_text('{"evaluated": [3, 4], "skipped": [[73, "watchdog", "x", "not present"]]}')
    monkeypatch.setattr(bundle, "LATEST", state)
    assert bundle._evaluated_nums() == {3, 4, 73}
    state.write_text("{}")
    with pytest.raises(KeyError):
        bundle._evaluated_nums()                        # no evaluated list: unreadable, never "nothing ran"


# ── demo book halted (R067 a; Niclas 2026-11-21: a demo halt mails no one, the bundle names the week) ───────────

def _cycles_db(tmp_path, rows):
    import sqlite3
    p = tmp_path / "apex.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE gate_cycles (id INTEGER PRIMARY KEY, job TEXT, started_at TEXT, reason TEXT)")
    c.executemany("INSERT INTO gate_cycles (job, started_at, reason) VALUES (?, ?, ?)", rows)
    c.commit()
    c.close()
    return p


def test_a_week_with_demo_halts_gives_one_item_with_its_counts(tmp_path):
    from datetime import datetime, timezone
    from audit import bundle
    now = datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
    db = _cycles_db(tmp_path, [("run_gate", "2026-11-24T15:00:00+00:00", "halt_m4_drawdown"),
                               ("run_gate", "2026-11-25T15:00:00+00:00", "halt_m4_drawdown"),
                               ("run_gate", "2026-11-26T15:00:00+00:00", "evaluated"),
                               ("run_live_gate", "2026-11-26T15:00:00+00:00", "loss_cap"),     # live: mailed already
                               ("run_gate", "2026-11-10T15:00:00+00:00", "loss_cap")])         # before the week
    items = bundle.demo_halt_items(now, db)
    assert len(items) == 1 and items[0]["section"] == "book" and items[0]["key"] == "book:demo_halt:2026-W48"
    assert "halted in 2 of 3 gate cycles" in items[0]["text"] and "halt_m4_drawdown 2" in items[0]["text"]
    assert items[0]["scope"]


def test_a_week_without_demo_halts_gives_nothing_and_a_missing_db_is_a_warning(tmp_path):
    from datetime import datetime, timezone
    from audit import bundle
    now = datetime(2026, 11, 27, 22, 0, tzinfo=timezone.utc)
    db = _cycles_db(tmp_path, [("run_gate", "2026-11-26T15:00:00+00:00", "evaluated"),
                               ("run_live_gate", "2026-11-26T15:00:00+00:00", "halt_m4_expectancy")])
    assert bundle.demo_halt_items(now, db) == []
    missing = bundle.demo_halt_items(now, tmp_path / "none.db")
    assert [i["severity"] for i in missing] == ["WARNING"]



# ── regime closed-window line (2026-12-17) ─────────────────────────────────────

def _regime_logs(tmp_path, series):
    d = tmp_path / "logs"
    d.mkdir()
    (d / "market_window_x.log").write_text("".join(
        f"2026-01-01 00:00 | INFO | Regime [{k}] leader=Energy (0.40) | {v} qualifiers | p\n" for k, v in series.items()))
    return d


def test_a_close_in_the_week_gets_one_line_naming_the_protocol(tmp_path):
    # Positive control: a fixture week containing a close (episode 1's dates). Fails on the parent (no such item).
    from datetime import datetime, timezone
    series = {"2026-11-11": 3, "2026-11-12": 2, "2026-11-13": 2, "2026-11-16": 1, "2026-11-17": 1, "2026-11-18": 0,
              "2026-11-19": 0, "2026-11-20": 0, "2026-11-30": 1}
    logs = _regime_logs(tmp_path, series)
    items = bundle.regime_window_items(datetime(2026, 11, 20, 21, 33, tzinfo=timezone.utc), logs)
    assert [i["key"] for i in items] == ["regime_window:closed:2026-11-18"]
    assert "2026-11-23-apex-regime-closed-window-protocol.md" in items[0]["scope"] and "--episode 2026-11-18" in items[0]["scope"]
    reopen = bundle.regime_window_items(datetime(2026, 12, 4, 21, 33, tzinfo=timezone.utc), logs)
    assert [i["key"] for i in reopen] == ["regime_window:reopened:2026-11-30"]
    assert bundle.regime_window_items(datetime(2026, 11, 13, 21, 33, tzinfo=timezone.utc), logs) == []


def test_the_snapshot_is_the_two_files_and_the_code_no_file_holds():
    """What the bundle compares week by week. Since 2026-12-25 (M12) no value stands both in a file and in the code."""
    snap = bundle.config_snapshot()
    assert set(snap) == {"SECTOR_THRESHOLD_FLOORS", "EXCLUDED_SECTORS", "LIVE_TICKER_BLOCKLIST", "ENFORCE_BAR_DATE", "live_config", "demo_config"}
    for name in ("live_config", "demo_config"):
        assert snap[name] == json.loads((bundle.REPO / "data" / f"{name}.json").read_text())


def test_the_scan_knows_what_it_called_unused_and_was_not(tmp_path, monkeypatch):
    """2026-12-24's bundle listed eleven: a route the page asks with the book's name in it, a column this file reads, seven of vitest's files,
    and a plugin's two hooks. What a test alone uses is still unused, and so is what backend/db.py only gives on (2026-12-27)."""
    files = {
        "backend/db.py": "from backend.db_gate import (  # noqa: F401\n    given_on,\n    get_l3_score_candidates,\n)\n",
        "backend/db_gate.py": "def get_l3_score_candidates():\n    pass\n\ndef given_on():\n    pass\n", "backend/other.py": "from backend.db import get_l3_score_candidates\nsignal_score = 1\n",
        "backend/routers/r.py": 'router = APIRouter(prefix="/api")\n@router.get("/demo/calendar")\ndef a(): pass\n@router.get("/demo/unasked")\ndef b(): pass\n@router.get("/sectors")\ndef c(): pass\n',
        "frontend/src/App.jsx": 'import A from "./ApexTerminal"\nfetch(`/api/${book}/calendar`); fetch("/api/sectors")\n',
        "frontend/src/ApexTerminal.jsx": "", "frontend/src/Lonely.jsx": "", "frontend/src/__tests__/a.test.jsx": 'import L from "../Lonely"\n',
        "scripts/plugin.py": "def pytest_configure(config):\n    pass\n\ndef left_over():\n    pass\n", "audit/x.py": ""}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE trades (id INTEGER, exit_catch_up INTEGER, nobody_reads INTEGER)")
    con.commit()
    con.close()
    monkeypatch.setattr(bundle, "REPO", tmp_path)
    keys = {i["key"] for i in bundle.parity_items(db)}
    assert not [k for k in keys if "scan_broken" in k], keys
    assert {k for k in keys if ":table:" not in k} == {"parity:route:GET /api/demo/unasked", "parity:component:frontend/src/Lonely.jsx",
                                                        "parity:function:scripts/plugin.py:left_over", "parity:column:trades.nobody_reads",
                                                        "parity:function:backend/db_gate.py:given_on"}


@pytest.mark.parametrize("run, key", [
    ({"created_at": "2027-01-02T07:41:00Z", "conclusion": "success"}, None),
    ({"created_at": "2027-01-02T07:41:00Z", "conclusion": None}, None),                     # still running
    ({"created_at": "2027-01-02T07:41:00Z", "conclusion": "failure", "html_url": "u"}, "findings:tests_ahead:red"),
    ({"created_at": "2026-12-26T07:41:00Z", "conclusion": "success"}, "findings:tests_ahead:missing"),
    (None, "findings:tests_ahead:missing"), (OSError("no net"), "findings:tests_ahead:unread")])
def test_a_scheduled_run_that_failed_or_did_not_come_is_in_the_bundle(tmp_path, monkeypatch, run, key):
    """GitHub mails a red run, and nobody a run that never came."""
    monkeypatch.setattr(bundle, "STATE", tmp_path)
    (tmp_path / "watcher.json").write_text(json.dumps({"date": "2027-01-06", "status": "ran"}))

    def newest():
        if isinstance(run, Exception):
            raise run
        return run
    out = bundle.outside_items(datetime(2027, 1, 7, 21, 33, tzinfo=timezone.utc), newest)
    assert [i["key"] for i in out] == ([key] if key else [])
    assert all(i["scope"] for i in out)


def test_a_heartbeat_watch_that_judged_nothing_is_in_the_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "STATE", tmp_path)
    before = datetime(2026, 12, 24, 21, 33, tzinfo=timezone.utc)                            # the suite ahead has had no Saturday yet
    assert [i["key"] for i in bundle.outside_items(before)] == ["findings:heartbeat_watch"]           # no record at all
    (tmp_path / "watcher.json").write_text(json.dumps({"date": "2026-12-23", "status": "gap", "detail": "no watch record"}))
    assert "gap for 2026-12-23: no watch record" in bundle.outside_items(before)[0]["text"]
    (tmp_path / "watcher.json").write_text(json.dumps({"date": "2026-12-23", "status": "ran"}))
    assert bundle.outside_items(before) == []


def test_the_newest_scheduled_run_is_read_from_githubs_answer(monkeypatch):
    import io
    import urllib.request
    asked = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: asked.append(url) or io.StringIO(json.dumps({"workflow_runs": [{"created_at": "x"}]})))
    assert bundle._newest_scheduled_run() == {"created_at": "x"} and "event=schedule" in asked[0]
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: io.StringIO('{"workflow_runs": []}'))
    assert bundle._newest_scheduled_run() is None


def test_each_finding_says_who_owns_it_or_how_long_nobody_has(tmp_path, monkeypatch):
    """The orders' lines are the owners (vault Vault/scripts/finding_lines.py, 2026-12-25): a warning reported every night made no work."""
    latest = tmp_path / "latest.json"
    latest.write_text(json.dumps({"findings": [[n, "t", lvl, "w", "text"] for n, lvl in ((74, "WARNING"), (82, "CRITICAL"), (110, "WARNING"), (63, "SUPPRESSED"), (65, "INFO"))]}))
    monkeypatch.setattr(bundle, "LATEST", latest)
    said = {74: {"decision": "placed with row 12", "row": 4, "note": "x-order", "days": 9}, 82: {"decision": None, "row": 1, "note": "x-order", "days": 5}}
    monkeypatch.setattr(bundle, "_decisions", lambda: said)
    texts = [i["text"] for i in bundle.findings_items()]
    assert texts == ["[placed with row 12; row 4 of x-order] CHECK 74 t: text", "[NO DECISION, day 5] CHECK 82 t: text", "[no decision yet] CHECK 110 t: text", "CHECK 63 t: text"]
    monkeypatch.setattr(bundle, "_decisions", lambda: None)                                   # the vault is not there: said once, and the findings stand
    assert [i["key"] for i in bundle.findings_items()][-1] == "findings:lines_unread" and len(bundle.findings_items()) == 5


def test_the_orders_lines_are_asked_of_the_vaults_own_reader(tmp_path, monkeypatch):
    script = tmp_path / "Vault/scripts/finding_lines.py"
    script.parent.mkdir(parents=True)
    monkeypatch.setattr(bundle, "VAULT", tmp_path)
    assert bundle._decisions() is None                                                        # no script
    script.write_text("import sys\nprint('{\"74\": {\"decision\": \"x\"}}' if sys.argv[1:] == ['--decisions'] else '')\n")
    assert bundle._decisions() == {74: {"decision": "x"}}
    script.write_text("raise SystemExit(1)\n")
    assert bundle._decisions() is None
