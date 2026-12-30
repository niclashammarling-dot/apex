"""
Sector-domain mechanical checks — CHECKs 5, 27, 36, 41, 42, 43, 57, 63, 65, 71.

Covers: sector name string consistency, GICS classification parity,
L5 POSITIONING sub-check pass rates, new-sector integrity, sector addition completeness,
SIC_TO_SECTOR/SECTORS key parity, Healthcare dilution, posterior saturation,
and the per-sector entry-floor ceiling sweep.
"""
import json
import re
import sqlite3
from datetime import date, timedelta

from audit._audit_core import REPO, flag, nothing_to_judge, require_data_file


# ── The roster (R176 a definition role, 2026-12-14) ───────────────────────────
# data/tickers.json is the only sector definition; config.SECTORS was removed. The checks read the file itself, never
# through ticker_config.get_sectors(), which serves the last good copy when the file is unreadable and would leave a
# check blind the way CHECK 29 was (R176 a's condition).

def _roster(num: int, name: str) -> dict | None:
    """data/tickers.json as stored; None after a WARNING that the check did not evaluate."""
    from backend.ticker_config import RosterUnavailable, _read
    try:
        return _read(REPO / "data" / "tickers.json")
    except RosterUnavailable as e:
        flag(num, name, "WARNING", "data/tickers.json", f"CHECK {num} did not evaluate: the roster is unreadable ({e})")
        return None


# ── CHECK 43 sub-check C (was CHECK 5, merged 2026-12-18) — sector name strings ──

_C5_ROOTS = ("backend", "audit", "frontend/src", "scripts")
_C5_EXT = {".py", ".js", ".jsx", ".ts", ".tsx"}
_C5_WORD = re.compile(r'["\']([A-Z][A-Za-z]{3,30})["\']')


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _near_miss(word: str, canonical: set[str]) -> str | None:
    """The roster key `word` is a misspelling of: same letters in another case, or 1 edit away (2 for keys of 9+)."""
    for c in canonical:
        if word != c and (word.lower() == c.lower() or (len(c) >= 6 and _lev(word, c) <= (2 if len(c) >= 9 else 1))):
            return c
    return None


def _near_miss_scan(num: int, name: str, canonical: set[str]) -> None:
    """
    A quoted sector-shaped string in code that is a near miss of a roster key (data/tickers.json): the class of the
    2026-03-28 founding case (a sector name typo, silent sector mismatch). Was CHECK 5 (redesigned 2026-12-14 at R176's
    definition role: the first form searched config.py for a `SECTORS = [...]` list that never existed and never
    evaluated, found 2026-12-08); merged into CHECK 43 as sub-check C on 2026-12-18 (riktning, Niclas 12-14: "ja slå
    samman på lördag"), since both ask whether the code spells the roster the same everywhere. Spaced display forms
    ("Real Estate", "Health Care") are labels, not keys, and are not read; CHECK 57 reads the one map where a GICS name
    stood in for a key.
    """
    for root in _C5_ROOTS:
        for fpath in sorted((REPO / root).rglob("*")):
            if fpath.suffix not in _C5_EXT or "node_modules" in fpath.parts or not fpath.is_file():
                continue
            for i, line in enumerate(fpath.read_text(errors="ignore").splitlines(), 1):
                for word in _C5_WORD.findall(line):
                    if word not in canonical and (c := _near_miss(word, canonical)):
                        flag(num, name, "WARNING", f"{fpath.relative_to(REPO)}:{i}",
                             f"sub-check C: '{word}' is a near miss of the roster key '{c}' (data/tickers.json)")


# ── CHECK 27 — GICS sector classification parity ─────────────────────────────

def check27():
    """
    Verify each ticker in tickers.json is placed in its correct GICS sector.

    Uses a hardcoded authoritative map — the source of truth is GICS/S&P, not
    yfinance (which can lag reclassifications). Map must be updated manually when
    GICS restructurings occur (last major restructuring: September 2018).

    Prevented by: May 2026 incident where META, V, and MA were left in pre-2018
    sector assignments after the 2018 GICS restructuring.
    """
    GICS_MAP = {
        # Technology (XLK) — V post-2018 GICS stays in IT (payment networks reclassified)
        "AAPL": "Technology", "MSFT": "Technology", "NVDA": "Technology",
        "AMD": "Technology",  "V": "Technology",    "AVGO": "Technology",
        "CRM": "Technology",  "ORCL": "Technology", "ADBE": "Technology",
        "NOW": "Technology",  "QCOM": "Technology", "ANET": "Technology",  # added 2026-08-08
        # Healthcare (XLV)
        "JNJ": "Healthcare", "PFE": "Healthcare", "UNH": "Healthcare",
        "MRNA": "Healthcare", "LLY": "Healthcare",
        "ISRG": "Healthcare", "TMO": "Healthcare",
        # Energy (XLE)
        "EOG": "Energy", "CVX": "Energy", "HAL": "Energy",
        "COP": "Energy", "OXY": "Energy",
        # Industrials (XLI) — ETN/PWR/TT added 2026-08-08
        "CAT": "Industrials", "BA": "Industrials", "GE": "Industrials",
        "HON": "Industrials", "DE": "Industrials",
        "ETN": "Industrials", "PWR": "Industrials", "TT": "Industrials",
        # Financials (XLF)
        "JPM": "Financials", "BAC": "Financials", "GS": "Financials",
        "BLK": "Financials", "MS": "Financials",
        # ConsumerDisc (XLY) — BKNG added 2026-08-08; AMZN removed 2026-05-22
        # (do-not-resuggest: PF 0.118/8 trades, signal-architecture incompatibility —
        # see [[2026-05-22-apex-consumerdic-amzn-removal-floor-correction]])
        "TSLA": "ConsumerDisc", "NKE": "ConsumerDisc",
        "MCD": "ConsumerDisc", "HD": "ConsumerDisc", "BKNG": "ConsumerDisc",
        # ConsumerStaples (XLP)
        "PG": "ConsumerStaples", "KO": "ConsumerStaples", "PEP": "ConsumerStaples",
        "WMT": "ConsumerStaples", "COST": "ConsumerStaples",
        # Communication (XLC) — META and GOOGL post-2018 restructuring
        "GOOGL": "Communication", "META": "Communication", "NFLX": "Communication",
        "DIS": "Communication",   "SPOT": "Communication",
        # Utilities (XLU)
        "DUK": "Utilities", "SO": "Utilities", "AEP": "Utilities",
        "EXC": "Utilities", "NEE": "Utilities",
        # Materials (XLB)
        "LIN": "Materials", "APD": "Materials", "NEM": "Materials",
        "FCX": "Materials", "SHW": "Materials",
        # RealEstate (XLRE)
        "PLD": "RealEstate", "AMT": "RealEstate", "EQIX": "RealEstate",
        "SPG": "RealEstate", "WELL": "RealEstate", "DLR": "RealEstate",
        "O": "RealEstate",   "VTR": "RealEstate",  "PSA": "RealEstate",
        # Semiconductors (SOXX) — added 2026-05-17; expanded 2026-06-14
        "ASML": "Semiconductors", "AMAT": "Semiconductors", "LRCX": "Semiconductors",
        "KLAC": "Semiconductors", "MU": "Semiconductors",
        "MRVL": "Semiconductors", "ON": "Semiconductors", "TER": "Semiconductors",
        "ADI": "Semiconductors",
        # Defense (ITA) — added 2026-05-17; AXON/HWM added 2026-08-08
        # (both GICS industry = Aerospace & Defense, confirmed via yfinance;
        # AXON was misassigned to Industrials in the original candidate list —
        # caught before wiring, same class as the 2026-05-06 V/MA incident)
        "LMT": "Defense", "RTX": "Defense", "NOC": "Defense",
        "GD": "Defense",  "HII": "Defense",
        "AXON": "Defense", "HWM": "Defense",
        # Homebuilders (ITB) — added 2026-05-18; expanded 2026-06-14; GICS: Consumer Discretionary sub-industry
        "DHI": "Homebuilders", "LEN": "Homebuilders", "PHM": "Homebuilders",
        "TOL": "Homebuilders", "NVR": "Homebuilders",
        "MHO": "Homebuilders", "TMHC": "Homebuilders",
        "MTH": "Homebuilders",
        # Transportation (IYT) — added 2026-05-18; expanded 2026-06-14; GICS: Industrials sub-industry
        "UNP": "Transportation", "CSX": "Transportation", "FDX": "Transportation",
        "UPS": "Transportation", "JBHT": "Transportation",
        "WAB": "Transportation", "ODFL": "Transportation", "CHRW": "Transportation",
        "DAL": "Transportation",
    }

    tickers_path = REPO / "data/tickers.json"
    if not tickers_path.exists():
        flag(27, "GICS sector classification parity", "CRITICAL",
             "data/tickers.json", "tickers.json not found")
        return

    universe = json.loads(tickers_path.read_text())

    for apex_sector, meta in universe.items():
        for ticker in meta.get("tickers", []):
            expected = GICS_MAP.get(ticker)
            if expected is None:
                flag(27, "GICS sector classification parity", "WARNING",   # was "WARN", a severity no reader knows (12-18)
                     "data/tickers.json",
                     f"{ticker} has no GICS entry in the audit map — add it when onboarding new tickers")
            elif expected != apex_sector:
                flag(27, "GICS sector classification parity", "CRITICAL",
                     "data/tickers.json",
                     f"{ticker} is in APEX sector '{apex_sector}' but GICS assigns it to '{expected}'; "
                     f"L5 POSITIONING ETF benchmark and sector score will be wrong")


# ── CHECK 36 — L5 POSITIONING sub-check pass rates ────────────────────────────

_C36_NAME = "L5 POSITIONING sub-check pass rates"
_C36_BOOKS = (("live", "live_gate_history"), ("demo", "demo_gate_history"))


def _c36_first_of_day(rows) -> tuple[dict, dict, int, int]:
    """Each (ticker, day)'s first L5 evaluation: ({sub: [ticker-days, passes]}, {pcr mode: ticker-days}, ticker-days, rows).

    A candidate that fails L5 stays a candidate and is evaluated again every cycle; one that passes
    moves on. Measured 2026-12-09 on demo since 09-18: passing ticker-days median 1 row, failing ones
    5.5, so a rate over rows reads 6.1 % where the first evaluation of each day passes 26 %. The unit
    is the ticker-day's first evaluation, the decision the candidate first meets.
    """
    first: dict = {}
    for ts, ticker, raw in rows:                       # ordered by timestamp
        key = (ticker, str(ts)[:10])
        if key in first:
            continue
        try:
            checks = json.loads(raw)
        except Exception:
            continue
        if isinstance(checks, dict):
            first[key] = checks
    counts: dict = {}
    modes: dict = {}
    for checks in first.values():
        for name, result in checks.items():
            c = counts.setdefault(name, [0, 0])
            c[0] += 1
            if isinstance(result, dict) and result.get("pass"):
                c[1] += 1
        pcr = checks.get("put_call_ratio")
        if isinstance(pcr, dict) and pcr.get("pc_ratio") is not None:
            m = pcr.get("threshold_mode") or "unlabelled (before 2026-09-17)"
            modes[m] = modes.get(m, 0) + 1
    return counts, modes, len(first), len(rows)


# The value each L5 sub-check compares with its threshold; a fail without it measured nothing.
_C36_MEASURE = {"put_call_ratio": "pc_ratio", "unusual_calls": "cv_ratio", "volume_accumulation": "ratio",
                "relative_strength": "ticker_return"}
_C36_SHORT = re.compile(r"\bonly \d+|\bno (?:volume|data|history|bars|options)\b|insufficient|not enough|"
                        r"too few|short history|unavailable", re.I)
_C36_SHORT_SHARE = 0.5
# unusual_calls before the options market has traded (2026-12-21, Saturday 12-19 Inkommet 8; the class of CHECK 92's
# first-cycle alert): a "no volume today" fail with 0 contracts within this many minutes of the 09:30 ET open measured a
# session that had not started, not a leg starved of data. Probe scripts/first_cycle_unusual_calls_probe.py: every such
# demo row from 2026-11-16 to 2026-12-14 at 6-26 minutes after the open, the gate cycling every 20.
_C36_OPEN_GRACE_MIN = 30


def _c36_before_options_trade(ts, name: str, r: dict) -> bool:
    """An unusual_calls fail read before the session's options had traded (_C36_OPEN_GRACE_MIN)."""
    if name != "unusual_calls" or r.get("reason") != "no volume today" or r.get("n_contracts_today") not in (0, None):
        return False
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    t = datetime.fromisoformat(str(ts))
    t = (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(ZoneInfo("America/New_York"))   # stored UTC
    return 0 <= (t - t.replace(hour=9, minute=30, second=0, microsecond=0)).total_seconds() / 60 < _C36_OPEN_GRACE_MIN


def _c36_shortfalls(rows) -> dict:
    """{sub-check: [non-error fails, of which a data shortfall]} over each ticker-day's first evaluation (R053 a).

    A shortfall is a fail that measured nothing: the sub-check's compared value is absent, or its reason says the
    data ran short ("only 8 trading days", "no volume today"). Founding case: VA's short-history return silenced the
    leg on 62 % and 75 % of `signals` rows in July and August 2026 while the pass rate read 22 %, above the floor.
    An unusual_calls fail before the options market traded (_c36_before_options_trade) is neither: the first
    evaluation of a day is the session's first cycle, and its "no volume today" is the clock, not the data."""
    first: dict = {}
    for ts, ticker, raw in rows:
        key = (ticker, str(ts)[:10])
        if key in first:
            continue
        try:
            checks = json.loads(raw)
        except Exception:
            continue
        if isinstance(checks, dict):
            first[key] = (ts, checks)
    out: dict = {}
    for ts, checks in first.values():
        for name, r in checks.items():
            if not isinstance(r, dict) or r.get("pass") or "error" in r:
                continue
            if _c36_before_options_trade(ts, name, r):
                continue
            c = out.setdefault(name, [0, 0])
            c[0] += 1
            measure = _C36_MEASURE.get(name)
            c[1] += bool((measure and r.get(measure) is None) or _C36_SHORT.search(str(r.get("reason", ""))))
    return out


def _c36_pcr_table(rows) -> str:
    """The collector's table of the source the book's per-ticker rows were decided on (yfinance's to 2026-12-23,
    Alpaca's since: R237 a). Rows older than the `source` field are yfinance's."""
    from backend.db import PCR_HISTORY_TABLES
    last = "yfinance"
    for _ts, _ticker, raw in rows:
        try:
            r = json.loads(raw).get("put_call_ratio") or {}
        except (TypeError, ValueError, AttributeError):
            continue
        if r.get("threshold_mode") == "per_ticker_p25" and r.get("source") in PCR_HISTORY_TABLES:
            last = r["source"]
    return PCR_HISTORY_TABLES[last]


def _c36_universe_below_p25(conn, since: str, table: str) -> tuple[int, int]:
    """Collector rows dated `since` onward below pcr_baseline's estimator built from the rows before
    their day: the share the per-ticker P25 passes across the whole universe, beside the gate's."""
    from backend.gate.pcr_baseline import PCR_DESIGN_PCT, PCR_SHRINK_K
    import numpy as np
    hist = conn.execute(
        f"SELECT ticker, date, pcr FROM {table} "
        "WHERE is_dislocation = 0 AND pcr IS NOT NULL ORDER BY date").fetchall()
    tables: dict = {}
    below = n = 0
    for ticker, day, pcr in hist:
        if day < since:
            continue
        if day not in tables:
            before = [(t, p) for t, d, p in hist if d < day]
            if not before:
                tables[day] = None
            else:
                pooled = float(np.percentile([p for _, p in before], PCR_DESIGN_PCT))
                by: dict = {}
                for t, p in before:
                    by.setdefault(t, []).append(p)
                tables[day] = (pooled, {
                    t: (len(x) / (len(x) + PCR_SHRINK_K)) * float(np.percentile(x, PCR_DESIGN_PCT))
                    + (PCR_SHRINK_K / (len(x) + PCR_SHRINK_K)) * pooled for t, x in by.items()})
        if tables[day] is None:
            continue
        pooled, tab = tables[day]
        n += 1
        below += pcr < tab.get(ticker, pooled)
    return below, n


def check36(today: date | None = None):
    """
    L5 POSITIONING sub-check pass rates must all be above a dead-weight floor, per book.

    A 2-of-N gate can absorb a permanently-failing sub-check without surfacing
    it in aggregate pass rate. L5 POSITIONING ran as 2-of-3 for its entire operational life
    while the architecture said 2-of-4 — insider_cluster had 0% pass rate over
    101 evaluations, invisible at the gate level.

    Rewritten 2026-12-09 (Niclas: "rätta den nu, inte 12-19"). Until then it read `signals`,
    which only the demo runner writes (backend/gate/gate_runner.py:115), named no book or PCR
    mode, and counted cycle rows: the 12-08 WARNING "put_call_ratio passed 9/196 (4.6 %)" was
    demo's per-ticker P25 on 31 ticker-days, of which 8 passed. Now:
      - each book from its own gate history (live_gate_history, demo_gate_history), read-only;
      - the unit is each ticker-day's first L5 evaluation (_c36_first_of_day);
      - the INFO line names the book and the PCR threshold modes it measured;
      - demo's per-ticker P25 rate sits beside the universe's share under the same estimator
        over the same window (the deciding source's table), so a gap between the two is visible;
      - a book with no L5 row in the window says so (nothing to judge), never a silent return.
    WARNING: a sub-check under 5 % of at least 10 ticker-days in a book, or a table it cannot read.
    WARNING (fail reasons, R053 a, 2026-12-18): a sub-check whose non-error fails are mostly a data shortfall
    (_c36_shortfalls), at least 10 of them in the window.
    """
    MIN_DAYS       = 10
    DEAD_THRESHOLD = 0.05
    WINDOW_DAYS    = 30

    db = REPO / "data/apex.db"
    if not require_data_file(36, _C36_NAME, db):
        return
    today = today or date.today()
    cutoff = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    until = (today + timedelta(days=1)).isoformat()      # a replay at a past `today` reads its window only (12-18)

    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    except Exception as e:
        flag(36, _C36_NAME, "WARNING", "data/apex.db", f"could not open apex.db read-only: {e!r}")
        return
    try:
        for book, table in _C36_BOOKS:
            try:
                rows = conn.execute(
                    f"SELECT timestamp, ticker, l5_positioning_checks FROM {table} "
                    "WHERE l5_positioning_checks IS NOT NULL AND timestamp >= ? AND timestamp < ? ORDER BY timestamp",
                    (cutoff, until)).fetchall()
            except Exception as e:
                flag(36, _C36_NAME, "WARNING", f"data/apex.db:{table}",
                     f"{book}: did not evaluate, could not query {table}: {e!r}")
                continue
            counts, modes, days, n_rows = _c36_first_of_day(rows)
            if not counts:
                flag(36, _C36_NAME, "INFO", f"data/apex.db:{table}",
                     f"{book}: no L5 POSITIONING evaluation since {cutoff}, nothing to judge")
                continue
            mode_txt = ", ".join(f"{m} {k}" for m, k in sorted(modes.items())) or "no PCR value"
            rates = "; ".join(f"{name} {p}/{t} ({100 * p / t:.0f}%)"
                              for name, (t, p) in sorted(counts.items()))
            line = (f"{book} (PCR mode by ticker-day: {mode_txt}): {days} ticker-days, {n_rows} rows "
                    f"since {cutoff}; first evaluation of each day passed: {rates}")
            if book == "demo" and modes.get("per_ticker_p25"):
                pcr_table = _c36_pcr_table(rows)
                try:
                    below, n_u = _c36_universe_below_p25(conn, cutoff, pcr_table)
                    t, p = counts.get("put_call_ratio", [0, 0])
                    line += (f". PCR per-ticker P25: gate {p}/{t}"
                             f"{f' ({100 * p / t:.0f}%)' if t else ''}, universe {below}/{n_u}"
                             f"{f' ({100 * below / n_u:.0f}%)' if n_u else ''} below the same estimator "
                             f"({pcr_table})")
                except Exception as e:
                    flag(36, _C36_NAME, "WARNING", f"data/apex.db:{pcr_table}",
                         f"demo: the universe comparison did not evaluate: {e!r}")
            flag(36, _C36_NAME, "INFO", f"data/apex.db:{table}", line)
            for name, (total, passes) in sorted(counts.items()):
                if total >= MIN_DAYS and passes / total < DEAD_THRESHOLD:
                    mode_note = f", PCR mode {mode_txt}" if name == "put_call_ratio" else ""
                    flag(36, _C36_NAME, "WARNING", f"data/apex.db:{table}",
                         f"{book}{mode_note}: L5 POSITIONING sub-check '{name}' passed {passes}/{total} "
                         f"ticker-days ({100 * passes / total:.1f}%, first evaluation of each day) over "
                         f"{WINDOW_DAYS}d — likely dead weight; review base-rate assumption for the APEX universe")
            for name, (fails, short) in sorted(_c36_shortfalls(rows).items()):
                if short >= MIN_DAYS and short / fails > _C36_SHORT_SHARE:
                    flag(36, _C36_NAME, "WARNING", f"data/apex.db:{table}",
                         f"{book}: L5 POSITIONING sub-check '{name}' failed on a data shortfall on {short} of its "
                         f"{fails} non-error fails ({100 * short / fails:.0f}%, first evaluation of each day) over "
                         f"{WINDOW_DAYS}d: the leg is silent, not measuring; its pass rate does not show it")
    finally:
        conn.close()


# ── CHECK 41 — New-sector integrity (Semiconductors, Defense) ─────────────────

def _sector_integrity(num: int, expected: dict[str, str]) -> None:
    """Each sector in the roster with its ETF, and not in EXCLUDED_SECTORS (CHECK 41 and 42)."""
    name = "New-sector integrity"
    roster = _roster(num, name)
    if roster is None:
        return
    from backend.config import EXCLUDED_SECTORS
    for sector, etf in expected.items():
        if sector not in roster:
            flag(num, name, "CRITICAL", "data/tickers.json", f'"{sector}" missing from the roster — sector removed or renamed')
        elif roster[sector].get("etf") != etf:
            flag(num, name, "CRITICAL", "data/tickers.json",
                 f'{sector} ETF is {roster[sector].get("etf")!r}, not {etf} — regime signal will track wrong benchmark')
        if sector in EXCLUDED_SECTORS:
            flag(num, name, "CRITICAL", "backend/config.py",
                 f'"{sector}" found in EXCLUDED_SECTORS — sweep-validated sector blocked at L1')


def check41():
    """
    New-sector integrity — Semiconductors and Defense: each in the roster (data/tickers.json; config.SECTORS until
    2026-12-14) with ETF SOXX and ITA, and neither in EXCLUDED_SECTORS.

    Prevented by: 2026-05-17 sector expansion sweep. Both sectors passed PF > 1.0
    at the baseline L3 SCORE threshold 0.70. Isolated threshold sweep (2026-05-18) confirmed:
    Semiconductors PF 1.431 at 0.70 (all tickers positive); Defense PF 1.692 at
    0.70, floor at 0.75 removed (22 trades, portfolio-sweep contamination).
    Silent removal or ETF drift would resume evaluating them under the wrong
    regime signal. Until 2026-12-14 the ETF test was a text search for "SOXX" anywhere in config.py.
    """
    _sector_integrity(41, {"Semiconductors": "SOXX", "Defense": "ITA"})


# ── CHECK 42 — New-sector integrity (Homebuilders, Transportation) ────────────

def check42():
    """
    New-sector integrity — Homebuilders and Transportation: each in the roster with ETF ITB and IYT, and neither in
    EXCLUDED_SECTORS.

    No SECTOR_THRESHOLD_FLOORS entries for either sector — both run at baseline
    0.70. Isolated sweep (2026-05-18): Homebuilders PF 1.727 at 0.70 (126 trades,
    5-year distributed edge); Transportation PF 1.47 at 0.70 (17 trades).
    Portfolio sweep non-monotonicity confirmed as slot-competition artifact —
    isolated sweep is the validated methodology for per-sector threshold decisions.
    """
    _sector_integrity(42, {"Homebuilders": "ITB", "Transportation": "IYT"})


# ── CHECK 43 — Sector addition completeness ───────────────────────────────────

def check43():
    """
    Verify that every sector in the roster (data/tickers.json; config.SECTORS until 2026-12-14, which missed the 10
    roster-only tickers) is fully wired into all dependent systems. Two sub-checks:

      A. Company names — every ticker in the roster has an entry in
         frontend/src/companyNames.js. Missing names silently show blank/ticker-only
         labels in the sector grid, trade log, watchlist, and positions views.

      B. Regime classification — every sector in the roster appears in either
         CYCLICAL or DEFENSIVE in backend/sector_regime.py. Unclassified sectors get
         regime_alignment=0.1 (worst possible rotation score) in all market conditions
         and are excluded from cyclical/defensive avg in regime detection.

    Prevented by: 2026-05-23 incident where Homebuilders and Transportation were added
    to SECTORS and the frontend grid but missed companyNames.js and CYCLICAL, causing
    blank company labels and permanent regime_alignment=0.1 for both sectors.

      C. Sector name strings (was CHECK 5, merged 2026-12-18): a quoted string in backend/, audit/, frontend/src or
         scripts/ that is a near miss of a roster key is a WARNING (_near_miss_scan).
    """
    # ── Sub-check A: company names ─────────────────────────────────────────────
    roster = _roster(43, "Sector addition completeness")
    if roster is None:
        return
    names_path = REPO / "frontend/src/companyNames.js"
    tickers_in_sectors = {t for cfg in roster.values() for t in cfg["tickers"]}

    if names_path.exists():
        names_text = names_path.read_text()
        for ticker in sorted(tickers_in_sectors):
            if not re.search(rf"\b{re.escape(ticker)}:", names_text):   # a substring test read ON in "HON:" (12-14)
                flag(43, "Sector addition completeness", "WARNING",
                     "frontend/src/companyNames.js",
                     f'ticker {ticker} has no company name entry — blank label in grid, trade log, and positions views')

    # ── Sub-check B: regime classification ────────────────────────────────────
    regime_path = REPO / "backend/sector_regime.py"
    regime_text = regime_path.read_text()

    cyclical_match  = re.search(r'CYCLICAL\s*=\s*\{([^}]+)\}',  regime_text)
    defensive_match = re.search(r'DEFENSIVE\s*=\s*\{([^}]+)\}', regime_text)
    cyclical  = set(re.findall(r'"([^"]+)"', cyclical_match.group(1)))  if cyclical_match  else set()
    defensive = set(re.findall(r'"([^"]+)"', defensive_match.group(1))) if defensive_match else set()
    classified = cyclical | defensive

    sector_names = set(roster)

    for sector in sorted(sector_names):
        if sector not in classified:
            flag(43, "Sector addition completeness", "CRITICAL",
                 "backend/sector_regime.py",
                 f'sector "{sector}" not in CYCLICAL or DEFENSIVE — regime_alignment=0.1 '
                 f'in all non-neutral regimes; excluded from cyclical/defensive avg')

    # ── Sub-check C: sector name strings (was CHECK 5) ────────────────────────
    _near_miss_scan(43, "Sector addition completeness", sector_names)


# ── CHECK 57 — SIC_TO_SECTOR / SECTORS parity ────────────────────────────────

def check57():
    """
    Assert every sector name used in SIC_TO_SECTOR (backend/regime/ipo_sentiment.py)
    exists as a key in the roster (data/tickers.json; config.SECTORS until 2026-12-14), and flag any key with
    zero SIC mappings.

    Prevented: SIC_TO_SECTOR used GICS names ("Health Care", "Information Technology",
    "Communication Services", "Real Estate", "Consumer Discretionary", "Consumer
    Staples") while SECTORS uses apex's own keys ("Healthcare", "Technology",
    "Communication", "RealEstate", "ConsumerDisc", "ConsumerStaples"). The mismatch
    caused _confirm_listings to silently drop every IPO in 6 of 11 sectors —
    total_ipos read 3 when it should have been 8, with no error anywhere.
    """
    roster = _roster(57, "SIC_TO_SECTOR/SECTORS parity")
    if roster is None:
        return
    try:
        from backend.regime.ipo_sentiment import SIC_TO_SECTOR
    except Exception as e:
        flag(57, "SIC_TO_SECTOR/SECTORS parity", "WARNING",
             "backend/regime/ipo_sentiment.py",
             f"could not import SIC_TO_SECTOR: {e}")
        return

    sector_keys = set(roster)
    sic_sectors = {s for _, s in SIC_TO_SECTOR}

    unknown = sic_sectors - sector_keys
    if unknown:
        flag(57, "SIC_TO_SECTOR/SECTORS parity", "CRITICAL",
             "backend/regime/ipo_sentiment.py",
             f"SIC_TO_SECTOR references sector(s) not in SECTORS: {sorted(unknown)} — "
             f"_confirm_listings silently drops these IPOs (roster keys={sorted(sector_keys)})")

    unmapped = sector_keys - sic_sectors
    if unmapped:
        flag(57, "SIC_TO_SECTOR/SECTORS parity", "INFO",
             "backend/regime/ipo_sentiment.py",
             f"SECTORS key(s) with no SIC_TO_SECTOR mapping: {sorted(unmapped)} — "
             f"these sectors can never register IPO activity")


# ── CHECK 63 — Healthcare composite dilution monitor ──────────────────────────


# ── Market-wide-decline suppression for the dilution monitors (2026-09-11) ────
# CHECKs 63/67/68/69 measure one thing: did adding tickers to a sector dilute
# its composite avg_score below a floor pinned to the pre-addition baseline?
# Since 2026-08-10 they have been firing on something else — a market-wide
# composite decline across most sectors (found 2026-09-01 by querying
# sector_snapshots directly; 8 of 11 sectors with data sat below 75% of their
# own 60-day peak on 2026-09-11, Defense at 25%). A dilution diagnosis in that
# regime is a confound, and nightly CRITICAL emails that are true-but-
# misattributed train the reader to ignore the channel.
#
# Discharge condition is mechanical, not remembered: while at least half of
# the sectors with data are "depressed" (current avg_score < DEPRESSED_RATIO ×
# their own trailing PEAK_WINDOW_DAYS peak), dilution findings are recorded at
# severity SUPPRESSED — still a triggered row (the floor IS breached, the
# registry's last_triggered still advances), but not a CRITICAL/WARNING, so
# no alert email and no fixer pass. When the market recovers and fewer than
# half the sectors are depressed, the same findings return to CRITICAL/WARNING
# with no one having to lift anything.

DEPRESSED_RATIO   = 0.75
PEAK_WINDOW_DAYS  = 60
_decline_cache: dict = {}
# Each sector's newest level is found once for all sectors (2026-12-30). Asked for again on every row of the table, as it was, it read 58,865
# rows as many times over: three of the audit's four to five minutes, on each night and before each push that found a sector under its floor.
_LEVEL_AND_PEAK = """
    WITH last AS (
        SELECT sector, MAX(timestamp) AS timestamp FROM sector_snapshots GROUP BY sector
    ), cur AS (
        SELECT s.sector, s.avg_score FROM sector_snapshots s JOIN last USING (sector, timestamp)
    ), pk AS (
        SELECT sector, MAX(avg_score) AS peak FROM sector_snapshots
        WHERE timestamp >= date('now', ?) GROUP BY sector
    )
    SELECT cur.sector, cur.avg_score, pk.peak
    FROM cur JOIN pk USING (sector) WHERE pk.peak > 0
"""


def _market_wide_decline() -> tuple[bool, str]:
    """Return (suppress?, one-line evidence). Cached per run."""
    if "v" in _decline_cache:
        return _decline_cache["v"]
    db = REPO / "data/apex.db"
    result = (False, "no data")
    if db.exists():
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = conn.execute(_LEVEL_AND_PEAK, (f"-{PEAK_WINDOW_DAYS} days",)).fetchall()
            conn.close()
            depressed = [r[0] for r in rows if r[1] < DEPRESSED_RATIO * r[2]]
            total = len(rows)
            suppress = total > 0 and len(depressed) * 2 >= total
            result = (suppress,
                      f"{len(depressed)}/{total} sectors below {DEPRESSED_RATIO:.0%} of their "
                      f"{PEAK_WINDOW_DAYS}d peak ({', '.join(sorted(depressed))})")
        except Exception as e:
            result = (False, f"decline query failed: {e}")
    _decline_cache["v"] = result
    return result


def _dilution_flag(check_num: int, name: str, sev: str, file_line: str, finding: str) -> None:
    suppress, evidence = _market_wide_decline()
    if suppress and sev in ("CRITICAL", "WARNING"):
        flag(check_num, name, "SUPPRESSED", file_line,
             f"[{sev} suppressed — market-wide decline: {evidence}. This monitor measures "
             f"ticker-addition dilution; the floor breach is currently attributable to the "
             f"broad decline, not the additions. Lifts itself when fewer than half the sectors "
             f"are depressed.] {finding}")
    else:
        flag(check_num, name, sev, file_line, finding)


def check63():
    """
    Monitor Healthcare avg_score for dilution from the ISRG/TMO addition (2026-07-01).

    Baseline: 0.6736 — Healthcare avg_score with the original 5-ticker list, recorded
    2026-07-01 immediately before adding ISRG and TMO.  This baseline is FIXED and
    must not become a rolling window; a sustained drop below it IS the dilution signal,
    not noise to be averaged away.

    Thresholds (applied to the most recent sector_snapshots reading):
      - avg_score < 0.60  → WARNING: meaningful dilution from 0.6736 baseline;
        investigate ISRG/TMO signal quality before the next gate cycle.
      - avg_score < 0.55  → CRITICAL: at a neutral posterior (~0.55), adjusted_score ≈ 0.30,
        below ALLOCATION_ENTRY_THRESHOLD (0.37) — floor failures likely in live gate.
        Action: remove ISRG and TMO via ticker_config.remove_ticker() and diagnose
        signal history before re-adding.

    Single-day readings below threshold are meaningful (threshold gap from baseline is
    wide enough that noise does not reach it).  Retires when Healthcare's post-addition
    composite has been stable above WARN_FLOOR + 0.02 (currently 0.62) for 30 consecutive
    trading days.  SYK addition is gated on the same condition — if WARN_FLOOR changes,
    update the SYK/ABBV revisit trigger in CHECKS.md to match.
    """
    # Ported 2026-10-21 onto _dilution_monitor: the same composite-without-the-additions rule as
    # 67/68/69 (a copy of the old logic would keep CHECK 63's "remove ISRG and TMO" action on a
    # level the additions did not cause; vault 2026-10-14 dilution-monitor article).
    _dilution_monitor(63, "Healthcare", "ISRG/TMO", 0.6736, "2026-07-01",
                      warn_floor=0.60, crit_floor=0.55,
                      confirm_note="SYK addition is gated on this monitor staying clear.")


# ── CHECKs 67/68/69 — 2026-08-08 sector-addition dilution monitors ───────────
# Same instrument as CHECK 63, generalized. Each of the three sectors touched
# by the 2026-08-08 expansion got at least one MIXED-shape candidate (weak 20d/
# strong 90d excess vs. its own sector ETF) — the confirmation-window condition
# on those tickers is this monitor staying clear, mirroring the SYK/CHECK 63
# gating precedent. Fixed baselines pinned immediately before addition.

def _without_added(db, sector: str, added: str, avg_score: float) -> float | None:
    """The sector composite with the added tickers taken out: the snapshot's avg_score plus the
    gap between the original tickers' and all tickers' latest signal_score (last 3 days). None
    when either group has no recent signal. The latest row per ticker survives prune_signals
    (it keeps each ticker's 10 most recent rows), so the read is not the pruned-history bias the
    2026-10-14 measurement met."""
    names = [x.strip() for x in added.split("/")]
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)   # read-only since 2026-12-18
        rows = conn.execute("""
            SELECT ticker, signal_score FROM (
                SELECT ticker, signal_score,
                       ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY timestamp DESC) AS rn
                FROM signals WHERE sector = ? AND timestamp >= datetime('now', '-3 days'))
            WHERE rn = 1
        """, (sector,)).fetchall()
        conn.close()
    except Exception:
        return None
    allv = [s for _, s in rows if s is not None]
    orig = [s for t, s in rows if s is not None and t not in names]
    if not orig or len(orig) == len(allv):
        return None
    return avg_score + (sum(orig) / len(orig) - sum(allv) / len(allv))


def _dilution_monitor(check_num: int, sector: str, added: str, baseline: float,
                       baseline_date: str, warn_floor: float, crit_floor: float,
                       confirm_note: str) -> None:
    db = REPO / "data/apex.db"
    if not require_data_file(check_num, f"{sector} composite dilution monitor", db):
        return
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)   # read-only since 2026-12-18
        row = conn.execute("""
            SELECT avg_score, timestamp
            FROM sector_snapshots
            WHERE sector = ?
            ORDER BY timestamp DESC
            LIMIT 1
        """, (sector,)).fetchone()
        conn.close()
    except Exception as e:
        flag(check_num, f"{sector} composite dilution monitor", "WARNING",
             "data/apex.db:sector_snapshots", f"could not query sector_snapshots: {e}")
        return

    if row is None:
        return
    avg_score, ts = row[0], row[1]
    without = _without_added(db, sector, added, avg_score)

    floor = crit_floor if avg_score < crit_floor else warn_floor if avg_score < warn_floor else None
    if floor is not None and without is not None and without < floor:
        # Level, not dilution (2026-10-21): the composite without the additions breaches the same
        # floor, so removing them (this monitor's action) would not clear it. On 10-20 all three
        # monitors fired CRITICAL this way (Industrials: added 0.307 vs original 0.302).
        # Nothing to judge, not a line a night (2026-12-23): the additions of July and August are cleared, the level is the market's.
        nothing_to_judge(check_num, f"{sector} composite dilution monitor",
                         "data/apex.db:sector_snapshots",
                         f"{sector} avg_score={avg_score:.4f} (at {ts}) below {floor}, and {without:.4f} without "
                         f"{added}: the breach does not come from the additions (they move it {avg_score - without:+.4f}); "
                         f"removing them would not clear it")
        return
    cf = f" Without {added}: {without:.4f}." if without is not None else f" Without {added}: not computable (no recent signals)."

    if avg_score < crit_floor:
        _dilution_flag(check_num, f"{sector} composite dilution monitor", "CRITICAL",
             "data/apex.db:sector_snapshots",
             f"{sector} avg_score={avg_score:.4f} (at {ts}) is below critical floor {crit_floor}; "
             f"baseline was {baseline} on {baseline_date} (pre-{added}). "
             f"At neutral posterior (~0.55), adjusted_score ≈ {avg_score * 0.55:.3f}, "
             f"below ALLOCATION_ENTRY_THRESHOLD 0.37.{cf} Action: remove {added} via "
             f"ticker_config.remove_ticker() and diagnose signal history before re-adding.")
    elif avg_score < warn_floor:
        _dilution_flag(check_num, f"{sector} composite dilution monitor", "WARNING",
             "data/apex.db:sector_snapshots",
             f"{sector} avg_score={avg_score:.4f} (at {ts}) dropped below {warn_floor}; "
             f"baseline was {baseline} on {baseline_date} (pre-{added}). "
             f"Investigate {added} signal quality in sector_snapshots before next gate cycle.{cf} "
             f"{confirm_note}")


def check67():
    """
    Industrials composite dilution monitor — ETN/PWR/TT added 2026-08-08 (5→8 tickers).

    Baseline: 0.6009, pinned 2026-08-08 immediately before addition. WARNING < 0.53,
    CRITICAL < 0.48 (baseline-relative gap matches CHECK 63's ~0.07/~0.12 spacing).
    TT is the confirmation-flagged ticker in this sector (weak-20d/strong-90d shape
    vs XLI — pullback-in-trend read, not yet confirmed). Retires with CHECK 68/69
    under the shared 30-consecutive-trading-day-above-WARN_FLOOR+0.02 condition.
    """
    _dilution_monitor(67, "Industrials", "ETN/PWR/TT", 0.6009, "2026-08-08",
                       warn_floor=0.53, crit_floor=0.48,
                       confirm_note="TT's confirmation-window flag depends on this staying clear.")


def check68():
    """
    Defense composite dilution monitor — AXON/HWM added 2026-08-08 (5→7 tickers).

    Baseline: 0.7169, pinned 2026-08-08 immediately before addition. WARNING < 0.65,
    CRITICAL < 0.60. Both AXON and HWM are confirmation-flagged (weak-20d/strong-90d
    shape vs ITA). Note AXON was corrected from Industrials to Defense at addition
    time — GICS industry is Aerospace & Defense per yfinance, same as HWM/LMT/RTX/NOC/GD/HII;
    the original candidate list had it misclassified.
    """
    _dilution_monitor(68, "Defense", "AXON/HWM", 0.7169, "2026-08-08",
                       warn_floor=0.65, crit_floor=0.60,
                       confirm_note="AXON's and HWM's confirmation-window flags depend on this staying clear.")


def check69():
    """
    Technology composite dilution monitor — ANET added 2026-08-08 (11→12 tickers).

    Baseline: 0.6257, pinned 2026-08-08 immediately before addition. WARNING < 0.56,
    CRITICAL < 0.51. ANET is confirmation-flagged (weak-20d/strong-90d shape vs XLK).
    """
    _dilution_monitor(69, "Technology", "ANET", 0.6257, "2026-08-08",
                       warn_floor=0.56, crit_floor=0.51,
                       confirm_note="ANET's confirmation-window flag depends on this staying clear.")


# ── CHECK 65 — Posterior saturation monitor ───────────────────────────────────

# This check's own thresholds, not the model's — surfaced here and in CHECKS.md so a
# change is a visible decision. The model's clamp, decay and LR guard are imported from
# regime_bayes at call time so the check self-invalidates if the model moves.
CHECK65_PIN_STREAK_CRIT  = 2     # consecutive ceiling-pinned sessions before a touch is a ratchet
CHECK65_DIVERGENCE_PRE   = 0.90  # conviction level at which conviction/momentum divergence is named
CHECK65_DIVERGENCE_AGG   = 0.55  # aggregate below which conviction is no longer tracking momentum
CHECK65_FLOOR_CUTOFF     = 0.5   # below this a binding clamp is the floor, not saturation

_LR_FIELDS = ("lr_ticker", "lr_etf", "lr_rs", "lr_ipo", "lr_rank")


def _lr_decomposition(rec: dict) -> tuple[float, str | None, float | None]:
    """
    Combined LR applied today and the single term that contributed the most lift.

    The dominant term is the largest LR above 1.0 — the product is what moves the
    posterior, so naming any one term is a pointer for the reader, not an attribution.
    Returns (product, dominant_name, dominant_value); dominant is None when nothing lifts.
    """
    product = 1.0
    terms: list[tuple[str, float]] = []
    for k in _LR_FIELDS:
        v = rec.get(k)
        if isinstance(v, (int, float)) and v > 0:
            product *= float(v)
            terms.append((k, float(v)))
    lifting = [t for t in terms if t[1] > 1.0]
    if not lifting:
        return product, None, None
    name, val = max(lifting, key=lambda kv: kv[1])
    return product, name, val


def _nyse_sessions(first: str, last: str) -> tuple[list[str], str]:
    """
    NYSE session dates in [first, last], and the basis used.

    Falls back to weekdays-only when pandas_market_calendars is unavailable, and says
    so — a fallback that looks like the real thing is how a holiday becomes a gap.
    """
    try:
        import pandas_market_calendars as mcal
        sched = mcal.get_calendar("NYSE").schedule(start_date=first, end_date=last)
        return [d.isoformat() for d in sched.index.date], "NYSE sessions"
    except Exception:
        d0, d1 = date.fromisoformat(first), date.fromisoformat(last)
        out, d = [], d0
        while d <= d1:
            if d.weekday() < 5:
                out.append(d.isoformat())
            d += timedelta(days=1)
        return out, "weekdays (pandas_market_calendars unavailable — holidays not modelled)"


def _ceiling_pin_streak(records: list[dict], sector: str, upto: str,
                        ceil_cutoff: float) -> dict:
    """
    Consecutive *sessions* ending at `upto` on which `sector` was pinned at the ceiling.

    The spine is the NYSE session calendar, not the trace's own dates. A session with no
    trace row is `unknown` and **breaks** the streak rather than being bridged: the trace
    is written by eod_regime, so a missing row means the regime pipeline did not run that
    session, and a streak walked over trace dates alone under-reports duration in exactly
    that case — silently, and worst when the pipeline itself was broken. Found 2026-09-25:
    Healthcare 08-18 → 08-25 is six sessions but only five trace rows, and one of those
    five (2026-08-23) is a *Sunday* catch-up run that bridged the two missing weekday
    sessions 08-20 and 08-21 invisibly.

    Off-session rows (weekend/holiday catch-up runs) are counted and reported, not used as
    links. Duplicate (date, sector) rows collapse to the last written, matching CHECK 71 (retired 2026-12-17).
    Gap detection itself belongs to CHECK 77 — this only refuses to hide a gap.

    Returns {streak, unknown_before, off_session_rows, basis}: `unknown_before` is the run
    of row-less sessions immediately preceding the break, so the reader can tell a genuine
    end of pin from a pipeline gap.
    """
    by_date: dict[str, dict] = {}
    for r in records:
        if r.get("sector") == sector and r.get("date"):
            by_date[r["date"]] = r
    if not by_date:
        return {"streak": 0, "unknown_before": 0, "off_session_rows": 0, "basis": "no rows"}

    sessions, basis = _nyse_sessions(min(by_date), upto)
    session_set     = set(sessions)
    # `upto` anchors the walk even when it is not itself a session — a weekend catch-up run
    # is the day being reported on, so it can be the anchor; it is never a link below.
    idx = [d for d in sessions if d <= upto]
    if upto not in session_set:
        idx.append(upto)

    streak, unknown_before, i = 0, 0, len(idx) - 1
    visited_from = upto
    while i >= 0:
        visited_from = idx[i]
        r = by_date.get(idx[i])
        if r is None:
            break                          # row-less session: unknown, not a link
        pre = r.get("pre_clamp_posterior")
        if r.get("clamp_binding") and isinstance(pre, (int, float)) and pre > ceil_cutoff:
            streak += 1
            i -= 1
        else:
            break                          # genuine end of the pin
    while i >= 0 and by_date.get(idx[i]) is None:
        unknown_before += 1                # size the gap the streak stopped at
        visited_from = idx[i]
        i -= 1

    # Off-session rows are reported only where they bear on this streak: inside the span
    # the walk actually looked at. A Sunday catch-up sitting in the gap is the thing that
    # made the old trace-date walk bridge it.
    off_session = sum(1 for d in by_date
                      if d not in session_set and visited_from <= d <= upto and d != upto)
    return {"streak": streak, "unknown_before": unknown_before,
            "off_session_rows": off_session, "basis": basis}


def _regime_books() -> list[str]:
    """The books that buy by the regime layer; a file that cannot be read counts as one that does."""
    out = []
    for book in ("live", "demo"):
        try:
            on = json.loads((REPO / f"data/{book}_config.json").read_text()).get("l1_eligibility_regime_on", True)
        except (OSError, ValueError):
            on = True
        if on:
            out.append(book)
    return out


def _lower_bar_was_open(conn: sqlite3.Connection, book: str, sector: str, day: str) -> bool:
    """
    Whether `book` asked the watchlist's lower bar of names of `sector` that day. The gate takes them in at it only while the
    rotation forecast names the sector, and each name it takes in so stands in the book's history with pre_rotation = 1.
    A day the gate has no rows for is not known, and counts as open.
    """
    rows, lower = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(pre_rotation = 1 AND sector = ?), 0) FROM {book}_gate_history "
        "WHERE date(timestamp) = ?", (sector, day)).fetchone()
    return lower > 0 or rows == 0


def _moves_a_purchase(sector: str, upto: str, books: list[str], allocations: dict[str, float]) -> tuple[bool, str]:
    """
    Whether a too-high level for `sector` can change what one of `books` buys, and the words for it.

    Two ways it can: a name of the sector has a score over the lowest bar the book asks (l3_score.bar, the lock's own:
    the sector's calibrated threshold, 15 % lower for a watchlist name on a day the pre-rotation path was open for the
    sector, _lower_bar_was_open), or the sector holds the highest allocation, which every other sector's cap is a ratio to (sector_caps._bayesian_weight).
    Each name's highest score of the newest day with scores is taken, so a name that was over at any poll counts.
    What cannot be read counts as a way it can: the severity is lowered on evidence only.
    """
    top = max(allocations.values(), default=0.0)
    if top > 0 and allocations.get(sector, 0.0) >= top:
        return True, f"{sector} holds the highest allocation, which every other sector's cap is a ratio to."
    try:
        from backend.gate.l3_score import bar
        conn = sqlite3.connect(f"file:{REPO / 'data/apex.db'}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT ticker, MAX(signal_score), date(timestamp) FROM signals WHERE sector = ? AND date(timestamp) = "
                "(SELECT MAX(date(timestamp)) FROM signals WHERE sector = ?) GROUP BY ticker", (sector, sector)).fetchall()
            thresholds = dict(conn.execute("SELECT sector, threshold FROM ticker_thresholds").fetchall())
            watched    = {r[0] for r in conn.execute("SELECT ticker FROM watchlist")}
            lower      = {b: _lower_bar_was_open(conn, b, sector, rows[0][2]) for b in books} if rows else {}
        finally:
            conn.close()
        due = _nyse_sessions((date.fromisoformat(upto) - timedelta(days=7)).isoformat(), upto)[0][-1]
        if not rows or rows[0][2] < due:
            raise LookupError(f"no score of {sector} since {due}")
        nearest = None
        for book in books:
            cfg = json.loads((REPO / f"data/{book}_config.json").read_text())
            for ticker, score, _ in rows:
                need = (bar(sector, thresholds, cfg["l3_score_threshold_min"], lower[book] and ticker in watched)
                        if cfg["l3_score_threshold_on"] else 0.0)
                if nearest is None or score - need > nearest[0]:
                    nearest = (score - need, ticker, score, need, book)
    except (sqlite3.Error, OSError, ValueError, KeyError, LookupError, ImportError) as e:
        return True, f"Whether a name of {sector} reaches a bar could not be read ({e!r}), so the severity stands."
    gap, ticker, score, need, book = nearest
    if gap >= 0:
        return True, f"{ticker} is over {book}'s bar ({score:.4f} against {need:.4f}), so the level can let a purchase through."
    return False, (f"It moves no purchase: no name of {sector} reaches a bar (nearest {ticker}, {score:.4f} against {need:.4f} "
                   f"in {book}), and another sector holds the highest allocation.")


def check65():
    """
    Posterior saturation monitor — reports ceiling pins by *duration*, and conviction/
    momentum divergence *independently* of them.

    Reads regime_signal_trace.jsonl, appended daily by regime_bayes.py. The stored
    posterior in sector_posterior_history is always the clamped value; only
    pre_clamp_posterior reveals when the clamp is binding.

    Two findings, evaluated independently — they are not alternatives, and the pair is
    the interesting state:

      - **Ceiling pin.** clamp_binding with pre_clamp above CHECK65_FLOOR_CUTOFF. The
        floor side (0.05 binding on a depressed sector) is the regime gate working, not
        saturation, and is skipped — the first real-data run on 2026-09-11 flagged six
        floor-clamps as CRITICAL "exceeded ceiling" at posterior 0.04. Severity is
        duration, not the touch: WARNING on a single session, CRITICAL from
        CHECK65_PIN_STREAK_CRIT consecutive sessions, because a pin persists through the
        stored posterior. Once pinned, the next session's prior is
        POSTERIOR_DECAY × ceiling + (1 − POSTERIOR_DECAY) × base, so a much smaller
        combined LR re-saturates — the detail line prints that re-saturation LR next to
        the combined LR actually applied. A sustained pin is therefore partly
        self-sustaining: today's prior carries yesterday's evidence, and for the
        persistent terms (ticker recovery status changes slowly, sector IPO share is a
        30-day window) that is the same evidence counted again.

      - **Conviction/momentum divergence.** pre_clamp above CHECK65_DIVERGENCE_PRE while
        aggregate_score is below CHECK65_DIVERGENCE_AGG: maximum conviction on decaying
        momentum, a rotation candidate. Before 2026-09-25 this was the `elif` arm of the
        pin branch and so could never fire while the clamp was binding — which is exactly
        when it matters. Healthcare 2026-08-25 (aggregate 0.546) and 2026-09-01 (0.478)
        were both reported as pins with LR-calibration advice instead. CRITICAL when it
        coincides with a pin, WARNING alone.

    The detail line names the term that actually dominated today's product. It used to
    name lr_ipo_raw unconditionally — a fossil of the founding 2026-07-16 incident
    (ipo_share 1.0 → lr_ipo_raw 205.6), which Laplace smoothing and the LR cap fixed. It
    printed "lr_ipo_raw=1.0; check all LR formulas for uncapped range" on 2026-09-23,
    where the dominant term was lr_ticker=4.0 and no LR had been near LR_WARN_CEIL in the
    whole trace. Stale remediation text is the CHECK 81 failure repeated.

    CRITICAL is held to what the layer can do (2026-12-29, Energy of 12-28: 0.95 beside a score of 0.43, and none of its
    five names over live's bar): where the level can move no purchase (_moves_a_purchase) the line is a WARNING and says why.

    Host-only; SKIPPED in CI. Fires on the latest date present in the trace.

    Judged while a book buys by the regime layer, and each line names it (2026-12-27; Niclas: "Frågan är om vi ska pausa den då
    eftersom regimlagret är pausat i demo"). Live does until it takes demo's form; the day neither does, the check has nothing to
    judge and says so, and it wakes by itself if one takes the layer up again.
    """
    books = _regime_books()
    if not books:
        nothing_to_judge(65, "posterior saturation monitor", "data/live_config.json:l1_eligibility_regime_on",
                         "no book buys by the regime layer; wakes when one does")
        return
    trace_path = REPO / "data" / "regime_signal_trace.jsonl"
    if not require_data_file(65, "posterior saturation monitor", trace_path):
        return
    try:
        from backend.regime.regime_bayes import (
            LR_WARN_CEIL, POSTERIOR_CLAMP_CEIL, POSTERIOR_DECAY,
        )
    except Exception as e:
        flag(65, "posterior saturation monitor", "WARNING", "backend/regime/regime_bayes.py",
             f"could not import POSTERIOR_CLAMP_CEIL / POSTERIOR_DECAY / LR_WARN_CEIL: {e} — "
             f"check did not evaluate")
        return

    records = []
    for line in trace_path.read_text(errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except Exception:
            continue
    if not records:
        flag(65, "posterior saturation monitor", "WARNING", "data/regime_signal_trace.jsonl",
             "trace file present but no parseable rows — check did not evaluate")
        return

    latest_date    = max(r.get("date", "") for r in records)
    n_sectors      = len({r.get("sector") for r in records if r.get("date") == latest_date})
    base_prior     = 1.0 / max(n_sectors, 1)
    pinned_prior   = POSTERIOR_DECAY * POSTERIOR_CLAMP_CEIL + (1.0 - POSTERIOR_DECAY) * base_prior
    # LR needed to lift a post-pin prior back over the ceiling, in odds terms.
    resat_lr = ((POSTERIOR_CLAMP_CEIL / (1.0 - POSTERIOR_CLAMP_CEIL))
                / (pinned_prior / (1.0 - pinned_prior)))

    # Duplicate (date, sector) rows (same-day re-runs) collapse to the last written,
    # matching CHECK 71 (retired 2026-12-17) — without this a re-run emits the same finding twice.
    today_rows: dict[str, dict] = {}
    for r in records:
        if r.get("date") == latest_date and r.get("sector"):
            today_rows[r["sector"]] = r

    allocations = {k: r["allocation"] for k, r in today_rows.items() if isinstance(r.get("allocation"), (int, float))}

    def held(sev: str, sector: str, uncapped: bool) -> tuple[str, str]:
        """
        A level that can move no purchase is INFO: nothing can be done about it, and a WARNING that stands holds every
        layer above (R189). It is read at each run, so it is told the day a name comes over a bar. A term past its
        ceiling is a formula at fault wherever the names stand, and stays a WARNING. The words go on the line either way.
        """
        moves, why = _moves_a_purchase(sector, latest_date, books, allocations)
        if moves:
            return sev, " " + why
        to = "WARNING" if uncapped else "INFO"
        return to, f" {why}" + (f" {to} for that reason, else {sev}." if to != sev else "")

    for _sector, r in sorted(today_rows.items()):
        sector    = r.get("sector", "?")
        pre       = r.get("pre_clamp_posterior")
        aggregate = r.get("aggregate_score")
        alloc     = r.get("allocation")
        if not isinstance(pre, (int, float)):
            continue

        pinned    = bool(r.get("clamp_binding")) and pre > CHECK65_FLOOR_CUTOFF
        diverging = (pre > CHECK65_DIVERGENCE_PRE
                     and isinstance(aggregate, (int, float))
                     and aggregate < CHECK65_DIVERGENCE_AGG)
        if not pinned and not diverging:
            continue

        product, dom_name, dom_val = _lr_decomposition(r)
        prior = r.get("decayed_prior")
        where = (f"aggregate={aggregate:.4f}" if isinstance(aggregate, (int, float)) else "aggregate=?")
        if isinstance(alloc, (int, float)):
            where += f", allocation={alloc:.4f}"
        where += f" (the layer decides in {' and '.join(books)})"
        dom = (f"dominant {dom_name}={dom_val:g}" if dom_name else "no term above 1.0")
        uncapped = dom_val is not None and dom_val >= LR_WARN_CEIL

        if pinned:
            st     = _ceiling_pin_streak(records, sector, latest_date, CHECK65_FLOOR_CUTOFF)
            streak = st["streak"]
            sev    = "CRITICAL" if streak >= CHECK65_PIN_STREAK_CRIT else "WARNING"
            detail = (
                f"{sector}: ceiling pin, session {streak} — pre_clamp={pre:.4f} > "
                f"{POSTERIOR_CLAMP_CEIL} on {latest_date}, {where}. "
                f"prior={prior if prior is None else f'{prior:.4f}'} × combined LR {product:.2f} "
                f"({dom}). "
            )
            if uncapped:
                detail += (f"{dom_name} is at or past LR_WARN_CEIL {LR_WARN_CEIL} — that term's "
                           f"formula has escaped calibration; start there. ")
            else:
                detail += (f"No term reached LR_WARN_CEIL {LR_WARN_CEIL}: the lift is the product, "
                           f"not one formula. ")
            if streak >= CHECK65_PIN_STREAK_CRIT:
                detail += (f"After a pinned session the prior decays only to {pinned_prior:.4f}, so "
                           f"combined LR {resat_lr:.2f} re-saturates — a pin this long is carrying "
                           f"yesterday's evidence forward, and the slow-moving terms (ticker recovery "
                           f"status, 30-day IPO share) are being counted again.")
            else:
                detail += (f"Single session; {CHECK65_PIN_STREAK_CRIT} consecutive escalates, because "
                           f"from a pinned prior only combined LR {resat_lr:.2f} is needed again.")
            if st["unknown_before"]:
                detail += (f" Streak is a floor, not the duration: the {st['unknown_before']} "
                           f"session(s) before it have no trace row, so the pin there is unknown "
                           f"and the walk stopped rather than bridging it — see CHECK 77 for the "
                           f"regime-pipeline gap.")
            if st["off_session_rows"]:
                detail += (f" {st['off_session_rows']} off-session trace row(s) for this sector "
                           f"(weekend/holiday catch-up) were counted but not used as links.")
            if not st["basis"].startswith("NYSE"):
                detail += f" Session basis: {st['basis']}."
            sev, why = held(sev, sector, uncapped)
            detail += why
            flag(65, "posterior saturation monitor", sev, "data/regime_signal_trace.jsonl", detail)

        if diverging:
            sev, why = held("CRITICAL" if pinned else "WARNING", sector, uncapped)
            detail = (
                f"{sector}: conviction/momentum divergence — pre_clamp={pre:.4f} > "
                f"{CHECK65_DIVERGENCE_PRE} while {where} on {latest_date}"
                f"{' and the ceiling clamp is binding' if pinned else ''}. "
                f"Maximum conviction on decaying momentum; rotation candidate. "
                f"Sector allocation cancels out of per-position sizing "
                f"(_compute_bayesian_multipliers divides by the level ticker_allocations "
                f"multiplies back) and survives only in sector_caps._bayesian_weight, which is "
                f"a ratio to the top sector — so read live exposure from open positions in this "
                f"sector before treating this as a capital problem.{why}"
            )
            flag(65, "posterior saturation monitor", sev, "data/regime_signal_trace.jsonl", detail)


def run() -> None:
    check27()
    check36()
    check41()
    check42()
    check43()
    check57()
    check63()
    check65()
    check67()
    check68()
    check69()
