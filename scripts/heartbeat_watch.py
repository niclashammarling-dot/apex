"""
Session heartbeat watcher — runs in GitHub Actions (session-heartbeat.yml),
never on the host. Alerts when an NYSE session has no heartbeat from the
market-window launcher.

SCOPE — what a quiet run proves, and nothing more:
  "the backend STARTED and HELD THE SCHEDULER LOCK by 08:45 ET today."
It does NOT prove the backend was alive at the open, served the gate, or
survived the session. A crash after the heartbeat is uncovered by this check;
the next thing that notices is the 16:30 ET collect_pcr / 16:33 ET publish
(CHECK 80 counts gate cycles per session, next day). Do not read more
coverage into a quiet day than the line above.

Why off-host (2026-09-26): the launcher runs from Windows Task Scheduler via
wsl.exe on the desk PC. A watcher on the same host shares every failure that
stops the launch — task disabled, wsl.exe broken, PC off or asleep — and
every in-process alert path dies with the process that did not start.

When it judges (2026-12-25): whenever GitHub runs it. A run judges the newest
session whose 08:45 ET has passed, once: what it judged stands on the
`heartbeat-watch` branch, and a run that finds its session there is quiet.
Until then a run acted only between 08:30 and 09:30 ET, on the premise that
GitHub is up to 45 minutes late. It is four to fourteen hours late: of the 100
runs of 2026-10-19 to 12-24 not one fell in that hour (the earliest 12:52 ET),
so the watch had never judged a day. A miss is now told the same day or night,
not before the open. The host counter-watch (audit/publish_state.py
check_watcher_ran) reads the same record the evening after.

It asks one thing more of the same day (2026-12-30): has the nightly audit run since the session before it closed? Every alarm that
tells of a danger is read by that audit, and one that has stopped tells of nothing, its own silence least of all; the host only logged it.

    python scripts/heartbeat_watch.py                      # scheduled
    python scripts/heartbeat_watch.py --date 2026-09-25    # forced: that day, judged or not

Writes GITHUB_OUTPUT: action=<skip-judged|skip-holiday|skip-late|ok|alert>,
subject, body file. The workflow sends the mail and fails the job on alert.
"""
import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
DUE = time(8, 45)            # a session's heartbeat is there by then (the launcher pushes it about 08:20)
CLOSE = time(16, 0)          # the audit runs 33 minutes after it, and at 12:00 Stockholm every day
Status = Callable[[date], "bool | None"]


def due_session(now_et: datetime, status: Status) -> tuple[date, bool | None] | None:
    """The newest session whose 08:45 ET has passed, with what the calendar said of it (None: it could not be read, and the day is taken
    for a session). None when ten days hold no session."""
    newest = now_et.date() - timedelta(days=now_et.time() < DUE)
    for back in range(10):
        day = newest - timedelta(days=back)
        if day.weekday() < 5 and (known := status(day)) is not False:
            return day, known
    return None


def evaluate(now_utc: datetime, heartbeat: dict | None, status: Status, force_date: date | None = None,
             judged: str | None = None) -> tuple[str, str, date | None]:
    """(action, detail, the day judged). `judged`: the last day this watch has judged, from the heartbeat-watch branch."""
    if force_date is not None:
        day, known = force_date, status(force_date)
        if known is False:
            return "skip-holiday", f"{day} is not an NYSE session", day
    else:
        due = due_session(now_utc.astimezone(NY), status)
        if due is None:
            return "skip-holiday", "no NYSE session in the last ten days", None
        day, known = due
        if judged and judged >= day.isoformat():
            return "skip-judged", f"{day} is judged already (the last one judged: {judged})", day
    cal = "" if known else " (NYSE calendar lookup failed — treated as a session)"
    if heartbeat is None:
        return "alert", f"no heartbeat branch/file found — nothing has ever been pushed, or it was deleted{cal}", day
    got = heartbeat.get("session_date")
    if force_date is None and got and got > day.isoformat():
        return "skip-late", f"the heartbeat is already {got}'s: {day}'s was written over before this run came", day
    if got != day.isoformat():
        return "alert", f"heartbeat is for {got} (pushed {heartbeat.get('pushed_at_utc')}), not {day}{cal}", day
    return "ok", (f"heartbeat {got} pushed {heartbeat.get('pushed_at_et')} ET, "
                  f"commit {str(heartbeat.get('host_commit'))[:8]}"), day


def audit_gap(day: date, audit: dict | None, status: Status) -> str | None:
    """Why the audit is not known to have run since the session before `day` closed, or None when it has. `audit`: what origin/audit-state holds."""
    before = next((d for d in (day - timedelta(days=n) for n in range(1, 11)) if d.weekday() < 5 and status(d) is not False), None)
    if before is None:
        return None
    if audit is None:
        return "no published audit is found: nothing has ever been pushed, or its branch was deleted"
    try:
        made = datetime.fromisoformat(audit["generated_at"])
    except (KeyError, TypeError, ValueError):
        return "the published audit does not say when it was made"
    if made >= datetime.combine(before, CLOSE, NY):
        return None
    return f"the newest audit is from {made.astimezone(NY):%Y-%m-%d %H:%M} ET: none has run since the session of {before} closed"


def session_status(d: date) -> bool | None:
    try:
        import pandas_market_calendars as mcal
        return len(mcal.get_calendar("NYSE").schedule(start_date=d.isoformat(),
                                                      end_date=d.isoformat())) > 0
    except Exception as e:
        print(f"calendar lookup failed: {e}", file=sys.stderr)
        return None


def _on_branch(branch: str, name: str) -> dict | None:
    """What a one-file branch holds; None when the branch or the file is not there, {} when it cannot be read as JSON."""
    f = subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", branch], capture_output=True, text=True)
    if f.returncode != 0:
        print(f"fetch {branch}: {f.stderr.strip()}", file=sys.stderr)
        return None
    s = subprocess.run(["git", "show", f"FETCH_HEAD:{name}"], capture_output=True, text=True)
    if s.returncode != 0:
        return None
    try:
        return json.loads(s.stdout)
    except ValueError:
        return {}


def read_heartbeat() -> dict | None:
    hb = _on_branch("heartbeat", "heartbeat.json")
    return {"session_date": None, "pushed_at_utc": "unparseable heartbeat.json"} if hb == {} else hb


def last_judged() -> str | None:
    """The day the watch judged last; None before its first. An unreadable record judges the day again: one mail more, never one fewer."""
    return (_on_branch("heartbeat-watch", "watch.json") or {}).get("checked_date")


def send_mail(subject: str, body: str) -> None:
    """Same ALERT_* variables and SMTP shape as backend/alerts.py. Raises on a
    missing variable or a failed send — the workflow step must go red, never
    print-and-pass (audit/alert_criticals.py's stdout fallback is the wrong
    default for a check whose only output is this mail)."""
    import smtplib
    from email.mime.text import MIMEText
    env = {k: os.environ.get(k, "") for k in
           ("ALERT_EMAIL_TO", "ALERT_EMAIL_FROM", "ALERT_SMTP_USER", "ALERT_SMTP_PASS")}
    missing = [k for k, v in env.items() if not v]
    if missing:
        raise RuntimeError(f"mail not configured — empty secrets: {', '.join(missing)}")
    msg = MIMEText(body)
    msg["Subject"], msg["From"], msg["To"] = subject, env["ALERT_EMAIL_FROM"], env["ALERT_EMAIL_TO"]
    host = os.environ.get("ALERT_SMTP_HOST") or "smtp.gmail.com"
    port = int(os.environ.get("ALERT_SMTP_PORT") or "587")
    with smtplib.SMTP(host, port, timeout=30) as server:
        server.ehlo()
        server.starttls()
        server.login(env["ALERT_SMTP_USER"], env["ALERT_SMTP_PASS"])
        server.sendmail(env["ALERT_EMAIL_FROM"], [env["ALERT_EMAIL_TO"]], msg.as_string())
    print(f"alert sent via {host}:{port}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--send", nargs=2, metavar=("SUBJECT", "BODY_FILE"))
    a = ap.parse_args()
    if a.send:
        # The error goes out as an Actions annotation: readable on a public repo
        # without auth, where job logs are not. Secret names or the SMTP
        # response only — never values.
        try:
            with open(a.send[1]) as fh:
                send_mail(a.send[0], fh.read())
        except Exception as e:
            print(f"::error title=Heartbeat alert NOT sent::{type(e).__name__}: {e}")
            return 2
        return 0
    force = date.fromisoformat(a.date) if a.date else None
    now = datetime.now(timezone.utc)
    action, detail, day = evaluate(now, read_heartbeat(), session_status, force, None if force else last_judged())
    print(f"{action}: {detail}")

    tag = " [FORCED TEST RUN]" if force else ""
    subject = f"[APEX] No session heartbeat — {day} backend not confirmed started{tag}"
    body = (f"{detail}\n\n"
            f"The market-window launcher pushes a heartbeat to origin/heartbeat only after the "
            f"backend answers /health with scheduler_owner=true. None for {day} by the time "
            f"this check ran ({now.astimezone(NY):%H:%M} ET).\n\n"
            f"Look at: logs/market_window_{day}.log on the desk PC (missing file = the task never "
            f"reached the script; 'not an NYSE session' = the session gate answered wrong; "
            f"'not ready' = started but never held the scheduler lock; "
            f"'heartbeat push FAILED' = the backend IS up and holds the lock, only the push to "
            f"GitHub failed — check uvicorn is running before treating this as an outage).\n\n"
            f"Scope: this check proves 'started with lock by 08:45 ET', not 'alive at the open'."
            + ("\n\nThis is a FORCED test run (--date), not a scheduled check." if force else ""))
    gap = audit_gap(day, _on_branch("audit-state", "latest.json"), session_status) if action in ("ok", "alert") else None
    if gap:
        print(f"audit: {gap}")
        told = (f"{gap}.\n\nThe audit reads every night whether each position has its stop loss, whether the broker and the book agree and whether "
                f"the locks are asked. Until it runs nobody is told when one of them fails.\n\nLook at: logs/ on the desk PC for "
                f"publish_audit_state (evenings, 22:33) and the Windows task 'APEX audit publish' (every day, 12:00). To run it by hand, in the "
                f"repo: venv/bin/python -m audit.publish_state --midday")
        subject = (f"{subject}, and the audit has stopped" if action == "alert" else f"[APEX] CRITICAL — the nightly audit has stopped{tag}")
        body = f"{body}\n\n{told}" if action == "alert" else told
        action = "alert"
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        body_path = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "heartbeat_alert.txt")
        with open(body_path, "w") as fh:
            fh.write(body)
        with open(out, "a") as fh:
            fh.write(f"action={action}\nday={day}\nforced={'true' if force else 'false'}\n"
                     f"subject={subject}\nbody_file={body_path}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
