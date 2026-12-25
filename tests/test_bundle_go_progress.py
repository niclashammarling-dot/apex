"""The go-criterion's progress in the Friday bundle (R030, Niclas 2026-11-10: "Oavsett så måste G1-G6 nå 100% … G7 kan
tillåtas vara något under. När G1-G6 når 100% då är villkoret nått"; built 2026-12-03, the 12-05 order's core 4).

Planted pyramids through audit.question_map.build: G1-G6 answered and G7 partial gives the R029 TODO; one open row in
G1 gives INFO only; an unreadable pyramid is a WARNING. The share is every distinct row under the question, through
its children, answered or not: 100 % exactly when the state is answered."""
import json
from datetime import datetime, timezone

import pytest

import audit.bundle as bundle
from audit import question_map as qm


def _q(qid, state="answered", scored=True, answered=20, total=20):
    return {"id": qid, "state": state, "scored": scored, "share": answered / total,
            "rows_answered": answered, "rows_total": total}


def _plant(monkeypatch, **override):
    qs = {g: _q(g) for g in bundle.GO_ALL}
    qs["G7"] = _q("G7", "partial", scored=False, answered=17, total=25)
    qs.update(override)
    monkeypatch.setattr(qm, "build", lambda today=None: {"questions": qs})


def test_g1_to_g6_answered_with_g7_partial_carries_the_r029_todo(monkeypatch):
    _plant(monkeypatch)
    items = bundle.go_items()
    assert [i["key"] for i in items] == [f"go:{g}" for g in bundle.GO_ALL] + ["go:r029"]
    assert all(i["severity"] == "INFO" for i in items[:7]) and items[7]["severity"] == "TODO"
    assert items[6]["text"] == "G7: 68.0 % of rows answered (17 of 25), partial, threshold not set (may stay below 100 %)"
    assert items[0]["text"] == "G1: 100.0 % of rows answered (20 of 20), answered, threshold set (required at 100 %)"
    assert "R029" in items[7]["scope"] and all(i["scope"] for i in items)


def test_one_open_row_in_g1_gives_info_only(monkeypatch):
    _plant(monkeypatch, G1=_q("G1", "partial", answered=19, total=20))
    items = bundle.go_items()
    assert [i["severity"] for i in items] == ["INFO"] * 7
    assert items[0]["text"].startswith("G1: 95.0 % of rows answered (19 of 20), partial")


def test_answered_without_a_threshold_set_is_not_the_condition(monkeypatch):
    _plant(monkeypatch, G2=_q("G2", "answered", scored=False))
    assert "go:r029" not in [i["key"] for i in bundle.go_items()]


def test_an_unreadable_pyramid_is_a_warning_never_an_empty_section(monkeypatch):
    def boom(today=None):
        raise qm.RegisterUnread("backend/backtest/SIGNAL_REGISTER.md missing")
    monkeypatch.setattr(qm, "build", boom)
    items = bundle.go_items()
    assert [(i["key"], i["severity"]) for i in items] == [("go:pyramid-unread", "WARNING")]
    assert "SIGNAL_REGISTER.md missing" in items[0]["text"] and items[0]["scope"]


def test_a_pyramid_without_a_g_question_is_a_warning(monkeypatch):
    _plant(monkeypatch)
    real = qm.build
    monkeypatch.setattr(qm, "build", lambda today=None: {"questions": {
        k: v for k, v in real()["questions"].items() if k != "G4"}})
    items = bundle.go_items()
    assert [i["severity"] for i in items] == ["WARNING"] and "no G4" in items[0]["text"]


def test_share_is_every_distinct_row_under_the_question_answered_or_not():
    m = qm.parse_map("""
## Top

| id | question | answers | threshold | answered by |
|---|---|---|---|---|
| G1 | edge? | O3 | set | Q-A, M1 |

## Layers

| id | question | answers | answered by |
|---|---|---|---|
| Q-A | signals? | G1 | S1, S2, GAP-1 |

## Missing rows

| id | missing | needed by | where it would live |
|---|---|---|---|
| M1 | a verdict register | G1 | vault |
""")
    o = qm.derive(m, {"S1": "adopted", "S2": "open", "GAP-1": "yes"}, [], {})["questions"]
    assert o["Q-A"]["share"] == pytest.approx(2 / 3) and o["Q-A"]["state"] == "partial"
    assert (o["G1"]["rows_answered"], o["G1"]["rows_total"]) == (2, 4)   # S1, GAP-1 of S1, S2, GAP-1 and M1
    assert o["G1"]["share"] == 0.5                                  # the flag mean would read (0.5 + 0) / 2 = 0.25
    full = qm.derive(m, {"S1": "adopted", "S2": "adopted", "GAP-1": "yes"}, [], {})["questions"]
    assert full["Q-A"]["share"] == 1.0 and full["Q-A"]["state"] == "answered"
    assert full["G1"]["share"] == 0.75 and full["G1"]["state"] == "partial"   # the missing row M1 caps it


def test_the_real_pyramid_gives_seven_shares():
    items = bundle.go_items()
    info = [i for i in items if i["severity"] == "INFO"]
    assert [i["key"] for i in info] == [f"go:{g}" for g in bundle.GO_ALL]
    for i in info:
        pct = float(i["text"].split(":")[1].split("%")[0])
        assert 0.0 <= pct <= 100.0


def test_the_bundle_renders_the_section_and_its_info_lines_stay_out_of_throughput(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "STATE", tmp_path)
    monkeypatch.setattr(bundle, "BUNDLE", tmp_path / "bundle.json")
    for name in ("findings_items", "todo_items", "signal_items"):
        monkeypatch.setattr(bundle, name, lambda: [])
    monkeypatch.setattr(bundle, "act_items", lambda ledger_path=None: [])
    monkeypatch.setattr(bundle, "outside_items", lambda now: [])
    monkeypatch.setattr(bundle, "parity_items", lambda db=None: [])
    monkeypatch.setattr(bundle, "demo_halt_items", lambda now, db=None: [])
    monkeypatch.setattr(bundle, "catch_up_items", lambda now, db=None: [])
    monkeypatch.setattr(bundle, "weekly_items", lambda now: [])
    monkeypatch.setattr(bundle, "monthly_items", lambda now: [])
    monkeypatch.setattr(bundle, "retirement_items", lambda today: [])
    monkeypatch.setattr(bundle, "config_snapshot", lambda: {})
    _plant(monkeypatch, G1=_q("G1", "partial", answered=8, total=20))
    w1, w2 = datetime(2031, 3, 7, 21, 33, tzinfo=timezone.utc), datetime(2031, 3, 14, 20, 33, tzinfo=timezone.utc)
    bundle.build(write=True, now=w1)
    _plant(monkeypatch)                                              # G1 answered in week 2: the TODO arrives
    b = bundle.build(write=True, now=w2)
    assert b["counts"]["go"] == 8 and b["counts"]["no_scope"] == 0
    t = b["throughput"]
    assert (t["new"], t["carried"], t["closed"]) == (1, 0, 0)        # the TODO only; seven INFO lines carried
    assert t["oldest_key"] == "go:r029"
    text = bundle.render_text(json.loads((tmp_path / "bundle.json").read_text()))
    assert "GO-CRITERION PROGRESS (R030" in text and "— 8" in text
    assert "G1: 100.0 % of rows answered (20 of 20), answered, threshold set (required at 100 %)" in text
    assert "NO PROPOSED SCOPE" not in text


def test_on_the_real_map_a_full_share_and_the_answered_state_agree():
    """The bundle's "100.0 %" must never contradict the state the TODO is read from (a child with no rows of its own
    would make them differ: open by its empty flags, nothing unanswered under it)."""
    qs = qm.build()["questions"]
    disagree = [qid for qid, q in qs.items() if (q["share"] == 1.0) != (q["state"] == "answered")]
    assert disagree == []


def test_positive_control_a_child_without_rows_makes_share_and_state_differ():
    """The case the real-map test guards against, built: Q-A expands to no rows (CHECK-* with every check named
    elsewhere), so it is open by its empty flags while G1's only row is answered."""
    m = qm.parse_map("""
## Top

| id | question | answers | threshold | answered by |
|---|---|---|---|---|
| G1 | edge? | O3 | set | S1, Q-A |

## Layers

| id | question | answers | answered by |
|---|---|---|---|
| Q-A | runs? | G1 | CHECK-*, CHECK-1 |
""")
    o = qm.derive(m, {"S1": "adopted", "CHECK-1": "clean"}, ["CHECK-1"], {})["questions"]
    assert o["Q-A"]["rows_total"] == 1 and o["Q-A"]["state"] == "answered"
    m2 = qm.parse_map("""
## Top

| id | question | answers | threshold | answered by |
|---|---|---|---|---|
| G1 | edge? | O3 | set | S1, Q-A |

## Layers

| id | question | answers | answered by |
|---|---|---|---|
| Q-A | runs? | G1 | CHECK-* |
| Q-B | named? | G1 | CHECK-1 |
""")
    o = qm.derive(m2, {"S1": "adopted", "CHECK-1": "clean"}, ["CHECK-1"], {})["questions"]
    assert o["Q-A"]["rows_total"] == 0 and o["Q-A"]["state"] == "open"
    assert o["G1"]["share"] == 1.0 and o["G1"]["state"] == "partial"        # they differ: the guard would fire
