"""The Test tab by layer (Inkommet 5 of 2026-12-12, riktning, Niclas: sub-tabs by layer now, "A idag men detta är
dev-tänkande"; non-OK on top, "bara en fråga om ordning"). /api/ops/layers.

Each nightly finding is placed on its check's layer from audit/QUESTIONS.md § Layers, the same rule the vault's layer
gate reads (R195 a): a check named under several questions takes its lowest layer, a check named nowhere is Q-OPS
(`CHECK-*`). Per layer: the worst level and every WARNING/CRITICAL, newest night only. An unreadable map or state is
returned as `error`, never as an empty (clean-looking) layer.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MAP = REPO / "audit" / "QUESTIONS.md"
STATE = REPO / "audit" / "state" / "latest.json"

# Sub-tabs, bottom up (QUESTIONS.md § Layers; the gate's ORDER). Q-SIG/Q-PAR and Q-EXE/Q-VER share a tab as they share
# a layer. The data's tab went into the lowest on 2026-12-30 with its checks (R256: the machinery is all that runs, not the schedule alone).
TABS = [("Q-OPS", ("Q-OPS",), "OPERATIONS"),
        ("Q-SIG", ("Q-SIG", "Q-PAR"), "SIGNAL & PARAMETERS"), ("Q-EXE", ("Q-EXE", "Q-VER"), "EXECUTION & VERIFICATION")]
ORDER = {q: i for i, (_, qs, _) in enumerate(TABS) for q in qs}
RANK = {"OK": 0, "INFO": 0, "WARNING": 1, "CRITICAL": 2}
CHECK_REF = re.compile(r"CHECK-(\d+)\b")


def check_layers(text: str) -> dict[int, str]:
    """{check: tab id} from the § Layers table."""
    body = text.split("## Layers", 1)[1].split("\n## ", 1)[0] if "## Layers" in text else ""
    out: dict[int, int] = {}
    for line in body.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or cells[0] not in ORDER:
            continue
        for n in CHECK_REF.findall(cells[3]):
            out[int(n)] = min(out.get(int(n), 9), ORDER[cells[0]])
    if not out:
        raise ValueError(f"{MAP.name}: no § Layers row names a CHECK")
    return {n: TABS[i][0] for n, i in out.items()}


def summary(map_path: Path = MAP, state_path: Path = STATE) -> dict:
    tabs = [{"id": t, "label": label, "questions": list(qs), "worst": "OK", "findings": []} for t, qs, label in TABS]
    try:
        cmap = check_layers(map_path.read_text(encoding="utf-8"))
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"error": f"layer map or audit state unreadable: {e}", "tabs": tabs, "checks": {}}
    by_id = {t["id"]: t for t in tabs}
    checks: dict[str, dict] = {}
    for f in state.get("findings", []):
        n, title, level, where, text = int(f[0]), f[1], f[2], f[3], f[4]
        tab = cmap.get(n, "Q-OPS")
        c = checks.setdefault(str(n), {"tab": tab, "level": "OK"})
        if RANK.get(level, 0) > RANK[c["level"]]:
            c["level"] = level
        if level in ("WARNING", "CRITICAL"):
            t = by_id[tab]
            t["findings"].append({"check": n, "title": title, "level": level, "where": where, "text": text})
            if RANK[level] > RANK[t["worst"]]:
                t["worst"] = level
    for t in tabs:
        t["findings"].sort(key=lambda x: (-RANK[x["level"]], x["check"]))
    return {"generated_at": state.get("generated_at"), "tabs": tabs, "checks": checks}
