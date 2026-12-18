"""Runtime config writes keep each key's kind, in both books (2026-12-18; backend/config_types.py).

Founding shape: a cleared non-nullable settings field sent "" and an entered 0 sent "0"; both setters wrote them into
the book's config, which the gate reads as it stands. Found by the CHECK 11 control sweep."""
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(params=["demo", "live"])
def book(request, tmp_path, monkeypatch):
    import backend.demo_config as dc
    import backend.live_config as lc
    mod = dc if request.param == "demo" else lc
    path = tmp_path / f"{request.param}_config.json"
    monkeypatch.setattr(mod, "_CONFIG_PATH", path)
    if hasattr(mod, "_LAST_GOOD_PATH"):
        monkeypatch.setattr(mod, "_LAST_GOOD_PATH", tmp_path / f"{request.param}_config.last_good.json")
    mod._write_atomic(json.loads((REPO / "data" / f"{request.param}_config.json").read_text()), source="test_seed")
    setter = getattr(mod, f"set_{request.param}_config")
    return request.param, mod, setter, path


@pytest.mark.parametrize("value", ["", "0", "0.07", True, float("nan"), None, [0.07]])
def test_a_wrong_kind_is_refused_and_nothing_is_written(book, value):
    from backend.config_types import ConfigTypeError
    _, _, setter, path = book
    before = path.read_text()
    with pytest.raises(ConfigTypeError, match="take_profit_pct"):
        setter({"take_profit_pct": value, "stop_loss_pct": 0.03})
    assert path.read_text() == before


def test_numbers_and_zero_for_off_are_written(book):
    _, mod, setter, path = book
    out = setter({"take_profit_pct": 0.07, "max_hold_days": 25, "profit_lock_trigger_pct": 0})
    stored = json.loads(path.read_text())
    assert out["take_profit_pct"] == 0.07 and stored["max_hold_days"] == 25 and stored["profit_lock_trigger_pct"] == 0
    assert getattr(mod, f"get_{book[0]}_config")()["profit_lock_trigger_pct"] == 0     # the book still reads


def test_null_is_refused_for_a_profit_lock_key(book):
    # Until 12-18 the form sent null for a cleared profit-lock field; the readers count null as no value, so the
    # save halted the book's entries (DemoConfigUnavailable / LiveConfigUnavailable, CRITICAL).
    from backend.config_types import ConfigTypeError
    _, _, setter, path = book
    before = path.read_text()
    with pytest.raises(ConfigTypeError, match="profit_lock_trigger_pct=None"):
        setter({"profit_lock_trigger_pct": None})
    assert path.read_text() == before


def test_a_string_key_refuses_an_empty_string(book):
    from backend.config_types import ConfigTypeError
    _, _, setter, _ = book
    with pytest.raises(ConfigTypeError, match="l5_positioning_leading_mode"):
        setter({"l5_positioning_leading_mode": ""})


def test_the_endpoint_answers_400_with_the_key(book):
    from backend.routers import signals_router as sr
    name, _, _, _ = book
    with pytest.raises(HTTPException) as e:
        getattr(sr, f"update_{name}_settings")({"take_profit_pct": ""})
    assert e.value.status_code == 400 and "take_profit_pct" in e.value.detail


def test_the_settings_form_sends_zero_not_null_for_a_cleared_nullable_field():
    app = (REPO / "frontend/src/App.jsx").read_text()
    assert '(isNullable ? 0 : "")' in app and "isNullable ? null" not in app
