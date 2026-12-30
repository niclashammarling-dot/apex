"""G5's light: does the lowest layer give the one above it a green one? (R256 d, Niclas 2026-12-30: "d testar vi med review 16 mars"; the day
before that: "jag har försökt utforma pyramiden så att varje lager ger grönt ljus åt lagret ovanför", and small faults will always be there.)

Green when both hold:
  the layer   no finding of the lowest layer has stood longer than it may: a CRITICAL one day, a WARNING three (_audit_core.MAY_STAND). The day is
              New York's and read by its newest run; a check that did not evaluate counts here whatever layer it stands in. The vault's
              Vault/scripts/layer_gate.py counts the same for the morning's order, reads this light then, and says when the two differ
  the stops   no live position has stood without its stop loss in the last SESSIONS sessions. A day is known by the exit cycle's own latch
              (without_stop:, since 2026-12-30) or by CHECK 92's CRITICAL in any run. A session no run of that day could read is not one of
              the sixty: it neither lights the light nor puts it out

Written at each publish (audit/state/light.json) and read by the pyramid (audit/question_map.py): G5's state is the light's."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from audit._audit_core import MAY_STAND, REPO

LIGHT = REPO / "audit" / "state" / "light.json"
NY = ZoneInfo("America/New_York")
LOWEST, STOPS = "Q-OPS", 92
SESSIONS = 60
# Twice a live position stood without its stop for about five minutes before anything told of it (vault raw/notes/2026-12/
# 2026-12-25-apex-the-lowest-layer-gone-through-completely.md; the cause mended 12-17, the alarm built 12-30).
BEFORE_THE_LATCH = {"2026-12-11": "VTR", "2026-12-15": "TMO"}
UNREAD = "did not evaluate"


def _at(run: dict) -> datetime:
    return datetime.fromisoformat(run["generated_at"]).astimezone(NY)


def by_day(runs: list[dict]) -> list[dict]:
    """The newest run of each New York day, newest day first."""
    newest: dict[date, dict] = {}
    for r in sorted(runs, key=_at):
        newest[_at(r).date()] = r
    return [newest[d] for d in sorted(newest, reverse=True)]


def standing(runs: list[dict], layer_of: dict[int, str]) -> list[dict]:
    """Each finding of the lowest layer in the newest run, with the days in a row it has stood at that level."""
    days, out = by_day(runs), []
    held = [{(f[0], f[1], f[2]) for f in r.get("findings", [])} for r in days]
    for f in (days[0].get("findings", []) if days else []):
        key = (f[0], f[1], f[2])
        lowest = layer_of.get(int(f[0]), LOWEST) == LOWEST or UNREAD in str(f[4])
        if f[2] in MAY_STAND and lowest and key not in {(o["check"], o["title"], o["level"]) for o in out}:
            stood = next((i for i, h in enumerate(held) if key not in h), len(held))
            out.append({"check": f[0], "title": f[1], "level": f[2], "days": stood, "may": MAY_STAND[f[2]]})
    return out


def without_stop(runs: list[dict], latches: list[str]) -> dict[str, str]:
    """{day: what} of each day a live position is known to have stood without its stop loss."""
    out = dict(BEFORE_THE_LATCH)
    for r in runs:
        for f in r.get("findings", []):
            if int(f[0]) == STOPS and f[2] == "CRITICAL" and UNREAD not in str(f[4]):
                out.setdefault(_at(r).date().isoformat(), str(f[3]))
    for key in latches:                                  # without_stop:<ticker>:<day>
        _, ticker, day = key.split(":")
        out[day] = ticker
    return out


def read_days(runs: list[dict]) -> set[date]:
    """The days on which a run could read the stops at the broker."""
    return {_at(r).date() for r in runs if STOPS in {int(n) for n in r.get("evaluated", [])}
            and not any(int(f[0]) == STOPS and UNREAD in str(f[4]) for f in r.get("findings", []))}


def light(runs: list[dict], latches: list[str], layer_of: dict[int, str], now: datetime | None = None) -> dict:
    from backend.market_calendar import _nyse_year
    at = (now or datetime.now(timezone.utc)).astimezone(NY)
    stand = standing(runs, layer_of)
    late = [s for s in stand if s["days"] > s["may"]]
    gone = without_stop(runs, latches)
    last = max(gone)
    calendar = [d for y in range(int(last[:4]), at.year + 2) for d in _nyse_year(y) if d.isoformat() > last]
    closed = [d for d in calendar if d < at.date() or d == at.date() and at.time() >= time(16, 0)]
    read = read_days(runs)
    seen = [d for d in closed if d in read]
    left = SESSIONS - len(seen)
    ahead = [d for d in calendar if d not in closed]
    out = {"at": at.isoformat(timespec="seconds"), "run": max(runs, key=_at)["generated_at"] if runs else None, "green": not late and left <= 0,
           "layer": {"green": bool(runs) and not late, "standing": stand},
           "stops": {"green": left <= 0, "last": last, "what": gone[last], "read": min(len(seen), SESSIONS), "of": SESSIONS,
                     "unread": [d.isoformat() for d in closed if d not in read],
                     "from": ahead[left - 1].isoformat() if left > 0 else None}}
    return {**out, "said": said(out)}


def latches(db: Path) -> list[str]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [k for (k,) in conn.execute("SELECT key FROM alert_latches WHERE key LIKE 'without_stop:%'")]
    finally:
        conn.close()


def write(path: Path | None = None) -> dict:
    """From every stored run, this one with them. Raises when a source cannot be read: the caller takes the old light away, so none is shown."""
    from audit.bundle import state_runs
    from backend.ops_layers import check_layers
    out = light([r for _, r in state_runs()], latches(REPO / "data" / "apex.db"), check_layers((REPO / "audit" / "QUESTIONS.md").read_text(encoding="utf-8")))
    path = path or LIGHT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def read(path: Path | None = None) -> dict | None:
    """The light as the newest publish wrote it, None when there is none to read."""
    try:
        return json.loads((path or LIGHT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def said(l: dict | None) -> str:
    """The light in one line, for the Friday bundle and the publish's own log."""
    if not l:
        return "not read"
    s, late = l["stops"], [x for x in l["layer"]["standing"] if x["days"] > x["may"]]
    layer = "; ".join(f"CHECK {x['check']} {x['level']} on its day {x['days']} of {x['may']}" for x in late) or "no finding past its time"
    stops = f"every live position with its stop loss in {s['read']} of {s['of']} sessions read, last without {s['last']} ({s['what']})"
    return f"{'green' if l['green'] else 'not green'}: {layer}; {stops}" + (f", so from {s['from']} at the earliest" if s["from"] else "")
