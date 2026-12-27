#!/usr/bin/env python3
"""
APEX Mechanical Checks — orchestrator.

Imports domain check modules and runs all checks. Writes findings to
audit/nightly-report-YYYY-MM-DD.md. Checks 1, 2 and 8 run mechanically in checks_code since 2026-11-29
(R010 ports; the CI-era LLM checks file was deleted the same day; 7 retired into M9).

Domain modules:
  checks_config  — CHECKs 4, 9, 11, 13, 21, 37, 40, 113  (config parity, drift, coverage, the three books' shared canon)
  checks_gate    — CHECKs 24, 25, 26, 28, 29, 38      (wiring, strings, silence)
  checks_data    — CHECKs 14, 15, 17, 22, 33, 35, 39, 44, 46, 47, 55, 56  (DB state, freshness, peak price, regime weight validation, profit-lock ratchet, IPO sentiment)
  checks_sector  — CHECKs 5, 27, 36, 41, 42, 43, 57    (GICS, sub-check rates, expansion, addition completeness, SIC/SECTORS parity)
  checks_code    — CHECKs 3, 6, 10, 12, 16, 30, 31, 45  (broker, tests, yfinance, wiring, static analysis)
  (CHECK 32 git sync lives directly here — it needs subprocess and is orchestrator-level)
"""
import ast
import json
import re
import subprocess
from pathlib import Path
from datetime import date, datetime, timedelta, timezone

from audit._audit_core import (REPO, TODAY, REPORT, findings, triggered, skipped, idle, SKIPPED, flag,
                               registry_cells, registry_sections, RegistryUnreadable)
from audit import checks_config, checks_gate, checks_data, checks_sector, checks_code


def _git_stdout_or_raise(argv: list) -> str:
    """git for the runner's own bookkeeping: a nonzero rc raises instead of
    reading as empty output. The retirement clock treated a failed `git log`
    as "no commits touched this check's files" (a retirement candidate), and
    host_commit would publish as "" — both silent before 2026-09-17."""
    r = subprocess.run(argv, cwd=REPO, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(argv[:3])} exited {r.returncode}: {r.stderr.strip()[-160:]}")
    return r.stdout


# ── CHECK 32 — Git sync divergence ───────────────────────────────────────────

# What a commit may change without changing what a book does: research modules (dated by name, never imported by the serving code:
# tests/test_check32_behind.py), the backtest's registers, tests and notes. Everything else counts as served, a new place too.
_C32_RESEARCH = re.compile(r"^(?:backend/backtest/(?:\w+_20\d\d_\d\d\.py|[^/]+\.(?:md|json|csv))|tests/|\.github/|\.claude/|[^/]+\.md$|\.gitignore$)")
_C32_WINDOW = [[8, 15], [16, 40]]        # scripts/market_window.sh, New York time


def _c32_last_window(now: datetime) -> tuple[datetime, datetime]:
    """The serving window that last began before `now`."""
    from audit.critical_ledger import NY, session_before
    now = now.astimezone(NY)
    day = now.date() + timedelta(days=1)
    while True:
        day = date.fromisoformat(session_before(day.isoformat()))
        start, end = (datetime(day.year, day.month, day.day, h, m, tzinfo=NY) for h, m in _C32_WINDOW)
        if start <= now:
            return start, end


def _c32_behind(log: str, now: datetime) -> tuple[str, str] | None:
    """What it means that the serving tree lacks commits that stand on origin/master: (severity, text), or None when it lacks none.
    `log`: git log --format=%x00%ct --name-only HEAD..origin/master.

    The tree is brought up between sessions, never under a running process, so a commit pushed while the window is open is
    where it should be. It is late when a whole session has been served without it (2026-12-25, Niclas: "Är vi klara med nedersta
    lagret q-ops?"; until then the count alone decided, and 19 commits of research read CRITICAL two days running)."""
    commits = []
    for part in log.split("\0")[1:]:
        at, *files = [x for x in part.splitlines() if x.strip()]
        commits.append((datetime.fromtimestamp(int(at), timezone.utc), files))
    if not commits:
        return None
    start, end = _c32_last_window(now)
    served = [t for t, files in commits if any(not _C32_RESEARCH.match(f) and not f.startswith("audit/") for f in files)]
    checks = [t for t, files in commits if any(f.startswith("audit/") for f in files)]
    n, up = len(commits), "bring it up between sessions: git merge --ff-only origin/master"
    missed = [t for t in served if t <= start]
    if missed:
        return "CRITICAL", (f"the session of {start:%Y-%m-%d} was served without {len(missed)} commit(s) of what the books run on that stood on "
                            f"origin/master before it began; {n} behind in all; {up} (what waits for its day stands on a branch, not on master)")
    if served and now >= end:
        return "WARNING", f"{len(served)} of {n} commit(s) behind change what the books run on, and the next session starts without them; {up}"
    if checks and now - min(checks) > timedelta(days=1):
        return "WARNING", f"{n} commit(s) behind; the checks and the page's registers run {(now - min(checks)).days} day(s) old; {up}"
    if served:
        return "INFO", f"{len(served)} of {n} commit(s) behind change what the books run on, pushed after the session began; they wait for it to end"
    return "INFO", f"{n} commit(s) behind, none of them in what the books run on" + (f"; {len(checks)} change the checks or the registers" if checks else "")


def check32(now: datetime | None = None):
    """
    CHECK 32 — the serving tree against origin/master, both ways, and nothing uncommitted.

      1. Behind: by what the missing commits change and when they were pushed (_c32_behind): CRITICAL when a whole session was
         served without a change to what the books run on, WARNING when the next one would be, INFO for the rest.
      2. Ahead: dev commits sitting unpushed are invisible to anyone reading origin. CRITICAL if >3 ahead, WARNING if 1–3.
      3. Uncommitted files in the working tree: they silently persist across sessions and are invisible to the history. WARNING.

    Prevented by: 2026-05-09. 26 nightly commits accumulated on origin over 25 days
    while 19 dev commits sat unpushed. Extended 2026-05-12: nightly agent wrote 14
    files (frontend + backend) on May 9 without committing.

    Note on deployment: the ahead count is only meaningful when this
    check runs against a local dev checkout — in CI (.github/workflows/nightly-audit.yml),
    `actions/checkout` clones origin/master itself, so HEAD==origin/master by
    construction and ahead is always 0 there. CI can never observe a developer's
    unpushed local commits; this assertion only does its job when invoked from
    the local machine that might be holding them (2026-06-23: 15 local commits
    sat unpushed for ≥12 days, undetected, because the original check only ever
    measured the behind direction and only ever ran in CI).
    """
    name = "Git sync divergence"
    try:
        found = _c32_behind(_git_stdout_or_raise(["git", "log", "--format=%x00%ct", "--name-only", "HEAD..origin/master"]),
                            now or datetime.now(timezone.utc))
    except Exception as e:
        flag(32, name, "WARNING", ".git/", f"Could not read what origin/master holds beyond HEAD — fetch may have failed ({type(e).__name__}: {e})")
        return
    if found:
        flag(32, name, found[0], ".git/", found[1])

    try:
        result = subprocess.run(
            ["git", "rev-list", "--count", "origin/master..HEAD"],
            cwd=REPO, capture_output=True, text=True, timeout=15,
        )
        ahead = int(result.stdout.strip()) if result.returncode == 0 else None
    except Exception:
        ahead = None

    if ahead is None:
        flag(32, "Git sync divergence", "WARNING", ".git/",
             "Could not determine commits ahead of origin/master — fetch may have failed")
    elif ahead > 3:
        flag(32, "Git sync divergence", "CRITICAL", ".git/",
             f"Local master is {ahead} commits ahead of origin/master — unpushed dev work; "
             f"push before it accumulates further (only detectable when this check runs locally, not in CI)")
    elif ahead > 0:
        flag(32, "Git sync divergence", "WARNING", ".git/",
             f"Local master is {ahead} commit(s) ahead of origin/master — push dev commits after session close")

    try:
        dirty = subprocess.run(
            ["git", "diff", "--name-only", "HEAD"],
            cwd=REPO, capture_output=True, text=True, timeout=15,
        )
        # rc ignored before 2026-09-17: a failed `git diff` has the same empty
        # stdout as a clean tree, and read as 0 uncommitted files.
        uncommitted = [l for l in dirty.stdout.splitlines() if l.strip()] if dirty.returncode == 0 else None
        count = len(uncommitted) if uncommitted is not None else None
    except Exception:
        count = None

    if count is None:
        flag(32, "Git sync divergence", "WARNING", ".git/",
             "Could not count uncommitted changes — git diff HEAD failed")
    elif count > 0:
        flag(32, "Git sync divergence", "WARNING", ".git/",
             f"{count} uncommitted file(s) in working tree — changes will be lost or skipped on next nightly run")


# ── Check registry updater ────────────────────────────────────────────────────

def _is_liveness_value(v: str) -> bool:
    """A registry liveness cell is a date or an em-dash. Nothing else."""
    if v == "—":
        return True
    try:
        date.fromisoformat(v)
        return True
    except ValueError:
        return False


def update_registry():
    checks_path = REPO / "audit/CHECKS.md"
    if not checks_path.exists():
        return

    today            = date.today().isoformat()
    lines            = checks_path.read_text().splitlines()
    new_lines        = []
    guarded: list = []
    skipped_nums = {s[0] for s in skipped}
    idle_nums = {s[0] for s in idle}
    try:
        registry_sections("\n".join(lines))      # a missing heading: never write blind
    except RegistryUnreadable as e:
        flag(18, "Audit pipeline completeness", "CRITICAL", "audit/CHECKS.md",
             f"registry liveness not written: {e}")
        return
    in_active = True

    for line in lines:
        if line == "## Pending Checks":
            in_active = False                       # only active rows carry liveness (2026-12-16)
        parts = registry_cells(line)
        if in_active and len(parts) >= 9 and parts[1].isdigit():
            num  = int(parts[1])
            name, added, prompted, files = parts[2], parts[3], parts[4], parts[5]
            # control (2026-09-30): kept verbatim. This writer used to rebuild every
            # row as exactly seven cells, which would have deleted it on first run.
            control = parts[8] if len(parts) >= 10 else ""
            # Guard (2026-09-23): this writer replaces parts[6]/parts[7] wholesale.
            # Seven rows (9, 13, 45, 70, 77, 78, 79) carry design amendments inside
            # the last_clean cell — CHECK 45's is 822 characters — because the cell
            # was used as a notes field while this producer was disabled (no CI run
            # since 2026-06-27). A clean run would have overwritten each with a bare
            # date and deleted the rationale silently. A destructive writer must not
            # assume its field's content type: refuse the row, keep it verbatim, and
            # say so at CRITICAL rather than discarding text nobody can recover.
            if not (_is_liveness_value(parts[6]) and _is_liveness_value(parts[7])):
                guarded.append(num)
                new_lines.append(line)
                continue
            if num in skipped_nums or (num in idle_nums and num not in triggered):
                lt, lc = parts[6], parts[7]      # did not evaluate, or nothing to judge: neither triggered nor clean
            else:
                lt = today if num in triggered else parts[6]
                lc = parts[7] if num in triggered else today
            # Retirement by silence removed (2026-09-30). "No trigger in 90 days while its
            # files changed" named quiet checks as retirement candidates — but a check
            # that never fired may be guarding something real and rare (the overflow
            # path read as unreachable on 0 rows, 09-27, fired 09-29). Retirement now
            # goes by the ledger: broken control not worth fixing, guarded path gone, or
            # a run of false alarms with no catch. Quiet-and-armed stays.
            new_lines.append(f"| {num} | {name} | {added} | {prompted} | {files} | {lt} | {lc} | {control} |")
        else:
            new_lines.append(line)

    checks_path.write_text("\n".join(new_lines) + "\n")
    # Flagged after the loop, never inside it: flag() mutates `triggered`, which
    # the loop reads to decide every later row's last_triggered/last_clean.
    for num in guarded:
        flag(num, _registry_names().get(num, f"check {num}"), "CRITICAL", "audit/CHECKS.md",
             f"registry row {num}: last_triggered/last_clean is not a date or — , so the "
             f"liveness columns were NOT updated for this check. A design note is being kept "
             f"in a machine-owned cell; move it to a notes column or the check's docstring. "
             f"Until then this check's liveness is frozen.")
    return []


# ── Report writer ─────────────────────────────────────────────────────────────

# Clean-row generation. _ALL_CHECKS is DERIVED from what each module's run()
# actually calls (2026-09-11) — the hand-maintained set below had drifted 26
# checks behind execution (43, 44, 46–56, 58–69 ran but rendered no ✓ row when
# clean, so a clean check was indistinguishable from an unregistered one).
# Names come from CHECKS.md's table, with _CHECK_NAMES as the fallback.
def _executed_checks() -> set:
    nums = set()
    for mod in (checks_config, checks_gate, checks_data, checks_sector, checks_code):
        tree = ast.parse(Path(mod.__file__).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "run":
                for call in ast.walk(node):
                    if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                        m = re.fullmatch(r"check(\d+)", call.func.id)
                        if m:
                            nums.add(int(m.group(1)))
    nums.add(32)  # check32 lives in this module
    if _state_merged:
        nums.add(73)  # evaluated only in merge_state()
    return nums


def _registry_names() -> dict:
    names = {}
    path = REPO / "audit/CHECKS.md"
    if path.exists():
        sec = registry_sections(path.read_text())
        for parts in sec["active"] + sec["pending"]:   # an active row's name wins over a Pending one
            names.setdefault(int(parts[1]), parts[2])
    return names


_ALL_CHECKS_LEGACY = {
    3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15, 16, 17,
    21, 22, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33,
    35, 36, 37, 38, 39, 40, 41, 42, 45, 57, 74,
}

_CHECK_NAMES_LEGACY = {
    3:  "Fractional qty",
    4:  "Config parity",
    5:  "Sector name strings",
    6:  "Test DB isolation",
    9:  "Config value drift",
    10: "Ticker data coverage",
    11: "NaN/null pipeline",
    12: "L6 REVIEW context parity",
    13: "Undisclosed config change",
    14: "EOD regime freshness",
    15: "Calibration freshness",
    16: "yfinance scalar extraction",
    17: "Sentiment cache freshness",
    21: "Overflow increment range",
    22: "Yahoo data pipeline health",
    24: "Chain-runner wiring",
    25: "gate_decision string parity",
    26: "Pre-filter / L3 SCORE threshold-source parity",
    27: "GICS classification parity",
    28: "EXCLUDED_SECTORS gate wiring",
    29: "Live sector exposure cap wiring",
    30: "Startup live regime exit reconciliation",
    31: "Live bracket TIF and exit reconciliation",
    32: "Git sync divergence",
    33: "Bayesian multiplier health",
    35: "PCR collection freshness",
    36: "L5 POSITIONING sub-check pass rates",
    37: "Promote exclusion integrity",
    38: "Live entry absence-of-activity",
    39: "Live peak_price integrity",
    40: "Config coverage audit",
    41: "New-sector integrity",
    42: "New-sector integrity",
    45: "Static code analysis",
    57: "SIC_TO_SECTOR/SECTORS parity",
    74: "Decaying date-comparison test shape",
}


# Checks whose INFO line says what they read when nothing was wrong (the false-clear review, 2026-12-16: a check that found
# nothing shows that it looked). They raise a WARNING or CRITICAL when something is. The report lists them as read, and does
# not count them as information (Niclas 2026-12-23: "Dessutom många info checks").
READ_AND_CLEAN = {1, 2, 8, 18, 20, 72, 77, 78, 83, 84, 87, 95, 100, 102, 103, 104, 105, 106, 108, 113}


def write_report(retirement_candidates: list) -> None:
    REPORT.parent.mkdir(exist_ok=True)
    _ALL_CHECKS = _executed_checks() | _ALL_CHECKS_LEGACY
    _CHECK_NAMES = {**_registry_names(), **_CHECK_NAMES_LEGACY}

    rows = []
    skipped_nums = {s[0] for s in skipped}
    for num in sorted(_ALL_CHECKS):
        if num not in triggered and num not in skipped_nums:
            rows.append(f"| {num} {_CHECK_NAMES.get(num, f'CHECK {num}')} | ✓ | — | — | — |")

    read = [f for f in findings if f[2] == "INFO" and f[0] in READ_AND_CLEAN]
    for num, name, sev, file_line, finding in sorted((f for f in findings if f not in read), key=lambda x: x[0]):
        rows.append(f"| {num} {name} | {'·' if sev == 'INFO' else '⚠'} | {sev} | {file_line} | {finding} |")
    for num, name, _, file_line, finding in sorted(read, key=lambda x: x[0]):
        rows.append(f"| {num} {name} | ✓ | READ | {file_line} | {finding} |")

    # SKIPPED: the check could not evaluate (runtime data file absent in this
    # environment). Not a finding, not a pass — kept out of the issue count.
    for num, name, file_line, reason in sorted(skipped, key=lambda x: x[0]):
        rows.append(f"| {num} {name} | ○ | {SKIPPED} | {file_line} | {reason} |")

    retire_section = "None"
    if retirement_candidates:
        retire_section = "\n".join(
            f"CHECK {n} ({name}) — {days} days since last triggered"
            for n, name, days in retirement_candidates
        )

    n_crit = sum(1 for _, _, s, _, _ in findings if s == "CRITICAL")
    n_warn = sum(1 for _, _, s, _, _ in findings if s == "WARNING")
    n_info = sum(1 for _, _, s, _, _ in findings if s == "INFO") - len(read)
    n_supp = sum(1 for _, _, s, _, _ in findings if s == "SUPPRESSED")
    n_skip = len({s[0] for s in skipped})

    content = f"""# Batman's Report — {TODAY}
{len(findings) - len(read)} issues: {n_crit} critical, {n_warn} warnings, {n_info} info, {n_supp} suppressed — {len({f[0] for f in read})} check(s) read their data and found nothing — {n_skip} check(s) SKIPPED (could not evaluate: runtime data absent in this environment)

| Check | Status | Sev | File:line | Finding |
|-------|--------|-----|-----------|---------|
""" + "\n".join(rows) + f"""

## Retirement Candidates
{retire_section}
"""
    REPORT.write_text(content)
    print(f"Mechanical checks done. {len(findings)} finding(s). Report: {REPORT.name}")


# ── Entry point ───────────────────────────────────────────────────────────────

# ── State-report split (2026-09-11) ──────────────────────────────────────────
# The nightly workflow runs on ubuntu-latest where apex.db and the app-written
# data files don't exist, so every state-reading check is SKIPPED there. The
# split: the app's host runs the same checks nightly with the data present and
# publishes findings as JSON (`--emit-state`, pushed to the orphan branch
# `audit-state` by audit/publish_state.py); CI fetches that file and merges it
# (`--merge-state`) so the report carries real state findings. CI stays the
# side that runs regardless of the app — if the state file is older than
# STATE_MAX_AGE_HOURS, CHECK 73 fires CRITICAL from *outside* the app's failure
# domain. That is the audit-runner liveness watchdog, as a property of the
# split rather than a separate thing to keep alive.

STATE_MAX_AGE_HOURS = 36
_state_merged = False


def emit_state(path: Path) -> None:
    from datetime import datetime, timezone
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host_commit": _git_stdout_or_raise(["git", "rev-parse", "--short", "HEAD"]).strip(),
        "findings": [list(f) for f in findings],
        "skipped":  [list(s) for s in skipped],
        "idle":     [list(s) for s in idle],   # ran, nothing due to judge (2026-12-16): its own state, never clean
        "evaluated": sorted(_executed_checks() - {s[0] for s in skipped}),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1))
    print(f"State emitted: {len(findings)} finding(s), {len(skipped)} skipped, {len(idle)} idle, "
          f"{len(payload['evaluated'])} evaluated → {path}")


def merge_state(path: Path) -> None:
    """Fold the host's state findings into this run; CHECK 73 on staleness."""
    from datetime import datetime, timezone
    global _state_merged
    _state_merged = True
    if not path.exists():
        flag(73, "Audit-runner liveness watchdog", "CRITICAL", str(path),
             "no state report fetched — the app host has never published one, or the "
             "audit-state branch fetch failed. State-reading checks did not evaluate.")
        return
    try:
        payload = json.loads(path.read_text())
        generated = datetime.fromisoformat(payload["generated_at"])
    except Exception as e:
        flag(73, "Audit-runner liveness watchdog", "CRITICAL", str(path),
             f"state report unreadable: {e}")
        return
    age_h = (datetime.now(timezone.utc) - generated).total_seconds() / 3600
    if age_h > STATE_MAX_AGE_HOURS:
        flag(73, "Audit-runner liveness watchdog", "CRITICAL", str(path),
             f"state report is {age_h:.0f}h old (generated {payload['generated_at']}, "
             f"host commit {payload.get('host_commit', '?')}) — the app host's nightly "
             f"publish has not run for >{STATE_MAX_AGE_HOURS}h. App down, scheduler job "
             f"dead, or push failing. State-reading checks did not evaluate.")
        return
    # The host's alert channel is the last link of both watchdog directions.
    # It is verified by SMTP login nightly (no mail sent); dead → CRITICAL here,
    # delivered through CI's own secrets, which don't share the host's .env.
    ch = payload.get("alert_channel")
    if not ch:
        flag(73, "Audit-runner liveness watchdog", "WARNING", str(path),
             "state report carries no alert_channel proof — host publish_state.py predates the check")
    elif not ch.get("ok"):
        flag(73, "Audit-runner liveness watchdog", "CRITICAL", str(path),
             f"host alert channel DEAD (checked {ch.get('checked_at', '?')[:16]}): {ch.get('detail')} — "
             f"every app alert (trades, loss cap, unreconciled positions, data gaps) is going nowhere. "
             f"Regenerate ALERT_SMTP_PASS in the host's .env.")
    # Fresh: replace only this run's SKIPPED rows with the host's results for
    # those same checks. CI stays authoritative for everything it could
    # evaluate itself (code-shape checks run in both places; merging both
    # would double every finding).
    take = {s[0] for s in skipped} & set(payload.get("evaluated", []))
    skipped[:] = [s for s in skipped if s[0] not in take]
    for num, name, sev, file_line, finding in payload.get("findings", []):
        if num in take:
            flag(num, name, sev, file_line, f"{finding} [host, {payload['generated_at'][:16]}]")
    print(f"State merged: {age_h:.1f}h old, {len(take)} check(s) taken from host")


def main(argv: list[str] | None = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--emit-state", type=Path, metavar="PATH",
                    help="write findings/skipped as JSON and exit — no report, no registry write")
    ap.add_argument("--reach", action="store_true",
                    help="with --emit-state: also what a check looked for in the code and does not find there any more")
    ap.add_argument("--merge-state", type=Path, metavar="PATH",
                    help="fold a host-published state JSON into this run before reporting")
    args = ap.parse_args(argv)

    from contextlib import nullcontext

    from audit import pattern_reach
    reach = pattern_reach.Reach(pattern_reach.modules()) if args.reach else None
    with reach.watch() if reach else nullcontext():
        checks_config.run()
        checks_gate.run()
        checks_data.run()
        checks_sector.run()
        checks_code.run()
    check32()
    if args.emit_state:
        emit_state(args.emit_state)
        if reach:
            state = json.loads(args.emit_state.read_text())
            state["blind"] = reach.blind(json.loads(pattern_reach.MEASURE.read_text(encoding="utf-8")))
            args.emit_state.write_text(json.dumps(state, indent=1))
        return
    if args.merge_state:
        merge_state(args.merge_state)
    retirement_candidates = update_registry()
    write_report(retirement_candidates or [])


if __name__ == "__main__":
    main()
