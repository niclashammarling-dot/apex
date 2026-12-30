"""backend/hand_reads.py and CHECK 121: Niclas's own reads are written down before their outcome, held against what the thing does by itself, and
scored when they fall due (2026-12-30, scope 2026-12-22 item 6). No network: the prices are handed in."""
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from audit import _audit_core as core
from audit import checks_data as cd
from backend import hand_reads as hr

STOCKHOLM = ZoneInfo("Europe/Stockholm")
SESSIONS = [d for y in (2030, 2031) for d in hr._nyse_year(y)]


def _prices(symbols, start=hr.SINCE):
    """XLE up one session in two and down a little the next, SPY always up a tenth of a per cent."""
    x, p = [], 100.0
    for k in range(len(SESSIONS)):
        p *= 1.02 if k % 2 else 0.99
        x.append(p)
    d = pd.DataFrame({"XLE": x, "SPY": [100 * 1.001 ** k for k in range(len(SESSIONS))]}, index=SESSIONS)
    return d[[s for s in symbols if s in d]].loc[[i for i in d.index if i >= start]]


def _read(way="up", sessions=1, at=datetime(2031, 3, 5, 12, 0, tzinfo=STOCKHOLM), what="XLE", against=None, reads=()):
    return hr.written("energin vänder", what, against, way, sessions, list(reads), at, _prices)


def test_a_read_counts_from_the_first_close_after_it_was_made():
    assert hr.first_close(datetime(2031, 3, 5, 12, 0, tzinfo=STOCKHOLM)) == date(2031, 3, 5)              # Wednesday noon, the market is not open yet
    assert hr.first_close(datetime(2031, 3, 5, 22, 30, tzinfo=STOCKHOLM)) == date(2031, 3, 6)             # after New York's close
    assert hr.first_close(datetime(2031, 3, 8, 9, 0, tzinfo=STOCKHOLM)) == date(2031, 3, 10)              # a Saturday


def test_what_the_thing_does_by_itself_is_counted_before_the_read_alone():
    r = _read(sessions=1)
    assert (r["id"], r["from"], r["to"]) == ("H1", "2031-03-05", "2031-03-06") and r["right by chance"] == pytest.approx(0.5, abs=0.01)
    assert _read("down", sessions=1)["right by chance"] == pytest.approx(0.5, abs=0.01) and _read(what="SPY")["right by chance"] == 1.0
    assert _read(against="SPY", reads=[r])["id"] == "H2" and r["usual move"] == pytest.approx(0.005, abs=0.0005)
    seen = []
    hr.written("x", "XLE", None, "up", 1, [], datetime(2030, 1, 4, 12, 0, tzinfo=STOCKHOLM), lambda s: seen.append(s) or _prices(s))
    assert seen == [["XLE"]]
    with pytest.raises(ValueError, match="no price of GONE"):
        _read(what="GONE")


def test_the_reads_due_are_scored_against_a_lot():
    up = next(d for d, m in hr.moves(_prices(["XLE"]), "XLE", None, 1).items() if m > 0 and d > date(2031, 3, 1))
    at = datetime(up.year, up.month, up.day, 12, 0, tzinfo=STOCKHOLM)
    reads = [_read("up", at=at), _read("down", at=at), _read("up", sessions=200, at=at)]
    s = hr.standing(reads, _prices, date(2031, 6, 2))
    assert (s["right"], len(s["due"]), s["unread"]) == (1, 2, []) and s["by chance"] == pytest.approx(1.0, abs=0.02) and s["odds of 100"] == pytest.approx(50, abs=1)
    assert s["a read, beyond the usual"] == pytest.approx(0, abs=1e-9) and "1 of 2 were right, 1.0 by what the things do by themselves" in hr.told(s) and hr.told(s).endswith("1 not due")
    assert hr.standing(reads, _prices, date(2031, 3, 1))["due"] == [] and "none due yet" in hr.told({"written": 3, "due": []})


@pytest.mark.parametrize("right, chances, got", [(3, [0.5] * 3, 93.75), (0, [0.5] * 3, 6.25), (1, [1.0], 50.0), (2, [0.6, 0.6], 82.0)])
def test_the_odds_are_a_lots(right, chances, got):
    assert hr.odds(right, chances) == pytest.approx(got)


def test_only_a_finished_session_has_a_close(monkeypatch):
    days = pd.DatetimeIndex(["2031-03-04", "2031-03-05"]).tz_localize("America/New_York")
    asked = []
    monkeypatch.setattr("backend.data.daily_bars.bars", lambda names, start: asked.append((names, start)) or {n: pd.DataFrame({"Close": [10.0, 11.0]}, index=days) for n in names})

    def at(hour):
        monkeypatch.setattr(hr, "datetime", type("Now", (datetime,), {"now": classmethod(lambda cls, tz=None: datetime(2031, 3, 5, hour, 30, tzinfo=hr.NY).astimezone(tz))}))
        return hr.closes(["XLE", "SPY", "XLE"], date(2031, 3, 4))
    assert list(at(11).index) == [date(2031, 3, 4)] and at(17).loc[date(2031, 3, 5)].to_dict() == {"SPY": 11.0, "XLE": 11.0}
    assert asked[0] == (["SPY", "XLE"], date(2031, 3, 4))


def test_a_read_is_added_to_the_file_and_nothing_else_in_it_moves(tmp_path, monkeypatch, capsys):
    path = tmp_path / "hand_reads.json"
    path.write_text(json.dumps({"_doc": "x", "reads": [{"id": "H1"}]}))
    real = hr.written
    monkeypatch.setattr(hr, "written", lambda *a: real(*a, at=datetime(2031, 3, 5, 12, 0, tzinfo=STOCKHOLM), get=_prices))
    assert hr.main(["add", "energin vänder", "--what", "XLE", "--against", "SPY", "--way", "up", "--sessions", "10"], path) == 0
    got = json.loads(path.read_text())
    assert got["_doc"] == "x" and [r["id"] for r in got["reads"]] == ["H1", "H2"] and got["reads"][1]["said"] == "energin vänder" and "H2: XLE against SPY up" in capsys.readouterr().out
    monkeypatch.setattr(hr, "standing", lambda reads: {"written": len(reads), "due": []})
    assert hr.main([], path) == 0 and "2 written down, none due yet" in capsys.readouterr().out


def test_the_file_in_the_repository_can_be_read():
    assert isinstance(hr.kept(), list) and all({"id", "at", "said", "what", "way", "sessions", "from", "to", "right by chance"} <= set(r) for r in hr.kept())


def test_the_check_scores_what_is_due_and_tells_of_a_price_it_could_not_read(monkeypatch):
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cd, "flag", core.flag)

    def got():
        out = [(f[2], f[4]) for f in core.findings if f[0] == 121]
        core.findings.clear()
        return out
    due, lost = _read("up"), {**_read("up"), "id": "H2", "what": "GONE"}
    cd.check121([due], _prices, date(2031, 6, 2))
    assert [w for w, _ in got()] == ["INFO"]
    cd.check121([due, lost], _prices, date(2031, 6, 2))
    said = got()
    assert [w for w, _ in said] == ["WARNING", "INFO"] and "H2" in said[0][1]

    def refused(*a):
        raise ConnectionError("no answer")
    cd.check121([due], refused, date(2031, 6, 2))
    assert [w for w, _ in got()] == ["WARNING"]
    cd.check121([], _prices, date(2031, 6, 2))
    assert not [w for w, _ in got() if w in ("WARNING", "CRITICAL")]
