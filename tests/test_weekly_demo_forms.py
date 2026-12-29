"""The weekly mail never gives one rate for demo's trades bought before and after its new form (Niclas 2026-12-29)."""
import backend.db as db
from backend import weekly_report as wr
from backend.cockpit import SERIES

WEEK = ("2026-12-28T00:00:00+00:00", "2027-01-04T00:00:00+00:00")


def _trade(c, ticker, bought, sold, outcome, pnl):
    c.execute("INSERT INTO trades (timestamp, ticker, sector, action, outcome, pnl, amount, exited_at) VALUES (?,?,?,?,?,?,?,?)",
              (bought, ticker, "Technology", "BUY", outcome, pnl, 100.0, sold))


def _week(tmp_path, monkeypatch, rows):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "apex.db")
    db.init_db()
    c = db.get_db()
    for r in rows:
        _trade(c, *r)
    c.commit(); c.close()
    return wr._closed_summary("demo", *WEEK)


def test_a_trade_on_each_side_of_the_day_stands_in_its_own_form(tmp_path, monkeypatch):
    got = _week(tmp_path, monkeypatch, [("OLD", "2026-12-11T15:00:00+00:00", "2026-12-30T15:00:00+00:00", "LOSS", -8.0),
                                        ("NEW", "2026-12-28T15:00:00+00:00", "2026-12-31T15:00:00+00:00", "WIN", 6.0),
                                        ("LATE", "2026-12-29T15:00:00+00:00", "2027-01-05T15:00:00+00:00", "WIN", 6.0)])
    assert got["forms"] == {"new": {"closed": 1, "wins": 1, "a_trade": 0.06}, "before": {"closed": 1, "wins": 0, "a_trade": -0.08}}
    assert (got["closed_total"], got["wins"], got["losses"], got["realized_pnl"]) == (2, 1, 1, -2.0)           # the money is one account's
    rate = wr._by_form(got, lambda f: wr._pct(f["wins"] / f["closed"] if f["closed"] else None))
    assert rate == f"100.0% bought from {SERIES['since']} · 0.0% bought before {SERIES['since']}" and "50" not in rate
    assert wr._series_text(WEEK[1]) == "1 closed, 100% won, +6.0% a trade; the tests gave 67% and +0.7% a trade"       # LATE was sold after the week
    live = {"closed_total": 3, "wins": 2}
    none = {"forms": {k: {"closed": 0, "wins": 0} for k in ("new", "before")}}
    before, new = wr._won_rows(got, live, {**none, "forms": {**none["forms"], "before": {"closed": 10, "wins": 6}}}, {"n": 5, "wins": 4})
    assert before == (f"Won / closed, demo's bought before {SERIES['since']}", "0/1 (0%)", "6/10 (60%)", "2/3 (67%)", "4/5 (80%)")
    assert new == (f"Won / closed, demo's bought from {SERIES['since']}", "1/1 (100%)", "0/0", "", "")


def test_a_week_with_nothing_closed_says_so_and_one_before_the_series_has_no_line(tmp_path, monkeypatch):
    got = _week(tmp_path, monkeypatch, [])
    assert wr._by_form(got, wr._won_lost) == "0W / 0L"
    assert wr._series_text(WEEK[1]) == "none closed yet; the tests gave 67% and +0.7% a trade" and wr._series_text(WEEK[0][:10]) is None
    assert "forms" not in wr._closed_summary("live", *WEEK)


def test_a_trade_sold_on_time_in_profit_counts_as_won(tmp_path, monkeypatch):
    got = _week(tmp_path, monkeypatch, [("UP", "2026-12-28T15:00:00+00:00", "2026-12-31T15:00:00+00:00", "EXPIRED", 1.0),
                                        ("DOWN", "2026-12-28T15:00:00+00:00", "2026-12-31T15:00:00+00:00", "EXPIRED", -1.0)])
    assert (got["wins"], got["losses"], got["forms"]["new"]["wins"]) == (1, 1, 1)
