"""The nightly checks on a rehearsal's clone at an evening of its own: python evening.py CLONE 'YYYY-MM-DDTHH:MM' (New York). What production's last run said
in the same words is left out, so that what stands here is the rehearsal's."""
import json
import os
import runpy
import sys
from collections import Counter
from pathlib import Path

CLONE = Path(sys.argv[1]).resolve()
os.chdir(CLONE)
os.environ.update(ALPACA_API_KEY="sim", ALPACA_SECRET_KEY="sim", XAI_API_KEY="sim", ANTHROPIC_API_KEY="sim", LIVE_ENABLED="true", ALERT_EMAIL_TO="a@b.c",
                  ALERT_EMAIL_FROM="a@b.c", ALERT_SMTP_USER="u", ALERT_SMTP_PASS="p")
sys.path[:0] = [str(CLONE), str(Path(__file__).resolve().parent)]
import world as W  # noqa: E402

W.CLOCK.set(W.pd.Timestamp(sys.argv[2], tz=W.NY))
W.take_over(CLONE)
# A clone has no logs of the host's tasks, no backups, no net, and a broker that knows no order from before: what these say is the clone's, not the system's.
OF_THE_CLONE = {32, 56, 72, 82, 88, 93, 95, 106, 111}
out, kept = CLONE / "rehearsal_audit.json", CLONE / "audit/state/latest.json"
known = {(f[0], f[4]) for f in json.loads(kept.read_text())["findings"]} if kept.exists() else set()
sys.argv = ["audit.mechanical_checks", "--emit-state", str(out)]
try:
    runpy.run_module("audit.mechanical_checks", run_name="__main__")
except SystemExit as e:
    print("exit", e.code)
state = json.loads(out.read_text())
print(dict(Counter(f[2] for f in state["findings"])), "idle", sorted({i[0] for i in state["idle"]}), "skipped", sorted({s[0] for s in state["skipped"]}))
for num, name, severity, _where, text in state["findings"]:
    if severity != "INFO" and num not in OF_THE_CLONE and (num, text) not in known:
        print(f"{severity} {num} {name} | {' '.join(text.split())[:420]}")
