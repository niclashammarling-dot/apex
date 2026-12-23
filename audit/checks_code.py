"""
Code-health mechanical checks — CHECKs 3, 6, 10, 12, 16, 30, 31, 45, 48, 49,
50, 58, 59, 60, 61, 62, 74, 76, 79, 98, 103, 104; the R010 ports 1, 2, 8, 18, 20.

Covers: fractional qty in broker, test DB isolation, ticker signal data
coverage, L6 REVIEW context key parity, yfinance scalar extraction pattern,
startup live regime exit reconciliation, live bracket TIF/exit fallback,
static code analysis (ruff + connection-leak patterns), L5 POSITIONING yfinance retry
coverage, and — CHECK 74 — a static scan of tests/ for hardcoded dates
exposed to a decaying (>=, <=, <, >, timedelta) wall-clock comparison; CHECK 103, a register's forward date
read against the vault INDEX tag it quotes.
"""
import re
from pathlib import Path

from audit._audit_core import REPO, flag, nothing_to_judge, require_data_file, require_source, run_tool


# ── CHECK 3 — Fractional qty ──────────────────────────────────────────────────

def check3():
    path = REPO / "backend/brokers/alpaca.py"
    if not require_source(3, "Fractional qty", path):
        return
    text = path.read_text()
    for i, line in enumerate(text.splitlines(), 1):
        code = line.split("#", 1)[0]     # 12-18: the real line's comment says "integer", which exempted an int()-less line
        if re.search(r"^\s*qty\s*=", code) and "int(" not in code and "integer" not in code.lower():
            if "notional" in code or "price" in code:
                flag(3, "Fractional qty", "WARNING", f"backend/brokers/alpaca.py:{i}",
                     f"qty assigned without int(): {line.strip()[:60]}")


# ── CHECK 6 — Test DB isolation ───────────────────────────────────────────────

def check6():
    # Match the production DB path only when it's used as a value — assigned,
    # opened, or connected to. A string that merely mentions the path (e.g. in a
    # comment explaining what we're redirecting away from) is not a risk.
    _PATTERN = re.compile(
        r'(open|connect|Path|DB_PATH\s*=|sqlite3\.connect)\s*[(\s]*["\'].*apex\.db'
    )
    for fpath in (REPO / "tests").rglob("*.py"):
        for i, line in enumerate(fpath.read_text(errors="ignore").splitlines(), 1):
            if _PATTERN.search(line):
                rel = str(fpath.relative_to(REPO))
                flag(6, "Test DB isolation", "CRITICAL", f"{rel}:{i}",
                     "hardcoded reference to production DB path")


# ── CHECK 10 — Ticker signal data coverage ────────────────────────────────────

def check10():
    db_py    = REPO / "backend/db.py"
    regime_py = REPO / "backend/sector_regime.py"

    if db_py.exists():
        text = db_py.read_text()
        m = re.search(r'def get_ticker_daily_scores.*?days.*?=\s*(\d+)', text, re.DOTALL)
        if m and int(m.group(1)) < 180:
            flag(10, "Ticker data coverage", "WARNING", "backend/db.py:—",
                 f"get_ticker_daily_scores default days={m.group(1)}, should be 180")

    if regime_py.exists():
        for i, line in enumerate(regime_py.read_text().splitlines(), 1):
            if "get_ticker_daily_scores" in line and "days=" in line:
                m = re.search(r'days=(\d+)', line)
                if m and int(m.group(1)) < 180:
                    flag(10, "Ticker data coverage", "WARNING", f"backend/sector_regime.py:{i}",
                         f"compute_ticker_signals calls get_ticker_daily_scores(days={m.group(1)}), need 180")


# ── CHECK 16 — yfinance scalar extraction ─────────────────────────────────────

def check16():
    """
    Flag .iloc[-1] applied directly to a yfinance column slice without .flatten().
    Newer yfinance returns multi-column DataFrames even for single tickers — .iloc[-1]
    yields a Series instead of a scalar, silently breaking float() conversion.
    Safe pattern: .values.flatten()[-1]
    """
    _PATTERN = re.compile(r'\[["\']\w*[Cc]lose["\']\]\.iloc\[-1\]')

    for fpath in REPO.rglob("*.py"):
        if any(skip in str(fpath) for skip in ["node_modules", "venv", ".git", "__pycache__"]):
            continue
        text = fpath.read_text(errors="ignore")
        if "yf.download" not in text:
            continue
        if "_slice_history" in text:
            continue
        lines = text.splitlines()
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if _PATTERN.search(line) and ".flatten()" not in line and ".values" not in line:
                context = "\n".join(lines[max(0, i - 6):i - 1])
                if "yf.Ticker" in context:
                    continue
                rel = str(fpath.relative_to(REPO))
                flag(16, "yfinance scalar extraction", "WARNING", f"{rel}:{i}",
                     f"`.iloc[-1]` on column slice without `.flatten()`: {stripped[:70]}")


# ── CHECK 30 — Startup live regime exit reconciliation ───────────────────────

def check30():
    """
    Verify startup live regime exit reconciliation is wired in scheduler.py.

    Two structural assertions:
      1. _check_missed_live_exits is defined in scheduler.py.
      2. It is called in start_scheduler() AFTER _check_missed_eod_regime() — ordering
         is load-bearing: regime must be fresh before the exit check fires.

    Prevented by: 2026-05-07 gap analysis. Live regime exit check is an interval job;
    APScheduler does not fire it at scheduler.start(). Open positions could go
    unprotected for EXIT_CHECK_INTERVAL minutes after restart.
    """
    path = REPO / "backend/scheduler.py"
    text = path.read_text()

    if "_check_missed_live_exits" not in text:
        flag(30, "Startup live regime exit reconciliation", "CRITICAL",
             "backend/scheduler.py",
             "_check_missed_live_exits not defined — live positions unprotected at startup")
        return

    if "_check_missed_live_exits()" not in text:
        flag(30, "Startup live regime exit reconciliation", "CRITICAL",
             "backend/scheduler.py",
             "_check_missed_live_exits never called in start_scheduler")
        return

    eod_pos  = text.find("_check_missed_eod_regime()")
    live_pos = text.find("_check_missed_live_exits()")
    if eod_pos == -1 or live_pos <= eod_pos:
        flag(30, "Startup live regime exit reconciliation", "CRITICAL",
             "backend/scheduler.py",
             "_check_missed_live_exits must be called after _check_missed_eod_regime — "
             "regime result must be fresh before exit check fires")


# ── CHECK 31 — Live bracket TIF and exit reconciliation ──────────────────────

def check31():
    """
    Verify live bracket orders use GTC TIF and check_live_exits has position-level
    reconciliation fallback.

    Two structural assertions:
      1. place_bracket_order in brokers/alpaca.py uses TimeInForce.GTC, not TimeInForce.DAY.
         DAY TIF expires bracket legs at market close — position sits unprotected from the
         next morning with no exit ever firing.
      2. check_live_exits in live_trades_tracker.py contains the position-reconciliation
         fallback (_find_exit_from_orders). Covers manual closes, expired bracket legs,
         OCA triggers, corporate actions.

    Prevented by: 2026-05-08. CAT entered April 10, bracket legs expired same day
    (DAY TIF), position sat at +14% for 4 weeks with no exit.
    """
    broker_path  = REPO / "backend/brokers/alpaca.py"
    tracker_path = REPO / "backend/live_trades_tracker.py"

    broker_text  = broker_path.read_text()
    tracker_text = tracker_path.read_text()

    if "TimeInForce.GTC" not in broker_text:
        flag(31, "Live bracket TIF and exit reconciliation", "CRITICAL",
             "backend/brokers/alpaca.py",
             "TimeInForce.GTC not found in place_bracket_order — bracket legs will expire at market close")
        return

    if "TimeInForce.DAY" in broker_text and "place_bracket_order" in broker_text:
        fn_start = broker_text.find("def place_bracket_order")
        fn_end   = broker_text.find("\ndef ", fn_start + 1)
        fn_body  = broker_text[fn_start:fn_end]
        if "TimeInForce.DAY" in fn_body:
            flag(31, "Live bracket TIF and exit reconciliation", "CRITICAL",
                 "backend/brokers/alpaca.py",
                 "TimeInForce.DAY used in place_bracket_order — must be GTC for bracket legs to persist")
            return

    if "_find_exit_from_orders" not in tracker_text:
        flag(31, "Live bracket TIF and exit reconciliation", "CRITICAL",
             "backend/live_trades_tracker.py",
             "_find_exit_from_orders missing — no fallback for positions closed outside bracket mechanism")
        return

    if "alpaca_positions" not in tracker_text:
        flag(31, "Live bracket TIF and exit reconciliation", "CRITICAL",
             "backend/live_trades_tracker.py",
             "position-reconciliation snapshot (alpaca_positions) missing from check_live_exits")


# ── CHECK 45 — Static code analysis ─────────────────────────────────────────

def check45():
    """
    Two sub-checks run on production backend (excludes backtest/).

    Sub-check A — ruff (E, F, W rules, ignore E501):
      Any finding in backend/ outside of backtest/ is WARNING. Catches unused
      imports, undefined names, unused variables, and f-string issues that
      slip through review. Backtest scripts are excluded — they are analysis
      tooling, not runtime code.

    Sub-check C — tests/ bug classes (2026-12-18): ruff F821/F811/F841 on tests/, each WARNING
      (a test with an undefined name, a shadowed import or an unused mock checks less than it reads as).

    Sub-check B — Connection leak pattern:
      `with get_db() as conn:` in any .py file outside tests/. sqlite3's
      context manager only manages transactions — it never closes the connection.
      Only the try/finally conn.close() pattern is safe. Each match is WARNING.

    Prompted by: 2026-05-29 manual audit found two leaked connections in
    scheduler.py (_check_missed_eod_regime, _check_missed_sentiment_prefetch).
    """
    import sys

    # Sub-check A — ruff
    # sys.executable, not "python3": under the scheduler the bare name resolved
    # to the venv's python, which had no ruff — rc 1, empty stdout, zero
    # findings, no flag. Every scheduled run of this sub-check before 2026-09-16
    # evaluated nothing and rendered clean (13 findings appeared the first time
    # it ran with ruff on the path). run_tool() is the class fix. --exit-zero:
    # ruff otherwise exits 1 for "findings present", which is the same code as
    # "module not found" — with it, any nonzero rc means the tool did not run.
    try:
        result = run_tool(45, "Static code analysis",
                          [sys.executable, "-m", "ruff", "check", "backend/",
                           "--select", "E,F,W", "--ignore", "E501",
                           "--output-format", "concise", "--exit-zero"],
                          timeout=30)
        # None → run_tool recorded SKIPPED for the ruff pass; sub-check B still runs.
        for line in (result.stdout.splitlines() if result is not None else []):
            # Skip backtest/ — analysis scripts, not runtime code
            if "/backtest/" in line or "\\backtest\\" in line:
                continue
            # ruff concise format: path:line:col: CODE message
            if re.match(r"^backend/.*\.py:\d+:\d+:", line):
                parts = line.split(":", 3)
                file_line = f"{parts[0]}:{parts[1]}"
                detail    = parts[3].strip() if len(parts) > 3 else line
                flag(45, "Static code analysis", "WARNING", file_line,
                     f"ruff: {detail}")
    except Exception as e:
        flag(45, "Static code analysis", "WARNING", "audit/checks_code.py",
             f"ruff sub-check failed: {e}")

    # Sub-check C — bug classes in tests/ (INDEX "APEX CHECK 45 reads tests/", 2026-12-18; measured 10-23 and 12-18):
    # an undefined name (F821), a redefinition (F811) or an assigned-and-unused local (F841) in a test means the test
    # checks less than it reads as. Founding case: test_live_reconciliation's get_positions_mock, created and never
    # asserted. Only these three codes: the other 70-odd style findings in tests/ are not bugs, and no blanket --fix
    # (10-23: it would have removed re-exports the tests import).
    try:
        result = run_tool(45, "Static code analysis",
                          [sys.executable, "-m", "ruff", "check", "tests/",
                           "--select", "F821,F811,F841",
                           "--output-format", "concise", "--exit-zero"],
                          timeout=30)
        for line in (result.stdout.splitlines() if result is not None else []):
            if re.match(r"^tests/.*\.py:\d+:\d+:", line):
                parts = line.split(":", 3)
                flag(45, "Static code analysis", "WARNING", f"{parts[0]}:{parts[1]}",
                     f"ruff (tests/, bug class): {parts[3].strip() if len(parts) > 3 else line}")
    except Exception as e:
        flag(45, "Static code analysis", "WARNING", "audit/checks_code.py",
             f"ruff tests/ sub-check failed: {e}")

    # Sub-check B — connection leak pattern
    _LEAK = re.compile(r"\bwith\s+get_db\(\)\s+as\b")
    for fpath in REPO.rglob("*.py"):
        if any(skip in str(fpath) for skip in ["node_modules", "venv", ".git", "__pycache__", "tests/", "/audit/"]):
            continue
        try:
            for i, line in enumerate(fpath.read_text(errors="ignore").splitlines(), 1):
                if _LEAK.search(line) and not line.strip().startswith("#"):
                    rel = str(fpath.relative_to(REPO))
                    flag(45, "Static code analysis", "WARNING", f"{rel}:{i}",
                         "`with get_db() as conn` — sqlite3 context manager never closes "
                         "the connection; use try/finally conn.close()")
        except Exception:
            continue


def check48():
    """
    Verify that all three yfinance fetch paths in l5_positioning.py have retry
    loops to handle silently-broken responses from the shared curl_cffi session.

    Three paths must each show `for attempt in range(2)`:
      1. _fetch_options_chains  — silent empty t.options under concurrent load
      2. _check_relative_strength — partial batch response (ticker column absent)
      3. _check_volume_accumulation — wrong-ticker columns (curl_cffi session collision)

    Prevented by: 2026-06-02 incident where AVGO failed all four L5 POSITIONING sub-checks
    repeatedly. Root cause: shared BoringSSL TLS singleton returns stale/partial
    data under concurrent yfinance load. Retry paths close the false-negative loop.
    """
    lock4 = REPO / "backend/gate/l5_positioning.py"
    if not lock4.exists():
        flag(48, "L5 POSITIONING yfinance retry coverage", "CRITICAL", str(lock4),
             "l5_positioning.py not found")
        return

    src = lock4.read_text()

    # Each function must contain its own retry loop
    import ast
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        flag(48, "L5 POSITIONING yfinance retry coverage", "CRITICAL", str(lock4),
             f"syntax error parsing l5_positioning.py: {e}")
        return

    # Extract function bodies as source slices by line range
    funcs: dict[str, str] = {}
    lines = src.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            end = getattr(node, "end_lineno", None)
            if end:
                funcs[node.name] = "\n".join(lines[node.lineno - 1: end])

    # Any retry count >= 2 satisfies the intent; the literal range(2) match
    # went CRITICAL on 2026-07-16's widening to range(3) (found 2026-09-11).
    retry_pattern = re.compile(r"for attempt in range\(([2-9]|\d{2,})\)")
    missing = []
    for fn in ("_fetch_options_chains", "_check_relative_strength", "_check_volume_accumulation"):
        body = funcs.get(fn, "")
        if not retry_pattern.search(body):
            missing.append(fn)

    if missing:
        flag(48, "L5 POSITIONING yfinance retry coverage", "CRITICAL",
             "backend/gate/l5_positioning.py",
             f"retry loop missing from: {', '.join(missing)} — "
             "silent yfinance failures under concurrent load will surface as permanent sub-check failures")


def check49():
    """
    Verify L5 POSITIONING uses group-constraint logic (not flat min_pass) and that
    price-check error paths carry "error": True.

    The MSFT/June-2026 post-mortem showed that a flat 2-of-4 pass threshold
    allowed options-only passes when both price checks were erroring — the gate
    claimed "leading signals confirmed" while both price-based sub-checks had
    data errors. Fix: price group (RS + VA) and options group (PCR + UC) must
    each pass independently; any error in the price group fails the price group.

    Sub-check A: evaluate() contains group-constraint variables
      (price_group_pass and options_group_pass).
    Sub-check B: error return paths in _check_relative_strength and
      _check_volume_accumulation carry "error": True so the group logic can
      distinguish data errors from genuine signal failures.
    """
    lock4 = REPO / "backend/gate/l5_positioning.py"
    if not lock4.exists():
        flag(49, "L5 POSITIONING group constraint", "CRITICAL", str(lock4),
             "l5_positioning.py not found")
        return

    src = lock4.read_text()

    import ast
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        flag(49, "L5 POSITIONING group constraint", "CRITICAL", str(lock4),
             f"syntax error parsing l5_positioning.py: {e}")
        return

    lines = src.splitlines()
    funcs: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            end = getattr(node, "end_lineno", None)
            if end:
                funcs[node.name] = "\n".join(lines[node.lineno - 1: end])

    # Sub-check A: group variables present in evaluate()
    evaluate_body = funcs.get("evaluate", "")
    missing_vars = [v for v in ("price_group_pass", "options_group_pass")
                    if v not in evaluate_body]
    if missing_vars:
        flag(49, "L5 POSITIONING group constraint", "CRITICAL",
             "backend/gate/l5_positioning.py",
             f"group constraint variables missing from evaluate(): {', '.join(missing_vars)} — "
             "flat min_pass threshold reinstated; options-only passes will be approved when price checks error")

    # Sub-check B: error flag in price-check functions
    for fn in ("_check_relative_strength", "_check_volume_accumulation"):
        body = funcs.get(fn, "")
        if '"error": True' not in body and "'error': True" not in body:
            flag(49, "L5 POSITIONING group constraint", "CRITICAL",
                 "backend/gate/l5_positioning.py",
                 f"{fn}() missing '\"error\": True' on data-error return paths — "
                 "group logic cannot distinguish data errors from signal failures")


def check50():
    """
    Verify no recent TRADE_EXECUTED entry passed L5 POSITIONING on a single group.

    The 2026-06-02 CRM/NVDA/FDX incident: flat 2-of-4 min_pass let through
    entries where the price group (RS+VA) or options group (PCR+UC) was
    entirely failing. NVDA had RS+VA both fail; FDX had PCR+UC both fail.
    Fix (d70ab53): group constraint requires both groups to pass.

    CHECK 49 verifies the code has the group constraint. This check verifies
    the runtime data: no executed trade in the last 30 trading days has
    both price sub-checks failing OR both options sub-checks failing.

    A failure here means either: (a) the group constraint code was bypassed,
    (b) a regression to flat min_pass, or (c) a data serialisation bug where
    l5_positioning_checks doesn't match the actual pass decision.
    """
    import json
    import sqlite3

    db_path = REPO / "data" / "apex.db"
    if not require_data_file(50, "L5 POSITIONING group constraint (live data)", db_path):
        return

    # Both books since 2026-12-18 (the three-book rule): until then it read live only, and opened the
    # database read-write. Demo runs the same shared L5 code and writes the same columns.
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = []
        for book, table in (("live", "live_gate_history"), ("demo", "demo_gate_history")):
            rows += [(book, table, *r) for r in con.execute(
                f"""
                SELECT ticker, timestamp, l5_positioning_checks
                FROM {table}
                WHERE gate_decision = 'TRADE_EXECUTED'
                  AND l5_positioning_pass = 1
                  AND l5_positioning_checks IS NOT NULL
                  AND timestamp >= '2026-06-03'
                ORDER BY timestamp DESC
                """
            ).fetchall()]
    finally:
        con.close()

    for book, table, ticker, ts, checks_json in rows:
        try:
            checks = json.loads(checks_json)
        except (json.JSONDecodeError, TypeError):
            continue

        rs_pass   = bool(checks.get("relative_strength",   {}).get("pass", False))
        va_pass   = bool(checks.get("volume_accumulation", {}).get("pass", False))
        pcr_pass  = bool(checks.get("put_call_ratio",      {}).get("pass", False))
        uc_pass   = bool(checks.get("unusual_calls",       {}).get("pass", False))

        # A book whose price group judges nothing (S29, demo's l5_positioning_leading_price off) marks both checks on the row itself.
        price_group   = rs_pass or va_pass or all(checks.get(c, {}).get("recorded_only") for c in ("relative_strength", "volume_accumulation"))
        options_group = pcr_pass or uc_pass

        if not price_group:
            flag(50, "L5 POSITIONING group constraint (live data)", "CRITICAL",
                 f"data/apex.db:{table}",
                 f"{book} {ticker} @ {ts[:10]}: TRADE_EXECUTED with both price sub-checks failing "
                 f"(RS={rs_pass}, VA={va_pass}) — group constraint bypassed or code regressed")
        elif not options_group:
            flag(50, "L5 POSITIONING group constraint (live data)", "CRITICAL",
                 f"data/apex.db:{table}",
                 f"{book} {ticker} @ {ts[:10]}: TRADE_EXECUTED with both options sub-checks failing "
                 f"(PCR={pcr_pass}, UC={uc_pass}) — group constraint bypassed or code regressed")


# ── CHECK 58 — Gate-result insert call-site field completeness ───────────────

def check58():
    """
    Every call site of insert_demo_gate_result() / insert_live_gate_result()
    must supply all five fields that db.py added defaults for piecemeal
    (ticker_signal, earnings_near, days_to_earnings, l4_sentiment_score,
    l4_sentiment_conviction) — db.py's per-field .get() fallback only covers the
    fields someone remembered to add there; a call site missing a field
    that db.py does NOT default raises sqlite3.ProgrammingError and kills
    the whole gate cycle silently (2026-06-23: demo's skipped-ticker call
    site omitted earnings_near/days_to_earnings, added by 6d9f497 12 days
    earlier with no fallback — every cooloff/held ticker crashed run()).

    AST-parses each insert_*_gate_result(...) call site's dict literal arg
    and flags any missing required key.
    """
    import ast

    REQUIRED_KEYS = {
        "ticker_signal", "earnings_near", "days_to_earnings",
        "l4_sentiment_score", "l4_sentiment_conviction",
    }
    targets = {
        "insert_demo_gate_result": REPO / "backend/gate/gate_runner.py",
        "insert_live_gate_result": REPO / "backend/gate/gate_runner_live.py",
    }

    for fn_name, path in targets.items():
        if not path.exists():
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == fn_name and node.args
                    and isinstance(node.args[0], ast.Dict)):
                continue
            present = {
                k.value for k in node.args[0].keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
            missing = REQUIRED_KEYS - present
            if missing:
                flag(58, "Gate-result insert field completeness", "CRITICAL",
                     f"{path.relative_to(REPO)}:{fn_name}() call at line {node.lineno}",
                     f"missing key(s) {sorted(missing)} — will raise sqlite3.ProgrammingError "
                     "if db.py has no fallback default for any of them")


# ── CHECK 59 — Alpaca SDK imports must be module-level ───────────────────────

def check59():
    """
    backend/brokers/alpaca.py must import alpaca.trading.* at module load
    time, not inside function bodies. Per-function lazy imports let
    concurrent threads (gate runner's ThreadPoolExecutor + FastAPI request
    threads polling /live/account, /live/positions, /live/orders) race to
    import the same submodule for the first time, which deadlocks CPython's
    per-module import lock and poisons the process until restart
    (2026-06-23: live gate stopped firing after 18:55, traced to a deadlock
    on "_ModuleLock('alpaca.trading.enums')"). alpaca-py is an unconditional
    dependency (requirements.txt) — there is no startup-safety reason for
    the lazy pattern.
    """
    path = REPO / "backend/brokers/alpaca.py"
    if not require_source(59, "Alpaca SDK imports must be module-level", path):
        return

    for i, line in enumerate(path.read_text().splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("from alpaca.") or stripped.startswith("import alpaca."):
            if line[0] in (" ", "\t"):  # indented = inside a function body
                flag(59, "Alpaca SDK imports must be module-level", "CRITICAL",
                     f"backend/brokers/alpaca.py:{i}",
                     f"'{stripped}' is imported inside a function — move to module top-level "
                     "to eliminate the concurrent-first-import deadlock")


# ── CHECK 60 — L5 POSITIONING yfinance futures must specify a timeout ────────

def check60():
    """
    Every fut.result(...) call in l5_positioning.py's evaluate() must pass
    an explicit timeout=. yf.Ticker().options/.option_chain() take no
    timeout parameter, and curl_cffi's shared BoringSSL singleton has been
    observed to hang outright under concurrent load rather than raise.
    Without a bounded .result(), one hung ticker blocks
    ThreadPoolExecutor.shutdown(wait=True) forever — no further gate
    cycles run (2026-06-23 incident; see CHECK 7 file scope note).
    """
    import ast

    path = REPO / "backend/gate/l5_positioning.py"
    if not require_source(60, "L5 POSITIONING futures must specify a timeout", path):
        return
    try:
        tree = ast.parse(path.read_text())
    except SyntaxError as e:
        flag(60, "L5 POSITIONING futures must specify a timeout", "WARNING", "backend/gate/l5_positioning.py",
             f"CHECK 60 did not evaluate: the file does not parse ({e})")
        return

    fn_node = next(
        (n for n in ast.walk(tree)
         if isinstance(n, ast.FunctionDef) and n.name == "evaluate"),
        None,
    )
    if fn_node is None:
        flag(60, "L5 POSITIONING futures must specify a timeout", "WARNING", "backend/gate/l5_positioning.py",
             "CHECK 60 did not evaluate: no function named evaluate (renamed?)")
        return

    for node in ast.walk(fn_node):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "result"
                and not any(kw.arg == "timeout" for kw in node.keywords)):
            flag(60, "L5 POSITIONING futures must specify a timeout", "CRITICAL",
                 f"backend/gate/l5_positioning.py:{node.lineno}",
                 ".result() called without timeout= — a hung yfinance call can "
                 "block the gate cycle forever")


def check61():
    """
    All exit-path outcome classifications in wallet.py and
    live_trades_tracker.py must use >= 0 (not > 0) to classify WIN.

    The asymmetry bug (check_regime_exits used > 0, check_exits used >= 0)
    caused identical zero-PnL trades to be recorded as WIN or LOSS depending
    on which exit mechanism fired, distorting win-rate and performance metrics.
    Fixed 2026-06-25. This check prevents regression and catches the same
    class of bug in live_trades_tracker.py.
    """
    import re

    targets = [
        REPO / "backend/wallet.py",
        REPO / "backend/live_trades_tracker.py",
    ]
    for path in targets:
        if not path.exists():
            continue
        text = path.read_text()
        for lineno, line in enumerate(text.splitlines(), 1):
            # `pnl` as well as `pnl_pct` (12-18): live classifies on dollar pnl, and the pnl_pct-only pattern read
            # live_trades_tracker.py's five `pnl > 0` sites as clean from 06-25 to 12-18.
            if re.search(r'outcome\s*=\s*"WIN"\s+if\s+pnl(?:_pct)?\s*>\s*0\b', line):
                flag(61, "Breakeven outcome must use >= 0 not > 0", "HIGH",
                     f"{path.relative_to(REPO)}:{lineno}",
                     "pnl > 0 classifies breakeven trades as LOSS; use >= 0")


def check62():
    """
    L5 POSITIONING's evaluate() and data-fetch paths must retain two concurrency guards:
      1. NoneType guard: check results accessed via `v and v.get("pass")` not
         bare `v["pass"]`; ThreadPoolExecutor may return None if a check function
         exits via an unhandled exception path (2026-06-30 incident).
      2. MultiIndex guard: `isinstance(raw.columns, ...MultiIndex)` + xs()
         normalization; concurrent yfinance session reuse can inject MultiIndex
         column structure into single-ticker downloads (2026-06-30 incident).
    Note: checks that the known guard patterns persist; does not cover novel
    None-producing escape paths that bypass evaluate()'s aggregation layer.
    """
    import re

    path = REPO / "backend/gate/l5_positioning.py"
    if not require_source(62, "L5 POSITIONING NoneType guard missing", path):
        return
    text = path.read_text()

    if not re.search(r'v\s+and\s+v\.get\(', text):
        flag(62, "L5 POSITIONING NoneType guard missing", "CRITICAL",
             "backend/gate/l5_positioning.py",
             "v and v.get() guard absent from evaluate() — bare v['pass'] crashes "
             "on None futures results from ThreadPoolExecutor")

    if not re.search(r'isinstance\(.*\.columns.*MultiIndex\)', text):
        flag(62, "L5 POSITIONING MultiIndex normalization missing", "CRITICAL",
             "backend/gate/l5_positioning.py",
             "isinstance(raw.columns, MultiIndex) guard absent — concurrent yfinance "
             "session reuse can inject MultiIndex structure into single-ticker downloads")


# Files reviewed for CHECK 74 and found safe (2026-10-10, weekend bundle): file →
# (reason, expiry YYYY-MM-DD, sha256 prefix of the file as reviewed). A file edited
# since, or past its expiry, is flagged again — a review covers the text it read.
_C74_REVIEWED: dict[str, tuple[str, str, str]] = {
    "tests/test_live_exit_lock.py": (
        "the dated literals are exit timestamps passed to close_live_trade, never compared to now; "
        "the entry is relative to now since d02f8ab; re-reviewed 2026-11-14 after the fake exit lookup took "
        "the anchor keyword (audit finding 7; no date change); re-reviewed 2026-11-28 after the config stubs were built through tests/book_cfg.py from the tracked live file (R150 b; measured, no test in the population depends on a value it does not state; no date change)", "2027-04-10", "5f85b09eeee98c1d"),
    "tests/test_live_reconciliation.py": (
        "reviewed 2026-09-10: young-entry tests use _recent_timestamp(); the fixed dates are fill dates "
        "that must postdate _open_trade's fixed entry, and time-stop tests want an old entry; re-reviewed "
        "2026-10-13 after adding filled_at = None to a fake order (no date change); re-reviewed 2026-10-24 after the "
        "L0 loss-cap tests gained equity and starting_balance mocks (no date change); re-reviewed 2026-10-31 after "
        "the corroborated-exit test stubbed _current_price (Finding 5 Yahoo guard; no date change); re-reviewed "
        "2026-10-31 after the config mocks took the phase 3 key names (no date change); re-reviewed 2026-11-01 "
        "after the L0 constant and the candidate query took their derived names (no date change); re-reviewed 2026-11-07 "
        "after the orphan-sweep recency tests (fill and submission times 2026-07-01..11-03 compared only with each "
        "other: cancel_orphan_brackets reads no clock); re-reviewed 2026-11-21 after the M4 loss-cap constant became shared "
        "(L0_PORTFOLIO_LOSS_CAP_MAX, R067 a; no date change); re-reviewed 2026-11-28 after the config stubs were built through tests/book_cfg.py from the tracked live file (R150 b; measured, no test in the population depends on a value it does not state; no date change); re-reviewed 2026-12-07 after the CHECK 66 induced-failure tests (a tmp database without live_trades, a file that is not a database; the one new date is in a docstring, compared to nothing; no date change); re-reviewed 2026-12-18 after CHECK 45 sub-check C (an unused `row` binding dropped, `get_positions_mock.assert_called()` added; no date change)", "2027-04-10", "d2e925c2d0d717e5"),
    "tests/test_entry_fill.py": (
        "reviewed 2026-10-13: exit-check entries are an hour before now (_open_trade default); the fixed "
        "dates are fill timestamps and CHECK 89 entries read with a fixed now; re-reviewed 2026-10-31 after the "
        "wide-fill tests (an entry on 2026-10-01 read with the same fixed now 2026-10-13: 12 days, never decays "
        "into the 7-day window); re-reviewed 2026-11-28 after the config stubs were built through tests/book_cfg.py from the tracked live file (R150 b; measured, no test in the population depends on a value it does not state; no date change); re-reviewed 2026-12-10 (T4 of the 12-12 order) after 17a7682 added one stub line (`_check89_entry_status`, R163 a; no date change)", "2027-04-13", "a9ac8c27c39469f7"),
    "tests/test_time_stop_fresh_reread.py": (
        "a time-stop test with an old fixed entry (2026-08-04): it only moves further past max_hold_days, "
        "never back into another branch; re-reviewed 2026-11-28 after the config stubs were built through tests/book_cfg.py from the tracked live file (R150 b; measured, no test in the population depends on a value it does not state; no date change)", "2027-04-10", "3ea21e824dd47551"),
    "tests/test_lock_codes.py": (
        "reviewed 2026-12-10 (T4 of the 12-12 order, apex f978ae7; the file's tests ran green): the cooloff rows are written at now; the absolute dates feed the funnel counts (2099) and "
        "decorate_rows, compared to nothing that reads the clock; re-reviewed 2026-12-18 after ed3690d added the market-trend row test: its 2026-12-11 and 2026-12-17 "
        "timestamps are compared to lock_codes.ADDED_CHECKS' fixed day (2026-12-17), not to a clock (no date change); re-reviewed 2026-12-23 after lock labels 4b M7 "
        "moved the cooloff test's rows from signals to demo_gate_history (no date change)", "2027-06-10", "2144bae2f90f08d8"),
    "tests/test_phase4b_moves.py": (
        "reviewed 2026-12-23 (built the same day): the cooloff rows are written at now minus minutes; the candidate query is asked with an injected now of 2031-03-07 and "
        "its rows stand in that minute; the two fixed signal rows (2026-05-01, 2026-12-23) are all pruned whatever their age (keep_per_ticker 0); the two cycle times are "
        "compared to each other by nobody, which is the test's point", "2027-06-23", "edd306610a4e5f83"),
    "tests/test_exception_census.py": (
        "reviewed 2026-12-18 (built the same day, 4c089c7): check108 takes today as an argument and the census rows carry fixed days; start_scheduler "
        "appears only as text in a read of the serving and scheduler sources, never called, so nothing compares a fixed date to a clock", "2027-06-18", "664849c2c1de6e84"),
    "tests/test_demo_exit_catch_up.py": (
        "reviewed 2026-12-10 (T4 of the 12-12 order, apex f978ae7; the file's tests ran green): the trade's timestamp is now minus at most 150 minutes against max_hold_days 25; the dated "
        "bars feed _walk_bars, which reads no clock", "2027-06-10", "d9ce476cb2910c9e"),
    "tests/test_e1_remainder.py": (
        "reviewed 2026-12-10 (T4 of the 12-12 order, apex f978ae7; the file's tests ran green): the cooloff rows are now minus 30 h; CYCLE feeds only the client order id; the 2031 trades "
        "are read with an injected now", "2027-06-10", "b45a5756f1a3efe1"),
    "tests/test_gate_slot_evidence.py": (
        "reviewed 2026-12-10 (T4 of the 12-12 order, apex f978ae7; the file's tests ran green): the capacity test deletes the live cycles and writes its own at now; the 2026-11-07 cycles "
        "belong to other tests", "2027-06-10", "46dbb904a39dd420"),
    "tests/test_audit_check93.py": (
        "reviewed 2026-12-10 (T4 of the 12-12 order, apex f978ae7; the file's tests ran green): get_daily_open's end = min(start + 1 day, now - 16 min) for 2026-09-10/11 has been settled "
        "at start + 1 day since 09-11 and stays there (one-way, the shape the check excludes for ==)",
        "2027-06-10", "8ed033ab58a4ea8c"),
}


def _c74_without_docstrings(text: str) -> str:
    """The test file with its docstrings blanked (module, class, function), so a date written in prose is not
    read as a fixture date. Unparseable text is returned whole: the scan stays as wide as before."""
    import ast
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return text
    lines = text.split("\n")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                for i in range(first.lineno - 1, first.end_lineno):
                    lines[i] = ""
    return "\n".join(lines)


def check74():
    """
    Static scan for the decaying-comparison test shape (2026-09-10, design
    review of recovered/activities-reader): a test hardcodes a past date,
    and backend code compares a value derived from it against
    date.today()/datetime.now() using >=, <=, <, >, or timedelta arithmetic
    — not ==. As real days pass, the fixed date silently drifts across
    that threshold and the test starts exercising a different branch with
    no error anywhere. Three confirmed instances the same session: three
    TestReconciliationFreeze tests (max_hold_days=25) whose entry date
    aged past its window and started hitting the real, unmocked Alpaca
    endpoint instead of the mocked reconciliation path they were written
    to test.

    Deliberately narrow to the decaying operators, not "any hardcoded date
    near a wall-clock read" — a bare == against a fixed past date can only
    ever coincidentally match (astronomically unlikely, and once the
    calendar passes it, permanently safe going forward, never drifting
    back toward a false positive). Flagging that shape too would be the
    same false-positive-erodes-trust failure the lint's exact-match
    ghost-compile detector already produced once this month — see
    2026-09-01 in the vault.

    Two-pass, both static, no runtime dependency. Backend-side pass has two
    tiers, because the real 2026-09-10 instance split the clock read and
    the decaying comparison across two functions — `_trading_days_since()`
    reads date.today() internally with no comparison of its own; the
    decaying `>= max_hold_days` happens one level up, in its caller, against
    that function's *return value*, not against date.today() by name:
      Tier A (direct): a function whose OWN body contains both a wall-clock
        read (date.today()/datetime.now()) and a decaying comparison (>=,
        <=, <, >, or timedelta) against it.
      Tier B (indirect): a function that calls a Tier-A-or-clock-reading
        function and applies a decaying comparison directly to that call's
        result (`some_func(...) >= x` or `x <= some_func(...)`).
    Then: scan tests/ for files that hardcode an absolute ISO date/datetime
    literal AND call one of those specific flagged function names (as
    `name(` or `.name(`, not just the substring anywhere in the file — an
    earlier, module-granularity version of this check flagged
    test_gate_runners.py for merely mentioning "scheduler" in an unrelated
    patch target, the exact false-positive-by-coincidence shape this check
    exists to avoid producing itself), with no
    patch(...date.today...)/patch(...datetime.now...) in the same file (a
    patched clock isn't exposed to real elapsed time).

    File-level granularity for the finding itself, not per-test-function —
    a human triages from there; the check's job is to make sure this class
    doesn't reopen silently the next time a new test picks a fixed date.
    """
    import ast

    # datetime.now(tz) counts too (2026-11-14): the demo book's _trading_days_since read
    # datetime.now(timezone.utc) and was never seen by the empty-parens pattern.
    _CLOCK = r'date\.today\(\)|datetime\.now\([^)]*\)'
    # Deliberately requires the operator (or the timedelta arithmetic) to
    # sit directly against the clock read itself, not just co-occur
    # anywhere in a large function — a backtest engine's run() uses
    # timedelta pervasively for synthetic historical dates with zero
    # relation to real elapsed time; a bare "timedelta appears somewhere"
    # trigger flagged exactly that, a second false-positive shape caught
    # while building this check.
    decay_op = re.compile(
        rf'(>=|<=|<(?!=)|>(?!=))\s*({_CLOCK})'
        rf'|({_CLOCK})\s*(>=|<=|<(?!=)|>(?!=))'
        rf'|({_CLOCK})\s*[-+]\s*timedelta'
    )
    clock_read = re.compile(_CLOCK)

    # First sub-pass: which functions read the clock at all (Tier A pool +
    # the callees Tier B looks for), and which functions are Tier-A
    # decaying on their own.
    clock_reading_functions = set()
    tier_a = set()
    function_sources: dict[str, str] = {}
    backend_dir = REPO / "backend"
    if backend_dir.exists():
        for path in backend_dir.rglob("*.py"):
            try:
                source = path.read_text(errors="ignore")
                tree = ast.parse(source)
            except Exception:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                segment = ast.get_source_segment(source, node) or ""
                function_sources[node.name] = segment
                if clock_read.search(segment):
                    clock_reading_functions.add(node.name)
                    if decay_op.search(segment):
                        tier_a.add(node.name)

    # The clock read can sit more than one call away (2026-11-14, audit finding 7 moved
    # the hold count's read to market_calendar._today_ny, two calls below
    # _trading_days_since): a function that calls a clock-reading function by name reads
    # the clock too, to a fixed point. Tier B then sees the caller that compares the result.
    while clock_reading_functions:
        callee = re.compile(r'\b(' + '|'.join(map(re.escape, sorted(clock_reading_functions))) + r')\s*\(')
        grown = {n for n, seg in function_sources.items()
                 if n not in clock_reading_functions and callee.search(seg.split("\n", 1)[-1])}
        if not grown:
            break
        clock_reading_functions |= grown

    # Second sub-pass: Tier B — a function calling one of the clock-reading
    # functions and comparing that call's result with a decaying operator,
    # even though the caller's own body never mentions date.today()/
    # datetime.now() by name.
    tier_b = set()
    compared_callees = set()   # clock-reading functions whose result a decaying comparison reads (2026-12-10)
    if clock_reading_functions:
        for name in clock_reading_functions:
            call_adjacent_compare = re.compile(
                rf'{re.escape(name)}\([^)]*\)\s*(>=|<=|<(?!=)|>(?!=))'
                rf'|(>=|<=|<(?!=)|>(?!=))\s*{re.escape(name)}\('
            )
            for caller, segment in function_sources.items():
                if caller == name:
                    continue
                if call_adjacent_compare.search(segment):
                    tier_b.add(caller)
                    compared_callees.add(name)

    decaying_functions = tier_a | tier_b
    if not decaying_functions:
        return  # clean: no decaying date-comparison function found

    iso_date   = re.compile(r'"20\d\d-\d\d-\d\d')
    clock_mock = re.compile(r'patch\([^)]*(date\.today|datetime\.now)')
    # 2026-12-10 (T4 of the 12-12 order): a clock frozen by monkeypatch.setattr is patched too, whether the
    # target is the module's `datetime`/`date` name or a clock-reading function by name (a stubbed
    # `sessions_since` or `_trading_days_since` never reads the wall clock). Three of the 12-04 bundle's ten.
    # Only a function whose result a decaying comparison reads (Tier A, or a Tier B callee) counts: stubbing
    # some other clock reader (wallet._bars_since) leaves the compared read live.
    _patched = r'datetime|date|' + '|'.join(map(re.escape, sorted(tier_a | compared_callees)))
    setattr_mock = re.compile(
        rf'monkeypatch\.setattr\(\s*[\w.]+\s*,\s*["\']({_patched})["\']'
        rf'|monkeypatch\.setattr\(\s*["\'][\w.]*\.({_patched})["\']')
    tests_dir  = REPO / "tests"
    if not require_source(74, "Decaying date-comparison test shape", tests_dir):
        return

    call_patterns = {name: re.compile(rf'[.\s]{re.escape(name)}\s*\(')
                      for name in decaying_functions}

    for path in tests_dir.glob("test_*.py"):
        try:
            text = path.read_text(errors="ignore")
        except Exception:
            continue
        # A date inside a docstring is prose, compared to nothing (2026-12-10: test_scheduler_registration's
        # only date opens a docstring, `"""2026-09-22: moved ...`).
        if not iso_date.search(_c74_without_docstrings(text)):
            continue
        referenced = sorted(n for n, pat in call_patterns.items() if pat.search(text))
        if not referenced:
            continue
        if clock_mock.search(text) or setattr_mock.search(text):
            continue  # clock is patched somewhere in this file — not exposed
        rel = str(path.relative_to(REPO))
        rev = _C74_REVIEWED.get(rel)
        if rev:
            import hashlib
            from datetime import date
            reason, expires, digest = rev
            now_digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
            if now_digest == digest and date.today().isoformat() <= expires:
                continue
            why = "edited since its review" if now_digest != digest else f"review expired {expires}"
            flag(74, "Decaying date-comparison test shape", "WARNING", rel,
                 f"reviewed file {why} — re-review ({reason})")
            continue
        flag(74, "Decaying date-comparison test shape", "WARNING", rel,
             f"hardcoded absolute date(s) alongside a call into decaying "
             f"wall-clock function(s) {', '.join(referenced)} — verify this "
             f"still exercises the intended branch, not one it drifted into")


# ── CHECK 76 — Backtest engine parity (engine.py vs engine_fast.py) ────────────
#
# backend/backtest/PRODUCTION_GAP.md is the *expected* divergence between the two
# engines; this check asserts the actual divergence equals it. Accepted rows stay
# accepted; anything new fails. engine_fast.py:9 says "drop-in replacement" — the
# first run of this check (2026-09-16) showed it is not: the slow engine always
# hard-blocks entries on FOMC/CPI/NFP days (engine.py:330, unconditional), the
# fast engine never does; three further filters are slow-only behind flags.

# Layer 1 — run() parameters present in exactly one engine. Adding a parameter to
# one engine without the other is a new divergence and must be recorded here
# and in PRODUCTION_GAP.md before this list is extended.
CHECK76_ACCEPTED_SLOW_ONLY: set[str] = set()
# l2_risk_etf_floor / l2_risk_etf_penalty left this list 2026-10-18: engine_fast has row 11.
# macro_hard_block / l1_eligibility_macro_pre_event_penalty left this list 2026-10-17: engine_fast has rows 7/10.
CHECK76_ACCEPTED_FAST_ONLY = {"precomputed", "regime_layer",   # regime_layer: rows 2/5/20/21, off by default (2026-10-17)
                              "random_entries",                  # RND placebo for the profit read, off by default (2026-10-17)
                              "kelly_factor",                    # H-V1 VIX sizing experiment, off by default (2026-10-17)
                              "row2_neutral",                    # 3B: L2 on neutral weights under the layer, off by default (2026-10-19)
                              # Reverts of fixes since the 10-17 archive for the battery's flip attribution (7C);
                              # default True is the fixed engine, as engine.py (2026-10-19)
                              "vix_block_inclusive", "macro_blackout", "cooloff_per_exit",
                              # Reverts of PRODUCTION_GAP rows 36 and 37 (2026-12-07); engine.py has the fixes only
                              "session_calendar", "exposure_on_start", "fill_floor_low",
                              # Size cell: fixed fraction and per-day book multiplier, off by default (2026-10-19)
                              "size_fixed", "exposure_factor",
                              # T5 sizing without the score: fixed dollars and a random fraction, off by default (2026-10-20)
                              "size_usd", "size_draw",
                              # T8 ATRSYM: (TP, SL) multiples of atr_pct under atr_exits; default (2, 1) is
                              # engine.py's fixed rule, inert unless atr_exits is set (2026-10-21)
                              "atr_exit_mult",
                              # L3+M4 card: per-trade ATR lock and an ATR stop ceiling, off by default (2026-10-24)
                              "atr_lock_mult", "atr_sl_cap",
                              # Candidate ledger: rows per L3 SCORE candidate before penalties, off by default (2026-10-24)
                              "candidate_ledger",
                              # M5 (A) point-in-time universe, off by default (None = today's list); the battery's
                              # R156 (d) re-read runs engine_fast only (2026-11-29)
                              "universe",
                              # L0's M4 drawdown halt and its time reset, off by default (2026-12-20, PRODUCTION_GAP
                              # row 33 partial; engine.py not ported: the battery runs engine_fast only)
                              "l0_portfolio_halt_m4_drawdown", "m4_reset_sessions",
                              # S23: a held name bought once more, off by default (2026-12-23, PRODUCTION_GAP row 44;
                              # engine.py not ported: the runner uses engine_fast only)
                              "add_to_held", "add_limit"}

# Layer 2 — production components documented ABSENT from engine_fast.py
# (PRODUCTION_GAP.md rows). If a symbol appears, the row is stale, not wrong —
# update the inventory, then this list.
CHECK76_ABSENT_FROM_FAST = {
    "row 13 watchlist discount":  r"watchlist",
}

# Layer 3 — behavioural: both engines over one fixed window with the documented
# divergences neutralised must produce identical trade logs. Window is short
# enough to run on cached Parquet in ~40 s; the cache is host-only, so this
# layer is SKIPPED in CI. Fixed on purpose — a moving window is not a test.
CHECK76_WINDOW = ("2026-03-02", "2026-05-29")


def _check76_run_params(path):
    import ast
    tree = ast.parse(path.read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run")
    return {a.arg for a in fn.args.args + fn.args.kwonlyargs}


def _check76_trade_key(t):
    return (t["ticker"], t["entry_date"], t["exit_date"], t["exit_reason"],
            round(t["amount"], 2), round(t["pnl"], 2))


def check76():
    name = "backtest engine parity"
    slow_p = REPO / "backend/backtest/engine.py"
    fast_p = REPO / "backend/backtest/engine_fast.py"
    if not all([require_source(76, name, p) for p in (slow_p, fast_p)]):
        return

    # Layer 1
    slow, fast = _check76_run_params(slow_p), _check76_run_params(fast_p)
    new_slow = (slow - fast) - CHECK76_ACCEPTED_SLOW_ONLY
    new_fast = (fast - slow) - CHECK76_ACCEPTED_FAST_ONLY
    gone     = (CHECK76_ACCEPTED_SLOW_ONLY - (slow - fast)) | (CHECK76_ACCEPTED_FAST_ONLY - (fast - slow))
    if new_slow or new_fast:
        flag(76, name, "CRITICAL", "backend/backtest/engine.py:run",
             f"undocumented run() divergence — slow-only {sorted(new_slow)}, fast-only {sorted(new_fast)}; "
             f"record in PRODUCTION_GAP.md and CHECK76_ACCEPTED_* or make the engines agree")
    if gone:
        flag(76, name, "WARNING", "audit/checks_code.py:CHECK76_ACCEPTED_SLOW_ONLY",
             f"accepted divergence no longer present: {sorted(gone)} — inventory row stale")

    # Layer 2
    fast_src = fast_p.read_text()
    for row, pat in CHECK76_ABSENT_FROM_FAST.items():
        if re.search(pat, fast_src):
            flag(76, name, "WARNING", "backend/backtest/PRODUCTION_GAP.md",
                 f"{row}: documented absent from engine_fast.py but pattern /{pat}/ now matches — "
                 f"row is stale; update the inventory and CHECK76_ABSENT_FROM_FAST")

    # Layer 3 — host only
    import hashlib
    from datetime import date, timedelta
    try:
        from backend.ticker_config import get_sectors
        from backend.config import SPY_TICKER
    except Exception as e:
        flag(76, name, "WARNING", "backend/ticker_config.py", f"could not import universe: {e} — layer 3 did not evaluate")
        return
    sectors = get_sectors()
    tickers = [SPY_TICKER, "^VIX"] + [c["etf"] for c in sectors.values()] + [t for c in sectors.values() for t in c["tickers"]]
    start, end = date.fromisoformat(CHECK76_WINDOW[0]), date.fromisoformat(CHECK76_WINDOW[1])
    lookback = start - timedelta(days=130)   # both engines use the same 130-day buffer
    key = hashlib.md5((",".join(sorted(tickers)) + f"|{lookback}|{end}").encode()).hexdigest()[:12]
    cache = REPO / "data" / "backtest_cache" / f"{key}.parquet"
    if not require_data_file(76, name, cache,
                             hint="run either engine once over CHECK76_WINDOW on the host to build it"):
        return
    try:
        from backend.backtest import engine as slow_e, engine_fast as fast_e
        # One dataset for both engines. Each engine downloads and caches its own
        # Parquet; yfinance adjusted closes drift between fetches, and two
        # fetches produced a uniform 0.0002 score offset on the first run of
        # this layer. The slow engine's downloader is patched to return the
        # fast engine's frame so the comparison is code-only.
        pre = fast_e.precompute(*CHECK76_WINDOW)
        _orig_dl = slow_e._download_all
        slow_e._download_all = lambda *_a, **_k: pre["raw_data"]
        # Row 11 is compared at live's values (2026-10-18); off by default in both engines.
        from backend.live_config import get_live_config
        _lc = get_live_config()
        etf_kw = dict(l2_risk_etf_penalty=_lc["l2_risk_etf_penalty"], l2_risk_etf_floor=_lc["l2_risk_etf_floor"])
        # Row 7 is no longer neutralised (2026-10-17): both engines read
        # backend/macro_calendar.py, so the macro blackout is compared, not removed.
        try:
            rs = slow_e.run(*CHECK76_WINDOW, **etf_kw)
        finally:
            slow_e._download_all = _orig_dl
        rf = fast_e.run(*CHECK76_WINDOW, precomputed=pre, **etf_kw)
    except Exception as e:
        flag(76, name, "WARNING", "backend/backtest/engine.py", f"parity run failed: {e} — layer 3 did not evaluate")
        return
    ks = {_check76_trade_key(t) for t in rs["trade_log"]}
    kf = {_check76_trade_key(t) for t in rf["trade_log"]}
    if ks != kf:
        only_s, only_f = sorted(ks - kf), sorted(kf - ks)
        first = min(only_s + only_f, key=lambda k: k[1]) if (only_s or only_f) else None
        flag(76, name, "CRITICAL", "backend/backtest/engine_fast.py:9",
             f"engines diverge on {CHECK76_WINDOW[0]}→{CHECK76_WINDOW[1]} with documented divergences "
             f"neutralised: slow {len(ks)} trades, fast {len(kf)}, common {len(ks & kf)}; "
             f"first differing entry {first} — an undocumented model difference, not a PRODUCTION_GAP.md row")


_C79_MARKER = re.compile(
    r"(?i)\b(?:interim|provisional|temporar(?:y|ily)|unvalidated|stopgap)\b"
    r"|\bonce\s+\w+\s+has\b|\breplaces?\s+the\s+interim\b|\breplace\s+with\b"
    r"|\brevisit\s+(?:after|in|once|when)\b|\buntil\s+\w+\s+accumulates\b"
)
# Gate forms found by reading the comment corpus (2026-09-16 rejects pass): "once <table> has
# N[-M] weeks", "after N-M weeks of data", "revisit after 3-6 months of live data". Age comes
# from the named table's MIN(date) when there is one, else from a YYYY-MM-DD in the same block.
_C79_GATE   = re.compile(
    r"(?i)(?:once\s+(?P<table>\w+)\s+has|after|in)\s+(?:[≥>]=?\s*|~\s*)?(?P<lo>\d+)(?:\s*[-–]\s*(?P<hi>\d+))?\s*(?P<unit>weeks?|months?)\b"
)
_C79_DATE   = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
_C79_TABLE  = re.compile(r"\b(\w+_history)\b")
_C79_SCAN   = ("backend", "audit", "scripts")
_C79_SKIP   = ("audit/checks_code.py",)
_C79_TRIPLE = ('"' * 3, "'" * 3)


def _c79_comment_lines(path):
    """(lineno, text) for every comment or docstring line in a .py file —
    markers live in comments and docstrings, never in identifiers."""
    import tokenize
    out = []
    try:
        with open(path, "rb") as fh:
            for tok in tokenize.tokenize(fh.readline):
                if tok.type == tokenize.COMMENT:
                    out.append((tok.start[0], tok.string))
                elif tok.type == tokenize.STRING and any(t in tok.string for t in _C79_TRIPLE):
                    for i, line in enumerate(tok.string.splitlines()):
                        out.append((tok.start[0] + i, line))
    except (tokenize.TokenError, SyntaxError, OSError):
        pass
    return out


def _c79_blocks(lines):
    """Group (lineno, text) pairs into contiguous comment/docstring blocks so a
    gate stated one line after its marker ("Interim: replace with X" / "once
    <table> has 4-8 weeks") is read as one statement."""
    blocks, cur = [], []
    for ln, text in lines:
        if cur and ln > cur[-1][0] + 1:
            blocks.append(cur); cur = []
        cur.append((ln, text))
    if cur:
        blocks.append(cur)
    return blocks


def _c79_weeks_of(table):
    """Weeks of data in a history table, or None if the DB/table is absent."""
    import sqlite3
    from datetime import date
    db = REPO / "data/apex.db"
    if not db.exists():
        return None
    try:
        conn = sqlite3.connect(db)
        row = conn.execute(f"SELECT MIN(date) FROM {table}").fetchone()
        conn.close()
    except Exception:
        return None
    if not row or not row[0]:
        return 0.0
    return (date.today() - date.fromisoformat(row[0][:10])).days / 7


def _c79_uncalled_accessors(table):
    """get_* functions anywhere in the repo whose body reads the gate table and
    that are called nowhere — the tell that the replacement was never written
    (get_pcr_history in backend/db.py reads lock4_pcr_history; no caller,
    2026-09-16)."""
    sources = {}
    for sub in _C79_SCAN:
        for f in (REPO / sub).rglob("*.py"):
            if "tests" in f.parts or "__pycache__" in f.parts:
                continue
            sources[f] = f.read_text(encoding="utf-8", errors="replace")
    readers = set()
    for txt in sources.values():
        for m in re.finditer(r"^\s*def (get_\w+)\(.*?(?=^\s*def |\Z)", txt, re.M | re.S):
            if table in m.group(0):
                readers.add(m.group(1))
    uncalled = []
    for n in sorted(readers):
        called = sum(len(re.findall(rf"(?<!def )\b{n}\(", txt)) for txt in sources.values())
        if not called:
            uncalled.append(n)
    return uncalled


def check79():
    """
    Deferred-replacement markers past their gate.

    A code comment that says "interim: replace with X once <table> has N weeks"
    is a commitment with no surfacing mechanism — nothing reads comments on a
    schedule. Found 2026-09-16 by one grep: PCR_THRESHOLD=0.85 (l5_positioning.py,
    gate 4–8 weeks, 17 weeks old, replacement never written — get_pcr_history has
    no caller), regime-bucket _WEIGHTS (aggregator.py) and bull/bear thresholds
    (regime_bayes.py), both gated on ≥4 weeks of sector_posterior_history at 16
    weeks with no calibration code. Three markers, one shared gate, all past it.
    All three resolved by 2026-09-17 (P25 built ee74453; regime gate retired and
    hysteresis built 9a0a6af) — the founding instances, no longer live markers.

    Scans comments and docstrings under backend/, audit/, scripts/ for marker
    vocabulary. Where the gate is machine-readable ("once <table> has N[-M]
    weeks") the table's age is read from apex.db and the marker is flagged when
    past the upper bound: WARNING, CRITICAL beyond 2x the bound. A get_* accessor
    named beside the marker that is defined but never called is reported as the
    unbuilt-replacement tell. Markers with no machine-readable gate are listed
    in the finding text when any finding fires, and are otherwise not surfaced.
    Vocabulary was grown from the corpus, not the author: on 2026-09-16 the
    6,662 comment/docstring lines the first regex rejected were probed for
    deferral vocabulary (67 hits read); three genuine markers had been missed
    ("revisit after 3-6 months", "unvalidated ... until N accumulates",
    "Recalibrate if market regime changes") and the first two forms were added
    with month units and a dated-block age source. The third (a condition, not
    a gate) stays ungated by design. Gate ages need apex.db; without it the
    check is SKIPPED, not a pass.
    """
    name = "Deferred-replacement markers past their gate"
    if not require_data_file(79, name, REPO / "data/apex.db"):
        return
    past, ungated = [], []
    for sub in _C79_SCAN:
        for f in sorted((REPO / sub).rglob("*.py")):
            rel = f.relative_to(REPO).as_posix()
            if rel in _C79_SKIP or "tests" in f.parts or "__pycache__" in f.parts:
                continue
            for block in _c79_blocks(_c79_comment_lines(f)):
                hits = [ln for ln, text in block if _C79_MARKER.search(text)]
                if not hits:
                    continue
                lineno = hits[0]
                block_text = " ".join(text for _, text in block)
                g = _C79_GATE.search(block_text)
                table = (g.group("table") if g and g.group("table") else None) or \
                        (_C79_TABLE.search(block_text).group(1) if _C79_TABLE.search(block_text) else None)
                if not g:
                    ungated.append(f"{rel}:{lineno}")
                    continue
                hi = int(g.group("hi") or g.group("lo"))
                if g.group("unit").lower().startswith("month"):
                    hi = round(hi * 52 / 12)
                age = _c79_weeks_of(table) if table else None
                if age is None:
                    d = _C79_DATE.search(block_text)
                    if d:
                        from datetime import date as _date
                        age = (_date.today() - _date.fromisoformat(d.group(1))).days / 7
                        table = f"dated {d.group(1)}"
                if age is None:
                    ungated.append(f"{rel}:{lineno} (gate stated, no table or date to age it from)")
                    continue
                if age > hi:
                    past.append((rel, lineno, table, hi, age, _c79_uncalled_accessors(table) if not table.startswith('dated ') else []))
    if not past:
        return  # clean: no deferred-replacement marker past its gate
    # Event vs level (2026-09-16): a marker that crossed its gate within the last
    # week is the event — CRITICAL once, while it is news. A marker 17 weeks past
    # a 4–8 week gate is a standing decision item (INDEX.md commitment) and reads
    # WARNING; CRITICAL beyond 2x the bound made every scheduled run repeat it.
    sev = "CRITICAL" if any(hi < age <= hi + 1 for _, _, _, hi, age, _ in past) else "WARNING"
    items = []
    for rel, lineno, table, hi, age, uncalled in past:
        tell = f"; {', '.join(uncalled)} defined but never called" if uncalled else ""
        items.append(f"{rel}:{lineno} gated on {table} >={hi}w, now {age:.0f}w{tell}")
    extra = (f" {len(ungated)} further marker(s) carry no machine-readable gate: "
             f"{', '.join(ungated[:6])}{' ...' if len(ungated) > 6 else ''}.") if ungated else ""
    flag(79, name, sev, "backend/,audit/,scripts/ (comments and docstrings)",
         f"{len(past)} deferred replacement(s) past their stated gate — {'; '.join(items)}. "
         f"A marker past its gate is a decision item, not a build order: the design "
         f"intent may predate what the series now shows (PCR 25% design vs 58.4% realised, "
         f"2026-09-16). Decide, re-date the gate, or remove the marker.{extra}")


def check98(valid=None, floor=None, current_roster=None) -> None:
    """NOISE_FLOOR is valid for the optimizer as it stands (2026-11-09, Niclas: "alla resultat måste in i
    pyramiden direkt"). The 11-08 re-measure reached the session audit but no register row, so Q-VER could
    not show it. This row carries it: clean while noise_floor_valid() holds (objective, weights, floors,
    window length, signal-code hash), WARNING once it does not, since every week-over-week optimizer move
    is then read against a floor measured on something else. The roster is recorded beside the floor but
    is not in its key (R016, policy open {OT-apex-041}): a roster change reports INFO, never invalidates."""
    name = "NOISE_FLOOR valid"
    if valid is None or floor is None:
        from backend.backtest.optimizer import NOISE_FLOOR, noise_floor_valid
        valid, floor = noise_floor_valid(), NOISE_FLOOR
    if not valid:
        flag(98, name, "WARNING", "backend/backtest/optimizer.py:NOISE_FLOOR",
             f"stale: measured {floor.get('measured')} on objective {floor.get('objective_hash')}, the optimizer "
             f"has changed since; optimizer moves cannot be read against threshold {floor.get('threshold')} until "
             f"scripts/noise_floor_runs.py re-measures it")
        return
    rec = floor.get("roster") or {}
    if current_roster is None:
        # The check reads data/tickers.json itself (R176 a, built 2026-12-07): through get_sectors() it would see the
        # last good copy and stay quiet while the roster file is unreadable and every cycle runs on the copy.
        import hashlib

        from backend import ticker_config as tc
        try:
            roster = tc._read(REPO / "data" / tc._CONFIG_PATH.name)
        except tc.RosterUnavailable as e:
            copy = REPO / "data" / tc._LAST_GOOD_PATH.name
            flag(98, name, "WARNING", f"data/{tc._CONFIG_PATH.name}",
                 f"roster file unreadable ({e}); cycles run on the last good copy "
                 f"({copy.name}, {tc._age(copy) if copy.exists() else 'missing: cycles raise'}) until it is restored")
            return
        tickers = sorted({t for cfg in roster.values() for t in cfg["tickers"]})
        current_roster = {"n_tickers": len(tickers),
                          "hash": hashlib.sha256(",".join(tickers).encode()).hexdigest()[:8]}
    if rec and current_roster.get("hash") != rec.get("hash"):
        flag(98, name, "INFO", "backend/backtest/optimizer.py:NOISE_FLOOR",
             f"roster {current_roster.get('n_tickers')} / {current_roster.get('hash')} differs from the measured "
             f"{rec.get('n_tickers')} / {rec.get('hash')}; not in the validity key (R016), policy open "
             f"{{OT-apex-041}}")


# ── CHECK 103 — Register forward dates read against the INDEX ────────────────

def check103(lines=None, today=None, vault=None, lib=None) -> None:
    """
    CHECK 103 — a register's forward date has the INDEX tag it quotes (2026-11-29; vault INDEX "APEX register dates
    must point to an INDEX line that exists", R154 (b); rule and founding cases in audit/register_dates.py).

    The pre-commit guard reads only the lines a commit adds; this reads the three registers whole every night, so a
    date that goes stale on the INDEX side after its line was written (QUESTIONS.md M14, 11-27: the trial store
    parked by R137 a four days after "build APEX Saturday 2026-12-05" was written) is seen the next evening.
      WARNING  per forward date that its line's quoted INDEX entries do not carry in an open tag (reaches the Friday
               bundle; fixed by giving the line its pointer, or by correcting or striking the date).
      INFO     forward dates read and lines checked.
      SKIPPED  no vault at $APEX_VAULT or the default path (CI), by name.
    `lines`, `today`, `vault`, `lib`: for tests; None reads the registers, today, the vault and its entries module.
    """
    from datetime import date

    from audit import register_dates as rd
    name = "Register forward dates point to INDEX"
    vault = vault or rd.vault_root()
    if not require_data_file(103, name, rd.index_path(vault), hint="the vault ($APEX_VAULT); absent in CI"):
        return
    today = today or date.today()
    try:
        lines = rd.register_lines(REPO) if lines is None else lines
        found, _ = rd.problems(lines, today, vault, lib)
    except Exception as e:  # noqa: BLE001 — a broken vault reader is a WARNING (did not evaluate), never clean
        flag(103, name, "WARNING", rd.INDEX_REL, f"could not read the registers or the vault INDEX: {type(e).__name__}: {e}")
        return
    for rel, n, msg in found:
        flag(103, name, "WARNING", f"{rel}:{n}", msg)
    dated = sum(1 for _, _, ln in lines if rd.forward_dates(ln, today))
    flag(103, name, "INFO", "audit/QUESTIONS.md",
         f"{dated} register line(s) with a forward date in {len(lines)} lines; {len(found)} date(s) without their INDEX tag")


# ── R010 ports (2026-11-29; 11-28 order item 9; R010, R158 b, R159 b) ─────────────────────────────────────────────
# Checks 1, 2, 8 and 18-20 had no runner since the CI audit was disabled (2026-06-27; LLM checks in audit/llm_checks.py,
# instruction-only rows). Niclas 2026-11-02: "mekaniska checkar är alltid värdefulla där det är möjligt". Scope: vault
# raw/notes/2026-11/2026-11-02-apex-saturday-scopes-11-07.md; code probe raw/notes/2026-11/2026-11-29-apex-r010-check-
# ports-probe-check-1-closed-by-finalize-and-50-silent-excepts.md.

import ast as _ast

GATE_INSERTS = ("insert_demo_gate_result", "insert_live_gate_result")


def writes_without_finalize(src: str) -> list[tuple[int, str]]:
    """(line, function) of each gate-row insert whose enclosing function calls no `_finalize(...)` before it."""
    out = []
    for fn in [n for n in _ast.walk(_ast.parse(src)) if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef))]:
        calls = [n for n in _ast.walk(fn) if isinstance(n, _ast.Call)]
        fin = [c.lineno for c in calls if isinstance(c.func, _ast.Name) and c.func.id == "_finalize"]
        for c in calls:
            f = c.func
            name = f.id if isinstance(f, _ast.Name) else f.attr if isinstance(f, _ast.Attribute) else ""
            if name in GATE_INSERTS and not any(x < c.lineno for x in fin):
                out.append((c.lineno, fn.name))
    return out


def check1(sources: dict | None = None) -> None:
    """
    CHECK 1 — result-dict sync hazard, mechanical (R158 b, 2026-11-29). The founding defect (2026-03-25): gate_decision
    stored from an early snapshot of the result. Since lock labels phase 2 the stored codes are derived from rule_states
    when the row is written (gate_runner._finalize), and both runners write through a function whose first statement is
    _finalize (_write_demo, _write_live). The hazard's live form is a gate-row write that skips it.
      WARNING  per insert_demo_gate_result / insert_live_gate_result call in backend/gate/ with no _finalize before it in
               its function.
      INFO     the inserts read.
    `sources`: {rel: text} for tests; None reads backend/gate/*.py.
    """
    name = "Result-dict sync hazard"
    sources = sources if sources is not None else {
        p.relative_to(REPO).as_posix(): p.read_text(encoding="utf-8") for p in sorted((REPO / "backend/gate").glob("*.py"))}
    n = 0
    for rel, src in sources.items():
        n += sum(src.count(f"{i}(") for i in GATE_INSERTS)
        for line, fn in writes_without_finalize(src):
            flag(1, name, "WARNING", f"{rel}:{line}",
                 f"{fn}() writes a gate row without _finalize: its gate_decision and stop_code are not derived from "
                 f"rule_states (the 2026-03-25 class)")
    flag(1, name, "INFO", "backend/gate/", f"{n} gate-row insert call(s) read in {len(sources)} file(s)")


_PATCHED_INSERT = re.compile(r"""patch(?:\.object)?\([^)]*['"][\w.]*insert_\w+['"]|setattr\([^)]*['"]insert_\w+['"]""")
_EXC_SIDE_EFFECT = re.compile(r"side_effect\s*=\s*\w*(?:Error|Exception)\b")
_READS_MOCK = re.compile(r"\.(?:call_args(?:_list)?|assert_called\w*|assert_not_called|assert_any_call|call_count|mock_calls)\b")


def unasserted_persistence_tests(src: str) -> list[str]:
    """Test functions that set an exception side_effect and patch an insert_* but read no mock's calls."""
    out = []
    for fn in [n for n in _ast.walk(_ast.parse(src)) if isinstance(n, _ast.FunctionDef) and n.name.startswith("test")]:
        s = _ast.unparse(fn)
        if _EXC_SIDE_EFFECT.search(s) and _PATCHED_INSERT.search(s) and not _READS_MOCK.search(s):
            out.append(fn.name)
    return out


def check2(sources: dict | None = None) -> None:
    """
    CHECK 2 — exception-catch coverage in tests, mechanical (R010 port, 2026-11-29). The founding defect (2026-03-25):
    mock tests asserted the return value but not the DB write's arguments, and the bug hid in the persistence path.
      WARNING  per test that sets an exception side_effect and patches an insert_* but reads no mock's calls
               (call_args, assert_called*, assert_not_called, call_count, mock_calls).
      INFO     the test files read.
    `sources`: {rel: text} for tests; None reads tests/test_*.py.
    """
    name = "Exception-catch coverage in tests"
    sources = sources if sources is not None else {
        p.relative_to(REPO).as_posix(): p.read_text(encoding="utf-8") for p in sorted((REPO / "tests").glob("test_*.py"))}
    hits = 0
    for rel, src in sources.items():
        for t in unasserted_persistence_tests(src):
            hits += 1
            flag(2, name, "WARNING", f"{rel}::{t}",
                 "an exception path with a patched insert_* and no read of the mock: the persistence path is unasserted")
    flag(2, name, "INFO", "tests/", f"{len(sources)} test file(s) read, {hits} unasserted persistence test(s)")


_LOGS = ("logger.", "logging.", "log(", "raise", "flag(", "print(", "warnings.warn")
CHECK8_BASELINE = REPO / "audit" / "check8_baseline.txt"


def _broad(h) -> bool:
    return h.type is None or (isinstance(h.type, _ast.Name) and h.type.id in ("Exception", "BaseException"))


def _silent(h) -> bool:
    """No log, raise or flag in the body, and the caught exception is not used there. A handler that reads its bound
    exception records the cause where it continues (L5's error field on the gate row, protection_health's WARNING item),
    so it is not silent (2026-12-16, the money-path read of R159 b); one that binds it and drops it still is."""
    body = _ast.Module(body=h.body, type_ignores=[])
    if h.name and any(isinstance(n, _ast.Name) and n.id == h.name for n in _ast.walk(body)):
        return False
    return not any(k in _ast.unparse(body) for k in _LOGS)


def silent_broad_excepts(src: str, rel: str) -> list[str]:
    """Keys `rel::qualname#n` of each bare or `except Exception/BaseException` handler whose body neither logs nor
    raises; n counts such handlers within the innermost function, in line order (module level: `<module>`)."""
    tree = _ast.parse(src)
    owner: dict = {}

    def walk(node, q):
        for ch in _ast.iter_child_nodes(node):
            if isinstance(ch, (_ast.ClassDef, _ast.FunctionDef, _ast.AsyncFunctionDef)):
                walk(ch, q + [ch.name])
            else:
                if isinstance(ch, _ast.ExceptHandler):
                    owner[ch] = ".".join(q) or "<module>"
                walk(ch, q)

    walk(tree, [])
    out, seen = [], {}
    for h in sorted(owner, key=lambda x: x.lineno):
        if _broad(h) and _silent(h):
            q = owner[h]
            seen[q] = seen.get(q, 0) + 1
            out.append(f"{rel}::{q}#{seen[q]}")
    return out


def check8(sources: dict | None = None, baseline: set | None = None) -> None:
    """
    CHECK 8 — general code health, part (a) mechanical (R159 b, 2026-11-29). The founding defect: a bare except that
    swallowed errors silently. Part (b), TODO/FIXME/HACK, is read by the bundle's TODO section (audit/bundle.py
    todo_items); part (c), inconsistent return types, has no mechanical form (both retired in CHECKS.md).
    Baseline form (the function ratchet's): the 50 silent broad excepts in backend/ minus backtest/ on 2026-11-29 (43 on
    the money tier) are listed in audit/check8_baseline.txt; the live money-path sites are read first as their own item.
      WARNING  a silent broad except not in the baseline (a new one: log it, narrow it, or raise);
      WARNING  a baseline line no longer found (the baseline only shrinks: drop the line in the change that fixed it);
      INFO     the count against the baseline.
    `sources`, `baseline`: for tests; None reads backend/ (backtest/ excluded) and the baseline file.
    """
    name = "General code health"
    if sources is None:
        sources = {p.relative_to(REPO).as_posix(): p.read_text(encoding="utf-8")
                   for p in sorted((REPO / "backend").rglob("*.py")) if "backtest" not in p.parts}
    if baseline is None:
        if not require_data_file(8, name, CHECK8_BASELINE, hint="audit/check8_baseline.txt"):
            return
        baseline = {ln.strip() for ln in CHECK8_BASELINE.read_text().splitlines() if ln.strip() and not ln.startswith("#")}
    found = {k for rel, src in sources.items() for k in silent_broad_excepts(src, rel)}
    for k in sorted(found - baseline):
        flag(8, name, "WARNING", k.split("::")[0], f"{k}: a broad except that neither logs nor raises (not in the baseline)")
    for k in sorted(baseline - found):
        flag(8, name, "WARNING", "audit/check8_baseline.txt", f"{k} no longer found: drop the line (the baseline only shrinks)")
    flag(8, name, "INFO", "backend/", f"{len(found)} silent broad except(s), baseline {len(baseline)}")


def bare_gate_imports(src: str) -> list[int]:
    out = []
    for n in _ast.walk(_ast.parse(src)):
        bare_from = (isinstance(n, _ast.ImportFrom) and n.level == 0 and n.module
                     and (n.module == "gate" or n.module.startswith("gate.")))
        bare_import = isinstance(n, _ast.Import) and any(a.name == "gate" or a.name.startswith("gate.") for a in n.names)
        if bare_from or bare_import:
            out.append(n.lineno)
    return out


def check20(sources: dict | None = None) -> None:
    """
    CHECK 20 — import path integrity, as AST (R010, 2026-11-29). Founding defect (2026-04-13): the chain restructuring
    introduced bare `from gate.*` imports; no top-level gate package exists, so the whole chain failed at import.
      WARNING  per bare `gate` / `gate.*` import in backend/;   INFO  the files read.
    `sources`: {rel: text} for tests; None reads backend/**/*.py.
    """
    name = "Import path integrity"
    sources = sources if sources is not None else {
        p.relative_to(REPO).as_posix(): p.read_text(encoding="utf-8") for p in sorted((REPO / "backend").rglob("*.py"))}
    for rel, src in sources.items():
        for line in bare_gate_imports(src):
            flag(20, name, "WARNING", f"{rel}:{line}", "a bare `gate` import: no top-level gate package exists (backend.gate)")
    flag(20, name, "INFO", "backend/", f"{len(sources)} file(s) read")


DISABLED_WORKFLOWS = {".github/workflows/nightly-audit.yml": "disabled 2026-06-27: the audit moved to the host"}


def audit_orphans(repo: Path | None = None) -> list[str]:
    """audit/*.py modules nothing references: backend/, scripts/, audit/ (other modules), tests/, and the workflows that
    are not disabled (GitHub's state is not readable offline, so the disabled ones are named in DISABLED_WORKFLOWS).
    In tests/ only a module reference counts (audit.x, from audit import x): a test that exercises a module imports it,
    and a path string there is a name in an assertion, not a reader.
    The same holds in audit/bundle_scopes.py, whose scopes are prose about the items they scope."""
    repo = repo or REPO
    mods = sorted(p for p in (repo / "audit").glob("*.py") if p.stem != "__init__")
    files = [p for d in ("backend", "scripts", "audit", "tests") for p in (repo / d).rglob("*.py")]
    files += [p for p in (repo / ".github" / "workflows").glob("*.yml")
              if p.relative_to(repo).as_posix() not in DISABLED_WORKFLOWS]
    texts = {p: p.read_text(encoding="utf-8", errors="replace") for p in files}
    tests = repo / "tests"
    # The bundle's scopes are prose: a path named there is the item being scoped, not a reader (2026-12-09: CHECK 18's
    # own scope named the fixer module by path and silenced the finding it was written for). Only a module reference
    # counts.
    prose = repo / "audit" / "bundle_scopes.py"
    out = []
    for m in mods:
        path_or_module = re.compile(rf"\baudit[./]{m.stem}\b|from audit import [^\n]*\b{m.stem}\b")
        module_only = re.compile(rf"\baudit\.{m.stem}\b|from audit import [^\n]*\b{m.stem}\b")
        if not any((module_only if tests in p.parents or p == prose else path_or_module).search(t)
                   for p, t in texts.items() if p != m):
            out.append(m.relative_to(repo).as_posix())
    return out


def check18(repo: Path | None = None) -> None:
    """
    CHECK 18 — audit pipeline completeness, the reader-writer gate (R010, 2026-11-29). Founding defect (2026-04-07):
    verify_llm_findings.py existed for weeks without being called. An audit module that nothing runs or reads is a
    writer without a reader (vault R146 c).
      WARNING  per audit/*.py no host chain, bundle, test or live workflow references. Positive control: the fixture
               tree tests/fixtures/check18_repo (R184 a, 2026-12-09: the fixer module it fired on was retired).
      INFO     the modules read.
    """
    name = "Audit pipeline completeness"
    orphans = audit_orphans(repo)
    for rel in orphans:
        flag(18, name, "WARNING", rel, "no host chain, bundle, test or live workflow references it: run it, read it, or retire it")
    n = len([p for p in ((repo or REPO) / "audit").glob("*.py") if p.stem != "__init__"])
    flag(18, name, "INFO", "audit/", f"{n} audit module(s) read, {len(orphans)} without a reader")

# ── CHECK 104 — a CRITICAL undisposed at Monday's open ───────────────────────

def check104(led=None, today=None) -> None:
    """
    CHECK 104 — a CRITICAL ledger item with no action after the bundle it reached (2026-11-29; R119's sub-check, the
    ledger remainder; vault raw/notes/2026-11/2026-11-29-apex-critical-ledger-remainder-scope-runtime-alert-classes-
    and-ref-checks.md). Niclas 2026-11-20: "criticals stannar i listan tills lördagens bundle agerar på dom".
      CRITICAL  per item first seen on or before the last Friday and not disposed (event-keyed by the item, so the
                routing mails it once); CHECK 104's own CRITICALs are not ledger items (critical_ledger.SELF_CHECK).
      INFO      open items and how many are past their bundle.
    `led`, `today`: for tests; None reads audit/state/critical_ledger.json and New York's date.
    """
    from datetime import datetime

    from audit import critical_ledger as cl
    name = "CRITICAL undisposed at Monday's open"
    if led is None:
        if not require_data_file(104, name, cl.LEDGER, hint="audit/state/critical_ledger.json (written by the nightly run)"):
            return
        led = cl.load()
    today = today or datetime.now(cl.NY).date().isoformat()
    late = cl.undisposed_at_open(led, today)
    for it in late:
        flag(104, name, "CRITICAL", it["key"],
             f"open since {it['first_seen']} with no action after the bundle it reached: dispose it with a reference "
             f"(python -m audit.critical_ledger dispose KEY --action fixed|scoped|dated --ref ...)")
    # The ledger's age (2026-12-07, 6b; prep raw/notes/2026-12/2026-12-03-apex-6b-broad-catch-places-prep.md item 3):
    # a failed write printed to stderr only, and the bundle's act section reads the ledger as current.
    night = cl.session_before(today)
    if (led.get("updated") or "") < night:
        flag(104, name, "WARNING", "audit/state/critical_ledger.json",
             f"the ledger was last written {led.get('updated') or 'never (no updated stamp)'}, not on {night}: a "
             f"CRITICAL that cleared or opened that night can be missing from the bundle; read the nightly run's "
             f"stderr (write_critical_ledger)")
    flag(104, name, "INFO", "audit/state/critical_ledger.json",
         f"{len(cl.open_items(led))} open item(s), {len(late)} past the bundle they reached")



# ── CHECK 108 — Handled exceptions against their register ───────────────────

EXCEPTION_REGISTER = REPO / "audit" / "exception_register.json"


def check108(rows: list[dict] | None = None, register: Path | None = None, today: str | None = None) -> None:
    """
    CHECK 108 — Handled exceptions in the serving process against their register (built 2026-12-18, INDEX "APEX
    handled-exception census"; design riktning 2026-12-07).

    backend/exception_census.py counts every exception handled inside backend/ per site and New York day into
    exception_census. A catch that turns a correct raise into a default hides a defect from everything downstream.
      CRITICAL  a site registered as a fault fired in the last 7 days (an event: the defect ran).
      WARNING   a site with no register row fired (register it with its treatment, read at the code); no census
                row at all in 7 days (the census is not running: every serving start fires the migration probe);
                the register or the table is unreadable (did not evaluate).
      INFO      registered sites whose function is gone from their file; the week's expected firings, summed.
    Arguments for tests.
    """
    import ast
    import json
    from datetime import date, timedelta
    name = "Handled exceptions against their register"
    register = register or EXCEPTION_REGISTER
    try:
        sites = json.loads(register.read_text())["sites"]
    except (OSError, ValueError, KeyError) as e:
        flag(108, name, "WARNING", "audit/exception_register.json",
             f"did not evaluate: the register is unreadable ({type(e).__name__}: {e})")
        return
    today = today or _ny_today()
    since = (date.fromisoformat(today) - timedelta(days=6)).isoformat()
    if rows is None:
        from backend import db as _db
        if not require_data_file(108, name, Path(_db.DB_PATH), "the census lives in apex.db"):
            return
        try:
            from backend.db import exception_census_rows
            rows = exception_census_rows(since)
        except Exception as e:
            flag(108, name, "WARNING", "exception_census",
                 f"did not evaluate: the census table is unreadable ({type(e).__name__}: {e})")
            return
    rows = [r for r in rows if r["day"] >= since]
    if not rows:
        flag(108, name, "WARNING", "exception_census",
             f"no handled exception counted since {since}: the census is not running in the serving process "
             f"(every serving start fires the migration probe), so a swallowed raise would go unseen")
    fired: dict[str, int] = {}
    for r in rows:
        key = f"{r['site']}:{r['qualname']}:{r['exc_type']}"
        fired[key] = fired.get(key, 0) + int(r["n"])
    expected_total = 0
    for key, n in sorted(fired.items(), key=lambda kv: -kv[1]):
        entry = sites.get(key)
        where = key.split(":", 1)[0]
        if entry is None:
            flag(108, name, "WARNING", where,
                 f"{key} fired {n} time(s) since {since} with no register row: read the catch and register its "
                 f"treatment (expected, with why, or fault)")
        elif entry.get("treatment") == "fault":
            flag(108, name, "CRITICAL", where,
                 f"{key} is registered as a fault and fired {n} time(s) since {since}: {entry.get('why', '')}")
        else:
            expected_total += n
    for key in sites:
        site, qual, _typ = key.rsplit(":", 2) if key.count(":") >= 2 else (key, "", "")
        path = REPO / site
        try:
            tree = ast.parse(path.read_text())
        except (OSError, SyntaxError):
            flag(108, name, "INFO", site, f"registered {key}: its file is gone or unreadable")
            continue
        names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if qual.split(".")[-1] not in names:
            flag(108, name, "INFO", site, f"registered {key}: function {qual} is gone from {site}")
    if expected_total:
        flag(108, name, "INFO", "exception_census",
             f"{expected_total} expected handled exception(s) since {since} across "
             f"{sum(1 for k in fired if sites.get(k, {}).get('treatment') == 'expected')} registered site(s)")


# ── CHECK 109 — Money-path rule census against stated reasons ────────────────

RULE_REASONS = REPO / "audit" / "rule_census_reasons.json"


def check109(db_path: Path | None = None, reasons: Path | None = None) -> None:
    """
    CHECK 109 — Money-path rules and exits that never fired, against their stated reasons (built 2026-12-18, INDEX
    "APEX money-path rule census"; Niclas 2026-10-18: "ja ruling").

    audit/rule_census.py counts, per book, every registered gate rule's fail verdicts (since its `since`) and every
    exit's closed trades. Four sessions found a rule dead or firing through an undesigned path by a one-off question.
      WARNING  a rule or required exit that never fired with no row in audit/rule_census_reasons.json; the register or
               the database unreadable (did not evaluate).
      INFO     a reason row for a rule that now fires (remove it); a rule placed after the book's latest row, which no
               session has tried yet; per book, the go-live line: rules and exits measured firing against the total,
               the rest standing on a stated reason.
    Arguments for tests.
    """
    import json
    import sqlite3
    from audit import rule_census as rcen
    name = "Money-path rule census against stated reasons"
    reasons = reasons or RULE_REASONS
    try:
        stated = json.loads(reasons.read_text())["reasons"]
    except (OSError, ValueError, KeyError) as e:
        flag(109, name, "WARNING", "audit/rule_census_reasons.json",
             f"did not evaluate: the reasons register is unreadable ({type(e).__name__}: {e})")
        return
    if db_path is None:
        db_path = REPO / "data/apex.db"
        if not require_data_file(109, name, db_path):
            return
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            books = {b: rcen.census(conn, b) for b in rcen.GATE_TABLE}
        finally:
            conn.close()
    except sqlite3.Error as e:
        flag(109, name, "WARNING", "data/apex.db", f"did not evaluate: {type(e).__name__}: {e}")
        return
    for book, c in books.items():
        required = dict(c["rules"])
        required.update({k: v for k, v in c["exits"].items() if k[5:] in rcen.EXITS})
        fired = [k for k, v in required.items() if v["fails"] > 0]
        for key, v in required.items():
            row = stated.get(f"{book}:{key}")
            if v.get("waits"):
                flag(109, name, "INFO", rcen.GATE_TABLE[book],
                     f"{book} {key} was placed {v['since']}, after the book's latest row: judged after its first session")
            elif v["fails"] == 0 and row is None:
                flag(109, name, "WARNING", rcen.GATE_TABLE[book] if not key.startswith("EXIT_") else rcen.TRADE_TABLE[book],
                     f"{book} {key} has never fired{' since ' + v['since'] if v.get('since') else ''} and no reason is "
                     f"stated: read why at the code and the data, and state it in audit/rule_census_reasons.json, or fix "
                     f"the rule")
            elif v["fails"] > 0 and row is not None:
                flag(109, name, "INFO", "audit/rule_census_reasons.json",
                     f"{book} {key} now fires ({v['fails']}, last {v['last']}): remove its reason row")
        flag(109, name, "INFO", rcen.GATE_TABLE[book],
             f"go-live line, {book}: {len(fired)} of {len(required)} rules and exits measured firing; "
             f"{len(required) - len(fired)} stand on a stated reason or a WARNING above")


def _ny_today() -> str:
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    return datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date().isoformat()

def check106(census_dir: Path | None = None, treatments: Path | None = None, gap_file: Path | None = None) -> None:
    """
    CHECK 106 — Backtest coverage gaps against their stated treatment (built 2026-12-07; ruled 2026-12-04, strong
    form, vault raw/notes/2026-12/2026-12-04-apex-a-known-gap-traced-to-one-consumer-the-other-wrote-a-penalty.md).

    Row 35's founding case: XLC and XLRE had no history in OOS 2015-2018; the gap was named in three
    pre-registrations as neutral for the regime layer, and the ETF multiplier wrote it as the 0.85 penalty on 890
    days. `engine_fast.precompute` writes each window's census (backend/backtest/coverage.py: gap days per input,
    and the distinct values each consumer holds on them) to data/backtest_coverage/<start>_<end>.json.
      WARNING  per battery window: no census file; a census older than the engine (digest differs); a gap with no
               stated treatment in backend/backtest/coverage_treatments.json; a consumer the treatment leaves out;
               a measured value that differs from the stated one; a treatment citing a PRODUCTION_GAP row that does
               not exist. A row that only names a gap does not silence it.
      INFO     per window, inputs with gap days and that every consumer matches its statement.
    Arguments for tests.
    """
    import json
    from backend.backtest import coverage as cv
    from backend.backtest.battery_2026_10 import WINDOWS
    from backend.backtest.gap_bounds import gap_rows
    name = "Backtest coverage gaps against their stated treatment"
    census_dir = census_dir or cv.CENSUS_DIR
    treatments = treatments or cv.TREATMENTS
    try:
        stated = json.loads(treatments.read_text())["treatments"]
    except (OSError, ValueError, KeyError) as e:
        flag(106, name, "WARNING", str(treatments.relative_to(REPO)) if treatments.is_relative_to(REPO) else str(treatments),
             f"did not evaluate: the treatment register is unreadable ({type(e).__name__}: {e})")
        return
    rows = {r["row"] for r in gap_rows(gap_file)}
    for t in stated:
        if str(t.get("row")) not in rows:
            flag(106, name, "WARNING", "backend/backtest/coverage_treatments.json",
                 f"treatment for {t.get('input') or t.get('kind')} cites PRODUCTION_GAP row {t.get('row')}, "
                 f"which does not exist")
    digest = cv.engine_digest()
    for w, (a, b) in WINDOWS.items():
        path = census_dir / f"{a}_{b}.json"
        where = f"data/backtest_coverage/{path.name}"
        try:
            cov = json.loads(path.read_text())
        except FileNotFoundError:
            flag(106, name, "WARNING", where, f"{w} {a}..{b}: no census; run precompute for the window "
                 f"(the battery does) so its gap days are measured before a result from it is read")
            continue
        except (OSError, ValueError) as e:
            flag(106, name, "WARNING", where, f"did not evaluate {w}: census unreadable ({type(e).__name__}: {e})")
            continue
        if cov.get("engine_digest") != digest:
            flag(106, name, "WARNING", where, f"{w}: census written under engine digest {cov.get('engine_digest')}, "
                 f"now {digest}; re-run precompute for the window")
        diffs = cv.compare(cov, stated)
        # A builder's except branch fills (SPY 0.0, VIX 0.0, ETF 1.0) or skips a row (engine defaults row,
        # 2026-12-15). A census before that build has no count: said, not read as 0. None for the signal cache:
        # loaded from disk, not counted on this precompute.
        handled = cov.get("handled_exceptions")
        if handled is None:
            diffs = diffs + ["handled exceptions not counted (census before 2026-12-15); re-run precompute"]
        else:
            taken = {k: v for k, v in handled.items() if v}
            if taken:
                diffs = diffs + [f"builder exceptions handled with a fill or a skipped row: {taken}; read the "
                                 f"precompute log for the cause before a result from {w} is read"]
        for line in diffs:
            flag(106, name, "WARNING", where, f"{w}: {line}")
        if not diffs:
            flag(106, name, "INFO", where, f"{w}: {len(cov['gaps'])} input(s) with gap days, every consumer as "
                 f"stated")



# ── CHECK 110 — Module length past the split limit ───────────────────────────
# The vault's file-length lint printed `FAIL /home/promenix/apex/backend/db.py: … (limit 2500)` from 11-08 with no
# reader in APEX (vault INDEX "APEX lint split part (3)"; ruling 3 of 2026-10-23: "fortsätt flagga, men behövs en
# läsare och förslag på agerande"). The check is the reader inside APEX: each tracked module past the limit is a
# WARNING that names its split proposal when one exists (then the action is that proposal's next phase) or asks for one.
# The limit follows how a file is read (R228 a, Niclas 2026-12-23; vault 2026-12-23-apex-module-splits-the-argument.md): 2,000
# lines is what one read of a file shows, and it holds for a file whose parts need each other. A register, whose parts are read
# one at a time, has none. A split that is ruled and dated is INFO until its day.
_C110_LIMIT = 2000
_C110_ROOTS = ("backend", "audit", "scripts")
_C110_REGISTERS = {"audit/checks_gate.py": "each check is read alone, found by its number"}
_C110_PROPOSALS = {
    "backend/db.py": ("R228 a, vault raw/notes/2026-12/2026-12-23-apex-module-splits-the-argument.md",
                      "the schema to backend/db_schema.py, then the gate's history to backend/db_gate.py", "2026-12-30"),
}


def check110(proposals: dict | None = None, registers: dict | None = None, today: str | None = None):
    from datetime import date
    name = "Module length past the split limit"
    proposals = _C110_PROPOSALS if proposals is None else proposals
    registers = _C110_REGISTERS if registers is None else registers
    today = today or date.today().isoformat()
    listed = run_tool(110, name, ["git", "ls-files", "-z", "--", *_C110_ROOTS])
    if listed is None:
        return
    for rel in sorted(p for p in listed.stdout.split("\0") if p.endswith(".py")):
        path = REPO / rel
        if not path.is_file():
            continue
        n = len(path.read_text(errors="ignore").splitlines())
        if n <= _C110_LIMIT or rel in registers:
            continue
        sev = "WARNING"
        if rel in proposals:
            where, step, due = proposals[rel]
            sev = "INFO" if due and today <= due else "WARNING"
            action = f"split proposal exists ({where}); build its next step: {step}" + (f", by {due}" if due else "")
        else:
            action = "no split proposal yet: write one naming the module boundary, its size and the importers it moves"
        flag(110, name, sev, rel, f"{n} lines (limit {_C110_LIMIT}); {action}")

def run() -> None:
    check3()
    check6()
    check10()
    check16()
    check30()
    check31()
    check45()
    check48()
    check49()
    check50()
    check58()
    check59()
    check60()
    check61()
    check62()
    check74()
    check76()
    check79()
    check98()
    check103()
    check1()
    check2()
    check8()
    check18()
    check20()
    check104()
    check106()
    check108()
    check109()
    check110()
