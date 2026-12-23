"""scripts/rehearse_walk.py: demo's walk on a copy of the database, with the values that wait for a day (R230.3, 2026-12-23)."""
import json
import sqlite3
from datetime import date

import pytest

from backend import db
from backend.gate import gate_runner
from scripts import rehearse_walk as rw

LISTED = {"next": [{"in": "2027-01-11", "key": "names_added_count", "demo": 156}, {"in": "2026-12-26", "key": "l3_score_threshold_on", "demo": False},
                   {"in": "2027-01-04", "key": "names_added_count", "demo": 78}]}


def test_the_file_is_as_the_list_will_have_made_it_by_the_day():
    demo = {"names_added_count": 0, "l3_score_threshold_on": True, "stop_loss_pct": 0.08}
    assert rw.values(date(2026, 12, 25), LISTED, demo) == demo
    assert rw.values(date(2027, 1, 4), LISTED, demo) == {"names_added_count": 78, "l3_score_threshold_on": False, "stop_loss_pct": 0.08}
    assert rw.values(date(2027, 2, 1), LISTED, demo)["names_added_count"] == 156


def test_the_stand_ins_say_yes_as_often_as_demos_rows_and_claude_is_heard():
    asked = []
    sentiment, claude = rw.stand_ins(asked)
    said = [sentiment("AAA").passed for _ in range(2000)]
    decided = [claude("AAA", "Technology", [], {"order_place": 0.9, "score_bar": "off"}).passed for _ in range(2000)]
    assert sum(said) / 2000 == pytest.approx(rw.SENTIMENT_YES, abs=0.03) and sum(decided) / 2000 == pytest.approx(rw.CLAUDE_YES, abs=0.03)
    assert len(asked) == 2000 and asked[0] == {"ticker": "AAA", "order_place": 0.9, "score_bar": "off", "price_group": None, "already_held": None}
    assert rw.stand_ins([])[0]("B").passed == said[0]                                       # the same draws every time


@pytest.fixture
def original(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "apex.db")
    db.init_db()
    for k in rw.COSTLY:
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "apex.db"


def test_the_cycles_run_on_the_copy_and_the_original_is_as_it_was(original, monkeypatch, capsys):
    ran, polled = [], []

    def run(cycle):
        ran.append(str(db.DB_PATH))
        c = db.get_db()
        c.execute("INSERT INTO demo_gate_history (timestamp, ticker, sector, signal_score, gate_decision) VALUES ('2026-12-23T18:00:00+00:00', 'AAA', 'Technology', 0.5, 'TRADE_EXECUTED')")
        c.execute("INSERT INTO trades (timestamp, ticker, sector, action, price, shares, amount) VALUES ('2026-12-23T18:00:00+00:00', 'AAA', 'Technology', 'BUY', 10, 1, 10)")
        c.commit()
        c.close()
        return []
    monkeypatch.setattr(gate_runner, "run", run)
    monkeypatch.setattr("backend.scheduler.poll_all_sectors", lambda force: polled.append((force, str(db.DB_PATH))))
    assert rw.main(["--db", str(original), "--day", "2027-01-04", "--cycles", "2", "--poll"]) == 0
    out = capsys.readouterr().out
    assert "the walk off" in out or "the walk on" in out
    assert "cycle 2:" in out and "held after: [('AAA', 10.0), ('AAA', 10.0)]" in out
    assert len(ran) == 2 and all(p != str(original) for p in ran) and polled == [(True, ran[0])] and db.DB_PATH == original
    c = sqlite3.connect(original)
    assert c.execute("SELECT (SELECT COUNT(*) FROM trades), (SELECT COUNT(*) FROM demo_gate_history), (SELECT COUNT(*) FROM gate_cycles)").fetchone() == (0, 0, 0)
    c.close()


@pytest.mark.parametrize("key", rw.COSTLY)
def test_a_key_that_pays_or_mails_stops_it(original, monkeypatch, capsys, key):
    monkeypatch.setenv(key, "x")
    monkeypatch.setattr(gate_runner, "run", lambda cycle: pytest.fail("ran"))
    assert rw.main(["--db", str(original)]) == 2 and f"{key} is loaded" in capsys.readouterr().out


def test_what_waits_in_the_real_list_can_be_rehearsed():
    listed = json.loads((rw.ROOT / "data/config_book_differences.json").read_text(encoding="utf-8"))
    demo = json.loads((rw.ROOT / "data/demo_config.json").read_text(encoding="utf-8"))
    assert set(rw.values(date(2099, 1, 1), listed, demo)) == set(demo)
