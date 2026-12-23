"""The quarter no test has seen: prices from FIRST on are read by no test before OPENS (R231 a, Niclas 2026-12-23; vault
2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md, The hypothesis for the promotion).

About a hundred looks at the same years were taken on 2026-12-23 alone, and each makes the next find a little likelier to be chance. What
none of them has seen is what comes next, so demo's form is judged on it once, on OPENS, and until then a test that asks for those days is
refused where it asks: the engine's download, and the modules that fetch by themselves. tests/test_unread_quarter.py finds a new one that
does not ask here. The running system, its checks and the repair of a missing snapshot read what they need: they choose nothing.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

FIRST, OPENS = date(2026, 12, 28), date(2027, 3, 29)


class UnreadQuarter(ValueError):
    """A test asked for prices no test may read yet."""


def _today() -> date:
    return datetime.now(UTC).date()


def last_day(today: date | None = None) -> date | None:
    """The newest day a test may read; None once the quarter is open."""
    return FIRST - timedelta(days=1) if (today or _today()) < OPENS else None


def refuse(end: date | str, what: str, today: date | None = None) -> None:
    """Raise UnreadQuarter when `what` reaches past the last day a test may read."""
    last, day = last_day(today), date.fromisoformat(str(end)[:10])
    if last and day > last:
        raise UnreadQuarter(f"{what} reaches {day}: prices from {FIRST} on are read by no test before {OPENS} (R231 a, backend/backtest/unread.py)")


def until(today: date | None = None) -> str:
    """The last day a question without an end of its own may be asked to: today, or the last day a test may read."""
    now = today or _today()
    return min(now, last_day(today) or now).isoformat()
