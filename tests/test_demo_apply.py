"""scripts/demo_apply.py: demo's file is written from the list, and a change without its test, odds, risk or way out is refused
(R210 c, R218; Niclas 2026-12-23: "visa ärliga odds och risk, sedan fatta beslut")."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("demo_apply", ROOT / "scripts" / "demo_apply.py")
da = importlib.util.module_from_spec(spec)
spec.loader.exec_module(da)

DEMO = {"stop_loss_pct": 0.08, "l1_eligibility_regime_on": True, "sectors_opened": []}
KEYS = list(DEMO)
ROW = {"in": "2026-12-26", "key": "l1_eligibility_regime_on", "demo": False, "why": "no better than all open", "test": "raw/t.md § Cell E", "commit": "abc",
       "answer": "sure", "odds": "98 of 100", "risk": "5 points deeper", "counts": "13 more buys", "out": "6.3 points behind after six months"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    (tmp_path / "vault/raw").mkdir(parents=True)
    (tmp_path / "vault/raw/t.md").write_text("a test")
    monkeypatch.setattr(da, "VAULT", tmp_path / "vault")
    return tmp_path


def test_a_whole_row_goes_in_and_each_gap_is_named(world):
    ok = lambda row, pushed=True: da.refusals(row, DEMO, KEYS, lambda c: pushed)
    assert ok(ROW) == []
    for f in ("odds", "risk", "counts", "out", "test"):
        assert ok({**ROW, f: ""}) == [f"no `{f}`"]
    assert "not one of sure, probable, his word" in ok({**ROW, "answer": "not seen"})[0]
    assert ok({**ROW, "test": "raw/gone.md § X"}) == ["its test is not in the vault: raw/gone.md"]
    assert ok(ROW, pushed=False) == ["the commit that produced its test is not on origin/master: 'abc'"]
    assert ok({**ROW, "answer": "his word", "commit": None}, pushed=False) == []                      # his word needs no producer
    assert ok({**ROW, "demo": True}) == ["demo already holds True"]
    assert ok({**ROW, "key": "no_such_key"}) == ["demo's file has no key 'no_such_key'"]
    assert "wrong kind" in ok({**ROW, "demo": "off"})[0]
    assert "not among the closed sectors" in ok({**ROW, "key": "sectors_opened", "demo": ["Technology"]})[0]


def test_a_longer_list_waits_for_a_week_whose_prices_came(world):
    """R233 a: each step of demo's list only if fewer than one price in a hundred failed the week before."""
    row, keys = {**ROW, "key": "names_added_count", "demo": 156}, [*KEYS, "names_added_count"]
    week = lambda grow: lambda: {"may grow": grow, "scored": 10400, "asked": 10530, "sessions": 5}
    ask = lambda now, to, grow: da.refusals({**row, "demo": to}, {**DEMO, "names_added_count": now}, keys, lambda c: True, week(grow))
    assert ask(78, 156, True) == [] and ask(0, 78, False) == [] and ask(156, 78, False) == []          # the first step, and a step back, wait for nothing
    assert "the list waits (R233 a): 10400 of 10530 prices" in ask(78, 156, False)[0]


def test_a_producer_counts_only_when_it_is_on_master(tmp_path, monkeypatch):
    import subprocess

    def git(*a: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a], capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "the test's code")
    pushed = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/master", pushed)
    git("commit", "-q", "--allow-empty", "-m", "not pushed yet")
    monkeypatch.setattr(da, "ROOT", tmp_path)
    assert da.on_master(pushed) and not da.on_master(git("rev-parse", "HEAD")) and not da.on_master("0123456")


@pytest.fixture
def files(world, monkeypatch):
    from backend import demo_config
    data = world / "data"
    data.mkdir()
    (data / "live_config.json").write_text(json.dumps({"stop_loss_pct": 0.06, "l1_eligibility_regime_on": True}))
    stored, wrote = dict(DEMO), []
    monkeypatch.setattr(da, "ROOT", world)
    monkeypatch.setattr(da, "LIST", data / "list.json")
    monkeypatch.setattr(da, "PARAMS", data / "params.json")
    (data / "params.json").write_text(json.dumps({"_doc": "d", "parameters": {"data/demo_config.json:stop_loss_pct": {"value": 0.08, "kind": "measured", "tier": "money", "source": "old"}}}))
    monkeypatch.setattr(da, "on_master", lambda c: True)
    monkeypatch.setattr(da.refusals, "__defaults__", (lambda c: True, da.week_came))
    monkeypatch.setattr(demo_config, "_KEYS", KEYS)
    monkeypatch.setattr(demo_config, "get_demo_config", lambda: dict(stored))
    monkeypatch.setattr(demo_config, "set_demo_config", lambda u, source: wrote.append((u, source)))

    def put(*rows):
        (data / "list.json").write_text(json.dumps({"_doc": "x", "differences": {"stop_loss_pct": {"live": 0.06, "demo": 0.08, "since": "s", "why": "w"}}, "next": list(rows)}))
        return data / "list.json"
    return put, wrote


def test_nothing_is_written_without_the_word_and_nothing_at_all_when_one_row_is_refused(files, capsys):
    put, wrote = files
    path = put(ROW)
    before = path.read_text()
    assert da.main([]) == 0 and wrote == [] and path.read_text() == before
    put(ROW, {**ROW, "key": "stop_loss_pct", "demo": 0.10, "risk": ""})
    assert da.main(["--day", "2026-12-26", "--write"]) == 1 and wrote == []
    assert "refused: no `risk`" in capsys.readouterr().out
    assert da.main(["--day", "2027-01-01"]) == 2


def test_a_day_s_rows_go_in_together_and_the_list_follows(files, capsys):
    put, wrote = files
    path = put(ROW, {**ROW, "key": "stop_loss_pct", "demo": 0.06}, {**ROW, "in": "2027-01-09", "key": "sectors_opened", "demo": ["Utilities"]})
    assert da.main(["--day", "2026-12-26", "--write"]) == 0
    assert wrote == [({"l1_eligibility_regime_on": False, "stop_loss_pct": 0.06}, "the list, 2026-12-26")]
    got = json.loads(path.read_text())
    assert list(got["differences"]) == ["l1_eligibility_regime_on"]                                    # the stop is live's again: no difference
    row = got["differences"]["l1_eligibility_regime_on"]
    assert (row["live"], row["demo"], row["since"], row["odds"]) == (True, False, "demo 2026-12-26", "98 of 100")
    assert [r["in"] for r in got["next"]] == ["2027-01-09"]
    out = capsys.readouterr().out
    assert "  l1_eligibility_regime_on true -> false" in out and "  stop_loss_pct 0.08 -> 0.06" in out   # CHECK 13 reads every key by its name


def test_what_waits_in_the_list_today_can_go_in(monkeypatch, tmp_path):
    """All but what waits for Niclas: its answer names the question and refuses it, and nothing else may (2026-12-30, the hold after a report)."""
    from backend import demo_config
    listed = json.loads((ROOT / "data/config_book_differences.json").read_text(encoding="utf-8"))
    demo = json.loads((ROOT / "data/demo_config.json").read_text(encoding="utf-8"))
    for r in listed["next"]:
        note = tmp_path / r["test"].split(" § ", 1)[0]
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("x")
    monkeypatch.setattr(da, "VAULT", tmp_path)
    came = {"may grow": True, "scored": 100, "asked": 100, "sessions": 5}                                  # the week's prices are asked for on the day
    for r in listed["next"]:
        asked = re.search(r"waits for Niclas \(R\d+\)", r["answer"])
        assert da.refusals(r, demo, demo_config._KEYS, lambda c: True, lambda: came) == ([f"the answer is {r['answer']!r}, not one of sure, probable, his word"] if asked else []), r["key"]


def test_each_number_that_goes_in_takes_its_test_with_it(files):
    """2026-12-25: a value with no source is an open row on the map, and a changed one keeps no other value's."""
    put, _ = files
    path = put({**ROW, "key": "stop_loss_pct", "demo": 0.10}, ROW)
    assert da.main(["--day", "2026-12-26", "--write"]) == 0
    got = json.loads((path.parent / "params.json").read_text())
    entry = got["parameters"]["data/demo_config.json:stop_loss_pct"]
    assert (entry["value"], entry["kind"], entry["commit"], entry["sample"]) == (0.10, "measured", "abc", "98 of 100") and "Risk: 5 points deeper" in entry["source"]
    assert got["_doc"] == "d" and len(got["parameters"]) == 1                                         # a switch is no number
    his = da.sourced({"parameters": {}}, [{**ROW, "key": "k", "demo": 3, "answer": "his word", "commit": None}])["parameters"]["data/demo_config.json:k"]
    assert his["kind"] == "chosen" and his["review"].startswith("INDEX") and "commit" not in his       # open on the map until a test reads it


def test_the_registry_is_whole_after_every_row_that_waits_has_gone_in():
    from audit import parameters as P
    listed = json.loads((ROOT / "data/config_book_differences.json").read_text(encoding="utf-8"))
    registry, values = {"parameters": P.load_registry()}, P.applied()
    for day in sorted({r["in"] for r in listed["next"]}):
        rows = [r for r in listed["next"] if r["in"] == day]
        registry = da.sourced(registry, rows)
        values |= {f"data/demo_config.json:{r['key']}": r["demo"] for r in rows if not isinstance(r["demo"], bool) and isinstance(r["demo"], (int, float))}
        assert P.problems(registry["parameters"], values) == [], day
