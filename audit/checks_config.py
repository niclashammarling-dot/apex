"""
Config-domain mechanical checks — CHECKs 4, 9, 11, 13, 21, 37, 40, 113.

Covers: demo/live key parity, threshold value bounds, NaN/null pipeline,
undisclosed config changes, overflow increment range, promote exclusion
integrity, config key wiring coverage, and what the three books share (audit/shared_canon.json).
"""
import ast
import json
import re
import sqlite3
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from audit._audit_core import run_tool, MAY_STAND, REPO, flag, nothing_to_judge, require_data_file, require_source
from backend.gate.lock_codes import upgrade_keys


# ── CHECK 4 — Config parity ───────────────────────────────────────────────────

def check4():
    demo = REPO / "data/demo_config.json"
    live = REPO / "data/live_config.json"
    if not all([require_source(4, "Config parity", p) for p in (demo, live)]):
        return

    demo_keys = set(upgrade_keys(json.loads(demo.read_text())).keys())
    live_keys = set(upgrade_keys(json.loads(live.read_text())).keys())
    # One exception list (2026-10-10): backend/maintenance.py _LIVE_ONLY_KEYS names the keys
    # that legitimately exist on live only, each with a reason; this check used to have none,
    # so `live_account_since` (the 07-07 reset date, listed there) was a standing WARNING.
    from backend.maintenance import _LIVE_ONLY_KEYS

    for k in demo_keys - live_keys:
        flag(4, "Config parity", "WARNING", "data/live_config.json:—",
             f"key '{k}' in demo but missing from live")
    for k in live_keys - demo_keys - _LIVE_ONLY_KEYS:
        flag(4, "Config parity", "WARNING", "data/demo_config.json:—",
             f"key '{k}' in live but missing from demo")


# ── CHECK 9 — Config value drift ─────────────────────────────────────────────

def check9():
    """Each value in a book's file is the one its tests were read at (audit/PARAMETERS.json, which the settings page shows as well), and a change of it
    has said why. Until 2026-12-30 six bounds written by hand in the spring stood here, "in dead zone" and "beyond portfolio capacity" among them, which
    the tests of December had gone past; the registry was held to the files by a test alone, and that sees what is committed, not what the page saved."""
    name, registry = "Config value drift", REPO / "audit/PARAMETERS.json"
    files = {book: REPO / f"data/{book}_config.json" for book in ("demo", "live")}
    if not all([require_source(9, name, p) for p in (*files.values(), registry)]):
        return
    known = json.loads(registry.read_text())["parameters"]
    for book, p in files.items():
        for key, val in upgrade_keys(json.loads(p.read_text())).items():
            row = known.get(f"data/{book}_config.json:{key}")
            if row and row["value"] != val:
                flag(9, name, "WARNING", f"data/{book}_config.json:{key}", f"{key} is {val!r}, and what is known of it was read at {row['value']!r}: a value no "
                     "test stands behind, or a registry left behind (audit/PARAMETERS.json)")
    _unsaid_values()


def _unsaid_values() -> None:
    """Every value a commit of the last week changed in a book's file has its reason: the key is named in the commit's message, or it stands in demo's list
    (data/config_book_differences.json). Until 2026-12-27 the subject line was asked for a word like "pct" or an arrow: five commits whose messages explained
    every key stood as INFO for a week each, and one that explained nothing would have passed on the word."""
    name, files = "Config value drift", ("data/demo_config.json", "data/live_config.json")
    try:
        d = json.loads((REPO / "data/config_book_differences.json").read_text())
        listed = set(d.get("differences", {})) | {r.get("key") for r in d.get("next", [])}
    except (OSError, ValueError):
        listed = set()
    cutoff = (date.today() - timedelta(days=7)).isoformat()
    recent = run_tool(9, name, ["git", "log", f"--since={cutoff}", "--no-merges", "--format=%h", "--", *files])
    for sha in recent.stdout.split() if recent else []:
        said, changed = run_tool(9, name, ["git", "log", "-1", "--format=%B", sha]), set()
        for f in files:
            sides = [run_tool(9, name, ["git", "show", f"{rev}:{f}"], ok_rc=(0, 128)) for rev in (f"{sha}~1", sha)]      # 128: the file was not there yet
            if said is None or None in sides:
                return
            was, now = (json.loads(r.stdout) if r.returncode == 0 else {} for r in sides)
            changed |= {k for k in was.keys() | now.keys() if was.get(k) != now.get(k)}
        if unsaid := sorted(k for k in changed if k not in said.stdout and k not in listed):
            flag(9, name, "WARNING", "data/*_config.json:—",
                 f"{sha} changes {', '.join(unsaid)}, and neither its message nor demo's list says why")


# ── CHECK 11 — NaN/null config pipeline ──────────────────────────────────────

def check11():
    # Every frontend/src .jsx since 2026-12-18 (it read App.jsx for `val`/`e.target.value` by name; the settings
    # form reads `const raw = e.target.value` a line above its parseFloat, which the names never matched).
    for app in sorted((REPO / "frontend/src").rglob("*.jsx")):
        if "node_modules" in app.parts:
            continue
        lines = app.read_text().splitlines()
        rel = app.relative_to(REPO)
        for i, line in enumerate(lines, 1):
            for arg in re.findall(r"parseFloat\(\s*([\w.]+)\s*\)", line):
                window = "\n".join(lines[max(0, i - 4):i])
                from_input = arg == "e.target.value" or arg == "val" or re.search(
                    rf"\b{re.escape(arg)}\s*=\s*e\.target\.value", window)
                if from_input and f'{arg} === ""' not in line and "handleChange" not in line:
                    flag(11, "NaN/null pipeline", "WARNING", f"{rel}:{i}",
                         f"parseFloat({arg}) of an input value without an empty-string guard")

    eligibility = REPO / "backend/gate/l1_eligibility.py"
    if eligibility.exists():
        text = eligibility.read_text()
        keys = ["l1_eligibility_macro_event_days", "l2_risk_earnings_days",
                "l1_eligibility_vix_max", "l1_eligibility_cooloff_hours"]
        for i, line in enumerate(text.splitlines(), 1):
            for k in keys:
                if f'cfg.get("{k}",' in line or f"cfg.get('{k}'," in line:
                    flag(11, "NaN/null pipeline", "WARNING", f"backend/gate/l1_eligibility.py:{i}",
                         f"cfg.get({k!r}, default) — default won't fire for stored None")


# ── CHECK 13 — Undisclosed config changes ────────────────────────────────────

def check13():
    """
    For each config file, show what changed in its most recent commit, unless a message names it: the commit's own or a
    later one's, naming every changed key.

    Until 2026-12-23 only later commits were read, and the word "config:" in any of them was enough. So c66e02a, whose own
    message lists its seven keys with old and new value, warned seven times that night, and went quiet the next morning
    on another commit's "config: none changed".
    """
    for config_file in ["data/demo_config.json", "data/live_config.json"]:
        path = REPO / config_file
        if not path.exists():
            continue

        result = run_tool(13, "Undisclosed config changes",
                          ["git", "log", "-1", "--format=%H|%as|%s", "--", config_file])
        if result is None:
            return
        if not result.stdout.strip():
            continue

        parts = result.stdout.strip().split("|", 2)
        if len(parts) < 3:
            continue
        last_sha, commit_date, last_msg = parts

        try:
            age_days = (date.today() - date.fromisoformat(commit_date)).days
            if age_days > 3:
                continue
        except Exception:
            continue

        # `{sha}^` on a root commit exits 128 legitimately — no parent, first
        # version of the file; that is "nothing to diff", not a tool failure.
        prev_result = run_tool(13, "Undisclosed config changes",
                               ["git", "log", "-1", "--format=%H", f"{last_sha}^", "--", config_file],
                               ok_rc=(0, 128))
        if prev_result is None:
            return
        prev_sha = prev_result.stdout.strip() or f"{last_sha}^"

        curr_r = run_tool(13, "Undisclosed config changes", ["git", "show", f"{last_sha}:{config_file}"])
        prev_r = run_tool(13, "Undisclosed config changes", ["git", "show", f"{prev_sha}:{config_file}"])
        if curr_r is None or prev_r is None:
            return
        try:
            curr = upgrade_keys(json.loads(curr_r.stdout))
            prev = upgrade_keys(json.loads(prev_r.stdout))
        except json.JSONDecodeError:
            continue

        changed_keys = [
            k for k in set(prev) | set(curr)
            if prev.get(k, "<absent>") != curr.get(k, "<absent>")
        ]
        if not changed_keys:
            continue

        told = run_tool(13, "Undisclosed config changes", ["git", "log", "--format=%B", f"{prev_sha}..HEAD"])
        if told is None:
            return
        messages = told.stdout.lower()
        for k in sorted(k for k in changed_keys if k.lower() not in messages):
            old_val = prev.get(k, "<absent>")
            new_val = curr.get(k, "<absent>")
            flag(13, "Undisclosed config change", "WARNING",
                 f"{config_file}:—",
                 f"{k}: {old_val} → {new_val} (in {last_sha[:8]}: \"{last_msg[:50]}\")")


# ── CHECK 21 — Overflow quant increment range ─────────────────────────────────

def check21():
    """
    l2_risk_overflow_step must be present in both demo and live config JSON
    files and within a sensible range (0.01–0.25). Outside this band the
    escalating threshold either becomes meaningless (too small) or immediately
    unreachable (too large).
    """
    demo = REPO / "data/demo_config.json"
    live = REPO / "data/live_config.json"
    for label, path in [("demo_config", demo), ("live_config", live)]:
        if not path.exists():
            continue
        try:
            val = upgrade_keys(json.loads(path.read_text())).get("l2_risk_overflow_step")
        except Exception as e:
            flag(21, "Overflow increment range", "WARNING", f"data/{path.name}:l2_risk_overflow_step",
                 f"could not parse config: {e}")
            continue
        if val is None:
            flag(21, "Overflow increment range", "WARNING", f"data/{path.name}:l2_risk_overflow_step",
                 "l2_risk_overflow_step missing — overflow logic falls back to hardcoded 0.05")
        elif not (0.01 <= float(val) <= 0.25):
            flag(21, "Overflow increment range", "WARNING", f"data/{path.name}:l2_risk_overflow_step",
                 f"l2_risk_overflow_step={val} outside expected range 0.01–0.25")


# ── CHECK 37 — Promote exclusion integrity ────────────────────────────────────

def check37():
    """
    Promote exclusion integrity — account-size-specific config keys must not
    appear in the promotable set.

    Two structural assertions:
      1. _PROMOTE_EXCLUDE in backend/live_config.py contains "starting_balance" (text check — catches
         accidental removal). l0_portfolio_loss_cap_max was the second key until 2026-11-21, when it left both
         config files (R111 a: the daily cap is L0's share of equity in both books).
      2. demo_thresholds() does not return it at runtime (import check — catches
         the filter being bypassed in code even if the constant looks correct).

    Prevented by: 2026-05-15. Promote wrote starting_balance=2000 into live_config,
    corrupting sector exposure denominator (notional/2000 = 735% projected, sector
    cap 20% → all live trades unconditionally rejected). l0_portfolio_loss_cap_max=$100 would
    have imposed near-zero daily limit on a $100k account.
    """
    REQUIRED = {"starting_balance"}   # l0_portfolio_loss_cap_max left both configs 2026-11-21 (R111 a)
    path = REPO / "backend/live_config.py"
    if not path.exists():
        flag(37, "Promote exclusion integrity", "WARNING",
             "backend/live_config.py", "live_config.py not found")
        return

    text = path.read_text()

    excl_match = re.search(r'_PROMOTE_EXCLUDE\s*=\s*\{([^}]+)\}', text)
    if not excl_match:
        flag(37, "Promote exclusion integrity", "WARNING",
             "backend/live_config.py",
             "_PROMOTE_EXCLUDE not defined — all config keys are promotable")
        return

    excl_body = excl_match.group(1)
    for key in REQUIRED:
        if f'"{key}"' not in excl_body and f"'{key}'" not in excl_body:
            flag(37, "Promote exclusion integrity", "WARNING",
                 "backend/live_config.py",
                 f'"{key}" missing from _PROMOTE_EXCLUDE — Promote will overwrite live value '
                 f'with demo-scale equivalent on next run')

    # Structural check: demo_thresholds() must reference _PROMOTE_EXCLUDE in its body.
    # This catches the bypass case (filter code changed) without importing the module.
    fn_match = re.search(r'def demo_thresholds\(\)[^:]*:(.*?)(?=\ndef |\Z)', text, re.DOTALL)
    if not fn_match:
        flag(37, "Promote exclusion integrity", "WARNING",
             "backend/live_config.py",
             "demo_thresholds() not found — Promote function is missing")
    elif "_PROMOTE_EXCLUDE" not in fn_match.group(1):
        flag(37, "Promote exclusion integrity", "WARNING",
             "backend/live_config.py:demo_thresholds",
             "demo_thresholds() body does not reference _PROMOTE_EXCLUDE — "
             "exclusion filter bypassed; required keys will be promoted")


# ── CHECK 40 — Config coverage audit ─────────────────────────────────────────

def second_values(names, keys) -> list[str]:
    """The names in `names` that are a config key in capitals, bare or with a book's name: a second value for what a book's file holds
    (M12, one value per live fact). CHECK 40 and tests/test_config_keys_derived.py read this one definition."""
    held = {f"{book}{k.upper()}" for k in keys for book in ("", "LIVE_", "DEMO_")}
    return sorted(set(names) & held)


def check40():
    """
    Config coverage audit — three sub-checks:

    A) Wiring coverage: every key in _KEYS (demo_config.py / live_config.py) must
       have at least one consumption hit anywhere in the repo. A recognized key with
       zero hits is the exact failure class that produced the trailing_stop_pct gap:
       key registered, default set, consuming code never read it.

    B) The file gives every key: each _KEYS entry absent or null in data/<book>_config.json is a WARNING: the
       book's entries halt on it at the next cycle (live R090 a/R150 b, demo R162 a), so nothing is bought by a guess. Until 2026-11-30 B parsed
       _defaults() for None values; live's _defaults() left on 2026-11-21 and demo's on 2026-11-30, so the files are
       the only source and B reads them (the sub-check had reported "_defaults() not found" for live since 11-21).

    C) No second value (2026-12-25, M12: "Det kan bara finnas ett rätt svar i live koden"): a module-level name of
       backend/config.py that is a key in capitals, bare or with a book's name, is WARNING. Thirty-three stood there until
       then, three of which a caller that gave no value of its own was answered with. CHECK 53, which asked config.py for
       two of them and the files for two keys B already reads, is folded in here.

    Prevented by: trailing_stop_pct post-mortem (2026-05-17). Third instance of the
    valid-looking silence failure class.
    """

    _SKIP_SEGMENTS = {".venv", "venv", "__pycache__", ".git", "node_modules", "tests"}
    _SKIP_FILES = {
        REPO / "backend/demo_config.py",
        REPO / "backend/live_config.py",
    }

    def _collect_keys(path: Path) -> list:
        text = path.read_text()
        m = re.search(r'_KEYS\s*=\s*\[([^\]]+)\]', text, re.DOTALL)
        if not m:
            return []
        return re.findall(r'"([^"]+)"', m.group(1))

    def _repo_py_files():
        for fpath in REPO.rglob("*.py"):
            if any(seg in fpath.parts for seg in _SKIP_SEGMENTS):
                continue
            if fpath in _SKIP_FILES:
                continue
            yield fpath

    demo_cfg = REPO / "backend/demo_config.py"
    live_cfg  = REPO / "backend/live_config.py"

    if not demo_cfg.exists() or not live_cfg.exists():
        flag(40, "Config coverage audit", "WARNING",
             "backend/demo_config.py,backend/live_config.py",
             "one or both config modules missing — cannot run coverage check")
        return

    demo_keys = _collect_keys(demo_cfg)
    live_keys = _collect_keys(live_cfg)

    if not demo_keys and not live_keys:
        flag(40, "Config coverage audit", "WARNING",
             "backend/demo_config.py",
             "_KEYS list not found or empty in both config modules — pattern may have changed")
        return

    all_keys = sorted(set(demo_keys) | set(live_keys))
    repo_texts = [
        (fp, fp.read_text(errors="ignore"))
        for fp in _repo_py_files()
    ]

    for key in all_keys:
        pattern = re.compile(
            rf'''cfg\[["']{re.escape(key)}["']\]|cfg\.get\(["']{re.escape(key)}["']'''
        )
        hits = [fp for fp, text in repo_texts if pattern.search(text)]
        if not hits:
            flag(40, "Config coverage audit", "WARNING",
                 "backend/demo_config.py,backend/live_config.py",
                 f'"{key}" in _KEYS but no cfg["{key}"] or cfg.get("{key}"...) found in repo '
                 f'— recognized key with no consumer (valid-looking silence risk)')

    for label, keys in (("demo", demo_keys), ("live", live_keys)):
        rel = f"data/{label}_config.json"
        try:
            stored = upgrade_keys(json.loads((REPO / rel).read_text()))
        except Exception as e:                        # noqa: BLE001 — reported, never silent
            flag(40, "Config coverage audit", "WARNING", rel,
                 f"missing or unreadable ({str(e)[:80]}) — {label} entries halt at the next cycle until it is restored")
            continue
        for key in keys:
            if stored.get(key) is None:
                flag(40, "Config coverage audit", "WARNING", f"{rel}:{key}",
                     f'"{key}" is in _KEYS but absent or null in {rel} — {label} entries halt at the next cycle '
                     f'(R150 b, R162 a); give it a value in the file')

    if require_source(40, "Config coverage audit", REPO / "backend/config.py"):
        body = ast.parse((REPO / "backend/config.py").read_text(encoding="utf-8")).body
        names = {t.id for n in body for t in (n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, ast.AnnAssign) else [])
                 if isinstance(t, ast.Name)}
        for name in second_values(names, all_keys):
            flag(40, "Config coverage audit", "WARNING", f"backend/config.py:{name}",
                 f"{name} is a second value for a key the books' files hold; a value stands in its file alone (M12)")


# ── CHECK 113 — Shared canon of the three books ──────────────────────────────
_C113_DAYS = 7
_C113_NAME = "Shared canon of the three books"
_C113_CANON = "audit/shared_canon.json"
_C113_REAL_READONLY = {"backend/brokers/alpaca_real.py", "backend/routers/real_router.py"}
# A module of the real book; tests/test_real_divergence_register.py's gate reads the same pattern. Research trades nothing,
# whatever it is named (backtest/real_book_2026_12.py, the test book as full as the real one, 2026-12-23).
REAL_MODULE = re.compile(r"^backend/(?!backtest/)(?:.+/)?(?:real_[a-z0-9_]+|[a-z0-9_]+_real)\.py$")
_ABSENT = "<absent>"


def config_mismatches(live: dict, demo: dict, listed: dict) -> list[str]:
    """Each way the two config files' differences disagree with data/config_book_differences.json, one line each; [] when
    they agree. The CI test (tests/test_config_book_differences.py) and CHECK 113 read this one definition."""
    actual = {k: {"live": live.get(k, _ABSENT), "demo": demo.get(k, _ABSENT)}
              for k in sorted(set(live) | set(demo)) if live.get(k, _ABSENT) != demo.get(k, _ABSENT)}
    out = []
    for k, v in actual.items():
        if k not in listed:
            out.append(f"{k}: live {v['live']!r}, demo {v['demo']!r} differ and are not listed")
        elif {"live": listed[k]["live"], "demo": listed[k]["demo"]} != v:
            out.append(f"{k}: listed live {listed[k]['live']!r} / demo {listed[k]['demo']!r}, "
                       f"files now live {v['live']!r} / demo {v['demo']!r}")
    out += [f"{k}: listed as a difference, but the files agree" for k in listed if k not in actual]
    return out


class _C113Source:
    """The backend's modules as one run reads them: each file parsed once, each name resolved once."""

    def __init__(self, root: Path):
        self.root = root
        self._defs: dict[str, tuple[set[str], dict[str, tuple[str, str]]] | None] = {}
        self._readers: dict[str, tuple[set, set, set]] = {}

    def _module(self, module: str) -> tuple[set[str], dict[str, tuple[str, str]]] | None:
        """(functions and classes defined at top level, {name: (module, name) it is imported from}); None if no file."""
        if module not in self._defs:
            path = self.root / (module.replace(".", "/") + ".py")
            body = ast.parse(path.read_text(encoding="utf-8")).body if path.exists() else None
            self._defs[module] = None if body is None else (
                {n.name for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))},
                {a.asname or a.name: (n.module, a.name) for n in body if isinstance(n, ast.ImportFrom) and n.module
                 for a in n.names})
        return self._defs[module]

    def origin(self, module: str, name: str) -> tuple[str, str]:
        """Where `from module import name` ends: re-exports followed to the module that defines the name."""
        seen = set()
        while (module, name) not in seen and (m := self._module(module)) and name not in m[0] and name in m[1]:
            seen.add((module, name))
            module, name = m[1][name]
        return module, name

    def reader(self, rel: str) -> tuple[set, set, set]:
        """(names bound by import, by origin; names it defines, at any depth; its string constants)."""
        if rel not in self._readers:
            nodes = list(ast.walk(ast.parse((self.root / rel).read_text(encoding="utf-8"))))
            self._readers[rel] = (
                {self.origin(n.module, a.name) for n in nodes if isinstance(n, ast.ImportFrom) and n.module
                 for a in n.names},
                {n.name for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
                | {t.id for n in nodes if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)},
                {n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)})
        return self._readers[rel]

    def faults(self, rel: str, via: str, names: list[str], source: str) -> list[str]:
        """How one book's module departs from the shared source: a name not bound from it, a name it defines itself, or
        the source data file opened past the shared reader."""
        bound, own, strings = self.reader(rel)
        out = [f"defines its own {n}" for n in names if n in own]
        out += [f"does not read {n} from {via}" for n in names if n not in own and (via, n) not in bound]
        data = Path(source).name
        if data.endswith(".json") and any(v.endswith(data) for v in strings):
            out.append(f"opens {data} itself, past {via}")
        return out


def _c113_copy(text: str, js: bool, symbol: str) -> dict[str, dict] | None:
    """{sector: {etf, excluded}} held by a literal copy (`A+B` joins two symbols); None when a symbol is not found."""
    out: dict[str, dict] = {}
    for sym in symbol.split("+"):
        if js:
            m = re.search(rf"\bconst {re.escape(sym)}\s*=[^\[{{]*([\[{{])", text)
            if not m:
                return None
            end, depth = m.start(1), 0
            for end in range(m.start(1), len(text)):          # to the bracket that closes the literal
                depth += (text[end] in "[{") - (text[end] in "]}")
                if not depth:
                    break
            block = text[m.start(1): end]
            if m[1] == "[":
                out.update({s: {} for s in re.findall(r"""["'](\w+)["']""", block)})
                continue
            for line in block.splitlines():
                k = re.match(r"""\s*["']?([A-Z]\w+)["']?\s*:(.*)""", line)
                if k:
                    etf, exc = re.search(r'etf:\s*"(\w+)"', k[2]), re.search(r"excluded:\s*(true|false)", k[2])
                    out[k[1]] = {"etf": etf and etf[1], "excluded": exc and exc[1] == "true"}
            continue
        node = next((n for n in ast.walk(ast.parse(text)) if
                     (isinstance(n, ast.FunctionDef) and n.name == sym)
                     or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == sym for t in n.targets))
                     or (isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == sym)), None)
        lit = node and next((n for n in ast.walk(node) if isinstance(n, (ast.Dict, ast.Set, ast.List, ast.Tuple))
                             and (n.keys if isinstance(n, ast.Dict) else n.elts)
                             and all(isinstance(e, ast.Constant) for e in (n.keys if isinstance(n, ast.Dict) else n.elts))),
                            None)
        if lit is None:
            return None
        if isinstance(lit, ast.Dict):
            out.update({k.value: {"etf": getattr(v, "value", None)} for k, v in zip(lit.keys, lit.values)})
        else:
            out.update({e.value: {} for e in lit.elts})
    return out


def _c113_copy_faults(root: Path, spec: dict, roster: dict, excluded: set[str]) -> tuple[str, list[str]]:
    """(severity, faults) of one literal copy against the roster and config.EXCLUDED_SECTORS."""
    path = root / spec["file"]
    held = _c113_copy(path.read_text(encoding="utf-8"), path.suffix in (".jsx", ".js"), spec["symbol"]) \
        if path.exists() else None
    if held is None:
        return "WARNING", [f"{spec['symbol']} not found: the copy was moved or removed; update {_C113_CANON}"]
    want = {"roster": set(roster), "excluded": excluded, "tradable": set(roster) - excluded}[spec["equals"]]
    out = []
    if want - set(held):
        out.append(f"{spec['symbol']} lacks {', '.join(sorted(want - set(held)))}")
    if set(held) - want:
        out.append(f"{spec['symbol']} holds {', '.join(sorted(set(held) - want))}, not in the {spec['equals']} set")
    for s in sorted(want & set(held)):
        if spec.get("etf") and held[s].get("etf") != roster[s]["etf"]:
            out.append(f"{spec['symbol']}.{s}: ETF {held[s].get('etf')}, the roster has {roster[s]['etf']}")
        if spec.get("excluded_flag") and held[s].get("excluded") != (s in excluded):
            out.append(f"{spec['symbol']}.{s}: excluded {held[s].get('excluded')}, config has {s in excluded}")
    return "WARNING", out


def _c113_rows(conn: sqlite3.Connection, cols: list[str], since: str, roster: dict,
               roster_at: datetime, wide: dict | None = None) -> tuple[int, list[str]]:
    """(signals both books hold since `since`, faults): the same ticker, signal_ts and bar_date must carry the same
    value of each column in demo and live, and rows of cycles begun after the roster last changed carry its sector.
    A NULL is a lock that did not run, not a difference. `wide`: the index's names outside the roster by sector, which demo's rows may
    carry since S37 (names_added_count) and live's may not."""
    ours = {t: s for s, cfg in roster.items() for t in cfg["tickers"]}
    known = {"demo": {**{t: s for s, names in (wide or {}).items() for t in names}, **ours}, "live": ours}
    held: dict[tuple, dict[str, sqlite3.Row]] = {}
    faults: dict[str, list[str]] = {}
    for book, of in known.items():
        for r in conn.execute(f"SELECT ticker, signal_ts, bar_date, cycle_started_at, {', '.join(cols)} "
                              f"FROM {book}_gate_history WHERE timestamp >= ? ORDER BY id", (since,)):
            if "sector" in cols and r["cycle_started_at"]:
                at = datetime.fromisoformat(r["cycle_started_at"])
                at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
                if at > roster_at and r["sector"] and r["sector"] != of.get(r["ticker"]):
                    faults.setdefault(f"{book} sector is not the roster's", []).append(
                        f"{r['ticker']} {r['sector']} (roster {of.get(r['ticker'])})")
            if r["signal_ts"]:
                held.setdefault((r["ticker"], r["signal_ts"], r["bar_date"]), {}).setdefault(book, r)
    both = [(k, v) for k, v in held.items() if len(v) == 2]
    for (ticker, ts, _bar), v in both:
        for c in cols:
            d, lv = v["demo"][c], v["live"][c]
            if d is not None and lv is not None and d != lv:
                faults.setdefault(f"{c} differs between the books on the same signal", []).append(
                    f"{ticker} {ts[:16]} demo {d} live {lv}")
    return len(both), [f"{what}: {len(set(x))} ({'; '.join(sorted(set(x))[:3])})" for what, x in faults.items()]


def _c113_quiet(conn: sqlite3.Connection, since: str) -> str | None:
    """In words, the book that wrote no row since `since` because none of its cycles had anybody to ask about: demo with every
    place taken for a week, live with nobody over the bar, either one halted by L0. Such a cycle writes no row, and that is no join
    that failed (2026-12-27). None where a book's silence has another cause or none: then nothing compared stays a warning.
    Or, when both asked, that they never asked about one name on one reading of the scores: demo filled its places at 15:35 on 2026-12-28, live
    began at 15:48, and the scores were read between. The readings' own times say so, not the rows' signal_ts, which is what the join is made of
    (rows of December: same signal where no reading lay between 3,537, another 2; with one between 7 and 86,492)."""
    from backend.gate.l0_portfolio import REASONS
    nobody, silent = {"book_full", "no_candidates", *REASONS}, False
    for book, job in (("demo", "run_gate"), ("live", "run_live_gate")):
        if conn.execute(f"SELECT 1 FROM {book}_gate_history WHERE timestamp >= ? LIMIT 1", (since,)).fetchone():
            continue
        silent = True
        ended = {r[0]: r[1] for r in conn.execute("SELECT reason, COUNT(*) FROM gate_cycles WHERE job = ? AND started_at >= ? "
                                                  "GROUP BY reason ORDER BY 2 DESC", (job, since))}
        if ended and set(ended) <= nobody:
            return f"{book} has asked about nobody since {since}; its cycles ended " + ", ".join(f"{why} {n}" for why, n in ended.items())
    if silent:
        return None
    read: dict[str, list[str]] = {}
    for sector, at in conn.execute("SELECT sector, timestamp FROM sector_snapshots WHERE timestamp >= ? ORDER BY timestamp", (since,)):
        read.setdefault(sector, []).append(at)
    asked = {book: {(r[0], bisect_right(read[r[1]], r[2]) if r[1] in read else None) for r in conn.execute(        # a sector with no reading kept tells nothing apart
        f"SELECT ticker, sector, COALESCE(cycle_started_at, timestamp) FROM {book}_gate_history WHERE timestamp >= ?", (since,))} for book in ("demo", "live")}
    return None if asked["demo"] & asked["live"] else f"the books have not asked about one name on one reading of the scores since {since}"


def check113(db_path: Path | None = None, today: date | None = None) -> None:
    """
    What the three books share is one thing (2026-12-22; Niclas 2026-12-18: "parity mellan alla gemensamma uppgifter
    såsom namn, sektorer, moduler etc … kanske behövs en kanonisk lista på det som ska vara gemensamt för de 3?").
    audit/shared_canon.json lists each shared item with its single source, and what is meant to differ with its reason.

      WARNING   a book's module does not read a shared name from its source, or defines its own; a literal copy (sector
                names, ETFs, excluded flags) differs from the roster; the same signal carries another value of a `same`
                column (sector, score, regime verdict, earnings flag …) in demo than in live over the last _C113_DAYS
                days; a row's sector is not the roster's
      WARNING   the canon, a source, a listed copy or the database could not be read (did not evaluate); no signal held
                by both books in the window; a config difference the difference list does not hold as it is; a real
                module beyond the read-only two while a shared item names no real reader
      idle      a book has asked about nobody in the window, or never about the same name on the same reading of the scores
                (_c113_quiet): there is nothing to compare, and nothing is wrong
      INFO      one line: the items held, the signals compared, and the listed differences

    `gate_columns.same_while` (2026-12-23, R225 a): a column that must agree only while the two books' files agree on the keys
    it names. Demo without the regime layer says other things about a sector, by its key and not by drift.

    Rows are compared, not only code. Which columns must agree and which may differ, and why, is a choice written in the
    canon's `gate_columns` (Niclas 2026-12-22: "Frågan är då vilka som borde vara samma och vilka som kan skilja. Alltså
    medvetna val"); tests/test_shared_canon.py fails a column placed in neither. First run:
    SectorRotation.jsx's colours lacked Homebuilders and Transportation, both drawn in the fallback grey.
    """
    canon_path = REPO / _C113_CANON
    if not require_source(113, _C113_NAME, canon_path):
        return
    try:
        canon = json.loads(canon_path.read_text(encoding="utf-8"))
        roster = json.loads((REPO / "data/tickers.json").read_text(encoding="utf-8"))
        excluded = set(_c113_copy((REPO / "backend/config.py").read_text(encoding="utf-8"), False, "EXCLUDED_SECTORS") or ())
        if not excluded:
            raise ValueError("backend/config.py holds no EXCLUDED_SECTORS literal")
        shared, differs, cols = canon["shared"], canon["differs"], list(canon["gate_columns"]["same"])
    except (OSError, ValueError, KeyError) as e:
        flag(113, _C113_NAME, "WARNING", _C113_CANON, f"did not evaluate: {type(e).__name__}: {e}")
        return

    src = _C113Source(REPO)
    for item in shared:
        if not require_source(113, _C113_NAME, REPO / item["source"]):
            continue
        for book, reader in item.get("readers", {}).items():
            if reader is None or not require_source(113, _C113_NAME, REPO / reader):
                continue
            for what in src.faults(reader, item["via"], item["names"], item["source"]):
                flag(113, _C113_NAME, "WARNING", reader,
                     f"{item['id']}: the {book} book {what} (source {item['source']})")
        for spec in item.get("copies", []):
            sev, faults = _c113_copy_faults(REPO, spec, roster, excluded)
            for what in faults:
                flag(113, _C113_NAME, sev, spec["file"], f"{item['id']}: {what}")

    new_real = sorted(p for p in (str(f.relative_to(REPO)) for f in (REPO / "backend").rglob("*.py"))
                      if REAL_MODULE.match(p) and p not in _C113_REAL_READONLY)
    unnamed = [i["id"] for i in shared if "readers" in i and i["readers"].get("real") is None]
    if new_real and unnamed:
        flag(113, _C113_NAME, "WARNING", _C113_CANON,
             f"the real book has {', '.join(new_real)}, but these shared items name no real reader: {', '.join(unnamed)}")

    n_config = 0
    live = demo = {}
    try:
        listed = json.loads((REPO / "data/config_book_differences.json").read_text(encoding="utf-8"))["differences"]
        n_config = len(listed)
        live, demo = (json.loads((REPO / f"data/{b}_config.json").read_text(encoding="utf-8")) for b in ("live", "demo"))
        for what in config_mismatches(live, demo, listed):
            flag(113, _C113_NAME, "WARNING", "data/config_book_differences.json", f"config: {what}")
    except (OSError, ValueError, KeyError) as e:
        flag(113, _C113_NAME, "WARNING", "data/config_book_differences.json", f"did not evaluate: {type(e).__name__}: {e}")

    apart = {c for c, keys in canon["gate_columns"].get("same_while", {}).items() if any(live.get(k) != demo.get(k) for k in keys)}
    cols = [c for c in cols if c not in apart]
    if db_path is None:
        db_path = REPO / "data/apex.db"
        if not require_data_file(113, _C113_NAME, db_path):
            return
    since = ((today or date.today()) - timedelta(days=_C113_DAYS)).isoformat()
    try:
        roster_at = datetime.fromtimestamp((REPO / "data/tickers.json").stat().st_mtime, tz=timezone.utc)
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            path = REPO / "data/index_names.json"
            wide = json.loads(path.read_text(encoding="utf-8"))["names"] if path.exists() else None
            n, faults = _c113_rows(conn, cols, since, roster, roster_at, wide)
            newest = (today or date.today()) - timedelta(days=MAY_STAND["WARNING"] - 1)                      # a row that differed is an event (event_level)
            lately = faults and _c113_rows(conn, cols, newest.isoformat(), roster, roster_at, wide)[1]
            quiet = None if n else _c113_quiet(conn, since)
        finally:
            conn.close()
    except (sqlite3.Error, ValueError) as e:
        flag(113, _C113_NAME, "WARNING", "data/apex.db", f"did not evaluate: {type(e).__name__}: {e}")
        return
    for what in faults:
        flag(113, _C113_NAME, "WARNING" if lately else "INFO", "data/apex.db:demo_gate_history,live_gate_history", what)
    if quiet:
        nothing_to_judge(113, _C113_NAME, "data/apex.db:gate_cycles", quiet)
        return
    if not n:
        flag(113, _C113_NAME, "WARNING", "data/apex.db:demo_gate_history,live_gate_history",
             f"did not evaluate: no signal held by both books since {since}")
        return
    flag(113, _C113_NAME, "INFO", _C113_CANON,
         f"{len(shared)} shared items read; {n} signals held by both books since {since} compared on {', '.join(cols)}: "
         f"{len(faults)} fault(s). " + (f"Apart by config: {', '.join(sorted(apart))}. " if apart else "") + "Meant to differ: "
         + ", ".join(f"{d['id']} ({n_config} keys)" if d["id"] == "config" else d["id"] for d in differs))


def run() -> None:
    check4()
    check9()
    check11()
    check13()
    check21()
    check37()
    check40()
    check113()
