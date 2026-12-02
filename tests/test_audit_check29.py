"""CHECK 29 — live sector exposure cap wiring (2026-05-07; ported to get_sectors() 2026-12-02).

478c9f1 (2026-11-28) moved the live runner's ticker→sector map from config.SECTORS to
ticker_config.get_sectors(). The check still read the old import, raised a false CRITICAL on
11-30 and 12-01, and returned before its other three assertions. These tests run it on the real
runner (clean) and on copies with one assertion broken each (fires), so each part is armed.
"""
from pathlib import Path

REAL = Path(__file__).resolve().parent.parent / "backend/gate/gate_runner_live.py"


def _run29(tmp_path, monkeypatch, text):
    from audit import _audit_core as core
    from audit import checks_gate as cg
    repo = tmp_path / "repo"
    (repo / "backend/gate").mkdir(parents=True, exist_ok=True)
    (repo / "backend/gate/gate_runner_live.py").write_text(text)
    monkeypatch.setattr(cg, "REPO", repo)
    monkeypatch.setattr(core, "REPO", repo)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check29()
    return [(f[2], f[4]) for f in core.findings if f[0] == 29]


def test_real_runner_is_clean(tmp_path, monkeypatch):
    assert _run29(tmp_path, monkeypatch, REAL.read_text()) == []


def test_fires_when_the_map_is_not_built_from_get_sectors(tmp_path, monkeypatch):
    src = REAL.read_text()
    old_form = "\n".join("from backend.config import SECTORS" if l.startswith("from backend.ticker_config import")
                         else l for l in src.splitlines()).replace("get_sectors()", "SECTORS")
    out = _run29(tmp_path, monkeypatch, old_form)
    assert len(out) == 1 and out[0][0] == "CRITICAL" and "get_sectors()" in out[0][1]


def test_later_assertions_are_reached_and_fire(tmp_path, monkeypatch):
    src = REAL.read_text()
    one_branch = src.replace("sector_exposure_live[sector] = projected", "sector_exposure_live[sector] = 0", 1)
    out = _run29(tmp_path, monkeypatch, one_branch)
    assert out == [("CRITICAL", "sector_exposure_live update appears 1x — must be in both normal and overflow branches")]
    no_caps = src.replace("dynamic_caps_live", "caps_live")
    assert any("dynamic_caps_live not computed" in m for _, m in _run29(tmp_path, monkeypatch, no_caps))
