"""CHECK 72 — the activities feed's raw contract (built 2026-12-09; Niclas: "bygg den nu, och lås versionen").

The guard in get_activities raises on a row missing a key it reads, so a renamed key reaches the exit path as
activities_unavailable (PARTIALLY VERIFIED) instead of an empty fill list read as both_feeds_empty (CONFIRMED ABSENT).
The nightly check runs the guard against the paper account and counts production hits in the logs."""
import re
from unittest.mock import MagicMock

import pytest

from backend.brokers import alpaca

ROW = {"id": "20261204100000000::abc", "activity_type": "FILL", "transaction_time": "2026-12-04T15:00:00Z",
       "type": "fill", "price": "101.5", "qty": "3", "side": "sell", "symbol": "EQIX", "leaves_qty": "0",
       "order_id": "o-1", "cum_qty": "3", "order_status": "filled"}


def test_contract_holds_on_the_real_shape_and_names_a_missing_key():
    assert alpaca.activities_contract_missing([ROW], "FILL") == []
    renamed = {**{k: v for k, v in ROW.items() if k != "symbol"}, "ticker": "EQIX"}
    assert alpaca.activities_contract_missing([ROW, renamed], "FILL") == ["symbol"]
    assert alpaca.activities_contract_missing([{"x": 1}], "DIV") == ["id"]       # other types: the page key only


def test_get_activities_raises_on_a_renamed_key_instead_of_mapping_none(monkeypatch):
    # Parent behaviour: the row mapped to ticker None and the caller saw no sell fill.
    renamed = {**{k: v for k, v in ROW.items() if k != "symbol"}, "ticker": "EQIX"}
    client = MagicMock()
    client.get.side_effect = [[renamed], []]
    monkeypatch.setattr(alpaca, "_client", lambda: client)
    with pytest.raises(alpaca.ActivitiesContractError, match=r"activities contract: .*\['symbol'\]"):
        alpaca.get_activities("FILL")


def test_get_activities_maps_the_real_shape(monkeypatch):
    client = MagicMock()
    client.get.side_effect = [[ROW], []]
    monkeypatch.setattr(alpaca, "_client", lambda: client)
    out = alpaca.get_activities("FILL")
    assert out[0]["ticker"] == "EQIX" and out[0]["price"] == 101.5 and out[0]["leaves_qty"] == 0.0


def test_the_exit_path_reads_a_contract_break_as_unavailable_not_absent():
    from backend.live_trades_tracker import find_exit_fill
    broker = MagicMock()
    broker.get_orders.return_value = []
    broker.get_activities.side_effect = alpaca.ActivitiesContractError("activities contract: rows lack ['symbol']")
    out = find_exit_fill("EQIX", broker, "2026-12-01T15:00:00+00:00")
    assert out["evidence"] == "activities_unavailable"


def test_alpaca_py_is_pinned_exactly():
    req = (alpaca.__file__.rsplit("/backend/", 1)[0] + "/requirements.txt")
    line = next(ln for ln in open(req) if ln.startswith("alpaca-py"))
    assert re.match(r"alpaca-py==\d+\.\d+\.\d+\b", line), line


def _run72(monkeypatch, tmp_path, fetch, log_text=None):
    from audit import _audit_core as core
    from audit import checks_gate as cg
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(cg, "flag", core.flag)
    monkeypatch.setattr(cg, "skipped", core.skipped)
    logs = tmp_path / "logs"
    logs.mkdir()
    if log_text:
        (logs / "apex_2026-12-08.log").write_text(log_text)
    cg.check72(fetch=fetch, log_dir=logs)
    return [(f[2], f[4]) for f in core.findings if f[0] == 72]


def test_check72_clean_read_is_info(monkeypatch, tmp_path):
    out = _run72(monkeypatch, tmp_path, lambda: [{"ticker": "EQIX"}])
    assert [s for s, _ in out] == ["INFO"] and "1 FILL row(s)" in out[0][1] and "hits in the last 3 log days: 0" in out[0][1]


def test_check72_guard_raising_is_critical(monkeypatch, tmp_path):
    def broken():
        raise alpaca.ActivitiesContractError("activities contract: /account/activities/FILL rows lack ['symbol']")
    out = _run72(monkeypatch, tmp_path, broken)
    assert out[0][0] == "CRITICAL" and "['symbol']" in out[0][1]


def test_check72_no_rows_is_not_clean(monkeypatch, tmp_path):
    out = _run72(monkeypatch, tmp_path, lambda: [])
    assert out[0][0] == "WARNING" and "nothing to judge" in out[0][1]


def test_check72_counts_production_hits(monkeypatch, tmp_path):
    line = ("2026-12-08 15:53:24.445 | WARNING  | backend.live_trades_tracker:_find_exit_from_orders:1315 - "
            "_find_exit_from_orders [EQIX]: activities corroboration unavailable — activities contract: "
            "/account/activities/FILL rows lack ['symbol']\n")
    other = ("2026-12-08 15:53:24.445 | WARNING  | x - _find_exit_from_orders [EQIX]: activities corroboration "
             "unavailable — ReadTimeout\n")                                        # a network failure, not the guard
    out = _run72(monkeypatch, tmp_path, lambda: [{"ticker": "EQIX"}], log_text=line + other)
    assert [s for s, _ in out] == ["CRITICAL", "INFO"] and out[0][1].startswith("1 exit corroboration(s)")


def test_run_registers_check72():
    import inspect
    from audit import checks_gate as cg
    assert "check72()" in inspect.getsource(cg.run)
