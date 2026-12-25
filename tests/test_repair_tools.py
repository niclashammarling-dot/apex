"""The tools somebody runs by hand to put a stored series right, run whole on a copy (2026-12-25, their first tests).

Three checks send their reader to scripts/replay_eod_regime.py and CHECK 89 to scripts/backfill_entry_fills.py, on the day something is
already wrong; neither had been run in a test. A repair is a measurement: each is tried first without writing, and then for real."""
import json
import sqlite3
import sys

import pytest

import backend.db as db

DAYS = ("2026-12-21", "2026-12-22", "2026-12-23")


# ── the regime's daily series ────────────────────────────────────────────────

@pytest.fixture
def series(tmp_path, monkeypatch):
    """Three days of two sectors, the last two wrong, in a database of the test's own; the replay's day writes 0.7 and 0.3."""
    import backend.regime.regime_bayes as rb
    import backend.scheduler as sched
    prod = tmp_path / "prod.db"
    monkeypatch.setattr(db, "DB_PATH", prod)
    db.init_db()
    con = sqlite3.connect(prod)
    for d in DAYS:
        for s, p in (("Energy", 0.6 if d == DAYS[0] else 0.9), ("Technology", 0.4)):
            con.execute("INSERT INTO sector_posterior_history (date, sector, posterior, written_at) VALUES (?, ?, ?, 'x')", (d, s, p))
    con.execute("INSERT INTO sector_posteriors (sector, posterior, updated_at) VALUES ('Energy', 0.9, 'x')")
    con.commit()
    con.close()
    trace, cache = tmp_path / "trace.jsonl", tmp_path / "cache.json"
    row = {"date": DAYS[0], "aggregate_score": 0.6, "adjusted_score": 0.5, "posterior": 0.6}
    trace.write_text("\n".join(json.dumps(r) for r in ({**row, "sector": "Technology", "rank": 2, "allocation": 0.0}, {**row, "sector": "Energy", "rank": 1, "allocation": 0.3},
                                                        {**row, "sector": "Energy", "rank": 1, "allocation": 0.4}, {**row, "date": DAYS[1], "sector": "Energy", "rank": 1, "allocation": 1.0})))
    cache.write_text('{"date": "2026-12-23"}')
    monkeypatch.setattr(rb, "RESULT_CACHE_PATH", cache)
    monkeypatch.setattr(rb, "SIGNAL_TRACE_PATH", trace)
    monkeypatch.setattr(sched, "EOD_REPLAY_LOCK", tmp_path / "lock")
    monkeypatch.setattr(sched, "_regime_bayes", "the serving state")
    seen = []

    def day(as_of):
        assert sched.EOD_REPLAY_LOCK.exists() and sched._regime_bayes is None                  # held against the backend's own catch-up; no old state in memory
        c = sqlite3.connect(db.DB_PATH)
        start = dict(c.execute("SELECT sector, posterior FROM sector_posteriors").fetchall())
        seen.append((as_of.isoformat(), start))
        c.executemany("INSERT INTO sector_posterior_history (date, sector, posterior, written_at) VALUES (?, ?, ?, 'new')", [(as_of.isoformat(), "Energy", 0.7), (as_of.isoformat(), "Technology", 0.3)])
        c.commit()
        c.close()
    monkeypatch.setattr(sched, "run_eod_regime", day)

    def run(*more):
        from scripts import replay_eod_regime as tool
        monkeypatch.setattr(sys, "argv", ["replay", "--from", DAYS[1], "--to", DAYS[2], "--workdir", str(tmp_path / "work"), *more])
        try:
            tool.main()
        finally:
            tool._release_lock()
    return type("Series", (), {"run": staticmethod(run), "seen": seen, "prod": prod, "cache": cache, "trace": trace, "lock": sched.EOD_REPLAY_LOCK})


def _rows(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT date, posterior FROM sector_posterior_history WHERE sector = 'Energy' ORDER BY date").fetchall()
    finally:
        con.close()


def test_a_wrong_stretch_is_replayed_on_a_copy_first(series, capsys):
    before = _rows(series.prod)
    series.run()
    said = capsys.readouterr().out
    assert _rows(series.prod) == before and json.loads(series.cache.read_text()) == {"date": "2026-12-23"}         # production is not touched
    assert [d for d, _ in series.seen] == list(DAYS[1:]) and series.seen[0][1] == {"Energy": 0.6, "Technology": 0.4}    # from the last clean day's own state
    assert "DRY RUN" in said and "max 0.2000" in said and "lost: []" in said and not series.lock.exists()


def test_applied_it_writes_the_series_and_the_leaders_state(series, capsys):
    series.run("--apply")
    assert _rows(series.prod) == [(DAYS[0], 0.6), (DAYS[1], 0.7), (DAYS[2], 0.7)]
    c = json.loads(series.cache.read_text())
    assert (c["date"], c["leader"], c["qualifiers"], c["allocation"]) == (DAYS[0], "Energy", ["Energy"], {"Energy": 0.4, "Technology": 0.0})    # the day's last row a sector
    assert "APPLIED" in capsys.readouterr().out


def test_without_a_clean_day_or_its_trace_it_stops_before_it_deletes(series, monkeypatch):
    before = _rows(series.prod)
    series.trace.write_text("")
    with pytest.raises(SystemExit, match="no trace rows for 2026-12-21"):
        series.run("--apply")
    assert _rows(series.prod) == before and not series.lock.exists()


# ── the fills of the live book ───────────────────────────────────────────────

@pytest.fixture
def book(tmp_path, monkeypatch):
    from backend.brokers import alpaca
    path = tmp_path / "copy.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    con = sqlite3.connect(path)
    for r in ((1, "A", "o1", 100.0, 2.0, "OPEN", None, None, None), (2, "B", "o2", 50.0, 4.0, "WIN", 55.0, 20.0, "2026-09-23T13:31:03+00:00"),
              (3, "C", "o3", 10.0, 9.0, "OPEN", None, None, None), (4, "D", "gone", 10.0, 1.0, "OPEN", None, None, None)):
        con.execute("INSERT INTO live_trades (id, timestamp, ticker, sector, alpaca_order_id, entry_price, qty, outcome, exit_price, pnl, exited_at) "
                    "VALUES (?, '2026-09-20T14:00:00+00:00', ?, 'Energy', ?, ?, ?, ?, ?, ?, ?)", r)
    con.commit()
    con.close()

    def fill(ticker, side, order, qty, price, at):
        return {"ticker": ticker, "side": side, "order_id": order, "qty": qty, "price": price, "filled_at": at}
    monkeypatch.setattr(alpaca, "get_activities", lambda kind, after: [
        fill("A", "buy", "o1", 1.0, 100.2, "2026-09-20T14:00:01Z"), fill("A", "buy", "o1", 1.0, 100.4, "2026-09-20T14:00:02Z"),
        fill("B", "buy", "o2", 4.0, 56.0, "2026-09-20T14:00:01Z"), fill("C", "buy", "o3", 5.0, 10.0, "2026-09-20T14:00:01Z"),
        fill("B", "sell", "s2", 2.0, 55.0, "2026-09-23T13:31:03Z"), fill("B", "sell", "s2", 2.0, 54.0, "2026-09-23T13:31:09Z")])

    def rows():
        con = sqlite3.connect(path)
        try:
            return {r[0]: r[1:] for r in con.execute("SELECT id, entry_price, exit_price, pnl, outcome FROM live_trades")}
        finally:
            con.close()
    return type("Book", (), {"path": path, "rows": staticmethod(rows)})


def test_the_entries_take_their_orders_fill_and_a_short_one_is_left(book, capsys):
    from scripts import backfill_entry_fills as tool
    before = book.rows()
    assert tool.main(["--db", str(book.path)]) == 0 and book.rows() == before
    said = capsys.readouterr().out
    assert "SKIP id=3 C" in said and "fills sum to 5, row qty 9" in said and "no buy fill on this order id" in said and "WIN -> LOSS" in said
    assert tool.main(["--db", str(book.path), "--apply", "--ids", "1,2"]) == 0
    after = book.rows()
    assert after[1][0] == pytest.approx(100.3) and (after[2][0], after[2][2], after[2][3]) == (56.0, -4.0, "LOSS") and after[3] == before[3]
    assert len(list(book.path.parent.glob("entry_fill_backfill_*.json"))) >= 1
    assert tool.main(["--db", str(book.path.parent / "none.db")]) == 2


def test_an_exit_booked_at_one_slice_takes_the_whole_orders_price(book, capsys):
    from scripts import backfill_entry_fills as tool
    assert tool.main(["--db", str(book.path), "--exits"]) == 0 and book.rows()[2][1] == 55.0
    assert tool.main(["--db", str(book.path), "--exits", "--apply"]) == 0
    assert book.rows()[2][1:3] == (54.5, 18.0) and "1 to correct" in capsys.readouterr().out


def test_production_is_refused_while_a_backend_serves(monkeypatch, tmp_path, capsys):
    from scripts import backfill_entry_fills as tool
    (tmp_path / "data").mkdir()
    (tmp_path / "data/apex.db").write_text("")
    monkeypatch.setattr(tool, "REPO", tmp_path)

    class Busy:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def settimeout(self, s):
            pass

        def connect_ex(self, where):
            return 0
    monkeypatch.setattr(tool.socket, "socket", Busy)
    assert tool.main(["--db", str(tmp_path / "data/apex.db"), "--apply"]) == 1 and "refusing" in capsys.readouterr().out


# ── rows copied from production into the tests ───────────────────────────────

def test_the_copied_rows_are_compared_module_by_module(tmp_path, monkeypatch, capsys):
    from scripts import fixture_provenance as fp
    assert "tests.test_history_classify" in fp._modules()
    path = tmp_path / "x.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (id INTEGER, v TEXT)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [(1, "a"), (2, "b")])
    con.commit()
    con.close()
    mod = type(sys)("planted")
    mod.PRODUCTION_ROWS, mod.IGNORED_IDS = [("t", {"id": 1, "v": "a"}), ("t", {"id": 2, "v": "x"})], {("t", 2): "made up"}
    monkeypatch.setattr(fp, "_modules", lambda: ["planted"])
    monkeypatch.setitem(sys.modules, "planted", mod)
    assert fp.main(["--db", str(path)]) == 0 and "SKIP planted t 2: made up" in capsys.readouterr().out
    mod.IGNORED_IDS = {}
    assert fp.main(["--db", str(path)]) == 1
    monkeypatch.setattr(fp, "_modules", list)
    assert fp.main(["--db", str(path)]) == 2                                                    # nothing compared is not a pass
