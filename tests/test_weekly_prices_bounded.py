"""weekly_report._fetch_prices is bounded and the report names positions valued at cost (2026-12-17, Inkommet 2 of
12-16: yf.download's timeout is per request; a curl_cffi hang past it held the Friday 16:05 job and lost the report)."""
import sys
import threading
import types

from backend import weekly_report as wr


def test_a_hung_download_returns_within_the_bound(monkeypatch):
    # Fails on the parent: the call blocks until the event is set.
    release = threading.Event()
    fake = types.SimpleNamespace(download=lambda *a, **k: release.wait(30))
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    monkeypatch.setattr(wr, "_FETCH_BOUND_S", 0.2, raising=False)
    done = []
    t = threading.Thread(target=lambda: done.append(wr._fetch_prices(["AAA", "BBB"])), daemon=True)
    t.start()
    t.join(5)
    release.set()
    assert done == [{}]


def test_positions_at_cost_are_named_in_the_report_line():
    assert wr._at_cost({"open_at_cost": 2, "open_positions": 5}) == " (2 of 5 at cost, no price read)"
    assert wr._at_cost({"open_at_cost": 0, "open_positions": 5}) == ""
