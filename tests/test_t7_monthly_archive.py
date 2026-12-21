"""
T7 S half (INDEX "APEX T7 monthly read into the Friday bundle", re-scoped 2026-11-28; built 2026-12-15): the read
writes data/t7_reads/YYYY-MM.json with M9's look count (R115 a), and audit/bundle.py monthly_items reads it: TODO for
the current month from the 20th, WARNING for a passed month unfiled; a filed read shows the act rule evaluated (planted
archives as the control), its controls, and the sign-flip half (R117 a near-zero rule).
"""
import json
from datetime import datetime, timezone

import pytest

import backend.backtest.rejected_candidates_2026_10 as rc
from audit import bundle


def _read(read_date="2026-12-18", tests=None, controls_ok=True, gate_ok=True):
    tests = tests or {k: {"diff": 0.002, "p": 0.4, "p_holm": 0.8, "mde_realised": 0.02} for k in bundle.T7_TESTED}
    return {"read_date": read_date, "tests": tests,
            "controls": {"negative_valid": controls_ok, "positive_valid": True},
            "simulator_gate": {"valid": gate_ok},
            "t7_line": {"r9": {"by": {"all": {"excess": 0.011, "p_live_mean": 0.03, "p_day_cluster_excess": 0.04}}},
                        "m9_looks": {"count": 6}}}


def _plant(d, month, read):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{month}.json").write_text(json.dumps(read))


def _at(day):                       # 15:00 UTC is inside the ET day
    return datetime.fromisoformat(f"{day}T15:00:00+00:00")


def _keys(items):
    return [(i["key"], i["severity"]) for i in items]


# ── the bundle ────────────────────────────────────────────────────────────────

def test_nothing_before_the_20th_and_a_todo_from_it(tmp_path):
    assert bundle.monthly_items(_at("2026-12-18"), tmp_path) == []
    assert _keys(bundle.monthly_items(_at("2026-12-21"), tmp_path)) == [("t7:due:2026-12", "TODO")]


def test_a_passed_month_unfiled_is_a_warning(tmp_path):
    items = bundle.monthly_items(_at("2027-01-08"), tmp_path)
    assert _keys(items) == [("t7:missing:2026-12", "WARNING")]
    assert "--month 2026-12" in items[0]["scope"]


def test_no_item_for_months_before_the_archive_existed(tmp_path):
    assert bundle.monthly_items(_at("2026-11-27"), tmp_path) == []


def test_a_planted_read_with_no_layer_firing_is_info_only(tmp_path):
    _plant(tmp_path, "2026-12", _read())
    items = bundle.monthly_items(_at("2026-12-21"), tmp_path)
    assert _keys(items) == [("t7:read:2026-12", "INFO")]
    assert "M9 look 6" in items[0]["text"] and "layers firing: none" in items[0]["text"]


def test_a_planted_read_with_one_layer_firing_is_a_todo_naming_it(tmp_path):
    tests = {k: {"diff": 0.002, "p": 0.4, "p_holm": 0.8, "mde_realised": 0.02} for k in bundle.T7_TESTED}
    tests["leading"] = {"diff": 0.015, "p": 0.004, "p_holm": 0.012, "mde_realised": 0.009}
    tests["l5"] = {"diff": 0.02, "p": 0.001, "p_holm": 0.003, "mde_realised": 0.03}     # rejects, MDE too wide: no
    _plant(tmp_path, "2026-12", _read(tests=tests))
    items = bundle.monthly_items(_at("2026-12-21"), tmp_path)
    assert _keys(items) == [("t7:act:2026-12:leading", "TODO"), ("t7:read:2026-12", "INFO")]
    assert "leading" in items[0]["text"] and "layers firing: leading" in items[1]["text"]


def test_a_failed_control_is_a_todo(tmp_path):
    _plant(tmp_path, "2026-12", _read(controls_ok=False, gate_ok=False))
    items = bundle.monthly_items(_at("2026-12-21"), tmp_path)
    assert ("t7:control:2026-12", "TODO") in _keys(items)
    assert "negative, simulator_gate" in [i for i in items if i["key"] == "t7:control:2026-12"][0]["text"]


def test_sign_flip_counts_only_between_two_signed_reads(tmp_path):
    def t(diff):
        base = {k: {"diff": 0.004, "p": 0.4, "p_holm": 0.8, "mde_realised": 0.02} for k in bundle.T7_TESTED}
        base["sentiment"] = {"diff": diff, "p": 0.4, "p_holm": 0.8, "mde_realised": 0.02}
        return base
    _plant(tmp_path, "2026-12", _read("2026-12-21", tests=t(0.006)))
    _plant(tmp_path, "2027-01", _read("2027-01-20", tests=t(-0.006)))
    assert ("t7:flip:2027-01", "INFO") in _keys(bundle.monthly_items(_at("2027-01-22"), tmp_path))
    # near zero (|diff| < MDE / 4 = 0.005) is not a sign: no flip
    _plant(tmp_path, "2027-01", _read("2027-01-20", tests=t(-0.004)))
    assert ("t7:flip:2027-01", "INFO") not in _keys(bundle.monthly_items(_at("2027-01-22"), tmp_path))


def test_an_unreadable_archive_is_a_warning(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "2026-12.json").write_text("{not json")
    assert ("t7:unreadable:2026-12", "WARNING") in _keys(bundle.monthly_items(_at("2026-12-21"), tmp_path))


def test_build_carries_the_t7_section():
    import inspect
    assert "monthly_items(now)" in inspect.getsource(bundle.build)


# ── the writer and the look count ─────────────────────────────────────────────

def test_m9_looks_seeded_with_the_five_hand_looks_then_the_archive(tmp_path):
    first = rc.m9_looks(tmp_path / "none", "2026-12-18")
    assert first["count"] == 6 and first["dates"][-1] == "2026-12-18" and first["dates"][4] == "2026-11-20"
    rc.write_archive({"read_date": "2026-12-18"}, tmp_path)
    nxt = rc.m9_looks(tmp_path, "2027-01-20")
    assert nxt["count"] == 7 and nxt["dates"][-2:] == ["2026-12-18", "2027-01-20"]


def test_an_archive_without_read_date_is_refused_not_skipped(tmp_path):
    _plant(tmp_path, "2026-12", {"tests": {}})
    with pytest.raises(ValueError, match="read_date"):
        rc.m9_looks(tmp_path, "2027-01-20")


def test_write_archive_names_the_month_refuses_a_second_and_takes_a_missed_month(tmp_path):
    p = rc.write_archive({"read_date": "2026-12-18", "x": 1}, tmp_path)
    assert p.name == "2026-12.json" and json.loads(p.read_text())["x"] == 1
    with pytest.raises(FileExistsError):
        rc.write_archive({"read_date": "2026-12-19"}, tmp_path)
    late = rc.write_archive({"read_date": "2027-01-05"}, tmp_path, month="2026-11")
    assert late.name == "2026-11.json" and json.loads(late.read_text())["read_date"] == "2027-01-05"
    assert not list(tmp_path.glob("*.tmp"))


def test_main_refuses_before_running_when_the_month_is_archived(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "T7_READS", tmp_path)
    _plant(tmp_path, "2026-11", {"read_date": "2026-11-20"})
    monkeypatch.setattr(rc, "dated_window", lambda end: pytest.fail("must refuse before the window is built"))
    assert rc.main([str(tmp_path / "o.json"), "--end", "latest", "--archive", "--month", "2026-11"]) == 2


def test_t7_info_is_status_not_an_action_item_and_the_section_renders():
    info = {"key": "t7:read:2026-12", "section": "t7", "severity": "INFO", "first_seen": "2026-12-18",
            "where": "data/t7_reads/2026-12.json", "text": "T7 2026-12 read", "scope": None}
    todo = {**info, "key": "t7:act:2026-12:leading", "severity": "TODO", "scope": "a ruling"}
    t = bundle.throughput({"generated_at": "2026-12-11", "items": []}, [info, todo], [], "2026-12-18")
    assert t["new"] == 1                                  # the TODO only
    text = bundle.render_text({"generated_at": "2026-12-18T21:00", "host_commit": "x", "items": [info, todo],
                               "excepted": [], "throughput": t})
    assert "T7 MONTHLY READ (act rule evaluated; a layer firing or a failed control asks for a ruling) — 2" in text


def test_the_writer_keeps_numpy_booleans_booleans_for_the_bundle(tmp_path):
    """The first archived read (2026-12-18): controls() returned np.bool_, write_archive's default=str wrote "True",
    and the bundle (ok is not True) reported valid controls as not valid. Reader on the writer's real output."""
    import numpy as np
    read = _read()
    read["controls"] = {"negative_valid": np.bool_(True), "positive_valid": np.bool_(True),
                        "negative_reject_rate": np.float64(0.07)}
    read["t7_line"]["m9_looks"]["count"] = np.int64(6)
    path = rc.write_archive(read, tmp_path, "2026-12")
    back = json.loads(path.read_text())
    assert back["controls"]["negative_valid"] is True and back["t7_line"]["m9_looks"]["count"] == 6
    items = bundle._t7_month_items("2026-12", back, None, str(path))
    assert not any("not valid" in i["text"] for i in items), items


def test_due_month_reads_a_passed_month_first_then_the_current_from_the_20th(tmp_path):
    """R028's due guard: nothing before the 20th, the current month from it, none once archived, and an unfiled passed
    month before the current one (read late; the file is that month's)."""
    assert rc.due_month("2026-12-19", tmp_path) is None
    assert rc.due_month("2026-12-20", tmp_path) == "2026-12"
    _plant(tmp_path, "2026-12", {"read_date": "2026-12-18"})
    assert rc.due_month("2026-12-28", tmp_path) is None
    assert rc.due_month("2027-01-05", tmp_path) is None
    assert rc.due_month("2027-02-03", tmp_path) == "2027-01"        # January passed unread
    _plant(tmp_path, "2027-01", {"read_date": "2027-01-20"})
    assert rc.due_month("2027-02-21", tmp_path) == "2027-02"
    assert rc.due_month("2026-11-25", tmp_path) is None             # before T7_MONTHLY_START


def test_if_due_runs_nothing_when_not_due_and_archives_the_due_month(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "T7_READS", tmp_path)
    monkeypatch.setattr(rc, "due_month", lambda today, d: None)
    monkeypatch.setattr(rc, "dated_window", lambda end: pytest.fail("not due: nothing may run"))
    assert rc.main([str(tmp_path / "o.json"), "--end", "latest", "--if-due"]) == 0
    monkeypatch.setattr(rc, "due_month", lambda today, d: "2026-11")
    _plant(tmp_path, "2026-11", {"read_date": "2026-11-20"})          # the archive check sees the due month
    assert rc.main([str(tmp_path / "o.json"), "--end", "latest", "--if-due"]) == 2
