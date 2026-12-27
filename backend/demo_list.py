"""Demo's list, data/config_book_differences.json: every key demo and live differ on, with why, and what waits to go in.

Two roads lead a change into demo's file, and both bring the list and the parameter registry along: scripts/demo_apply.py, a change with its
test (R210 c, R218), and a save in the dashboard's settings, a change by hand with its reason (`by_hand`; Niclas 2026-12-22 on demo as his
manual test bench until then; vault raw/notes/2026-12/2026-12-22-apex-demo-runs-on-the-tests-results-scope.md, item 3). Nothing he wants to
try is stopped: it is written down as his word, so that what demo is can be read in one place.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "data" / "config_book_differences.json"
PARAMS = ROOT / "audit" / "PARAMETERS.json"
TESTED = ("sure", "probable")
HIS_WORD = {"test": "none, a change by hand in the settings", "answer": "his word", "odds": "none, not tested", "risk": "not said", "counts": "", "out": "his word"}
A_REASON = 10                                       # characters: fewer say nothing to whoever reads the list


class NoReason(ValueError):
    """A change by hand came without saying why."""


def brought_along(listed: dict, rows: list[dict], live: dict) -> dict:
    """The list after the rows have gone in: a key live holds too leaves the differences, the others say when and why, and the rows
    leave `next`."""
    out = {**listed, "differences": dict(listed["differences"]), "next": [r for r in listed["next"] if r not in rows]}
    for r in rows:
        k = r["key"]
        if live.get(k) == r["demo"]:
            out["differences"].pop(k, None)
            continue
        out["differences"][k] = {"live": live.get(k, "<absent>"), "demo": r["demo"], "since": f"demo {r['in']}",
                                 **{f: r[f] for f in ("why", "test", "commit", "answer", "odds", "risk", "counts", "out") if r.get(f)}}
    return out


def sourced(registry: dict, rows: list[dict]) -> dict:
    """The parameter registry with what the row says of each number that goes in. A value read by a test is measured, one on his word
    alone is chosen and stands open on the map until it is read; what a number is given from outside (a starting balance) stays so."""
    params = dict(registry["parameters"])
    for r in rows:
        if isinstance(r["demo"], bool) or not isinstance(r["demo"], (int, float)):
            continue
        name = f"data/demo_config.json:{r['key']}"
        entry = {"value": r["demo"], "kind": "measured", "tier": "money",
                 "source": f"{r['why']}. Odds: {r['odds']}. Risk: {r['risk']}. Out by: {r['out']}. Vault {r['test']}."}
        if params.get(name, {}).get("kind") == "structural":
            entry["kind"] = "structural"
        elif r["answer"] in TESTED:
            entry |= {"engine": "the test the source names", "commit": r["commit"], "date": r["in"], "sample": r["odds"]}
        else:
            entry |= {"kind": "chosen", "date": r["in"], "review": 'INDEX "APEX money parameter reviews (R132)"'}
        params[name] = entry
    return {**registry, "parameters": params}


def _put(path: Path, text: str) -> None:
    """Whole or not at all: the cockpit reads the list while it is written."""
    part = path.with_suffix(".part")
    part.write_text(text, encoding="utf-8")
    os.replace(part, path)


def write(rows: list[dict], live: dict, listed: Path, params: Path) -> None:
    """The rows into the list and the registry."""
    _put(listed, json.dumps(brought_along(json.loads(listed.read_text(encoding="utf-8")), rows, live), indent=2, ensure_ascii=False) + "\n")
    text = params.read_text(encoding="utf-8")
    _put(params, json.dumps(sourced(json.loads(text), rows), indent=2, ensure_ascii=False) + ("\n" if text.endswith("\n") else ""))


def by_hand(updates: dict, reason: str, today: date | None = None) -> dict:
    """Demo's file with `updates`, as set_demo_config leaves it. A save that changes nothing asks for nothing; one that changes a key
    without a reason raises NoReason, and nothing is written."""
    from backend import demo_config
    from backend.live_config import get_live_config
    before, reason, updates = demo_config.get_demo_config(), " ".join(reason.split()), demo_config._upgraded(updates)
    changed = [k for k, v in updates.items() if k in demo_config._KEYS and before.get(k) != v]
    if not changed:
        return before
    if len(reason) < A_REASON:
        raise NoReason(f"say why ({', '.join(sorted(changed))}): demo runs on its tests' results since 2026-12-28, and a change by hand goes into its list with its reason")
    after = demo_config.set_demo_config(updates, source="settings")
    day = (today or datetime.now(ZoneInfo("Europe/Stockholm")).date()).isoformat()
    write([{**HIS_WORD, "in": day, "key": k, "demo": after[k], "why": f"By hand {day}: {reason}"} for k in changed], get_live_config(), LIST, PARAMS)
    return after
