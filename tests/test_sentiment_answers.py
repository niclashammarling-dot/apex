"""backend/backtest/sentiment_answers_2026_12.py: a score that chooses is seen, and one dealt at random is not."""
import sqlite3

import numpy as np
import pandas as pd

import backend.backtest.sentiment_answers_2026_12 as sa


def _db(rows):
    con = sqlite3.connect(":memory:")
    for t in ("live_gate_history", "demo_gate_history"):
        con.execute(f"CREATE TABLE {t} (ticker, timestamp, l4_sentiment_score, l4_sentiment_conviction)")
    for table, *r in rows:
        con.execute(f"INSERT INTO {table} VALUES (?,?,?,?)", r)
    return con


def test_the_first_answer_of_the_day_counts_whichever_book_got_it():
    con = _db([("demo_gate_history", "HII", "2026-12-11T16:00", 0.7, "high"), ("live_gate_history", "HII", "2026-12-11T15:00", 0.2, "medium"),
               ("live_gate_history", "HII", "2026-12-14T15:00", 0.5, "high"), ("live_gate_history", "GD", "2026-12-11T15:00", None, None)])
    a = sa.answers(con)
    assert a[["ticker", "d", "score"]].values.tolist() == [["HII", "2026-12-11", 0.2], ["HII", "2026-12-14", 0.5]]


def _market(sessions=60, names=8, chooses=True):
    """Every day `names` answers; the names with a score over 0.3 go up a per cent a day where the score chooses."""
    days = [d.date().isoformat() for d in pd.bdate_range("2026-06-01", periods=sessions)]
    ticks = [f"N{k}" for k in range(names)]
    up = np.array([0.01 if k % 2 and chooses else 0.0 for k in range(names)])
    close = pd.DataFrame(100 * np.cumprod(1 + np.tile(up, (sessions, 1)), axis=0), index=days, columns=ticks)
    asked = pd.DataFrame([{"ticker": t, "d": d, "score": 0.7 if k % 2 else 0.1, "certainty": "high" if k % 2 else "medium"} for d in days for k, t in enumerate(ticks)])
    P = {"days": days, "tickers": ticks, "close": close}
    return asked, P, lambda P, pre, i, j, cfg: {"pnl": P["close"].iat[min(i + 5, sessions - 1), j] / P["close"].iat[i, j] - 1}


def test_a_score_that_chooses_is_seen_and_a_dealt_one_is_not():
    asked, P, sim = _market()
    m = sa.outcomes(asked, P, {}, {}, sim)
    assert len(m) == 55 * 8 and m.ten.isna().sum() == 5 * 8                                    # five sessions ahead are needed, ten where there are
    got = sa.read(m, np.random.default_rng(1), draws=50)
    first = got["trade"]["over demo's line"]
    assert first["of 100"] == 100 and 5 < first["figure"] < 7                                 # 5.1 points up, 4/7 and 3/7 of it in the day's others
    assert got["groups"]["over 0.6"]["n"] == got["groups"]["to 0.1"]["n"] == 220
    c = sa.control(m, np.random.default_rng(2), rounds=40)
    assert abs(c["dealt scores, mean"]) < 1 and c["dealt scores as high as the real one, of 100"] == 0
    assert sa.between_names(asked)["share"] == 1.0 and sa.between_names(asked)["by chance"] < 0.02


def test_a_day_with_one_answer_says_nothing():
    asked, P, sim = _market()
    m = sa.outcomes(asked[(asked.d != asked.d.iloc[0]) | (asked.ticker == "N1")], P, {}, {}, sim)
    alone = m[m.d == asked.d.iloc[0]]
    assert len(alone) == 1 and alone.trade.isna().all()


def test_the_run_writes_its_result_with_its_producer(monkeypatch, tmp_path, capsys):
    import backend.backtest.ladder_2026_10 as ld
    import backend.backtest.rejected_candidates_2026_10 as rc
    asked, P, sim = _market(sessions=20, names=4)
    monkeypatch.setattr(rc, "dated_window", lambda end: {"end": end})
    monkeypatch.setattr(ld, "panels", lambda pre: P)
    monkeypatch.setattr(ld, "_simulate", sim)
    kept = {}
    monkeypatch.setattr(sa.archive, "write", lambda path, result, **k: kept.update(result=result, **k))
    db = tmp_path / "a.db"
    con = sqlite3.connect(db)
    for t in ("live_gate_history", "demo_gate_history"):
        con.execute(f"CREATE TABLE {t} (ticker, timestamp, l4_sentiment_score, l4_sentiment_conviction)")
    con.executemany("INSERT INTO live_gate_history VALUES (?,?,?,?)", [(r.ticker, r.d + "T15:00", r.score, r.certainty) for r in asked.itertuples()])
    con.commit()
    con.close()
    assert sa.main([str(tmp_path / "o.json"), "--db", str(db), "--draws", "20"]) == 0
    assert kept["why"] == sa.WHY and kept["result"]["asked"] == 80 and "over demo's line" in capsys.readouterr().out
