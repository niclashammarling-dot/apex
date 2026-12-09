"""audit/question_map.py and audit/QUESTIONS.md: the pyramid is derived from the question map
(Niclas 2026-10-21). The real map must resolve against the real registers, every S-row and GAP row
must answer a question, and an unreadable register must raise, never roll up to zeros."""
from datetime import date

import pytest

from audit import question_map as qm

MAP = """
## Top

| id | question | answers | threshold | answered by |
|---|---|---|---|---|
| O3 | top? | — | — | G1, G2 |
| G1 | edge? | O3 | set | Q-A, M1 |
| G2 | ops? | O3 | not set | Q-B |

## Layers

| id | question | answers | answered by |
|---|---|---|---|
| Q-A | signals? | G1 | S1, S2, GAP-1 |
| Q-B | runs? | G2 | CHECK-*, PARAM-ops |

## Missing rows

| id | missing | needed by | where it would live |
|---|---|---|---|
| M1 | a verdict register | G1 | vault |
"""


def _derive(rows, params=None):
    return qm.derive(qm.parse_map(MAP), rows, ["CHECK-1", "CHECK-2"], params or {})


def test_rollup_answered_partial_open_and_missing():
    rows = {"S1": "adopted", "S2": "discarded", "GAP-1": "yes", "CHECK-1": "clean", "CHECK-2": "clean"}
    o = _derive(rows)["questions"]
    assert o["Q-A"]["state"] == "answered" and o["Q-B"]["state"] == "answered"
    assert o["G1"]["state"] == "partial" and o["G1"]["missing"] == ["M1"]      # a missing row caps it
    assert o["G2"]["scored"] is False and o["G1"]["scored"] is True
    rows.update(S1="open", S2="open", **{"GAP-1": "no"})
    o = _derive(rows)["questions"]
    assert o["Q-A"]["state"] == "open" and o["Q-A"]["counts"] == {"S:open": 2, "GAP:no": 1}


def test_parameter_state_is_its_kind_and_no_review_date_is_read():
    """R132 (2026-11-23): the review lives on INDEX; the map reads the kind only (a money-tier chosen value: R183)."""
    params = qm.param_states({"a::X": {"kind": "chosen", "tier": "ops"},
                              "a::Y": {"kind": "measured", "tier": "ops"},
                              "a::Z": {"kind": "chosen", "tier": "money", "review": 'INDEX "e"'}}, date(2026, 10, 21))
    assert params == {"a::X": ("ops", "chosen"), "a::Y": ("ops", "measured"), "a::Z": ("money", "unmeasured")}
    rows = {"S1": "open", "S2": "open", "GAP-1": "no", "CHECK-1": "clean", "CHECK-2": "clean"}
    o = _derive(rows, params)["questions"]["Q-B"]
    assert o["state"] == "answered" and o["counts"] == {"CHECK:clean": 2, "PARAM:chosen": 1, "PARAM:measured": 1}


def test_one_named_parameter_resolves_alone_and_an_unknown_name_is_unresolved():
    params = qm.param_states({"a.py::X": {"kind": "chosen", "tier": "money", "review": 'INDEX "e"'},
                              "a.py::Y": {"kind": "chosen", "tier": "money", "review": 'INDEX "e"'}}, date(2026, 11, 23))
    m = qm.parse_map(MAP.replace("S1, S2, GAP-1", "S1, PARAM:a.py::X"))
    o = qm.derive(m, {"S1": "adopted", "CHECK-1": "clean", "CHECK-2": "clean"}, ["CHECK-1", "CHECK-2"], params)
    assert [r["ref"] for r in o["questions"]["Q-A"]["rows"]] == ["S1", "PARAM:a.py::X"]   # not Y: no tier pulled in
    assert o["questions"]["Q-A"]["state"] == "partial" and o["unresolved"] == []   # X unmeasured (R183)
    m = qm.parse_map(MAP.replace("S1, S2, GAP-1", "S1, PARAM:a.py::Z"))
    o = qm.derive(m, {"S1": "adopted", "CHECK-1": "clean", "CHECK-2": "clean"}, ["CHECK-1", "CHECK-2"], params)
    assert o["unresolved"] == ["PARAM:a.py::Z"]


def test_check_star_expands_to_checks_named_nowhere_else():
    m = qm.parse_map(MAP.replace("S1, S2, GAP-1", "S1, CHECK-2"))
    o = qm.derive(m, {"S1": "open", "CHECK-1": "clean", "CHECK-2": "warning"}, ["CHECK-1", "CHECK-2"], {})
    assert [r["ref"] for r in o["questions"]["Q-B"]["rows"]] == ["CHECK-1"]


def test_check_states_worst_severity_skipped_and_not_run():
    state = {"evaluated": [1, 2, 3], "skipped": [[4, "no db"]],
             "findings": [[2, "x", "INFO", "", ""], [3, "y", "WARNING", "", ""], [3, "y", "CRITICAL", "", ""]]}
    assert qm.check_states(state, [1, 2, 3, 4, 5]) == {
        "CHECK-1": "clean", "CHECK-2": "clean", "CHECK-3": "critical", "CHECK-4": "skipped", "CHECK-5": "not run"}


def test_unreadable_registers_raise_not_zero():
    for f in (qm.parse_map, qm.signal_states, qm.gap_states, qm.check_ids):
        with pytest.raises(qm.RegisterUnread):
            f("# nothing here\n")


def test_real_map_resolves_and_every_row_answers_a_question():
    out = qm.build(date(2026, 10, 21))
    # Every ref resolves (port-regime merged 10-24 and is deleted, so no GAP row is waiting for a merge).
    assert out["unresolved"] == [], out["unresolved"]
    m = qm.parse_map(qm.MAP.read_text(encoding="utf-8"))
    refs = {r for q in m["questions"].values() for r in q["refs"]}
    s_rows = set(qm.signal_states(qm.SIGNALS.read_text(encoding="utf-8")))
    gap_rows = set(qm.gap_states(qm.GAPS.read_text(encoding="utf-8")))
    assert s_rows and s_rows <= refs, s_rows - refs                           # every S-row answers a question
    assert gap_rows <= refs, gap_rows - refs                                  # every GAP row answers a question
    q = out["questions"]
    for g in (f"G{i}" for i in range(1, 8)):                                  # every go group reaches a row
        stack, leaves = [g], 0
        while stack:
            x = q[stack.pop()]
            leaves += len(x["rows"])
            stack += x["children"]
        assert leaves, g
    assert set(m["missing"]) == {r for r in refs if r.startswith("M")}       # every M row is referenced, and only those


def test_endpoint_returns_the_derivation():
    from backend.routers.signals_router import get_pyramid
    out = get_pyramid()
    assert "O3" in out["questions"] and out["breaks"]


# ── Cards (2026-10-31, ruling A of 2026-10-24): read from each card's frontmatter ─────────────────────

def _card(d, name, fm):
    (d / f"{name}.md").write_text("---\n" + "\n".join(f"{k}: {v}" for k, v in fm.items()) + "\n---\n\nbody\n")


def test_card_index_maps_cards_by_question_and_lists_malformed_ones(tmp_path):
    d = tmp_path / "2026-10"
    d.mkdir()
    _card(d, "s20-card", {"date": "2026-10-24", "answers": "[Q-SIG]", "verdict": "not-supported",
                          "delivers": "no vol rank at 1-5 days", "next": "s20b-card"})
    _card(d, "l3-m4-card", {"date": "2026-10-24", "answers": "Q-EXE, G7", "verdict": "supported",
                            "delivers": "ALLCAP8 beats live at L3"})
    _card(d, "bad-card", {"answers": "Q-SIG", "verdict": "maybe", "delivers": "x"})
    _card(d, "plain-note", {"title": "not a card"})
    _card(d, "2026-10-31-apex-new-card", {"title": "a card without its fields"})
    ci = qm.card_index(tmp_path)
    assert ci["unfielded"] == ["2026-10-31-apex-new-card"]
    assert [c["slug"] for c in ci["cards"]["Q-SIG"]] == ["s20-card"]
    assert {c["slug"] for c in ci["cards"]["G7"]} == {"l3-m4-card"}
    assert [x["slug"] for x in ci["invalid"]] == ["bad-card"]


def test_card_index_on_an_unreachable_vault_raises(tmp_path):
    with pytest.raises(qm.RegisterUnread):
        qm.card_index(tmp_path / "nowhere")


def test_build_marks_a_layer_whose_cards_are_all_unanswered_as_a_break(tmp_path, monkeypatch):
    d = tmp_path / "2026-10"
    d.mkdir()
    _card(d, "a", {"answers": "Q-SIG", "verdict": "unanswered", "delivers": "control failed"})
    _card(d, "b", {"answers": "Q-SIG", "verdict": "pending", "delivers": "runner not built"})
    _card(d, "c", {"answers": "Q-EXE", "verdict": "supported", "delivers": "one candidate"})
    real = qm.card_index
    monkeypatch.setattr(qm, "card_index", lambda notes=None: real(tmp_path))
    out = qm.build(date(2026, 10, 31))
    assert out["cards_unread"] is None
    assert out["questions"]["Q-SIG"]["card_break"] is True
    assert out["questions"]["Q-EXE"]["card_break"] is False


def test_a_gap_ref_no_register_holds_is_unresolved_not_port_regime():
    # 2026-11-07: the "port-regime" label outlived its branch; a missing GAP row reads like any other missing ref.
    d = _derive({"S1": "adopted", "S2": "discarded", "CHECK-1": "clean", "CHECK-2": "clean"})
    assert d["unresolved"] == ["GAP-1"]
    assert {"ref": "GAP-1", "state": "unresolved", "answered": False} in d["questions"]["Q-A"]["rows"]


# ── R183 a (2026-12-09): a money-tier chosen value is open until measured or kept; a gap row's bound kept ──────────

def test_a_chosen_money_value_is_open_until_a_ruling_keeps_it():
    """The parent counted every PARAM row answered (`return True`), so G6 read 94.7 % over 11 values nobody measured."""
    params = qm.param_states({
        "a::OPS": {"kind": "chosen", "tier": "ops"},
        "a::MEAS": {"kind": "measured", "tier": "money"},
        "a::OPEN": {"kind": "chosen", "tier": "money", "review": 'INDEX "e"'},
        "a::KEPT": {"kind": "chosen", "tier": "money", "review": 'INDEX "e"', "kept": "R183 (unmeasurable)"},
        "a::BAD": {"kind": "chosen", "tier": "money", "review": 'INDEX "e"', "kept": "R183"},   # no why: a stamp
    }, date(2026, 12, 9))
    assert {n: s for n, (_, s) in params.items()} == {
        "a::OPS": "chosen", "a::MEAS": "measured", "a::OPEN": "unmeasured", "a::KEPT": "kept", "a::BAD": "unmeasured"}
    m = qm.parse_map(MAP.replace("CHECK-*, PARAM-ops", "PARAM-money"))
    rows = {"S1": "open", "S2": "open", "GAP-1": "no"}
    o = qm.derive(m, rows, [], params)["questions"]["Q-B"]
    assert (o["rows_answered"], o["rows_total"]) == (2, 4) and o["state"] == "partial"
    assert o["counts"] == {"PARAM:measured": 1, "PARAM:unmeasured": 2, "PARAM:kept": 1}


GAP_TABLE = """## Live gate path

| # | component | live | parity | note |
|---|---|---|---|---|
| 1 | a | x | **partial**, kept: R183 (bounded) — measured | n |
| 2 | b | x | **partial** — kept as is, no ruling form | n |
| 3 | c | x | **yes**, kept: R183 (bounded) | n |
"""


def test_a_gap_row_whose_bound_a_ruling_keeps_reads_kept_and_answered():
    states = qm.gap_states(GAP_TABLE)
    assert states == {"GAP-1": "kept", "GAP-2": "partial", "GAP-3": "yes"}
    assert [qm.answered(k, v) for k, v in states.items()] == [True, False, True]


def _tsv(tmp_path, rows):
    f = tmp_path / "ruling-positions.tsv"
    head = "id\tsealed_at\tdomain\tquestion\tposition\tgrounds\tshown\truling\truled_at\tmatch\trevised\tnote\n"
    f.write_text(head + "".join(f"{i}\t\tapex\t{q}\t(a)\t\tyes\t{r}\t\t\t\t\n" for i, q, r in rows))
    return f


def test_a_kept_row_is_confirmed_against_the_ruling_that_names_it(tmp_path):
    """Niclas 2026-12-09: 'Då är kept ett svar och inte en stämpel' -- the ruling must be ruled and name the row."""
    registry = {"a.py::NAMED": {"kind": "chosen", "tier": "money", "kept": "R183 (covered)"},
                "a.py::OTHER": {"kind": "chosen", "tier": "money", "kept": "R183 (covered)"},
                "a.py::UNRULED": {"kind": "chosen", "tier": "money", "kept": "R184 (cost)"}}
    params = qm.param_states(registry, date(2026, 12, 9))
    gaps = qm.gap_states(GAP_TABLE)
    f = _tsv(tmp_path, [("R183", "NAMED and GAP-1, each with its reason", "(a)"), ("R184", "UNRULED", "")])
    bad, unread = qm.confirm_kept(GAP_TABLE, registry, gaps, params, f)
    assert unread is None
    assert sorted(bad) == ["PARAM:a.py::OTHER: R183 does not name OTHER",
                           "PARAM:a.py::UNRULED: R184 is not ruled or not in the log"]
    assert {n: s for n, (_, s) in params.items()} == {
        "a.py::NAMED": "kept", "a.py::OTHER": "kept-unconfirmed", "a.py::UNRULED": "kept-unconfirmed"}
    assert gaps["GAP-1"] == "kept" and not qm.answered("PARAM:a.py::OTHER", "kept-unconfirmed")
    # GAP-1 named only as GAP-10 is not a name of GAP-1
    gaps = qm.gap_states(GAP_TABLE)
    qm.confirm_kept(GAP_TABLE, {}, gaps, {}, _tsv(tmp_path, [("R183", "GAP-10 only", "(a)")]))
    assert gaps["GAP-1"] == "kept-unconfirmed"


def test_an_unreachable_ruling_log_is_said_not_silently_passed(tmp_path):
    gaps = qm.gap_states(GAP_TABLE)
    bad, unread = qm.confirm_kept(GAP_TABLE, {}, gaps, {}, tmp_path / "absent.tsv")
    assert bad == [] and "not read" in unread and gaps["GAP-1"] == "kept"


def test_real_registers_vol_accum_is_open_and_gap29_is_kept():
    """Founding rows (R183): VOL_ACCUM_THRESHOLD 1.2 was read off the universe, not the L5 rows, and counted answered;
    GAP-29's 11-23 bound was ruled and counted open."""
    out = qm.build(date(2026, 12, 9))
    rows = {r["ref"]: r for r in out["questions"]["Q-DAT"]["rows"]}
    assert rows["PARAM:backend/gate/l5_positioning.py::VOL_ACCUM_THRESHOLD"]["state"] == "unmeasured"
    assert rows["GAP-29"]["state"] in ("kept", "kept-unconfirmed") and out["kept_unconfirmed"] == []
    assert rows["GAP-29"]["answered"] is (rows["GAP-29"]["state"] == "kept")
