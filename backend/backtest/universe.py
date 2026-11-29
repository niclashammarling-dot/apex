"""
backtest/universe.py — a point-in-time universe for the engines (M5 (A), built 2026-11-29; vault INDEX "APEX M5
survivorship-free universe: scope", R156; scope raw/notes/2026-11/2026-11-23-apex-m5-point-in-time-universe-scope.md,
code probe raw/notes/2026-11/2026-11-29-apex-m5-a-code-probe-two-masks-and-the-universe-in-every-key.md).

Shape (A), members-only today-list: each of today's names is eligible only on the days it was an S&P 500 member
(GitHub fja05680/sp500, MIT, read by scripts/m5_universe_a.py into data/m5_universe_a.json). It removes look-ahead
selection (names that rose into the index later), not survivorship (the names that left are still absent), so a run
on it is read as a bound on how much of a verdict came from names before their entry, never as an unbiased universe.

R156 (Niclas 2026-11-29, "Gör precis som du rekommenderar"):
  (a) both masks: the daily candidate pool (engine_fast._get_candidates_from_cache) and the regime layer's sector
      composites (engine_fast.build_regime_timeline), so neither reads a name before its entry;
  (b) the never-members (deliberate list choices: foreign or mid-cap) stay eligible and are named in describe();
  (c) the list is measured at 2015-01-02, the battery's OOS start, so no pre-registered window changes.

A run names its universe in its result. The battery's unit key hashes the spec (`pit-A@<digest>`), set only on the
units that use it, so every stored unit keeps its key; a spec whose digest is not the file's is refused, so a
re-produced file can never be read under an old key.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SOURCES = {"pit-A": REPO / "data" / "m5_universe_a.json"}
TODAY_LIST = "today's list (survivorship and look-ahead: an upper bound)"


def digest_of(payload: dict) -> str:
    """The digest over what decides eligibility: as_of, the never-members and the spans."""
    core = {k: payload[k] for k in ("as_of", "never_members", "spans")}
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Universe:
    name: str
    as_of: str
    spans: dict          # ticker -> ((from, until-or-None), ...): eligible on from <= day < until
    never_members: tuple
    digest: str

    @property
    def spec(self) -> str:
        return f"{self.name}@{self.digest}"

    def eligible(self, ticker: str, day) -> bool:
        """A ticker without spans is eligible every day (a member since as_of, or a kept never-member)."""
        s = self.spans.get(ticker)
        if s is None:
            return True
        d = day.isoformat() if isinstance(day, date) else str(day)[:10]
        return any(a <= d and (b is None or d < b) for a, b in s)

    def describe(self) -> str:
        return (f"{self.spec}: today's names eligible only while S&P 500 members (list as of {self.as_of}; "
                f"{len(self.spans)} restricted, never-members kept: {', '.join(self.never_members) or 'none'}); "
                f"look-ahead removed, survivorship remains")


def load(spec: str | None, path: Path | None = None) -> Universe | None:
    """None or "today" is today's list (no mask). Otherwise "<name>@<digest>": the file's digest must match."""
    if spec in (None, "", "today"):
        return None
    name, _, want = spec.partition("@")
    if name not in SOURCES:
        raise ValueError(f"unknown universe {name!r} (known: {', '.join(SOURCES)})")
    p = path or SOURCES[name]
    payload = json.loads(p.read_text(encoding="utf-8"))
    got = digest_of(payload)
    if payload.get("digest") != got:
        raise ValueError(f"{p.name}: stored digest {payload.get('digest')} is not its content's {got}")
    if want and want != got:
        raise ValueError(f"universe {spec} asked, {p.name} holds {name}@{got}: re-key the units, never read across")
    spans = {t: tuple((a, b) for a, b in v) for t, v in payload["spans"].items()}
    return Universe(name, payload["as_of"], spans, tuple(payload["never_members"]), got)


def describe(u: Universe | None) -> str:
    return u.describe() if u is not None else TODAY_LIST
