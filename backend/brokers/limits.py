"""A limit on every request alpaca-py sends (2026-12-23).

The library (0.43.2, common/rest.py `_one_request`) calls its session without a timeout, so a connection that hangs holds the caller for
good: the exits' job, a gate cycle, or since today the poll both books' scores come from. Nothing has been seen to hang; Yahoo's client has
(2026-06-23), and a job that never returns is told of only by the cycle watch, 45 minutes later. Past the limit the request raises, which
every caller already treats as "the broker did not answer"; an entry whose submit raised is read back by its client order id before
anything is booked (gate_runner_live).
"""
from __future__ import annotations

from functools import partial

from loguru import logger

TIMEOUT = [5, 20]                           # seconds to connect, and to wait for the next byte


def limited(client):
    """`client`, its own session given TIMEOUT. A client without a session is left as it is, and said: the library has changed."""
    session = getattr(client, "_session", None)
    if session is None:
        logger.error(f"alpaca-py's {type(client).__name__} has no session to limit: its requests may wait for ever (backend/brokers/limits.py)")
        return client
    session.request = partial(session.request, timeout=tuple(TIMEOUT))
    return client
