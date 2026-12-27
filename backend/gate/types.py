"""
gate/types.py — Shared types for the apex gate lock chain.

All lock modules return a LockResult. The chain.py runner reads
passed, score, reason and data uniformly across all five locks.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


# Persisted reason prefix for an L6 REVIEW fail-closed result (API unavailable, not
# a Claude HOLD). l6_review._fail_closed writes `<prefix>: <cause>`; CHECK 81
# matches on this prefix. Lives here so the audit can import it without
# importing the anthropic client.
L5_UNAVAILABLE_PREFIX = "anthropic_unavailable"


@dataclass
class LockResult:
    """
    Standardised return type for every lock in the gate chain.

    Attributes:
        passed  — True if the ticker cleared this lock.
        score   — Numeric confidence / strength (0.0–1.0).
                  Meaning is lock-specific:
                    L1 ELIGIBILITY — 1.0 (pass) / 0.0 (fail), binary
                    L3 SCORE       — signal_score from aggregator
                    L4 SENTIMENT   — Grok sentiment score (-1 to 1, normalised)
                    L5 POSITIONING — fraction of sub-checks passed (0–1)
                    L6 REVIEW      — Claude confidence (0–1, extracted from response)
        reason  — Human-readable explanation, used in gate_history and
                  L6 REVIEW context building.
        data    — Lock-specific payload. Downstream locks and the
                  Claude context builder read from this dict.
                  Keys are lock-specific (see each lock module).
        lock_id — the chain lock (0–6, backend/gate/lock_codes.LOCKS), set by each module.
    """
    passed:  bool
    score:   float
    reason:  str
    data:    dict[str, Any] = field(default_factory=dict)
    lock_id: int = 0

    # ── Convenience ──────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        """Serialise to plain dict for DB writes and logging."""
        return {
            "lock_id": self.lock_id,
            "passed":  self.passed,
            "score":   round(self.score, 4),
            "reason":  self.reason,
            "data":    self.data,
        }

    @classmethod
    def fail(cls, lock_id: int, reason: str, data: dict | None = None) -> "LockResult":
        """Convenience constructor for a failed lock."""
        return cls(passed=False, score=0.0, reason=reason,
                   data=data or {}, lock_id=lock_id)

    @classmethod
    def pass_(cls, lock_id: int, score: float, reason: str,
              data: dict | None = None) -> "LockResult":
        """Convenience constructor for a passed lock."""
        return cls(passed=True, score=score, reason=reason,
                   data=data or {}, lock_id=lock_id)


def as_text(value) -> str | None:
    """A judge's sentence as the text it was asked for. A list or a number in its place is written out: SQLite takes neither, and until
    2026-12-27 one such answer ended the cycle at the row's insert, after its purchases, and the next cycle met the same answer again."""
    return value if value is None or isinstance(value, str) else json.dumps(value, ensure_ascii=False)
