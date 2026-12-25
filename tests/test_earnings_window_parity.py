"""
One value per earnings parameter (R065 a, Niclas 2026-11-14: "ett värde på tre ställen är samma lagrade fakta
som driver"). The blackout had three: the config default 3 (also check_earnings's hardcoded fallback), live 2,
demo 1, set 2026-05-22 from a post-report window the rule never blocks. The default left the code 2026-12-25 (M12:
CHECK 40 C and tests/test_config_keys_derived.py hold that none comes back), so what can still drift is demo against
live; this fails when they differ without a written entry in DIFFERENCES.
"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KEYS = ("l2_risk_earnings_days", "l2_risk_earnings_near_days", "l2_risk_earnings_near_penalty")
DIFFERENCES: dict[str, str] = {}   # key -> why demo and live differ on purpose (dated, with its ruling)


def _values(key):
    return tuple(json.loads((REPO / f"data/{book}_config.json").read_text())[key] for book in ("live", "demo"))


def _drift(read, keys, differences):
    return {k: read(k) for k in keys if k not in differences and len(set(read(k))) > 1}


def test_demo_and_live_agree_unless_marked():
    drift = _drift(_values, KEYS, DIFFERENCES)
    assert not drift, f"(live, demo) differ with no entry in DIFFERENCES: {drift}"


def test_the_05_22_shape_is_drift_unless_marked():
    # Control: live 2 and demo 1 is caught; a written entry is the only way past it.
    planted = {"l2_risk_earnings_days": (2, 1)}.get
    assert _drift(planted, ["l2_risk_earnings_days"], {}) == {"l2_risk_earnings_days": (2, 1)}
    assert _drift(planted, ["l2_risk_earnings_days"], {"l2_risk_earnings_days": "demo validates ahead"}) == {}
