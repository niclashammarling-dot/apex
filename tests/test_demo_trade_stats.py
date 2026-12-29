"""db.demo_trade_stats (2026-12-21, Niclas 12-20: "Det är bra om både demo och live visar samma saker i wallet
modulen"): demo's closed trades in live_trade_stats' form, each classified from its own executing gate row. Session
2026-12-16 opens 14:30 UTC."""
import backend.db as db
from backend.cockpit import SERIES


def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "apex.db")
    db.init_db()
    return db.get_db()


def _trade(c, ticker, ts, outcome, pnl, gate_ts=None, signal_ts=None):
    c.execute("INSERT INTO trades (timestamp, ticker, sector, action, outcome, pnl) VALUES (?,?,?,?,?,?)",
              (ts, ticker, "Technology", "BUY", outcome, pnl))
    if gate_ts:
        c.execute("INSERT INTO demo_gate_history (timestamp, ticker, sector, gate_decision, signal_ts) "
                  "VALUES (?,?,?,?,?)", (gate_ts, ticker, "Technology", "TRADE_EXECUTED", signal_ts))


def test_each_trade_takes_its_own_gate_rows_class_and_the_form_is_lives(tmp_path, monkeypatch):
    c = _db(tmp_path, monkeypatch)
    d = "2026-12-16T"
    _trade(c, "AAA", d + "15:00:20+00:00", "WIN", 30.0, d + "15:00:05+00:00", d + "14:50:00+00:00")   # in session
    _trade(c, "BBB", d + "15:10:20+00:00", "LOSS", -10.0, d + "15:10:05+00:00", d + "14:55:00+00:00")  # in session
    _trade(c, "CCC", d + "15:20:20+00:00", "WIN", 5.0, d + "15:20:05+00:00", d + "13:00:00+00:00")     # pre-open
    _trade(c, "DDD", d + "15:30:20+00:00", "LOSS", -4.0, d + "15:30:05+00:00", None)                   # no signal_ts
    _trade(c, "EEE", d + "16:30:00+00:00", "WIN", 7.0, d + "15:00:00+00:00", d + "14:50:00+00:00")     # gate row 90 min old
    _trade(c, "FFF", d + "16:40:00+00:00", "OPEN", None, d + "16:39:50+00:00", d + "16:35:00+00:00")   # open: not counted
    c.commit(); c.close()
    s = db.demo_trade_stats()["before"]                                # bought before demo's series began
    assert set(s["by_class"]) == {"in_session", "same_day_pre_open", "unclassified"}
    ins = s["by_class"]["in_session"]
    assert (ins["trades"], ins["wins"], ins["win_rate"], ins["profit_factor"]) == (2, 1, 0.5, 3.0)
    assert s["by_class"]["same_day_pre_open"]["trades"] == 1
    assert s["by_class"]["unclassified"]["trades"] == 2              # no signal_ts, and a gate row too old to be its own
    assert s["overall"]["trades"] == 5 and s["since"] == "2026-12-16"
    assert set(ins) == set(db._trade_summary([]))                     # the same figures as live's summary


def test_no_closed_trade_reads_empty_not_an_error(tmp_path, monkeypatch):
    _db(tmp_path, monkeypatch).close()
    s = db.demo_trade_stats()
    assert s["since"] == SERIES["since"] and s["overall"]["trades"] == 0 and s["by_class"] == {} and s["before"] is None


def test_the_route_serves_demo_trade_stats(tmp_path, monkeypatch):
    from backend.routers.signals_router import get_demo_stats
    c = _db(tmp_path, monkeypatch)
    d = "2026-12-16T"
    _trade(c, "AAA", d + "15:00:20+00:00", "WIN", 30.0, d + "15:00:05+00:00", d + "14:50:00+00:00")
    c.commit(); c.close()
    assert get_demo_stats()["before"]["by_class"]["in_session"]["trades"] == 1


def test_a_trade_on_each_side_of_the_day_is_never_one_figure(tmp_path, monkeypatch):
    """Niclas 2026-12-29: the old trades are kept as data, the new ones are read against what the tests gave."""
    c = _db(tmp_path, monkeypatch)
    _trade(c, "OLD", "2026-12-11T15:00:00+00:00", "LOSS", -10.0)
    _trade(c, "NEW", SERIES["since"] + "T15:00:00+00:00", "WIN", 6.0)
    c.execute("UPDATE trades SET amount = 100.0")
    c.commit(); c.close()
    s = db.demo_trade_stats()
    assert (s["overall"]["trades"], s["overall"]["win_rate"], s["overall"]["a_trade"]) == (1, 1.0, 0.06)
    assert (s["before"]["overall"]["trades"], s["before"]["overall"]["win_rate"], s["before"]["overall"]["a_trade"]) == (1, 0.0, -0.1)
    assert s["before"]["since"] == "2026-12-11" and s["tests"] == SERIES["tests"]


def test_a_trade_sold_on_time_in_profit_is_a_win_and_one_that_lost_is_not():
    got = db._trade_summary([{"outcome": "EXPIRED", "pnl": 1.13, "amount": 100.0}, {"outcome": "EXPIRED", "pnl": -4.5, "amount": 100.0}, {"outcome": "WIN", "pnl": 6.0, "amount": 200.0}])
    assert (got["wins"], got["win_rate"], got["avg_loss"], got["a_trade"]) == (2, 0.6667, 4.5, round((0.0113 - 0.045 + 0.03) / 3, 5))


def test_a_live_trade_gives_its_share_of_what_was_paid_and_not_of_what_was_ordered():
    got = db._trade_summary([{"outcome": "LOSS", "pnl": -20.87, "entry_price": 312.76, "qty": 1.0, "notional": 561.42}, {"outcome": "WIN", "pnl": 5.0}])
    assert (got["trades"], got["a_trade"]) == (2, round(-20.87 / 312.76, 5))      # the one without a price is counted, and gives no share
