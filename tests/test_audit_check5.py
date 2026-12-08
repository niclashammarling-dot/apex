"""CHECK 5 - sector name strings. It searched config.py for a `SECTORS = [...]` list that never existed (SECTORS is a
dict), returned at that guard on every run, and the pyramid read it as clean (found 2026-12-08). Positive control:
on the real config.py it now reports that it did not evaluate; on the parent it reported nothing."""


def _run5(monkeypatch):
    from audit import _audit_core as core
    from audit import checks_sector as cs
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cs, "flag", core.flag)
    cs.check5()
    return [(f[2], f[4]) for f in core.findings if f[0] == 5]


def test_blind_check_says_so_instead_of_clean(monkeypatch):
    out = _run5(monkeypatch)
    assert len(out) == 1 and out[0][0] == "WARNING" and "did not evaluate" in out[0][1], out


def test_missing_config_is_a_finding(monkeypatch, tmp_path):
    from audit import checks_sector as cs
    monkeypatch.setattr(cs, "REPO", tmp_path)
    out = _run5(monkeypatch)
    assert out and "config.py missing" in out[0][1], out
