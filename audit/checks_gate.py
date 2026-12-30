"""
Gate-domain mechanical checks — CHECKs 24, 25, 26, 28, 29, 38, 51, 54, 66, 80.

Covers: chain-runner wiring integrity, gate_decision string parity,
Pre-filter / L3 SCORE threshold-source parity, EXCLUDED_SECTORS wiring, live sector
exposure cap wiring, live entry absence-of-activity, and live
position/DB reconciliation integrity.
"""
import contextlib
import re
import sqlite3
from datetime import date, datetime
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

from audit._audit_core import REPO, event_level, flag, nothing_to_judge, require_data_file, require_source, skipped


# ── CHECK 24 — Chain-runner wiring integrity ──────────────────────────────────

def check24():
    """
    Verify that:
    1. chain.py defines evaluate_chain
    2. gate_runner.py imports evaluate_chain from backend.gate.chain
    3. gate_runner_live.py imports evaluate_chain (directly or via gate_runner)
    4. chain.py calls all five lock evaluate functions
    5. each runner asks L0 PORTFOLIO, the brakes on the whole account (the day's loss cap, the fall from the highest, the
       realised drawdown, the expectancy), and leaves on its answer before it reads a candidate (2026-12-30: the five locks
       were checked and the brakes above them were not)

    CRITICAL for the chain and for live, WARNING for demo's runner, whose money is not real.

    Prevented by: 2026-04-18 incident: chain.py existed for a week with zero
    callers — the old lock modules were silently still live.
    """
    chain    = REPO / "backend/gate/chain.py"
    runner   = REPO / "backend/gate/gate_runner.py"
    runner_l = REPO / "backend/gate/gate_runner_live.py"

    for path in [chain, runner, runner_l]:
        if not path.exists():
            flag(24, "Chain-runner wiring", "CRITICAL",
                 str(path.relative_to(REPO)), "file missing")
            return

    chain_text    = chain.read_text()
    runner_text   = runner.read_text()
    runner_l_text = runner_l.read_text()

    if "def evaluate_chain(" not in chain_text:
        flag(24, "Chain-runner wiring", "CRITICAL",
             "backend/gate/chain.py", "evaluate_chain not defined in chain.py")

    if "evaluate_chain" not in runner_text:
        flag(24, "Chain-runner wiring", "WARNING",
             "backend/gate/gate_runner.py",
             "evaluate_chain not imported/called — runner is not wired to chain.py")

    if "evaluate_chain" not in runner_l_text:
        flag(24, "Chain-runner wiring", "CRITICAL",
             "backend/gate/gate_runner_live.py",
             "evaluate_chain not imported/called — live runner is not wired to chain.py")

    for lock_fn in ["l1_eligibility_evaluate", "l3_score_evaluate", "l4_sentiment_evaluate",
                    "l5_positioning_evaluate", "l6_review_evaluate"]:
        if lock_fn not in chain_text:
            flag(24, "Chain-runner wiring", "CRITICAL",
                 "backend/gate/chain.py",
                 f"{lock_fn} not called in chain.py — lock dropped from chain")

    old_modules = ["lock1_quant", "lock_macro", "lock2_sentiment",
                   "lock_leading", "lock3_claude"]
    for mod in old_modules:
        for label, text, sev in [("gate_runner.py", runner_text, "WARNING"),
                                 ("gate_runner_live.py", runner_l_text, "CRITICAL")]:
            if f"import {mod}" in text or f"from backend.gate.{mod}" in text:
                flag(24, "Chain-runner wiring", sev,
                     f"backend/gate/{label}",
                     f"retired module '{mod}' still imported — runner bypasses chain.py")

    for label, text, ask, sev in [("gate_runner.py", runner_text, "l0_portfolio.evaluate_demo(", "WARNING"),
                                  ("gate_runner_live.py", runner_l_text, "l0_portfolio.evaluate_live(", "CRITICAL")]:
        why = _c24_brakes(text, ask)
        if why:
            flag(24, "Chain-runner wiring", sev, f"backend/gate/{label}", why)


def _c24_brakes(text: str, ask: str) -> str | None:
    """Why a runner does not stop on L0 PORTFOLIO's answer before it reads its first candidate, or None."""
    asked, candidates = text.find(ask), text.find("get_l3_score_candidates(")
    if asked == -1:
        return f"{ask}…) is not called: the brakes on the whole account are not asked"
    if candidates != -1 and candidates < asked:
        return f"{ask}…) is called after the candidates are read: the brakes on the whole account come too late"
    between = text[asked:candidates if candidates != -1 else None]
    halt = between.find('if l0["reason"]:')
    if halt == -1 or not re.search(r"^        return ", between[halt:], re.M):
        return "L0 PORTFOLIO is asked and its answer stops nothing: the brakes on the whole account do not brake"
    return None


# ── CHECK 25 — gate_decision string parity ───────────────────────────────────

def check25():
    """
    Verify that every gate_decision string the writers emit (backend/gate/lock_codes.py codes_for)
    is handled by all consumers:
      - the rendered gate feed and lock states in ApexTerminal.jsx
      - the funnel and gate-row adapters in App.jsx
      - funnel SQL and dict lookups in db_gate.py (db.py until 2026-12-27)

    Retargeted 2026-10-10: until then sub-check A read GateFeed.jsx and
    LiveGateFeed.jsx (imported nowhere since the Terminal design) and sub-check B
    read SectorGrid.jsx and SectorRegime.jsx (deleted 2026-05-21, a51200a), and a
    missing file was skipped silently — half the check verified nothing for five
    months. A consumer file that does not exist is now a WARNING.

    Prevented by: FILTERED_ELIGIBILITY introduced in _OUTCOMES but all consumers
    still checked for old FILTERED_MACRO string.
    """
    runner         = REPO / "backend/gate/gate_runner.py"
    decision_consumers = [
        REPO / "frontend/src/components/ApexTerminal.jsx",
        REPO / "frontend/src/App.jsx",
    ]
    db_file        = REPO / "backend/db_gate.py"

    if not require_source(25, "gate_decision string parity", runner):
        return

    # Since lock labels phase 1 (2026-10-26) the emitted codes come from the one table, not a
    # literal _OUTCOMES dict; a consumer that reads the table (lock_codes, served in the gate-history responses) handles
    # every code by construction, and only a consumer with its own literals is compared. Since phase 2
    # (2026-10-31) every writer derives the code from the row's rule_states (lock_codes.codes_for): a lock
    # code per lock, TRADE_EXECUTED, or FILTERED_UNKNOWN.
    from backend.gate import lock_codes
    outcomes = [lock_codes.lock_code(n) for n in sorted(lock_codes.LOCKS)] + [lock_codes.TRADE_EXECUTED,
                                                                              lock_codes.UNKNOWN]
    if "codes_for" not in runner.read_text():
        flag(25, "gate_decision string parity", "WARNING",
             "backend/gate/gate_runner.py",
             "gate_runner.py no longer derives its codes through lock_codes.codes_for — they may not be the table's")

    for path in decision_consumers:
        if not path.exists():
            flag(25, "gate_decision string parity", "WARNING", str(path.relative_to(REPO)),
                 "consumer file missing — the check reads nothing for it; retarget CHECK 25")
    for outcome in outcomes:
        for path in decision_consumers:
            label = path.name
            if not path.exists():
                continue
            text = path.read_text()
            if "lock_codes" in text:
                continue
            if outcome not in text:
                flag(25, "gate_decision string parity", "WARNING",
                     str(path.relative_to(REPO)),
                     f'"{outcome}" emitted by the chain (lock_codes) but not handled in {label} '
                     f'(getLockStates or badge label) — unrecognized decision shows all-green locks')

        if db_file.exists() and "lock_codes" not in db_file.read_text() and outcome not in db_file.read_text():
            flag(25, "gate_decision string parity", "WARNING",
                 "backend/db_gate.py",
                 f'"{outcome}" emitted by the chain (lock_codes) but not referenced in db_gate.py '
                 f'— funnel counts for this outcome will silently be 0')

    # Sub-check B: ticker signal strings
    regime_py = REPO / "backend/sector_regime.py"
    if not require_source(25, "gate_decision string parity", regime_py):
        return
    regime_text    = regime_py.read_text()
    ticker_signals = set(re.findall(r'(?<!vel_)signal\s*=\s*"([a-z]+)"', regime_text))

    # One map since 2026-12-22 (frontend/src/meaning.js); a component that shows a signal reads it. A component with a map
    # of its own is compared too, and one with neither shows signals nothing here can vouch for.
    signal_map = REPO / "frontend/src/meaning.js"
    maps = [signal_map]
    for name in ("ApexTerminal", "Watchlist", "RotationForecast"):
        comp_path = REPO / f"frontend/src/components/{name}.jsx"
        if not comp_path.exists():
            flag(25, "gate_decision string parity", "WARNING", str(comp_path.relative_to(REPO)),
                 "signal consumer file missing — the check reads nothing for it; retarget CHECK 25")
            continue
        text = comp_path.read_text()
        if "breakout:" in text or "rising:" in text:
            maps.append(comp_path)
        elif "/meaning.js" not in text:
            flag(25, "gate_decision string parity", "WARNING", str(comp_path.relative_to(REPO)),
                 "shows ticker signals without the shared map (meaning.js) or one of its own; retarget CHECK 25")
    if not signal_map.exists():
        flag(25, "gate_decision string parity", "WARNING", str(signal_map.relative_to(REPO)),
             "the shared signal map is missing — the check reads nothing for it; retarget CHECK 25")
        maps.remove(signal_map)
    for sig in sorted(ticker_signals):
        for path in maps:
            if f"{sig}:" not in path.read_text():
                flag(25, "gate_decision string parity", "WARNING", str(path.relative_to(REPO)),
                     f'ticker signal "{sig}" emitted by sector_regime.py but missing from '
                     f'{path.name} signal map — renders as fallback/blank')


# ── CHECK 26 — Pre-filter / L3 SCORE threshold-source parity ─────────────────

def check26():
    """
    Verify that both the candidate pre-filter (gate runners) and L3 SCORE (l3_score) read sector thresholds
    from the ticker_thresholds table via get_ticker_thresholds(), not from a static
    config value.

    Prevented by: April 2026 incident where the quant lock (now L3 SCORE) used config.SECTORS['l3_score_threshold_min']
    (static 0.70) while the pre-filter already used calibrated per-sector values (0.54–0.62),
    causing 100% FILTERED_L1 rate across all sectors for an entire week.
    """
    runner      = REPO / "backend/gate/gate_runner.py"
    runner_live = REPO / "backend/gate/gate_runner_live.py"
    lock2       = REPO / "backend/gate/l3_score.py"

    for label, path in [("gate_runner.py", runner), ("gate_runner_live.py", runner_live)]:
        if not path.exists():
            continue
        text = path.read_text()
        if "get_ticker_thresholds" not in text:
            flag(26, "Pre-filter / L3 SCORE threshold-source parity", "WARNING",
                 f"backend/gate/{label}",
                 f"{label} does not call get_ticker_thresholds() — L3 SCORE candidates will be "
                 f"filtered against the static config fallback, not calibrated per-sector values")
        if "sector_thresholds" not in text:
            flag(26, "Pre-filter / L3 SCORE threshold-source parity", "WARNING",
                 f"backend/gate/{label}",
                 f"{label} does not pass sector_thresholds to get_l3_score_candidates() — "
                 f"per-sector calibration is fetched but silently unused")

    if lock2.exists() and "get_ticker_thresholds" not in lock2.read_text():
        flag(26, "Pre-filter / L3 SCORE threshold-source parity", "WARNING",
             "backend/gate/l3_score.py:_sector_threshold",
             "_sector_threshold() does not call get_ticker_thresholds() — L3 SCORE threshold "
             "source has diverged from the pre-filter; likely reverted to static config value")


# ── CHECK 28 — EXCLUDED_SECTORS gate wiring ──────────────────────────────────

def check28():
    """
    Verify EXCLUDED_SECTORS is defined in config.py and correctly wired at L1.

    Three structural assertions:
      1. config.py defines EXCLUDED_SECTORS with the three sweep-validated sectors
         (Financials, Utilities, ConsumerStaples).
      2. l1_eligibility.py imports EXCLUDED_SECTORS and checks it before the
         regime call — excluded sectors must fail L1 before any market-state logic.
      3. l3_score.py imports SECTOR_THRESHOLD_FLOORS and applies it in
         _sector_threshold — sweep-validated floors survive recalibration.

    Prevented by: 2026-05-07 sector exclusion implementation (PF 0.46–0.89 across 2021-2026, May's read). The reads of
    2026-12-22 over 26 years found no sector that earns less than the others, so a book may open one by its own file
    (sectors_opened: demo's two, R220 b); the list stays the shared set, and live opens none.
    """
    REQUIRED_EXCLUDED = {"Financials", "Utilities", "ConsumerStaples"}   # not Materials: excluded, never tested (R219)

    config_path = REPO / "backend/config.py"
    l1_path     = REPO / "backend/gate/l1_eligibility.py"
    l2_path     = REPO / "backend/gate/l3_score.py"

    config_text = config_path.read_text()
    if "EXCLUDED_SECTORS" not in config_text:
        flag(28, "EXCLUDED_SECTORS gate wiring", "WARNING",
             "backend/config.py", "EXCLUDED_SECTORS not defined in config.py")
        return
    for sector in REQUIRED_EXCLUDED:
        if f'"{sector}"' not in config_text:
            flag(28, "EXCLUDED_SECTORS gate wiring", "WARNING",
                 "backend/config.py",
                 f'"{sector}" missing from EXCLUDED_SECTORS — sweep-validated exclusion dropped')

    l1_text = l1_path.read_text()
    if "EXCLUDED_SECTORS" not in l1_text:
        flag(28, "EXCLUDED_SECTORS gate wiring", "WARNING",
             "backend/gate/l1_eligibility.py",
             "EXCLUDED_SECTORS not imported — excluded sectors bypass L1 entirely")
        return
    excl_pos   = l1_text.find("EXCLUDED_SECTORS")
    regime_pos = l1_text.find("_get_regime_result()")
    if excl_pos > regime_pos:
        flag(28, "EXCLUDED_SECTORS gate wiring", "WARNING",
             "backend/gate/l1_eligibility.py",
             "EXCLUDED_SECTORS check appears after _get_regime_result() — must fire first")

    l2_text = l2_path.read_text()
    if "SECTOR_THRESHOLD_FLOORS" not in l2_text:
        flag(28, "EXCLUDED_SECTORS gate wiring", "WARNING",
             "backend/gate/l3_score.py",
             "SECTOR_THRESHOLD_FLOORS not imported — sector floors not enforced")
    elif "max(base, floor)" not in l2_text:
        flag(28, "EXCLUDED_SECTORS gate wiring", "WARNING",
             "backend/gate/l3_score.py",
             "SECTOR_THRESHOLD_FLOORS imported but floor not applied in _sector_threshold")


# ── CHECK 29 — Live sector exposure cap wiring ───────────────────────────────

def check29():
    """
    Verify live sector exposure cap is computed and enforced in gate_runner_live.py.

    Four structural assertions:
      1. The ticker→sector map is built from the one sector definition: get_sectors() from
         backend.ticker_config (since 478c9f1, 2026-11-28; until then SECTORS from backend.config).
      2. sector_exposure_live is computed from open Alpaca positions (not the old {} stub).
      3. dynamic_caps_live is computed via compute_dynamic_caps.
      4. sector_exposure_live[sector] = projected appears in BOTH the normal and overflow
         execution branches — cap enforcement must be symmetric across all entry paths.

    Prevented by: 2026-05-07 incident analysis. Live runner had no sector concentration
    check while demo enforced dynamic_caps at every execute_trade call.
    Ported 2026-12-02: 478c9f1 moved the runner from config.SECTORS to get_sectors() and left this
    check reading the old import, so it raised a false CRITICAL on 11-30 and 12-01 and returned before
    assertions 2-4 (R119: a false positive is fixed in its check).
    """
    path = REPO / "backend/gate/gate_runner_live.py"
    text = path.read_text()

    imports_get_sectors = any(l.startswith("from backend.ticker_config import") and "get_sectors" in l
                              for l in text.splitlines())
    if not imports_get_sectors or "get_sectors()" not in text:
        flag(29, "Live sector exposure cap wiring", "CRITICAL",
             "backend/gate/gate_runner_live.py",
             "get_sectors() from backend.ticker_config not read — ticker→sector map cannot be built "
             "from the one sector definition")
        return

    if "sector_exposure_live" not in text:
        flag(29, "Live sector exposure cap wiring", "CRITICAL",
             "backend/gate/gate_runner_live.py",
             "sector_exposure_live not present — sector cap check is missing entirely")
        return
    if '"sector_exposure":  {}' in text or '"sector_exposure": {}' in text:
        flag(29, "Live sector exposure cap wiring", "CRITICAL",
             "backend/gate/gate_runner_live.py",
             "sector_exposure still set to {} stub — real computation not wired")

    if "dynamic_caps_live" not in text:
        flag(29, "Live sector exposure cap wiring", "CRITICAL",
             "backend/gate/gate_runner_live.py",
             "dynamic_caps_live not computed — cap values will fall back to flat config only")

    update_count = text.count("sector_exposure_live[sector] = projected")
    if update_count < 2:
        flag(29, "Live sector exposure cap wiring", "CRITICAL",
             "backend/gate/gate_runner_live.py",
             f"sector_exposure_live update appears {update_count}x — must be in both normal and overflow branches")


# ── CHECK 38 — Live entry absence-of-activity ─────────────────────────────────

def check38():
    """
    Live entry absence-of-activity — WARNING diagnostic for extended gate silence.

    When the live gate evaluates candidates (≥ M gate assessments/day) but no
    TRADE_EXECUTED events fire for N consecutive active trading days, surface a
    diagnostic with filter breakdown.

    Three confirmed instances of this failure class: l0_portfolio_loss_cap_max silent halt,
    insider_cluster dead sub-check, promote-exclusion near-miss.

    N=5: one trading week of silence before surfacing.
    M=3: minimum ticker-days (distinct tickers assessed, FILTERED_* + TRADE_EXECUTED) per day to confirm the gate
    ran on several candidates (2026-12-14; until then M=5 rows, which one ticker evaluated five cycles met: probe T7,
    the class CHECK 36, 80 and 90 were fixed for; measured 11-24..12-11: 2-25 tickers and 23-311 rows a day). Rows
    are reported beside. Skips left out (
    lock_codes.skip_sql, the L1 rules that stop a candidate before any chain lock runs; SKIPPED_* before
    lock labels phase 2). The breakdown names the stopping rule (stop_code), counted in ticker-days.

    INFO when the silence is the strategy's own (2026-12-23, Niclas: "Jag ser 3 check varningar … kontrollera"): rules that
    close a sector or the whole market (_C38_CLOSURES) stopped nearly every ticker-day, and what they read is the last
    session's. A closing rule on old data closes the gate just the same, so an old date keeps the WARNING and is named.
    """
    N = 5
    M = 3

    db = REPO / "data/apex.db"
    if not require_data_file(38, "Live entry absence-of-activity", db):
        return
    # Both books since 2026-12-18 (the three-book rule; it read live only), each judged on its own rows; read-only.
    for book, table in (("live", "live_gate_history"), ("demo", "demo_gate_history")):
        _c38_book(book, table, db, N, M)


_C38_CLOSURES = ("regime", "market_trend", "vix", "macro_event", "macro_pre_event")
_C38_EXPLAINED = 0.9      # of the ticker-days since the last entry


def _c38_closed(conn, table: str, since: str, day: str) -> tuple[bool, str]:
    """(whether rules that close the market or a sector explain the silence on what they read last session, what they read)."""
    from audit.critical_ledger import session_before
    from backend.gate.lock_codes import skip_sql, sql_in, stop_code
    closures = tuple(stop_code(1, r) for r in _C38_CLOSURES)
    closed, all_ = conn.execute(
        f"SELECT COUNT(DISTINCT CASE WHEN stop_code IN ({sql_in(closures)}) THEN ticker || DATE(timestamp) END), "
        f"COUNT(DISTINCT ticker || DATE(timestamp)) FROM {table} "
        f"WHERE gate_decision LIKE 'FILTERED_%' AND NOT {skip_sql()} {since}").fetchone()
    if not all_ or closed / all_ < _C38_EXPLAINED:
        return False, f"{closed} of {all_} ticker-days closed by a market or sector rule"
    before, reads = session_before(day), []
    for rule, what in (("regime", "the regime's allocation"), ("market_trend", "SPY against its average")):
        row = conn.execute(f"SELECT decision_reason FROM {table} WHERE stop_code = ? AND DATE(timestamp) = ? "
                           "ORDER BY timestamp DESC LIMIT 1", (stop_code(1, rule), day)).fetchone()
        if row is None:
            continue
        if rule == "regime":
            at = conn.execute("SELECT MAX(date) FROM sector_posterior_history WHERE date < ?", (day,)).fetchone()[0]
        else:
            m = re.search(r" on (\d{4}-\d{2}-\d{2}) ", row[0] or "")
            at = m and m[1]
        if at != before:
            return False, f"on {day} {what} was read as of {at}, not the session before ({before})"
        reads.append(f"{what} as of {at}")
    return bool(reads), "closed by rule on fresh data (" + "; ".join(reads) + ")" if reads else f"no closing rule wrote a row on {day}"


def _c38_book(book: str, table: str, db, N: int, M: int) -> None:
    from backend.gate.lock_codes import skip_sql
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        last_entry_row = conn.execute(
            f"SELECT DATE(MAX(timestamp)) FROM {table} WHERE gate_decision = 'TRADE_EXECUTED'"
        ).fetchone()
        last_entry_date = last_entry_row[0] if last_entry_row and last_entry_row[0] else None
        since_clause = f"AND DATE(timestamp) > '{last_entry_date}'" if last_entry_date else ""
        daily_rows = conn.execute(f"""
            SELECT DATE(timestamp) as day,
                   SUM(CASE WHEN gate_decision = 'TRADE_EXECUTED' THEN 1 ELSE 0 END) as entries,
                   COUNT(DISTINCT ticker) as ticker_days,
                   COUNT(*) as assessments
            FROM {table}
            WHERE gate_decision IS NOT NULL AND NOT {skip_sql()}
            {since_clause}
            GROUP BY day
            ORDER BY day
        """).fetchall()
        conn.close()
    except Exception as e:
        flag(38, "Live entry absence-of-activity", "WARNING", f"data/apex.db:{table}",
             f"{book}: could not query {table}: {e}")
        return

    if not daily_rows:
        return  # clean: an entry fell on the latest day; a gate that wrote nothing is CHECK 85 and 82

    active_silent = [row for row in daily_rows if row[2] >= M and row[1] == 0]
    consecutive   = len(active_silent)

    if consecutive < N:
        return  # clean: fewer silent sessions than the threshold

    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        filter_rows = conn.execute(f"""
            SELECT stop_code, COUNT(DISTINCT ticker || DATE(timestamp)) as cnt
            FROM {table}
            WHERE gate_decision LIKE 'FILTERED_%' AND NOT {skip_sql()}
            {since_clause}
            GROUP BY stop_code
            ORDER BY cnt DESC
            LIMIT 3
        """).fetchall()
        try:
            explained, why = _c38_closed(conn, table, since_clause, active_silent[-1][0])
        except sqlite3.Error as e:
            explained, why = False, f"what closed it could not be read ({e})"
        conn.close()
    except Exception as e:
        filter_rows, explained, why = [], False, f"the stops could not be read ({type(e).__name__})"

    total_filtered  = sum(r[1] for r in filter_rows)
    breakdown_parts = []
    for decision, cnt in filter_rows[:2]:
        pct = (cnt / total_filtered * 100) if total_filtered else 0
        breakdown_parts.append(f"{decision} {pct:.0f}%")
    breakdown = ", ".join(breakdown_parts) if breakdown_parts else "no filter data"

    avg_daily  = sum(r[2] for r in active_silent) / consecutive
    avg_rows   = sum(r[3] for r in active_silent) / consecutive
    entry_desc = f"last entry {last_entry_date}" if last_entry_date else "no entries ever recorded"

    flag(38, "Live entry absence-of-activity", "INFO" if explained else "WARNING", f"data/apex.db:{table}",
         f"{book}: {consecutive} active trading days with no TRADE_EXECUTED ({entry_desc}); "
         f"avg {avg_daily:.0f} tickers assessed/day ({avg_rows:.0f} rows); dominant filters by ticker-day: {breakdown}; {why}")


# ── CHECK 51 — L6 REVIEW Bayesian field exclusion parity ─────────────────────

def check51():
    """
    L6 REVIEW Bayesian field exclusion parity.

    `build_base_context` in chain.py injects `regime_bayes_*` fields into the
    L6 REVIEW context dict. The SYSTEM_PROMPT in l6_review.py explicitly scopes
    these out of the model's sizing decision ("Do NOT factor regime_bayes_allocation,
    regime_bayes_posterior, or any Bayesian field into your size").

    The instruction is correct but the exclusion is named-field, not structural:
    any new `regime_bayes_*` field added to the context dict without a matching
    update to the prompt text creates silent permission — the model sees the
    field and, absent explicit scope-out, may use it (prompt-silence-as-permission).

    This check extracts every `ctx["regime_bayes_*"]` assignment in chain.py and
    verifies each field name appears verbatim in SYSTEM_PROMPT. Flags WARNING for
    any field present in context but absent from the exclusion text.

    Filed 2026-06-05 as a byproduct of token-efficiency qualification gate work
    (raw/notes/2026-06/2026-06-05-lock5-bayesian-exclusion-list-maintenance.md).
    """
    chain_path = REPO / "backend/gate/chain.py"
    prompt_path = REPO / "backend/gate/l6_review.py"

    if not chain_path.exists() or not prompt_path.exists():
        flag(51, "L6 REVIEW Bayesian field exclusion parity", "WARNING",
             "backend/gate/chain.py,backend/gate/l6_review.py",
             "source file(s) not found — cannot verify exclusion parity")
        return

    chain_src = chain_path.read_text()
    prompt_src = prompt_path.read_text()

    fields = sorted(set(re.findall(r'ctx\["(regime_bayes_\w+)"\]', chain_src)))
    if not fields:
        flag(51, "L6 REVIEW Bayesian field exclusion parity", "WARNING",
             "backend/gate/chain.py",
             "no regime_bayes_* fields found in build_base_context — "
             "check may be stale relative to context structure")
        return

    missing = [f for f in fields if f not in prompt_src]
    if missing:
        flag(51, "L6 REVIEW Bayesian field exclusion parity", "WARNING",
             "backend/gate/l6_review.py:SYSTEM_PROMPT",
             f"regime_bayes_* field(s) {missing} present in L6 REVIEW context "
             f"(build_base_context) but not named in SYSTEM_PROMPT exclusion "
             f"text — silent permission risk; update the prompt's Do NOT list")
    # No flag = pass (convention: absence of a flag is the pass signal)


# ── CHECK 52 — Anthropic credit runway — RETIRED 2026-09-18 ──────────────────
# Projected days of credit from the 7-day l5_token_usage burn rate. Its own
# docstring named the failure it was for ("credit exhaustion causes L5 to
# fail-closed silently ... indistinguishable from a normal L5 skip") and it did
# not fire on 2026-09-18 when that happened: a failed call records no usage,
# so calls_7d decays to 0 and the check returned silently — the premise (usage
# rate implies remaining credit) breaks exactly when the guarded event occurs.
# L5_ANTHROPIC_CREDIT_USD had also not been updated since 2026-06-09. Not
# re-scoped: a rate-based early warning for the *next* exhaustion is a different
# check with a different premise and gets a new number if built. The event
# itself is CHECK 81 (persisted reason, told as an event).
# Registry row moved to CHECKS.md → Retired Checks.


# ── CHECK 54 — Gate funnel label/lock semantic parity ─────────────────────────

def _gate_module_lock_ids() -> dict[str, int | None]:
    """{file: LOCK_ID} of every backend/gate/l<n>_<lock>.py (None where the module returns no LockResult); read
    beside lock_codes, so a test repo under REPO does not hide the real modules."""
    from backend.gate import lock_codes
    gate = Path(lock_codes.__file__).parent
    out = {}
    for f in sorted(gate.glob("l[0-9]_*.py")):
        m = re.search(r"^LOCK_ID\s*=\s*(\d+)", f.read_text(), re.M)
        out[f.name] = int(m.group(1)) if m else None
    return out


def check54() -> None:
    """
    CHECK 54 — gate lock labels have one source.

    Found 2026-06-11: the funnel labelled quant rejections "L1 Score" and sentiment rejections
    "L2 Quant", with no L3 row, because the stored codes run one behind the lock numbers and
    App.jsx kept its own label map. Rewritten 2026-10-26 (lock labels phase 1: one table,
    backend/gate/lock_codes.py, served inside both gate-history responses):
      A. the table agrees with the approved chain: every lock's label starts "L<n> · " and names its chain
         name, every rule is owned by a lock of the chain, and every module lock maps to one (since lock
         labels phase 2, 2026-10-31, the stored code is the owner's lock code, so these are the stored labels);
      B. the frontend holds no label of its own for a gate code: a FILTERED_* string paired with
         a label in App.jsx or ApexTerminal.jsx is a second vocabulary, which is how the drift
         happened;
      C. the frontend holds no lock number of its own: a JSX text "L<n>:", a string literal
         starting "Lock <n>" or "L<n> · ", or "L<n>" followed by a word ("L1 threshold"), or a lock
         count ("5-LOCK"), in any frontend/src .jsx file (comments excluded, and __tests__: a fixture there is
         the backend's answer, 2026-12-23). Added after the phase 1
         review (2026-10-26, R5): B only saw code/label pairs, so the Terminal's detail panel kept
         "L1: L3: L4: L5:" in the old numbering, and "L5:" sat on a column that holds every stage's
         reason. Widened the same day (Niclas: "När alla lock är designade och klara så måste det
         synas rätt överallt. Det gäller också dashboard, funnel och gate activity"): the funnel
         title said "5-LOCK", and Sector Rotation and the Backtest panel called the score threshold
         "L1 threshold"; none was in the two files C read.
      D. every gate name parses to its lock (lock labels phase 3, 2026-11-07; the 10-29 mechanism): each rule's
         config keys are rule_key(owner, rule) plus one word of KEY_KINDS, and every column of the gate tables in
         the running database that claims a lock (prefix l<n>_ or lock) is l<n>_<lock>_<what> for a lock of the
         chain. The modules are part A's. Found by the phase 3 census: `lock1_threshold` was L3's, `l2_summary` L4's,
         `lock3_reasoning` every lock's reason; nothing read a name back to its lock. The columns are read from
         data/apex.db (SKIPPED without it), so the check also shows whether the column rename ran there.
    """
    from backend.gate import lock_codes

    for n, (name, _, _) in sorted(lock_codes.LOCKS.items()):
        label = lock_codes.lock_label(n)
        if not label.startswith(f"L{n} · ") or name.lower() not in label.lower():
            flag(54, "gate funnel label/lock semantic parity", "WARNING", "backend/gate/lock_codes.py:LOCKS",
                 f'lock {n} is labelled "{label}", not its chain name {name}')
    for r in lock_codes.RULES:
        if r.owner not in lock_codes.LOCKS:
            flag(54, "gate funnel label/lock semantic parity", "WARNING", "backend/gate/lock_codes.py:RULES",
                 f"rule {r.name} is owned by lock {r.owner}, which the chain does not have")
    modules = _gate_module_lock_ids()
    if not modules:
        flag(54, "gate funnel label/lock semantic parity", "WARNING", "backend/gate/",
             "no l<n>_<lock>.py gate module found — the module check read nothing")
    for name, lock_id in modules.items():
        n, lock = int(name[1]), name[3:-3]
        if n not in lock_codes.LOCKS or lock_codes.LOCKS[n][0].lower() != lock:
            flag(54, "gate funnel label/lock semantic parity", "WARNING", f"backend/gate/{name}",
                 f"module {name} names no lock of the chain — its stops would have no owner")
        elif lock_id is not None and lock_id != n:
            flag(54, "gate funnel label/lock semantic parity", "WARNING", f"backend/gate/{name}",
                 f"module {name} returns lock_id {lock_id}, not its own lock {n}")

    for r in lock_codes.RULES:
        if r.owner not in lock_codes.LOCKS:      # part A flags the owner; no key can derive from it
            continue
        stem = lock_codes.rule_key(r.owner, r.name).lower() + "_"
        for k in r.config_keys:
            if not (k.startswith(stem) and k[len(stem):] in lock_codes.KEY_KINDS):
                flag(54, "gate funnel label/lock semantic parity", "WARNING", "backend/gate/lock_codes.py:RULES",
                     f"config key {k} does not derive from its rule: expected {stem}<{'|'.join(lock_codes.KEY_KINDS)}>")
    db = REPO / "data/apex.db"
    if require_data_file(54, "gate funnel label/lock semantic parity", db):
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for table in ("live_gate_history", "demo_gate_history"):   # not signals: its copy retired 2026-12-23 (4b M7)
                if table not in tables:
                    continue
                for col in (r[1] for r in conn.execute(f"PRAGMA table_info({table})")):
                    m = re.match(r"l([0-9])_([a-z]+)_", col)
                    owns = m and int(m[1]) in lock_codes.LOCKS and lock_codes.LOCKS[int(m[1])][0].lower() == m[2]
                    if col.startswith("lock") or (re.match(r"l[0-9]_", col) and not owns):
                        flag(54, "gate funnel label/lock semantic parity", "WARNING", f"data/apex.db:{table}",
                             f"column {col} does not parse to its lock (l<n>_<lock>_<what>, lock_codes.LOCKS)")
        finally:
            conn.close()

    lock_number = re.compile(r'>\s*(L[0-9]):\s*<|["\'`](Lock [0-9]|L[0-9] · )'
                             r'|(?<![\w$])(L[0-6])(?=[ \t·:]+[A-Za-z])|\b([0-9]-LOCK)\b', re.I)
    pair = re.compile(r'(?:stage:\s*"|^\s*)(FILTERED_[A-Z0-9_]+)"?\s*[:,]\s*(?:label:\s*)?[{]?\s*(?:label:\s*)?["`]', re.M)
    for rel in ("frontend/src/App.jsx", "frontend/src/components/ApexTerminal.jsx"):
        path = REPO / rel
        if not path.exists():
            flag(54, "gate funnel label/lock semantic parity", "WARNING", rel,
                 "frontend file missing — the check reads nothing for it; retarget CHECK 54")
            continue
        text = path.read_text()
        own = sorted(set(pair.findall(text)))
        if own:
            flag(54, "gate funnel label/lock semantic parity", "WARNING", rel,
                 f"{len(own)} gate code(s) carry a label of their own ({', '.join(own)}) — "
                 f"render them from the gate-history responses' locks table")
    for path in sorted((REPO / "frontend/src").rglob("*.jsx")):
        if "__tests__" in path.parts:
            continue
        lines = (re.sub(r"\{/\*.*?\*/\}", "", re.sub(r"(^|\s)//.*$", r"\1", ln))
                 for ln in path.read_text().splitlines())
        numbers = sorted({next(g for g in m.groups() if g).strip()
                          for ln in lines for m in lock_number.finditer(ln)})
        if numbers:
            flag(54, "gate funnel label/lock semantic parity", "WARNING", str(path.relative_to(REPO)),
                 f"{len(numbers)} lock number(s) written in the frontend ({', '.join(numbers)}) — "
                 f"take the label from the gate-history responses' locks table")


def check66() -> None:
    """
    CHECK 66 — live position/DB reconciliation integrity.

    2026-08-06 HON incident: a live position vanished from Alpaca with zero
    corroborating record — no fill, no order, no account activity entry. The
    reconciliation fallback in live_trades_tracker.py used to paper over this
    by booking a fake exit at "current market price" (-$4.04 recorded; ledger
    replay proved cash was untouched and last_equity implied the full ~$1011
    position value was genuinely gone — a real loss mislabeled as a trivial
    one). Root cause of the wipe itself is unresolved pending Alpaca support;
    candidates are delayed corporate-action reprocessing on a restructured
    CUSIP (HON had a spinoff + reverse split five weeks prior) or a recurrence
    of the July 7 "paper margin engine silent wipe" class — kept open, not
    conflated with either.

    Four sub-checks:
    A. Static (fallback) — the fallback must never fabricate an exit price
       when no fill is found. It must freeze the trade (mark_live_trade_unreconciled)
       and alert (alert_position_unreconciled) instead. CRITICAL if either call
       is missing from the fallback branch, or if a market-price fallback
       (_current_price call feeding exit_price in that branch) has crept back in.
    B. Static (gate linkage) — the halt must not be incidental to the daily
       loss cap. gate_runner_live.run() must refuse all new entries while any
       UNRECONCILED row exists, checked before a day-boundary equity reset or
       a quietly-restored position could otherwise release the cap. CRITICAL
       if get_unreconciled_live_trades() is not called in run(), or if that
       check no longer precedes candidate evaluation.
    C. Static (untracked direction) — the mirror case (broker holds a position
       with no matching internal OPEN row — a restored position, a manual
       dashboard trade, partial-fill drift) must also alert. CRITICAL if
       alert_position_untracked is defined but never called anywhere.
    D. Dynamic — any live_trades row currently sitting at outcome='UNRECONCILED'
       is an open, unresolved incident by definition. CRITICAL per row — these
       require human resolution via resolve_unreconciled(), not another gate
       cycle or a day rolling over.
    """
    tracker = REPO / "backend/live_trades_tracker.py"
    runner  = REPO / "backend/gate/gate_runner_live.py"
    alerts  = REPO / "backend/alerts.py"
    if not require_source(66, "live position/DB reconciliation integrity", tracker):
        return

    text = tracker.read_text()
    fallback_start = text.find("Position-reconciliation fallback")
    if fallback_start == -1:
        flag(66, "live position/DB reconciliation integrity", "CRITICAL",
             "backend/live_trades_tracker.py",
             "position-reconciliation fallback block not found — check_live_exits() "
             "structure changed, CHECK 66 needs updating")
    else:
        # Bounded by the next top-level "def " so the window grows with the
        # branch instead of silently truncating before mark_live_trade_unreconciled
        # / alert_position_unreconciled if the branch grows more status-handling
        # logic (as it did when the enum-vocabulary fix landed).
        next_def = text.find("\ndef ", fallback_start + 1)
        fallback_block = text[fallback_start:next_def if next_def != -1 else len(text)]
        if "mark_live_trade_unreconciled" not in fallback_block:
            flag(66, "live position/DB reconciliation integrity", "CRITICAL",
                 "backend/live_trades_tracker.py",
                 "reconciliation fallback no longer calls mark_live_trade_unreconciled — "
                 "an unexplained position wipe can silently re-acquire a fabricated exit price")
        if "alert_position_unreconciled" not in fallback_block:
            flag(66, "live position/DB reconciliation integrity", "CRITICAL",
                 "backend/live_trades_tracker.py",
                 "reconciliation fallback no longer calls alert_position_unreconciled — "
                 "an unresolved position wipe would go unnoticed until the next equity check")
        if re.search(r'exit_price\s*=\s*_current_price\(ticker\)', fallback_block):
            flag(66, "live position/DB reconciliation integrity", "CRITICAL",
                 "backend/live_trades_tracker.py",
                 "reconciliation fallback still books exit_price from _current_price() when "
                 "no fill is found — this is the exact HON-incident fabrication path")

    # Sub-check C — untracked direction wired somewhere (not necessarily in
    # live_trades_tracker.py; check_live_exits + gate_runner_live together).
    if alerts.exists() and "def alert_position_untracked" in alerts.read_text():
        combined = text
        if runner.exists():
            combined += runner.read_text()
        if "alert_position_untracked(" not in combined:
            flag(66, "live position/DB reconciliation integrity", "CRITICAL",
                 "backend/alerts.py",
                 "alert_position_untracked is defined but never called — the untracked "
                 "direction (broker holds a position with no matching internal OPEN row) "
                 "is not actually wired, only its alert function exists")

    if not runner.exists():
        flag(66, "live position/DB reconciliation integrity", "CRITICAL",
             "backend/gate/gate_runner_live.py", "file not found")
    else:
        runner_text = runner.read_text()
        run_start = runner_text.find("def run()")
        gate_check_pos = runner_text.find("get_unreconciled_live_trades()")
        candidates_pos = runner_text.find("get_l3_score_candidates(")
        if gate_check_pos == -1:
            flag(66, "live position/DB reconciliation integrity", "CRITICAL",
                 "backend/gate/gate_runner_live.py",
                 "run() no longer calls get_unreconciled_live_trades() — the UNRECONCILED "
                 "halt is not enforced by the gate itself, only surfaced as a nightly audit "
                 "finding; a day-boundary equity reset or a quietly-restored position could "
                 "release trading with the incident still unresolved")
        elif candidates_pos != -1 and gate_check_pos > candidates_pos:
            flag(66, "live position/DB reconciliation integrity", "CRITICAL",
                 "backend/gate/gate_runner_live.py",
                 "get_unreconciled_live_trades() is called after candidate evaluation has "
                 "already started — the halt must precede it, not follow it")
        elif run_start != -1 and gate_check_pos < run_start:
            flag(66, "live position/DB reconciliation integrity", "CRITICAL",
                 "backend/gate/gate_runner_live.py",
                 "get_unreconciled_live_trades() reference found outside run() — "
                 "verify the halt is actually enforced inside the gate's entry point")

    db = REPO / "data/apex.db"
    if not require_data_file(66, "live position/DB reconciliation integrity", db):
        return
    # A database it cannot read must not read as "no UNRECONCILED positions" (order 12-05 item 6b, R175's form;
    # until 2026-12-07 `except sqlite3.Error: return` gave no finding). live_trades cannot legitimately be missing,
    # so no case is harmless here: every error is flagged at this check's own severity with its text.
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute("""
                SELECT ticker, timestamp, entry_price, qty, exit_reason
                FROM live_trades WHERE outcome = 'UNRECONCILED'
            """).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        flag(66, "live position/DB reconciliation integrity", "CRITICAL",
             "data/apex.db:live_trades",
             f"did not evaluate: live_trades unreadable ({type(e).__name__}: {e}); "
             "UNRECONCILED positions are unknown, not absent")
        return

    for ticker, ts, entry_price, qty, note in rows:
        flag(66, "live position/DB reconciliation integrity", "CRITICAL",
             "data/apex.db:live_trades",
             f"{ticker} (opened {ts}, entry ${entry_price:.2f} x {qty:g}) is UNRECONCILED — "
             f"{note}")


# ── CHECK 80 — L5 POSITIONING PCR channel under per-ticker P25 (demo-first) ───

_C80_BUILD_TS   = "2026-09-17"   # first demo rows carrying threshold_mode
_C80_BASE_SINCE = "2026-05-21"   # collector series start; the decision's measurement window
_C80_MIN_ROWS   = 100            # rate read needs this many per_ticker_p25 ticker-days (rows until 2026-12-12)
_C80_GATE_MIN   = 20             # backend.config.GATE_INTERVAL; the audit runs without backend imports


def _c80_closed_sessions(since: str) -> list[str]:
    """NYSE sessions from since through the last one whose window has closed (16:40 ET).

    CHECK 80's coverage list (2026-10-04): it iterated the days that had demo
    rows, so a session with none — backend down all day, or every cycle quiet
    — was dropped instead of counted as 0/N, and raised the trailing mean.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    import pandas_market_calendars as mcal
    today = datetime.now(ZoneInfo("America/New_York")).date()
    sched = mcal.get_calendar("NYSE").schedule(start_date=since, end_date=today)
    return [d for d in sched.index.strftime("%Y-%m-%d") if d != _c82_open_day()]


def _c80_session_coverage(cycles: dict[str, list[str]]) -> list[tuple[str, int, int]]:
    """(date, cycles written, cycles expected) per NYSE session in cycles' keys.

    cycles is audit.gate_cycles.cycle_starts(): one entry per cycle_started_at
    (2026-10-01; distinct row minutes before, which counted a cycle straddling a
    minute twice). Expected = grid slots in the calendar session at the phase the
    scheduler ran (19 or 20 on a full day, ~10 on an early close). Dates the
    calendar does not know as sessions are dropped (CHECK 77's business).
    """
    if not cycles:
        return []
    import pandas_market_calendars as mcal

    from audit.gate_cycles import expected_cycles
    days = sorted(cycles)
    sched = mcal.get_calendar("NYSE").schedule(start_date=days[0], end_date=days[-1])
    out = []
    for d in days:
        if d not in sched.index.strftime("%Y-%m-%d"):
            continue
        row = sched.loc[d]
        out.append((d, len(cycles[d]), expected_cycles(row["market_open"].to_pydatetime(),
                                                       row["market_close"].to_pydatetime(),
                                                       cycles[d], _C80_GATE_MIN)))
    return out
_C80_MIN_PASSES = 30             # composition read needs this many PCR passes


def _c80_demo_mode() -> str | None:
    """The leading mode demo's config file gives, or None when the file does not say (its absence is reported by the
    demo-config readers; the read then stays open)."""
    import json
    try:
        return json.loads((REPO / "data/demo_config.json").read_text()).get("l5_positioning_leading_mode")
    except Exception:
        return None


def _c80_wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return (max(0.0, c - h), min(1.0, c + h))


def check80() -> None:
    """
    CHECK 80 — L5 POSITIONING PCR channel under per-ticker P25, read on demo.

    The 2026-09-17 decision replaced the pooled scalar (pc < 0.85, a ticker
    fixed effect) with a partial-pooled per-ticker P25 (pcr_baseline.py) and
    predicted two things at the gate: the PCR-channel pass rate roughly halves
    (demo 23.6% → ~12.4% on the rows the decision could score), and the
    *composition* of passing rows rotates — names whose own P25 sits above
    0.85 (JNJ/LLY class, structurally blocked before) start passing on their
    within-ticker-bullish days, and names whose median sits far below 0.85
    (OXY/EOG class, structurally always passing before) stop passing on
    ordinary days. The options group (PCR ∪ UC) is predicted flat and is not an
    observable here: -1 pp at n≈1,000 cannot fail. The composition change is
    the actual prediction, so it is the thing measured.

    Reads demo_gate_history.l5_positioning_checks JSON. Rows written before the
    build (no threshold_mode key) since 2026-05-21 are the baseline; rows with
    threshold_mode = per_ticker_p25 are the treatment. Ticker classes come
    from lock4_pcr_history (own P25 > 0.85 = "blocked under 0.85"; median <
    0.85 = "open under 0.85").

    Findings:
      INFO     always while the read is accumulating or clean — the numbers are
               the point; a ✓ row would hide them. Finite-life: retire or
               re-scope at the promote decision (CHECKS.md).
      WARNING  any pooled_scalar_fallback row on demo (baseline table was empty
               in the serving process — the fallback is logged per hit and this
               is its rate consumer);
               rate CI does not exclude the baseline rate at n ≥ 100 (the
               estimator is not delivering the measured change);
               rate < 5% at n ≥ 100 (channel dead, not rotated);
               blocked-class names hold ≥ 10% of evaluations but 0 of ≥ 30
               passes (composition did not rotate).
      WARNING  session coverage: the demo gate is a scheduled service from
               2026-09-18 (scripts/market_window.sh); the treatment rows arrive
               only while it runs. Cycles actually written per NYSE session since
               the build are counted against the session's length / GATE_INTERVAL
               (the calendar, so a half-day expects fewer); every closed calendar
               session is listed, one with no cycles as 0/N (2026-10-04). From
               GATE_CYCLES_FROM quiet cycles count (audit/gate_cycles.py);
               before it they do not, so older sessions read low. WARNING when the
               trailing three sessions average under 50% coverage — the ETA is
               then a projection from a rate the schedule is not delivering.
               Today joins after 16:40 ET (_c82_open_day), so the 16:33 ET
               run reads the sessions before it. Deferring the open day is a
               ruled trade-off (Niclas, 2026-10-07), not the 10-03 run-day
               defect: coverage is a completion count, and CHECK 85 defers the
               same way, so no coverage check reads a session until the next
               day's audit. Same-day failures stay covered by event readers:
               CHECK 82 (launcher interruptions) and the cycle watch (a missed
               slot leaves job_runs stale). What neither sees is a cycle that
               runs but whose gate_cycles write fails; by design that only logs
               a warning and trading continues (backend/gate/cycle.py), so the
               gap is a reporting defect, not a trading one, and the next
               day's read is proportionate. A pro-rated read of today would add
               complexity and false-alarm risk to catch something that costs
               nothing until then.
    CLOSED while demo's config gives another mode (2026-12-22, R218: demo is back on the pooled limit): no new
    treatment rows arrive, so the rate and composition verdicts would stand at their last value every night. The
    line then says so, INFO, with the final numbers and the session coverage, whose own WARNING stays. A config
    back on per_ticker_p25 opens the read again.
    SKIPPED without apex.db.
    """
    import json
    name = "L5 POSITIONING PCR channel under per-ticker P25 (demo)"
    db   = REPO / "data/apex.db"
    if not require_data_file(80, name, db):
        return
    try:
        conn = sqlite3.connect(db)
        from audit.gate_cycles import cycle_starts
        starts = cycle_starts(conn, "demo_gate_history", _C80_BUILD_TS, actionable=True)
        rows = conn.execute(
            "SELECT timestamp, ticker, l5_positioning_checks FROM demo_gate_history "
            "WHERE timestamp >= ? AND l5_positioning_checks LIKE '%pc_ratio%' ORDER BY timestamp",
            (_C80_BASE_SINCE,),
        ).fetchall()
        hist = conn.execute(
            "SELECT ticker, pcr FROM lock4_pcr_history WHERE is_dislocation = 0"
        ).fetchall()
        conn.close()
    except Exception as e:
        flag(80, name, "WARNING", "data/apex.db:demo_gate_history", f"could not query: {e}")
        return

    by_t: dict = {}
    for t, v in hist:
        by_t.setdefault(t, []).append(v)
    blocked = {t for t, xs in by_t.items() if sorted(xs)[len(xs) // 4] > 0.85}
    opened  = {t for t, xs in by_t.items() if sorted(xs)[len(xs) // 2] < 0.85}

    # The unit is each ticker-day's first evaluation (2026-12-12, CHECK 36's 12-09 form, 12-12 order item 0): a ticker
    # that fails L5 is evaluated again every cycle and one that passes moves on, so a rate over rows reads low
    # (demo per_ticker_p25 on 12-11: 60/1032 rows = 5.8 %, under the 5 % WARNING line's neighbourhood, while CHECK 36
    # read 9/33 ticker-days = 27 %). Rows stay beside the ticker-days on the line; the fallback count stays in rows,
    # since each fallback row is a hit of the logged fallback.
    base, post, fallback, seen_day = [], [], 0, set()
    rows_base = rows_post = pass_base = pass_post = 0
    for ts, ticker, blob in rows:
        try:
            pcr = json.loads(blob).get("put_call_ratio") or {}
        except Exception:
            continue
        if "pc_ratio" not in pcr:
            continue
        m = pcr.get("threshold_mode")
        if m == "pooled_scalar_fallback":
            fallback += 1
            continue
        passed = bool(pcr.get("pass"))
        if m is None:
            rows_base += 1; pass_base += passed
        elif m == "per_ticker_p25":
            rows_post += 1; pass_post += passed
        key = (ticker, str(ts)[:10])
        if key in seen_day:
            continue
        seen_day.add(key)
        if m is None:
            base.append((ticker, passed))
        elif m == "per_ticker_p25":
            post.append((ticker, passed))

    mode = _c80_demo_mode()
    closed = mode is not None and mode != "per_ticker_p25"
    if fallback and not closed:
        flag(80, name, "WARNING", "backend/gate/l5_positioning.py:_check_put_call_ratio",
             f"{fallback} demo L5 POSITIONING row(s) since {_C80_BUILD_TS} used pooled_scalar_fallback — "
             f"the PCR baseline table was empty in the serving process; per_ticker_p25 was configured "
             f"and not delivered.")

    nb, kb = len(base), sum(1 for _, p in base if p)
    n,  k  = len(post), sum(1 for _, p in post if p)
    rb = kb / nb if nb else 0.0
    r  = k / n if n else 0.0
    lo, hi = _c80_wilson(k, n)

    def _share(sample, cls):
        return sum(1 for t, _ in sample if t in cls) / len(sample) if sample else 0.0

    ev_blocked   = _share(post, blocked)
    ps_blocked   = _share([x for x in post if x[1]], blocked)
    ps_opened    = _share([x for x in post if x[1]], opened)
    ev_opened    = _share(post, opened)
    base_ps_open = _share([x for x in base if x[1]], opened)

    try:
        sessions = _c80_closed_sessions(_C80_BUILD_TS)
    except Exception as e:
        flag(80, name, "WARNING", "audit/checks_gate.py:_c80_closed_sessions", f"calendar unavailable: {e}")
        sessions = []
    coverage = _c80_session_coverage({d: starts.get(d, []) for d in sessions})
    if coverage:
        cov_txt = ", ".join(f"{d[5:]} {c}/{e}" for d, c, e in coverage[-5:])
        trailing = [c / e for _, c, e in coverage[-3:] if e]
        cov_mean = sum(trailing) / len(trailing) if trailing else 0.0
        cov_line = (f"Session coverage since build (cycles written / expected at {_C80_GATE_MIN}m): "
                    f"{cov_txt}; trailing-3 mean {cov_mean:.0%}. ")
        if len(trailing) >= 3 and cov_mean < 0.5:
            flag(80, name, "WARNING", "scripts/market_window.sh",
                 f"demo gate coverage {cov_mean:.0%} over the last three sessions — the scheduled "
                 f"window is not serving the market day; the CHECK 80 ETA is a projection from a "
                 f"rate that is not arriving. {cov_line}")
    else:
        cov_line = "Session coverage since build: no sessions yet. "

    summary = (
        cov_line
        + f"baseline (0.85, demo since {_C80_BASE_SINCE}): {kb}/{nb} PCR passes = {rb:.1%} of ticker-days "
        f"(rows {pass_base}/{rows_base}). "
        f"per_ticker_p25: {k}/{n} = {r:.1%} [{lo:.1%}, {hi:.1%}] of ticker-days, first evaluation of each day "
        f"(rows {pass_post}/{rows_post}). "
        f"Composition of passes — blocked-under-0.85 names: {ps_blocked:.0%} of passes vs "
        f"{ev_blocked:.0%} of evaluations (baseline 0% by construction); "
        f"open-under-0.85 names: {ps_opened:.0%} of passes vs {ev_opened:.0%} of evaluations "
        f"(baseline {base_ps_open:.0%} of passes)."
    )

    if closed:
        nothing_to_judge(80, name, "data/demo_config.json",
                         f"read closed: demo's leading mode is {mode}, so no per_ticker_p25 rows arrive. Final numbers: {summary}")
        return

    if n < _C80_MIN_ROWS:
        flag(80, name, "INFO", "data/apex.db:demo_gate_history",
             f"accumulating — {n}/{_C80_MIN_ROWS} per_ticker_p25 ticker-days for the rate read, "
             f"{k}/{_C80_MIN_PASSES} passes for the composition read. {summary}")
        return

    problems = []
    if lo <= rb <= hi:
        problems.append(f"rate CI includes the baseline {rb:.1%} — the estimator is not delivering the measured change")
    if r < 0.05:
        problems.append(f"rate {r:.1%} < 5% — channel dead, not rotated")
    if k >= _C80_MIN_PASSES and ev_blocked >= 0.10 and ps_blocked == 0:
        problems.append(f"blocked-class names are {ev_blocked:.0%} of evaluations and 0 of {k} passes — composition did not rotate")
    if problems:
        flag(80, name, "WARNING", "backend/gate/pcr_baseline.py",
             "; ".join(problems) + ". " + summary)
    else:
        flag(80, name, "INFO", "data/apex.db:demo_gate_history", summary)


# ── CHECK 81 — L6 REVIEW fail-closed (API unavailable) is an event ───────────
_C81_EVENT_DAYS = 2    # WARNING window: the audit reads after the close, so "today or yesterday"
_C81_TALLY_DAYS = 30   # standing INFO tally


def _l5_recovered_after(db, unavailable_prefix: str, since: str) -> tuple[str | None, str | None]:
    """
    Timestamp of the first successful L6 REVIEW answer after the most recent
    fail-closed row in the event window, or None if there has not been one.

    "Successful" = a row that reached L6 REVIEW (l5_positioning_pass = 1) whose
    decision_reason is present and does not carry the unavailable prefix —
    i.e. Claude answered, whatever the verdict. Read across both tables,
    because the two runners share one API key and either one recovering
    proves the key works.

    Returns (timestamp or None, read error or None). Since 2026-12-07 (6b) a failed read is returned as its cause,
    not as None, which the caller read as "no recovery; restore the API": an instruction from a cause never read.
    Only sqlite3 errors are caught; anything else raises.
    """
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        last_fail = None
        for t in ("live_gate_history", "demo_gate_history"):
            r = conn.execute(
                f"SELECT max(timestamp) FROM {t} WHERE timestamp >= ? AND decision_reason LIKE ?",
                (since, unavailable_prefix + "%")).fetchone()[0]
            if r and (last_fail is None or r > last_fail):
                last_fail = r
        if last_fail is None:
            conn.close()
            return None, None
        first_ok = None
        for t in ("live_gate_history", "demo_gate_history"):
            r = conn.execute(
                f"SELECT min(timestamp) FROM {t} WHERE timestamp > ? AND l5_positioning_pass = 1 "
                f"AND decision_reason IS NOT NULL AND decision_reason NOT LIKE ?",
                (last_fail, unavailable_prefix + "%")).fetchone()[0]
            if r and (first_ok is None or r < first_ok):
                first_ok = r
        conn.close()
        return first_ok, None
    except sqlite3.Error as e:
        return None, f"{type(e).__name__}: {e}"


def check81(today: date | None = None) -> None:
    """
    CHECK 81 — L6 REVIEW fail-closed (API unavailable) is an event, not a HOLD.

    Lost candidates only (R124 a, 2026-11-21): a prefixed row counts as a lost candidate only when L6 REVIEW was
    its stop (stop_code L6 unavailable; on a row without stop_code, its lock code). Pre-rotation
    candidates run L3–L6 past a failed L1 rule (lock labels phase 4a M5), so a fail-closed L6 call can sit on a row
    an earlier rule already stopped: on 2026-11-17 six SPG rows stopped by L1's exit cooloff on a win were counted
    here as lost. Those are reported apart, as INFO: an Anthropic call spent, no candidate lost.

    l6_review._fail_closed returns HOLD with reason
    `anthropic_unavailable: <cause>` (cause ∈ credit_exhausted, auth,
    rate_limit, connection, no_api_key, <ExceptionClass>, and since 2026-12-25
    `reply_unusable <error>`: Claude answered and the answer could not be used) and, since
    2026-09-18, that string is persisted into decision_reason on both gate
    tables. A candidate that reached L6 REVIEW and was rejected this way was a
    candidate lost to infrastructure, not to Claude's judgement — on
    2026-09-18 live lost ANET (15:37) and AMD (16:57), both LD=✓, under credit
    exhaustion, and the only fingerprint was decision_reason IS NULL.

    Keyed on the persisted value (L5_UNAVAILABLE_PREFIX), never on nullness:
    NULL is what a pre-2026-09-18 row looks like and what a *different*
    future L3 failure with its own real cause might look like. Pre-fix rows
    are not counted; two are known (live 2026-09-18, ANET/AMD).

    Findings:
      WARNING   any prefixed row in the trailing _C81_EVENT_DAYS days, either
                table: an event, so it stops once the API is back (levelling a
                standing count would make it wallpaper). Live rows named
                first: that is where a real candidate was lost. CRITICAL until
                2026-12-30: what is lost is a purchase, never money, and the
                app mails the first such answer of a day itself.
      INFO      trailing _C81_TALLY_DAYS-day tally by cause when non-zero and
                outside the event window.
    SKIPPED without apex.db.
    """
    from datetime import timedelta
    from backend.gate.l6_review import REPLY_UNUSABLE
    from backend.gate.lock_codes import stop_code
    from backend.gate.types import L5_UNAVAILABLE_PREFIX
    name = "L6 REVIEW fail-closed (API unavailable)"
    db   = REPO / "data/apex.db"
    if not require_data_file(81, name, db):
        return
    today = today or date.today()
    since_event = (today - timedelta(days=_C81_EVENT_DAYS - 1)).isoformat()
    since_tally = (today - timedelta(days=_C81_TALLY_DAYS)).isoformat()
    q = ("SELECT date(timestamp), ticker, decision_reason, stop_code, gate_decision FROM {t} "
         "WHERE timestamp >= ? AND decision_reason LIKE ? ORDER BY timestamp")
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        stored = {t: conn.execute(q.format(t=t), (since_tally, L5_UNAVAILABLE_PREFIX + "%")).fetchall()
                  for t in ("live_gate_history", "demo_gate_history")}
        conn.close()
    except sqlite3.Error as e:
        flag(81, name, "WARNING", "data/apex.db:live_gate_history",
             f"did not evaluate: {type(e).__name__}: {e}; fail-closed L6 REVIEW rows are unknown, not absent")
        return

    l6_stops = {stop_code(6, "unavailable"), stop_code(6, "unavailable_inferred")}

    def _l6_was_the_stop(sc, gd) -> bool:
        if sc:
            return sc in l6_stops
        return bool(gd) and gd.startswith("FILTERED_L6")   # no stop_code: read the lock code (migrated 2026-10-31)

    def _cause(r: str) -> str:
        return r.split(":", 1)[1].strip() if ":" in r else "unspecified"

    rows    = {t: [r[:3] for r in rs if _l6_was_the_stop(r[3], r[4])] for t, rs in stored.items()}
    earlier = {t: [r for r in rs if not _l6_was_the_stop(r[3], r[4]) and r[0] >= since_event]
               for t, rs in stored.items()}
    n_earlier = sum(len(v) for v in earlier.values())
    if n_earlier:
        flag(81, name, "INFO", "backend/gate/gate_runner_live.py:pre-rotation",
             f"{n_earlier} fail-closed L6 REVIEW call(s) in the last {_C81_EVENT_DAYS} days on rows an earlier rule "
             f"had already stopped (no candidate lost; an Anthropic call spent; pre-rotation runs L3–L6 past L1, "
             f"phase 4a M5): " + "; ".join(
                 f"{t.split('_')[0]}: " + ", ".join(f"{d[5:]} {tk} {sc}" for d, tk, _, sc, _ in v)
                 for t, v in earlier.items() if v) + ".")

    event = {t: [r for r in rs if r[0] >= since_event] for t, rs in rows.items()}
    n_event = sum(len(v) for v in event.values())
    if n_event:
        parts = []
        for t in ("live_gate_history", "demo_gate_history"):
            if event[t]:
                parts.append(f"{t.split('_')[0]}: " + ", ".join(
                    f"{d[5:]} {tk} ({_cause(r)})" for d, tk, r in event[t]))
        # Remediation must be conditional on whether the outage is still open.
        # 2026-09-21: seven fail-closed rows (credit_exhausted) between 14:55 and
        # 17:34 UTC, then L6 REVIEW answered normally from 17:57 on — the 09-22 mail
        # still said "restore the API", i.e. told a reader to act on a condition
        # that had cleared three hours before the rows were even written. A
        # recovery is a later row that reached L6 REVIEW and was NOT fail-closed.
        recovered_at, probe_error = _l5_recovered_after(db, L5_UNAVAILABLE_PREFIX, since_event)
        if probe_error:
            tail = (f" Whether L6 REVIEW has recovered could not be read ({probe_error}); read the latest gate rows "
                    f"before acting.")
        elif recovered_at:
            tail = (f" L6 REVIEW has answered normally since {recovered_at} — the outage is closed; "
                    f"no action, but these candidates were rejected by the failure, not on merit.")
        elif all(_cause(r).startswith(REPLY_UNUSABLE) for rs in event.values() for _, _, r in rs):
            tail = " Claude answered each time and no reply could be used: read them in the backend log (\"reply not usable\", head and tail), then the prompt."
        else:
            tail = " No successful L6 REVIEW call since; restore the API (top up / key / network) before the next session."
        flag(81, name, "WARNING", "backend/gate/l6_review.py:_fail_closed",
             f"{n_event} L6 REVIEW fail-closed row(s) in the last {_C81_EVENT_DAYS} days — candidates "
             f"that cleared L5 POSITIONING were rejected because the Anthropic call failed or its reply could not be used, not by Claude's decision. "
             + "; ".join(parts) + "." + tail)
        return

    n_tally = sum(len(v) for v in rows.values())
    if n_tally:
        causes: dict = {}
        for rs in rows.values():
            for _, _, r in rs:
                causes[_cause(r)] = causes.get(_cause(r), 0) + 1
        flag(81, name, "INFO", "data/apex.db:live_gate_history",
             f"{n_tally} fail-closed row(s) in the last {_C81_TALLY_DAYS} days, none in the last "
             f"{_C81_EVENT_DAYS}: " + ", ".join(f"{c} ×{k}" for c, k in sorted(causes.items())))


_C82_SESSIONS = 4            # trailing sessions read, today included from the 09:30 ET open
_C82_SINCE    = "2026-09-18"  # first scheduled window day; earlier sessions had no task to fire
_C82_WATCH_SINCE = "2026-10-05"  # first session of the cycle-watch task (scripts/cycle_watch.py)


_C82_ACKS = "audit/window_restart_acks.tsv"   # written by scripts/ack_window_restart.py


def _c82_acks() -> dict[tuple[str, str], str]:
    """{(date, HH:MM:SS of the `ended before window close` line): reason} from the acknowledgment register.

    2026-12-17 (Niclas: "check 82 måste kunna acceptera en omstart utan att bli arg … En info markör kan sättas i
    efterhand när avbrottet verifierats som manuellt och då släpper larmet"): a restart made on purpose (a deploy
    mid-window, 12-16 19:29) read CRITICAL for the four trailing sessions and closed the Q-OPS layer gate. A row is
    written only after the interruption is verified as manual, by the script, which refuses a time with no such line
    or no relaunch after it."""
    path = REPO / _C82_ACKS
    if not path.exists():
        return {}
    out = {}
    for ln in path.read_text(errors="replace").splitlines()[1:]:
        cols = ln.split("\t")
        if len(cols) >= 3 and cols[0] and cols[1]:
            out[(cols[0], cols[1])] = cols[2]
    return out


def _c82_session_dates(n: int) -> list[str]:
    """Last n NYSE session dates, today included from 09:30 ET.

    Until 2026-10-03 today joined only after 16:40 ET — and the check's one
    scheduled run is publish_audit_state at 16:33 ET, so it never read the day
    it ran on: 10-02's 18:09 CEST outage was evaluated at 16:34 ET that day and
    found nothing, first reportable at the next session's audit. n went 3 → 4
    so the three prior sessions stay read alongside today.
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    import pandas_market_calendars as mcal
    now_et = datetime.now(ZoneInfo("America/New_York"))
    end = now_et.date() if now_et.strftime("%H%M") >= "0930" else now_et.date() - timedelta(days=1)
    sched = mcal.get_calendar("NYSE").schedule(start_date=end - timedelta(days=14), end_date=end)
    return list(sched.index.strftime("%Y-%m-%d"))[-n:]


def _c82_open_day() -> str | None:
    """Today's date (ET) while its window is still open (before 16:40 ET), else None."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now_et = datetime.now(ZoneInfo("America/New_York"))
    return now_et.date().isoformat() if now_et.strftime("%H%M") < "1640" else None


def check82() -> None:
    """
    CHECK 82 — Market window interrupted (launcher self-log read at event severity).

    2026-09-18, first scheduled window day: the serving process died at 13:53
    ET on a host restart and nothing said so — CHECK 80 counted 13/19 cycles at
    INFO, eod_window.sh's `ss` point-probe at 16:10 ET saw a free port and
    could not tell "never bound" from "bound and vanished", and the market log
    held a `starting uvicorn` line with no `exit`. The launcher had no
    recovery from any interruption (raw note 2026-09-19).

    Since 2026-09-21 market_window.sh watches its child and writes
    `ended before window close (uvicorn exited rc=N | signal X)` and exits 1,
    and the next 5-min repeat of the task's 14:20 trigger relaunches it
    (2026-10-03; until then the design relied on RestartOnFailure, which
    measurably never fires on a non-zero exit — 10-02 lost 3 h 51 m to it); a
    host reboot is covered by a LogonTrigger. This check reads those lines — the persisted cause — for
    the trailing _C82_SESSIONS sessions, today included from the open (while
    its window is still open, a start without an `exit` is the running
    instance, not a finding):

      WARNING   `ended before window close` on any session (an interruption
                happened — the INFO relaunch line says whether recovery ran)
      INFO      the same line acknowledged in audit/window_restart_acks.tsv
                (verified manual restart, 2026-12-17) and a start after it
      WARNING   `starting uvicorn` with no `exit` on a *past* session — the
                wrapper was killed without a signal (host reboot / WSL
                teardown) and did not get to write its own line
      WARNING   no market_window_<date>.log on a session day — the task never
                fired (machine off all day, task unregistered)
      WARNING   `window closed (ET now HHMM)` with HHMM < 1640 — the hold ended
                early (2026-09-21: blind sleep on a fast monotonic clock)
      INFO      more than one `starting uvicorn` in a day — the relaunch path
                ran; the count is the recovery working
      WARNING   a closed session (from 2026-10-05) with no cycle_watch_<date>.log
                line — the off-process cycle watch did not run in market hours,
                so a dead or hung backend that day had no same-day alert
      Each WARNING is an event: INFO from its fourth day (event_level, 2026-12-30).
    SKIPPED without apex.db (the audit's local-environment marker; logs/ is
    not in CI's checkout and its absence there is not a finding).
    """
    name = "Market window interrupted"
    if not require_data_file(82, name, REPO / "data/apex.db"):
        return
    try:
        sessions = _c82_session_dates(_C82_SESSIONS)
    except Exception as e:
        flag(82, name, "WARNING", "audit/checks_gate.py:_c82_session_dates", f"calendar unavailable: {e}")
        return
    open_day = _c82_open_day()
    acks = _c82_acks()
    for d in sessions:
        if d < _C82_SINCE:
            continue
        log = REPO / "logs" / f"market_window_{d}.log"
        if not log.exists():
            flag(82, name, event_level(d), "scripts/windows/APEX-market-window.xml",
                 f"{d}: no market_window log — the scheduled task never fired on a session day "
                 f"(machine off all day, or task unregistered); eod_window.sh was the only cover")
            continue
        lines = [ln for ln in log.read_text(errors="replace").splitlines() if " | " in ln]
        starts = [ln for ln in lines if "| starting uvicorn" in ln]
        early  = [ln for ln in lines if "| ended before window close" in ln]
        exits  = [ln for ln in lines if ln.endswith("| exit")]
        closed = [ln for ln in lines if "| window closed" in ln]
        # 2026-09-21: `window closed` at 16:17 ET — the wrapper's blind sleep ended
        # 23 min early (WSL2 monotonic clock fast after a host sleep); collect_pcr
        # 16:30 and the 16:33 audit never fired. The line now carries the ET clock.
        for ln in closed:
            m = re.search(r"window closed \(ET now (\d{4})\)", ln)
            if m and int(m.group(1)) < 1640:
                flag(82, name, event_level(d), "scripts/market_window.sh",
                     f"{d}: window closed at ET {m.group(1)}, before 16:40 — the EOD jobs after that "
                     f"clock time (collect_pcr 16:30, publish_audit_state 16:33) did not run in this "
                     f"process; check the eod_window log for a takeover and the same-day catch-ups")
        for ln in early:
            t_end = ln.split(" | ")[0][11:19]
            relaunched = any(st.split(" | ")[0][11:19] > t_end for st in starts)
            reason = acks.get((d, t_end))
            if reason is not None and relaunched:
                flag(82, name, "INFO", _C82_ACKS,
                     f"{d}: {ln.split(' | ', 1)[1]} — acknowledged as a manual restart ({reason}); relaunched")
                continue
            flag(82, name, event_level(d), "scripts/market_window.sh",
                 f"{d}: {ln.split(' | ', 1)[1]} — the serving process was lost mid-window"
                 + (f"; relaunched ({len(starts)} starts)" if len(starts) > 1 else "; no relaunch logged")
                 + ("; acknowledged, but no relaunch followed, so the window was lost" if reason is not None else ""))
        if starts and not exits and not early and d != open_day:
            flag(82, name, event_level(d), "scripts/market_window.sh",
                 f"{d}: `starting uvicorn` at {starts[-1].split(' | ')[0][11:]} with no `exit` line — "
                 f"the wrapper was killed without a signal (host reboot / WSL teardown); "
                 f"cycles that day are partial (CHECK 80 coverage line)")
        if len(starts) > 1 and not early:
            flag(82, name, "INFO", "scripts/market_window.sh",
                 f"{d}: {len(starts)} `starting uvicorn` lines — relaunch path ran")
    for d in sessions:
        if d < _C82_WATCH_SINCE or d == open_day:
            continue
        watch = REPO / "logs" / f"cycle_watch_{d}.log"
        if not (watch.exists() and " | " in watch.read_text(errors="replace")):
            flag(82, name, event_level(d), "scripts/windows/APEX-cycle-watch.xml",
                 f"{d}: no cycle_watch log line — the cycle watch did not run in market hours "
                 f"(task unregistered or failing, or the PC was off); a dead or hung backend "
                 f"that session had no same-day alert")


_C96_FIRST = [815, 830]   # ET window for the session's first start (lists: the registry pins JSON lists)


def check96() -> None:
    """
    CHECK 96 — Market window opened at 08:15 ET.

    Measured 2026-11-05 (vault raw/notes/2026-11/2026-11-02-apex-saturday-scopes-11-07.md § 5): Windows Task
    Scheduler fires at local wall-clock time on the digits a task was registered with, whatever offset its
    StartBoundary shows. In the EU/US DST-mismatch week 10-26..10-30 the backend therefore started 09:20 ET instead
    of 08:20, the pre-open hour (eod_regime 08:30, the 08:45 watcher) was lost, and nothing read the launch time: the
    10-19 probe had read NextRunTime, a registration, not a firing. Since 2026-11-07 one trigger repeats every 5 min
    from 13:15 local and the guard takes the first repeat at 08:15 ET in every regime. This check reads the firing:
    the first `starting uvicorn … ET now HHMM` of each of the trailing _C82_SESSIONS sessions.
      WARNING  first start outside 08:15–08:30 ET (a late trigger, a machine off at the open, or a regime the
               trigger does not cover; next real control: the spring mismatch 2027-03-15..03-26)
    A day without a log or without a start is CHECK 82's. SKIPPED without apex.db (host-only, logs/).
    """
    name = "Market window opened at 08:15 ET"
    if not require_data_file(96, name, REPO / "data/apex.db"):
        return
    try:
        sessions = _c82_session_dates(_C82_SESSIONS)
    except Exception as e:
        flag(96, name, "WARNING", "audit/checks_gate.py:_c82_session_dates", f"calendar unavailable: {e}")
        return
    for d in sessions:
        log = REPO / "logs" / f"market_window_{d}.log"
        if not log.exists():
            continue
        first = next((m for ln in log.read_text(errors="replace").splitlines()
                      if (m := re.search(r"\| starting uvicorn .*ET now (\d{4})", ln))), None)
        if first is None:
            continue
        hm = int(first.group(1))
        if not _C96_FIRST[0] <= hm <= _C96_FIRST[1]:
            flag(96, name, "WARNING", "scripts/windows/APEX-market-window.xml",
                 f"{d}: first start at ET {hm:04d}, outside 08:15–08:30 — the pre-open hour (eod_regime 08:30, the "
                 f"08:45 watcher) ran late or not at all; read the task's trigger against the day's DST regime")


_C97_CYCLES = 3   # missed exit cycles before an open demo trade counts as unwatched


def check97(now=None) -> None:
    """
    CHECK 97 — Demo exit checks kept up (2026-11-07, the rate count beside the demo exit catch-up; vault scope
    raw/notes/2026-10/2026-10-31-apex-saturday-scopes.md § 1, options (a) + (c)).

    A skipped exit check cannot fire a stop: 10-12 (yfinance "no price data", 6 tickers, 2 cycles) and 10-22 (a DNS
    outage, every demo position about 21 cycles, about 2.5 h). wallet.check_exits stamps trades.exits_checked_at only
    when it evaluated the trade with a price, and the next check walks the gap's 5-minute bars (wallet._catch_up).
    This check reads the stamp: on a session day, an open demo trade whose last priced check is more than
    _C97_CYCLES exit cycles older than the session's last (or the current) check time is WARNING, naming when its
    checks stopped. A trade opened after that horizon is skipped. Before the first priced check after the build the
    stamp is NULL and reads "never stamped". SKIPPED without apex.db; silent on a non-session day.
    """
    from datetime import datetime, timedelta, timezone

    from backend.config import EXIT_CHECK_INTERVAL
    from backend.scheduler import _nyse_session_bounds
    name = "Demo exit checks kept up"
    db = REPO / "data/apex.db"
    if not require_data_file(97, name, db):
        return
    now = now or datetime.now(timezone.utc)
    from zoneinfo import ZoneInfo
    bounds = _nyse_session_bounds(now.astimezone(ZoneInfo("America/New_York")).date().isoformat())
    if bounds is None:
        nothing_to_judge(97, name, "audit/checks_gate.py:_nyse_session_bounds", "not a session day")
        return
    s_open, s_close = (b.astimezone(timezone.utc) for b in bounds)
    horizon = min(now, s_close) - timedelta(minutes=_C97_CYCLES * EXIT_CHECK_INTERVAL)
    if horizon <= s_open:
        nothing_to_judge(97, name, "audit/checks_gate.py", "too early in the session for the exit-check horizon")
        return
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(trades)")}
        if "exits_checked_at" not in cols:
            flag(97, name, "WARNING", "data/apex.db:trades", "trades.exits_checked_at missing — the exit check's "
                 "stamp is not written here (database not migrated by init_db)")
            return
        rows = conn.execute("SELECT id, ticker, timestamp, exits_checked_at FROM trades WHERE outcome = 'OPEN'").fetchall()
    finally:
        conn.close()
    for tid, ticker, opened, checked in rows:
        if datetime.fromisoformat(opened).astimezone(timezone.utc) > horizon:
            continue
        if checked is None or datetime.fromisoformat(checked) < horizon:
            flag(97, name, "WARNING", f"data/apex.db:trades:{tid}",
                 f"demo {ticker}: no exit check with a price since {checked or 'never stamped'} — more than "
                 f"{_C97_CYCLES} cycles before {min(now, s_close).isoformat(timespec='minutes')}; a stop could not "
                 f"fire meanwhile (the next priced check walks the gap's 5-minute bars)")


_C83_DAYS      = 3    # trailing days read
_C83_MIN_GAP   = 15   # minutes; two cycle starts closer than this cannot be one 20-min scheduler


def check83() -> None:
    """
    CHECK 83 — Two schedulers on one book (off-phase gate cycles).

    2026-09-21: a --reload dev backend on :8001, started "for viewing" beside
    the scheduled window on :8000, ran its own scheduler — every instance did —
    and placed three live bracket orders (MU 19:57 CEST, QCOM and ANET 20:57)
    from cycles at :57, three minutes after the window's :54 cycles. Nothing
    read the second phase; the DB just had more rows. Fixed at source (main.py:
    exclusive flock on data/scheduler.lock, APEX_NO_SCHEDULER=1), this check
    reads the fingerprint: within one day, two gate cycle start-minutes closer
    than _C83_MIN_GAP minutes on either table.

    Cycles come from audit/gate_cycles.cycle_starts (2026-10-04): from
    GATE_CYCLES_FROM, scheduler rows in gate_cycles — a second scheduler whose
    cycles are quiet or halted now leaves a fingerprint, and a manual /gate/run
    (off-phase by nature) does not read as one. Before it, gate rows, which
    only show cycles that wrote a row.

      CRITICAL  any such pair in the trailing _C83_DAYS days, one finding for each table and day, with the two minutes
      INFO      the same day once the ledger holds what was done about it (critical_ledger.acted_on, 2026-12-30)
    SKIPPED without apex.db.
    """
    from datetime import timedelta
    name = "Two schedulers on one book (off-phase gate cycles)"
    db   = REPO / "data/apex.db"
    if not require_data_file(83, name, db):
        return
    since = (date.today() - timedelta(days=_C83_DAYS - 1)).isoformat()
    # A cycle is its cycle_started_at (2026-09-30), one value for every row it writes.
    # Row minutes were the key before: the 09-28 demo cycle that overlapped
    # weekly_research wrote its skips at 15:01 and its evaluations at 15:03 and read
    # as two schedulers. Rows written before the column fall back to their own minute.
    from audit.critical_ledger import acted_on
    from audit.gate_cycles import GATE_CYCLES_FROM, cycle_starts, has_cycle_table
    try:
        conn = sqlite3.connect(db)
        mins, stamped = {}, {}
        recorded_from = GATE_CYCLES_FROM if has_cycle_table(conn) else None
        for t in ("live_gate_history", "demo_gate_history"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}
            mins[t] = [m for day in cycle_starts(conn, t, since).values() for m in day]
            stamped[t] = ({r[0] for r in conn.execute(
                f"SELECT DISTINCT substr(cycle_started_at, 1, 16) FROM {t} "
                f"WHERE timestamp >= ? AND cycle_started_at IS NOT NULL", (since,)).fetchall()}
                if "cycle_started_at" in cols else set())
        conn.close()
    except Exception as e:
        flag(83, name, "WARNING", "data/apex.db:demo_gate_history", f"could not query: {e}")
        return
    # The denominator (2026-10-01): a clean run used to emit nothing, so "nothing
    # flagged" could not be told from "nothing judged". The 09-30 read was the
    # instance — no pair since the rekey had a stamped start on both sides that
    # the old key would have judged differently. Pairs between two stamped
    # starts are the ones the cycle_started_at key actually decides; from the
    # gate_cycles cutover every pair is between recorded starts.
    examined = []
    for t, ms in mins.items():
        hits, n_pairs, n_stamped, n_recorded = [], 0, 0, 0
        for a, b in pairwise(ms):
            if a[:10] != b[:10]:
                continue
            n_pairs += 1
            if recorded_from and a[:10] >= recorded_from:
                n_recorded += 1
            else:
                n_stamped += a in stamped[t] and b in stamped[t]
            gap = (int(b[11:13]) * 60 + int(b[14:16])) - (int(a[11:13]) * 60 + int(a[14:16]))
            if 1 < gap < _C83_MIN_GAP:      # gap 1 = one cycle straddling a minute boundary
                hits.append((a[:10], f"{a[11:]}→{b[11:]} ({gap}m)"))
        for day in sorted({d for d, _ in hits}):
            of = [text for d, text in hits if d == day]
            where = f"backend/main.py:_acquire_scheduler_lock:{t.split('_')[0]}:{day}"
            done = acted_on(83, where)
            flag(83, name, "INFO" if done else "CRITICAL", where,
                 f"{t.split('_')[0]}: {len(of)} off-phase cycle pair(s) on {day} — "
                 f"a second backend instance ran its own scheduler against the same DB: "
                 + "; ".join(of[:6]) + (" …" if len(of) > 6 else "") + (f". Acted on: {done}" if done else ""))
        examined.append(f"{t.split('_')[0]} {n_pairs} pair(s), {n_recorded} from gate_cycles, "
                        f"{n_stamped} between stamped row starts, {len(hits)} off-phase")
    flag(83, name, "INFO", "data/apex.db:live_gate_history",
         f"examined over the last {_C83_DAYS} days: " + "; ".join(examined))


# ── CHECK 84 — L6 REVIEW judges the position count again ─────────────────────

_C84_SINCE = "2026-12-23"   # the first session on the prompt without the count (the backend's start 14:15 that day)
_C84_DAYS  = 3              # trailing days read
# Every way L6 REVIEW has named the count: "9/9 open positions", "7 of 8 max positions", "at the maximum position limit",
# "open_positions (8)". On the 95 judged rows of both books 2026-10-19 to 12-22 it leaves out one mention of a position that is
# no count ("positioning failures") and takes every one that is.
_C84_CITED = re.compile(r"open[_ ]positions?|max(?:imum)?[_ ]positions?(?![_ ]size)|position (?:count|limit|cap)|\d+\s*(?:of|/)\s*\d+\s*(?:max\w*\s*)?positions?", re.I)


def check84(today: date | None = None) -> None:
    """
    CHECK 84 — does L6 REVIEW still judge the position count? The reader of R177 a (Niclas 2026-12-04: "Den blir då
    läsaren som visar om R177 fungerar i praktiken").

    Until 2026-12-23 the prompt told Claude to reject at the position limit, beside L2's overflow rule that lets a high
    enough score past it: overflow entered only in the cycle that filled the book. In the two months before, 13 of
    Claude's 14 rejections in both books gave the count as their reason. The count has left the prompt and the context,
    so a judgement that names it is the model reasoning about a number it was not given, or carrying an old rejection
    forward from the gate history. Per book, on the rows Claude judged from _C84_SINCE, over _C84_DAYS:
      WARNING  a rejection whose reasoning names the count (ticker, its words)
      INFO     how many judgements were read, and the approvals that name it
    Built 2026-09-30 for the stale count Claude read in a cycle (ADI, KLAC and LRCX 09-29: both second entries cited
    "7 of 8"), which was the evidence for the ruling. SKIPPED without apex.db.
    """
    from datetime import timedelta
    from backend.gate.lock_codes import stop_code
    name = "L6 REVIEW judges the position count again"
    db   = REPO / "data/apex.db"
    if not require_data_file(84, name, db):
        return
    today = today or date.today()
    since = max(_C84_SINCE, (today - timedelta(days=_C84_DAYS - 1)).isoformat())
    told: list[str] = []
    for table in ("live_gate_history", "demo_gate_history"):
        book = table.split("_")[0]
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = conn.execute(f"SELECT timestamp, ticker, stop_code, decision_reason FROM {table} WHERE l6_review_pass IS NOT NULL "
                                "AND timestamp >= ? ORDER BY timestamp", (since,)).fetchall()
            conn.close()
        except Exception as e:
            flag(84, name, "WARNING", f"data/apex.db:{table}", f"could not query: {e}")
            continue
        named = [(ts, tk, sc, m) for ts, tk, sc, why in rows if (m := _C84_CITED.search(why or ""))]
        rejected = [(ts, tk, m) for ts, tk, sc, m in named if sc == stop_code(6, "claude")]
        if rejected:
            flag(84, name, "WARNING", "backend/gate/l6_review.py",
                 f"{len(rejected)} {book} rejection(s) since {since} name the position count L2 already decided: "
                 + "; ".join(f"{ts[5:16].replace('T', ' ')}Z {tk} \"{m.group(0)}\"" for ts, tk, m in rejected[:6])
                 + (" …" if len(rejected) > 6 else "") + " — the prompt change did not take, or an old rejection is carried forward")
        told.append(f"{book} {len(rows)} judged, {len(named) - len(rejected)} approval(s) name the count")
    if told:
        flag(84, name, "INFO", "backend/gate/l6_review.py", f"since {since}: " + "; ".join(told))


_C85_SINCE    = "2026-10-02"  # first flagged session (seeded 10-03); earlier days have no flag to reconcile
_C85_SESSIONS = 5
_C85_PARTIAL  = 0.9           # demo cycles/expected below this is a partial session


def check85() -> None:
    """
    CHECK 85 — Session flags reconcile with computed coverage.

    2026-10-02 ran 8/19 cycles (a console close killed the backend at 18:09 CEST,
    nothing relaunched); Niclas, 10-03: mark it in every consumer of the paper
    record with a durable flag, written by something that keeps running when the
    backend is down. scripts/cycle_watch.py writes session_flags (provisional
    when a gate job goes stale, final after the close). The computed definition
    (demo cycles/expected from audit/gate_cycles, as CHECK 80) cannot be
    forgotten but undercounts quiet cycles (no L3 SCORE candidates write no row);
    the stored flag carries the cause but has a writer that can miss. (The
    undercount ends at GATE_CYCLES_FROM, 2026-10-04: audit/gate_cycles.py.) Each
    checks the other, for closed sessions since _C85_SINCE:

      WARNING  ratio < _C85_PARTIAL with no flag — a missed outage (watch not
               running, PC off); before GATE_CYCLES_FROM also the quiet-cycle
               undercount (gate rows only), from it quiet cycles count
      WARNING  a flag on a ratio >= _C85_PARTIAL — the flag is wrong, or the
               outage was short enough to cost under 10% of the session
      WARNING  a flag still provisional on a closed session — the watch's
               post-close run did not happen (finalize by hand)
    SKIPPED without apex.db.
    """
    name = "Session flags reconcile with coverage"
    db = REPO / "data/apex.db"
    if not require_data_file(85, name, db):
        return
    from audit.gate_cycles import GATE_CYCLES_FROM, cycle_starts
    try:
        sessions = [d for d in _c82_session_dates(_C85_SESSIONS) if d >= _C85_SINCE and d != _c82_open_day()]
    except Exception as e:
        flag(85, name, "WARNING", "audit/checks_gate.py:_c82_session_dates", f"calendar unavailable: {e}")
        return
    if not sessions:
        nothing_to_judge(85, name, "audit/checks_gate.py:_c82_session_dates", "no session in the window")
        return
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        starts = cycle_starts(conn, "demo_gate_history", sessions[0], actionable=True)
        live_starts = cycle_starts(conn, "live_gate_history", sessions[0], actionable=True)
        # No catch for a missing session_flags table (2026-12-07, 6b): it read as "no flags", so every partial
        # session looked unflagged and a flagged one could not be checked. init_db creates it since 10-03.
        flags = {r["date"]: dict(r) for r in conn.execute(
            "SELECT * FROM session_flags WHERE date >= ? AND kind = 'partial'", (sessions[0],))}
        conn.close()
    except sqlite3.Error as e:
        flag(85, name, "WARNING", "data/apex.db:session_flags",
             f"did not evaluate: {type(e).__name__}: {e}; partial sessions are unknown, not absent")
        return
    cov = {d: (c, e) for d, c, e in _c80_session_coverage({d: starts.get(d, []) for d in sessions})}
    lcov = {d: (c, e) for d, c, e in _c80_session_coverage({d: live_starts.get(d, []) for d in sessions})}
    for d in sessions:
        dc, de = cov.get(d, (0, 0))
        lc, le = lcov.get(d, (0, 0))
        # The session is as covered as its less covered book (2026-10-24).
        dr, lr = (dc / de if de else 0.0), (lc / le if le else 0.0)
        c, e, ratio = (dc, de, dr) if dr <= lr else (lc, le, lr)
        both = f"demo {dc}/{de}, live {lc}/{le} actionable cycles"
        f = flags.get(d)
        if f is None and ratio < _C85_PARTIAL:
            quiet = ", or quiet cycles undercounted (before gate_cycles)" if d < GATE_CYCLES_FROM else ""
            flag(85, name, "WARNING", "scripts/cycle_watch.py",
                 f"{d}: {both} ({ratio:.0%}) and no session flag — an outage the cycle watch "
                 f"did not record (watch not running, PC off){quiet}; "
                 f"if real, flag it so the paper record does not read it as a full session")
        elif f is not None and ratio >= _C85_PARTIAL:
            flag(85, name, "WARNING", "data/apex.db:session_flags",
                 f"{d}: flagged partial ({f['cause']}) but coverage is {both} ({ratio:.0%}) — "
                 f"the flag is wrong, or the outage cost under {1 - _C85_PARTIAL:.0%} of the session")
        if f is not None and f["status"] != "final":
            flag(85, name, "WARNING", "scripts/cycle_watch.py",
                 f"{d}: session flag still provisional — the watch's post-close run did not finalize it "
                 f"(computed now: {both})")


# ── CHECK 86 — the jobs a session starts with have run ───────────────────────

JUDGES_ASKED_SINCE = "2026-12-28"      # the first session backend/judges.py asks before


def check86() -> None:
    """
    CHECK 86 — prune_signals ran, and the outside judges were asked, this session or the one before.

    Found 2026-10-07: prune_signals was a 02:00 ET cron in a process that runs
    only in the market window, so it last ran 2026-09-16 and un-gated signals
    rows grew ~2,000 per session until /api/sectors froze for minutes. A job
    that stops firing raises nothing; this reads its job_runs stamp (written by
    the cron slot or the startup catch-up _check_missed_prune). Event check:
    today counts from 09:30 ET, since the catch-up runs at the session's launch
    (10-03 rule: a check must be able to see the day it runs on).

      WARNING  no job_runs row for prune_signals — never run since the stamp
               was added (or the stamp failed)
      WARNING  last outcome not ok — the prune raised
      WARNING  last finish before the previous NYSE session — a whole session
               launched without it (catch-up not wired, or raised)
      WARNING  a judge (backend/judges.py: Claude for L6 REVIEW, Grok for L4 SENTIMENT) not asked since before the previous
               session, or silent when it was asked last (2026-12-27)
    SKIPPED without apex.db. tests/test_schedule_window.py is the static half:
    no cron job may sit outside the window without a catch-up.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo
    name = "The jobs a session starts with have run"
    db = REPO / "data/apex.db"
    if not require_data_file(86, name, db):
        return
    try:
        sessions = _c82_session_dates(2)
    except Exception as e:
        flag(86, name, "WARNING", "audit/checks_gate.py:_c82_session_dates", f"calendar unavailable: {e}")
        return
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM job_runs WHERE job = 'prune_signals'").fetchone()
        judges = {r["job"]: r for r in conn.execute("SELECT * FROM job_runs WHERE job IN ('judge_claude', 'judge_grok')")}
        conn.close()
    except Exception as e:
        flag(86, name, "WARNING", "data/apex.db:job_runs", f"could not query: {e}")
        return
    ny = ZoneInfo("America/New_York")
    for job in ("judge_claude", "judge_grok") if sessions and sessions[0] >= JUDGES_ASKED_SINCE else ():
        r = judges.get(job)
        asked = datetime.fromisoformat(r["finished_at"]).astimezone(ny).date().isoformat() if r and r["finished_at"] else None
        if asked is None or asked < sessions[0]:
            flag(86, name, "WARNING", "backend/scheduler.py:_check_missed_judges", f"{job}: last asked {asked or 'never'}, before session {sessions[0]} — "
                 "nothing says before the open whether it answers")
        elif r["outcome"] != "ok":
            flag(86, name, "WARNING", "backend/judges.py:ask_judges", f"{job}: no answer when asked on {asked} ({r['outcome']}) — every purchase "
                 "that reaches its lock is refused until it answers")
    if row is None:
        flag(86, name, "WARNING", "backend/scheduler.py:prune_old_signals",
             "no job_runs row for prune_signals — the prune has not run since its stamp was added")
        return
    if row["outcome"] != "ok":
        flag(86, name, "WARNING", "backend/scheduler.py:prune_old_signals",
             f"last prune started {row['started_at']} ended {row['outcome'] or 'without finishing'}")
        return
    done = datetime.fromisoformat(row["finished_at"]).astimezone(ny).date().isoformat()
    if sessions and done < sessions[0]:
        flag(86, name, "WARNING", "backend/scheduler.py:_check_missed_prune",
             f"last successful prune {done} (ET), before session {sessions[0]} — a session launched "
             f"without it; signals grows ~2,000 un-gated rows per session until it runs")


# ── CHECK 87 — signal age at gate time ───────────────────────────────────────

_C87_POLL_SINCE  = "2026-12-28"   # the first session with the rule in the candidate query; Thursday 12-24 had two such rows, and no rule against them
_C87_WRITTEN_MIN = 10     # a poll's rows carry its start and are there when it has ended: a poll younger than this at the cycle's start is let be


def _c87_older_poll(row, polls: list) -> bool:
    """The row's score is not of the newest poll that was written when its cycle began, or that poll was itself too old (freshness.poll_reason)."""
    from datetime import datetime, timedelta

    from backend.gate.freshness import POLL_MAX_AGE_MIN
    began, of = datetime.fromisoformat(row["cycle_started_at"]), datetime.fromisoformat(row["signal_ts"])
    written = [p for p in polls if p + timedelta(minutes=_C87_WRITTEN_MIN) <= began]
    return bool(written and of < written[-1]) or began - of > timedelta(minutes=POLL_MAX_AGE_MIN)


def check87() -> None:
    """
    CHECK 87 — every gate row was decided on a signal from its own session.

    Found 2026-10-07 (Finding 1): 25 of 55 live entries since 07-07 were decided
    on a signal not written in that session (15 same-day pre-open, 10 earlier
    day); no CHECK read signal age at gate time. Since 2026-10-10 the candidate
    query is session-bounded (backend/gate/freshness.py) and every gate row
    carries the signal it decided on (signal_ts, bar_date). This reads them back
    with the same definition, so a bound that is bypassed, reverted or never
    reached by a new caller shows up as rows, not as silence.

    Event check on the latest session (today from 09:30 ET):
      WARNING   rows whose signal was written before the session's open — the
                enforced bound was bypassed; names book, count, first tickers
      WARNING   rows decided on a score the newest poll did not give, or on a poll
                over POLL_MAX_AGE_MIN old (enforced since 2026-12-28; a name at RSI 80
                kept its last score all day before that, and was a candidate)
      WARNING   latest-session rows with no signal_ts while earlier rows carry
                one — a writer stopped recording it (absence is not freshness)
      INFO      coverage: rows checked per book, and cycles/tickers refused as
                stale (gate_cycles.stale_excluded) — the population behind a
                clean result
      WARNING   an entered row (TRADE_EXECUTED) on a non-session bar_date — 0 of
                2,717 in-session rows at the 2026-10-18 read, so one entry is a
                feed or bar-timing regression, routed to the Friday bundle
                (Niclas 2026-11-01; INFO alone reached no reader)
      INFO      observed half (enforcement dropped 2026-10-18, column kept for
                observation): rows whose bar_date is not the session's, per
                book and sector, and how many were entered; rows with no
                bar_date counted apart
    Rows from before the columns existed (signal_ts NULL everywhere) are not
    evaluated. SKIPPED without apex.db.
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    import pandas_market_calendars as mcal

    from backend.gate.freshness import bar_date_mismatch, stale_reason
    name = "signal age at gate time"
    db = REPO / "data/apex.db"
    if not require_data_file(87, name, db):
        return
    try:
        sessions = _c82_session_dates(1)
    except Exception as e:
        flag(87, name, "WARNING", "audit/checks_gate.py:_c82_session_dates", f"calendar unavailable: {e}")
        return
    if not sessions:
        nothing_to_judge(87, name, "audit/checks_gate.py:_c82_session_dates", "no session in the window")
        return
    d = sessions[-1]
    sched = mcal.get_calendar("NYSE").schedule(start_date=d, end_date=d)
    open_utc = sched.iloc[0]["market_open"].tz_convert(timezone.utc).to_pydatetime()
    ny = ZoneInfo("America/New_York")
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        books = {}
        for book, table in (("live", "live_gate_history"), ("demo", "demo_gate_history")):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if "signal_ts" not in cols:
                books[book] = None
                continue
            rows = conn.execute(
                f"SELECT ticker, sector, gate_decision, cycle_started_at, signal_ts, bar_date FROM {table} "
                f"WHERE cycle_started_at >= ?", (open_utc.isoformat(),)).fetchall()
            ever = conn.execute(f"SELECT 1 FROM {table} WHERE signal_ts IS NOT NULL LIMIT 1").fetchone()
            books[book] = (rows, ever is not None)
        cyc = conn.execute(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN stale_excluded > 0 THEN 1 ELSE 0 END) AS c, "
            "COALESCE(SUM(stale_excluded), 0) AS t FROM gate_cycles WHERE started_at >= ? "
            "AND trigger = 'scheduler'", (open_utc.isoformat(),)).fetchone() \
            if "stale_excluded" in {r[1] for r in conn.execute("PRAGMA table_info(gate_cycles)")} else None
        polls = [datetime.fromisoformat(r[0]) for r in conn.execute("SELECT DISTINCT timestamp FROM signals WHERE timestamp >= ? ORDER BY timestamp",
                                                                    (open_utc.isoformat(),))]
        conn.close()
    except Exception as e:
        flag(87, name, "WARNING", "data/apex.db:live_gate_history", f"could not query: {e}")
        return

    coverage, observed = [], []
    for book, data in books.items():
        if data is None:
            coverage.append(f"{book}: signal_ts column missing")
            continue
        rows, ever = data
        rows = [r for r in rows
                if datetime.fromisoformat(r["cycle_started_at"]).astimezone(ny).date().isoformat() == d]
        unrecorded = [r for r in rows if r["signal_ts"] is None]
        bad = [r for r in rows if r["signal_ts"] is not None
               and stale_reason(r["signal_ts"], r["bar_date"], d, open_utc)]
        if bad:
            entered = sum(1 for r in bad if r["gate_decision"] == "TRADE_EXECUTED")
            flag(87, name, "WARNING", f"data/apex.db:{book}_gate_history",
                 f"{d}: {len(bad)} {book} gate row(s) decided on a signal outside the session bound "
                 f"({entered} entered): {', '.join(sorted({r['ticker'] for r in bad})[:8])} — "
                 f"get_l3_score_candidates' bound was bypassed (backend/gate/freshness.py)")
        older = [r for r in rows if d >= _C87_POLL_SINCE and r["signal_ts"] is not None and r not in bad and _c87_older_poll(r, polls)]
        if older:
            flag(87, name, "WARNING", f"data/apex.db:{book}_gate_history",
                 f"{d}: {len(older)} {book} gate row(s) decided on a score the newest poll did not give "
                 f"({sum(1 for r in older if r['gate_decision'] == 'TRADE_EXECUTED')} entered): {', '.join(sorted({r['ticker'] for r in older})[:8])} — "
                 f"backend/gate/freshness.py:poll_reason was bypassed")
        if unrecorded and ever:
            flag(87, name, "WARNING", f"data/apex.db:{book}_gate_history",
                 f"{d}: {len(unrecorded)} {book} gate row(s) carry no signal_ts — a gate row writer "
                 f"stopped recording the signal it decided on; their age cannot be read")
        coverage.append(f"{book}: {len(rows) - len(unrecorded)} rows checked"
                        + (f", {len(unrecorded)} unrecorded" if unrecorded else ""))
        recorded = [r for r in rows if r["signal_ts"] is not None and r not in bad]
        no_bar = [r for r in recorded if r["bar_date"] is None]
        mism = [r for r in recorded if r["bar_date"] is not None and bar_date_mismatch(r["bar_date"], d)]
        mism_entered = [r for r in mism if r["gate_decision"] == "TRADE_EXECUTED"]
        if mism_entered:
            flag(87, name, "WARNING", f"data/apex.db:{book}_gate_history",
                 f"{d}: {len(mism_entered)} {book} entr(y/ies) decided on a non-session bar: "
                 f"{', '.join(sorted({r['ticker'] for r in mism_entered})[:8])} — 0 at the 2026-10-18 read; "
                 f"a feed or bar-timing change (backend/gate/freshness.py, ENFORCE_BAR_DATE)")
        by_sector: dict[str, list[int]] = {}
        for r in mism:
            v = by_sector.setdefault(r["sector"] or "?", [0, 0])
            v[0] += 1
            v[1] += r["gate_decision"] == "TRADE_EXECUTED"
        observed.append(f"{book}: {len(mism)} of {len(recorded)} in-session rows on a non-session bar"
                        + (" (" + ", ".join(f"{k} {n}/{e} entered" for k, (n, e) in sorted(by_sector.items())) + ")"
                           if by_sector else "")
                        + (f", {len(no_bar)} without bar_date" if no_bar else ""))
    if cyc is not None:
        coverage.append(f"cycles {cyc['n']}, {cyc['c'] or 0} with stale refusals ({cyc['t']} ticker-cycles)")
    flag(87, name, "INFO", "data/apex.db:gate_cycles", f"{d}: " + "; ".join(coverage))
    if observed:
        flag(87, name, "INFO", "backend/gate/freshness.py:ENFORCE_BAR_DATE",
             f"{d} bar_date observed, not enforced (dropped 2026-10-18; entries on a non-session bar warn): " + "; ".join(observed))


# ── CHECK 88 — weekend bundle built ──────────────────────────────────────────

_C88_FIRST_DUE = "2026-10-16"   # first bundle day after the builder shipped (2026-10-10)


def bundle_content_findings(items: list[dict]) -> list[tuple[str, str, str]]:
    """CHECK 88's rules on a bundle's own items: (severity, where, text) per finding.

    Shared by check88 (the stored bundle, read by the nightly audit) and bundle.build (the bundle being
    built). Found 2026-10-31: on the bundle day the audit runs before the bundle is built, so check88's
    rows described the previous week's bundle and build() copied them into the new one (the 10-30
    bundle carried "4 items without a proposed scope", all from 10-23; its own count was 0). Niclas
    2026-10-31: "utvärdering efter bygget".
    """
    out = [("WARNING", "audit/bundle.py", it["text"])
           for it in items if it.get("key", "").startswith("parity:scan_broken:")]
    no_scope = [it for it in items if not it.get("scope")]
    if no_scope:
        out.append(("WARNING", "audit/bundle_scopes.py",
                    f"{len(no_scope)} bundle item(s) without a proposed scope — write them before the bundle day "
                    f"(first: {no_scope[0].get('key')})"))
    return out


def check88() -> None:
    """
    CHECK 88 — the weekend bundle was built for the last completed bundle day.

    Found 2026-10-10: WARNING findings and TODO markers had no reader since the CI
    audit stopped (06-27). The Friday bundle (audit/bundle.py, built in
    publish_state on the week's last NYSE session) is now that reader; a week
    without one is the same silence, so its absence is read here.

      WARNING  no bundle for the last bundle day whose 16:40 ET has passed
               (from _C88_FIRST_DUE), or audit/state/bundle.json missing after it
      WARNING  a parity scan in the bundle failed its known-present control
      WARNING  bundle items without a proposed scope (Niclas 2026-10-10: otherwise "we will have
               to remember how from context several days ago")
      INFO     generated_at and item counts — the population behind a clean week
    """
    import json
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    import pandas_market_calendars as mcal
    name = "weekend bundle built"
    ny = ZoneInfo("America/New_York")
    now = datetime.now(ny)
    sched = mcal.get_calendar("NYSE").schedule(start_date=now.date() - timedelta(days=14), end_date=now.date())
    days = list(sched.index.date)
    bundle_days = [d for i, d in enumerate(days)
                   if (i + 1 < len(days) and days[i + 1].isocalendar()[:2] != d.isocalendar()[:2])
                   or (i + 1 == len(days) and d.weekday() == 4)]
    due = [d for d in bundle_days if d.isoformat() >= _C88_FIRST_DUE
           and datetime.combine(d, datetime.min.time(), ny).replace(hour=16, minute=40) <= now]
    f = REPO / "audit/state/bundle.json"
    if not f.exists():
        if due:
            flag(88, name, "WARNING", "audit/state/bundle.json",
                 f"no bundle file; the bundle for {due[-1]} was due — publish_state.publish_bundle did not run")
        return
    b = json.loads(f.read_text())
    gen = datetime.fromisoformat(b["generated_at"]).astimezone(ny)
    if due and gen.date() < due[-1]:
        flag(88, name, "WARNING", "audit/state/bundle.json",
             f"last bundle built {gen.date()}, the one for {due[-1]} is missing — the week's faults have no reader")
    # A scope written after the build counts (2026-12-14): the stored item keeps the scope it was built with, so a
    # scope added to audit/bundle_scopes.py on Monday left the WARNING standing until Friday's rebuild (19 nights to
    # 12-11; R189 gates on a WARNING standing more than 3). The lookup is the builder's own (audit.bundle imports this
    # module, hence the local import).
    from audit.bundle import _scope_for
    items = [it if it.get("scope") or "section" not in it else {**it, "scope": _scope_for(it)}
             for it in b.get("items", [])]
    for sev, where, text in bundle_content_findings(items):
        flag(88, name, sev, where, text)
    c = b.get("counts", {})
    flag(88, name, "INFO", "audit/state/bundle.json",
         f"built {gen.isoformat(timespec='minutes')} — " + ", ".join(f"{k} {v}" for k, v in c.items())
         + f"; {len(b.get('excepted', []))} excepted")


# ── CHECK 90 — L6 REVIEW output after each prompt change ─────────────────────

# (first session on the changed prompt, review date, what changed, who set the review). The check reads
# the latest change that has started; its "before" window runs back 4 weeks or to the previous change.
_C90_CHANGES = (
    ("2026-10-19", "2026-10-24", "rationale clause + enforced sector cap, not separable here",
     "Niclas 10-17"),
    # Lock labels: chain names and lock_results keys, gate-history stages, dependency note. The branch
    # merges 2026-10-31 and the serving backend picks it up at its next start (Monday 13:20); if the merge
    # moves, this date moves with it.
    # Reviewed 2026-12-07 (R023, riktning Niclas: "behåll, nu när kriteriet är förseglat"): kept; the 11-09 date
    # stood a month past its review (misleading register text, R149 b). Its next read is the sealed criterion, not a
    # date: vault raw/notes/2026-12/2026-12-07-apex-lock5-read-criterion-sealed.md (>= 30 entries and >= 10 rejections).
    ("2026-11-02", "2026-12-07", "chain names, gate-history stages and the dependency note (lock labels)",
     "kept by Niclas 2026-12-07; next read by the sealed criterion, vault 2026-12-07-apex-lock5-read-criterion-sealed"),
    # R177 a: the count left the prompt and the context. 4 of live's 5 rejections since 10-19 rested on it, so the approval
    # share rises by about that much by construction; a rise beyond it, or larger sizes, is the model and not the rule.
    # Read 2026-12-29, a week before its date, which was 2027-01-06: 23 of 24 ticker-days in both books against 24 of 35, which
    # those rejections account for, and live's sizes stand still ($791, $720). Its next read is the vault's INDEX row "APEX
    # Claude's share of no", which wakes on counts and not on a date.
    ("2026-12-23", "2026-12-29", "the position count out of the prompt and the context (R177 a); the share rises by the "
     "rejections that rested on it, 4 of 5 since 10-19. In demo also, from its first session without the regime layer, the "
     "sentences on the allocation, which does not act there (R225 a). From 12-28 also how far the account has fallen, which is L0's last "
     "stop (R242 c), and Claude first answers whether the price can rise as far as the book sells at (R245 a): neither book had asked Claude "
     "since 12-14, so no judgement lies between them", "Niclas 2026-12-03, two weeks after its first session"),
)
_C90_PRIOR_DAYS = 28         # at most four weeks before the change
# (book, its gate table, its trades, the column an entry's size stands in)
_C90_BOOKS = (("live", "live_gate_history", "live_trades", "notional"), ("demo", "demo_gate_history", "trades", "amount"))
# Rules that can stop a row after L6 REVIEW has approved it: the execution phase's checks (lock_codes.RULES source).
# An approval stopped by one of them is still Claude's approval. An approval on a row stopped by any other lock 0-5
# rule was given to a candidate an earlier rule had already stopped (pre-rotation past L1 until phase 4a M5,
# 2026-11-28; SPG 2026-11-17, six rows), and is not counted (R124 a, addition 3, 2026-11-21).
_C90_AFTER_L6 = ("position_open", "notional_too_small", "price_missing", "broker_holds", "broker_read_failed",
                 "overflow", "max_positions", "sector_cap")


def _c90_pre_l6_stops() -> set[str]:
    from backend.gate.lock_codes import RULES, stop_code
    return {stop_code(r.owner, r.name) for r in RULES if r.owner <= 5 and r.name not in _C90_AFTER_L6}


def check90(today: date | None = None) -> None:
    """
    CHECK 90 — did an L6 REVIEW prompt change move its decisions or sizes?

    One row in _C90_CHANGES per change. 2026-10-19: two L6 REVIEW changes went live together and the window
    cannot tell them apart: (1) the rationale clause ("allocation weighting is handled downstream" → the
    allocation acts upstream in L1 ELIGIBILITY; the post-L6 multiplier is score-relative), the binding
    no-Bayesian-sizing sentence unchanged; (2) L6 REVIEW judges risk_limits.sector_cap, the dynamic cap execution
    enforces, instead of the flat l2_risk_sector_cap_max. 2026-11-02: the lock labels prompt (approved by
    Niclas 2026-10-26): the chain's names in the prompt and the lock_results keys, the gate history read by
    stage, and the note that the regime fields are one piece of evidence.

    Compares, per book, on its gate table and its trades, the window before the latest started change (four
    weeks, or back to the previous change if that is nearer) with the days since. Both books since 2026-12-23: the
    prompt is one, and a stop before L6 can hold one book out of it for weeks (live's trend stop from 2026-12-18):
      - L6 REVIEW approval share: Claude's approvals (l6_review_pass 1) over those plus Claude's rejections (stop_code
        L6 claude). Fail-closed rows (L6 unavailable, CHECK 81's prefix), the guard (L0 since lock labels
        phase 2) and execution refusals before L6 are not Claude's judgement and are not counted. Until phase 2
        this read TRADE_EXECUTED + TRADE_FAILED against FILTERED_L3 minus the prefix; on the migrated history the
        same rows are Claude's decisions, plus approvals the execution phase then refused (sector cap, too small
        a notional), which were left out before. Both windows use the same definition;
      - median size of entries.
    The share's unit is the ticker-day's first L6 decision (2026-12-10, the class of CHECK 36's 12-09 fix; the unit the
    sealed read of the 11-02 L6 REVIEW prompt counts, vault 2026-12-07-apex-lock5-read-criterion-sealed): an approval that execution then
    refused leaves the ticker unheld and uncooled, so L6 REVIEW approves it again every cycle (VTR 2026-11-04 and SPG
    2026-11-17, six rows each), and a count over rows read 86 % where the ticker-days read 81 %. The rows stay beside
    it, with the repeated approvals named as what they are: L6 calls on candidates execution refused. Approvals on rows
    an earlier rule stopped are left out (R124 a, addition 3; _C90_AFTER_L6) and counted in the detail.
    WARNING (Friday bundle) from the book's first judgement on the new prompt to the review, INFO before (nothing to
    weigh yet) and after — the review decides keep / re-evaluate / retire. Silent before the first change. n is small (about 18 L6 REVIEW decisions a week (71 in
    the four weeks to 10-16)): a direction, not a test, and the detail says so.
    WARNING since 2026-12-28 (R245 a) for a name Claude judged whose question and answer are not kept (review_answers): what its word settles is
    read from them alone, and nothing else would show that they are missing.
    SKIPPED without apex.db.
    """
    from datetime import timedelta
    from statistics import median
    from backend.gate.lock_codes import stop_code
    name  = "L6 REVIEW output after the prompt change"
    db    = REPO / "data/apex.db"
    today = today or date.today()
    started = [i for i, c in enumerate(_C90_CHANGES) if c[0] <= today.isoformat()]
    if not started:
        nothing_to_judge(90, name, "audit/checks_gate.py:_C90_CHANGES", "no prompt change started yet")
        return
    i = started[-1]
    change, review, what, who = _C90_CHANGES[i]
    if not require_data_file(90, name, db):
        return
    start = (date.fromisoformat(change) - timedelta(days=_C90_PRIOR_DAYS)).isoformat()
    if i > 0:
        start = max(start, _C90_CHANGES[i - 1][0])
    days = (date.fromisoformat(change) - date.fromisoformat(start)).days
    span = "4 weeks" if days == _C90_PRIOR_DAYS else f"{days} days"
    end   = (today + timedelta(days=1)).isoformat()
    pre_l6 = _c90_pre_l6_stops()

    def share(part):
        """(approved ticker-days, ticker-days, approved rows, rows, repeated approval rows, ticker-days repeating)."""
        from collections import Counter
        first: dict = {}
        for d, approved, ticker, _ in part:
            first.setdefault((d, ticker), approved == 1)
        per_day = Counter((d, t) for d, approved, t, _ in part if approved == 1)
        return (sum(first.values()), len(first), sum(per_day.values()), len(part),
                sum(n - 1 for n in per_day.values()), sum(1 for n in per_day.values() if n > 1))

    pct  = lambda ok, n: f"{ok}/{n} ({ok / n:.0%})" if n else "0/0"
    med  = lambda xs: f"${median(xs):,.0f} (n={len(xs)})" if xs else "none"
    for book, gate, entries, size in _C90_BOOKS:
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            stored = conn.execute(
                f"SELECT date(timestamp), l6_review_pass, ticker, stop_code FROM {gate} "
                "WHERE timestamp >= ? AND timestamp < ? AND (l6_review_pass = 1 OR stop_code = ?) ORDER BY timestamp",
                (start, end, stop_code(6, "claude"))).fetchall()
            trades = conn.execute(
                f"SELECT date(timestamp), {size} FROM {entries} WHERE timestamp >= ? AND timestamp < ?", (start, end)).fetchall()
            conn.close()
        except sqlite3.Error as e:
            flag(90, name, "WARNING", f"data/apex.db:{gate}", f"{book}: could not query: {e}")
            continue
        rows = [r for r in stored if not (r[1] == 1 and r[3] in pre_l6)]
        b = share([r for r in rows if r[0] < change])
        a = share([r for r in rows if r[0] >= change])
        b_sz = [n for d, n in trades if d < change and n]
        a_sz = [n for d, n in trades if d >= change and n]
        flag(90, name, "WARNING" if a[1] and today.isoformat() <= review else "INFO",
             "backend/gate/l6_review.py:SYSTEM_PROMPT",
             f"{book}: L6 REVIEW approval {pct(b[0], b[1])} ticker-days in the {span} before {change} vs {pct(a[0], a[1])} "
             f"since (first decision of each ticker-day; rows {pct(b[2], b[3])} vs {pct(a[2], a[3])}); "
             f"repeated approvals since {change}: {a[4]} L6 call(s) on {a[5]} ticker-day(s) whose approval execution "
             f"refused; approvals on rows an earlier rule stopped, not counted (R124 a): {len(stored) - len(rows)}; "
             f"median entry size {med(b_sz)} vs {med(a_sz)}. Change: {what}. Small n — a direction, "
             f"not a test. Review {review} ({who}): keep, re-evaluate or retire this check.")
    from backend.gate.review_answers import lost
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
            gone, judged = lost(conn, (today - timedelta(days=7)).isoformat())
    except sqlite3.Error as e:
        flag(90, name, "WARNING", "data/apex.db:review_answers", f"whether Claude's answers are kept could not be read: {e}")
        return
    if gone:
        flag(90, name, event_level(max(g[-10:] for g in gone), today), "data/apex.db:review_answers",
             f"{len(gone)} of Claude's {judged} judgements in seven days are not kept ({', '.join(gone[:5])}): which purchases it settled cannot be read")


# ── CHECK 91 — macro calendar horizon ─────────────────────────────────────────

_C91_WARN_DAYS = 60   # same horizon as l1_eligibility._check_calendar_expiry


def check91(today: date | None = None) -> None:
    """
    CHECK 91 — how far ahead does L1 ELIGIBILITY's macro calendar reach?

    L1 ELIGIBILITY blocks or penalises entries around FOMC / CPI / NFP from hard-coded date
    sets (backend/macro_calendar.py since 2026-10-17). Past the last date the blackout is
    silently "clear" every day. The module's own expiry warning went to the log
    only and was found by chance in a test log on 2026-10-17, 53 days out. The same
    day the 2026 CPI row turned out wrong in 8 of 12 months against the BLS schedule.
    WARNING (Friday bundle) under 60 days left and once exhausted. Reads the
    date literals from the file (no import: the module fetches VIX at use time).
    """
    today = today or date.today()
    name  = "Macro calendar horizon"
    path  = REPO / "backend/macro_calendar.py"   # the one calendar since 2026-10-17
    if not require_data_file(91, name, path):
        return
    lits = [date(int(y), int(m), int(d))
            for y, m, d in re.findall(r"date\((\d{4}),\s*(\d{1,2}),\s*(\d{1,2})\)", path.read_text())]
    last = max(lits) if lits else None
    if last is None or last < today:
        flag(91, name, "WARNING", "backend/macro_calendar.py:MACRO_DATES",
             f"macro calendar exhausted (last date {last}); L1 ELIGIBILITY reads every day as clear — add the "
             "official FOMC (federalreserve.gov) and BLS CPI / Employment Situation dates")
    elif (last - today).days < _C91_WARN_DAYS:
        flag(91, name, "WARNING", "backend/macro_calendar.py:MACRO_DATES",
             f"macro calendar ends {last} ({(last - today).days} d) — add next year's FOMC and BLS dates")


def _without_stop(db: Path, day: str) -> list[tuple[str, str]]:
    """(ticker, since when) of each live position that the exit cycle found without its stop on `day` (New York)."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT key, set_at FROM alert_latches WHERE key LIKE 'without_stop:%'").fetchall()
    finally:
        conn.close()
    return [(k.split(":")[1], at) for k, at in rows if k.endswith(f":{day}")]


def check92(fetch=None) -> None:
    """
    CHECK 92 — live position protection health (2026-10-18).

    Every open live position has a resting STOP leg at Alpaca below the last trade,
    and no position is short. Silent until now: Alpaca does not adjust resting legs
    for splits, and both bracket legs can fill in a fast market (Niclas's TP/SL
    source summary, checked against the code 10-18). The evaluator is
    backend/protection_health.py, shared with the first live exit cycle of each
    session. `fetch`: (positions, open_trades, fetch_order) for tests; None reads Alpaca and apex.db.

    CRITICAL, also when it did not evaluate (WARNING until 2026-12-30): not to know whether the stops rest may stand no
    longer than to know that they do not. 0 of 63 nights had failed to read when it was raised.
    CRITICAL too since then for a position the broker holds and the book has no open row for, asked with the market closed:
    in a session the exit cycle asks (live_trades_tracker._check_untracked_positions, which mails); no night had asked.

    Since 2026-12-30 also what happened between the two reads: a position whose stop was gone after a refused close
    (live_trades_tracker._tell_if_without_stop) is a CRITICAL on its own day, although it is closed by night. Twice it
    had stood so, about five minutes each, with nothing found on either night (VTR 12-11, TMO 12-15).
    """
    name = "Live position protection"
    db = REPO / "data/apex.db"
    if not require_data_file(92, name, db):
        return
    try:
        for ticker, at in _without_stop(db, datetime.now(ZoneInfo("America/New_York")).date().isoformat()):
            flag(92, name, "CRITICAL", f"Alpaca:{ticker}:{at[:10]}",
                 f"{ticker} stood without its stop from {at}: a close was refused after its orders were cancelled")
    except sqlite3.Error as e:
        flag(92, name, "CRITICAL", "data/apex.db", f"did not evaluate whether a position stood without its stop today: {type(e).__name__}: {e}")
    try:
        if fetch is None:
            from backend.brokers import alpaca as broker
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            try:
                trades = [dict(r) for r in conn.execute(
                    "SELECT id, ticker, alpaca_order_id, sl_price FROM live_trades WHERE outcome = 'OPEN'")]
                levels = {r[0]: r[1] for r in conn.execute(
                    "SELECT trade_id, new_stop FROM stop_ratchet_log s WHERE id ="
                    " (SELECT MAX(id) FROM stop_ratchet_log WHERE trade_id = s.trade_id)")}
            finally:
                conn.close()
            positions, fetch_order = broker.get_positions(), broker.get_order_by_id
            from backend.scheduler import is_market_open
            market_open = is_market_open()
        else:
            positions, trades, fetch_order = fetch
            levels, market_open = {}, False
        from backend.protection_health import evaluate
        found = evaluate(positions, trades, fetch_order, ratchet_levels=levels, market_open=market_open)
        unknown = [] if market_open else sorted({p["ticker"] for p in positions if (p.get("qty") or 0) > 0} - {t["ticker"] for t in trades})
    except Exception as e:
        flag(92, name, "CRITICAL", "backend/protection_health.py",
             f"did not evaluate: {type(e).__name__}: {e}")
        return
    for f in found:
        flag(92, name, "CRITICAL" if f["what"].startswith("did not evaluate") else f["severity"], f"Alpaca:{f['ticker']}", f["what"])
    for ticker in unknown:
        flag(92, name, "CRITICAL", f"Alpaca:{ticker}:no row",
             f"{ticker} is held at the broker and the book has no open row for it: nothing here sells it, and no brake counts it")


# ── CHECK 72 — the activities feed's raw contract ────────────────────────────
# Built 2026-12-09 (registered 2026-09-01, "ready to implement" since 09-10; Niclas 12-09: "bygg den nu, och lås
# versionen"). get_activities reads /account/activities through the REST client's generic .get(), so no SDK model
# holds the shape; its guard (alpaca.activities_contract_missing) raises on a row missing a key it reads. This check
# runs the guard every night against the paper account, so a drift is seen without waiting for an exit to need the
# feed, and counts the production hits (exits that fell to activities_unavailable on the guard) in the last 3 logs.
C72_CALLER_HIT = "activities corroboration unavailable"


def check72(fetch=None, log_dir: Path | None = None) -> None:
    """
    CHECK 72 — activities contract.
      WARNING   the guard raised on tonight's read (the exit corroboration path is down until it is fixed), or a
                production exit fell to activities_unavailable on the guard in the last 3 log days.
      WARNING   tonight's read failed for another reason (did not evaluate), or it returned no FILL rows
                (nothing to judge: zero rows is not a held contract).
      INFO      rows read, the keys held, alpaca-py's version.
    `fetch`: a callable standing in for get_activities("FILL") in tests; None reads Alpaca.
    `log_dir`: the app logs (host-only; absent in CI, where only the production-hit count is skipped).
    """
    name = "Activities feed contract"
    from backend.brokers import alpaca as broker
    import alpaca as sdk
    version = getattr(sdk, "__version__", "?")
    log_dir = log_dir if log_dir is not None else REPO / "logs"
    hits = []
    if log_dir.exists():
        for path in sorted(log_dir.glob("apex_*.log"))[-3:]:
            try:
                text = path.read_text(errors="replace")
            except OSError:
                continue
            hits += [ln for ln in text.splitlines() if C72_CALLER_HIT in ln and broker.CONTRACT_ERROR in ln]
    else:
        skipped.append((72, name, "logs/", "app log directory is host-only: production hits not counted"))
    if hits:
        flag(72, name, "WARNING", "backend/live_trades_tracker.py:_find_exit_from_orders",
             f"{len(hits)} exit corroboration(s) fell to activities_unavailable on the contract guard in the last "
             f"3 log days; first: {hits[0][-300:]}")
    if fetch is None and not (REPO / "data/apex.db").exists():
        skipped.append((72, name, "Alpaca", "no apex.db: not the host, the paper account is not read here"))
        return
    try:
        rows = (fetch or (lambda: broker.get_activities("FILL")))()
    except broker.ActivitiesContractError as e:
        flag(72, name, "WARNING", "backend/brokers/alpaca.py:get_activities",
             f"{e} — every exit corroboration reads activities_unavailable until the mapping follows the new keys "
             f"or alpaca-py is pinned back")
        return
    except Exception as e:
        flag(72, name, "WARNING", "backend/brokers/alpaca.py:get_activities",
             f"did not evaluate: {type(e).__name__}: {e}")
        return
    if not rows:
        flag(72, name, "WARNING", "backend/brokers/alpaca.py:get_activities",
             "the FILL feed returned no rows: nothing to judge, the contract is not shown to hold")
        return
    flag(72, name, "INFO", "backend/brokers/alpaca.py:get_activities",
         f"{len(rows)} FILL row(s) read, keys {list(broker.FILL_REQUIRED_KEYS)} held (alpaca-py {version}); "
         f"production guard hits in the last 3 log days: {len(hits) if log_dir.exists() else 'not counted'}")


# ── CHECK 93 — live stop-fill slippage against the engine's model ────────────
# Ruling Niclas 2026-10-20. Three consumers rest on how far live stops fill below their
# level: the engine's R7 stop slip (EXIT_PARITY.md R7, measured once 10-17 on 44 legs),
# Kelly's realised loss input (INDEX line 17), and go-criterion group 4 (slippage charged
# as a cost before real money). CHECK 89 covers entries only.
C93_MODEL = {"intraday": 0.0002, "gap": 0.005}   # R7 medians, adverse; exit_rules.STOP_SLIP_*
C93_TOLERANCE = {"intraday": 0.0025, "gap": 0.005}   # WARNING when the live median is further from the model
C93_GAP_WINDOW_MIN = 5    # a stop leg filled within this many minutes of the 09:30 ET open was gapped through
C93_MIN_N = 5             # a class with fewer fills is reported, not judged
C93_FORWARD_FROM = "2026-10-21T13:30:00+00:00"   # first open after R7's definition went live; earlier fills are largely R7's own
_C93_STOP_TYPES = {"stop", "stop_limit", "trailing_stop"}


def stop_fill_leg(order: dict) -> tuple[float, float, str] | None:
    """(stop_price, fill, filled_at) of the order's filled stop leg. The leg's own stop_price, so a
    ratcheted stop is measured at its ratcheted level, which live_trades.sl_price does not record."""
    for leg in (order.get("legs") or []) + [order]:
        if (str(leg.get("order_type") or "").lower() in _C93_STOP_TYPES and leg.get("stop_price")
                and leg.get("filled_avg_price") and leg.get("filled_at")):
            return float(leg["stop_price"]), float(leg["filled_avg_price"]), leg["filled_at"]
    return None


def stop_fill_slip(order: dict) -> tuple[float, str] | None:
    """(adverse slip against the stop, filled_at): 1 - fill / stop, positive below the stop."""
    leg = stop_fill_leg(order)
    return None if leg is None else (1.0 - leg[1] / leg[0], leg[2])


def _c93_fill_time(filled_at: str):
    """(ET session date, minutes after the 09:30 ET open) of a fill."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    t = datetime.fromisoformat(filled_at.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    return t.date(), (t.hour * 60 + t.minute) - (9 * 60 + 30)


def _c93_is_forward(filled_at: str) -> bool:
    """True when the fill came at or after C93_FORWARD_FROM, i.e. after R7's own sample."""
    from datetime import datetime
    return datetime.fromisoformat(filled_at.replace("Z", "+00:00")) >= datetime.fromisoformat(C93_FORWARD_FROM)


def c93_measure(stop: float, fill: float, minutes: int, open_: float | None) -> tuple[str, float]:
    """R7's classes (EXIT_PARITY.md R7; ruling 2026-10-21): `gap` when the fill came within
    C93_GAP_WINDOW_MIN of the open AND the day's open was at or below the stop, measured against
    the open, the engine's model fill for that bar; otherwise `intraday`, against the stop."""
    if 0 <= minutes <= C93_GAP_WINDOW_MIN and open_ is not None and open_ <= stop:
        return "gap", 1.0 - fill / open_
    return "intraday", 1.0 - fill / stop


def check93(fetch=None) -> None:
    """
    CHECK 93 — live stop-fill slippage against the engine's model (2026-10-20).

    Population: the canonical live sample (db.live_sample_rows) exited SL or TSL. Each trade's
    filled stop leg is read from Alpaca. A fill within C93_GAP_WINDOW_MIN of the open also reads
    that day's open (one bar read per such fill): it is a gap when the open was at or below the
    stop, measured against the open, as R7 measured it; every other fill is intraday, measured
    against its stop (c93_measure). An opening-minutes fill whose open cannot be read is left
    unclassed and is a WARNING, never guessed into a class. The stop ratchet log is read here
    too (ruling 2026-10-21): a TSL exit entered after the log's first row must have its moves in
    stop_ratchet_log, the last one at the filled leg's stop; a missing or different row is a
    WARNING, since the log is the only ratchet history that outlives the broker's. Per class, the live median is
    reported beside the model (INFO), with the count of fills at or after C93_FORWARD_FROM (ruling
    2026-10-21): the fills before it are largely the ones R7 was measured on, so agreement there is
    a definition check, and only the forward count is evidence that the model holds; a class with >= C93_MIN_N fills whose median is further
    from the model than C93_TOLERANCE is a WARNING (the engine's R7, Kelly's loss input and
    the go-criterion cost all drift with it). A broker failure, or stop exits with no
    measurable leg, is a WARNING "did not evaluate", never a clean row.
    `fetch`: (trades, fetch_order, fetch_open[, (log_start, {trade_id: last new_stop})]) for
    tests; None reads apex.db and Alpaca.
    """
    import statistics
    name = "Live stop-fill slippage vs model"
    db = REPO / "data/apex.db"
    if fetch is None and not require_data_file(93, name, db):
        return
    try:
        if fetch is None:
            from backend import db as dbm
            from backend.brokers import alpaca as broker
            trades = [t for t in dbm.live_sample_rows() if t["exit_reason"] in ("SL", "TSL")]
            fetch_order, fetch_open = broker.get_order_by_id, broker.get_daily_open
            log_start, ratchets = dbm.stop_ratchet_summary()
        else:
            trades, fetch_order, fetch_open, *log = fetch
            log_start, ratchets = log[0] if log else (None, {})
        slips: dict[str, list[float]] = {"intraday": [], "gap": []}
        forward = {"intraday": 0, "gap": 0}
        missing, no_open, unlogged, logged = 0, [], [], 0
        for t in trades:
            leg = stop_fill_leg(fetch_order(t["alpaca_order_id"])) if t.get("alpaca_order_id") else None
            if leg is None:
                missing += 1
                continue
            stop, fill, at = leg
            if t.get("exit_reason") == "TSL" and log_start and (t.get("timestamp") or "") >= log_start:
                last = ratchets.get(t.get("id"))
                if last is None or abs(last - stop) > 0.005:
                    unlogged.append(f"{t['ticker']} #{t.get('id')} leg {stop:.2f} log "
                                    + ("none" if last is None else f"{last:.2f}"))
                else:
                    logged += 1
            day, minutes = _c93_fill_time(at)
            open_ = None
            if 0 <= minutes <= C93_GAP_WINDOW_MIN:
                open_ = fetch_open(t["ticker"], day)
                if open_ is None:
                    no_open.append(f"{t['ticker']} {day}")
                    continue
            c, x = c93_measure(stop, fill, minutes, open_)
            slips[c].append(x)
            forward[c] += _c93_is_forward(at)
    except Exception as e:
        flag(93, name, "WARNING", "backend/brokers/alpaca.py:get_order_by_id",
             f"did not evaluate: {type(e).__name__}: {e}")
        return
    if trades and missing == len(trades):
        flag(93, name, "WARNING", "audit/checks_gate.py:stop_fill_slip",
             f"did not evaluate: none of {len(trades)} stop exits has a measurable filled stop leg")
        return
    parts = []
    for c in ("intraday", "gap"):
        xs = slips[c]
        if not xs:
            parts.append(f"{c}: no fills (model {C93_MODEL[c] * 100:.2f} %)")
            continue
        med = statistics.median(xs)
        parts.append(f"{c}: n {len(xs)} ({forward[c]} forward since {C93_FORWARD_FROM[:10]}), "
                     f"median {med * 100:+.2f} % adverse (model {C93_MODEL[c] * 100:.2f} %)")
        if len(xs) >= C93_MIN_N and abs(med - C93_MODEL[c]) > C93_TOLERANCE[c]:
            flag(93, name, "WARNING", "backend/backtest/exit_rules.py:STOP_SLIP",
                 f"{c} stop fills drift from the model: live median {med * 100:+.2f} % against "
                 f"{C93_MODEL[c] * 100:.2f} % (n {len(xs)}); re-measure R7, then Kelly's loss input")
    if unlogged:
        flag(93, name, "WARNING", "backend/live_trades_tracker.py:_maybe_ratchet_bracket_sl",
             f"stop ratchet log incomplete for {len(unlogged)} TSL exits: " + ", ".join(unlogged[:5]))
    if no_open:
        flag(93, name, "WARNING", "backend/brokers/alpaca.py:get_daily_open",
             f"{len(no_open)} opening-minutes stop fills unclassed, the day's open could not be read: "
             + ", ".join(no_open[:5]))
    flag(93, name, "INFO", "audit/checks_gate.py:check93",
         "; ".join(parts) + (f"; {missing} stop exits without a measurable leg" if missing else "")
         + (f"; {len(no_open)} unclassed (no open)" if no_open else "")
         + (f"; ratchet log since {log_start[:10]}: {logged} TSL exits matched, {len(unlogged)} not"
            if log_start else "; ratchet log: no rows yet"))


# ── CHECK 94 — stored gate codes are the register's ──────────────────────────────

# Without `signals` since 2026-12-23: the verdicts' second copy there is no longer written or read (lock labels 4b M7).
_C94_TABLES = ("live_gate_history", "demo_gate_history")


def check94(today: date | None = None) -> None:
    """
    CHECK 94 — every stored gate code is one lock_codes derives, and stop_code agrees with it.

    Lock labels phase 2 (scope note 2026-10-26, step 6 and ruling B): from the 2026-10-31 migration every row's
    gate_decision is the owner's lock code, TRADE_EXECUTED or FILTERED_UNKNOWN, and stop_code is "FILTERED_" + the
    stopping rule's key (or the same as gate_decision for the other two). Nothing else checked stored rows: CHECK
    25 compares the code the writers emit with the frontend, and an old code written after the migration, or a
    gate_decision and stop_code that disagree, would go unseen. Per table:
      A. a gate_decision outside the register (a legacy code, a typo);
      B. a stop_code that does not parse, or does not start with its gate_decision, or is NULL on a coded row
         (ruling B: "Either column alone gives the lock; disagreement is a defect the CHECK sees");
      C. a history-only rule (`_inferred`) on a row written after the migration;
      D. FILTERED_UNKNOWN rows written since yesterday, the backstop for the mail each cycle sends
         (Niclas 2026-10-28: an unknown is flagged and mailed at once). An event: known history never fires.
    Each a WARNING: the code says what stopped a candidate, and stops or lets through none itself.
    Silent on a table without stop_code (before the migration has run). SKIPPED without apex.db.
    """
    from datetime import timedelta
    from backend.gate import lock_codes
    name = "Stored gate codes are the register's"
    db = REPO / "data/apex.db"
    if not require_data_file(94, name, db):
        return
    today = today or date.today()
    since = (today - timedelta(days=1)).isoformat()
    codes = {lock_codes.lock_code(n) for n in lock_codes.LOCKS} | {lock_codes.TRADE_EXECUTED, lock_codes.UNKNOWN}
    try:
        conn = sqlite3.connect(db)
        has_record = conn.execute("SELECT name FROM sqlite_master WHERE name = 'gate_code_migration'").fetchone()
        cutover = conn.execute("SELECT MAX(migrated_at) FROM gate_code_migration").fetchone()[0] if has_record else None
        for t in _C94_TABLES:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({t})")}
            if "stop_code" not in cols:
                continue
            pairs = conn.execute(f"SELECT gate_decision, stop_code, COUNT(*) FROM {t} "
                                 "WHERE gate_decision IS NOT NULL GROUP BY gate_decision, stop_code").fetchall()
            bad_code = {g: n for g, _, n in pairs if g not in codes}
            if bad_code:
                flag(94, name, "WARNING", f"data/apex.db:{t}",
                     f"gate_decision outside the register: {', '.join(f'{g} ×{n}' for g, n in sorted(bad_code.items()))}")
            disagree = []
            for g, sc, n in pairs:
                if g not in codes:
                    continue
                if g in (lock_codes.TRADE_EXECUTED, lock_codes.UNKNOWN):
                    ok = sc == g
                else:
                    try:
                        lock_codes.parse_stop_code(sc or "")
                        ok = sc.startswith(g + "_")
                    except KeyError:
                        ok = False
                if not ok:
                    disagree.append(f"{g}/{sc} ×{n}")
            if disagree:
                flag(94, name, "WARNING", f"data/apex.db:{t}",
                     f"stop_code disagrees with gate_decision: {', '.join(disagree)}")
            if cutover:
                late = conn.execute(f"SELECT stop_code, COUNT(*) FROM {t} WHERE timestamp > ? AND stop_code IN "
                                    f"({lock_codes.sql_in(lock_codes.HISTORY_ONLY_STOPS)}) GROUP BY stop_code",
                                    (cutover,)).fetchall()
                if late:
                    flag(94, name, "WARNING", f"data/apex.db:{t}",
                         f"history-only rule on a row written after the migration ({cutover[:16]}): "
                         + ", ".join(f"{sc} ×{n}" for sc, n in late))
            unknown = conn.execute(f"SELECT ticker, timestamp FROM {t} WHERE gate_decision = ? AND timestamp >= ? "
                                   "ORDER BY timestamp", (lock_codes.UNKNOWN, since)).fetchall()
            if unknown:
                flag(94, name, "WARNING", f"data/apex.db:{t}",
                     f"{len(unknown)} FILTERED_UNKNOWN row(s) since {since}: "
                     + ", ".join(f"{tk} {ts[:16]}" for tk, ts in unknown[:8])
                     + " — find the rule that stopped each and register it (lock_codes.RULES)")
        conn.close()
    except Exception as e:
        flag(94, name, "WARNING", "data/apex.db", f"could not query: {e}")


_C100_EVENT_DAYS = 2      # WARNING window, as CHECK 81: the audit reads after the close, so "today or yesterday"
_C100_TALLY_DAYS = 30     # trades read each night
_C100_ORDERS = 500        # recent orders fetched with their legs (about 2 brackets a session, so 30 days fit)


def split_exits(trades: list[dict], orders: list[dict]) -> tuple[list[dict], dict]:
    """Pure core of CHECK 100. trades: closed live_trades rows (id, ticker, qty, alpaca_order_id, exit_price,
    exited_at); orders: broker.get_orders(nested=True) rows. A split exit is a bracket whose take-profit leg (the
    sell limit) filled part of its quantity: 0 < filled_qty < qty. Returns the splits and the read's counts."""
    by_id = {o.get("id"): o for o in orders}
    splits, n_found, n_exit_legs = [], 0, 0
    for t in trades:
        o = by_id.get(t.get("alpaca_order_id") or "")
        if o is None:
            continue
        n_found += 1
        for leg in o.get("legs") or []:
            if leg.get("side") != "sell" or not leg.get("filled_qty"):
                continue
            n_exit_legs += 1
            fq, q = leg.get("filled_qty") or 0.0, leg.get("qty") or 0.0
            if leg.get("order_type") == "limit" and 0 < fq < q:
                splits.append({"trade_id": t["id"], "ticker": t["ticker"], "exited_at": t.get("exited_at") or "",
                               "booked_exit": t.get("exit_price"), "tp_filled": fq, "tp_qty": q,
                               "tp_price": leg.get("filled_avg_price")})
    return splits, {"trades": len(trades), "brackets": n_found, "exit_legs": n_exit_legs}


def check100(fetch=None, today: date | None = None) -> None:
    """
    CHECK 100 — split exit at Alpaca: a take-profit partly filled and the rest sold by the resized stop
    (R026, ruled 2026-11-09; built 2026-11-21, the 11-21 order's E1; replaces M8 under Q-EXE in audit/QUESTIONS.md).

    Alpaca resizes the stop to the rest when a take-profit fills partly (docs read 2026-11-09). The tracker books
    the whole qty at one order's fill price with no flag (backend/live_trades_tracker.py, the "Known gap" comment
    in the external-close branch), so a split books wrong P&L. Measured 2026-11-09: 0 of 77 brackets 07-07..11-05
    (68 filled exit legs, all full). The VWAP booking build (vault OT-apex-033 spec) is revived if this fires twice.

    Reads the closed live trades of the last _C100_TALLY_DAYS days and their brackets with legs from Alpaca.
      WARNING   a split exit on a trade closed in the trailing _C100_EVENT_DAYS days: the shares are sold and the money is
                right, the row's price is not.
      INFO      every night: trades read, brackets found, filled exit legs, splits outside the event window, and
                trades whose bracket was not in the fetched orders (a missing input is stated, never skipped).
      WARNING   the broker or the database could not be read: did not evaluate.
    `fetch`: (trades, orders) for tests; None reads apex.db and Alpaca.
    """
    from datetime import timedelta
    name = "Split exit at Alpaca"
    db = REPO / "data/apex.db"
    today = today or date.today()
    since = (today - timedelta(days=_C100_TALLY_DAYS)).isoformat()
    since_event = (today - timedelta(days=_C100_EVENT_DAYS - 1)).isoformat()
    try:
        if fetch is None:
            if not require_data_file(100, name, db):
                return
            from backend.brokers import alpaca as broker
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            try:
                trades = [dict(r) for r in conn.execute(
                    "SELECT id, ticker, qty, alpaca_order_id, exit_price, exited_at FROM live_trades "
                    "WHERE outcome != 'OPEN' AND exited_at >= ? AND alpaca_order_id IS NOT NULL", (since,))]
            finally:
                conn.close()
            orders = broker.get_orders(limit=_C100_ORDERS, nested=True) if trades else []
        else:
            trades, orders = fetch
            trades = [t for t in trades if (t.get("exited_at") or "") >= since]
    except Exception as e:
        flag(100, name, "WARNING", "backend/brokers/alpaca.py:get_orders", f"did not evaluate: {e}")
        return
    splits, n = split_exits(trades, orders)
    recent = [s for s in splits if s["exited_at"][:10] >= since_event]
    older = [s for s in splits if s["exited_at"][:10] < since_event]

    def _desc(s):
        return (f"{s['exited_at'][:10]} {s['ticker']} trade {s['trade_id']}: take-profit filled {s['tp_filled']:g} of "
                f"{s['tp_qty']:g} at {s['tp_price']}, booked whole at {s['booked_exit']}")
    if recent:
        flag(100, name, "WARNING", "backend/live_trades_tracker.py:external close",
             f"{len(recent)} split exit(s) in the last {_C100_EVENT_DAYS} days, each booked as one exit price: "
             + "; ".join(_desc(s) for s in recent)
             + ". Re-book the P&L from both fills by hand; a second firing revives the VWAP booking build (R026).")
    missing = n["trades"] - n["brackets"]
    flag(100, name, "INFO", "backend/brokers/alpaca.py:get_orders",
         f"last {_C100_TALLY_DAYS} days: {n['trades']} closed live trade(s), {n['brackets']} bracket(s) found, "
         f"{n['exit_legs']} filled exit leg(s), {len(splits)} split(s)"
         + (f" ({len(older)} before the event window: " + "; ".join(_desc(s) for s in older) + ")" if older else "")
         + (f"; {missing} trade(s) whose bracket was not in the last {_C100_ORDERS} orders (not evaluated)"
            if missing else ""))


_C101_EVENT_DAYS = 2      # WARNING window (sessions today and yesterday)
_C101_TALLY_DAYS = 30     # INFO: the worst session share in this window
_C101_MIN_ROWS   = 5      # a session with fewer L5 rows is not judged
_C101_BAD_SHARE  = 0.5    # a sub-check erroring on at least half of a session's rows
_C101_SUBCHECKS  = ("relative_strength", "put_call_ratio", "unusual_calls", "volume_accumulation")


def l5_error_shares(rows: list[tuple]) -> dict:
    """Pure core of CHECK 101. rows: (runner, utc timestamp, l5_positioning_checks JSON). Returns
    {(runner, session, sub_check): (errors, n)} with the session as the New York date."""
    import json
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    out: dict = {}
    for runner, ts, raw in rows:
        try:
            checks = json.loads(raw) if raw else None
        except ValueError:
            checks = None
        if not isinstance(checks, dict):
            continue
        session = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(ny).date().isoformat()
        for name in _C101_SUBCHECKS:
            c = checks.get(name)
            if not isinstance(c, dict):
                continue
            e, n = out.get((runner, session, name), (0, 0))
            out[(runner, session, name)] = (e + (1 if c.get("error") else 0), n + 1)
    return out


def check101(rows=None, today: date | None = None) -> None:
    """
    CHECK 101 — L5 POSITIONING sub-check error share per runner and session (2026-11-21, built with the options
    source switch it guards; vault INDEX "APEX options source", CHECK added 2026-11-20 by learning step 2).

    Founding case: since 9dfc26c (2026-11-14) production's unusual_calls needs lastTradeDate per contract; an
    Alpaca chain without it errored on 102 of 102 tickers in the 11-20 probe. A sub-check that errors on every row
    turns the options group into `unavailable` silently, one row at a time. Base 10-20..11-20: live 2 errors in 414
    L5 rows (worst session 5 %), demo 22 in 494 (worst 14 %).
      WARNING   a sub-check errored on at least _C101_BAD_SHARE of a session's L5 rows (at least _C101_MIN_ROWS
                rows) in the trailing _C101_EVENT_DAYS days, per runner, sub-check and session.
      INFO      the worst session share per runner over _C101_TALLY_DAYS days.
    `rows`: (runner, timestamp, l5_positioning_checks) for tests; None reads both gate tables.
    """
    from datetime import timedelta
    name = "L5 POSITIONING sub-check error share"
    db = REPO / "data/apex.db"
    today = today or date.today()
    since = (today - timedelta(days=_C101_TALLY_DAYS)).isoformat()
    since_event = (today - timedelta(days=_C101_EVENT_DAYS - 1)).isoformat()
    if rows is None:
        if not require_data_file(101, name, db):
            return
        try:
            conn = sqlite3.connect(db)
            rows = []
            for runner, t in (("live", "live_gate_history"), ("demo", "demo_gate_history")):
                rows += [(runner, ts, raw) for ts, raw in conn.execute(
                    f"SELECT timestamp, l5_positioning_checks FROM {t} "
                    f"WHERE timestamp >= ? AND l5_positioning_checks IS NOT NULL", (since,))]
            conn.close()
        except Exception as e:
            flag(101, name, "WARNING", "data/apex.db:live_gate_history", f"could not query: {e}")
            return
    shares = l5_error_shares(rows)
    bad = sorted((k, v) for k, v in shares.items()
                 if k[1] >= since_event and v[1] >= _C101_MIN_ROWS and v[0] / v[1] >= _C101_BAD_SHARE)
    for (runner, session, sub), (e, n) in bad:
        flag(101, name, "WARNING", f"backend/gate/l5_positioning.py:{sub}",
             f"{runner} {session}: {sub} errored on {e} of {n} L5 rows ({e / n:.0%}); the options or price group "
             f"is deciding `unavailable` on a data error. Read the rows' reasons and the source fields "
             f"(source, alpaca_error) before the next session.")
    worst = {}
    for (runner, session, sub), (e, n) in shares.items():
        if n >= _C101_MIN_ROWS and (runner not in worst or e / n > worst[runner][0]):
            worst[runner] = (e / n, session, sub, e, n)
    if shares:
        flag(101, name, "INFO", "data/apex.db:l5_positioning_checks",
             f"worst session share in {_C101_TALLY_DAYS} days (sessions with at least {_C101_MIN_ROWS} rows): "
             + ("; ".join(f"{r} {w[1]} {w[2]} {w[3]}/{w[4]} ({w[0]:.0%})" for r, w in sorted(worst.items()))
                or "no session with enough rows"))


_C102_EVENT_DAYS = 2      # the window of an event (sessions today and yesterday)


def entries_past_a_failed_rule(rows) -> list[tuple]:
    """(book, timestamp, ticker, failed rules) for each executed row whose rule_states hold a FAIL."""
    import json
    out = []
    for book, ts, ticker, raw in rows:
        try:
            states = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            continue
        failed = sorted(k for k, v in states.items() if v == "fail")
        if failed:
            out.append((book, ts, ticker, failed))
    return out


def check102(rows=None, today: date | None = None) -> None:
    """
    CHECK 102 — an entry past a failed rule (2026-11-28, with the pre-rotation fix scoped as phase 4a M5; learning step 2).

    Founding case: since phase 3 split exit_cooloff_win (2026-10-31) the pre-rotation filter in both runners checked
    exited_tickers only, so a TP/TSL winner in its 168 h window reached L3-L6 with the rule failed. Live SPG on
    2026-11-17: L6 approved six times; only the sector cap stopped the entry. Execution places an order on the chain's
    outcome without reading rule_states, so nothing after the chain would have refused it. Base before the fix: 0 of
    111 live and 0 of 108 demo executed rows with rule_states carry a FAIL.
      CRITICAL  an executed row of live's (gate_decision TRADE_EXECUTED) in the trailing _C102_EVENT_DAYS days whose
                rule_states hold a FAIL, one finding for each entry, so each is mailed once; INFO once the ledger holds what was
                done about it (critical_ledger.acted_on, 2026-12-30).
      WARNING   the same in demo, whose money is not real.
      INFO      the count over all rows with rule_states.
    `rows`: (book, timestamp, ticker, rule_states) of executed rows, for tests; None reads both gate tables.
    """
    from datetime import timedelta
    name = "Entry past a failed rule"
    db = REPO / "data/apex.db"
    today = today or date.today()
    since_event = (today - timedelta(days=_C102_EVENT_DAYS - 1)).isoformat()
    if rows is None:
        if not require_data_file(102, name, db):
            return
        try:
            conn = sqlite3.connect(db)
            rows = []
            for book, tbl in (("live", "live_gate_history"), ("demo", "demo_gate_history")):
                rows += [(book, ts, tk, raw) for ts, tk, raw in conn.execute(
                    f"SELECT timestamp, ticker, rule_states FROM {tbl} "
                    f"WHERE gate_decision = 'TRADE_EXECUTED' AND rule_states IS NOT NULL AND rule_states != ''")]
            conn.close()
        except Exception as e:
            flag(102, name, "WARNING", "data/apex.db:live_gate_history", f"could not query: {e}")
            return
    from audit.critical_ledger import acted_on
    hits = entries_past_a_failed_rule(rows)
    for book, ts, ticker, failed in hits:
        if ts[:10] >= since_event:
            where = f"data/apex.db:{book}_gate_history:{ticker}:{ts[:16]}"
            done = acted_on(102, where) if book == "live" else None
            flag(102, name, "INFO" if done else "CRITICAL" if book == "live" else "WARNING", where,
                 f"{book} {ticker} {ts[:16]}: executed with {', '.join(failed)} failed; an order was placed on a "
                 f"candidate a rule had stopped. Read the row's path (pre_rotation, the runner's pre-chain checks) "
                 f"and the position before the next session." + (f" Acted on: {done}" if done else ""))
    flag(102, name, "INFO", "data/apex.db:live_gate_history",
         f"{len(hits)} executed row(s) with a failed rule in {len(rows)} executed rows with rule_states (both books)")


_C105_EVENT_DAYS     = 2    # window (UTC dates today and yesterday), as CHECKs 101/102
_C105_UNFINISHED_MIN = 60   # a cycle started longer ago than this with no outcome never finished


def check105(db=None, now=None) -> None:
    """
    CHECK 105 — Gate cycle raised (2026-12-07, found while building R176 a's fallback role, the prerequisite read in
    vault raw/notes/2026-12/2026-12-03-apex-6b-broad-catch-places-prep.md item 1; built the same day, riktning Niclas).

    A cycle that raises records `error: …` in gate_cycles.outcome (backend/gate/cycle.run_recorded) and re-raises to
    APScheduler; nothing read the outcome (cycle_watch reads starts, CHECKs 80/85 count starts), so a live runner
    raising every cycle stopped trading with no mail. R176 a made one such path explicit: get_sectors() raises
    RosterUnavailable when the roster file and its last good copy both fail. Base at build: 1,694 rows, all `ok`.
      WARNING   a cycle raised in the trailing _C105_EVENT_DAYS UTC days, keyed job and date; or a cycle started more than
                _C105_UNFINISHED_MIN minutes ago in the window with no outcome (killed or hung mid-cycle); or the table
                cannot be read.
      INFO      cycles read in the window and the error count.
    The first scheduled raise of each book's UTC day also mails at the raise (gate/cycle._mail_first_raise, 2026-12-07);
    this check is the day's count. Live's was CRITICAL until 2026-12-30: a cycle that raises buys nothing, and an order it
    may have placed first is CHECK 66's, a position with no row.
    `db`/`now` for tests; SKIPPED without apex.db.
    """
    from collections import defaultdict
    from datetime import datetime, timedelta, timezone
    name = "Gate cycle raised"
    db = db or REPO / "data/apex.db"
    if not require_data_file(105, name, db):
        return
    now = now or datetime.now(timezone.utc)
    since = (now.date() - timedelta(days=_C105_EVENT_DAYS - 1)).isoformat()
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute("SELECT id, job, started_at, outcome FROM gate_cycles WHERE started_at >= ? "
                                "AND trigger = 'scheduler' ORDER BY started_at", (since,)).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        flag(105, name, "WARNING", "data/apex.db:gate_cycles",
             f"did not evaluate: gate_cycles unreadable ({type(e).__name__}: {e}); raised cycles are unknown, not absent")
        return
    raised = defaultdict(list)
    unfinished = []
    for cid, job, started, outcome in rows:
        if outcome and outcome.startswith("error:"):
            raised[(job, started[:10])].append((started, outcome))
        elif outcome is None and datetime.fromisoformat(started) < now - timedelta(minutes=_C105_UNFINISHED_MIN):
            unfinished.append((cid, job, started))
    for (job, day), hits in sorted(raised.items()):
        book = "live" if job == "run_live_gate" else "demo"
        flag(105, name, "WARNING", f"data/apex.db:gate_cycles:{job}:{day}",
             f"{book} {day}: {len(hits)} cycle(s) raised, {hits[0][0][11:16]}..{hits[-1][0][11:16]} UTC; first: "
             f"{hits[0][1][:200]}. A cycle may raise after placing an order: read logs/ and the broker before the next session.")
    for cid, job, started in unfinished:
        flag(105, name, "WARNING", f"data/apex.db:gate_cycles:{cid}",
             f"{job} cycle started {started[:16]} UTC has no outcome after {_C105_UNFINISHED_MIN} min "
             f"(killed or hung mid-cycle)")
    flag(105, name, "INFO", "data/apex.db:gate_cycles",
         f"{len(rows)} scheduler cycle(s) since {since}, {sum(len(h) for h in raised.values())} raised, "
         f"{len(unfinished)} unfinished")


# ── CHECK 111 — Midday audit run ─────────────────────────────────────────────
_C111_SINCE = "2026-12-21"   # first day of the Windows task "APEX audit publish"
_C111_DAYS = 7


def check111(today: date | None = None) -> None:
    """
    The midday audit run happened and succeeded on every day of the last week (2026-12-21; riktning 2026-12-20,
    Niclas: "Det räcker med 2: kl 12 och 22:33"). The Windows task "APEX audit publish" runs scripts/audit_publish.sh
    at 12:00 Stockholm every day, weekends included, and the script writes logs/audit_publish_<date>.log with a
    final `end: rc=N` line. Same pattern as CHECK 82's cycle-watch log: a later run reads the earlier days, so a
    task that was unregistered, failed or did not start shows at the next run of either kind.

      WARNING  a day from _C111_SINCE to yesterday (Stockholm) with no log, or with no `end: rc=0` line; INFO from its
               fourth day (event_level): a noon that is past cannot be run

    Today is not judged (before 12:00 the run is not due). The opener's reader of the same gap is vault
    layer_gate.py, which reads a newest published day older than yesterday as stale.
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    name = "Midday audit run"
    today = today or datetime.now(ZoneInfo("Europe/Stockholm")).date()
    days = [today - timedelta(days=i) for i in range(_C111_DAYS, 0, -1)]
    days = [d for d in days if d.isoformat() >= _C111_SINCE]
    if not days:
        nothing_to_judge(111, name, "audit/checks_gate.py:_C111_SINCE", "no day due since the task's first day")
        return
    for d in days:
        log = REPO / "logs" / f"audit_publish_{d.isoformat()}.log"
        text = log.read_text(errors="replace") if log.exists() else ""
        ends = re.findall(r"end: rc=(\d+)", text)
        if not text:
            flag(111, name, event_level(d.isoformat(), today), "scripts/windows/APEX-audit-publish.xml",
                 f"{d}: no midday audit run (no logs/{log.name}) — task unregistered or failing, or the PC was off; "
                 f"a fix that day showed first at the evening run, or on Monday after a weekend")
        elif "0" not in ends:
            flag(111, name, event_level(d.isoformat(), today), "scripts/audit_publish.sh",
                 f"{d}: the midday audit run did not succeed (rc {', '.join(ends) or 'never written: killed or hung'}); "
                 f"see logs/{log.name}")
    return  # clean: every due day has a run ending rc=0 (or a WARNING above names the day)


# ── CHECK 112 — Drift read wake ──────────────────────────────────────────────
_C112_MIN = 30


def check112(db_path: Path | None = None) -> None:
    """
    The wake of R205 (d) (2026-12-21; R205 a, Niclas 2026-12-18: "men spara idén tills någon sektor stängt 30 affärer
    då"): the drift monitor is retired; its idea, a per-sector outcome parity read of live against demo on the same
    signals inside the T7 monthly read, waits until a sector has _C112_MIN closed trades in both books, the sample the
    retired monitor needed (its ROLLING_N). Live counts the canonical sample (db.live_sample_predicate since
    live_account_since); demo counts outcomes WIN, LOSS and EXPIRED.

      INFO     WAKE: a sector at or past _C112_MIN in both books, named, with both counts: run (d) in that month's T7
               read, then retire this check
      INFO     otherwise the sector nearest the bar (the lower of its two counts), so each run shows it read
      WARNING  the database unreadable (did not evaluate)
    """
    from backend import db as bdb
    name = "Drift read wake (R205 d)"
    if db_path is None:
        db_path = REPO / "data/apex.db"
        if not require_data_file(112, name, db_path):
            return
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            since = bdb.live_sample_since()
            live = dict(conn.execute(f"SELECT sector, COUNT(*) FROM live_trades WHERE timestamp >= ? AND "
                                     f"{bdb.live_sample_predicate()} GROUP BY sector", (since,)).fetchall())
            demo = dict(conn.execute("SELECT sector, COUNT(*) FROM trades WHERE outcome IN ('WIN', 'LOSS', 'EXPIRED') "
                                     "GROUP BY sector").fetchall())
        finally:
            conn.close()
    except Exception as e:   # sqlite3.Error, or the live config unreadable (live_account_since)
        flag(112, name, "WARNING", "data/apex.db", f"did not evaluate: {type(e).__name__}: {e}")
        return
    both = {s: (live.get(s, 0), demo.get(s, 0)) for s in set(live) | set(demo)}
    ready = sorted(s for s, (lv, dm) in both.items() if min(lv, dm) >= _C112_MIN)
    for s in ready:
        lv, dm = both[s]
        flag(112, name, "INFO", "data/apex.db",
             f"WAKE: {s} has {lv} closed live trades (since {since}) and {dm} closed demo trades, both >= {_C112_MIN}: "
             f"run R205 (d), the per-sector outcome parity read, in this month's T7 read, then retire CHECK 112")
    if not ready:
        if not both:
            flag(112, name, "INFO", "data/apex.db", "no closed trade in either book")
            return
        s = max(both, key=lambda k: (min(both[k]), sum(both[k])))
        flag(112, name, "INFO", "data/apex.db",
             f"nearest: {s}, live {both[s][0]} / demo {both[s][1]} closed (bar {_C112_MIN} in both)")


def run() -> None:
    check24()
    check25()
    check26()
    check28()
    check29()
    check38()
    check51()
    check54()
    check66()
    check80()
    check81()
    check82()
    check83()
    check84()
    check85()
    check86()
    check87()
    check88()
    check90()
    check91()
    check92()
    check72()
    check93()
    check94()
    check96()
    check97()
    check100()
    check101()
    check102()
    check105()
    check111()
    check112()
