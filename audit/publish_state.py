"""
Publish the app host's audit state to the orphan branch `audit-state`.

Runs where apex.db and the app-written data files live (the APEX host),
nightly from backend/scheduler.py. Executes the mechanical checks with the
data present, writes the findings as JSON, and pushes that single file to
`refs/heads/audit-state` with git plumbing — a one-file orphan history that
never carries the host's unpushed dev commits on master. CI fetches it and
merges it into the nightly report (mechanical_checks.py --merge-state).

The reverse-direction liveness alert (origin/master's newest CI nightly report older than 36 h) was retired
2026-11-29 by R161 (a) (Niclas: "pensionera den tills funktionen återkommer"): the CI audit it watched was disabled
2026-06-27, so it mailed weekly with nothing to act on; its CI twin, CHECK 73, was retired by R011, which writes the gap
as accepted while the account is paper. If the CI audit is re-enabled, its liveness watch is rebuilt with it.

Two runs a day from 2026-12-21 (riktning 2026-12-20, Niclas: "Det räcker med 2: kl 12 och 22:33"; vault, the
Saturday 12-19 order's Inkommet 9, placed in the Monday 12-21 order's Inkommet 1): 22:33 Stockholm from the backend
scheduler on weekdays (16:33 ET, unchanged), and `--midday` at 12:00 Stockholm every day from the Windows task
"APEX audit publish" (scripts/audit_publish.sh, scripts/windows/APEX-audit-publish.xml), so a fix shows the next noon
instead of the next weekday evening. The noon run stamps `run: midday` and skips the two evening-only steps: the weekend
bundle (built on the week's last session, which a Friday noon run would build before the session) and the heartbeat
counter-watch (it reads the 08:45 ET watcher, which has not run at 06:00 ET). Readers count days, not runs: a day is
an ET date, its state its newest run (vault layer_gate.by_day; critical_ledger.update per ET date).

Usage: python -m audit.publish_state [--midday]

Stdlib + git only on the publish path. Exit non-zero on any failure so the
scheduler logs it.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

REPO       = Path(__file__).parent.parent
STATE_FILE = REPO / "audit" / "state" / "latest.json"
BRANCH     = "audit-state"


def _git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def run_checks() -> None:
    r = subprocess.run([sys.executable, "-m", "audit.mechanical_checks",
                        "--emit-state", str(STATE_FILE)],
                       cwd=REPO, capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(f"mechanical_checks failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    print(r.stdout.strip().splitlines()[-1])


CHANNEL_CHECK, CHANNEL_NAME = 116, "The mail can be sent"


def stamp_alert_channel() -> None:
    """CHECK 116: log in where the app's mail is sent from, send nothing, and say in the state file whether it went (2026-12-25).

    The proof has been written twice a day since 2026-09, after eight days when a dead password sent every mail nowhere and the app logged each
    as harmless. Its reader was CHECK 73, in the CI audit; that was retired on 2026-11-07 (R011), and from then on nobody read it. A
    CRITICAL cannot be mailed when it is the mail that is down, so it is read where the state is: the page's audit card, the layer gate, and
    the line each finding gets in the next order (vault Vault/scripts/finding_lines.py, named on the next message to Claude)."""
    import json
    sys.path.insert(0, str(REPO))
    try:
        from backend.alerts import verify_email_channel
        ok, detail = verify_email_channel()
    except Exception as e:
        ok, detail = False, f"verify_email_channel unavailable: {e}"
    payload = json.loads(STATE_FILE.read_text())
    payload["alert_channel"] = {"ok": ok, "detail": detail,
                                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    payload["evaluated"] = sorted({*payload.get("evaluated", []), CHANNEL_CHECK})
    if not ok:
        payload.setdefault("findings", []).append([
            CHANNEL_CHECK, CHANNEL_NAME, "CRITICAL", "backend/alerts.py:verify_email_channel",
            f"{detail}: every mail the app sends goes nowhere (a halt, an unprotected position, a new critical, the weekly report). Most often "
            f"the app password: make a new one and put it in ALERT_SMTP_PASS in the host's .env."])
    STATE_FILE.write_text(json.dumps(payload, indent=1))
    print(f"Alert channel: {'ok' if ok else 'DEAD'} — {detail}", file=None if ok else sys.stderr)


CLOCK_CHECK, CLOCK_NAME = 117, "The computer's clock against an outside one"
CLOCK_WARNING = 5.0                                  # seconds off
TIME_SERVER = "time.google.com"


def _brokers_time() -> float:
    from backend.brokers.alpaca import _client
    return _client().get_clock().timestamp.timestamp()


def _servers_time() -> float:
    """A plain question to a time server; nothing in it says who asks."""
    import socket
    import struct
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        s.sendto(b"\x1b" + 47 * b"\0", (TIME_SERVER, 123))
        whole, part = struct.unpack("!II", s.recvfrom(64)[0][40:48])
    return whole - 2208988800 + part / 2 ** 32       # its seconds begin in 1900


def clock_ahead(outside=None) -> tuple[float | None, str]:
    """(how many seconds the computer's clock is ahead of an outside one, whose), the broker's first since our orders are judged by it; None
    and why when nobody answered. The question's own time is halved: what is left is right to a fraction of a second."""
    import time
    why = []
    for who, ask in outside or (("the broker's", _brokers_time), (f"{TIME_SERVER}'s", _servers_time)):
        try:
            began = time.time()
            told = ask()
            return (began + time.time()) / 2 - told, who
        except Exception as e:
            why.append(f"{who}: {type(e).__name__} {str(e)[:80]}")
    return None, "; ".join(why)


def stamp_clock() -> None:
    """CHECK 117: is the computer's clock right? (Niclas 2026-12-25: "behöver vi en check som kontrollerar klockan?")

    Every other check, the scheduler and every row's time read the same clock, so none of them can say that it is wrong. It goes back up to
    2.4 seconds about twice a minute from midnight to evening (measured 2026-12-25 on 54 hours of the system's journal), which is harmless and
    held by the suite's run with such a clock; what nobody would have noticed is a clock that is minutes off after the computer has slept."""
    sys.path.insert(0, str(REPO))
    ahead, who = clock_ahead()
    payload = json.loads(STATE_FILE.read_text())
    payload["clock"] = {"ahead": None if ahead is None else round(ahead, 2), "against": who, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    payload["evaluated"] = sorted({*payload.get("evaluated", []), CLOCK_CHECK})
    if ahead is None:
        level, text = "WARNING", f"no outside clock answered, so nobody knows whether this one is right ({who})"
    else:
        level = "WARNING" if abs(ahead) > CLOCK_WARNING else None
        text = (f"the computer's clock is {abs(ahead):.0f} seconds {'ahead of' if ahead > 0 else 'behind'} {who}: the gate, the exits and every row's time "
                f"follow it. `wsl --shutdown` in Windows, with no session under way, sets it right")
    if level:
        payload.setdefault("findings", []).append([CLOCK_CHECK, CLOCK_NAME, level, "audit/publish_state.py:clock_ahead", text])
    STATE_FILE.write_text(json.dumps(payload, indent=1))
    print(f"Clock: {'not read' if ahead is None else f'{ahead:+.2f} s'} against {who}")


def push_state() -> str:
    blob   = _git("hash-object", "-w", str(STATE_FILE))
    tree   = subprocess.run(["git", "mktree"], cwd=REPO, capture_output=True, text=True,
                            input=f"100644 blob {blob}\tlatest.json\n").stdout.strip()
    _git("fetch", "-q", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}", check=False)
    parent = _git("rev-parse", "-q", "--verify", f"refs/remotes/origin/{BRANCH}", check=False)
    msg    = f"audit state {datetime.now(timezone.utc).isoformat(timespec='seconds')}"
    args   = ["commit-tree", tree, "-m", msg] + (["-p", parent] if parent else [])
    commit = _git(*args)
    _git("push", "-q", "origin", f"{commit}:refs/heads/{BRANCH}")
    return commit


CRIT_ROUTED = REPO / "audit" / "state" / "critical_routed.json"


def route_criticals(now: datetime | None = None) -> None:
    """Dispatch this run's new CRITICAL findings, each with the action that goes with it.

    Until 2026-09-16 the only findings→email path was audit/alert_criticals.py
    inside the CI workflow, disabled since 08-10; a CRITICAL in latest.json went
    to the audit-state branch and nowhere else (consumer audit, ten rows, zero
    read on a kept schedule). CHECKs 77/78/79 were converted from level to event
    severities in the same commit so that what arrives here is news, not the
    same cumulative count nightly. SUPPRESSED and WARNING are not routed.

    2026-10-13 (Niclas: "alarm with no combination of action is just noise"): CHECK
    76 mailed the identical CRITICAL on 10-08, 10-09 and 10-12, and Niclas could not
    tell whether it had been addressed. A finding is now mailed once, the first run
    it appears (keyed on check, location and text, so a changed count or date is
    new), and the mail carries its proposed scope and says it waits in the weekend
    bundle. Unchanged repeats are not re-mailed; they stay in the bundle with their
    first_seen date. A finding that clears and comes back is mailed again.
    """
    import json
    from audit import bundle_scopes
    now = now or datetime.now(timezone.utc)
    payload = json.loads(STATE_FILE.read_text())
    crits = [f for f in payload.get("findings", []) if len(f) >= 5 and f[2] == "CRITICAL"]
    try:
        routed = json.loads(CRIT_ROUTED.read_text())
    except (FileNotFoundError, ValueError):
        routed = {}
    keyed = {f"{f[0]}|{f[3]}|{f[4]}": f for f in crits}
    new = {k: f for k, f in keyed.items() if k not in routed}
    held = {k: routed[k] for k in keyed if k in routed}
    CRIT_ROUTED.write_text(json.dumps(held, indent=1))   # cleared findings drop out
    if held:
        print(f"CRITICAL routing: {len(held)} unchanged since first mail "
              f"({', '.join(f'CHECK {keyed[k][0]} since {v[:10]}' for k, v in held.items())}) — "
              f"not re-mailed, in the weekend bundle")
    if not new:
        if not crits:
            print("CRITICAL routing: none")
        return

    def block(f) -> str:
        scope = bundle_scopes.BY_CHECK.get(int(f[0]))
        return (f"CHECK {f[0]} — {f[1]}\n  {f[3]}\n  {f[4]}\n  ACTION: "
                + (scope if scope else "NO PROPOSED SCOPE — write one in audit/bundle_scopes.py before the bundle day"))
    nums = ", ".join(str(f[0]) for f in new.values())
    body = (f"{len(new)} new CRITICAL finding(s) in the host audit run "
            f"{payload.get('generated_at', '?')} (commit {str(payload.get('host_commit', '?'))[:8]}):\n\n"
            + "\n\n".join(block(f) for f in new.values())
            + "\n\nEach waits in the weekend bundle (built on the week's last NYSE session) with its first-seen "
              "date; it is not mailed again while it stays unchanged."
            + "\n\nFull state: git show origin/audit-state:latest.json")
    print(f"CRITICAL routing: {len(new)} new finding(s) — CHECKs {nums}")
    try:
        sys.path.insert(0, str(REPO))
        from backend.alerts import _dispatch
        _dispatch(f"[APEX] Audit CRITICAL (new) x{len(new)}: CHECKs {nums}", body)
    except Exception as e:  # routing must never mask the publish result
        print(f"(CRITICAL dispatch failed: {e} — not recorded as mailed, retried next run)", file=sys.stderr)
        return
    CRIT_ROUTED.write_text(json.dumps({**held, **{k: now.isoformat() for k in new}}, indent=1))


WATCH_BRANCH = "heartbeat-watch"


def watcher_gap(due: str, record: dict | None) -> str | None:
    """The alert text if the off-host heartbeat watcher has not judged `due`, the session before today's, else None. Today's is
    not asked for: GitHub runs the watcher four to fourteen hours after its slot, so it may come after this does."""
    if record is None:
        return f"no watch record on origin/{WATCH_BRANCH} at all — the watcher has never recorded a run"
    if str(record.get("checked_date") or "") < due:
        return (f"the watcher's last recorded run is for {record.get('checked_date')} "
                f"({record.get('run', '?')}), not the session {due}")
    return None


WATCHER_RECORD = REPO / "audit" / "state" / "watcher.json"

# Off by decision (Niclas, 2026-09-29). GitHub delivers this repo's scheduled
# runs 6-7 h late (09-28: 15:49 and 16:13 ET for the 08:45 slots). The watcher
# then took skip-window and recorded nothing, so this mail would have fired every
# session night: an alert that fires every night becomes wallpaper. Since 2026-12-25
# the watcher judges whenever GitHub runs it, so a gap here is a gap. The check
# runs and records to watcher.json (/api/ops/window W column). Paper
# stakes: a missed day is not fatal, and Niclas checks the backend by eye after
# work (15-17 CEST). Re-enable together with the dead-man's switch (external
# ping service), [deferred: until real money goes into Alpaca].
WATCHER_GAP_ALERT = False


def _record_watcher(date: str, status: str, detail: str) -> None:
    """The counter-watch's own durable result (2026-09-29): its first real alert
    (09-28) was recorded nowhere on the host — the gap line went to stderr, which
    the caller discarded. /api/ops/window reads this file. Never raises."""
    import json
    try:
        WATCHER_RECORD.write_text(json.dumps({
            "date": date, "status": status, "detail": detail,
            "at": datetime.now(timezone.utc).isoformat()}, indent=2))
    except Exception as e:
        print(f"(watcher record not written: {e})", file=sys.stderr)


def check_watcher_ran() -> None:
    """Counter-watch for .github/workflows/session-heartbeat.yml (2026-09-26).

    The heartbeat watcher is itself a check that can go silent: GitHub drops
    delayed scheduled runs and disables scheduled workflows in a public repo
    after 60 days without activity. Each run that judged a session writes watch.json
    to origin/heartbeat-watch; this reads it at 16:33 ET and tells when the session
    before today's is not in it. Mutual, not total: a day the backend AND the watcher
    both fail is silent (this runs inside the backend's scheduler).
    """
    import json
    from audit._audit_core import last_due_session
    try:
        due = last_due_session("1633", 1).isoformat()
    except Exception as e:  # no calendar, or no session in a month: said, never a guess
        _record_watcher("", "error", f"the session before today's could not be told: {type(e).__name__}: {e}")
        print(f"Heartbeat watcher: not checked, {type(e).__name__}: {e}", file=sys.stderr)
        return
    _git("fetch", "-q", "origin", f"+refs/heads/{WATCH_BRANCH}:refs/remotes/origin/{WATCH_BRANCH}", check=False)
    raw = _git("show", f"refs/remotes/origin/{WATCH_BRANCH}:watch.json", check=False)
    try:
        record = json.loads(raw) if raw else None
    except ValueError:
        record = {"checked_date": f"unparseable watch.json: {raw[:80]}"}
    gap = watcher_gap(due, record)
    if gap is None:
        _record_watcher(due, "ran", f"judged {record.get('action', '?')}, {record.get('at_utc', '?')}")
        print(f"Heartbeat watcher: judged {due}")
        return
    _record_watcher(due, "gap", gap)
    print(f"HEARTBEAT WATCHER GAP: {gap}", file=sys.stderr)
    if not WATCHER_GAP_ALERT:
        print("(watcher-gap mail off by decision — recorded in watcher.json only)", file=sys.stderr)
        return
    try:
        sys.path.insert(0, str(REPO))
        from backend.alerts import _dispatch
        _dispatch("[APEX] Session heartbeat watcher did not judge the last session",
                  gap + "\n\nThe 08:45 ET check (.github/workflows/session-heartbeat.yml) "
                  "is the only thing that notices a backend that never started. Check the "
                  "Actions page: a dropped scheduled run, or the workflow disabled "
                  "(60-day inactivity rule, public repo).")
    except Exception as e:  # alerting must never mask the publish result
        print(f"(watcher-gap dispatch failed: {e})", file=sys.stderr)


def publish_bundle(now: datetime | None = None) -> None:
    """The week's last NYSE session only, Friday unless it is a holiday (2026-10-10): build the weekend bundle and mail it. Saturday
    maintenance reads it with the server down (audit/bundle.py). A build or mail
    failure is printed and never masks the publish result; CHECK 88 reads the
    bundle's age, so a Friday without one surfaces on the next audit."""
    sys.path.insert(0, str(REPO))
    from audit import bundle
    if not bundle.is_bundle_day(now):
        print("Weekend bundle: not the week's last NYSE session, not built")
        return
    b = bundle.build(write=True, now=now)
    c = b["counts"]
    print(f"Weekend bundle: {sum(c.values())} item(s) — " + ", ".join(f"{k} {v}" for k, v in c.items()))
    try:
        from backend.alerts import _dispatch
        _dispatch(f"[APEX] Weekend bundle — {sum(c.values())} item(s) to decide", bundle.render_text(b))
    except Exception as e:  # alerting must never mask the publish result
        print(f"(weekend bundle dispatch failed: {e})", file=sys.stderr)


def stamp_run(kind: str) -> None:
    """Which run this is, `evening` (the backend's 16:33 ET job) or `midday` (the 12:00 Stockholm task)."""
    import json
    payload = json.loads(STATE_FILE.read_text())
    payload["run"] = kind
    STATE_FILE.write_text(json.dumps(payload, indent=1))


def write_critical_ledger(night: str | None = None) -> None:
    """Every CRITICAL of tonight's run into the ledger the weekend bundle opens with (2026-11-21, audit/critical_ledger.py):
    before publish_bundle, so a Friday bundle carries every CRITICAL of the week, cleared or standing. A failure is
    printed and never masks the publish; the next night's run applies its own findings."""
    import json
    try:
        from audit import critical_ledger
        payload = json.loads(STATE_FILE.read_text())
        night = night or critical_ledger._night_of(payload) or datetime.now(ZoneInfo("America/New_York")).date().isoformat()
        # Runtime ledger-class alerts of the night (R160 a), folded in here so the ledger keeps one writer.
        led = critical_ledger.update(payload.get("findings", []) + critical_ledger.runtime_findings(night), night)
        # "open" is the episodes with no disposition (critical_ledger.open_items), not every episode the week keeps:
        # on 2026-11-23 this line read "2 open" over two episodes disposed 11-21 (81 fixed, 71 dated 12-05).
        print(f"CRITICAL ledger: {len(critical_ledger.open_items(led))} open, {len(led['items'])} in the ledger after {night}")
    except Exception as e:
        print(f"(CRITICAL ledger failed: {e!r})", file=sys.stderr)


def write_fill_reconcile() -> None:
    """Before the checks, so CHECK 89 reads tonight's comparison (2026-10-31). A failure leaves the old file,
    which CHECK 89 reports as stale; it never masks the publish."""
    try:
        sys.path.insert(0, str(REPO))
        from audit import fill_reconcile
        r = fill_reconcile.write()
        print(f"Fill reconcile: {r['rows']} rows, gap entries {r['entry_gap']:+.2f} exits {r['exit_gap']:+.2f}")
    except Exception as e:
        print(f"(fill reconcile failed: {e!r})", file=sys.stderr)


def write_fired() -> None:
    """The last day each check had a WARNING or CRITICAL, for the pyramid (question_map.fired_checks, 2026-12-25): the stored runs, and
    CHECKS.md's own dates from before they began (2026-09-12)."""
    from audit import bundle, question_map
    last = {r["num"]: r["last"] for r in bundle._registry_rows() if r["last"]}
    for n, day in bundle._state_history_last().items():
        last[n] = max(last.get(n, ""), day)
    question_map.FIRED.parent.mkdir(parents=True, exist_ok=True)
    question_map.FIRED.write_text(json.dumps({str(n): last[n] for n in sorted(last)}, indent=1) + "\n", encoding="utf-8")


def write_light() -> None:
    """G5's light (audit/light.py, R256 d). One that cannot be reckoned takes the old one away: the pyramid then says "not read"."""
    from audit import light
    try:
        print(f"G5's light: {light.said(light.write())}")
    except Exception as e:
        light.LIGHT.unlink(missing_ok=True)
        print(f"(G5's light was not written: {e!r})", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m audit.publish_state")
    ap.add_argument("--midday", action="store_true",
                    help="the 12:00 Stockholm run: stamps run=midday, skips the weekend bundle and the counter-watch")
    args = ap.parse_args([] if argv is None else argv)
    write_fill_reconcile()
    run_checks()
    stamp_alert_channel()
    stamp_clock()
    stamp_run("midday" if args.midday else "evening")
    commit = push_state()
    print(f"Published {STATE_FILE.relative_to(REPO)} → origin/{BRANCH} @ {commit[:8]} ({'midday' if args.midday else 'evening'} run)")
    route_criticals()
    write_critical_ledger()
    try:
        write_fired()
    except Exception as e:  # the pyramid says that it is unread; the publish has already gone out
        print(f"(which checks have fired was not written: {e!r})", file=sys.stderr)
    write_light()
    if args.midday:
        print("Midday run: weekend bundle and watcher counter-check are evening-only, skipped")
        return 0
    try:
        publish_bundle()
    except Exception as e:  # the bundle must never mask the publish result
        print(f"(weekend bundle failed: {e!r})", file=sys.stderr)
    try:
        check_watcher_ran()
    except Exception as e:  # the counter-watch must never mask the publish result
        _record_watcher(datetime.now(ZoneInfo("America/New_York")).date().isoformat(),
                        "error", f"counter-check raised: {e!r}")
        print(f"(watcher counter-check failed: {e})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:
        print(f"publish_state failed: {e}", file=sys.stderr)
        sys.exit(1)
