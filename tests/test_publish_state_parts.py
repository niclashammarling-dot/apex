"""The publisher's own parts, against a bare repository and stubs: the checks' run, the push of the state, the fills beside it, and what the
retired CI audit would read of it (their first tests, 2026-12-25)."""
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest

import audit.publish_state as ps


@pytest.fixture
def clone(tmp_path, monkeypatch):
    bare, root = tmp_path / "o.git", tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    subprocess.run(["git", "clone", "-q", str(bare), str(root)], check=True, capture_output=True)
    for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@t"), ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@t"), ("GIT_CONFIG_COUNT", "1"),
                 ("GIT_CONFIG_KEY_0", "core.hooksPath"), ("GIT_CONFIG_VALUE_0", "/dev/null")):
        monkeypatch.setenv(k, v)
    (root / "audit/state").mkdir(parents=True)
    monkeypatch.setattr(ps, "REPO", root)
    monkeypatch.setattr(ps, "STATE_FILE", root / "audit/state/latest.json")
    return bare


def test_each_state_is_a_commit_on_the_one_before(clone):
    def on_branch(*a):
        return subprocess.run(["git", *a], cwd=clone, capture_output=True, text=True, check=True).stdout.strip()
    ps.STATE_FILE.write_text('{"n": 1}')
    first = ps.push_state()
    ps.STATE_FILE.write_text('{"n": 2}')
    second = ps.push_state()
    assert on_branch("rev-list", "audit-state").split() == [second, first]
    assert on_branch("show", "audit-state:latest.json") == '{"n": 2}' and on_branch("ls-tree", "--name-only", "audit-state") == "latest.json"
    with pytest.raises(RuntimeError, match="no-such-verb"):
        ps._git("no-such-verb")
    assert ps._git("no-such-verb", check=False) == ""


def test_checks_that_fall_over_stop_the_publish(monkeypatch, capsys):
    seen = []

    def run(cmd, **k):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, rc, "one\nState emitted: 3 finding(s)\n", "the cause")
    monkeypatch.setattr(ps.subprocess, "run", run)
    rc = 0
    ps.run_checks()
    assert seen[0][1:4] == ["-m", "audit.mechanical_checks", "--emit-state"] and capsys.readouterr().out == "State emitted: 3 finding(s)\n"
    rc = 1
    with pytest.raises(RuntimeError, match="the cause"):
        ps.run_checks()


def test_the_bundle_is_built_and_mailed_on_its_day_alone(monkeypatch, capsys):
    from audit import bundle
    from backend import alerts
    mailed, day = [], [False]
    monkeypatch.setattr(bundle, "is_bundle_day", lambda now: day[0])
    monkeypatch.setattr(bundle, "build", lambda write, now: {"counts": {"act": 1, "findings": 2}})
    monkeypatch.setattr(bundle, "render_text", lambda b: "TEXT")
    monkeypatch.setattr(alerts, "_dispatch", lambda t, b: mailed.append((t, b)))
    ps.publish_bundle()
    assert mailed == [] and "not built" in capsys.readouterr().out
    day[0] = True
    ps.publish_bundle()
    assert mailed == [("[APEX] Weekend bundle — 3 item(s) to decide", "TEXT")] and "act 1, findings 2" in capsys.readouterr().out
    monkeypatch.setattr(alerts, "_dispatch", lambda t, b: (_ for _ in ()).throw(RuntimeError("no mail")))
    ps.publish_bundle()
    assert "no mail" in capsys.readouterr().err                                         # said, and the publish goes on


def test_the_fills_are_read_against_the_brokers_since_the_accounts_start(tmp_path, monkeypatch, capsys):
    from audit import fill_reconcile as fr
    from backend.brokers import alpaca
    asked = []
    monkeypatch.setattr(alpaca, "get_activities", lambda kind, after: asked.append((kind, after)) or [])
    monkeypatch.setattr(alpaca, "get_fee_activities", lambda after: asked.append(("FEES", after)) or [])
    monkeypatch.setattr(fr, "reconcile", lambda rows, fills, fees: {"rows": len(rows), "entry_gap": 0.5, "exit_gap": -0.25, "seen": [r["ticker"] for r in rows]})
    monkeypatch.setattr(fr, "REPO", tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/live_config.json").write_text('{"live_account_since": "2026-07-07"}')
    con = sqlite3.connect(tmp_path / "data/apex.db")
    con.execute("CREATE TABLE live_trades (id INTEGER, ticker, qty, entry_price, alpaca_order_id, exit_price, exited_at, pnl, outcome, timestamp)")
    con.executemany("INSERT INTO live_trades VALUES (?,?,?,?,?,?,?,?,?,?)", [
        (1, "KEPT", 1, 1.0, "a", 1.1, "2026-08-01", 0.1, "WIN", "2026-07-20"), (2, "BEFORE", 1, 1.0, "b", 1.1, "2026-07-01", 0.1, "WIN", "2026-06-20"),
        (3, "OPEN", 1, 1.0, "c", None, None, None, "OPEN", "2026-08-02")])
    con.commit()
    con.close()
    out = tmp_path / "fills.json"
    got = fr.write(out=out)
    assert got["seen"] == ["KEPT"] and json.loads(out.read_text())["since"] == "2026-07-07"
    assert asked == [("FILL", "2026-07-07T00:00:00Z"), ("FEES", "2026-07-07T00:00:00Z")]
    monkeypatch.setattr(fr, "write", lambda: got)
    ps.write_fill_reconcile()
    assert "1 rows, gap entries +0.50 exits -0.25" in capsys.readouterr().out
    monkeypatch.setattr(fr, "write", lambda: (_ for _ in ()).throw(ConnectionError("broker")))
    ps.write_fill_reconcile()
    assert "broker" in capsys.readouterr().err


# ── what the CI audit reads, retired and kept for its return (R011, R161 a) ──

@pytest.fixture
def merged(monkeypatch, tmp_path):
    from audit import _audit_core as core
    from audit import mechanical_checks as mc
    monkeypatch.setattr(mc, "_state_merged", False)
    findings, skipped = [], []
    for mod in (core, mc):                    # mc takes the lists by name when it is first imported: inside another test it took that test's own (2026-12-25)
        monkeypatch.setattr(mod, "findings", findings)
        monkeypatch.setattr(mod, "skipped", skipped)

    def run(payload):
        path = tmp_path / "s.json"
        path.unlink(missing_ok=True)
        if payload is not None:
            path.write_text(payload if isinstance(payload, str) else json.dumps(payload))
        findings[:], skipped[:] = [], [(65, "a", "b"), (17, "c", "d")]
        mc.merge_state(path)
        return [(f[0], f[2]) for f in findings], [s[0] for s in skipped]
    return run


def test_the_hosts_state_is_taken_for_what_ci_could_not_ask(merged):
    now = datetime.now(UTC) - timedelta(minutes=1)                                       # a minute's room: this computer's clock steps back
    good = {"generated_at": now.isoformat(), "evaluated": [65], "alert_channel": {"ok": True}, "findings": [[65, "x", "WARNING", "w", "t"], [3, "x", "WARNING", "w", "t"]]}
    assert merged(good) == ([(65, "WARNING")], [17])                                     # 3 is CI's own to say, 17 nobody evaluated
    assert merged({**good, "alert_channel": {"ok": False, "detail": "535"}})[0][0] == (73, "CRITICAL")
    assert merged({k: v for k, v in good.items() if k != "alert_channel"})[0][0] == (73, "WARNING")
    old = {**good, "generated_at": (now - timedelta(hours=40)).isoformat()}
    assert merged(old) == ([(73, "CRITICAL")], [65, 17]) == merged("{no json") == merged(None)


def test_the_checks_command_writes_the_state_and_no_report(monkeypatch, tmp_path):
    from audit import mechanical_checks as mc
    ran = []
    for m in ("checks_config", "checks_gate", "checks_data", "checks_sector", "checks_code"):
        monkeypatch.setattr(getattr(mc, m), "run", lambda m=m: ran.append(m))
    monkeypatch.setattr(mc, "check32", lambda: ran.append("check32"))
    for name in ("emit_state", "merge_state", "write_report"):
        monkeypatch.setattr(mc, name, lambda x, name=name: ran.append((name, x)))
    monkeypatch.setattr(mc, "update_registry", lambda: ran.append("registry"))
    mc.main(["--emit-state", str(tmp_path / "s.json")])
    assert ran == ["checks_config", "checks_gate", "checks_data", "checks_sector", "checks_code", "check32", ("emit_state", tmp_path / "s.json")]
    ran.clear()
    mc.main(["--merge-state", str(tmp_path / "s.json")])
    assert ran[6:] == [("merge_state", tmp_path / "s.json"), "registry", ("write_report", [])]


def test_a_nightly_reports_criticals_are_read_and_mailed(tmp_path, monkeypatch, capsys):
    from audit import alert_criticals as ac
    from tests.test_mail_channel import Smtp
    report = tmp_path / "r.md"
    report.write_text("| 29 | cap | CRITICAL | backend/a.py | not wired |\n| 3 | x | WARNING | b | c |\n| CRITICAL |\n")
    crits = ac.parse_criticals(report)
    assert crits == [{"check": "29", "file": "backend/a.py", "finding": "not wired"}]
    for k in ("ALERT_EMAIL_TO", "ALERT_EMAIL_FROM", "ALERT_SMTP_USER", "ALERT_SMTP_PASS"):
        monkeypatch.setenv(k, "")
    assert ac.send_alert(crits) is False and "CRITICAL [29]" in capsys.readouterr().out
    for k in ("ALERT_EMAIL_TO", "ALERT_EMAIL_FROM", "ALERT_SMTP_USER", "ALERT_SMTP_PASS"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setattr(ac.smtplib, "SMTP", Smtp)
    monkeypatch.setattr(Smtp, "refuse", False)
    assert ac.send_alert(crits) is True and Smtp.said[-1][:3] == ("mail", "x", "x")
    monkeypatch.setattr(Smtp, "refuse", True)
    assert ac.send_alert(crits) is False


# ── the scripts beside the backend ───────────────────────────────────────────

def test_the_heartbeat_is_one_commit_with_todays_day(clone, monkeypatch, capsys):
    sys.path.insert(0, str(ps.Path(__file__).resolve().parent.parent / "scripts"))
    import push_heartbeat as hb
    root = ps.REPO
    monkeypatch.setenv("APEX_ROOT", str(root))
    monkeypatch.delenv("APEX_HEARTBEAT_REMOTE", raising=False)
    monkeypatch.setenv("APEX_HEARTBEAT_DATE", "2026-12-24")
    assert hb.build_payload(root)["host_commit"] == "unknown"                            # a clone without a commit still beats
    assert hb.main() == 0 == hb.main() and "heartbeat 2026-12-24 pushed @" in capsys.readouterr().out
    got = subprocess.run(["git", "show", "heartbeat:heartbeat.json"], cwd=clone, capture_output=True, text=True, check=True).stdout
    assert json.loads(got)["session_date"] == "2026-12-24"
    assert subprocess.run(["git", "rev-list", "--count", "heartbeat"], cwd=clone, capture_output=True, text=True, check=True).stdout.strip() == "1"
    monkeypatch.setenv("APEX_HEARTBEAT_REMOTE", str(root / "nowhere"))
    assert hb.main() == 1 and "heartbeat push failed" in capsys.readouterr().err


@pytest.mark.parametrize("day, code", [("2026-12-24", 0), ("2026-12-25", 1), ("2026-12-26", 1)])
def test_the_launcher_asks_whether_the_day_is_a_session(monkeypatch, day, code):
    sys.path.insert(0, str(ps.Path(__file__).resolve().parent.parent / "scripts"))
    import nyse_session
    monkeypatch.setattr(sys, "argv", ["nyse_session.py", day])
    assert nyse_session.main() == code


def test_the_launcher_is_told_when_the_calendar_cannot_be_read(monkeypatch, capsys):
    import nyse_session
    import pandas_market_calendars as mcal
    monkeypatch.setattr(mcal, "get_calendar", lambda n: (_ for _ in ()).throw(RuntimeError("no calendar")))
    monkeypatch.setattr(sys, "argv", ["nyse_session.py", "2026-12-24"])
    assert nyse_session.main() == 2 and "no calendar" in capsys.readouterr().err


def test_the_outer_watch_sends_its_mail_or_falls(monkeypatch):
    sys.path.insert(0, str(ps.Path(__file__).resolve().parent.parent / "scripts"))
    import smtplib

    import heartbeat_watch as hw
    from tests.test_mail_channel import Smtp
    monkeypatch.setattr(smtplib, "SMTP", Smtp)
    monkeypatch.setattr(Smtp, "refuse", False)
    for k in ("ALERT_EMAIL_TO", "ALERT_EMAIL_FROM", "ALERT_SMTP_USER", "ALERT_SMTP_PASS"):
        monkeypatch.setenv(k, "x")
    hw.send_mail("S", "B")
    assert Smtp.said[-1][0] == "mail" and "Subject: S" in Smtp.said[-1][3]
    monkeypatch.setenv("ALERT_SMTP_PASS", "")
    with pytest.raises(RuntimeError, match="ALERT_SMTP_PASS"):
        hw.send_mail("S", "B")
    from datetime import date
    assert hw.session_status(date(2026, 12, 24)) is True and hw.session_status(date(2026, 12, 25)) is False


def test_the_cycle_watch_counts_a_sessions_cycles_against_its_hours(tmp_path, monkeypatch):
    sys.path.insert(0, str(ps.Path(__file__).resolve().parent.parent / "scripts"))
    from datetime import date

    import cycle_watch as cw
    (opened, closed), note = cw.session_bounds(date(2026, 12, 24))
    assert note == "" and (closed - opened) == timedelta(hours=3.5)                       # Christmas Eve is a half day
    assert cw.session_bounds(date(2026, 12, 25)) == (None, "")
    monkeypatch.setattr("audit.gate_cycles.cycle_starts", lambda conn, table, day, actionable: {day: [opened] if table.startswith("demo") else []})
    monkeypatch.setattr("audit.gate_cycles.expected_cycles", lambda o, c, starts, interval: (interval, len(starts)))
    sqlite3.connect(tmp_path / "x.db").close()
    assert cw.session_cycles(tmp_path / "x.db", "2026-12-24", (opened, closed)) == (1, (20, 1), 0, (20, 0))
    import pandas_market_calendars as mcal
    monkeypatch.setattr(mcal, "get_calendar", lambda n: (_ for _ in ()).throw(RuntimeError("no calendar")))
    (opened, closed), note = cw.session_bounds(date(2026, 12, 25))
    assert closed - opened == timedelta(hours=6.5) and "regular hours assumed" in note


# ── small things others stand on ─────────────────────────────────────────────

def test_numpys_numbers_and_lists_are_written_as_json_and_nothing_else_is():
    import numpy as np

    from backend.json_io import _default
    assert json.dumps({"a": np.float64(0.5), "b": np.array([1, 2])}, default=_default) == '{"a": 0.5, "b": [1, 2]}'
    with pytest.raises(TypeError, match="set"):
        _default({1})


def test_a_chains_result_as_a_dict():
    from backend.gate.chain import ChainResult
    from backend.gate.types import LockResult
    r = ChainResult(ticker="A", sector="Energy", approved=False, l6_review_pending=False, lock_results={3: LockResult.fail(lock_id=3, reason="low", data={})},
                    final_score=0.123456, summary="s", rule_states={"L3_SCORE_THRESHOLD": "fail"})
    d = r.to_dict()
    assert (d["ticker"], d["approved"], d["final_score"], d["lock_results"][3]["reason"]) == ("A", False, 0.1235, "low")


def test_the_same_trade_has_the_same_key_whatever_its_later_decimals():
    from audit.checks_code import _check76_trade_key
    t = {"ticker": "A", "entry_date": "x", "exit_date": "y", "exit_reason": "TP", "amount": 10.001, "pnl": 1.004}
    assert _check76_trade_key(t) == _check76_trade_key({**t, "amount": 10.0, "pnl": 1.0}) != _check76_trade_key({**t, "pnl": 1.02})
