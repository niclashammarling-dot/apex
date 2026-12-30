"""audit/light.py: G5's light (R256 d, Niclas 2026-12-30: "d testar vi med review 16 mars"). Green when nothing in the lowest layer has stood longer
than it may and no live position has stood without its stop loss in sixty sessions read."""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

from audit import bundle, light, publish_state
from audit import question_map as qm
from backend.market_calendar import _nyse_year

LAYER_OF = {92: "Q-OPS", 90: "Q-SIG", 32: "Q-OPS"}
TOLD = [32, "Git", "WARNING", "x", "behind"]


def run(day: str, *findings, evaluated=(92, 32, 90), at="21:33") -> dict:
    return {"generated_at": f"{day}T{at}:00+00:00", "findings": [list(f) for f in findings], "evaluated": list(evaluated)}


def nights(first: str, n: int, *findings) -> list[dict]:
    return [run((date.fromisoformat(first) + timedelta(days=i)).isoformat(), *findings) for i in range(n)]


def after(day: str, hour: int = 22) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour}:00:00+00:00")


@pytest.mark.parametrize("finding,days,green", [(TOLD, 3, True), (TOLD, 4, False), ([32, "Git", "CRITICAL", "x", "y"], 1, True), ([32, "Git", "CRITICAL", "x", "y"], 2, False),
                                                ([90, "Signal", "WARNING", "x", "y"], 9, True), ([90, "Signal", "WARNING", "x", "did not evaluate: no file"], 4, False),
                                                ([32, "Git", "INFO", "x", "y"], 9, True), ([7777, "in no layer", "WARNING", "x", "y"], 4, False)])
def test_a_finding_puts_the_layers_light_out_when_it_has_stood_longer_than_it_may(finding, days, green):
    out = light.light(nights("2027-02-01", days, finding), [], LAYER_OF, after("2027-02-14"))["layer"]
    assert out["green"] is green and [s["days"] for s in out["standing"]] == ([days] if finding[2] != "INFO" and (finding[0] != 90 or "did not" in finding[4]) else [])


def test_a_day_is_read_by_its_newest_run_and_a_day_without_the_finding_breaks_the_row():
    noon = [run(f"2027-02-0{d}", TOLD, at="11:00") for d in (1, 2, 3, 4)]
    assert light.standing([*noon, run("2027-02-04")], LAYER_OF) == []                            # mended by the evening
    assert light.standing([*noon[:2], run("2027-02-02"), *noon[2:]], LAYER_OF)[0]["days"] == 2     # gone on the evening of the 2nd, back on the 3rd
    assert light.light([], [], LAYER_OF, after("2027-02-04"))["layer"]["green"] is False           # nothing read is not nothing found


def sessions(first: str, last: str) -> list[str]:
    return [d.isoformat() for y in (2026, 2027) for d in _nyse_year(y) if first <= d.isoformat() <= last]


def test_the_founding_case_can_be_green_on_the_evening_of_15_march():
    runs = [run(d) for d in sessions("2026-12-16", "2027-03-15")]
    today = light.light([r for r in runs if r["generated_at"] < "2026-12-30"], [], LAYER_OF, after("2026-12-30", 18))
    assert today["stops"] == {"green": False, "last": "2026-12-15", "what": "TMO", "read": 9, "of": 60, "unread": [], "from": "2027-03-15"} and today["green"] is False
    assert light.light(runs[:-1], [], LAYER_OF, after("2027-03-15", 18))["stops"]["read"] == 59                                       # the 60th is not over at 14:00
    done = light.light(runs, [], LAYER_OF, after("2027-03-15"))
    assert done["green"] is True and done["stops"]["from"] is None and light.said(done).startswith("green: no finding past its time; ")


def test_a_position_without_its_stop_starts_the_count_again_whoever_saw_it():
    runs = [run(d) for d in sessions("2026-12-16", "2027-03-15")]
    latched = light.light(runs, ["without_stop:HWM:2027-01-04"], LAYER_OF, after("2027-03-15"))["stops"]
    assert (latched["last"], latched["what"], latched["green"]) == ("2027-01-04", "HWM", False) and latched["read"] == len(sessions("2027-01-05", "2027-03-15"))
    seen = [run("2027-01-04", [92, "Stops", "CRITICAL", "Alpaca:HWM", "no resting stop"]) if r["generated_at"].startswith("2027-01-04") else r for r in runs]
    assert light.light(seen, [], LAYER_OF, after("2027-03-15"))["stops"] == {**latched, "what": "Alpaca:HWM"}


def test_a_session_nobody_read_is_none_of_the_sixty_and_starts_nothing_again():
    days = sessions("2026-12-16", "2027-03-15")
    blind = {days[3]: run(days[3], [92, "Stops", "CRITICAL", "x", "did not evaluate: broker down"]), days[4]: run(days[4], evaluated=(32,)), days[5]: None}
    out = light.light([r for d in days if (r := blind.get(d, run(d)))], [], LAYER_OF, after("2027-03-15"))["stops"]
    assert (out["last"], out["read"], out["unread"]) == ("2026-12-15", 57, days[3:6]) and out["from"] == "2027-03-18"


def test_the_publish_writes_it_from_the_stored_runs_and_the_latches(tmp_path, monkeypatch, capsys):
    (tmp_path / "data").mkdir()
    conn = sqlite3.connect(tmp_path / "data/apex.db")
    conn.execute("CREATE TABLE alert_latches (key TEXT PRIMARY KEY, set_at TEXT)")
    conn.executemany("INSERT INTO alert_latches VALUES (?, '')", [("without_stop:VTR:2026-12-30",), ("untracked:MU",)])
    conn.commit(), conn.close()
    monkeypatch.setattr(light, "LIGHT", tmp_path / "state/light.json")
    monkeypatch.setattr(bundle, "state_runs", lambda: [("", run("2026-12-30"))])
    (tmp_path / "audit").mkdir()
    (tmp_path / "audit/QUESTIONS.md").write_text("## Layers\n| id | q | a | by |\n|---|---|---|---|\n| Q-OPS | runs? | G5 | CHECK-92 |\n")
    monkeypatch.setattr(light, "REPO", tmp_path)
    assert light.read() is None and light.said(None) == "not read"
    publish_state.write_light()
    got = light.read()
    assert got["stops"]["what"] == "VTR" and got["run"] == "2026-12-30T21:33:00+00:00"            # the vault's morning gate reads run, said and layer
    assert got["said"].startswith("not green: no finding past its time") and got["said"] in capsys.readouterr().out
    monkeypatch.setattr(bundle, "state_runs", lambda: 1 / 0)
    publish_state.write_light()
    assert light.read() is None and "was not written" in capsys.readouterr().err           # an old light is never shown as tonight's


def test_the_pyramid_reads_g5_from_the_light_and_not_from_tonights_rows(monkeypatch):
    green = {"layer": {"green": True, "standing": [{"check": 32, "title": "Git", "level": "WARNING", "days": 2, "may": 3}]}, "stops": {"green": True, "read": 60, "of": 60}}
    late = {"layer": {"green": False, "standing": [{"check": 32, "title": "Git", "level": "WARNING", "days": 4, "may": 3}]}, "stops": {"green": False, "read": 9, "of": 60}}
    for held, state, rows in ((green, "answered", ["green", "green"]), (late, "open", ["1 past their time", "9 of 60 sessions"]), (None, "open", ["not read", "not read"])):
        monkeypatch.setattr(light, "read", lambda held=held: held)
        out = qm.build(date(2026, 12, 30))
        g5 = out["questions"]["G5"]
        assert (g5["state"], g5["scored"], [r["state"] for r in g5["rows"]], out["light"]) == (state, True, rows, held)
        assert out["unresolved"] == [] and out["questions"]["O3"]["state"] == "partial"


def test_the_friday_bundle_says_what_stands_between_g5_and_green(monkeypatch):
    held = light.light([run("2026-12-30", TOLD)], [], LAYER_OF, after("2026-12-30"))
    monkeypatch.setattr(light, "read", lambda: held)
    line = next(i for i in bundle.go_items() if i["key"] == "go:G5")
    assert "last without 2026-12-15 (TMO), so from" in json.dumps(line, ensure_ascii=False)


def test_every_stored_run_is_read_by_one_git_process(tmp_path, monkeypatch):
    import subprocess
    git = lambda *a, **k: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path, check=True, capture_output=True, **k)  # noqa: E731
    git("init", "-q", "-b", "audit-state")
    for n, text in enumerate(("åäö\n", "two\n\n")):
        (tmp_path / "latest.json").write_text(json.dumps({"n": n, "text": text, "findings": [[5 + n, "x", "WARNING", "", ""]]}, ensure_ascii=False))
        git("add", "latest.json"), git("commit", "-q", "-m", str(n))
    monkeypatch.setattr(bundle, "REPO", tmp_path), monkeypatch.setattr(bundle, "STATE_BRANCH", "audit-state")
    assert [(r["n"], r["text"]) for _, r in bundle.state_runs()] == [(1, "two\n\n"), (0, "åäö\n")]
    assert bundle._state_history_last() == {n: datetime.now(timezone.utc).astimezone().date().isoformat() for n in (5, 6)}
