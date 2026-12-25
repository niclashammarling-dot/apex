"""CHECK 32, behind: a commit the serving tree lacks is judged by what it changes and by whether a session was served without it
(2026-12-25). Founding case: 12-23 and 12-24, 13 to 44 commits of research, tests and registers pushed during the day read CRITICAL
three times, and the lowest layer of the pyramid stood closed for nothing wrong."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from audit import mechanical_checks as mc

NY = ZoneInfo("America/New_York")
GATE, STUDY, CHECK, TEST = "backend/gate/chain.py", "backend/backtest/stops_2026_12.py", "audit/QUESTIONS.md", "tests/test_x.py"


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=NY)


def _log(*commits) -> str:
    return "".join(f"\0{int(_at(at).timestamp())}\n\n" + "\n".join(files) + "\n" for at, *files in commits)


@pytest.mark.parametrize("commits, now, severity, says", [
    ([], "2026-12-24 16:33", None, ""),
    ([("2026-12-24 05:07", STUDY, TEST), ("2026-12-24 11:15", CHECK)], "2026-12-24 16:33", "INFO", "2 commit(s) behind, none of them in what the books run on; 1 change"),
    ([("2026-12-24 05:07", STUDY)], "2026-12-28 06:00", "INFO", "none of them in what the books run on"),             # research never ages
    ([("2026-12-24 05:07", CHECK)], "2026-12-25 06:00", "WARNING", "the checks and the page's registers run 1 day(s) old"),
    ([("2026-12-24 11:00", GATE)], "2026-12-24 16:33", "INFO", "pushed after the session began"),                     # the evening run, before the window closes
    ([("2026-12-24 11:00", GATE)], "2026-12-25 06:00", "WARNING", "the next session starts without them"),            # the noon run after it
    ([("2026-12-24 08:00", GATE)], "2026-12-24 16:33", "CRITICAL", "the session of 2026-12-24 was served without 1 commit(s)"),
    ([("2026-12-24 11:00", GATE)], "2026-12-28 09:00", "CRITICAL", "the session of 2026-12-28 was served without 1 commit(s)"),       # the closed Friday and the weekend between
    ([("2026-12-26 10:00", GATE, STUDY), ("2026-12-26 11:00", STUDY)], "2026-12-27 06:00", "WARNING", "1 of 2 commit(s) behind change"),
    ([("2026-12-24 08:00", "somewhere/new.py")], "2026-12-24 16:33", "CRITICAL", "served without"),                    # a place nobody has named counts as served
])
def test_what_it_means_to_be_behind(commits, now, severity, says):
    got = mc._c32_behind(_log(*commits), _at(now))
    assert (got and got[0]) == severity and says in (got[1] if got else "")


@pytest.mark.parametrize("now, day", [("2026-12-24 08:14", "2026-12-23"), ("2026-12-24 08:15", "2026-12-24"), ("2026-12-25 12:00", "2026-12-24"),
                                      ("2026-12-27 23:00", "2026-12-24"), ("2026-12-28 10:00", "2026-12-28")])
def test_the_window_that_last_began(now, day):
    start, end = mc._c32_last_window(_at(now))
    assert (f"{start:%Y-%m-%d %H:%M}", f"{end:%H:%M}") == (f"{day} 08:15", "16:40")


def test_a_real_clone_behind_its_origin(tmp_path, monkeypatch):
    import os
    import subprocess

    def git(where, *argv, at=None):
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        if at:
            env |= {"GIT_COMMITTER_DATE": f"{int(_at(at).timestamp())} +0000", "GIT_AUTHOR_DATE": f"{int(_at(at).timestamp())} +0000"}
        subprocess.run(["git", "-C", str(where), *argv], check=True, capture_output=True, env=env)
    dev, serving = tmp_path / "dev", tmp_path / "serving"
    dev.mkdir()
    git(dev, "init", "-q", "-b", "master")
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(tmp_path / "o.git"))
    git(dev, "remote", "add", "origin", str(tmp_path / "o.git"))

    def push(path, at):
        (dev / path).parent.mkdir(parents=True, exist_ok=True)
        (dev / path).write_text(at)
        git(dev, "add", "-A")
        git(dev, "commit", "-qm", path, at=at)
        git(dev, "push", "-q", "origin", "master")
    push("a.txt", "2026-12-20 10:00")
    git(tmp_path, "clone", "-q", str(tmp_path / "o.git"), str(serving))
    found = []
    monkeypatch.setattr(mc, "REPO", serving)
    monkeypatch.setattr(mc, "flag", lambda n, name, sev, where, msg: found.append((sev, msg)))
    mc.check32(now=_at("2026-12-24 16:33"))
    assert found == []
    push(STUDY, "2026-12-24 05:00")
    git(serving, "fetch", "-q")
    mc.check32(now=_at("2026-12-24 16:33"))
    assert [s for s, _ in found] == ["INFO"]
    push(GATE, "2026-12-24 07:00")
    git(serving, "fetch", "-q")
    found.clear()
    mc.check32(now=_at("2026-12-24 16:33"))
    assert [s for s, _ in found] == ["CRITICAL"] and "2 behind in all" in found[0][1]
    found.clear()
    git(serving, "remote", "remove", "origin")
    mc.check32(now=_at("2026-12-24 16:33"))
    assert found[0][0] == "WARNING" and "Could not read what origin/master holds" in found[0][1]


def test_the_serving_code_imports_no_dated_research_module():
    """The premise of _C32_RESEARCH: a module named for its month is research, and no process that trades reads it."""
    from audit._audit_core import REPO
    from audit.clock_calls import Calls
    calls = Calls(REPO)
    dated = {m: t for m, names in calls.names.items() if not m.startswith("backend.backtest.") for t in names.values() if mc.re.search(r"_20\d\d_\d\d\b", t)}
    assert dated == {} and any(mc.re.search(r"_20\d\d_\d\d$", m) for m in calls.modules)


def test_now_is_read_in_new_york_whatever_the_zone_it_comes_in():
    assert mc._c32_last_window(datetime(2026, 12, 24, 13, 15, tzinfo=timezone.utc))[0] == _at("2026-12-24 08:15")


def test_the_window_is_the_serving_scripts():
    from audit._audit_core import REPO
    text = (REPO / "scripts/market_window.sh").read_text(encoding="utf-8")
    start, end = ("".join(f"{x:02d}" for x in t) for t in mc._C32_WINDOW)
    assert f"10#$et_hm < {int(start)} " in text and f"ET is {start[:2]}:{start[2:]}" in text and f"stop at {end[:2]}:{end[2:]} ET" in text
