#!/usr/bin/env python3
"""Demo's file from the list of what a test, or Niclas's word, has put in it (R210 c, R218; Niclas 2026-12-22: "När nu resultaten
nyligen börjar komma in så kan vi automatisera demo och basera strategin på riktig forskning"; built 2026-12-23).

One list says what demo is and what it is about to be: data/config_book_differences.json.
  differences   every key demo and live differ on, with why (tests/test_config_book_differences.py holds it to the files)
  next          the changes that wait for their day: key, value, day, the test, its answer, the odds and the risk, what should be
                countable afterwards, and what takes the change out again

A row in `next` is refused, and then nothing is written, when
  - a field is missing: no odds, no risk, nothing to count, no way out;
  - its answer is not sure, probable or his word;
  - its test's note is not in the vault, or (sure, probable) the commit that produced it is not on origin/master;
  - demo's file has no such key, or the value is of another kind, or demo already holds it;
  - it makes demo's list of names longer still, and under 99 of 100 of the added names' prices came the week before (R233 a, 2026-12-23).

Usage: venv/bin/python scripts/demo_apply.py [--day YYYY-MM-DD] [--write]
  (no --write)  what would change, and what is refused; nothing is written
  --write       demo's file through demo_config.set_demo_config (atomic, one config_changes row a key), the list brought along,
                what audit/PARAMETERS.json says of each number changed (its test, odds and risk; 2026-12-25), and the lines for the
                commit message printed; run while the backend is stopped, then commit the three files together
  exit 0, 1 on a refusal, 2 when nothing waits for that day
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LIST = ROOT / "data" / "config_book_differences.json"
PARAMS = ROOT / "audit" / "PARAMETERS.json"
VAULT = Path(os.environ.get("VAULT", "/mnt/c/Users/Nix/Niclas-KB"))
NEED = ("in", "key", "demo", "why", "test", "answer", "odds", "risk", "counts", "out")
ANSWERS = ("sure", "probable", "his word")
TESTED = ("sure", "probable")


def on_master(commit: str) -> bool:
    return subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", commit, "origin/master"], capture_output=True, check=False).returncode == 0


def week_came() -> dict:
    from backend.data.two_sources import came
    return came()


def refusals(row: dict, demo: dict, keys: list[str], pushed=on_master, week=week_came) -> list[str]:
    """Every reason not to write this row; none when it may go in."""
    from backend.config_types import refuse_wrong_types
    out = [f"no `{f}`" for f in NEED if row.get(f) in (None, "")]
    if out:
        return out
    if row["answer"] not in ANSWERS:
        out.append(f"the answer is {row['answer']!r}, not one of {', '.join(ANSWERS)}")
    note = row["test"].split(" § ", 1)[0]
    if not (VAULT / note).is_file():
        out.append(f"its test is not in the vault: {note}")
    if row["answer"] in TESTED and not (row.get("commit") and pushed(row["commit"])):
        out.append(f"the commit that produced its test is not on origin/master: {row.get('commit')!r}")
    if row["key"] not in keys or row["key"] not in demo:
        out.append(f"demo's file has no key {row['key']!r}")
    elif demo[row["key"]] == row["demo"]:
        out.append(f"demo already holds {row['demo']!r}")
    else:
        try:
            refuse_wrong_types(demo, {row["key"]: row["demo"]}, keys)
        except (TypeError, ValueError) as e:
            out.append(str(e))
    if row["key"] == "names_added_count" and not out and row["demo"] > demo[row["key"]] > 0:
        w = week()
        if not w["may grow"]:
            out.append(f"the list waits (R233 a): {w['scored']} of {w['asked']} prices of the added names came over {w['sessions']} session(s), 99 of 100 are asked for over a week")
    return out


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
            entry |= {"kind": "chosen", "review": 'INDEX "APEX money parameter reviews (R132)"'}
        params[name] = entry
    return {**registry, "parameters": params}


def message(rows: list[dict], demo: dict) -> list[str]:
    """The lines a config commit must hold (CHECK 13 reads every changed key by its name)."""
    return ["config: demo's file from the list, per key", *(f"  {r['key']} {json.dumps(demo[r['key']])} -> {json.dumps(r['demo'])}: {r['why']} (odds {r['odds']}; {r['test']})" for r in rows)]


def main(argv: list[str] | None = None) -> int:
    from backend import demo_config
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--day", help="only the rows for this day; without it every row that waits is shown")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    if a.write and not a.day:
        ap.error("--write needs its --day")
    listed = json.loads(LIST.read_text(encoding="utf-8"))
    rows = [r for r in listed.get("next", []) if a.day is None or r.get("in") == a.day]
    if not rows:
        print(f"DEMO-APPLY: nothing waits{f' for {a.day}' if a.day else ''}")
        return 2
    demo = demo_config.get_demo_config()
    live = json.loads((ROOT / "data" / "live_config.json").read_text(encoding="utf-8"))
    bad = 0
    for r in rows:
        why = refusals(r, demo, demo_config._KEYS)
        bad += bool(why)
        print(f"  {r.get('in')} {r.get('key')}: {demo.get(r.get('key'))!r} -> {r.get('demo')!r} [{r.get('answer')}; odds {r.get('odds')}]"
              + "".join(f"\n    refused: {w}" for w in why))
    if bad:
        print(f"DEMO-APPLY: refused, {bad} of {len(rows)} row(s); nothing written")
        return 1
    if not a.write:
        print(f"DEMO-APPLY: {len(rows)} row(s) may go in; nothing written (--write)")
        return 0
    demo_config.set_demo_config({r["key"]: r["demo"] for r in rows}, source=f"the list, {a.day}")
    LIST.write_text(json.dumps(brought_along(listed, rows, live), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    text = PARAMS.read_text(encoding="utf-8")
    PARAMS.write_text(json.dumps(sourced(json.loads(text), rows), indent=2, ensure_ascii=False) + ("\n" if text.endswith("\n") else ""), encoding="utf-8")
    print("\n".join(message(rows, demo)))
    print(f"DEMO-APPLY: {len(rows)} key(s) written; commit data/demo_config.json, data/config_book_differences.json and audit/PARAMETERS.json together, with the lines above")
    return 0


if __name__ == "__main__":
    sys.exit(main())
