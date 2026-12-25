"""Demo config: one value per fact, and exits on the last good config (M12's demo half, R162 a, ruled 2026-11-30).

Vault: raw/notes/2026-11/2026-11-29-apex-m12-demo-half-probe-exits-need-the-last-good-config.md. Until 2026-11-30 a
missing demo file ran on demo_config._defaults() and a corrupt one was written over with them; _defaults() differed
from the file on 8 of 26 keys (stop 0.05 vs 0.07, time stop 40 vs 30). Now a missing, corrupt or incomplete file halts
demo entries with the cause on gate_cycles and one CRITICAL per cause, nothing is written over it, and demo's exits,
which have no broker legs, run on the last good config, written only from a valid read; with neither, exits halt too.

Controls: a corrupt and a missing file (entries halted, exits on the last good, file untouched); no last good copy
(exits halted, the alert says so); a trade held past the file's time stop but not past _defaults()'s closes on the last
good config, so the levels are the file's last values, not the defaults.
"""
import json
import shutil
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from backend import demo_config as dc
from backend import wallet

ROOT = Path(__file__).resolve().parents[1]
TRACKED = ROOT / "data" / "demo_config.json"


def _full() -> dict:
    return json.loads(TRACKED.read_text())


@pytest.fixture
def paths(tmp_path, monkeypatch):
    cfg, last_good = tmp_path / "demo_config.json", tmp_path / "demo_config.last_good.json"
    monkeypatch.setattr(dc, "_CONFIG_PATH", cfg)
    monkeypatch.setattr(dc, "_LAST_GOOD_PATH", last_good)
    monkeypatch.setattr(dc, "_alerted", set())
    return cfg, last_good


def _break(cfg: Path, how: str) -> None:
    if how == "missing":
        cfg.unlink(missing_ok=True)
    elif how == "corrupt":
        cfg.write_text("{ not json")
    elif how == "absent_key":
        cfg.write_text(json.dumps({k: v for k, v in _full().items() if k != "stop_loss_pct"}))
    else:
        cfg.write_text(json.dumps({**_full(), "stop_loss_pct": None}))


BROKEN = ["missing", "corrupt", "absent_key", "null_key"]


def test_the_defaults_are_gone():
    assert not hasattr(dc, "_defaults")


def test_the_tracked_demo_config_gives_every_runtime_key():
    assert dc.missing_keys(dc._upgraded(_full())) == []
    planted = {k: v for k, v in _full().items() if k != "max_hold_days"}           # control: the predicate sees a gap
    assert dc.missing_keys(planted) == ["max_hold_days"]


@pytest.mark.parametrize("how", BROKEN)
def test_a_bad_file_halts_entries_mails_once_and_writes_nothing(paths, how):
    cfg, last_good = paths
    _break(cfg, how)
    before = cfg.read_bytes() if cfg.exists() else None
    with patch("backend.alerts.alert_demo_config_unavailable") as alert:
        for _ in range(2):                                                       # the gate asks every cycle
            with pytest.raises(dc.DemoConfigUnavailable):
                dc.get_demo_config()
    assert alert.call_count == 1 and alert.call_args.args[1] is False
    assert (cfg.read_bytes() if cfg.exists() else None) == before and not last_good.exists()


def test_a_valid_read_writes_the_last_good_copy_and_rewrites_it_only_on_change(paths):
    cfg, last_good = paths
    cfg.write_text(json.dumps(_full()))
    got = dc.get_demo_config()
    assert sorted(got) == sorted(dc._KEYS) and json.loads(last_good.read_text()) == got
    stamp = last_good.stat().st_mtime_ns
    dc.get_demo_config()
    assert last_good.stat().st_mtime_ns == stamp                                 # unchanged: not rewritten
    with patch("backend.db.record_config_changes"):
        dc.set_demo_config({"max_hold_days": 31})
    dc.get_demo_config()
    assert json.loads(last_good.read_text())["max_hold_days"] == 31


@pytest.mark.parametrize("how", ["corrupt", "missing"])
def test_exits_run_on_the_last_good_config_while_entries_halt(paths, how):
    from backend.gate import gate_runner
    from backend.gate.cycle import GateCycle
    cfg, _ = paths
    cfg.write_text(json.dumps({**_full(), "max_hold_days": 30, "stop_loss_pct": 0.07}))
    dc.get_demo_config()                                                         # the last valid read
    _break(cfg, how)
    before = cfg.read_bytes() if cfg.exists() else None
    cycle = GateCycle.unrecorded()
    with patch("backend.alerts.alert_demo_config_unavailable"):
        exit_cfg = dc.get_demo_exit_config()
        assert gate_runner.run(cycle) == []
    assert exit_cfg["max_hold_days"] == 30 and exit_cfg["stop_loss_pct"] == 0.07  # the file's last values
    assert cycle.reason.startswith(f"demo_config_unavailable: demo_config.json {'missing' if how == 'missing' else 'unreadable'}")
    assert (cfg.read_bytes() if cfg.exists() else None) == before                # nothing written over the file


def test_with_no_last_good_copy_exits_halt_and_the_mail_says_so(paths):
    _break(paths[0], "missing")
    with patch("backend.alerts.alert_demo_config_unavailable") as alert, \
         pytest.raises(dc.DemoConfigUnavailable, match="demo_config.last_good.json missing"):
        dc.get_demo_exit_config()
    assert [c.args[1] for c in alert.call_args_list] == [False, True]           # entries, then exits too


def _held_trade(days_ago: int) -> dict:
    return {"id": 7, "ticker": "ZZZ", "price": 100.0, "amount": 200.0, "peak_price": 100.0,
            "exits_checked_at": None, "timestamp": "2026-10-01T15:00:00+00:00", "_days": days_ago}


def _exit_pass(monkeypatch, days_held: int) -> tuple[list, dict]:
    closed = {}
    monkeypatch.setattr(wallet, "get_open_trades", lambda: [_held_trade(days_held)])
    monkeypatch.setattr(wallet, "_batch_prices", lambda t: {"ZZZ": 100.5})          # inside every band
    monkeypatch.setattr(wallet, "_catch_up", lambda *a: None)
    monkeypatch.setattr(wallet, "_trading_days_since", lambda ts: days_held)
    monkeypatch.setattr(wallet, "close_trade", lambda **k: closed.update(k))
    monkeypatch.setattr(wallet, "update_trade_peak_price", lambda *a: None)
    monkeypatch.setattr(wallet, "set_trade_exits_checked", lambda *a: None)
    return wallet.check_exits(), closed


def test_check_exits_on_a_corrupt_file_uses_the_last_good_time_stop_not_the_old_defaults(paths, monkeypatch):
    cfg, _ = paths
    cfg.write_text(json.dumps({**_full(), "max_hold_days": 30}))
    dc.get_demo_config()
    _break(cfg, "corrupt")
    with patch("backend.alerts.alert_demo_config_unavailable"):
        out, closed = _exit_pass(monkeypatch, days_held=35)                         # past 30, short of the old 40
    assert [o["exit_reason"] for o in out] == ["TIME"] and closed["trade_id"] == 7
    assert cfg.read_text() == "{ not json"


def test_check_exits_with_neither_file_halts_and_closes_nothing(paths, monkeypatch):
    _break(paths[0], "missing")
    with patch("backend.alerts.alert_demo_config_unavailable"):
        out, closed = _exit_pass(monkeypatch, days_held=35)
    assert out == [] and closed == {}


def test_startup_reports_a_missing_file_once_and_creates_nothing(paths):
    cfg, last_good = paths
    with patch("backend.alerts.alert_demo_config_unavailable") as alert:
        dc.ensure_config_exists()
        with pytest.raises(dc.DemoConfigUnavailable):
            dc.get_demo_config()                                                 # the gate's read: same cause
    assert alert.call_count == 1 and not cfg.exists() and not last_good.exists()


def test_execute_trade_uses_the_cycles_config_and_reads_no_file(monkeypatch):
    monkeypatch.setattr(wallet, "get_demo_config", lambda: pytest.fail("a second read inside the cycle"))
    monkeypatch.setattr(wallet, "get_portfolio_summary",
                        lambda: {"open_position_count": 3, "cash": 1000.0, "sector_exposure": {}})
    result = {"ticker": "ZZZ", "sector": "Technology", "l6_review": {"position_size_pct": 0.1}}
    assert wallet.execute_trade(result, 100.0, cfg={**_full(), "l2_risk_max_positions_count": 3}) is None
    assert result["outcome_reason"] == "max_positions"


def test_the_card_endpoint_and_settings_show_unavailable_never_defaults(paths):
    from backend.routers.signals_router import get_demo_config_state, get_settings
    cfg, _ = paths
    cfg.write_text(json.dumps(_full()))
    s = get_demo_config_state()
    assert (s["available"], s["keys"], s["exits"], s["last_good"]["valid"]) == (True, 33, "file", True)
    _break(cfg, "corrupt")
    with patch("backend.alerts.alert_demo_config_unavailable"):
        s = get_demo_config_state()
        assert (s["available"], s["exits"]) == (False, "last_good") and "unreadable" in s["cause"]
        paths[1].unlink()
        assert get_demo_config_state()["exits"] == "halted"
        with patch("backend.live_config.get_live_config", return_value={}):
            assert set(get_settings()["demo"]) == {"unavailable"}


def test_readers_that_only_show_the_threshold_show_none(paths):
    from backend.weekly_report import _threshold_status
    _break(paths[0], "corrupt")
    with patch("backend.alerts.alert_demo_config_unavailable"):
        assert _threshold_status("2026-11-23T00:00:00+00:00", "2026-11-30T00:00:00+00:00")["flat"] is None


@pytest.mark.parametrize("halted,title", [(False, "demo entries halted"), (True, "demo entries and exits halted")])
def test_the_alert_names_what_halted(halted, title):
    with patch("backend.alerts._dispatch") as d:
        from backend.alerts import alert_demo_config_unavailable
        alert_demo_config_unavailable("demo_config.json missing", halted)
    assert d.call_args.args[0].endswith(title) and "not written over" in d.call_args.args[1]


def test_check40_fires_on_a_key_the_file_does_not_give(tmp_path, monkeypatch):
    from audit import _audit_core as core
    from audit import checks_config as cc
    for rel in ("backend/demo_config.py", "backend/live_config.py", "data/live_config.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "data/demo_config.json").write_text(json.dumps({**_full(), "stop_loss_pct": None}))
    monkeypatch.setattr(cc, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    cc.check40()
    b = [(f[2], f[3]) for f in core.findings if f[0] == 40 and f[3].startswith("data/")]
    assert b == [("CRITICAL", "data/demo_config.json:stop_loss_pct")]
    (tmp_path / "data/live_config.json").unlink()
    monkeypatch.setattr(core, "findings", [])
    cc.check40()
    assert [f[3] for f in core.findings if f[0] == 40 and f[3].startswith("data/")] == [
        "data/demo_config.json:stop_loss_pct", "data/live_config.json"]


def test_check40_fires_on_a_second_value_in_the_code(tmp_path, monkeypatch):
    """M12: until 2026-12-25 config.py held live's stop loss at 0.04 beside the file's 0.06, and 32 names more."""
    from audit import _audit_core as core
    from audit import checks_config as cc
    for rel in ("backend/demo_config.py", "backend/live_config.py", "backend/config.py", "data/live_config.json", "data/demo_config.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    monkeypatch.setattr(cc, "REPO", tmp_path)
    monkeypatch.setattr(cc, "flag", core.flag)

    def named():
        monkeypatch.setattr(core, "findings", [])
        cc.check40()
        return [(f[2], f[3]) for f in core.findings if f[3].startswith("backend/config.py")]

    assert named() == []
    with open(tmp_path / "backend/config.py", "a") as f:
        f.write('\nLIVE_STOP_LOSS_PCT = float(os.getenv("LIVE_STOP_LOSS_PCT", "0.04"))\nL1_ELIGIBILITY_VIX_MAX: float = 30.0\nGATE_PAUSE = 3\n')
    assert named() == [("WARNING", "backend/config.py:L1_ELIGIBILITY_VIX_MAX"), ("WARNING", "backend/config.py:LIVE_STOP_LOSS_PCT")]


# ── The starting balance: one value (2026-11-30, M12's remainder) ────────────────────────────────────────────────────
# Until 2026-11-30 config.DEMO_STARTING_BALANCE (2000) stood beside the file's starting_balance (2000): L0 read the
# file, the wallet, db and the weekly report read the constant, and no test held them equal. A Settings change to the
# file would have moved L0's equity and left cash, equity, sector exposure and the curve on 2000.

def test_the_starting_balance_constants_are_gone():
    from backend import config
    assert not hasattr(config, "DEMO_STARTING_BALANCE") and not hasattr(config, "LIVE_STARTING_BALANCE")


def test_every_demo_accounting_reader_takes_the_files_starting_balance(paths, monkeypatch):
    from backend import db, weekly_report
    cfg, _ = paths
    monkeypatch.setattr(wallet, "_batch_prices", lambda t: {})
    monkeypatch.setattr(weekly_report, "_fetch_prices", lambda t: {})

    def at(balance):
        cfg.write_text(json.dumps({**_full(), "starting_balance": balance}))
        return (db.get_portfolio_summary()["cash"], db.get_wallet_context()["starting_balance"],
                db.get_equity_curve()[0]["balance"], wallet.get_portfolio()["cash"],
                weekly_report._demo_stats("2026-11-23T00:00:00+00:00", "2026-11-30T00:00:00+00:00")["starting"])

    a, b = at(2000), at(3000)
    assert [round(y - x, 2) for x, y in zip(a, b, strict=True)] == [1000.0] * 5


def test_execute_trade_measures_sector_exposure_on_the_cycles_starting_balance(monkeypatch):
    monkeypatch.setattr(wallet, "get_portfolio_summary",
                        lambda: {"open_position_count": 0, "cash": 1000.0, "sector_exposure": {}})
    monkeypatch.setattr(wallet, "get_open_trades", list)

    def reason(start):
        result = {"ticker": "ZZZ", "sector": "Technology", "l6_review": {"position_size_pct": 0.1}}
        cfg = {**_full(), "starting_balance": start, "l2_risk_sector_cap_max": 0.04}
        assert wallet.execute_trade(result, None, cfg=cfg) is None
        return result["outcome_reason"]

    assert reason(2000) == "sector_cap"            # 100 / 2000 = 5 % over a 4 % cap
    assert reason(4000) == "price_missing"         # 100 / 4000 = 2.5 %: passes the cap, stops at the next check


def test_the_starting_balance_reads_like_the_exits(paths):
    cfg, last_good = paths
    cfg.write_text(json.dumps({**_full(), "starting_balance": 2500}))
    dc.get_demo_config()
    _break(cfg, "corrupt")
    with patch("backend.alerts.alert_demo_config_unavailable"):
        assert dc.starting_balance() == 2500.0                                   # the last good copy
        last_good.unlink()
        with pytest.raises(dc.DemoConfigUnavailable):
            dc.starting_balance()


def test_the_copy_age_is_the_last_valid_read_refreshed_at_most_hourly(paths):
    # 2026-12-21 (INDEX "APEX demo Test-tab age reads its last valid read"): the Test tab showed the copy's last change,
    # so a file read fine every cycle could show a months-old copy. The roster's form (ticker_config, 12-03).
    import os
    import time
    cfg, last_good = paths
    cfg.write_text(json.dumps(_full()))
    dc.get_demo_config()
    old = time.time() - 2 * 3600
    os.utime(last_good, (old, old))
    dc.get_demo_config()                               # same content, two hours old: refreshed
    assert time.time() - last_good.stat().st_mtime < 60
    recent = time.time() - 600
    os.utime(last_good, (recent, recent))
    dc.get_demo_config()                               # ten minutes old: left alone
    assert abs(last_good.stat().st_mtime - recent) < 1
    lg = dc.state()["last_good"]
    assert lg["valid"] and abs(datetime.fromisoformat(lg["last_valid_read"]).timestamp() - recent) < 1
