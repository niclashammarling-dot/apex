"""CHECK 117 (audit/publish_state.py `stamp_clock`): the computer's clock against one that is not the computer's (Niclas 2026-12-25)."""
import json
import socket
import struct
import time
import types

import pytest

import audit.publish_state as ps


@pytest.fixture
def stamped(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "STATE_FILE", tmp_path / "latest.json")

    def run(ahead, who="the broker's"):
        ps.STATE_FILE.write_text(json.dumps({"findings": [[65, "x", "WARNING", "w", "t"]], "evaluated": [65]}))
        monkeypatch.setattr(ps, "clock_ahead", lambda: (ahead, who))
        ps.stamp_clock()
        return json.loads(ps.STATE_FILE.read_text())
    return run


def test_a_clock_that_is_off_is_told_by_how_much_and_one_nobody_answers_for_is_not_well(stamped):
    well = stamped(-2.35)                                                                     # the most it has stood off by itself
    assert well["evaluated"] == [65, 117] and [f[0] for f in well["findings"]] == [65] and well["clock"]["ahead"] == -2.35
    for ahead, level, words in ((-700.0, "CRITICAL", "700 seconds behind the broker's"), (8.0, "WARNING", "8 seconds ahead of the broker's")):
        n, name, got, where, text = stamped(ahead)["findings"][-1]
        assert (n, name, got, where) == (117, ps.CLOCK_NAME, level, "audit/publish_state.py:clock_ahead") and words in text
    dark = stamped(None, "the broker's: ConnectionError")
    assert dark["findings"][-1][2] == "WARNING" and "nobody knows" in dark["findings"][-1][4] and dark["clock"]["ahead"] is None


def test_the_brokers_clock_is_asked_first_and_a_time_server_when_it_does_not_answer():
    def dead():
        raise ConnectionError("no line")
    ahead, who = ps.clock_ahead((("a", dead), ("b", lambda: time.time() - 90)))
    assert who == "b" and ahead == pytest.approx(90, abs=1)
    assert ps.clock_ahead((("a", dead),)) == (None, "a: ConnectionError no line")


def test_both_outside_clocks_are_read_in_seconds_since_1970(monkeypatch):
    from datetime import UTC, datetime

    from backend.brokers import alpaca
    at = datetime(2026, 12, 28, 15, 0, 1, 500000, tzinfo=UTC)
    monkeypatch.setattr(alpaca, "_client", lambda: types.SimpleNamespace(get_clock=lambda: types.SimpleNamespace(timestamp=at)))
    assert ps._brokers_time() == at.timestamp()
    asked = []

    class Line:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def settimeout(self, s):
            pass

        def sendto(self, what, where):
            asked.append((what, where))

        def recvfrom(self, n):
            return b"\0" * 40 + struct.pack("!II", int(at.timestamp()) + 2208988800, 2 ** 31), ("t", 123)
    monkeypatch.setattr(socket, "socket", Line)
    assert ps._servers_time() == at.timestamp() and asked == [(b"\x1b" + 47 * b"\0", (ps.TIME_SERVER, 123))]
