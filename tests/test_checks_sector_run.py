"""checks_sector.run(): which checks the nightly sector module runs.

Added 2026-12-17 with CHECK 71's retirement (R198 a): run() lost its check71() call, and a retired check must not be
called by the nightly. Every check function is stubbed to record its call; nothing reads data.
"""
from audit import checks_sector

RUNS = ["check5", "check27", "check36", "check41", "check42", "check43", "check57",
        "check63", "check65", "check67", "check68", "check69"]


def test_run_calls_each_active_check_once_in_order_and_not_the_retired_71(monkeypatch):
    called = []
    for name in RUNS:
        monkeypatch.setattr(checks_sector, name, lambda n=name: called.append(n))
    monkeypatch.setattr(checks_sector, "check71", lambda: called.append("check71"), raising=False)
    checks_sector.run()
    assert called == RUNS
    assert not hasattr(checks_sector, "_entry_floor_sweep")
