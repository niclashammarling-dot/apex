"""audit/CHECKS.md § Scheduled runners lists every Windows task in scripts/windows/ (2026-12-21, Niclas: "Den behöver
listas någonstans med, kanske högt upp i checks.md?"), and the midday audit task fires at noon every day.
Founding case: the 12-20 ruling on a noon audit run was placed nowhere, and the 12-21 opener read Friday's state."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WIN = REPO / "scripts" / "windows"
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def _section() -> str:
    text = (REPO / "audit" / "CHECKS.md").read_text(encoding="utf-8")
    m = re.search(r"^## Scheduled runners\n(.*?)(?=^\*\*|^## |^<!--)", text, re.S | re.M)
    assert m, "audit/CHECKS.md has no '## Scheduled runners' section"
    return m.group(1)


def _root(name):
    text = (WIN / name).read_text(encoding="utf-8")
    return ET.fromstring(re.sub(r"^<\?xml[^>]*\?>", "", text))


def test_every_windows_task_has_a_row_and_every_row_its_xml():
    sec = _section()
    xmls = {p.name for p in WIN.glob("*.xml")}
    named = set(re.findall(r"scripts/windows/([\w.-]+\.xml)", sec))
    assert xmls - named == set(), f"Windows task(s) with no row in CHECKS.md § Scheduled runners: {sorted(xmls - named)}"
    assert named - xmls == set(), f"row(s) naming an XML that is gone: {sorted(named - xmls)}"


def test_every_workflow_with_a_schedule_has_a_row_and_every_row_its_workflow():
    """2026-12-25: the list held the host's tasks alone, and the one watch that runs outside the host had judged no day in three months."""
    flows = {p.name for p in (REPO / ".github" / "workflows").glob("*.yml") if re.search(r"^\s*- cron:", p.read_text(encoding="utf-8"), re.M)}
    rows = set(re.findall(r"\.github/workflows/([\w.-]+\.yml)", _section()))
    assert {"session-heartbeat.yml", "tests-ahead.yml"} <= flows                         # control: the search finds a schedule
    assert flows - rows == set(), f"scheduled workflow(s) with no row in CHECKS.md § Scheduled runners: {sorted(flows - rows)}"
    assert {r for r in rows if not (REPO / ".github" / "workflows" / r).exists()} == set()


def test_each_row_names_who_reads_a_missed_run():
    rows = [l for l in _section().splitlines() if l.startswith("| ") and not l.startswith("| Runner") ]
    assert rows
    for r in rows:
        cells = [c.strip() for c in r.strip("|").split("|")]
        assert len(cells) == 7 and cells[-1] not in ("", "—", "-"), f"no missed-run reader: {r[:80]}"


def test_audit_publish_fires_at_noon_every_day_and_runs_the_midday_script():
    root = _root("APEX-audit-publish.xml")
    trig = root.find("t:Triggers/t:CalendarTrigger", NS)
    start = trig.findtext("t:StartBoundary", namespaces=NS)
    assert start.endswith("T12:00:00"), start                       # local wall-clock, no offset (2026-11-05 model)
    assert trig.findtext("t:ScheduleByDay/t:DaysInterval", namespaces=NS) == "1"
    assert trig.find("t:ScheduleByWeek", NS) is None                # weekends included
    args = root.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
    assert args.endswith("/home/promenix/apex/scripts/audit_publish.sh")
    sh = (REPO / "scripts" / "audit_publish.sh").read_text()
    assert "-m audit.publish_state --midday" in sh and "end: rc=" in sh


def test_t7_monthly_read_fires_weekdays_at_2250_and_runs_the_read_with_its_due_guard():
    """R028 (Niclas 2026-11-10): the T7 monthly read runs in the evening after the other jobs (the evening audit
    22:33), weekdays, through the read's own due guard; the task decides nothing."""
    root = _root("APEX-T7-monthly-read.xml")
    trig = root.find("t:Triggers/t:CalendarTrigger", NS)
    assert trig.findtext("t:StartBoundary", namespaces=NS).endswith("T22:50:00")
    days = {e.tag.split("}")[1] for e in trig.find("t:ScheduleByWeek/t:DaysOfWeek", NS)}
    assert days == {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday"}
    assert root.findtext("t:Settings/t:StartWhenAvailable", namespaces=NS) == "true"
    args = root.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
    assert args.endswith("/home/promenix/apex/scripts/t7_monthly_read.sh")
    sh = (REPO / "scripts" / "t7_monthly_read.sh").read_text()
    assert "-m backend.backtest.rejected_candidates_2026_10" in sh and "--if-due" in sh and "end: rc=" in sh
