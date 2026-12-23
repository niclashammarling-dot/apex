"""CHECK 110 — a tracked module past 2,000 lines is a WARNING naming its split proposal or asking for one (2026-12-18;
vault INDEX "APEX lint split part (3)": the vault lint printed db.py's FAIL from 11-08 with no reader in APEX)."""
from audit import _audit_core as core
from audit import checks_code as cc


def _run(monkeypatch, tmp_path, files, proposals, **kw):
    import subprocess
    for rel, n in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x = 1\n" * n)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    monkeypatch.setattr(core, "REPO", tmp_path)
    monkeypatch.setattr(cc, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    cc.check110(proposals=proposals, **kw)
    return [(f[3], f[4]) if not kw else (f[2], f[3], f[4]) for f in core.findings if f[0] == 110]


def test_a_long_module_warns_and_names_its_proposal_or_asks_for_one(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {"backend/big.py": 2001, "audit/long.py": 2600, "backend/ok.py": 2000,
                                       "tests/huge_test.py": 4000},
               {"backend/big.py": ("vault note X", "phase 1, S", None)})
    assert [w for w, _ in out] == ["audit/long.py", "backend/big.py"], out
    assert "no split proposal yet" in out[0][1] and "build its next step: phase 1, S" in out[1][1]


def test_a_register_has_no_limit_and_a_ruled_split_warns_from_the_day_after_its_date(monkeypatch, tmp_path):
    files = {"backend/big.py": 2600, "audit/register.py": 9000}
    kw = {"proposals": {"backend/big.py": ("R228 a", "the schema first", "2026-12-30")}, "registers": {"audit/register.py": "read by number"}}
    (tmp_path / "a").mkdir()
    out = _run(monkeypatch, tmp_path / "a", files, today="2026-12-30", **kw)
    assert [(s, w) for s, w, _ in out] == [("INFO", "backend/big.py")] and "by 2026-12-30" in out[0][2], out
    (tmp_path / "b").mkdir()
    assert [(s, w) for s, w, _ in _run(monkeypatch, tmp_path / "b", files, today="2026-12-31", **kw)] == [("WARNING", "backend/big.py")]


def test_the_real_proposals_and_registers_point_at_tracked_modules():
    assert all((cc.REPO / rel).is_file() for rel in (*cc._C110_PROPOSALS, *cc._C110_REGISTERS))
