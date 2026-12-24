"""
One config_changes row per runtime config write that changes a key (vault scope
raw/notes/2026-11/2026-11-06-apex-scopes-gate-decision-inputs-per-row-and-config-change-log.md, Job 2; built
2026-11-07), and the bundle's config diff names the commit or change row behind a diff (item 6: the 11-06 bundle
flagged the decided lock_leading_min_pass retirement, 819d590, as undecided; Niclas: "så att nästa pensionering inte
flaggas igen"). Config files are pointed at tmp paths: conftest redirects the DB, not the config files.
"""
import json
import subprocess

import pytest

import backend.db as db


@pytest.fixture
def book(tmp_path, monkeypatch):
    import backend.live_config as lc
    path = tmp_path / "live_config.json"
    monkeypatch.setattr(lc, "_CONFIG_PATH", path)
    conn = db.get_db()
    try:
        conn.execute("DELETE FROM config_changes")
        conn.commit()
    finally:
        conn.close()
    return lc, path


def _rows():
    return db.get_config_changes(limit=500)


def _seed_demo(dc):
    """The tracked demo file written through the writer (2026-11-30, R162 a: there are no demo defaults to
    materialize any more; ensure_config_exists only reports a missing file)."""
    from pathlib import Path
    tracked = Path(__file__).resolve().parents[1] / "data" / "demo_config.json"
    dc._write_atomic(json.loads(tracked.read_text()), source="test_seed")


def _seed_live(lc):
    """A complete live file written through the writer (2026-11-21, M12/R090 a: there are no live defaults to
    materialize any more; ensure_config_exists only reports a missing file)."""
    cfg = {k: 0.5 for k in lc._KEYS}
    cfg.update(l3_score_threshold_min=0.65, l5_positioning_leading_mode="pooled_scalar",
               live_account_since="2026-07-07", l1_eligibility_position_open_count=1, names_added_count=0, report_hold_days=0)    # live refuses another of these
    lc._write_atomic(cfg, source="test_seed")


def test_one_changed_key_gives_one_row_with_old_and_new(book):
    lc, path = book
    _seed_live(lc)
    before = _rows()
    assert before and {r["source"] for r in before} == {"test_seed"}
    cur = lc.get_live_config()["l3_score_threshold_min"]
    lc.set_live_config({"l3_score_threshold_min": cur + 0.01})
    # The new rows are the ones not there before, not the top of a ts-ordered list: in the full local run 12-16 a
    # seed row sorted above the settings row (wall-clock ts; cause unproven, a WSL clock step is the candidate).
    new = [r for r in _rows() if r not in before]
    assert len(new) == 1 and new[0]["key"] == "l3_score_threshold_min" and new[0]["source"] == "settings"
    assert json.loads(new[0]["old"]) == cur and json.loads(new[0]["new"]) == pytest.approx(cur + 0.01)


def test_a_write_with_the_same_values_records_nothing(book):
    lc, _ = book
    _seed_live(lc)
    n0 = len(_rows())
    lc.set_live_config(dict(lc.get_live_config()))
    assert len(_rows()) == n0


def test_a_corrupt_file_is_never_written_over_and_records_nothing(book, monkeypatch):
    """R090 a (2026-11-21): the corrupt-reset write is gone; the file stays as evidence for the operator."""
    lc, path = book
    path.write_text("{ not json")
    monkeypatch.setattr("backend.alerts.alert_live_config_unavailable", lambda *a, **k: None)
    with pytest.raises(lc.LiveConfigUnavailable):
        lc.get_live_config()
    assert path.read_text() == "{ not json" and _rows() == []


def test_promote_records_its_source_and_demo_records_too(book, tmp_path, monkeypatch):
    lc, _ = book
    _seed_live(lc)
    cur = lc.get_live_config()["l3_score_threshold_min"]
    lc.set_live_config({"l3_score_threshold_min": cur + 0.02}, source="promote")
    assert _rows()[0]["source"] == "promote"
    import backend.demo_config as dc
    monkeypatch.setattr(dc, "_CONFIG_PATH", tmp_path / "demo_config.json")
    _seed_demo(dc)
    d = dc.get_demo_config()["l3_score_threshold_min"]
    dc.set_demo_config({"l3_score_threshold_min": d + 0.01})
    _assert_demo_row_recorded()


def _assert_demo_row_recorded():
    """The demo write's own row, read by its file, not as the newest row overall (2026-12-14): the test read
    _rows()[0] and failed once in a full run (2026-12-04, text not kept) and never alone. A clock step back between the
    live and the demo write (WSL2) puts the promote row first while both were recorded; a record that failed (logged,
    never blocking the write) leaves no demo row. The message keeps the rows, so a next failure says which."""
    rows = _rows()
    demo = [r for r in rows if r["file"] == "demo_config.json" and r["source"] == "settings"]
    assert demo and demo[0]["key"] == "l3_score_threshold_min", rows[:5]


def test_a_clock_step_back_between_the_writes_still_finds_the_demo_row(book, tmp_path, monkeypatch):
    lc, _ = book
    _seed_live(lc)
    cur = lc.get_live_config()["l3_score_threshold_min"]
    lc.set_live_config({"l3_score_threshold_min": cur + 0.02}, source="promote")
    import backend.demo_config as dc
    monkeypatch.setattr(dc, "_CONFIG_PATH", tmp_path / "demo_config.json")
    _seed_demo(dc)
    from datetime import datetime as real

    class Back(real):                              # the demo write's clock reads a day earlier
        @classmethod
        def now(cls, tz=None):
            return real.now(tz).replace(year=2000)
    monkeypatch.setattr(db, "datetime", Back)
    dc.set_demo_config({"l3_score_threshold_min": dc.get_demo_config()["l3_score_threshold_min"] + 0.01})
    top = _rows()[0]                                   # by their number since 2026-12-25; by time the seed's rows came first
    assert (top["file"], top["key"], top["source"]) == ("demo_config.json", "l3_score_threshold_min", "settings")
    _assert_demo_row_recorded()


def test_the_endpoint_returns_the_latest_rows(book):
    lc, _ = book
    _seed_live(lc)
    from backend.routers.signals_router import get_config_change_log
    out = get_config_change_log(limit=3)
    assert len(out["rows"]) == 3 and out["as_of"]


SINCE = "2026-11-01T00:00:00+00:00"     # the previous bundle; the key was added before it


def _repo_with_removal(tmp_path, commit: bool):
    import os
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)

    def run(*a, date=None):
        env = {**os.environ, **({"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else {})}
        subprocess.run(a, cwd=repo, check=True, capture_output=True, env=env)
    run("git", "init", "-q")
    run("git", "config", "user.email", "t@t")
    run("git", "config", "user.name", "t")
    (repo / "data/live_config.json").write_text('{"zz_retired_key": 2, "kept": 1}')
    run("git", "add", "-A")
    run("git", "commit", "-q", "-m", "before", date="2026-10-01T12:00:00+00:00")
    if commit:
        (repo / "data/live_config.json").write_text('{"kept": 1}')
        run("git", "commit", "-q", "-am", "Retire zz_retired_key: no reader", date="2026-11-05T12:00:00+00:00")
    return repo


@pytest.mark.parametrize("commit", [True, False], ids=["with commit", "without"])
def test_the_bundle_names_the_commit_behind_a_diff_or_warns(tmp_path, monkeypatch, book, commit):
    from audit import bundle
    monkeypatch.setattr(bundle, "REPO", _repo_with_removal(tmp_path, commit))
    items = bundle.config_items({"live_config": {"zz_retired_key": 2, "kept": 1}}, {"live_config": {"kept": 1}},
                                since=SINCE)
    [it] = items
    if commit:
        assert it["severity"] == "INFO" and "Retire zz_retired_key" in it["text"]
    else:
        assert it["severity"] == "WARNING" and "no commit or change row" in it["text"]


def test_the_bundle_names_a_runtime_write_behind_a_diff(tmp_path, monkeypatch, book):
    from audit import bundle
    monkeypatch.setattr(bundle, "REPO", _repo_with_removal(tmp_path, commit=False))
    db.record_config_changes("live_config.json", "settings", {"zz_tuned": 0.6}, {"zz_tuned": 0.65})
    [it] = bundle.config_items({"live_config": {"zz_tuned": 0.6}}, {"live_config": {"zz_tuned": 0.65}},
                               since=SINCE)
    assert it["severity"] == "INFO" and "settings write" in it["text"]


def test_a_branch_commit_merged_after_the_previous_bundle_is_found_by_commit_range(tmp_path, monkeypatch, book):
    # 819d590 was dated 10-28 on its branch and merged 10-31: a date window misses it, the commit range does not.
    from audit import bundle
    repo = _repo_with_removal(tmp_path, commit=True)              # the removal is dated 11-05
    first = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=repo, capture_output=True,
                           text=True).stdout.strip()
    monkeypatch.setattr(bundle, "REPO", repo)
    [it] = bundle.config_items({"live_config": {"zz_retired_key": 2, "kept": 1}}, {"live_config": {"kept": 1}},
                               since="2026-12-01T00:00:00+00:00", since_commit=first)   # the date alone would miss it
    assert it["severity"] == "INFO" and "Retire zz_retired_key" in it["text"]


def test_promote_copies_demo_thresholds_into_live_and_records_promote(book, tmp_path, monkeypatch):
    # The Promote endpoint (edited 2026-11-07 to pass source="promote"; the function ratchet's change gate asked for
    # this test). Account-size keys stay out (_PROMOTE_EXCLUDE); every promoted key that changed gets a promote row.
    import backend.demo_config as dc
    from backend.routers import live_router
    lc, _ = book
    monkeypatch.setattr(dc, "_CONFIG_PATH", tmp_path / "demo_config.json")
    monkeypatch.setattr(live_router, "LIVE_ENABLED", True)
    _seed_live(lc)
    _seed_demo(dc)
    live_before = lc.get_live_config()
    days = dc.get_demo_config()["max_hold_days"]
    dc.set_demo_config({"max_hold_days": days + 3})
    out = live_router.promote_demo_to_live()
    assert out["promoted"] and out["config"]["max_hold_days"] == days + 3
    assert out["config"]["starting_balance"] == live_before["starting_balance"]          # excluded from Promote
    promoted = [r for r in _rows() if r["source"] == "promote"]
    assert any(r["key"] == "max_hold_days" for r in promoted)
    assert not {r["key"] for r in promoted} & (lc.own_ruling() | {"starting_balance"})


def test_promote_takes_nothing_that_demo_tries(book, tmp_path, monkeypatch):
    """Four of the eleven keys of demo's new form went with the button: fourteen places, a sector's cap of 0.5, and the sentiment's and the
    score's limits, half a form nobody had tried (2026-12-27). What demo's list says the books differ on reaches live by its own ruling."""
    import json
    from pathlib import Path

    import backend.demo_config as dc
    from backend import demo_list
    from backend.routers import live_router, signals_router
    lc, _ = book
    monkeypatch.setattr(live_router, "LIVE_ENABLED", True)
    monkeypatch.setattr(dc, "_CONFIG_PATH", tmp_path / "demo_config.json")
    real = Path(lc.__file__).resolve().parents[1] / "data"
    for m, f in ((lc, "live_config.json"), (dc, "demo_config.json")):                 # the two files as they are served
        m._CONFIG_PATH.write_text((real / f).read_text(encoding="utf-8"), encoding="utf-8")
    before, listed = lc.get_live_config(), set(json.loads(demo_list.LIST.read_text(encoding="utf-8"))["differences"])
    differ = {k for k in before if k in dc._KEYS and dc.get_demo_config()[k] != before[k]}
    assert {"l2_risk_max_positions_count", "l2_risk_sector_cap_max", "l4_sentiment_grok_min"} <= differ <= listed | {"starting_balance"}
    out = live_router.promote_demo_to_live()
    assert out["config"] == before and set(out["held_back"]) == differ
    assert differ <= set(signals_router.get_settings()["own_ruling"])
    monkeypatch.setattr(demo_list, "LIST", tmp_path / "no list")                       # a list that cannot be read promotes nothing
    dc.set_demo_config({"max_hold_days": before["max_hold_days"] + 3})
    with pytest.raises(OSError):
        live_router.promote_demo_to_live()
    assert lc.get_live_config() == before and signals_router.get_settings()["own_ruling"] is None


def test_promote_is_refused_when_live_is_disabled(monkeypatch):
    from fastapi import HTTPException

    from backend.routers import live_router
    monkeypatch.setattr(live_router, "LIVE_ENABLED", False)
    with pytest.raises(HTTPException):
        live_router.promote_demo_to_live()
