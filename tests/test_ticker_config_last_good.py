"""R176 a's fallback role (built 2026-12-07): data/tickers.json is the roster's only source, a valid read keeps a last
good copy, an unreadable file serves the copy, neither raises with both causes, edits refuse on an unreadable file and
saves are atomic. Every failure is induced. Spec: vault raw/notes/2026-12/2026-12-03-apex-6b-broad-catch-places-prep.md
item 1. Until 2026-12-07 an unreadable file returned config.SECTORS and a readable one was merged over it."""
import json
import os
import time

import pytest

from backend import ticker_config as tc

ROSTER = {"Technology": {"etf": "XLK", "tickers": ["AAPL", "MSFT"]},
          "Energy": {"etf": "XLE", "tickers": ["XOM"]}}


@pytest.fixture
def paths(tmp_path, monkeypatch):
    f, lg = tmp_path / "tickers.json", tmp_path / "tickers.last_good.json"
    monkeypatch.setattr(tc, "_CONFIG_PATH", f)
    monkeypatch.setattr(tc, "_LAST_GOOD_PATH", lg)
    return f, lg


def test_a_valid_read_returns_the_file_alone_and_writes_the_copy(paths):
    f, lg = paths
    f.write_text(json.dumps(ROSTER))
    assert tc.get_sectors() == ROSTER                  # no merge with config.SECTORS
    assert json.loads(lg.read_text()) == ROSTER


def test_a_non_json_file_beside_a_valid_copy_returns_the_copy(paths):
    f, lg = paths
    lg.write_text(json.dumps(ROSTER))
    f.write_text("{ not json")
    assert tc.get_sectors() == ROSTER
    assert tc.state()["serving"] == "last_good"


def test_with_both_unreadable_it_raises_with_both_causes(paths):
    f, lg = paths
    f.write_text("{ not json")
    lg.write_text("[]")
    with pytest.raises(tc.RosterUnavailable) as e:
        tc.get_sectors()
    assert "tickers.json unreadable" in str(e.value) and "tickers.last_good.json is not a roster" in str(e.value)
    assert tc.state()["serving"] == "unavailable"


def test_a_missing_file_and_no_copy_raises_never_config_sectors(paths):
    with pytest.raises(tc.RosterUnavailable, match="tickers.json missing; tickers.last_good.json missing"):
        tc.get_sectors()


def test_a_sector_without_tickers_is_not_a_valid_roster(paths):
    f, lg = paths
    f.write_text(json.dumps({**ROSTER, "Energy": {"etf": "XLE", "tickers": []}}))
    with pytest.raises(tc.RosterUnavailable, match="without a ticker list: Energy"):
        tc.get_sectors()
    assert not lg.exists()                             # the copy is never written from an invalid read


def test_add_ticker_on_an_unreadable_file_refuses_and_leaves_its_bytes(paths):
    f, lg = paths
    lg.write_text(json.dumps(ROSTER))                  # a valid copy must not let an edit through
    f.write_text("{ not json")
    with pytest.raises(tc.RosterUnavailable):
        tc.add_ticker("Technology", "NVDA")
    with pytest.raises(tc.RosterUnavailable):
        tc.remove_ticker("Technology", "AAPL")
    with pytest.raises(tc.RosterUnavailable):
        tc.set_sector_tickers("Technology", ["NVDA"])
    assert f.read_text() == "{ not json"


def test_add_ticker_on_a_valid_file_saves_it(paths):
    f, _ = paths
    f.write_text(json.dumps(ROSTER))
    tc.add_ticker("Energy", "CVX")
    assert json.loads(f.read_text())["Energy"]["tickers"] == ["XOM", "CVX"]


def test_a_save_that_fails_mid_write_leaves_the_old_file(paths, monkeypatch):
    f, _ = paths
    f.write_text(json.dumps(ROSTER))
    before = f.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full (induced)")
    monkeypatch.setattr(tc.json, "dump", boom)
    with pytest.raises(OSError, match="induced"):
        tc.add_ticker("Energy", "CVX")
    assert f.read_bytes() == before
    assert [p.name for p in f.parent.iterdir() if p.suffix == ".tmp"] == []


def test_the_copy_age_is_refreshed_by_a_valid_read_at_most_hourly(paths):
    f, lg = paths
    f.write_text(json.dumps(ROSTER))
    tc.get_sectors()
    old = time.time() - 2 * 3600
    os.utime(lg, (old, old))
    tc.get_sectors()                                   # same content, two hours old: refreshed
    assert time.time() - lg.stat().st_mtime < 60
    recent = time.time() - 600
    os.utime(lg, (recent, recent))
    tc.get_sectors()                                   # ten minutes old: left alone
    assert abs(lg.stat().st_mtime - recent) < 1


def test_check98_flags_an_unreadable_roster_file_and_names_the_copy_age(tmp_path, monkeypatch):
    from audit import _audit_core as core
    from audit import checks_code as cc
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "tickers.json").write_text("{ not json")
    (tmp_path / "data" / "tickers.last_good.json").write_text(json.dumps(ROSTER))
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cc, "flag", core.flag)
    monkeypatch.setattr(cc, "REPO", tmp_path)
    cc.check98(valid=True, floor={"roster": {"hash": "x", "n_tickers": 3}})
    rows = [f for f in core.findings if f[0] == 98]
    assert len(rows) == 1 and rows[0][2] == "WARNING"
    assert "roster file unreadable" in rows[0][4] and "tickers.last_good.json, 0.0 h old" in rows[0][4]


def test_the_ops_endpoint_serves_the_state(paths):
    from backend.routers.signals_router import get_roster_state
    f, lg = paths
    f.write_text(json.dumps(ROSTER))
    s = get_roster_state()
    assert s["available"] and s["sectors"] == 2 and s["serving"] == "file" and "as_of" in s
    assert not s["last_good"]["valid"]                 # state() only reads; get_sectors() writes the copy
    tc.get_sectors()
    f.write_text("{ not json")
    s = get_roster_state()
    assert not s["available"] and s["serving"] == "last_good" and s["last_good"]["valid"]
