"""CHECK 111, the midday audit run (2026-12-21; riktning 2026-12-20, Niclas: "Det räcker med 2: kl 12 och 22:33").
Founding case: the backend published only on weekday evenings, and the 12-21 opener read Friday 22:34's CRITICAL 6
(fixed 23:13 that evening) as current; the noon task's missed or failed day must show at the next run."""
from datetime import date

from audit import _audit_core as core
from audit import checks_gate as cg


def _run(tmp_path, monkeypatch, logs, today=date(2026, 12, 24)):
    (tmp_path / "logs").mkdir(exist_ok=True)
    for d, text in logs.items():
        (tmp_path / "logs" / f"audit_publish_{d}.log").write_text(text)
    monkeypatch.setattr(cg, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check111(today)
    return [(f[2], f[4]) for f in core.findings if f[0] == 111]


OK = "2026-12-21 12:00:01 CET | start: publish_state --midday\n2026-12-21 12:01:20 CET | end: rc=0\n"


def test_every_day_ran_is_clean(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, {d: OK for d in ("2026-12-21", "2026-12-22", "2026-12-23")}) == []


def test_a_missing_day_fires(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, {"2026-12-21": OK, "2026-12-23": OK})
    assert out == [("WARNING", out[0][1])] and out[0][1].startswith("2026-12-22: no midday audit run")


def test_a_day_that_is_past_is_information_from_its_fourth(tmp_path, monkeypatch):
    logs = {d: OK for d in ("2026-12-21", "2026-12-23", "2026-12-24", "2026-12-25")}
    assert [s for s, _ in _run(tmp_path, monkeypatch, logs, today=date(2026, 12, 24))] == ["WARNING"]
    assert [s for s, _ in _run(tmp_path, monkeypatch, logs, today=date(2026, 12, 25))] == ["INFO"]


def test_a_failed_or_unfinished_run_fires(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, {"2026-12-21": OK, "2026-12-22": "start\nend: rc=1\n",
                                       "2026-12-23": "start: publish_state --midday\n"})
    assert [t[:10] for _, t in out] == ["2026-12-22", "2026-12-23"]
    assert "rc 1" in out[0][1] and "never written" in out[1][1]


def test_today_and_days_before_the_task_are_not_judged(tmp_path, monkeypatch):
    assert _run(tmp_path, monkeypatch, {}, today=date(2026, 12, 21)) == []          # first day: nothing due yet
    out = _run(tmp_path, monkeypatch, {}, today=date(2026, 12, 22))
    assert [t[:10] for _, t in out] == ["2026-12-21"]                                  # not 12-15..12-20
