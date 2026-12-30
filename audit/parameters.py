"""
Parameter provenance registry (2026-10-14).

Niclas 2026-10-14: every parameter and threshold has an origin of one of four kinds,
and "vi behöver ju ha motor och commit när ett värde räknas eller testas. Så att vi
kan härleda det på något sätt". On where it lives: "Ta en separat fil och gör ett
gemensamt register" — one registry for code constants and both JSON configs, kept
beside them, so live_config.json keeps its runtime-edited format (Promote writes it,
live_config.py:138) and none of its readers has to be ported.

Registry: audit/PARAMETERS.json, keyed
    <path>::<NAME>           module-level constant in backend/ or audit/
    <data/x_config.json>:<key>   numeric key in live_config.json / demo_config.json
Each entry records the value its provenance was written for. A value that differs from
the applied one is stale provenance: an edit or a Promote needs new provenance, it does
not inherit the old. tests/test_parameter_registry.py holds the schema, the value pin and
the ratchet on unregistered parameters.

Kinds: measured (sweep/backtest/replay: engine, commit, date, sample), derived (from
another registered key), structural (given from outside: source), chosen (a judgment).

Review (R132, Niclas 2026-11-23: "samma klass som R120 … datum bara finns på ett ställe"): a money-tier chosen
value's review is a dated INDEX line, and its `review` field holds a pointer to it ("INDEX \"…\""), never a
date. An ops-tier value is a record and carries no review. Found the same day: 27 of 47 chosen entries were past
a review date nothing read, and the M4 entries' date had drifted from INDEX's M4 review (11-21 against 11-25).
Kept (R183 a, Niclas 2026-12-09: "Ett mått som inte kan sjunka säger ingenting"): a money-tier chosen value is an
open row in the pyramid until its review records a measurement (kind measured) or a ruling keeps it as chosen, written
`"kept": "R-nnn (why)"`, why one of KEPT_WHY. The ruling's position row names this parameter and says why it is kept
unmeasured ("Då är kept ett svar och inte en stämpel"); audit/question_map.py confirms that against the vault's
ruling-positions.tsv where it is reachable. The same grammar marks a PRODUCTION_GAP row whose bound a ruling accepts.
Tiers (ruled 2026-10-14): money = compared against or multiplying something in the
entry, size or exit chain, and any audit threshold whose action changes configuration;
ops = timing or freshness only.

Layers (2026-12-25): acts_in(key) is the question of audit/QUESTIONS.md a value bears on, of_finished_tests(keys) the
constants of tests that are over, read_by_nothing(keys) those no line of code reads. audit/question_map.py draws the
pyramid from all three, and an unregistered number is an open row there. scripts/demo_apply.py writes the entry of a value
it puts in demo's file.

Population, read without importing any module (AST literals, JSON): the same rule as
the 2026-10-14 joint inventory — module-level UPPER_CASE names bound to numbers or
containers of numbers.
"""
from __future__ import annotations

import ast
import json
import re
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REGISTRY = REPO / "audit" / "PARAMETERS.json"
CODE_ROOTS = ("backend", "audit")
CONFIGS = ("data/live_config.json", "data/demo_config.json")

# ── Where a parameter acts, and which are no parameters at all (2026-12-25) ──────────────────────────────────────────
#
# Niclas 2026-12-24: "Är vi klara med nedersta lagret q-ops? Vi såg flera checks som var gröna trots att de ej var testade, samma
# med params. Ligger de alla i rätt lager?" They did not: Q-OPS read 644 of 649 answered, 611 of them parameters and most of those
# the constants of finished tests, while the 258 values nobody has written a source for, the 48 the two books run with among
# them, stood in no layer. So a parameter stands in the question its value bears on (QUESTIONS.md, `PARAM-*`), with or without a
# source, and a finished test's constants stand in none: they say how a test was made and are read in its note.
#
# Since 2026-12-30 what comes in, goes out and is written down stands with the machinery (QUESTIONS.md § Layers, the rule of that day): what is
# fetched and how old it may be, the least order, the broker's calls and the check of its stops. How much, how many and when stay above.
#
# First match wins, so a name stands before its file and a file before its folder. The same rule reads a config key
# (`data/live_config.json:stop_loss_pct`) and a constant of the same name in the code.
ACTS_IN = [(re.compile(p, re.I), q) for p, q in (
    # what the engines take where a run names no value: the engine as a picture of the book, whatever the name says
    (r"^backend/backtest/historical\.py", "Q-PAR"),
    # what is bought, and what stops a purchase for what it says of the name or the market
    (r"[:_](?:l1_eligibility_(?:macro|vix|market_trend)|l2_risk_(?:earnings|etf)|l3_|l4_sentiment_grok|l6_review_claude|names_added)", "Q-SIG"),
    # how much, how many at once, how soon again, and when it is sold
    (r"[:_](?:l0_portfolio|l1_eligibility_(?:cooloff|exit_cooloff|position_open)|l2_risk_|max_(?:hold|position)|report_hold|stop_loss|take_profit|profit_lock|"
     r"trailing_stop|time_stop|starting_balance|avg_(?:win|loss)_pct|base_win_rate|win_rate_min)", "Q-EXE"),
    # waits, retries, workers and how long a thing is kept: whether the machinery runs
    (r"timeout|(?:_ttl|_interval|_interval_\w+|_retry\w*|retry_\w+|_retries|_waits|_attempts|_workers|_cooldown|_poll_s|_readback_s|_wait_s|_step_s|"
     r"_bound_s|cb_threshold|lock_id|_delay\w*)$", "Q-OPS"),
    # the audit's own numbers stand where their CHECK stands (question_map.check_layer); the rest of audit/ watches the machinery
    (r"^audit/", "Q-OPS"),
    # the engine as a picture of the book, and the instruments that give a verdict
    (r"^backend/backtest/(?:optimizer|weekend_sweep|objective_walkforward|profit_metrics)\.py", "Q-VER"),
    (r"^backend/backtest/", "Q-PAR"),
    # what is fetched, how old it may be, what is sent to the broker and how its answer is read
    (r"^backend/(?:data|sentiment|brokers)/|ipo_sentiment\.py::(?!IPO_)|_sanity_|::SECTOR_SCORE_MAX|^backend/(?:entry_order|name_list|ticker_config|protection_health)\.py|"
     r"::(?:LIVE_)?MIN_ORDER$", "Q-OPS"),
    # what the sectors, the scores and the locks say of a direction
    (r"^backend/(?:regime|signals|sector_regime|sector_transitions)|^backend/gate/(?:l[13456]_|pcr_baseline|history_classify)|::VOL_|::PCR_", "Q-SIG"),
    # sizes, caps and when a trade is sold
    (r"^backend/(?:sector_caps|wallet)\.py", "Q-EXE"),
    (r"^backend/", "Q-OPS"),
)]
# A module named for its month is a finished test; so is an older sweep or analysis that nothing which runs imports.
_DATED = re.compile(r"^backend/backtest/\w+_20\d\d_\d\d(?:_\d\d)?\.py$")


def path_of(key: str) -> str:
    return key.partition("::")[0] if "::" in key else key.partition(":")[0]


def acts_in(key: str) -> str:
    """The layer (QUESTIONS.md id) a parameter's value bears on; the lowest for a place no rule names."""
    return next((q for p, q in ACTS_IN if p.search(key)), "Q-OPS")


def _module(p: Path, repo: Path) -> tuple[str, bool]:
    parts = p.relative_to(repo).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts), parts[-1] == "__init__"


def _dotted(node: ast.AST, alias: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return alias.get(node.id)
    base = _dotted(node.value, alias) if isinstance(node, ast.Attribute) else None
    return f"{base}.{node.attr}" if base else None


@lru_cache(maxsize=4)
def _read_code(repo: Path, stamp: tuple) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """(the modules the serving code imports, directly or through one another; every name some line of the code reads, told by the module
    that gives it; the names that stand alone in a string, a getattr's or a stub's target). By module since 2026-12-25: by bare name
    backend/config.py's profit lock read as read, since a finished sweep gives a name of its own the same."""
    from audit.clock_calls import imports
    reads: set[str] = set()
    texts: set[str] = set()
    aliases: dict[str, dict[str, str]] = {}
    targets: dict[str, set[str]] = {}
    for root in (*CODE_ROOTS, "scripts"):
        for p in (repo / root).rglob("*.py"):
            tree = ast.parse(p.read_text(errors="ignore"))
            module, package = _module(p, repo)
            alias = aliases[module] = imports(tree, module, package)
            reads |= set(alias.values())                # what is imported is taken for read
            for n in ast.walk(tree):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                    reads.add(alias.get(n.id, f"{module}.{n.id}"))
                elif isinstance(n, ast.Attribute) and (name := _dotted(n, alias)):
                    reads.add(name)
                elif isinstance(n, ast.Constant) and isinstance(n.value, str) and _NAME.fullmatch(n.value):
                    texts.add(n.value)
            if root == "backend":
                targets[module] = set(alias.values())
    todo = list(reads)
    while todo:                                         # a name read from the module that imports it is read where it is given
        module, _, name = todo.pop().rpartition(".")
        given = aliases.get(module, {}).get(name)
        if given and given not in reads:
            reads.add(given)
            todo.append(given)
    runs, left = set(), ["backend.main"]
    while left:
        m = left.pop()
        if m in targets and m not in runs:
            runs.add(m)
            for t in targets[m]:
                parts = t.split(".")
                left += [".".join(parts[:k]) for k in range(1, len(parts) + 1)]
    return frozenset(runs), frozenset(reads), frozenset(texts)


def _code(repo: Path) -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """_read_code, read anew when a file has changed (the serving process asks for it on every view of the page)."""
    files = [p.stat() for root in (*CODE_ROOTS, "scripts") for p in (repo / root).rglob("*.py")]
    return _read_code(repo, (len(files), max((f.st_mtime_ns for f in files), default=0)))


def of_finished_tests(keys, repo: Path = REPO) -> set[str]:
    """The keys that belong to a finished test: a dated research module, or a backtest module that neither the serving code nor the
    engine it calls imports."""
    runs, _, _ = _code(repo)
    return {k for k in keys if path_of(k).startswith("backend/backtest/")
            and (_DATED.match(path_of(k)) or path_of(k)[:-3].replace("/", ".") not in runs)}


def read_by_nothing(keys, repo: Path = REPO) -> set[str]:
    """Constants no line of backend/, audit/ or scripts/ reads from the module that gives them: the number steers nothing, whatever its
    comment says."""
    _, reads, texts = _code(repo)
    out = set()
    for k in keys:
        path, _, name = k.partition("::")
        if name and name not in texts and f"{_module(repo / path, repo)[0]}.{name}" not in reads:
            out.add(k)
    return out


KINDS = {
    "measured":   ("source", "engine", "commit", "date", "sample"),
    "derived":    ("source", "from"),
    "structural": ("source",),
    "chosen":     ("source",),
}
TIERS = ("money", "ops")
# Why a value or a gap row is kept without (further) measurement (R183): it cannot be measured, the measurement is not
# worth its cost, another ruling covers it, or (a gap row) its size is measured and accepted.
KEPT_WHY = ("unmeasurable", "cost", "covered", "bounded")
KEPT = re.compile(r"kept: (R\d{3}) \((" + "|".join(KEPT_WHY) + r")\)")
_NAME = re.compile(r"_?[A-Z][A-Z0-9_]+")


def _numeric(v: ast.AST) -> bool:
    if isinstance(v, ast.Constant):
        return isinstance(v.value, (int, float)) and not isinstance(v.value, bool)
    if isinstance(v, ast.UnaryOp):
        return _numeric(v.operand)
    if isinstance(v, ast.BinOp):
        return _numeric(v.left) and _numeric(v.right)
    if isinstance(v, (ast.Tuple, ast.List, ast.Set)):
        return bool(v.elts) and all(_numeric(e) for e in v.elts)
    if isinstance(v, ast.Dict):
        return bool(v.values) and all(_numeric(e) for e in v.values)
    return False


def _literal(v: ast.AST):
    """Evaluate a numeric literal expression (BinOp included) without importing the module."""
    if isinstance(v, ast.BinOp):
        return eval(compile(ast.Expression(v), "<param>", "eval"), {"__builtins__": {}})   # numbers only (_numeric)
    value = ast.literal_eval(v)
    return sorted(value) if isinstance(value, (set, frozenset)) else list(value) if isinstance(value, tuple) else value     # as JSON holds it


def _bound(n: ast.stmt) -> list[tuple[ast.AST, ast.AST]]:
    """(name, value) of a module-level assignment, one pair for each name: `A = 1`, `A: int = 1`, `A = B = 1` and `A, B = 1, 2`. The last
    two were not seen until 2026-12-27, so a gate's number set two on a line would have passed without its source."""
    if isinstance(n, ast.AnnAssign):
        return [(n.target, n.value)] if n.value is not None else []

    def pairs(t, v):
        if isinstance(t, ast.Tuple) and isinstance(v, ast.Tuple) and len(t.elts) == len(v.elts):
            return [q for a, b in zip(t.elts, v.elts, strict=True) for q in pairs(a, b)]
        return [(t, v)]
    return [q for t in n.targets for q in pairs(t, n.value)] if isinstance(n, ast.Assign) else []


def code_parameters(repo: Path = REPO) -> dict[str, object]:
    out: dict[str, object] = {}
    for root in CODE_ROOTS:
        for p in sorted((repo / root).rglob("*.py")):
            if "tests" in p.parts or "__pycache__" in p.parts:
                continue
            tree = ast.parse(p.read_text(errors="ignore"))
            for tgt, value in (pair for n in tree.body for pair in _bound(n)):
                if isinstance(tgt, ast.Name) and _NAME.fullmatch(tgt.id) and _numeric(value):
                    out[f"{p.relative_to(repo)}::{tgt.id}"] = _literal(value)
    return out


def config_parameters(repo: Path = REPO) -> dict[str, object]:
    out: dict[str, object] = {}
    for rel in CONFIGS:
        f = repo / rel
        if not f.exists():
            continue
        for k, v in json.loads(f.read_text()).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[f"{rel}:{k}"] = v
    return out


def applied(repo: Path = REPO) -> dict[str, object]:
    return {**code_parameters(repo), **config_parameters(repo)}


def load_registry(path: Path = REGISTRY) -> dict[str, dict]:
    return json.loads(path.read_text())["parameters"]


def problems(registry: dict[str, dict], values: dict[str, object]) -> list[str]:
    """Every way an entry fails: unknown key, stale value, bad kind/tier, missing field."""
    out = []
    for key, e in registry.items():
        if key not in values:
            out.append(f"{key}: not an applied parameter (renamed or removed?)")
            continue
        if e.get("value") != values[key]:
            out.append(f"{key}: provenance written for {e.get('value')!r}, applied value is "
                       f"{values[key]!r} — stale; record the new value's provenance")
        kind = e.get("kind")
        if kind not in KINDS:
            out.append(f"{key}: kind {kind!r} not one of {sorted(KINDS)}")
        else:
            missing = [f for f in KINDS[kind] if not e.get(f)]
            if missing:
                out.append(f"{key}: kind {kind} needs {missing}")
            if kind == "derived" and e.get("from") not in registry:
                out.append(f"{key}: derived from {e.get('from')!r}, which has no registry entry")
        if e.get("tier") not in TIERS:
            out.append(f"{key}: tier {e.get('tier')!r} not one of {list(TIERS)}")
        out += review_problems(key, e)
        out += kept_problems(key, e)
    return out


def kept_problems(key: str, e: dict) -> list[str]:
    """R183: `kept` only on a money-tier chosen value, in the form 'R-nnn (why)'."""
    kept = e.get("kept")
    if kept is None:
        return []
    if not (e.get("kind") == "chosen" and e.get("tier") == "money"):
        return [f"{key}: kept is for a money-tier chosen value (R183); this one is {e.get('tier')} {e.get('kind')}"]
    if not KEPT.fullmatch(f"kept: {kept}"):
        return [f"{key}: kept {kept!r} is not 'R-nnn (why)', why one of {list(KEPT_WHY)} (R183)"]
    return []


_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


def review_problems(key: str, e: dict) -> list[str]:
    """R132: a review is a pointer to INDEX, required for money-tier chosen values, absent elsewhere in ops."""
    review = e.get("review")
    if review is not None and _ISO.search(str(review)):
        return [f"{key}: review carries a date ({review!r}); the date lives on INDEX and review points to it (R132)"]
    if e.get("kind") == "chosen" and e.get("tier") == "money" and not str(review or "").startswith("INDEX"):
        return [f"{key}: a chosen money value needs review = 'INDEX \"<entry>\"', a pointer to its dated INDEX line (R132)"]
    if e.get("tier") == "ops" and review is not None:
        return [f"{key}: an ops value is a record and carries no review (R132)"]
    return []


def unregistered(registry: dict[str, dict], values: dict[str, object]) -> list[str]:
    return sorted(k for k in values if k not in registry)


if __name__ == "__main__":
    reg, vals = load_registry(), applied()
    for line in problems(reg, vals):
        print("PROBLEM", line)
    print(f"PARAMETERS: {len(vals)} applied, {len(reg)} registered, "
          f"{len(unregistered(reg, vals))} without provenance")
