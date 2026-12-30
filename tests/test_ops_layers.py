"""The Test tab by layer (Inkommet 5 of 2026-12-12): backend/ops_layers.summary places each nightly finding on its
check's layer, and the Test tab's cards each name a layer, none lost in the move to sub-tabs."""
import json
import re
from pathlib import Path

from backend import ops_layers

ROOT = Path(__file__).resolve().parent.parent

MAP = """## Layers

| id | question | answers | answered by |
|---|---|---|---|
| Q-EXE | exits? | G1 | CHECK-89, CHECK-71 |
| Q-SIG | edge? | G1 | CHECK-71 |
| Q-PAR | the backtest? | G4 | CHECK-106 |
| Q-OPS | runs? | G5 | CHECK-82, CHECK-* |

## Missing rows
"""


def _state(tmp_path, findings, text=MAP):
    m, s = tmp_path / "Q.md", tmp_path / "latest.json"
    m.write_text(text)
    s.write_text(json.dumps({"generated_at": "2026-12-16T21:34:26+00:00", "findings": findings}))
    return ops_layers.summary(m, s)


def test_findings_land_on_their_checks_lowest_layer_and_worst_leads(tmp_path):
    out = _state(tmp_path, [[89, "fills", "WARNING", "x", "a"], [71, "sweep", "WARNING", "x", "b"],
                            [82, "window", "CRITICAL", "x", "c"], [74, "decay", "WARNING", "x", "d"],
                            [106, "data", "INFO", "x", "e"]])
    tabs = {t["id"]: t for t in out["tabs"]}
    assert [t["id"] for t in out["tabs"]] == ["Q-OPS", "Q-SIG", "Q-EXE"]
    assert tabs["Q-OPS"]["worst"] == "CRITICAL"
    assert [f["check"] for f in tabs["Q-OPS"]["findings"]] == [82, 74]      # 74 is named nowhere: Q-OPS; CRITICAL first
    assert [f["check"] for f in tabs["Q-SIG"]["findings"]] == [71]          # 71 under Q-EXE and Q-SIG: the lower; 106, an INFO, is not listed
    assert out["checks"]["106"] == {"tab": "Q-SIG", "level": "OK"}
    assert out["checks"]["89"] == {"tab": "Q-EXE", "level": "WARNING"}


def test_an_unreadable_map_or_state_is_an_error_not_a_clean_tab(tmp_path):
    out = ops_layers.summary(tmp_path / "missing.md", tmp_path / "missing.json")
    assert out["error"] and out["checks"] == {}
    out = _state(tmp_path, [], text="## Layers\n\n| id | q | a | b |\n")
    assert "no § Layers row names a CHECK" in out["error"]


def test_the_real_map_and_state_read(tmp_path):
    out = ops_layers.summary() if ops_layers.STATE.exists() else None
    if out is not None:
        assert "error" not in out, out.get("error")


def test_every_test_card_names_a_layer_and_none_was_lost():
    src = (ROOT / "frontend/src/components/ApexTerminal.jsx").read_text()
    block = src.split("const TEST_CARDS = [", 1)[1].split("];", 1)[0]
    cards = re.findall(r'\{ layer: "([^"]+)", title: "([^"]+)"', block)
    assert {l for l, _ in cards} == {"Q-OPS", "Q-SIG", "Q-EXE"}
    # The fourteen cards the tab held before sub-tabs (2026-12-17), BACKTEST RESULTS folded into the engine card.
    before = {"WEEKEND BUNDLE", "MARKET WINDOW", "REFUSALS", "LIVE CONFIG", "DEMO CONFIG", "ROSTER", "M4 RESETS",
              "CONFIG CHANGES", "GATE CAPACITY", "SIGNAL FRESHNESS", "SCORE SHADOW", "ENTRY FILLS", "NIGHTLY AUDIT",
              "BACKTEST ENGINE"}
    assert before <= {t for _, t in cards}
    assert 'fetch("/api/ops/layers")' in src


def test_the_map_the_page_the_tabs_and_the_functions_name_the_same_layers():
    """A layer the page's own list lacks is not drawn, and says nothing of it."""
    from audit import question_map as qm
    from tests.coverage import layers
    asked = {q for q in qm.parse_map((ROOT / "audit/QUESTIONS.md").read_text())["questions"] if q.startswith("Q-")}
    page = (ROOT / "frontend/src/components/OverviewPyramid.jsx").read_text().split("const LAYERS = [", 1)[1].split("];", 1)[0]
    assert asked == set(re.findall(r'\["(Q-[A-Z]+)"', page)) == {q for _, qs, _ in ops_layers.TABS for q in qs} == {*layers.ORDER, "Q-VER"}


def test_what_runs_stands_in_the_lowest_layer_and_what_is_decided_above_it():
    """Niclas 2026-12-30: the machinery is the chassis, all that runs. The inputs, the stops at the broker, the book of trades; not how often a lock says yes."""
    of = ops_layers.check_layers((ROOT / "audit/QUESTIONS.md").read_text())
    assert {of[n] for n in (17, 86, 87, 114, 92, 46, 66, 89, 100, 25, 61, 82, 13)} == {"Q-OPS"}
    assert {n: of[n] for n in (36, 65, 90, 9, 106, 84, 93, 119)} == {36: "Q-SIG", 65: "Q-SIG", 90: "Q-SIG", 9: "Q-SIG", 106: "Q-SIG", 84: "Q-EXE", 93: "Q-EXE", 119: "Q-EXE"}


def test_a_card_stands_on_its_checks_tab():
    """ENTRY FILLS stood under execution and the feeds' cards under data until their checks came down to the machinery on 2026-12-30."""
    src = (ROOT / "frontend/src/components/ApexTerminal.jsx").read_text()
    block = src.split("const TEST_CARDS = [", 1)[1].split("];", 1)[0]
    of = ops_layers.check_layers((ROOT / "audit/QUESTIONS.md").read_text())
    cards = [(layer, [int(n) for n in checks.split(",") if n.strip()]) for layer, checks in re.findall(r'\{ layer: "([^"]+)".*?checks: \[([^\]]*)\]', block)]
    assert sum(bool(c) for _, c in cards) >= 6 and [(layer, n) for layer, c in cards for n in c if of[n] != layer] == []


def test_the_endpoint_returns_the_summary(tmp_path, monkeypatch):
    from backend.routers.signals_router import get_ops_layers
    m, s = tmp_path / "Q.md", tmp_path / "latest.json"
    m.write_text(MAP)
    s.write_text(json.dumps({"generated_at": "t", "findings": [[82, "window", "CRITICAL", "x", "c"]]}))
    monkeypatch.setattr(ops_layers.summary, "__defaults__", (m, s))
    out = get_ops_layers()
    assert out["tabs"][0]["worst"] == "CRITICAL" and out["checks"]["82"]["tab"] == "Q-OPS"
