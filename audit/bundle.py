"""
The Friday weekend bundle (2026-10-10): every APEX fault that needs a decision,
in one dated list, built at the end of Friday's publish and decided at weekend
maintenance with the server down.

Niclas 2026-10-10: "All apex faults must find a way to the weekend bundle and be
fixed before next weeks market opens"; "Smart proposal for the end of Friday,
that's when the info is fresh. Saturday is for work when server is down"; "we
don't want automatic removals from the code ... it may surface things ... for us
to decide on weekends"; "mark maintenance items with todo, that marks work for
bundle on weekends".

Found the same day: WARNING findings had no reader since the CI audit stopped on
06-27 (only CRITICAL is mailed), TODO comments lost their only reader (the CI LLM
check) on the same day, and a whole-codebase sweep found columns, routes,
functions and components with no reader. This module is the reader for all of
them. It never changes code: it lists, and Niclas decides.

Sections:
  findings  non-INFO rows of audit/state/latest.json
  todos     TODO/FIXME/HACK comment markers; structured form
            TODO(bundle YYYY-MM-DD): what — why   (unstructured ones are flagged)
  parity    signals with no reader: columns written but never read, routes no
            frontend code calls, components imported nowhere, files an audit
            check reads that do not exist. Each scan runs a known-present
            control first; a failed control is an item, never an empty section.
  config    values as applied, read from code and config files, diffed against
            the previous bundle (a decision record is not the applied value:
            329025a's message said 0.70, the code held 0.75 for 4.5 months)
  signals   the signal register (2026-10-19): every open S-row of
            backend/backtest/PRODUCTION_GAP.md, so a weekend session works from the
            list (Niclas: "Se till så att lördags sessioner framöver vet om production
            gap och signalistan och förhåller sig till den"); a register that cannot be
            read is a WARNING, never an empty section
  go        the go-criterion's progress (R030, 2026-12-03): G1-G7's answered share as INFO every week, from
            audit/question_map.build; a TODO (R029) once G1-G6 are all answered with thresholds set; an
            unreadable pyramid is a WARNING
  retirement  NO RUNNER (2026-11-07): active checks the last host audit neither ran nor skipped, each
            named (they can never fire); then Part B of the retire conditions (2026-10-31): the other
            active checks with no trigger in 90 days and no control column, count and the 5 oldest; the
            last trigger is the later of the CHECKS.md date and the nightly state history (origin/audit-state)
  weekly    the weekly report's named reader (2026-10-15): one item per week
            from WEEKLY_READ_START whose read is not filed in the vault
            (raw/notes/YYYY-MM/YYYY-MM-DD-apex-weekly-read-<ISO week>.md), with
            the fixed questions as its scope; a WARNING when this week's report
            was not sent, or when the vault is not reachable

Each item has a stable key and keeps its first_seen date across bundles, so the
list shows how long a fault has waited. EXCEPTIONS holds parity items kept on
purpose, each with a reason and an expiry; an expired exception is listed again.

Every item carries a proposed scope — how to handle it (Niclas 2026-10-10: "there
should also be a proposed scope on how to handle the item. If not we will have to
remember how from context several days ago"). Scopes come from audit/bundle_scopes.py
(per CHECK, per item key, per parity kind), the TODO marker's "— scope:" segment, or
the config default. An item without one is flagged NO PROPOSED SCOPE.

CLI (read-only unless --write): python -m audit.bundle [--write]
publish_state calls build(write=True) on the week's last NYSE session (is_bundle_day) and mails render_text().
"""
from __future__ import annotations

import ast
import json
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

REPO   = Path(__file__).resolve().parent.parent
STATE  = REPO / "audit" / "state"
LATEST = STATE / "latest.json"
BUNDLE = STATE / "bundle.json"
NY     = ZoneInfo("America/New_York")

CODE_DIRS = ("backend", "frontend/src", "audit", "scripts")

# Parity items kept on purpose: key -> (reason, expiry YYYY-MM-DD).
EXCEPTIONS: dict[str, tuple[str, str]] = {
    **{f"parity:column:signals.{c}": (
        "writes stopped 2026-10-10, history kept (Niclas: \"Stop the 6, store info\")", "2027-04-10")
       for c in ("high_60d", "low_60d", "avg_vol_30d", "macd_hist", "effective_sl")},
    # Manual operator tools: no code calls them, a person does (a6ddc08 removed one as
    # "referenced nowhere" on 2026-10-10 and it was restored the same day).
    "parity:function:backend/db.py:update_live_trade_order_id": (
        "manual recovery kit with reopen_unreconciled() + place_oco_exit() (HON 2026-08-10)", "2027-04-10"),
    "parity:function:backend/brokers/alpaca.py:place_oco_exit": (
        "manual recovery kit: re-arms broker-side protection on a still-held position (HON 2026-08-10)", "2027-04-10"),
    "parity:function:backend/ticker_threshold_calibration.py:print_calibration_report": (
        "manual inspection of per-sector score distributions and thresholds", "2027-04-10"),
    **{f"parity:column:l5_token_usage.{c}": (
        "writes stopped 2026-10-10 (no reader since CHECK 52 retired 09-18), history kept", "2027-04-10")
       for c in ("input_tokens", "output_tokens", "cost_usd")},
    "parity:column:session_flags.first_seen_at": (
        "provenance of a partial-session flag (when it was first seen); read when debugging CHECK 85", "2027-04-10"),
    "parity:column:session_flags.finalized_at": (
        "provenance of a partial-session flag (when it became final); read when debugging CHECK 85", "2027-04-10"),
    "parity:column:news.published_at": (
        "article publish time, provenance for sentiment inputs; cheap", "2027-04-10"),
    # The lock labels phase 2 migration record (2026-10-31): every touched row's old code and pass flags, kept as the
    # record of what history said before (Niclas 2026-10-31: "Register är viktigt att behålla som records").
    **{f"parity:column:gate_code_migration.{c}": (
        "migration record: what each history row held before the 2026-10-31 rewrite", "2027-04-10")
       for c in ("new_code", "old_pass_flags")},
    # What the calibration's shadow stored of each name the two sets of bars judged differently. Its question (does a book with a bar take its
    # bars from the account's own rows) is set aside until the promotion's read (Niclas 2026-12-24), which reads or strikes it.
    **{f"parity:column:l3_shadow.{c}": ("the calibration shadow's rows wait for the promotion's read of 2027-03-29", "2027-04-10")
       for c in ("threshold_current", "threshold_shadow", "shadow_fallback")},
    "parity:function:backend/data/daily_bars.py:forget": (
        "the suite's: empties the kept bars between two tests (tests/conftest.py)", "2027-12-31"),
    "parity:function:audit/reader_writer.py:writers_with_no_reader": (
        "the rule of tests/test_writers_have_readers.py, which runs it on every push", "2027-12-31"),
    "parity:column:trades.wallet_balance_after": (
        "left the schema 2026-04-01 (cc2aa23), never written; column survives in old DBs", "2027-04-10"),
}


# ── helpers ───────────────────────────────────────────────────────────────────

def _code_files(exts: set[str]) -> list[Path]:
    out = []
    for d in CODE_DIRS:
        for p in (REPO / d).rglob("*"):
            if (p.suffix in exts and "__pycache__" not in p.parts and "node_modules" not in p.parts
                    and not p.name.startswith("nightly-report")):
                out.append(p)
    return out


def _rel(p: Path) -> str:
    return str(p.relative_to(REPO))


def _item(key: str, section: str, severity: str, where: str, text: str, **extra) -> dict:
    return {"key": key, "section": section, "severity": severity, "where": where, "text": text, **extra}


# ── act: open CRITICALs from the ledger ───────────────────────────────────────

def act_items(ledger_path: Path | None = None) -> list[dict]:
    """The open CRITICAL ledger items, first in the bundle (2026-11-21, audit/critical_ledger.py; R119). Until then
    the bundle read only Friday's run, so a CRITICAL that cleared mid-week (CHECK 81, 11-17/18) reached no bundle.
    An item stays here, bundle to bundle, until it is disposed with an action (fixed, scoped or dated)."""
    from audit import bundle_scopes as sc
    from audit import critical_ledger as cl
    out = []
    for it in cl.open_items(path=ledger_path):
        state = "standing" if it.get("cleared") is None else f"cleared {it['cleared']}, still open"
        n = len(it.get("nights", []))
        text = (f"CHECK {it['check']} {it.get('name', '')}: open since {it['first_seen']}, seen {n} night(s), {state}. "
                f"Latest: {it.get('text', '')}")
        try:
            scope = sc.BY_CHECK.get(int(it["check"]))
        except (TypeError, ValueError):
            scope = None
        out.append(_item(f"act:{it['key']}", "act", "CRITICAL", it.get("where", ""), text,
                         written=it["first_seen"], scope=scope))
    return out


# ── findings ──────────────────────────────────────────────────────────────────

UNOWNED_DAYS = 3                   # R189: a warning may stand three days; without a decision after that its line in the bundle says so


def _decisions() -> dict[int, dict] | None:
    """What the orders say of each standing finding: the vault's Vault/scripts/finding_lines.py --decisions, the one reader of those lines.
    None when it cannot be asked."""
    try:
        r = subprocess.run([sys.executable, str(VAULT / "Vault/scripts/finding_lines.py"), "--decisions"], capture_output=True, text=True, timeout=60)
        return {int(k): v for k, v in json.loads(r.stdout).items()} if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _owner(d: dict | None) -> str:
    """`[placed …; row 4 of …]` before a finding's text, or that nobody has decided on it."""
    if d and d["decision"]:
        return f"[{d['decision'][:80]}; row {d['row']} of {d['note']}] "
    days = d["days"] if d else 1
    return f"[NO DECISION, day {days}] " if days > UNOWNED_DAYS else "[no decision yet] "


def findings_items() -> list[dict]:
    if not LATEST.exists():
        return [_item("findings:missing", "findings", "WARNING", _rel(LATEST),
                      "audit/state/latest.json missing — the host audit did not publish; findings unread")]
    payload = json.loads(LATEST.read_text())
    lines, out = _decisions(), []
    for f in payload.get("findings", []):
        num, name, sev, where, text = (list(f) + [""] * 5)[:5]
        if sev == "INFO":
            continue
        whose = _owner((lines or {}).get(int(num))) if lines is not None and sev in ("WARNING", "CRITICAL") else ""
        out.append(_item(f"finding:{num}:{sev}:{where}", "findings", sev, where, f"{whose}CHECK {num} {name}: {text}"))
    if lines is None and out:
        out.append(_item("findings:lines_unread", "findings", "WARNING", "vault Vault/scripts/finding_lines.py",
                         "which order each finding is placed in could not be read", scope="Run it by hand: `finding_lines.py --decisions` in the vault."))
    return out


# ── todos ─────────────────────────────────────────────────────────────────────

_MARKER   = re.compile(r"(?:#|//|/\*|\{/\*)\s*(TODO|FIXME|HACK)\b(.*)")
_BUNDLED  = re.compile(r"\(bundle (\d{4}-\d{2}-\d{2})\):\s*(.+?)\s+—\s+(.+?)(?:\s+—\s+scope:\s*(.+?))?\s*(?:\*/\}?)?$")


def _blame_date(path: Path, line: int) -> str | None:
    r = subprocess.run(["git", "blame", "-L", f"{line},{line}", "--porcelain", "--", str(path)],
                       cwd=REPO, capture_output=True, text=True)
    m = re.search(r"^author-time (\d+)", r.stdout, re.M)
    return datetime.fromtimestamp(int(m.group(1)), timezone.utc).date().isoformat() if m else None


def todo_items() -> list[dict]:
    out = []
    for p in _code_files({".py", ".jsx", ".js", ".sh"}):
        for i, line in enumerate(p.read_text(errors="ignore").split("\n"), 1):
            m = _MARKER.search(line)
            if not m:
                continue
            kind, rest = m.group(1), m.group(2).strip()
            b = _BUNDLED.match(rest)
            if b:
                date, what, why, scope = b.groups()
                out.append(_item(f"todo:{_rel(p)}:{what[:60]}", "todos", "WARNING", f"{_rel(p)}:{i}",
                                 f"{kind}: {what} — {why}", written=date, structured=True, scope=scope))
            else:
                text = rest.lstrip(":").strip().rstrip("*/} ").strip()
                out.append(_item(f"todo:{_rel(p)}:{text[:60]}", "todos", "WARNING", f"{_rel(p)}:{i}",
                                 f"{kind}: {text} (unstructured — add date, why and scope: "
                                 f"TODO(bundle YYYY-MM-DD): what — why — scope: how)",
                                 written=_blame_date(p, i), structured=False))
    return out


# ── parity ────────────────────────────────────────────────────────────────────

def _refs(words: dict[Path, set[str]], word: str, exclude: tuple[Path, ...] = ()) -> list[Path]:
    """The files that hold the word. Each file's words are taken once: one search a word through every file took the scan minutes."""
    return [p for p, w in words.items() if p not in exclude and word in w]


def _control(name: str, ok: bool) -> list[dict]:
    return [] if ok else [_item(f"parity:scan_broken:{name}", "parity", "WARNING", "audit/bundle.py",
                                f"{name} scan failed its known-present control — its section is unread, "
                                f"not empty; fix the scan")]


def _db_files() -> tuple[Path, ...]:
    """backend/db.py and the files whose names it gives on: the schema's, the gate's and the market's since 2026-12-27 (R228 a)."""
    db_py = REPO / "backend" / "db.py"
    given = re.findall(r"^from backend\.(\w+) import", db_py.read_text(errors="ignore"), re.M) if db_py.exists() else []
    return db_py, *(REPO / "backend" / f"{m}.py" for m in given)


def _db_read_tokens(db_text: str) -> set[str]:
    """Words one of the database's own files reads: inside a SQL string containing SELECT (columns,
    WHERE, ORDER BY), or a row access r["col"] / .get("col"). INSERT column lists,
    UPDATE SET targets, signatures and docstrings are not reads. SELECT * is
    invisible here (known limit)."""
    words: set[str] = set()
    try:
        tree = ast.parse(db_text)
    except SyntaxError:
        return words
    for node in ast.walk(tree):
        text = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        elif isinstance(node, ast.JoinedStr):   # f-string: its literal parts read as one SQL text
            text = " ".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
        if text and re.search(r"\bSELECT\b", text, re.I):
            sql = re.sub(r"(?is)\bSET\b.*?(?=\bWHERE\b|$)", " ", text)   # drop UPDATE SET targets
            words |= set(re.findall(r"[A-Za-z_]\w*", sql))
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            words.add(node.slice.value)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
              and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            words.add(node.args[0].value)
    return words


def parity_items(db: Path | None = None) -> list[dict]:
    me = Path(__file__).resolve()
    texts = {p: p.read_text(errors="ignore") for p in _code_files({".py", ".jsx", ".js"}) if p.resolve() != me}
    own = _db_files()
    if own[0] in texts:                                     # a name given on is not a name used: an unused function would hide behind it
        texts[own[0]] = re.sub(r"^from backend\.\w+ import (?:\([^)]*\)|.*)$", "", texts[own[0]], flags=re.M)
    words = {p: set(re.findall(r"\w+", t)) for p, t in texts.items()}
    db_reads = set().union(*(_db_read_tokens(texts.get(p, "")) for p in own), _db_read_tokens(me.read_text(errors="ignore")))     # this file reads the database too
    out: list[dict] = []

    # columns written but never read outside the database's own files
    db = db or REPO / "data" / "apex.db"
    if not db.exists():
        out.append(_item("parity:columns:db_missing", "parity", "WARNING", "data/apex.db",
                         "apex.db missing — column scan unread"))
    else:
        out += _control("columns", bool(_refs(words, "signal_score", own)))
        generic = {"id", "timestamp", "ticker", "sector", "price", "outcome", "pnl", "score", "date",
                   "day", "key", "value", "job", "name", "status", "created_at", "updated_at"}
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        tables = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            if not _refs(words, t, own) and t not in db_reads:
                out.append(_item(f"parity:table:{t}", "parity", "WARNING", f"data/apex.db:{t}",
                                 f"table {t}: no reference outside backend/db*.py"))
            for col in [r[1] for r in c.execute(f"PRAGMA table_info({t})")]:
                if col in generic:
                    continue
                r = _refs(words, col, own)
                if len(r) <= 1 and col not in db_reads:
                    out.append(_item(f"parity:column:{t}.{col}", "parity", "WARNING", f"data/apex.db:{t}",
                                     f"column {t}.{col}: " + (f"only {_rel(r[0])} (its writer?)" if r
                                                              else "no reference outside backend/db*.py")))
        c.close()

    # routes no frontend code calls
    fe = " ".join(t for p, t in texts.items() if _rel(p).startswith("frontend/"))
    used = {re.sub(r"\$\{[^}]*\}|\{[^}]+\}", "*", u).rstrip("/")
            for u in re.findall(r"/api/[A-Za-z0-9_/{}$.-]+", fe)}

    def called(path: str) -> bool:
        rp = re.sub(r"\{[^}]+\}", "*", path).rstrip("/")
        rx = "^" + re.escape(rp).replace(r"\*", "[^/]+") + "$"
        return any(re.match(rx, u) or u == rp for u in used) or \
            any(u.endswith("*") and rp.startswith(u[:-1]) for u in used) or \
            any("*" in u and re.fullmatch(re.escape(u).replace(r"\*", "[^/]+"), rp) for u in used)      # `/api/${book}/pnl_calendar`

    out += _control("routes", called("/api/sectors"))
    for p in (REPO / "backend" / "routers").glob("*.py"):
        s = texts.get(p, "")
        pre = re.search(r'APIRouter\(\s*prefix="([^"]*)"', s)
        pre = pre.group(1) if pre else ""
        for m in re.finditer(r'@router\.(get|post|put|delete)\("([^"]+)"', s):
            path = pre + m.group(2)
            if not called(path):
                out.append(_item(f"parity:route:{m.group(1).upper()} {path}", "parity", "WARNING", _rel(p),
                                 f"{m.group(1).upper()} {path}: no frontend caller"))

    # components imported nowhere
    # A test file is vitest's to run and no page's to import; a component that a test alone imports is still nowhere.
    jsx = [p for p in texts if p.suffix in (".jsx", ".js") and _rel(p).startswith("frontend/") and "__tests__" not in p.parts]
    out += _control("components", any(re.search(r"from\s+['\"][./\w-]*ApexTerminal(\.jsx)?['\"]", texts[x])
                                      for x in jsx))
    for p in jsx:
        if p.stem in ("main", "App"):
            continue
        if not any(x != p and re.search(r"from\s+['\"][./\w-]*%s(\.jsx|\.js)?['\"]" % re.escape(p.stem), texts[x])
                   for x in jsx):
            out.append(_item(f"parity:component:{_rel(p)}", "parity", "WARNING", _rel(p),
                             "component imported nowhere"))

    # files an audit check reads that do not exist
    for p in [x for x in texts if _rel(x).startswith("audit/")]:
        for m in re.finditer(r'REPO\s*/\s*"([^"]+)"', texts[p]):
            target = m.group(1)
            if "{" in target or "nightly" in target or (REPO / target).exists():
                continue
            if target.startswith("data/") or target.startswith("audit/state"):
                continue   # runtime files: require_data_file reports those as SKIPPED
            out.append(_item(f"parity:audit_path:{_rel(p)}:{target}", "parity", "WARNING", _rel(p),
                             f"reads {target}, which does not exist"))

    # top-level functions referenced nowhere but their definition
    out += _control("functions", bool([x for x in _refs(words, "get_l3_score_candidates")
                                       if x not in own]))
    for p in [x for x in texts if x.suffix == ".py"]:
        try:
            tree = ast.parse(texts[p])
        except SyntaxError:
            continue
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.decorator_list \
                    and n.name != "main" and not n.name.startswith("pytest_"):              # a plugin's hooks are called by their names
                if not [x for x in _refs(words, n.name) if x != p] and \
                        len(re.findall(r"\b%s\b" % re.escape(n.name), texts[p])) <= 1:
                    out.append(_item(f"parity:function:{_rel(p)}:{n.name}", "parity", "WARNING",
                                     f"{_rel(p)}:{n.lineno}", f"function {n.name} referenced nowhere"))
    return out


# ── config as applied ─────────────────────────────────────────────────────────

def config_snapshot() -> dict:
    sys.path.insert(0, str(REPO))
    import backend.config as cfg
    snap = {
        "SECTOR_THRESHOLD_FLOORS":     dict(cfg.SECTOR_THRESHOLD_FLOORS),
        "EXCLUDED_SECTORS":            sorted(cfg.EXCLUDED_SECTORS),
        "LIVE_TICKER_BLOCKLIST":       sorted(cfg.LIVE_TICKER_BLOCKLIST),
    }
    for name in ("live_config", "demo_config"):
        f = REPO / "data" / f"{name}.json"
        if f.exists():
            snap[name] = json.loads(f.read_text())
    try:
        from backend.gate.freshness import ENFORCE_BAR_DATE
        snap["ENFORCE_BAR_DATE"] = ENFORCE_BAR_DATE
    except Exception:
        pass
    return snap


def _flatten(d, prefix=""):
    if isinstance(d, dict):
        for k, v in d.items():
            yield from _flatten(v, f"{prefix}{k}.")
    else:
        yield prefix.rstrip("."), d


def _config_evidence(key: str, since: str | None, since_commit: str | None = None) -> list[str]:
    """What recorded a config diff since the previous bundle (2026-11-07, Job 2 item 6): commits that touch the
    config files or backend/ and add or remove the key's name, and config_changes rows (runtime writes) for it.
    The 11-06 bundle flagged the lock_leading_min_pass retirement as undecided although 819d590 carried the ruling.
    The window is the commits reached since the previous bundle's commit (prev..HEAD), not a date: 819d590 is dated
    10-28 on its branch and reached master with the 10-31 merge, so a date filter misses it."""
    name = key.split(".", 1)[-1]
    out = []
    args = ["git", "log", "--format=%h %s", "-S", name]
    if since_commit:
        args.append(f"{since_commit}..HEAD")
    elif since:
        args.append(f"--since={since}")
    r = subprocess.run(args + ["--", "data/live_config.json", "data/demo_config.json", "backend/"], cwd=REPO,
                       capture_output=True, text=True)
    out += [f"commit {line[:90]}" for line in r.stdout.splitlines() if line.strip()]
    try:
        sys.path.insert(0, str(REPO))
        from backend.db import get_config_changes
        out += [f"{c['source']} write {c['ts'][:16]}" for c in get_config_changes(limit=200, since=since)
                if c["key"] == name]
    except Exception as e:
        _CONFIG_EVIDENCE_GAPS.append(f"config_changes unreadable ({str(e)[:60]})")   # named in the WARNING, never silent
    return out


_CONFIG_EVIDENCE_GAPS: list[str] = []


def config_items(prev: dict | None, snap: dict, since: str | None = None, since_commit: str | None = None) -> list[dict]:
    if not prev:
        return []
    old, new = dict(_flatten(prev)), dict(_flatten(snap))
    out = []
    for k in sorted(set(old) | set(new)):
        if old.get(k) != new.get(k):
            change = f"{k}: {json.dumps(old.get(k))} → {json.dumps(new.get(k))}"
            evidence = _config_evidence(k, since, since_commit)
            if evidence:
                out.append(_item(f"config:{k}:{json.dumps(new.get(k))}", "config", "INFO", k,
                                 f"{change} — recorded: {'; '.join(evidence[:3])}"))
            else:
                gap = f" ({_CONFIG_EVIDENCE_GAPS[-1]})" if _CONFIG_EVIDENCE_GAPS else ""
                out.append(_item(f"config:{k}:{json.dumps(new.get(k))}", "config", "WARNING", k,
                                 f"{change} — changed since the last bundle with no commit or change row behind "
                                 f"it{gap}; confirm the change was decided"))
    return out


# ── weekly report read ────────────────────────────────────────────────────────
#
# Niclas 2026-10-03: "a report that isn't used and learned from is pointless".
# The report is mailed Friday 16:05 ET (backend/scheduler.py, id weekly_report),
# before this bundle is built, so Saturday maintenance reads it. A week's read
# is done when its answers are filed; until then the item stays and its
# first_seen shows how long it has waited.

WEEKLY_SENT       = REPO / "data" / "weekly_report_sent.txt"   # backend/weekly_report._mark_sent
# Reads are learnings, so they live in the vault only, never mirrored here (Niclas
# 2026-10-15: "weekly reads should absolutely be in the vault"). The host bundle reads it.
VAULT             = Path("/mnt/c/Users/Nix/Niclas-KB")
WEEKLY_READ_START = "2026-W42"   # first week with a filed read due (mechanism shipped 2026-10-15)
WEEKLY_SNAPSHOT_START = "2026-W43"   # first send by code that stores weekly_report_snapshots (2026-10-19)
WEEKLY_QUESTIONS  = (
    "Which numbers sit outside their prior-week reference with n >= 10 on both sides?",
    "Does each funnel balance, and does any decision show under 'other'?",
    "Which sector carried the week's P&L, and how does that compare with its prior-week record?",
    "Did config change this week (CONFIG section), and does that explain anything in question 1?",
    "Optimizer: incumbent beaten or not, and is the noise floor valid?",
    "What do we start, stop, or do more or less of because of this, or 'no action: <why>'?",
)


def _iso_week(d) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _snapshot_stored(week: str) -> bool | None:
    """backend/weekly_report._store_snapshot's row for `week`; None when the DB or table is unreadable."""
    db = REPO / "data" / "apex.db"
    if not db.exists():
        return None
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return c.execute("SELECT 1 FROM weekly_report_snapshots WHERE week = ?", (week,)).fetchone() is not None
        finally:
            c.close()
    except sqlite3.Error:
        return None


# ── what GitHub runs on a schedule ───────────────────────────────────────────

AHEAD_DAYS = 8                     # the suite three weeks ahead runs on Saturdays; a day's lateness is GitHub's own
_AHEAD = "https://api.github.com/repos/niclashammarling-dot/apex/actions/workflows/tests-ahead.yml/runs?event=schedule&per_page=1"
AHEAD_SINCE = "2026-12-26"         # its first Saturday


def _newest_scheduled_run() -> dict | None:
    """The last scheduled run of the suite three weeks ahead, as GitHub tells it to anyone (the repository is public)."""
    from urllib.request import urlopen
    with urlopen(_AHEAD, timeout=10) as r:
        runs = json.load(r)["workflow_runs"]
    return runs[0] if runs else None


def outside_items(now: datetime, newest=None) -> list[dict]:
    """The two jobs GitHub runs on a schedule (audit/CHECKS.md § Scheduled runners). It mails a run that fails and says nothing of one that
    did not come, and what the host records of the heartbeat's watch is mailed to nobody by decision (publish_state.WATCHER_GAP_ALERT);
    this reads both once a week."""
    out, where = [], ".github/workflows/tests-ahead.yml"
    if now.date().isoformat() > AHEAD_SINCE:
        try:
            run = (newest or _newest_scheduled_run)()
        except Exception as e:  # noqa: BLE001 — unread is said, never clean
            out.append(_item("findings:tests_ahead:unread", "findings", "WARNING", where, f"the suite three weeks ahead: GitHub's runs could not be read ({type(e).__name__}: {str(e)[:80]})",
                             scope="Ask the address in audit/bundle.py by hand; a week that was not read is no clean week."))
        else:
            at = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00")) if run else None
            if at is None or now - at > timedelta(days=AHEAD_DAYS):
                out.append(_item("findings:tests_ahead:missing", "findings", "WARNING", where,
                                 f"the suite three weeks ahead: last scheduled run {at.date().isoformat() if at else 'never'}, one is due every Saturday",
                                 scope="The workflow's page says whether it is switched off (sixty days without a commit) or GitHub dropped the slot; a push to "
                                       "ci-verify/tests-ahead-<day> runs it now."))
            elif run.get("conclusion") not in ("success", None):
                out.append(_item("findings:tests_ahead:red", "findings", "WARNING", where,
                                 f"the suite three weeks ahead ended {run['conclusion']} on {at.date().isoformat()}: a test will age within three weeks ({run.get('html_url', '')})",
                                 scope="Read which tests fell and give each a clock of its own; when its day comes it turns every push red."))
    try:
        w = json.loads((STATE / "watcher.json").read_text())
    except (OSError, ValueError) as e:
        w = {"status": "unread", "detail": f"{type(e).__name__}"}
    if w.get("status") != "ran":
        out.append(_item("findings:heartbeat_watch", "findings", "WARNING", ".github/workflows/session-heartbeat.yml",
                         f"the off-host watch of the backend's start: {w.get('status')} for {w.get('date') or 'no day'}: {w.get('detail', '')}",
                         scope="origin/heartbeat-watch says which day it judged last, the workflow's page when it ran."))
    return out


def regime_window_items(now: datetime, logs: Path | None = None) -> list[dict]:
    """The regime layer closed or reopened this week: one line pointing at protocol v1 and its producer (2026-11-23,
    riktning, Niclas: "en rad i fredagsbundlen hellre än en ny CHECK … En stängning är sällsynt och syns ändå";
    built 2026-12-17). Dates by the producer's own detect(), over the `Regime [D] … N qualifiers` log lines."""
    import importlib.util
    from datetime import timedelta
    logs = logs or REPO / "logs"
    if not logs.is_dir():
        return []                                     # CI: no logs; the host always has them
    spec = importlib.util.spec_from_file_location("rcw", REPO / "scripts/regime_closed_window_read.py")
    rcw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rcw)
    series = rcw.parse_series(p.read_text(errors="replace") for p in sorted(logs.glob("*.log")))
    day = now.astimezone(NY).date()
    monday = day - timedelta(days=day.weekday())
    week = {(monday + timedelta(days=k)).isoformat() for k in range(7)}
    how = ("read by protocol v1 (vault raw/notes/2026-11/2026-11-23-apex-regime-closed-window-protocol.md): "
           "venv/bin/python -u scripts/regime_closed_window_read.py OUT.json --episode {close}")
    out = []
    for e in rcw.detect(series):
        for what, d in (("closed (0 qualifiers)", e["close"]), ("reopened", e["reopen"])):
            if d in week:
                out.append(_item(f"regime_window:{what.split()[0]}:{d}", "weekly", "TODO", "logs/*.log (Regime lines)",
                                 f"regime layer {what} on D {d}, narrowing from {e['narrowing_start']}",
                                 scope=how.format(close=e["close"])))
    return out


def weekly_items(now: datetime) -> list[dict]:
    from datetime import date, timedelta
    current = _iso_week(now.astimezone(timezone.utc).date())   # _mark_sent labels weeks in UTC
    out = []
    sent = WEEKLY_SENT.read_text().strip() if WEEKLY_SENT.exists() else None
    if sent != current:
        out.append(_item(f"weekly:sent:{current}", "weekly", "WARNING", _rel(WEEKLY_SENT),
                         f"weekly report not sent for {current} (marker reads {sent or 'nothing: file missing'})",
                         scope="check the scheduler log for 'Weekly report failed'; send it before reading"))
    elif current >= WEEKLY_SNAPSHOT_START and (stored := _snapshot_stored(current)) is not True:
        out.append(_item(f"weekly:snapshot:{current}", "weekly", "WARNING", "data/apex.db:weekly_report_snapshots",
                         f"weekly report {current} sent but its snapshot is "
                         + ("not stored" if stored is False else "unreadable (no DB or no table)"),
                         scope="grep logs/apex_*.log for 'Weekly snapshot'; the week's optimizer result, "
                               "thresholds and commentary are recoverable only until next week's overwrite"))
    questions = " ".join(f"({i}) {q}" for i, q in enumerate(WEEKLY_QUESTIONS, 1))
    notes = VAULT / "raw" / "notes"
    if not notes.is_dir():
        # Unreadable is not "not filed": one item for the cause, not one per week.
        return out + [_item("weekly:vault-missing", "weekly", "WARNING", str(notes),
                            "vault not reachable from the host — weekly reads cannot be checked",
                            scope="mount/pull the vault at this path, or fix VAULT in audit/bundle.py")]
    # The newest report alone is asked for (2026-12-25): it is read against the eight weeks before it, so an older one has nothing left to
    # say, and five of them stood here as warnings nobody would act on. A week without its read is named with the next one's.
    read = {m[1] for p in notes.glob("*/*-apex-weekly-read-*.md") if (m := re.search(r"-(\d{4}-W\d\d)\.md$", p.name))}
    if sent and re.fullmatch(r"\d{4}-W\d\d", sent) and WEEKLY_READ_START <= sent <= current and sent not in read:
        d, unread = date.fromisocalendar(int(sent[:4]), int(sent[6:]), 1) - timedelta(weeks=1), []
        while _iso_week(d) >= WEEKLY_READ_START and _iso_week(d) not in read:
            unread.insert(0, _iso_week(d))
            d -= timedelta(weeks=1)
        out.append(_item(f"weekly:read:{sent}", "weekly", "TODO" if sent == current else "WARNING",
                         f"vault raw/notes/YYYY-MM/YYYY-MM-DD-apex-weekly-read-{sent}.md",
                         f"weekly report {sent}: read not filed" + (f"; with it the weeks before without one: {', '.join(unread)}" if unread else ""),
                         scope=f"read the report, file the answers in the vault as "
                               f"raw/notes/YYYY-MM/YYYY-MM-DD-apex-weekly-read-{sent}.md: {questions}"))
    return out


# ── T7 monthly read (INDEX "APEX T7 monthly read into the Friday bundle"; S half built 2026-12-15) ──────────────

T7_READS         = REPO / "data" / "t7_reads"
# The first month the archive exists for. November's read (11-20) was by hand into apex-battery/, before the writer;
# an item for it would be a WARNING no read can clear.
T7_MONTHLY_START = "2026-12"
T7_DUE_DAY       = 20
T7_TESTED        = ("l5", "sentiment", "leading")     # rejected_candidates_2026_10.TESTED, the Holm family
T7_P_HOLM        = 0.05                              # the card's act rule (a): rejects after Holm ...
T7_MDE_MAX       = 0.01                              # ... with a realised MDE of at most 1 pt


def _t7_sign(t: dict) -> int:
    """R117 a (2026-11-20): an estimate within a quarter of its MDE of zero is 'near zero' (0), not a sign."""
    d, m = t.get("diff"), t.get("mde_realised")
    if d is None or m is None or abs(d) < m / 4:
        return 0
    return 1 if d > 0 else -1


def _t7_where(f: Path) -> str:
    try:
        return _rel(f)
    except ValueError:
        return str(f)


def _t7_month_items(month: str, read: dict, prev: dict | None, where: str) -> list[dict]:
    out = []
    tests = read.get("tests", {})
    fired = [k for k in T7_TESTED if k in tests and tests[k].get("p_holm", 1.0) < T7_P_HOLM
             and tests[k].get("mde_realised", 1.0) <= T7_MDE_MAX]
    for k in fired:
        t = tests[k]
        out.append(_item(f"t7:act:{month}:{k}", "t7", "TODO", where,
                         f"T7 {month}: layer {k} fires the act rule (p_holm {t['p_holm']:.3f} < {T7_P_HOLM}, realised "
                         f"MDE {t['mde_realised']:.4f} <= {T7_MDE_MAX}; entered minus {k} {t['diff']:+.4f})",
                         scope="a ruling for Niclas: the layer's place in the chain; nothing acts on live config by itself"))
    ctl, gate = read.get("controls", {}), read.get("simulator_gate", {})
    failed = [n for n, ok in (("negative", ctl.get("negative_valid")), ("positive", ctl.get("positive_valid")),
                              ("simulator_gate", gate.get("valid"))) if ok is not True]
    if failed:
        out.append(_item(f"t7:control:{month}", "t7", "TODO", where,
                         f"T7 {month}: control(s) not valid: {', '.join(failed)}; the read's tests are not usable",
                         scope="read the controls block of the archive before any layer is read"))
    flips = []
    if prev is not None:
        for k in T7_TESTED:
            a, b = _t7_sign(prev.get("tests", {}).get(k, {})), _t7_sign(tests.get(k, {}))
            if a and b and a != b:
                flips.append(k)
    if flips:
        out.append(_item(f"t7:flip:{month}", "t7", "INFO", where,
                         f"T7 {month}: sign flipped against the previous read for {', '.join(flips)} "
                         "(reported as instability; R117 a: reporting only, no decision moves)"))
    r9 = read.get("t7_line", {}).get("r9", {}).get("by", {}).get("all", {})
    looks = read.get("t7_line", {}).get("m9_looks", {}).get("count")
    out.append(_item(f"t7:read:{month}", "t7", "INFO", where,
                     f"T7 {month} read {read.get('read_date')}: M9 look {looks}, excess {r9.get('excess')} "
                     f"p {r9.get('p_live_mean')} (day-clustered {r9.get('p_day_cluster_excess')}); "
                     f"layers firing: {', '.join(fired) or 'none'}"))
    return out


def monthly_items(now: datetime, reads_dir: Path | None = None) -> list[dict]:
    """The T7 archive per month from T7_MONTHLY_START: a read is due from the 20th (TODO in its month, WARNING once the
    month has passed unfiled); a filed read shows the act rule evaluated, its controls and the sign-flip half."""
    reads_dir = reads_dir or T7_READS
    today = now.astimezone(NY).date()
    current = today.isoformat()[:7]
    y, m = map(int, T7_MONTHLY_START.split("-"))
    out, prev = [], None
    while f"{y:04d}-{m:02d}" <= current:
        month = f"{y:04d}-{m:02d}"
        f = reads_dir / f"{month}.json"
        if f.exists():
            try:
                read = json.loads(f.read_text())
            except (OSError, ValueError) as e:
                out.append(_item(f"t7:unreadable:{month}", "t7", "WARNING", _t7_where(f),
                                 f"T7 {month}: archive unreadable ({e})"))
                read = None
            if read is not None:
                out += _t7_month_items(month, read, prev, _t7_where(f))
            prev = read
        else:
            if month < current:
                out.append(_item(f"t7:missing:{month}", "t7", "WARNING", _t7_where(f),
                                 f"T7 {month}: no monthly read archived; the month has passed",
                                 scope=f"run rejected_candidates_2026_10 OUT.json --unit event --end latest --archive "
                                       f"--month {month} (the read is today's; the file is the missed month's)"))
            elif today.day >= T7_DUE_DAY:
                out.append(_item(f"t7:due:{month}", "t7", "TODO", _t7_where(f),
                                 f"T7 {month}: monthly read due from the {T7_DUE_DAY}th, not archived",
                                 scope="venv/bin/python -m backend.backtest.rejected_candidates_2026_10 OUT.json "
                                       "--unit event --end latest --archive (about 6 min)"))
            prev = None
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


# ── demo book halted ──────────────────────────────────────────────────────────

def demo_halt_items(now: datetime, db: Path | None = None) -> list[dict]:
    """
    A week in which the demo book stood halted by M4 (R067 a; Niclas 2026-11-21: "Ett stoppat demo slutar ge
    jämförelsedata … En rad i bunten om demo stått stilla under veckan räcker"). A demo halt mails no one, so this
    is its reader: demo's gate cycles (job run_gate) of the last 7 days whose reason is an L0 rule's.
    """
    from backend.gate.l0_portfolio import REASONS
    db = db or REPO / "data" / "apex.db"
    if not db.exists():
        return [_item("book:demo_halt:db_missing", "book", "WARNING", "data/apex.db",
                      "apex.db missing — demo halts unread",
                      scope="restore data/apex.db (data/backups/auto) or run the bundle on the host")]
    since = (now - timedelta(days=7)).astimezone(timezone.utc).isoformat()
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'gate_cycles'").fetchone():
            return [_item("book:demo_halt:table_missing", "book", "WARNING", "data/apex.db:gate_cycles",
                          "gate_cycles table missing — demo halts unread",
                      scope="restore data/apex.db (data/backups/auto) or run the bundle on the host")]
        rows = conn.execute(f"SELECT reason, COUNT(*), MIN(started_at), MAX(started_at) FROM gate_cycles "
                            f"WHERE job = 'run_gate' AND started_at >= ? AND reason IN ({', '.join('?' * len(REASONS))}) "
                            f"GROUP BY reason", (since, *REASONS)).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM gate_cycles WHERE job = 'run_gate' AND started_at >= ?",
                             (since,)).fetchone()[0]
    finally:
        conn.close()
    if not rows:
        return []
    halted = sum(r[1] for r in rows)
    week = _iso_week(now.astimezone(timezone.utc).date())
    detail = "; ".join(f"{r[0]} {r[1]} ({r[2][:16]} → {r[3][:16]} UTC)" for r in rows)
    return [_item(f"book:demo_halt:{week}", "book", "WARNING", "data/apex.db:gate_cycles",
                  f"demo stood halted in {halted} of {total} gate cycles this week: {detail} — no comparison data "
                  f"while it stands",
                  scope="read the halt's evidence in the demo gate log (Gate runner: L0 halt …); a halt at 16 % lifts itself "
                        "after five sessions; the last stop and an expectancy halt do not: somebody decides (l0_portfolio docstring)")]


def catch_up_items(now: datetime, db: Path | None = None) -> list[dict]:
    """
    Demo closes the exit catch-up made this week (R105 b, R157 b; 11-28 order item 7). A catch-up close is stored as
    SL/TSL/TP like any close (wallet.py), so until the exit_catch_up column the book could not tell one apart, and
    the mechanism's review could only read the session logs. One line when any happened: each is a close decided
    from 5-minute bars of an interval the exit check did not watch.
    """
    db = db or REPO / "data" / "apex.db"
    if not db.exists():
        return [_item("book:catch_up:db_missing", "book", "WARNING", "data/apex.db",
                      "apex.db missing — demo catch-up closes unread",
                      scope="restore data/apex.db (data/backups/auto) or run the bundle on the host")]
    since = (now - timedelta(days=7)).astimezone(timezone.utc).isoformat()
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(trades)")}
        if "exit_catch_up" not in cols:
            return [_item("book:catch_up:column_missing", "book", "WARNING", "data/apex.db:trades",
                          "trades.exit_catch_up missing — demo catch-up closes unread (the backend's start adds it)",
                          scope="start the backend once (init_db migrates at start, OT-apex-113)")]
        rows = conn.execute("SELECT ticker, exit_reason, exited_at, pnl FROM trades "
                            "WHERE exit_catch_up = 1 AND exited_at >= ? ORDER BY exited_at", (since,)).fetchall()
    finally:
        conn.close()
    if not rows:
        return []
    week = _iso_week(now.astimezone(timezone.utc).date())
    detail = "; ".join(f"{r[0]} {r[1]} {str(r[2])[:16]} ({r[3]:+.2f})" for r in rows)
    return [_item(f"book:catch_up:{week}", "book", "WARNING", "data/apex.db:trades",
                  f"{len(rows)} demo close(s) made by the exit catch-up this week: {detail}",
                  scope="each is an exit decided from 5-minute bars after a missed interval: read why the check "
                        "did not run (session log, CHECK 97) and the close against its bars")]


# ── signal register ───────────────────────────────────────────────────────────

# Its own file on master since 2026-10-21 (moved from PRODUCTION_GAP.md § Signal gaps on port-regime).
GAP_FILE_REL = "backend/backtest/SIGNAL_REGISTER.md"
_S_ROW = re.compile(r"^\|\s*(S\d+)\s*\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|")
SIGNAL_SCOPE = ("weekend order (ruled 2026-10-19): open S-rows are hypotheses; take the next one whose data "
                "exists, write its battery cell and rule before the run, run, then adopt (live and engine "
                "together) or discard, and write the verdict into the row. The battery decides edge; live "
                "shows whether the model holds against reality, and when live fails the model is wrong.")


def signal_items() -> list[dict]:
    path = REPO / GAP_FILE_REL
    if not path.exists():
        return [_item("signals:register-missing", "signals", "WARNING", GAP_FILE_REL,
                      "signal register not found — the weekend list of signal hypotheses cannot be read",
                      scope="restore backend/backtest/SIGNAL_REGISTER.md (the S-rows, moved there from PRODUCTION_GAP.md 2026-10-21)")]
    rows = [m.groups() for m in map(_S_ROW.match, path.read_text(encoding="utf-8").splitlines()) if m]
    if not rows:   # the file exists and holds S-rows: zero parsed means the reader broke, not "no gaps"
        return [_item("signals:register-unparsed", "signals", "WARNING", GAP_FILE_REL,
                      "no S-rows parsed from the signal register (format changed?)",
                      scope="fix audit/bundle.py _S_ROW against the table, test_signal_register_rows")]
    return [_item(f"signals:{sid}", "signals", "TODO", GAP_FILE_REL,
                  f"{sid}: {hyp.strip()[:160]} — data: {data.strip()[:80]} — {status.strip()[:80]}",
                  scope=SIGNAL_SCOPE)
            for sid, hyp, _info, data, status in rows if status.strip().lower().startswith("open")]


# ── go: the go-criterion's progress (R030) ────────────────────────────────────

GO_ALL = ("G1", "G2", "G3", "G4", "G5", "G6", "G7")
GO_REQUIRED = GO_ALL[:6]   # R030, Niclas 2026-11-10: "G1-G6 måste nå 100% … G7 kan tillåtas vara något under"
GO_INFO_SCOPE = ("Read only: the share moves when a row of the question is answered (audit/QUESTIONS.md, the registers "
                 "it names). Nothing to decide here; R030's condition is met when G1-G6 are all answered with their "
                 "thresholds set, and then this section carries a TODO.")
GO_TODO_SCOPE = ("R029: decide whether to build the live-shape harness and revive sweep and optimizer (R030's trigger, "
                 "INDEX 'APEX go-criterion progress in the Friday bundle').")
GO_UNREAD_SCOPE = ("Fix the register the message names (audit/question_map.py raises RegisterUnread on any unreadable "
                   "source, so a pyramid of zeros is never shown); /api/ops/pyramid answers 503 with the same cause.")


def go_items() -> list[dict]:
    """G1-G7's answered share every week as INFO, from the pyramid's own derivation (audit/question_map.build, which
    /api/ops/pyramid serves), and the R029 TODO in the first bundle where G1-G6 are all answered with their thresholds
    set (R030, built 2026-12-03, the 12-05 order's core 4). An unreadable pyramid is a WARNING, never an empty
    section."""
    from audit import light, question_map
    try:
        built = question_map.build()
        qs = built["questions"]
    except question_map.RegisterUnread as e:
        return [_item("go:pyramid-unread", "go", "WARNING", "audit/QUESTIONS.md",
                      f"the pyramid cannot be read, so the go-criterion's progress is unknown: {e}",
                      scope=GO_UNREAD_SCOPE)]
    absent = [g for g in GO_ALL if g not in qs]
    if absent:
        return [_item("go:pyramid-unread", "go", "WARNING", "audit/QUESTIONS.md",
                      f"the pyramid holds no {', '.join(absent)}: the question map changed or its reader broke",
                      scope=GO_UNREAD_SCOPE)]
    items = []
    for g in GO_ALL:
        q = qs[g]
        rule = "required at 100 %" if g in GO_REQUIRED else "may stay below 100 %"
        items.append(_item(f"go:{g}", "go", "INFO", "audit/QUESTIONS.md",
                           f"{g}: {q['share'] * 100:.1f} % of rows answered ({q['rows_answered']} of "
                           f"{q['rows_total']}), {q['state']}, threshold {'set' if q['scored'] else 'not set'} "
                           f"({rule})" + (f". {light.said(built.get('light'))}" if g == "G5" else ""), scope=GO_INFO_SCOPE))
    if all(qs[g]["state"] == "answered" and qs[g]["scored"] for g in GO_REQUIRED):
        items.append(_item("go:r029", "go", "TODO", "audit/QUESTIONS.md",
                           "G1-G6 are all answered with their thresholds set: R030's go condition is met",
                           scope=GO_TODO_SCOPE))
    return items


# ── retirement (Part B: quiet and unarmed) ───────────────────────────────────

QUIET_DAYS = 90       # a review cadence for the unarmed backlog, not evidence (scope 2026-10-14, Part B)
STATE_BRANCH = "origin/audit-state"
NO_RUNNER_SCOPE = ("A check with no runner cannot fire; a control does not change that. Per check: port it to a "
                   "mechanical check in the matching audit/checks_*.py with a positive control, or rule it obsolete and "
                   "move its row to Retired with the reason (Niclas 2026-11-02: \"mekaniska checkar är alltid värdefulla "
                   "där det är möjligt\"). A check built after the last publish appears here until the next one runs it.")
RETIRE_SCOPE = ("Silence without a control cannot be told from a broken check. Per check: give it a control (a test "
                "that makes it fire, the positive-control column) or rule it obsolete and move its row to Retired with "
                "the reason. Never retire on silence alone (scope 2026-10-14). Take the oldest first.")


def _registry_rows() -> list[dict]:
    """Active rows of audit/CHECKS.md: number, last_triggered (a date or None) and the control column."""
    from audit._audit_core import registry_sections
    out = []
    # The active section only (registry_sections, 2026-12-16): a Pending row is not a running check.
    # Unescaped pipes only: rows 79 and 82 quote `\|` in prose, and a plain split left both
    # out of the retirement and NO RUNNER lines until 2026-11-07.
    for row in registry_sections((REPO / "audit" / "CHECKS.md").read_text(encoding="utf-8"))["active"]:
        cells = row[1:-1]
        m = re.match(r"\d+$", cells[0])
        if m and len(cells) == 8:
            lt = cells[5] if re.match(r"\d{4}-\d{2}-\d{2}$", cells[5]) else None
            out.append({"num": int(cells[0]), "name": cells[1], "last": lt,
                        "control": cells[7] if cells[7] not in ("", "—", "-") else None})
    return out


def state_runs() -> list[tuple[str, dict]]:
    """(commit time, state) of every published run, newest first (origin/audit-state, one commit per publish since 2026-09-12), read by one git
    process. Raises when the branch cannot be read."""
    rows = [r.split(" ", 1) for r in subprocess.run(["git", "log", "--format=%H %cI", STATE_BRANCH, "--", "latest.json"], cwd=REPO,
                                                    capture_output=True, text=True, check=True).stdout.splitlines()]
    raw = subprocess.run(["git", "cat-file", "--batch"], cwd=REPO, input="".join(f"{sha}:latest.json\n" for sha, _ in rows).encode(),
                         capture_output=True, check=True).stdout
    out, at = [], 0
    for _, when in rows:                                 # "<sha> blob <size>\n<bytes>\n" for each
        end = raw.index(b"\n", at)
        size = int(raw[at:end].split()[2])
        out.append((when, json.loads(raw[end + 1:end + 1 + size])))
        at = end + 1 + size + 1
    return out


def _state_history_last() -> dict[int, str]:
    """Most recent date each check had a non-INFO finding in the nightly state history. Raises when the branch cannot be read."""
    last: dict[int, str] = {}
    for when, state in state_runs():
        for f in state.get("findings", []):
            if len(f) > 2 and f[2] != "INFO":
                last[int(f[0])] = max(last.get(int(f[0]), ""), when[:10])
    return last


def _evaluated_nums() -> set[int]:
    """Check numbers the last host audit ran or recorded as SKIPPED (audit/state/latest.json). Raises when unreadable."""
    state = json.loads(LATEST.read_text())
    return {int(n) for n in state["evaluated"]} | {int(s[0]) for s in state.get("skipped", [])}


def retirement_items(today: str) -> list[dict]:
    """Part B (2026-10-31, Niclas: "gör B"): active checks quiet for QUIET_DAYS and without a control.

    Built 2026-10-31 on a finding: CHECKS.md's last_triggered/last_clean stopped advancing with the CI audit
    (latest last_clean 2026-09-16), so the registry alone would call every check quiet. The last trigger is
    the later of the registry's date (kept until about 09-16) and the nightly state history (from 09-12)."""
    try:
        hist = _state_history_last()
    except Exception as e:
        return [_item("retirement:history_unreadable", "retirement", "WARNING", STATE_BRANCH,
                      f"nightly state history unreadable ({str(e)[:80]}): quiet checks cannot be told; "
                      f"fetch {STATE_BRANCH} on the host", scope=RETIRE_SCOPE)]
    rows = _registry_rows()
    out: list[dict] = []
    # NO RUNNER (2026-11-07, scope 2026-11-02 § 2): an active row the host audit neither ran nor skipped can never
    # fire, and a control does not change that, so it is named on its own line and kept out of the quiet count
    # (until 11-07 CHECKs 1, 2, 7, 8 (CI-only since 06-23), 18-20 (instructions only) and 23, 34 sat in it).
    try:
        ran = _evaluated_nums()
    except Exception as e:
        ran = None
        out.append(_item("retirement:no_runner_unreadable", "retirement", "WARNING", "audit/state/latest.json",
                         f"host audit state unreadable ({str(e)[:80]}): checks with no runner cannot be told",
                         scope=RETIRE_SCOPE))
    idle = [r for r in rows if ran is not None and r["num"] not in ran]
    if idle:
        out.append(_item("retirement:no_runner", "retirement", "WARNING", "audit/CHECKS.md",
                         f"NO RUNNER: {len(idle)} active checks the host audit did not run — they can never fire: "
                         + "; ".join(f"CHECK {r['num']} {r['name'][:40]}" for r in idle),
                         scope=NO_RUNNER_SCOPE))
    idle_nums = {r["num"] for r in idle}
    cutoff = (datetime.fromisoformat(today) - timedelta(days=QUIET_DAYS)).date().isoformat()
    quiet = []
    for r in rows:
        if r["num"] in idle_nums:
            continue
        last = max(filter(None, (r["last"], hist.get(r["num"]))), default=None)
        if r["control"] is None and (last is None or last < cutoff):
            quiet.append({**r, "last": last})
    if quiet:
        quiet.sort(key=lambda r: r["last"] or "")
        oldest = "; ".join(f"CHECK {r['num']} {r['name'][:40]} (last {r['last'] or 'never'})" for r in quiet[:5])
        out.append(_item("retirement:quiet_unarmed", "retirement", "WARNING", "audit/CHECKS.md",
                         f"QUIET, UNARMED: {len(quiet)} active checks without a trigger in {QUIET_DAYS} days and "
                         f"without a control — silence cannot be told from broken. Oldest: {oldest}",
                         scope=RETIRE_SCOPE))
    return out


# ── scopes ────────────────────────────────────────────────────────────────────

def _scope_for(it: dict) -> str | None:
    from audit import bundle_scopes as sc
    if it["key"] in sc.BY_KEY:
        return sc.BY_KEY[it["key"]]
    if it["section"] in ("findings", "act"):          # an open CRITICAL is its check's finding, so it has its scope (12-22)
        m = re.match(r"(?:finding|act):(\d+)[:|]", it["key"])
        return sc.BY_CHECK.get(int(m.group(1))) if m else None
    if it["section"] == "t7" and it["key"].startswith("t7:read:"):
        return sc.T7_READ_SCOPE
    if it["section"] == "parity":
        return sc.BY_KIND.get(it["key"].split(":")[1])
    if it["section"] == "config":
        return sc.CONFIG_SCOPE
    return None


# ── build ─────────────────────────────────────────────────────────────────────

def _check88_after_build(kept: list[dict], first_seen: dict, today: str) -> list[dict]:
    """CHECK 88 is evaluated on the bundle being built, not copied from latest.json (2026-10-31).

    The nightly audit runs before the bundle day's build, so latest.json's CHECK 88 rows describe the previous
    bundle (and its age rule is moot for a bundle built now). They are dropped and the content rules
    (audit.checks_gate.bundle_content_findings) run on this bundle's items instead."""
    from audit.checks_gate import bundle_content_findings
    kept = [i for i in kept if not i["key"].startswith("finding:88:")]
    for sev, where, text in bundle_content_findings(kept):
        key = f"finding:88:{sev}:{where}"
        it = _item(key, "findings", sev, where, f"CHECK 88 weekend bundle built (evaluated after the build): {text}")
        it["first_seen"] = first_seen.get(key, today)
        it["scope"] = _scope_for(it)
        kept.append(it)
    return kept


def throughput(prev: dict, kept: list[dict], excepted: list[dict], today: str) -> dict:
    """How fast items leave, against the previous bundle (2026-10-31). Niclas 2026-10-13: "We have always been
    good at producing signals and finding information, but action has been slow … worth keeping an eye on".
    Found 2026-10-31: the 10-30 bundle carried the 10-10 CHECK 54 pair and four drift items for three weeks and
    nothing in it said so. Written here into bundle.json; read by render_text (the Friday mail's first line,
    and the Saturday session's read). No previous bundle is stated as such, never as zero closed."""
    if not prev.get("items") and not prev.get("generated_at"):
        return {"previous": None}
    # Action items only (3b, R101 e, 2026-11-17): config items leave when their window passes, not by an action, and
    # a phase-3 rename wrote each as two (old key gone, new key new): the 11-13 bundle held 116 items, 82 of them
    # config, and said "new 93" for a week with 11 action items. Config changes get their own count.
    # The go section's INFO lines are a weekly status, not action items (2026-12-03): carried every week, they would
    # become the "oldest" item and the carried count. Its TODO and WARNING are action items.
    def _action(i: dict) -> bool:
        return i.get("section") != "config" and not (i.get("section") in ("go", "t7") and i.get("severity") == "INFO")
    acted = [i for i in kept if _action(i)]
    before = {i["key"] for i in prev.get("items", []) if _action(i)}
    now_keys = {i["key"] for i in acted}
    held = {e["key"] for e in excepted}
    oldest = min(acted, key=lambda i: i.get("first_seen") or today, default=None)
    age = ((datetime.fromisoformat(today) - datetime.fromisoformat(oldest["first_seen"])).days
           if oldest and oldest.get("first_seen") else None)
    return {"previous": prev.get("generated_at"),
            "closed": len(before - now_keys - held), "excepted": len(before & held),
            "new": len(now_keys - before), "carried": len(before & now_keys),
            "config": sum(1 for i in kept if i.get("section") == "config"),
            "oldest_key": oldest["key"] if oldest else None, "oldest_days": age}


def _throughput_line(t: dict | None) -> str:
    if not t:
        return "THROUGHPUT: not computed (bundle built before 2026-10-31)"
    if t.get("previous") is None:
        return "THROUGHPUT: no previous bundle to compare against"
    oldest = f"; oldest {t['oldest_days']} d ({t['oldest_key']})" if t.get("oldest_key") else ""
    config = f"; config changes {t['config']} (counted apart)" if t.get("config") is not None else ""
    return (f"THROUGHPUT since {t['previous'][:10]} (action items): closed {t['closed']}, new {t['new']}, "
            f"carried {t['carried']}" + (f", moved to exceptions {t['excepted']}" if t.get("excepted") else "")
            + oldest + config)


def build(write: bool = False, now: datetime | None = None, db: Path | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(NY).date().isoformat()
    prev = json.loads(BUNDLE.read_text()) if BUNDLE.exists() else {}
    first_seen = {i["key"]: i["first_seen"] for i in prev.get("items", []) if "first_seen" in i}

    snap = config_snapshot()
    items = (act_items() + findings_items() + outside_items(now) + todo_items() + parity_items(db) + config_items(prev.get("config"), snap, since=prev.get("generated_at"),
                                                                            since_commit=prev.get("host_commit"))
             + weekly_items(now) + regime_window_items(now) + monthly_items(now) + demo_halt_items(now, db) + catch_up_items(now, db) + signal_items() + go_items()
             + retirement_items(today))
    excepted = []
    kept = []
    for it in items:
        exc = None if it["section"] == "act" else EXCEPTIONS.get(it["key"])   # R119: an open CRITICAL is not excepted
        if exc and exc[1] >= today:
            excepted.append({"key": it["key"], "reason": exc[0], "expires": exc[1]})
            continue
        if exc:
            it["text"] += f" (exception expired {exc[1]}: {exc[0]})"
        it["first_seen"] = first_seen.get(it["key"], it.get("written") or today)
        it["scope"] = it.get("scope") or _scope_for(it)
        kept.append(it)
    kept = _check88_after_build(kept, first_seen, today)

    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                                capture_output=True, text=True).stdout.strip()
    except Exception:
        commit = None
    bundle = {"generated_at": now.isoformat(), "host_commit": commit, "items": kept,
              "excepted": excepted, "config": snap, "throughput": throughput(prev, kept, excepted, today),
              "counts": {**{s: sum(1 for i in kept if i["section"] == s)
                            for s in ("act", "findings", "todos", "parity", "config", "weekly", "t7", "book",
                                      "signals", "go", "retirement")},
                         "no_scope": sum(1 for i in kept if not i["scope"])}}
    if write:
        STATE.mkdir(parents=True, exist_ok=True)
        BUNDLE.write_text(json.dumps(bundle, indent=1))
    return bundle


def render_text(b: dict) -> str:
    lines = [f"APEX weekend bundle — built {b['generated_at'][:16]} UTC @ {b.get('host_commit')}",
             "Decide each item at weekend maintenance: fix, wire a reader, or keep with a reason and a date.",
             "Nothing here is removed automatically.", _throughput_line(b.get("throughput")), ""]
    names = {"act": "ACT: OPEN CRITICALS (leave only by an action: fixed, scoped or dated)",
             "findings": "AUDIT FINDINGS (non-INFO)", "todos": "TODO MARKERS",
             "parity": "SIGNALS WITH NO READER", "config": "CONFIG CHANGED SINCE LAST BUNDLE",
             "weekly": "WEEKLY REPORT READ",
             "t7": "T7 MONTHLY READ (act rule evaluated; a layer firing or a failed control asks for a ruling)",
             "book": "DEMO BOOK HALTED (no comparison data while it stands)",
             "signals": "SIGNAL REGISTER (open hypotheses)",
             "go": "GO-CRITERION PROGRESS (R030: G1-G6 at 100 % with thresholds set meets it; G7 may stay below)",
             "retirement": "RETIREMENT (quiet and unarmed checks)"}
    for s, title in names.items():
        rows = [i for i in b["items"] if i["section"] == s]
        lines.append(f"{title} — {len(rows)}")
        for i in sorted(rows, key=lambda x: (x["first_seen"], x["key"])):
            lines.append(f"  [{i['severity']}] since {i['first_seen']}  {i['where']}  {i['text'][:220]}")
            lines.append(f"      scope: {i['scope']}" if i["scope"] else
                         "      NO PROPOSED SCOPE — write one before the bundle day "
                         "(audit/bundle_scopes.py, or the TODO's '— scope:' segment)")
        lines.append("")
    if b["excepted"]:
        lines.append(f"EXCEPTIONS KEPT ON PURPOSE — {len(b['excepted'])} (each with reason and expiry)")
    return "\n".join(lines)


def is_bundle_day(now: datetime | None = None) -> bool:
    """Today (ET) is the week's last NYSE session — Friday, or Thursday when Friday
    is a holiday — so the bundle is built from the week's last fresh state."""
    from backend.market_calendar import last_session_of_week
    d = (now or datetime.now(timezone.utc)).astimezone(NY).date()
    return d == last_session_of_week(d)


if __name__ == "__main__":
    b = build(write="--write" in sys.argv[1:])
    print(render_text(b))
