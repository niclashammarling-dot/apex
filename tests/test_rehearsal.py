"""The rehearsal of whole sessions (tests/rehearsal/rehearse.py, 2026-12-27): its market and broker behave as the scene says, and what it holds the books to catches a
purchase the file does not allow. The whole run takes minutes a session and is started by hand."""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent / "rehearsal"
NAMES = ["AAPL", "MSFT", "SPY", "XLK", "^VIX"]
ORDER = "5d6f3a52-7c1b-4f0e-9a37-2b8f0c1d4e6a"


@pytest.fixture
def prices(tmp_path):
    """Eighty weekdays of daily bars and five of five-minute bars, every name at 100 and up a tenth of a percent a day."""
    days = pd.bdate_range("2031-01-06", periods=80)[:-1]
    walk = 100 * 1.001 ** np.arange(len(days))
    daily = pd.concat({(t, f): pd.Series(walk * k, index=days) for t in NAMES for f, k in (("Open", 0.999), ("High", 1.002), ("Low", 0.998), ("Close", 1), ("Volume", 1e4))}, axis=1)
    bars = pd.DatetimeIndex([pd.Timestamp(d, tz="America/New_York") + pd.Timedelta(hours=9, minutes=30 + 5 * i) for d in days[-5:] for i in range(78)])
    five = pd.concat({(t, f): pd.Series(np.repeat(walk[-5:], 78) * k, index=bars) for t in NAMES for f, k in (("Open", 1), ("High", 1.0005), ("Low", 0.9995), ("Close", 1), ("Volume", 100))}, axis=1)
    (tmp_path / "prices").mkdir()
    daily.to_pickle(tmp_path / "prices/daily.pkl")
    five.to_pickle(tmp_path / "prices/five.pkl")
    return tmp_path


def _in_the_world(place: Path, scene: dict, code: str) -> dict:
    """What `code` prints, run where the world has taken the libraries' place: it patches the clock and the net of its whole process."""
    env = {**os.environ, "REHEARSAL": json.dumps(scene), "REHEARSAL_PRICES": str(place / "prices"), "PYTHONPATH": str(HERE)}
    r = subprocess.run([sys.executable, "-W", "ignore", "-c", "import json, world as W, pandas as pd\n" + code], cwd=place, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_the_broker_begins_with_the_books_open_trade_and_a_fall_meets_its_stop(prices):
    (prices / "data").mkdir()
    (prices / "data/live_config.json").write_text(json.dumps({"starting_balance": 10000, "live_account_since": "2031-01-01"}))
    c = sqlite3.connect(prices / "data" / "apex.db")
    c.execute("CREATE TABLE live_trades (id INTEGER, timestamp TEXT, ticker TEXT, alpaca_order_id TEXT, qty REAL, entry_price REAL, tp_price REAL, sl_price REAL, outcome TEXT, pnl REAL)")
    c.execute("CREATE TABLE stop_ratchet_log (id INTEGER, trade_id INTEGER, new_stop REAL)")
    c.executemany("INSERT INTO live_trades VALUES (?, '2031-04-20T15:00:00+00:00', ?, ?, 10, 100, 150, 80, ?, ?)", [(1, "AAPL", ORDER, "OPEN", None), (2, "MSFT", "x", "WIN", 50.0)])
    c.execute("INSERT INTO stop_ratchet_log VALUES (1, 1, 101.5)")
    c.commit()
    c.close()
    got = _in_the_world(prices, {"sessions": 1, "bend": {"0": {"move": -0.22, "over": 30}}}, f'''
T = lambda h, m: pd.Timestamp(W.SESSIONS[0], tz=W.NY) + pd.Timedelta(hours=h, minutes=m)
W.CLOCK.set(T(9, 31))
from pathlib import Path
W.take_over(Path("."))
import alpaca.trading.client as c, yfinance as yf, requests
broker = c.TradingClient()
before = [float(broker.get_account().cash), [(p.symbol, float(p.qty)) for p in broker.get_all_positions()], float(broker.get_order_by_id("{ORDER}").legs[1].stop_price)]
first = W.price("AAPL")
W.tick(T(9, 30), T(12, 30)); W.CLOCK.set(T(12, 30))
legs = {{x.order_type: (x.status, x.filled_avg_price) for x in broker.get_order_by_id("{ORDER}").legs}}
try: requests.get("https://example.org"); net = "answered"
except requests.exceptions.ConnectionError: net = "refused"
d = yf.download(["AAPL", "MSFT"], period="5d", group_by="ticker")
print(json.dumps([before, legs, W.price("AAPL") / first, len(broker.get_all_positions()), net, [len(d), list(d.columns.names), str(d.index[-1].date()) == str(W.SESSIONS[0])]]))
''')
    before, legs, fell, held, net, download = got
    assert before == [10000 + 50 - 1000, [["AAPL", 10.0]], 101.5]
    assert legs["stop"][0] == "filled" and float(legs["stop"][1]) <= 101.5 and legs["limit"][0] == "canceled" and held == 0
    assert fell == pytest.approx(0.78, abs=0.02) and net == "refused" and download == [5, ["Ticker", "Price"], True]


def test_the_rulings_catch_a_purchase_the_file_does_not_allow(tmp_path, monkeypatch):
    from backend import db
    from tests.book_cfg import demo_cfg, live_cfg
    from tests.rehearsal import rulings
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "data" / "apex.db")
    db.init_db()
    for book, cfg in (("demo", demo_cfg(max_position_size=0.15, starting_balance=10000)), ("live", live_cfg())):
        (tmp_path / f"data/{book}_config.json").write_text(json.dumps(cfg))

    def buy(ticker, amount, at):
        with sqlite3.connect(db.DB_PATH) as c:
            c.execute("INSERT INTO trades (timestamp, ticker, sector, action, price, shares, amount, outcome) VALUES (?, ?, 'Energy', 'BUY', 100, ?, ?, 'OPEN')", (at, ticker, amount / 100, amount))
            c.execute("INSERT INTO demo_gate_history (timestamp, ticker, sector, gate_decision, stop_code, l4_sentiment_score, l4_sentiment_conviction, l5_positioning_pass, l6_review_pass) "
                      "VALUES (?, ?, 'Energy', 'TRADE_EXECUTED', 'TRADE_EXECUTED', 0.6, 'high', 1, 1)", (at, ticker))
            c.execute("INSERT INTO review_answers (at, cycle, book, ticker, form, question, bought) VALUES (?, ?, 'demo', ?, '1', '', 1)", (at, at, ticker))
    buy("XOM", 1500, "2031-03-07T15:35:00+00:00")
    assert rulings.read(tmp_path, "2031-03-07")[1] == []
    buy("CVX", 2000, "2031-03-07T15:55:00+00:00")
    assert rulings.read(tmp_path, "2031-03-07")[1] == ["demo CVX 2031-03-07T15:55 took 23.5% of the cash"]
    buy("COP", 900, "2031-03-07T21:55:00+00:00")
    assert "demo COP 2031-03-07T21:55 bought outside the session" in rulings.read(tmp_path, "2031-03-07")[1]
