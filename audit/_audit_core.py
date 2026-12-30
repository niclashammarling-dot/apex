"""
Shared state and helpers for APEX mechanical checks.

Imported by all domain check modules. findings/triggered are module-level
globals — all domain modules run in the same process and share this state.
"""
from datetime import date, timedelta
from pathlib import Path
import re
import subprocess

REPO    = Path(__file__).parent.parent
TODAY   = date.today().isoformat()
REPORT  = REPO / "audit" / f"nightly-report-{TODAY}.md"

findings: list  = []   # (check_num, check_name, sev, file_line, finding)
triggered: set  = set()
skipped: list   = []   # (check_num, check_name, file_line, reason) — check did NOT evaluate
idle: list      = []   # (check_num, check_name, file_line, reason) — check ran, nothing was due to judge (not clean)
SKIPPED         = "SKIPPED"


_CELL_SPLIT = re.compile(r"(?<!\\)\|")
REGISTRY_HEADINGS = {"pending": "## Pending Checks", "retired": "## Retired Checks"}


class RegistryUnreadable(Exception):
    """audit/CHECKS.md lacks a section heading the readers split on."""


def registry_cells(line: str) -> list[str]:
    """A CHECKS.md table row split into stripped cells on UNESCAPED pipes. Prose in a
    cell may quote a regex with `\\|` (row 79 does); a plain split("|") shifted every
    later cell of that row, and only the 2026-09-23 guard kept the writer from
    rewriting it with its prose read as the files column (found 2026-09-30)."""
    return [p.strip() for p in _CELL_SPLIT.split(line)]


def registry_sections(text: str) -> dict[str, list[list[str]]]:
    """The one definition of CHECKS.md's sections (2026-12-16): every reader of the registry
    splits it here, so no two readers can draw the border in different places.

    Before this, question_map read everything above "## Retired" as active (Pending included)
    while the controls test stopped at "## Pending Checks", and `_registry_names` read the whole
    file, so Pending 64 (lr_ticker_balance) named the findings of the built CHECK 64
    (bayes_margin drift). Returns {"active", "pending", "retired"}: the numbered rows of each
    section as cell lists (registry_cells). A missing heading raises: a reader never guesses."""
    lines = text.splitlines()
    try:
        p = lines.index(REGISTRY_HEADINGS["pending"])
        r = lines.index(REGISTRY_HEADINGS["retired"])
    except ValueError as e:
        raise RegistryUnreadable(f"audit/CHECKS.md: section heading missing ({e})") from None
    if not p < r:
        raise RegistryUnreadable("audit/CHECKS.md: Pending must come before Retired")

    def rows(block):
        out = []
        for line in block:
            if line.startswith("|"):
                cells = registry_cells(line)
                if len(cells) > 2 and cells[1].isdigit():
                    out.append(cells)
        return out
    return {"active": rows(lines[:p]), "pending": rows(lines[p:r]), "retired": rows(lines[r:])}


# What may stand no longer than a day (Niclas 2026-12-30: "Vilka larm får aldrig stå mer än ett dygn innan det är katastrof? Dessa är
# criticals"). CRITICAL is a fault where one more trading day can lose money that no brake stops, leaves something at the broker the book does
# not know, lets a purchase through that no rule let through, or leaves us without the alarm that would have said so. Everything else is a
# WARNING, which may stand three days (vault Vault/scripts/layer_gate.py). Until then 61 checks could say CRITICAL; from 2026-09-12 to 12-30
# 18 of them did, and one of those was a danger (CHECK 83, a second server that placed three live orders). A check outside this list that
# says CRITICAL, or one in it that no longer can, is refused by tests/test_critical_register.py.
MAY_BE_CRITICAL = {
    24:  "a purchase goes through though nobody asked the locks, or the brakes on the whole account",
    29:  "the cap per sector is not reckoned, so one sector can take the whole account",
    31:  "the stop losses lapse at the close, and the positions stand without them the next day",
    66:  "the broker holds something the book does not know, or the other way round: nothing sells it, and no brake counts it",
    73:  "nobody has read the audit from outside for a day and a half (only in the retired CI run)",
    83:  "two servers trade on the same account: every order can be placed twice",
    89:  "an order was sent and nobody knows whether it stands at the broker",
    92:  "a position without a stop loss that works, or sold short: the loss has no end",
    102: "live bought what a rule had refused",
    104: "a critical that nobody has acted on",
    116: "no mail can be sent, so none of the others is told",
}


def flag(check_num: int, check_name: str, sev: str, file_line: str, finding: str) -> None:
    findings.append((check_num, check_name, sev, file_line, finding))
    triggered.add(check_num)


MAY_STAND = {"CRITICAL": 1, "WARNING": 3}        # days in a row a finding may stand (R196, R189); read by audit/light.py


def ny_today() -> date:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/New_York")).date()


def event_level(day: str, today: date | None = None) -> str:
    """The level of something that has happened and cannot be undone, by its `day` (YYYY-MM-DD…, New York): WARNING that day and the two after,
    then INFO for as long as the check's window shows it. A WARNING may stand three days (R189), and one read back over a week stood a week
    whatever was done about it (2026-12-30). What carries it on is the line each finding gets in the day's order (vault finding_lines.py)."""
    return "WARNING" if ((today or ny_today()) - date.fromisoformat(day[:10])).days < MAY_STAND["WARNING"] else "INFO"


def require_source(check_num: int, check_name: str, path: Path) -> bool:
    """
    Gate a check on a tracked repo file it reads (source, config, tests/). True if present; if absent, a WARNING
    that the check did not evaluate, and False so the caller returns.

    Why (2026-12-16, the false-clear review; form ruled 2026-12-08, class A of the guard-return list): fifteen
    `if not path.exists(): return` guards over tracked files read as clean in the pyramid, so a rename would have
    turned each check blind and green at once (CHECK 5's shape). A tracked file is never absent by design, so its
    absence is a WARNING, not require_data_file's SKIPPED (runtime data that CI never has).
    """
    if path.exists():
        return True
    try:
        where = str(path.resolve().relative_to(REPO.resolve()))
    except ValueError:
        where = str(path)
    flag(check_num, check_name, "WARNING", where,
         f"CHECK {check_num} did not evaluate: {where} is gone (renamed or deleted?)")
    return False


def nothing_to_judge(check_num: int, check_name: str, file_line: str, reason: str) -> None:
    """
    Record that a check ran and had nothing due to judge (a weekend, no session in its window, a change not yet
    started). The published state carries it as `idle`, which the pyramid shows as its own state, never as clean.

    Why (2026-12-16; class B of the 2026-12-08 guard-return list, ruled "a state of its own, not clean"): a bare
    return on "nothing to judge" rendered as clean, the same label as a check that read its data and found it fine.
    """
    idle.append((check_num, check_name, file_line, reason))


def require_data_file(check_num: int, check_name: str, path: Path, hint: str = "") -> bool:
    """
    Gate a check on a runtime data file (apex.db, data/*.json markers, …).

    Returns True if the file is present. If absent, records a SKIPPED row —
    a third report state, distinct from ✓ and from any finding — and returns
    False so the caller can `return` without evaluating.

    Why this exists (2026-09-11): the nightly audit runs on ubuntu-latest from
    a fresh checkout where apex.db and every app-written data file are absent.
    Seventeen checks answered that with a bare `if not db.exists(): return`,
    which the report rendered as ✓ — 69 committed CI reports showed green rows
    for checks that never read anything. A SKIPPED row says "this check could
    not run" instead of "this check ran and found nothing"; those are different
    facts and must not share a label. SKIPPED is neither triggered (no
    retirement-clock reset) nor clean (no last_clean advance) in CHECKS.md.

    Use this at every runtime-data site — never hand-write the exists/return
    branch. A new check inherits the correct behaviour by calling this.
    """
    if path.exists():
        return True
    try:
        rel = str(path.relative_to(REPO))
    except ValueError:
        rel = str(path)
    reason = f"{rel} not present — check did not evaluate"
    if hint:
        reason += f" ({hint})"
    skipped.append((check_num, check_name, rel, reason))
    return False


def _most_recent_trading_day(ref: date | None = None) -> date:
    """The newest NYSE session on or before ref (default: today).

    Used for staleness checks that run at ~4 AM before market open — a
    today-only check would always flag because today's data doesn't exist yet.
    Until 2026-12-27 it was the newest weekday: on the Monday after a holiday Friday it named the closed day, and CHECK 33 and 35 would
    have said at noon on 12-28 that the gate and the put/call collection had missed Christmas Day.
    """
    import pandas_market_calendars as mcal
    d = ref or date.today()
    return mcal.get_calendar("NYSE").schedule(start_date=d - timedelta(days=14), end_date=d).index[-1].date()


#
# ── Trailing-window anchors: the convention ───────────────────────────────────
#
# THE RULE. A trailing-window check's end anchor must be justified by when its
# own data source becomes due — never inherited from a sibling check because
# the code looked similar. Two checks that read different producers on
# different schedules need different anchors even when both say "trailing 3".
#
# Why this is written here rather than in one check's docstring (2026-09-23):
# CHECKs 77 and 78 shipped in the same week with the identical anchor,
# `_most_recent_trading_day(today - 1)`. For 77 that is correct and its
# docstring says why — `eod_regime` writes a session's posterior at 08:30 ET
# the *next* morning, so today's row genuinely is not due when the audit runs.
# CHECK 78 copied the anchor without checking its own producer: `collect_pcr`
# runs at 16:30 ET the *same* day, four minutes before the audit's 16:33 ET
# slot. So 78 excluded a session that was already due and could not report a
# failed collection on the night it failed — it first fired the following
# night. Nothing was wrong with the arithmetic; the window was exactly three
# sessions. The justification was borrowed, and no docstring anywhere declared
# which convention a new check should follow, so the next author would copy
# whichever sibling they read first.
#
# Scope. This applies to windows over *sessions* keyed to a producer's
# schedule. CHECKs 81 and 83 use plain calendar windows (`today - N days`)
# over row timestamps and include today — that is a different question (how
# far back do I read rows that already exist) and is not governed by this
# rule. Do not "align" them to it.
#
def last_due_session(due_et: str, due_offset_sessions: int = 0, now_et=None) -> date | None:
    """
    Most recent NYSE session whose data is actually due by now.

    due_et               "HHMM" ET, the producer's own slot.
    due_offset_sessions  0 = session S is due at due_et on S itself
                         (CHECK 78: collect_pcr, 16:30 ET same day;
                          CHECK 82: the window's own close, 16:40 ET).
                         1 = S is due at due_et on the session *after* S
                         (CHECK 77: eod_regime, 08:30 ET next morning FOR the
                          previous session).

    Returns None if no session in the lookback is due yet (fresh series, or a
    long holiday run) — callers should treat that as "nothing to judge".

    now_et  injectable for tests and for replaying a past run; defaults to now.

    Half-day closes are not modelled: every current producer's slot is after
    the 13:00 ET early close as well as the 16:00 ET regular one, so the
    distinction does not bite. It would for a producer slotted intraday.
    """
    from datetime import datetime, timedelta as _td
    from zoneinfo import ZoneInfo
    import pandas_market_calendars as mcal

    now_et = now_et or datetime.now(ZoneInfo("America/New_York"))
    sched  = mcal.get_calendar("NYSE").schedule(
        start_date=now_et.date() - _td(days=40), end_date=now_et.date() + _td(days=10))
    sessions = list(sched.index.date)
    for i in range(len(sessions) - 1, -1, -1):
        j = i + due_offset_sessions
        if j >= len(sessions):
            continue                      # the session that would make S due hasn't happened
        due_day = sessions[j]
        if due_day < now_et.date() or (due_day == now_et.date()
                                       and now_et.strftime("%H%M") >= due_et):
            return sessions[i]
    return None


def run_tool(check_num: int, check_name: str, argv: list, *, ok_rc=(0,), timeout: int = 60,
             **kw):
    """
    Run an external tool for a check and refuse to read failure as "clean".

    Returns the CompletedProcess when the return code is in ok_rc; otherwise
    records a SKIPPED row ("<tool> did not run") and returns None so the caller
    can `return` without evaluating. A tool that failed to run produces the
    same empty stdout as a tool that ran and found nothing; every site that
    parsed stdout without looking at the return code rendered ✓ under both.

    Why this exists (2026-09-16/17): CHECK 45's ruff pass called `python3 -m
    ruff`, which resolved to the venv interpreter without ruff — rc 1, empty
    stdout, zero findings, green on every scheduled run for the life of the
    sub-check. The grep the next day found the same shape at eight more sites
    (git log/show/diff in CHECKs 9, 12, 32's dirty count, the retirement
    clock, host_commit). Third silent-skip class after file-absent
    (require_data_file) and zero-rows: tool-missing. Fixing one site leaves
    the next to be found the same way, so this is the class fix.

    ok_rc: return codes that mean "ran"; ruff uses 1 for "findings present",
    grep uses 1 for "no match" — pass (0, 1) for those.
    """
    kw.setdefault("cwd", REPO)
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    try:
        r = subprocess.run(argv, timeout=timeout, **kw)
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        skipped.append((check_num, check_name, str(argv[0]),
                        f"{argv[0]} did not run: {e.__class__.__name__}: {e}"))
        return None
    if r.returncode not in ok_rc:
        err = (r.stderr or "").strip().splitlines()
        skipped.append((check_num, check_name, str(argv[0]),
                        f"{' '.join(map(str, argv[:3]))} exited {r.returncode}"
                        f"{' — ' + err[-1][:160] if err else ''}; nothing evaluated"))
        return None
    return r
