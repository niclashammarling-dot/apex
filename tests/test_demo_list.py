"""backend/demo_list.py: a change by hand in demo's settings goes in with its reason, and the list and the registry follow (2026-12-27)."""
import json
from datetime import date

import pytest

from backend import demo_config, demo_list
from tests.book_cfg import demo_cfg, live_cfg

DAY = date(2027, 1, 2)


@pytest.fixture
def files(tmp_path, monkeypatch):
    """Demo's file, live's, the list and the registry in a folder of their own; read() gives the last three."""
    stored = demo_cfg(stop_loss_pct=0.08, take_profit_pct=0.06, l1_eligibility_regime_on=False)
    monkeypatch.setattr(demo_config, "get_demo_config", lambda: dict(stored))
    monkeypatch.setattr(demo_config, "set_demo_config", lambda u, source: stored.update({k: v for k, v in u.items() if k in demo_config._KEYS}) or dict(stored))
    monkeypatch.setattr("backend.live_config.get_live_config", lambda: live_cfg(stop_loss_pct=0.08, take_profit_pct=0.06, l1_eligibility_regime_on=True))
    listed, params = tmp_path / "list.json", tmp_path / "params.json"
    listed.write_text(json.dumps({"_doc": "d", "differences": {"l1_eligibility_regime_on": {"live": True, "demo": False, "since": "demo 2026-12-26", "why": "a test"}}, "next": []}))
    params.write_text(json.dumps({"_doc": "p", "parameters": {"data/demo_config.json:stop_loss_pct": {"value": 0.08, "kind": "measured", "tier": "money", "source": "R218"}}}))
    monkeypatch.setattr(demo_list, "LIST", listed)
    monkeypatch.setattr(demo_list, "PARAMS", params)
    return lambda: (stored, json.loads(listed.read_text())["differences"], json.loads(params.read_text())["parameters"])


def test_a_change_by_hand_without_a_reason_is_refused_and_nothing_is_written(files):
    before = json.dumps(files())
    with pytest.raises(demo_list.NoReason, match=r"say why \(stop_loss_pct\)"):
        demo_list.by_hand({"stop_loss_pct": 0.1, "take_profit_pct": 0.06}, "  test  ", DAY)
    assert json.dumps(files()) == before
    assert demo_list.by_hand({"stop_loss_pct": 0.08}, "", DAY)["stop_loss_pct"] == 0.08 and json.dumps(files()) == before      # nothing changed: nothing asked


def test_the_reason_goes_into_the_list_as_his_word_and_the_number_loses_its_test(files):
    demo_list.by_hand({"stop_loss_pct": 0.1, "l1_eligibility_regime_on": True, "no_such_key": 1}, "I want to see  a wider stop", DAY)
    stored, listed, params = files()
    assert stored["stop_loss_pct"] == 0.1 and set(listed) == {"stop_loss_pct"}                                               # the layer is on again, as live's
    row = listed["stop_loss_pct"]
    assert (row["live"], row["demo"], row["since"], row["answer"]) == (0.08, 0.1, "demo 2027-01-02", "his word") and "counts" not in row
    assert row["why"] == "By hand 2027-01-02: I want to see a wider stop"
    p = params["data/demo_config.json:stop_loss_pct"]
    assert (p["value"], p["kind"]) == (0.1, "chosen") and "a wider stop" in p["source"] and p["review"].startswith("INDEX")


def test_the_registry_accepts_what_a_change_by_hand_writes():
    """The form the registry's own test asks for: a change by hand leaves the next run green."""
    from audit import parameters as P
    row = {**demo_list.HIS_WORD, "in": "2027-01-02", "key": "stop_loss_pct", "demo": 0.1, "why": "By hand 2027-01-02: a wider stop"}
    got = demo_list.sourced({"parameters": P.load_registry()}, [row])["parameters"]
    assert P.problems(got, P.applied() | {"data/demo_config.json:stop_loss_pct": 0.1}) == []


def test_the_settings_page_asks_for_the_reason(files):
    from fastapi import HTTPException

    from backend.routers.signals_router import update_demo_settings
    with pytest.raises(HTTPException) as e:
        update_demo_settings({"stop_loss_pct": 0.1, "reason": ""})
    assert e.value.status_code == 400 and "say why (stop_loss_pct)" in e.value.detail
    assert update_demo_settings({"stop_loss_pct": 0.1, "reason": "a wider stop, as an experiment"})["config"]["stop_loss_pct"] == 0.1
    assert "reason" not in files()[0]
