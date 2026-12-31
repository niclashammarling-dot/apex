"""backend/demo_watch.py: demo sells as its test does, and each change in demo's list does what was to be counted (2026-12-27, R223 a)."""
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from backend import demo_watch as dw

SINCE = "2026-12-28"
BOUGHT = "2026-12-28T15:02:00+00:00"                    # 10:02 in New York
NIGHT = datetime(2027, 1, 5, 11, 0, tzinfo=UTC)


def day(d: str, *closes: float, at: str = "09:30") -> list[dict]:
    """Five-minute bars of a day, as Alpaca gives them, one a close; each opens where the last one closed."""
    t0, out, before = datetime.fromisoformat(f"{d}T{at}:00-05:00"), [], closes[0]
    for i, c in enumerate(closes):
        out.append({"t": (t0 + timedelta(minutes=5 * i)).astimezone(UTC).isoformat().replace("+00:00", "Z"), "o": before, "h": max(before, c), "l": min(before, c), "c": c})
        before = c
    return out


class Source:
    """The client that answers with `bars`, or raises."""
    def __init__(self, bars): self.bars, self.asked = bars, []
    def get_stock_bars(self, q):
        self.asked.append(q)
        if isinstance(self.bars, Exception):
            raise self.bars
        return {q.symbol_or_symbols: self.bars}


@pytest.fixture
def book(tmp_path):
    """add(**trade) puts a trade in demo's table; the connection is `book.conn`."""
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.execute("CREATE TABLE trades (id INTEGER PRIMARY KEY, ticker, sector, timestamp, price REAL, amount REAL, price_exit REAL, exited_at, exit_reason, outcome, pnl, added_to)")
    conn.execute("CREATE TABLE live_trades (id INTEGER PRIMARY KEY, timestamp)")
    conn.execute("CREATE TABLE live_gate_history (timestamp, stop_code)")
    conn.execute("CREATE TABLE demo_gate_history (timestamp, ticker, sector, signal_score, l4_sentiment_score, gate_decision, l3_score_place, l5_positioning_checks)")

    class Book:
        def __init__(self): self.conn, self.kept = conn, tmp_path / "logs/kept.json"
        def add(self, **t):
            row = {"ticker": "AAA", "sector": "Energy", "timestamp": BOUGHT, "price": 100.0, "amount": 500.0, "price_exit": None, "exited_at": None, "exit_reason": None, "added_to": None, **t}
            conn.execute(f"INSERT INTO trades ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
    return Book()


def test_the_tested_exits_are_what_demo_s_file_holds_but_for_what_he_has_changed_by_hand():
    """Written out in demo_watch, so that a wrong number in the file is seen as trades apart. A change with a test behind it is brought along
    there; one made by hand in the settings stands in demo's list as his word, and then the night tells that demo is not what was tested."""
    demo = json.loads((dw.ROOT / "data/demo_config.json").read_text(encoding="utf-8"))
    listed = json.loads(dw.LIST.read_text(encoding="utf-8"))["differences"]
    other = {k for k, v in dw.TESTED.items() if demo[k] != v}
    assert other <= {k for k, row in listed.items() if row.get("why", "").startswith("By hand ")}


@pytest.mark.parametrize("closes, reason, result", [
    ((101, 103, 107), "TP", 0.06), ((99, 95, 91), "SL", -0.08 * 1 - 0.0002 * 0.92), ((102, 104.5, 104.4, 103), "TSL", None)])
def test_the_test_sells_at_its_target_its_stop_and_its_lock(closes, reason, result):
    from backend.backtest.path_exits import regular
    got = dw.by_the_test(regular(day("2026-12-29", *closes)), datetime.fromisoformat(BOUGHT), 100.0, date(2027, 1, 4))
    assert got["reason"] == reason and (result is None or got["result"] == pytest.approx(result, abs=1e-6))
    assert reason != "TSL" or got["result"] == pytest.approx(1.045 * 0.99 * 0.9998 - 1, abs=1e-6)


def test_bars_before_the_purchase_do_not_count_and_a_trade_may_still_be_held():
    from backend.backtest.path_exits import regular
    before = regular(day("2026-12-28", 100, 107, 100))                                   # 09:30 to 09:40: over the target before it was bought
    after = regular(day("2026-12-29", 101, 102))
    bought = datetime.fromisoformat(BOUGHT)
    assert dw.by_the_test(before + after, bought, 100.0, date(2027, 1, 4)) is None
    last = "2027-02-03"                                                                   # the 25th session after 12-28
    held = after + regular(day(last, 103, 102.5, at="15:50"))
    assert dw.by_the_test(held, bought, 100.0, date(2027, 2, 2)) is None                  # its last session is not over
    assert dw.by_the_test(held, bought, 100.0, date(2027, 2, 3)) == {"reason": "TIME", "result": pytest.approx(0.025), "at": f"{last} 15:55"}


def _walk(closes_by_day: dict, answered: list[str], since: str | None, seen_to: date):
    from backend.backtest.path_exits import regular
    bars = [b for d, closes in closes_by_day.items() for b in regular(day(d, *closes))]
    trade = {"timestamp": BOUGHT}
    return dw.by_the_test(bars, datetime.fromisoformat(BOUGHT), 100.0, seen_to, dw.held_past(trade, answered, since and date.fromisoformat(since)))


def test_a_trade_its_report_holds_is_sold_when_the_time_is_out_and_not_at_its_own_exit():
    """Without this the night would tell that demo sells otherwise than its test from the day the hold goes in (R241 a; 2026-12-29)."""
    path = {"2026-12-29": (101, 107), "2027-01-15": (107, 104), "2027-01-28": (104, 110), "2027-01-29": (110, 120)}
    held, on = ["2026-12-29"], "2026-12-28"                                # answered 12-29; the 20th session after it is 01-28
    got = _walk(path, held, on, date(2027, 1, 29))
    assert (got["reason"], got["at"][:10], round(got["result"], 4)) == ("TP", "2027-01-28", 0.10)
    assert _walk(path, held, on, date(2027, 1, 27)) is None                                   # the test still holds it
    for answered, since in (([], on), (held, None), (held, "2027-01-12"), (["2026-12-28"], on), (["2027-01-04"], on)):
        own = _walk(path, answered, since, date(2027, 1, 29))              # no report, not gone in yet, answered on the day it was bought, or later than the exit
        assert (own["reason"], own["at"][:10], round(own["result"], 4)) == ("TP", "2026-12-29", 0.06), (answered, since)


def test_the_stop_loss_sells_a_held_trade_and_a_report_on_the_way_holds_it_further():
    path = {"2026-12-29": (101, 107), "2027-01-15": (107, 91), "2027-01-28": (95, 96)}
    got = _walk(path, ["2026-12-29"], "2026-12-28", date(2027, 1, 29))
    assert (got["reason"], got["at"][:10]) == ("SL", "2027-01-15")
    until = dw.held_past({"timestamp": BOUGHT}, ["2026-12-29", "2027-01-20"], date(2026, 12, 28))
    from backend.market_calendar import session_after
    assert until(date(2026, 12, 29)) == session_after(date(2027, 1, 20), dw.HELD)


def test_the_hold_is_the_one_demo_s_list_says_and_the_night_reads_it_from_there(book):
    listed = json.loads(dw.LIST.read_text(encoding="utf-8"))
    said = [r["demo"] for r in listed["next"] if r["key"] == dw.HOLD] + [r["demo"] for k, r in listed["differences"].items() if k == dw.HOLD]
    assert set(said) <= {dw.HELD}                                         # out of the list since 2026-12-30 (R257 a); the day it is back, the night walks by the same number
    book.conn.execute("CREATE TABLE company_reports (ticker, answered_on)")
    book.conn.execute("INSERT INTO company_reports VALUES ('AAA', '2026-12-29')")
    book.add(price_exit=106.0, exited_at="2026-12-29T14:40:00+00:00", exit_reason="TP")
    source, night = Source(day("2026-12-29", 101, 107)), datetime(2027, 1, 5, 11, 0, tzinfo=UTC)
    into = {"differences": {dw.HOLD: {"since": "demo 2026-12-28"}}}
    assert dw.sold_again(book.conn, SINCE, night, source, book.kept, {"differences": {}})["still_held"] == 0
    book.kept.unlink()
    assert dw.sold_again(book.conn, SINCE, night, source, book.kept, into)["still_held"] == 1          # demo sold what the test still holds


def test_the_held_trades_are_counted_with_what_the_waiting_gave(book):
    for col in ("exit_due", "exit_due_at", "exit_due_price REAL"):
        book.conn.execute(f"ALTER TABLE trades ADD COLUMN {col}")
    came = {"exit_due": "TP", "exit_due_at": "2027-01-13T15:00:00+00:00", "exit_due_price": 106.0}
    book.add(**came, price_exit=111.3, exited_at="2027-02-01T20:55:00+00:00", exit_reason="TP")
    book.add(**came)
    book.add(price_exit=92.0, exited_at="2027-01-14T15:00:00+00:00", exit_reason="SL")
    book.add(price_exit=106.0, exited_at="2027-01-05T15:00:00+00:00", exit_reason="TP")                # before the hold went in
    got = seen(book, dw.HOLD, 0, 20, "demo 2027-01-12")
    assert got["words"] == "2 of 3 trades held past their own exit by a report, 1 sold since at +5.0% on average against the price when it came"


def test_a_trade_is_apart_by_its_reason_or_by_more_than_the_bar():
    t = {"id": 1, "ticker": "AAA", "timestamp": BOUGHT, "price": 100.0, "price_exit": 106.5, "exited_at": "2026-12-29T16:00:00+00:00", "exit_reason": "TP"}
    test = {"reason": "TP", "result": 0.06, "at": "2026-12-29 10:55"}
    assert dw.compare(t, test)["apart"] is False and dw.compare({**t, "price_exit": 106.8}, test)["apart"] is True
    assert dw.compare(t, {**test, "reason": "TSL"})["apart"] is True and dw.compare(t, None)["apart"] is None


def test_what_is_settled_is_asked_for_once_and_a_silent_source_is_asked_again(book):
    book.add(price_exit=106.0, exited_at="2026-12-29T15:00:00+00:00", exit_reason="TP")
    broken = Source(OSError("no line"))
    r = dw.sold_again(book.conn, SINCE, NIGHT, broken, book.kept)
    assert r["closed"] == 1 and r["unread"] == [{"ticker": "AAA", "why": "OSError: no line"}] and r["apart"] == []
    assert dw.sold_again(book.conn, SINCE, NIGHT, Source([]), book.kept)["unread"][0]["why"] == "no prices"
    source = Source(day("2026-12-29", 101, 103, 107))
    for _ in range(2):
        r = dw.sold_again(book.conn, SINCE, NIGHT, source, book.kept)
    assert len(source.asked) == 1 and (r["closed"], r["apart"], r["unread"], r["wrong"]) == (1, [], [], False)
    assert source.asked[0].start == datetime.fromisoformat(BOUGHT).replace(tzinfo=None)


def test_a_trade_the_test_still_holds_is_asked_about_again(book):
    book.add(price_exit=99.0, exited_at="2026-12-29T15:00:00+00:00", exit_reason="TSL")
    assert dw.sold_again(book.conn, SINCE, NIGHT, Source(day("2026-12-29", 101, 102)), book.kept)["still_held"] == 1
    later = Source(day("2026-12-29", 101, 102) + day("2027-01-04", 107, 107))
    r = dw.sold_again(book.conn, SINCE, NIGHT, later, book.kept)
    assert len(later.asked) == 1 and dw.said(r["apart"][0]) == ("AAA bought 2026-12-28: demo sold by TSL at -1.0 % on 12-29 10:00, the test by TP at +7.0 % on 01-04 09:30")


def test_the_page_shows_what_the_night_has_read_and_fetches_nothing(book):
    assert dw.page(book.conn, SINCE, book.kept) is None
    book.add(price_exit=106.0, exited_at="2026-12-29T15:00:00+00:00", exit_reason="TP")
    assert dw.page(book.conn, SINCE, book.kept)["unread"] == [{"ticker": "AAA", "why": "waits for the night"}]
    dw.sold_again(book.conn, SINCE, NIGHT, Source(day("2026-12-29", 101, 103, 107)), book.kept)
    book.add(price_exit=92.0, exited_at="2026-12-30T15:00:00+00:00", exit_reason="SL")
    assert [(p["closed"], len(p["unread"])) for p in [dw.page(book.conn, SINCE, book.kept)]] == [(2, 1)]


def test_the_last_twenty_are_read_and_seven_apart_are_too_many():
    row = lambda i, apart: {"id": i, "ticker": f"T{i}", "apart": apart}
    many = [row(i, True) for i in range(5)] + [row(i, i < 11) for i in range(5, 25)]
    r = dw.summary(many, SINCE)
    assert (r["closed"], len(r["apart"]), r["wrong"]) == (25, 6, False)
    assert dw.summary([row(i, i < 7) for i in range(20)], SINCE)["wrong"] is True


# ── each change counted ───────────────────────────────────────────────────────

def test_every_change_in_the_list_and_every_one_that_waits_has_its_counter():
    listed = json.loads(dw.LIST.read_text(encoding="utf-8"))
    keys = {k for k, v in listed["differences"].items() if v.get("counts")} | {r["key"] for r in listed["next"]}
    assert keys and keys - set(dw.COUNTERS) == set(), "a change goes in with its way to be counted (backend/demo_watch.py COUNTERS)"


def row(live, demo, since="demo 2026-12-26"):
    return {"live": live, "demo": demo, "since": since, "why": "w", "counts": "c", "out": "a read"}


def seen(book, key, live, demo, since="demo 2026-12-26"):
    return dw.changes(book.conn, SINCE, {"differences": {key: row(live, demo, since)}})[0]


def test_a_purchase_over_live_s_cap_and_one_in_an_opened_sector_are_counted(book, monkeypatch):
    monkeypatch.setattr("backend.demo_config.starting_balance", lambda: 10_000.0)
    book.add(amount=2000.0)
    book.add(ticker="BBB", amount=1500.0, timestamp="2026-12-29T15:00:00+00:00")
    book.add(ticker="CCC", sector="Utilities", amount=500.0, timestamp="2026-12-30T15:00:00+00:00")
    assert seen(book, "l2_risk_sector_cap_max", 0.3, 0.5)["words"] == "1 of 3 purchases took a sector over live's 30%"
    assert seen(book, "sectors_opened", [], ["ConsumerStaples", "Utilities"])["words"] == "1 of 3 purchases in ConsumerStaples and Utilities"


def test_a_change_is_counted_from_the_day_it_went_in_and_told_when_it_had_its_chances(book):
    for i in range(12):
        book.conn.execute("INSERT INTO demo_gate_history VALUES (?, ?, 'Energy', 0.5, NULL, 'TRADE_EXECUTED', 1, ?)",
                          (f"2027-01-{4 + i:02d}T15:00:00+00:00", f"T{i}", json.dumps({"recorded_only": True, "relative_strength": {"pass": True}, "volume_accumulation": {"pass": False}})))
    got = seen(book, "l5_positioning_leading_price", True, False)
    assert got["words"] == "0 of 12 purchases that the price checks would have stopped" and got["never"] is True and got["out"] == "a read"
    assert seen(book, "l5_positioning_leading_price", True, False, "demo 2027-01-10")["never"] is False          # six chances of the ten it is given
    book.conn.execute("INSERT INTO demo_gate_history VALUES ('2027-01-20T15:00:00+00:00', 'X', 'Energy', 0.5, NULL, 'TRADE_EXECUTED', 1, ?)",
                      (json.dumps({"recorded_only": True, "relative_strength": {"pass": False}, "volume_accumulation": {"pass": False}}),))
    assert seen(book, "l5_positioning_leading_price", True, False)["never"] is False


def test_the_other_counts_read_the_rows_they_name(book, monkeypatch):
    class Today(datetime):
        @classmethod
        def now(cls, tz=None): return datetime(2027, 1, 5, 12, 0, tzinfo=UTC).astimezone(tz)
    monkeypatch.setattr(dw, "datetime", Today)
    monkeypatch.setattr("backend.db.get_ticker_thresholds", lambda: {"Energy": 0.6})
    monkeypatch.setattr("backend.demo_config.get_demo_exit_config", lambda: {"l3_score_threshold_min": 0.6})
    monkeypatch.setattr("backend.data.two_sources.came", lambda: {"scored": 99, "asked": 100, "sessions": 5})
    monkeypatch.setattr("backend.ticker_config.index_names", lambda: {"Energy": ["BBB", "CCC"]})
    book.add()
    book.add(ticker="BBB", added_to=1, timestamp="2026-12-29T15:00:00+00:00")
    book.conn.execute("INSERT INTO live_trades (timestamp) VALUES ('2026-12-29T15:00:00+00:00')")
    book.conn.execute("INSERT INTO live_gate_history VALUES ('2026-12-29T15:00:00+00:00', 'FILTERED_L1_ELIGIBILITY_MARKET_TREND')")
    for s, score, place in ((0.25, 0.5, 3), (0.4, 0.7, 1)):
        book.conn.execute("INSERT INTO demo_gate_history VALUES ('2026-12-29T15:00:00+00:00', ?, 'Energy', ?, ?, 'TRADE_EXECUTED', ?, '{}')", (f"T{place}", score, s, place))
    words = {k: seen(book, k, live, demo)["words"] for k, live, demo in (
        ("l2_risk_max_positions_count", 1, 14), ("l4_sentiment_grok_min", 0.1, 0.3), ("l1_eligibility_regime_on", True, False), ("l1_eligibility_market_trend_size", 0, 0.5),
        ("l1_eligibility_position_open_count", 1, 2), ("l3_score_threshold_on", True, False), ("names_added_count", 0, 78))}
    assert words == {
        "l2_risk_max_positions_count": "more than live's 1 names on 5 of 6 days, 2 on the last",
        "l4_sentiment_grok_min": "1 of 2 judged fell between live's 0.1 and demo's 0.3",
        "l1_eligibility_regime_on": "demo has bought 2, live 1",
        "l1_eligibility_market_trend_size": "1 purchases at half size on 1 days with SPY under its average",
        "l1_eligibility_position_open_count": "1 bought once more in 6 sessions",
        "l3_score_threshold_on": "1 of 2 purchases from under the old bar",
        "names_added_count": "1 of 2 purchases were of added names, 99 of 100 of their prices came over 5 session(s)"}


def test_names_whose_prices_come_and_that_are_never_bought_have_not_acted(book, monkeypatch):
    """Until 2026-12-31 the prices were what was counted: a longer list that never led to a purchase would have read as at work."""
    monkeypatch.setattr("backend.data.two_sources.came", lambda: {"scored": 100, "asked": 100, "sessions": 5})
    monkeypatch.setattr("backend.ticker_config.index_names", lambda: {"Energy": ["CCC"]})
    for k in range(9):
        book.add(timestamp=f"2026-12-29T15:0{k}:00+00:00")
    assert seen(book, "names_added_count", 0, 78)["never"] is False                                    # nine purchases say nothing yet
    book.add(timestamp="2026-12-29T15:30:00+00:00")
    assert seen(book, "names_added_count", 0, 78)["never"] is True
    book.add(ticker="CCC", timestamp="2026-12-29T15:40:00+00:00")
    assert seen(book, "names_added_count", 0, 78)["never"] is False


def test_a_change_by_hand_says_nothing_to_count_and_is_left_alone(book):
    listed = {"differences": {"max_position_size": {"live": 0.1, "demo": 0.2, "since": "demo 2027-01-02", "why": "By hand", "answer": "his word", "out": "his word"}}}
    assert dw.changes(book.conn, SINCE, listed) == []


# ── the night ─────────────────────────────────────────────────────────────────

def test_the_check_tells_of_too_many_apart_and_of_a_change_that_never_acted(monkeypatch):
    from audit import _audit_core as core
    from audit import checks_data as cd
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "idle", [])
    one = {"id": 1, "ticker": "AAA", "bought": BOUGHT, "sold": "2027-01-04T15:00:00+00:00", "reason": "SL", "result": -0.11, "test": {"reason": "SL", "result": -0.08, "at": "2026-12-30 10:00"}, "apart": True}
    said = lambda sold, changes=(), today=date(2027, 1, 5): (core.findings.clear(), cd.check119(sold=sold, changes=list(changes), since=SINCE, today=today), [(f[2], f[4]) for f in core.findings])[2]
    calm = {"since": SINCE, "of": 20, "may_be_apart": 6, "closed": 3, "apart": [one], "still_held": 0, "unread": [], "wrong": False}
    assert [s for s, _ in said(calm)] == ["INFO"] and "demo sold by SL at -11.0 %" in said(calm)[0][1]
    assert said(calm, today=date(2027, 1, 20)) == []                                                   # a week is enough: one Monday has read it
    many = said({**calm, "closed": 20, "apart": [one] * 7, "wrong": True})
    assert [s for s, _ in many] == ["WARNING", "INFO"] and "7 of the last 20" in many[0][1] and "reading before live may follow is due" in many[1][1]
    never = said({**calm, "apart": [], "unread": [{"ticker": "BBB", "why": "no prices"}]}, [{"key": "sectors_opened", "words": "0 of 60", "never": True, "out": "his word"},
                                                                                             {"key": "x", "words": "1 of 2", "never": False, "out": "o"}])
    assert [s for s, _ in never] == ["WARNING", "WARNING"] and "BBB" in never[0][1] and "sectors_opened has never acted: 0 of 60. Out by: his word" in never[1][1]


def test_the_check_reads_the_database_by_itself_and_before_the_first_trade_there_is_nothing_to_judge(book, monkeypatch):
    from audit import _audit_core as core
    from audit import checks_data as cd
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "idle", [])
    monkeypatch.setattr(dw, "KEPT", book.kept)
    monkeypatch.setattr(dw.sold_again, "__defaults__", (None, None, book.kept, None))
    monkeypatch.setattr(dw, "LIST", book.kept.parent.parent / "list.json")
    dw.LIST.write_text(json.dumps({"differences": {}, "next": []}))
    cd.check119(conn=book.conn, since=SINCE)
    assert core.findings == [] and [i[0] for i in core.idle] == [119]


def test_the_run_by_hand_prints_both_halves(book, monkeypatch, capsys):
    monkeypatch.setattr(dw.sqlite3, "connect", lambda *a, **k: book.conn)
    monkeypatch.setattr(dw, "sold_again", lambda conn, since: dw.summary([], since))
    monkeypatch.setattr(dw, "changes", lambda conn, since: [{"key": "k", "words": "0 of 60", "never": True, "out": "o"}])
    assert dw.main() == 0
    out = capsys.readouterr().out
    assert "NEVER ACTED k: 0 of 60" in out and "DEMO-WATCH: 0 closed since 2026-12-28" in out
