"""
REAL tab phase 1 (INDEX "APEX REAL tab beside LIVE · PAPER"; vault design note 2026-11-10): the real account is read
through its own client, always paper=False, GET endpoints only; without keys it is OFFLINE, never another book's data.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from backend.brokers import alpaca, alpaca_real
from backend.routers import real_router


def _keys(monkeypatch, key="", secret=""):
    import backend.config as cfg
    monkeypatch.setattr(cfg, "ALPACA_REAL_API_KEY", key)
    monkeypatch.setattr(cfg, "ALPACA_REAL_SECRET_KEY", secret)


def test_the_real_client_is_never_paper_and_never_built_without_both_keys(monkeypatch):
    built = []
    monkeypatch.setattr(alpaca_real, "TradingClient", lambda k, s, paper: built.append((k, s, paper)) or MagicMock())
    _keys(monkeypatch, "rk", "")
    with pytest.raises(alpaca_real.RealOffline):
        alpaca_real._client()
    _keys(monkeypatch, "rk", "rs")
    alpaca_real._client()
    assert built == [("rk", "rs", False)]


def test_the_paper_client_never_uses_the_real_keys_and_is_paper_on_the_paper_url(monkeypatch):
    import backend.config as cfg
    built = []
    monkeypatch.setattr(alpaca, "TradingClient", lambda k, s, paper: built.append((k, s, paper)) or MagicMock())
    monkeypatch.setattr(cfg, "ALPACA_API_KEY", "pk")
    monkeypatch.setattr(cfg, "ALPACA_SECRET_KEY", "ps")
    monkeypatch.setattr(cfg, "ALPACA_BASE_URL", "https://paper-api.alpaca.markets")
    _keys(monkeypatch, "rk", "rs")
    alpaca._client()
    assert built == [("pk", "ps", True)]


def test_reads_go_through_the_real_client(monkeypatch):
    _keys(monkeypatch, "rk", "rs")
    client = MagicMock()
    client.get_account.return_value = SimpleNamespace(equity="1000", cash="500", buying_power="500", last_equity="990",
                                                      pattern_day_trader=False, trading_blocked=False,
                                                      account_blocked=False, status="ACTIVE")
    client.get_all_positions.return_value = []
    client.get_orders.return_value = []
    client.get_portfolio_history.return_value = SimpleNamespace(base_value=1000.0, timestamp=[], equity=[])
    monkeypatch.setattr(alpaca_real, "_client", lambda: client)
    paper = MagicMock(side_effect=AssertionError("the paper client was used for a REAL read"))
    monkeypatch.setattr(alpaca, "_client", paper)
    assert alpaca_real.get_account()["equity"] == 1000.0
    assert alpaca_real.get_positions() == [] and alpaca_real.get_orders() == []
    assert alpaca_real.get_equity() == [{"ts": "Start", "balance": 1000.0}]
    assert not paper.called


def test_without_keys_every_endpoint_is_offline_and_status_says_so(monkeypatch):
    _keys(monkeypatch)
    assert real_router.real_status() == {"configured": False, "connected": False, "paper": False,
                                         "message": "no real-account keys"}
    for ep in (real_router.real_account, real_router.real_positions, real_router.real_orders, real_router.real_equity):
        with pytest.raises(HTTPException) as e:
            ep()
        assert e.value.status_code == 503 and "REAL offline" in e.value.detail


def test_status_with_keys_reads_the_account_and_a_broker_error_is_502(monkeypatch):
    _keys(monkeypatch, "rk", "rs")
    monkeypatch.setattr(alpaca_real, "get_account", lambda: {"status": "ACTIVE", "trading_blocked": False,
                                                              "account_blocked": False})
    assert real_router.real_status()["connected"] is True
    monkeypatch.setattr(alpaca_real, "get_positions", MagicMock(side_effect=RuntimeError("401")))
    with pytest.raises(HTTPException) as e:
        real_router.real_positions()
    assert e.value.status_code == 502
    monkeypatch.setattr(alpaca_real, "get_account", MagicMock(side_effect=RuntimeError("401")))
    assert real_router.real_status() == {"configured": True, "connected": False, "paper": False, "message": "401"}


def test_the_real_router_is_get_only_and_registered():
    methods = {m for r in real_router.router.routes for m in r.methods}
    assert methods == {"GET"}
    paths = {r.path for r in real_router.router.routes}
    assert paths == {"/api/real/status", "/api/real/account", "/api/real/positions", "/api/real/orders",
                     "/api/real/equity"}
    import ast
    from pathlib import Path
    tree = ast.parse((Path(__file__).resolve().parent.parent / "backend" / "main.py").read_text())
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "include_router"]
    assert any(getattr(c.args[0], "id", "") == "real_router" for c in calls)


def test_nothing_on_the_trading_path_imports_the_real_client():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "backend"
    import re
    imp = re.compile(r"^\s*(from\s+backend\.brokers\s+import\s+[^\n]*\balpaca_real\b|import\s+backend\.brokers\.alpaca_real"
                     r"|from\s+backend\.brokers\.alpaca_real\s+import)", re.M)
    users = sorted(str(p.relative_to(root)) for p in root.rglob("*.py") if imp.search(p.read_text()))
    assert users == ["routers/real_router.py"]


def test_ci_runs_the_frontend_sentinel_test():
    """The rendering test has a running reader: CI's frontend job (npm test = vitest run)."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    wf = (root / ".github" / "workflows" / "tests.yml").read_text()
    assert "frontend:" in wf and "npm test" in wf and "working-directory: frontend" in wf
    assert json.loads((root / "frontend" / "package.json").read_text())["scripts"]["test"] == "vitest run"
    assert (root / "frontend" / "src" / "__tests__" / "books.test.jsx").is_file()
