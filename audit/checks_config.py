"""
Config-domain mechanical checks — CHECKs 4, 9, 11, 13, 21, 37, 40.

Covers: demo/live key parity, threshold value bounds, NaN/null pipeline,
undisclosed config changes, overflow increment range, promote exclusion
integrity, and config key wiring coverage.
"""
import json
import re
from datetime import date, timedelta
from pathlib import Path

from audit._audit_core import run_tool, REPO, flag, require_source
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
    demo_path = REPO / "data/demo_config.json"
    live_path = REPO / "data/live_config.json"
    if not all([require_source(9, "Config value drift", p) for p in (demo_path, live_path)]):
        return

    demo = upgrade_keys(json.loads(demo_path.read_text()))
    live = upgrade_keys(json.loads(live_path.read_text()))

    checks = [
        ("l3_score_threshold_min",  demo, "data/demo_config.json", lambda v: v < 0.60, "CRITICAL", "l3_score_threshold_min < 0.60 — in dead zone (demo floor is 0.60, intentional)"),
        ("l3_score_threshold_min",  live, "data/live_config.json", lambda v: v < 0.65, "WARNING",  "l3_score_threshold_min < 0.65 on live"),
        ("l1_eligibility_vix_max",    demo, "data/demo_config.json", lambda v: v < 30,  "WARNING", "l1_eligibility_vix_max < 30 — blocks recovery rallies"),
        ("l1_eligibility_vix_max",    live, "data/live_config.json", lambda v: v < 30,  "WARNING", "l1_eligibility_vix_max < 30 on live"),
        ("take_profit_pct",  demo, "data/demo_config.json", lambda v: v > 0.08, "WARNING", "take_profit_pct > 0.08 — most trades won't hit target"),
        ("l2_risk_max_positions_count",    demo, "data/demo_config.json", lambda v: v > 15,  "WARNING", "l2_risk_max_positions_count > 15 — beyond portfolio capacity"),
    ]
    for key, cfg, label, cond, sev, msg in checks:
        val = cfg.get(key)
        if val is not None and cond(val):
            flag(9, "Config value drift", sev, f"{label}:—", f"{msg} (current: {val})")

    cutoff = (date.today() - timedelta(days=7)).isoformat()
    recent = run_tool(9, "Config value drift",
                      ["git", "log", f"--since={cutoff}", "--oneline", "--",
                       "data/demo_config.json", "data/live_config.json"])
    if recent is None:
        return
    for line in recent.stdout.strip().splitlines():
        if not any(kw in line.lower() for kw in ["→", "->", "config:", "threshold", "pct", "value"]):
            flag(9, "Config value drift", "INFO", "data/*_config.json:—",
                 f"config commit without per-value note: {line[:60]}")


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
    For each config file, show what changed in its most recent commit.
    Fires every audit until a follow-up commit acknowledges the change.
    A follow-up commit is one whose message contains the key name or 'config:'.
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

        ack_result = run_tool(13, "Undisclosed config changes",
                              ["git", "log", "--format=%B", f"{last_sha}..HEAD"])
        if ack_result is None:
            return
        ack_messages = ack_result.stdout.lower()
        acknowledged = "config:" in ack_messages or all(
            k.lower() in ack_messages for k in changed_keys
        )
        if acknowledged:
            continue

        for k in sorted(changed_keys):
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
            flag(21, "Overflow increment range", "CRITICAL", f"data/{path.name}:l2_risk_overflow_step",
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
        flag(37, "Promote exclusion integrity", "CRITICAL",
             "backend/live_config.py", "live_config.py not found")
        return

    text = path.read_text()

    excl_match = re.search(r'_PROMOTE_EXCLUDE\s*=\s*\{([^}]+)\}', text)
    if not excl_match:
        flag(37, "Promote exclusion integrity", "CRITICAL",
             "backend/live_config.py",
             "_PROMOTE_EXCLUDE not defined — all config keys are promotable")
        return

    excl_body = excl_match.group(1)
    for key in REQUIRED:
        if f'"{key}"' not in excl_body and f"'{key}'" not in excl_body:
            flag(37, "Promote exclusion integrity", "CRITICAL",
                 "backend/live_config.py",
                 f'"{key}" missing from _PROMOTE_EXCLUDE — Promote will overwrite live value '
                 f'with demo-scale equivalent on next run')

    # Structural check: demo_thresholds() must reference _PROMOTE_EXCLUDE in its body.
    # This catches the bypass case (filter code changed) without importing the module.
    fn_match = re.search(r'def demo_thresholds\(\)[^:]*:(.*?)(?=\ndef |\Z)', text, re.DOTALL)
    if not fn_match:
        flag(37, "Promote exclusion integrity", "CRITICAL",
             "backend/live_config.py",
             "demo_thresholds() not found — Promote function is missing")
    elif "_PROMOTE_EXCLUDE" not in fn_match.group(1):
        flag(37, "Promote exclusion integrity", "CRITICAL",
             "backend/live_config.py:demo_thresholds",
             "demo_thresholds() body does not reference _PROMOTE_EXCLUDE — "
             "exclusion filter bypassed; required keys will be promoted")


# ── CHECK 40 — Config coverage audit ─────────────────────────────────────────

def check40():
    """
    Config coverage audit — two sub-checks:

    A) Wiring coverage: every key in _KEYS (demo_config.py / live_config.py) must
       have at least one consumption hit anywhere in the repo. A recognized key with
       zero hits is the exact failure class that produced the trailing_stop_pct gap:
       key registered, default set, consuming code never read it.

    B) The file gives every key: each _KEYS entry absent or null in data/<book>_config.json is CRITICAL, because the
       book's entries halt on it at the next cycle (live R090 a/R150 b, demo R162 a). Until 2026-11-30 B parsed
       _defaults() for None values; live's _defaults() left on 2026-11-21 and demo's on 2026-11-30, so the files are
       the only source and B reads them (the sub-check had reported "_defaults() not found" for live since 11-21).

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
            flag(40, "Config coverage audit", "CRITICAL",
                 "backend/demo_config.py,backend/live_config.py",
                 f'"{key}" in _KEYS but no cfg["{key}"] or cfg.get("{key}"...) found in repo '
                 f'— recognized key with no consumer (valid-looking silence risk)')

    for label, keys in (("demo", demo_keys), ("live", live_keys)):
        rel = f"data/{label}_config.json"
        try:
            stored = upgrade_keys(json.loads((REPO / rel).read_text()))
        except Exception as e:                        # noqa: BLE001 — reported, never silent
            flag(40, "Config coverage audit", "CRITICAL", rel,
                 f"missing or unreadable ({str(e)[:80]}) — {label} entries halt at the next cycle until it is restored")
            continue
        for key in keys:
            if stored.get(key) is None:
                flag(40, "Config coverage audit", "CRITICAL", f"{rel}:{key}",
                     f'"{key}" is in _KEYS but absent or null in {rel} — {label} entries halt at the next cycle '
                     f'(R150 b, R162 a); give it a value in the file')


def run() -> None:
    check4()
    check9()
    check11()
    check13()
    check21()
    check37()
    check40()
