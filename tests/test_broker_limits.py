"""Every request to Alpaca has a limit (2026-12-23; backend/brokers/limits.py): the library gives none, and a hung connection would hold
the job that asked."""
import inspect
import re
from pathlib import Path

import pytest
from alpaca.common import rest

from backend.brokers import alpaca as broker
from backend.brokers import alpaca_real, limits
from backend.data import daily_bars, options_alpaca

ROOT = Path(__file__).resolve().parents[1]
BARS_CLIENT = daily_bars._client                                                   # conftest takes it away from every test


class _Session:
    asked: list = []

    def request(self, method, url, **k):
        _Session.asked.append(k)
        raise TimeoutError("read timed out")


class _Client(rest.RESTClient):
    """alpaca-py's own way of sending, over a session that never answers."""
    def __init__(self, *a, **k):
        self._session, self._retry, self._retry_wait, self._retry_codes = _Session(), 0, 0, []
        self._base_url, self._api_version, self._sandbox = "https://nowhere.invalid", "v2", True
        self._get_default_headers = dict


@pytest.fixture(autouse=True)
def _made(monkeypatch):
    _Session.asked = []
    for mod in (broker, alpaca_real, daily_bars):
        for name in ("TradingClient", "StockHistoricalDataClient"):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, _Client)
    monkeypatch.setattr("alpaca.trading.client.TradingClient", _Client)
    monkeypatch.setattr("alpaca.data.historical.option.OptionHistoricalDataClient", _Client)
    monkeypatch.setattr("backend.config.ALPACA_REAL_API_KEY", "k")
    monkeypatch.setattr("backend.config.ALPACA_REAL_SECRET_KEY", "s")
    monkeypatch.setattr(options_alpaca, "_trading", None)
    monkeypatch.setattr(options_alpaca, "_data", None)


@pytest.mark.parametrize("make", [broker._client, alpaca_real._client, BARS_CLIENT, lambda: options_alpaca._clients()[0], lambda: options_alpaca._clients()[1]],
                         ids=["orders", "the real account", "bars", "contracts", "chains"])
def test_a_request_that_never_answers_ends(make):
    with pytest.raises(TimeoutError):
        make()._request("GET", "/x", {})
    assert _Session.asked[0]["timeout"] == tuple(limits.TIMEOUT) and all(0 < s <= 30 for s in limits.TIMEOUT)


def test_every_client_the_running_system_makes_is_limited():
    """A new site that makes a client by itself is found here, not by a hang."""
    made = re.compile(r"(?<!class )\b(?:TradingClient|StockHistoricalDataClient|OptionHistoricalDataClient)\(")
    found = [(f.relative_to(ROOT), ln.strip()) for f in (ROOT / "backend").rglob("*.py") if "backtest" not in f.parts
             for ln in f.read_text(encoding="utf-8").split("\n") if made.search(ln) and not ln.strip().startswith("#")]
    assert len(found) >= 6 and [x for x in found if "limited(" not in x[1]] == []


def test_the_library_still_sends_through_the_session_and_gives_no_limit_of_its_own():
    """What limited() rests on: when alpaca-py is changed and this fails, read how it sends now."""
    source = Path(inspect.getfile(rest)).read_text(encoding="utf-8")                # the file: conftest has replaced the class's __init__
    assert "self._session: Session = Session()" in source and "self._session.request(method, url, **opts)" in source and "timeout" not in source


def test_a_client_without_a_session_is_said(monkeypatch):
    said = []
    monkeypatch.setattr(limits.logger, "error", said.append)
    c = object()
    assert limits.limited(c) is c and "no session to limit" in said[0]
