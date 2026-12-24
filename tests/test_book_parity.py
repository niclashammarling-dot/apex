"""
M9, book parity (R067 a, 2026-11-14; Niclas: "Det finns en parity check mellan demo och live. Varför har inte båda
m4?"). The port of CHECK 7 (the LLM runner-parity check with no runner since 2026-06-23), mechanical and in CI.

Founding: three parity defects in one week, one class (a change made in one runner): the earnings window 1 against 2
days, L2_RISK_MAX_POSITIONS in demo only, and M4 in live only (built 10-24 in gate_runner_live with no ruling).

For each book, the rule identifiers its runner can write are read from the source: every function reachable from the
runner's run() through the modules that write rule states (the two runners, the wallet, L0), with each string literal
and each module-level string constant it names that is a rule's identifier (lock_codes.RULES emitted_as). The chain
(evaluate_chain) is one module both runners call, so it cannot differ and is not read. A rule written by one book
only must be in DIFFERENCES with its reason, and must be declared so in its Rule's `books`; an entry nothing needs
fails too, so the list stays true.
"""
import ast
from pathlib import Path

import pytest

from backend.gate import lock_codes

ROOT = Path(__file__).resolve().parents[1]
MODULES = {"gate_runner": "backend/gate/gate_runner.py", "gate_runner_live": "backend/gate/gate_runner_live.py",
           "wallet": "backend/wallet.py", "l0_portfolio": "backend/gate/l0_portfolio.py",
           "l1_eligibility": "backend/gate/l1_eligibility.py"}   # L1's pre-chain rules since phase 4a M4 (i)
ENTRIES = {"demo": ("gate_runner", "run"), "live": ("gate_runner_live", "run")}

# identifier -> (the book that writes it, why the other does not; dated, with its ruling)
DIFFERENCES: dict[str, tuple[str, str]] = {
    "blocklist": ("live", "LIVE_TICKER_BLOCKLIST: broker-integrity holds on the live account, not signal quality "
                          "(backend/config.py); demo has no broker"),
    "broker_error": ("live", "an Alpaca order refusal; demo's wallet fills in the database and has no broker"),
    "broker_unknown": ("live", "submit and readback both failed at Alpaca (CHECK 89); demo has no broker"),
    "broker_holds": ("live", "E1 2026-11-28: an open order for the ticker at Alpaca before the submit; demo has no broker"),
    "broker_read_failed": ("live", "E1 2026-11-28: the pre-submit open-order read raised (fail closed); demo has no "
                                   "broker"),
    "max_positions": ("demo", "demo's wallet refuses at execution past l2_risk_max_positions_count (optional: skipped "
                              "on an overflow slot); live counts slots in the serial phase and records overflow. "
                              "Listed 'to read' in the M9 scope (2026-11-14); recorded here as found 2026-11-21"),
}


def _parse(mod):
    return ast.parse((ROOT / MODULES[mod]).read_text())


def _index():
    defs, consts, imports = {}, {}, {}
    for mod in MODULES:
        tree = _parse(mod)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defs[(mod, node.name)] = node
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        consts[(mod, t.id)] = node.value.value
        for node in ast.walk(tree):                      # names imported from another module in the set
            if isinstance(node, ast.ImportFrom) and node.module:
                src = node.module.rsplit(".", 1)[-1]
                if src in MODULES:
                    for a in node.names:
                        imports[(mod, a.asname or a.name)] = (src, a.name)
    return defs, consts, imports


def _resolve(mod, name, defs, consts, imports):
    """Follows a chain of imports inside the set (phase 4a M4 (i): live imports _affordability from gate_runner,
    which imports it from l1_eligibility)."""
    seen = set()
    while (mod, name) not in defs and (mod, name) not in consts:
        nxt = imports.get((mod, name))
        if nxt is None or nxt in seen:
            return None
        seen.add(nxt)
        mod, name = nxt
    return (mod, name)


def _walk(book: str, idents: set[str]):
    """Every AST node in the functions reachable from the book's run(), with the rule identifiers it names."""
    defs, consts, imports = _index()
    seen, todo = set(), [ENTRIES[book]]
    while todo:
        key = todo.pop()
        if key in seen or key not in defs:
            continue
        seen.add(key)
        mod = key[0]
        for node in ast.walk(defs[key]):
            named = None
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in idents:
                named = node.value
            elif isinstance(node, ast.Name):
                r = _resolve(mod, node.id, defs, consts, imports)
                if r in consts and consts[r] in idents:
                    named = consts[r]
                elif r in defs:
                    todo.append(r)
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in MODULES:
                tgt = (node.value.id, node.attr)
                if tgt in consts and consts[tgt] in idents:
                    named = consts[tgt]
                elif tgt in defs:
                    todo.append(tgt)
            yield node, named


def written(book: str) -> set[str]:
    idents = {i for r in lock_codes.RULES for i in r.emitted_as}
    return {named for _node, named in _walk(book, idents) if named}


def calls_chain(book: str) -> bool:
    """Whether the book's run() reaches a call of evaluate_chain (CHECK 23 folded here, R010: the chain is shared, so
    the rule read above skips it, and a runner that stopped calling it would read as parity)."""
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "evaluate_chain"
               for n, _ in _walk(book, set()))


def builds_shared_context(book: str) -> bool:
    """Whether the book's run() reaches a call of chain.build_base_context, the one builder of L6 REVIEW's context
    (CHECK 12 folded here 2026-12-18: it compared the two runners' own `_build_base_context`, which 5d30a4a
    (2026-05-25) replaced by the shared builder, so it read two empty key sets as parity for seven months)."""
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "build_base_context"
               for n, _ in _walk(book, set()))


def test_each_rule_written_by_one_book_only_is_a_written_difference():
    demo, live = written("demo"), written("live")
    one_sided = {i: "demo" for i in demo - live} | {i: "live" for i in live - demo}
    unlisted = {i: b for i, b in one_sided.items() if DIFFERENCES.get(i, (None,))[0] != b}
    assert not unlisted, f"written by one book only, with no entry in DIFFERENCES: {unlisted}"
    stale = sorted(set(DIFFERENCES) - set(one_sided))
    assert not stale, f"DIFFERENCES entries no longer one-sided (remove them): {stale}"


def test_the_register_declares_each_difference():
    for ident, (book, _why) in DIFFERENCES.items():
        assert lock_codes.rule_for(ident).books == (book,), ident


def test_both_books_write_m4():
    # The founding defect (R067 a): M4 in live only from 10-24 to 11-21.
    m4 = {"drawdown_guard", "halt_m4_drawdown", "loss_cap", "halt_m4_expectancy"}
    assert m4 <= written("demo") and m4 <= written("live")


def test_a_rule_added_to_one_runner_only_is_caught(monkeypatch):
    # Positive control: the parent's shape (live calls l0_portfolio.rule_verdicts, demo does not) fails.
    real = Path.read_text

    def without_demo_m4(self, *a, **k):
        text = real(self, *a, **k)
        if self.name == "gate_runner.py" and self.parent.name == "gate":
            text = text.replace("l0_portfolio.rule_verdicts(l0)", "{}").replace("l0_portfolio.evaluate_demo(", "dict(").replace('l0_portfolio.lift_if_due("demo")', "None")
        return text
    monkeypatch.setattr(Path, "read_text", without_demo_m4)
    demo, live = written("demo"), written("live")
    assert {"halt_m4_drawdown", "halt_m4_expectancy"} <= live - demo
    with pytest.raises(AssertionError, match="no entry in DIFFERENCES"):
        test_each_rule_written_by_one_book_only_is_a_written_difference()


@pytest.mark.parametrize("book", ["demo", "live"])
def test_each_runner_calls_the_shared_chain(book):
    """CHECK 23 (2026-04-18: chain.py written for the 04-13 restructuring but never wired, the runners calling the old
    lock modules for a week), folded into M9 under R010's condition: a test that fires on a missing evaluate_chain
    call. Wired since b5681e4 (2026-05-09)."""
    assert calls_chain(book)


def test_a_runner_that_stops_calling_the_chain_is_caught(monkeypatch):
    # Positive control: the 04-18 shape, the live runner's _evaluate calling something else.
    real = Path.read_text

    def unwired(self, *a, **k):
        text = real(self, *a, **k)
        if self.name == "gate_runner_live.py":
            text = text.replace("evaluate_chain(ticker,", "old_locks(ticker,")
        return text
    monkeypatch.setattr(Path, "read_text", unwired)
    assert calls_chain("demo") and not calls_chain("live")


@pytest.mark.parametrize("book", ["demo", "live"])
def test_each_runner_builds_l6_context_with_the_shared_builder(book):
    """CHECK 12 (2026-04-06: regime_bayes_* keys added to demo's context and never to live's) folded into M9: with
    one shared builder the keys cannot diverge, so the question left is whether each runner still calls it."""
    assert builds_shared_context(book)


def test_a_runner_with_its_own_context_builder_is_caught(monkeypatch):
    # Positive control: the 04-06 shape, the live runner building its context itself.
    real = Path.read_text

    def own(self, *a, **k):
        text = real(self, *a, **k)
        if self.name == "gate_runner_live.py":
            text = text.replace("context = build_base_context(", "context = _build_context(")
        return text
    monkeypatch.setattr(Path, "read_text", own)
    assert builds_shared_context("demo") and not builds_shared_context("live")
