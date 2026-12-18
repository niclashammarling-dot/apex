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
| Q-DAT | inputs? | Q-SIG | CHECK-106 |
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
    assert [t["id"] for t in out["tabs"]] == ["Q-OPS", "Q-DAT", "Q-SIG", "Q-EXE"]
    assert tabs["Q-OPS"]["worst"] == "CRITICAL"
    assert [f["check"] for f in tabs["Q-OPS"]["findings"]] == [82, 74]      # 74 is named nowhere: Q-OPS; CRITICAL first
    assert [f["check"] for f in tabs["Q-SIG"]["findings"]] == [71]          # 71 under Q-EXE and Q-SIG: the lower
    assert tabs["Q-DAT"]["worst"] == "OK" and tabs["Q-DAT"]["findings"] == []   # INFO is not listed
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
    assert {l for l, _ in cards} <= {"Q-OPS", "Q-DAT", "Q-SIG", "Q-EXE"}
    # The fourteen cards the tab held before sub-tabs (2026-12-17), BACKTEST RESULTS folded into the engine card.
    before = {"WEEKEND BUNDLE", "MARKET WINDOW", "REFUSALS", "LIVE CONFIG", "DEMO CONFIG", "ROSTER", "M4 RESETS",
              "CONFIG CHANGES", "GATE CAPACITY", "SIGNAL FRESHNESS", "SCORE SHADOW", "ENTRY FILLS", "NIGHTLY AUDIT",
              "BACKTEST ENGINE"}
    assert before <= {t for _, t in cards}
    assert 'fetch("/api/ops/layers")' in src


def test_the_endpoint_returns_the_summary(tmp_path, monkeypatch):
    from backend.routers.signals_router import get_ops_layers
    m, s = tmp_path / "Q.md", tmp_path / "latest.json"
    m.write_text(MAP)
    s.write_text(json.dumps({"generated_at": "t", "findings": [[82, "window", "CRITICAL", "x", "c"]]}))
    monkeypatch.setattr(ops_layers.summary, "__defaults__", (m, s))
    out = get_ops_layers()
    assert out["tabs"][0]["worst"] == "CRITICAL" and out["checks"]["82"]["tab"] == "Q-OPS"
