"""Which purchases Claude's answer settled, either way (backend/gate/review_answers.py; Niclas 2026-12-26 on R245). No call to the model here."""
import json
import sqlite3
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from itertools import product
from unittest.mock import patch

import pytest

import backend.db as db
from backend import wallet
from backend.gate import l6_review, review_answers
from tests.test_gate_runners import _account, _chain_fail_at, _demo_patches, _live_patches, _signal
from tests.test_l6_size_stored import _chain_pending


@pytest.fixture(autouse=True)
def empty():
    conn = db.get_db()
    for t in ("review_answers", "trades", "live_trades", "live_gate_history", "demo_gate_history", "signals"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    conn.close()


def _trade(ticker, amount, sector="Technology", price=100.0, **o):
    return db.insert_trade({"timestamp": "2026-12-01T15:00:00+00:00", "ticker": ticker, "sector": sector, "action": "BUY", "price": price, "shares": amount / price, "amount": amount,
                            "signal_score": 0.7, "sentiment_score": 0.7, "claude_confidence": 0.8, "claude_reasoning": "r", "outcome": "OPEN", "pnl": None, **o})


def _says(answers):
    """Claude, by ticker: "BUY", "HOLD" or None for no answer. The one thing replaced is the call itself."""
    def call(payload, model):
        said = answers[payload["ticker"]]
        if said is None:
            raise ConnectionError("down")
        return json.dumps({"room": "yes" if said == "BUY" else "no", "decision": said, "confidence": 0.8, "position_size_pct": payload["risk_limits"]["max_position_size"] if said == "BUY" else 0.0,
                           "reasoning": f"{payload['ticker']} {said}"}), {"input_tokens": 900, "output_tokens": 60}, "end_turn"
    return call


def _run(book, answers, signals, chain=None, held=0.0, cash=10_000.0):
    """One cycle of a book on `held` dollars of Technology, every rule but the network its own; the answers that were kept."""
    if book == "demo":
        if held:
            _trade("OLD", held)
        patches = _demo_patches(candidates=signals, chain_result=chain or _chain_pending())
        del patches[10]                                                                      # wallet.execute_trade: the real one, on the test's database
        from backend.gate import gate_runner as runner
    else:
        from backend.ticker_config import get_sectors
        old = [{"ticker": get_sectors()["Technology"]["tickers"][-1], "cost_basis": held}] if held else []
        patches = _live_patches(candidates=signals, chain_result=chain or _chain_pending(), positions=old, account=_account(cash=cash))
        from backend.gate import gate_runner_live as runner
    with ExitStack() as st:
        for p in (*patches, patch.object(l6_review, "ANTHROPIC_API_KEY", "k"), patch.object(l6_review, "_call_anthropic", _says(answers))):
            st.enter_context(p)
        runner.run()
    rows = db.get_review_answers()
    conn = db.get_db()
    conn.execute("DELETE FROM review_answers")
    conn.execute("DELETE FROM trades")
    conn.commit()
    conn.close()
    return rows


# The room there is: (dollars of the sector held, the price of the share, the rule that stops a purchase when Claude says yes). The caps are the
# test books' own, 25 % of a sector of 10,000 dollars; a position is 15 % in demo's and 10 % in live's.
ROOM = {"demo": [(0.0, 200.0, None), (1_100.0, 200.0, None), (1_300.0, 200.0, "sector_cap"), (2_500.0, 200.0, "sector_cap")],
        "live": [(0.0, 200.0, None), (1_400.0, 200.0, None), (1_600.0, 200.0, "sector_cap"), (0.0, 1_200.0, "notional_too_small")]}


@pytest.mark.parametrize("book", ["demo", "live"])
def test_a_no_is_claudes_alone_exactly_where_its_yes_would_have_been_a_purchase(book):
    """The founding question: the same name in the same room, once with a yes and once with a no. What stops the yes is named beside the no."""
    for held, price, stop in ROOM[book]:
        signals = [_signal(price=price)]
        if price > 1_000:                                                                    # stopped before the chain as well, so the loop is asked with less cash left
            yes, = _run(book, {"NVDA": "BUY", "AMD": "BUY"}, [_signal("AMD", "Energy", score=0.9), _signal(price=950.0)], held=held)[1:]
            no, = _run(book, {"NVDA": "HOLD", "AMD": "BUY"}, [_signal("AMD", "Energy", score=0.9), _signal(price=950.0)], held=held)[1:]
        else:
            (yes,), (no,) = (_run(book, {"NVDA": said}, signals, held=held) for said in ("BUY", "HOLD"))
        assert (yes["passed"], yes["bought"], yes["settled"], yes["rule"]) == (1, int(stop is None), int(stop is None), stop), (book, held, price)
        assert (no["passed"], no["bought"], no["settled"], no["rule"]) == (0, 0, int(stop is None), stop), (book, held, price)
        assert (yes["room"], no["room"], no["decision"], no["confidence"], no["reasoning"], no["price"]) == ("yes", "no", "HOLD", 0.8, "NVDA HOLD", signals[0]["price"] if price < 1_000 else 950.0)


@pytest.mark.parametrize("book", ["demo", "live"])
def test_what_the_cycle_has_bought_already_counts(book):
    """Two names of one sector in one cycle: the first purchase fills the cap, so a no to the second is not Claude's alone."""
    signals = [_signal("AMD", score=0.9), _signal("NVDA", score=0.6)]
    held = 1_100.0 if book == "demo" else 700.0
    first, second = _run(book, {"AMD": "BUY", "NVDA": "HOLD"}, signals, held=held)
    assert (first["ticker"], first["bought"], first["settled"]) == ("AMD", 1, 1) and (second["settled"], second["rule"]) == (0, "sector_cap")
    alone, = _run(book, {"NVDA": "HOLD"}, signals[1:], held=held)
    assert (alone["settled"], alone["rule"]) == (1, None)


@pytest.mark.parametrize("book", ["demo", "live"])
def test_no_answer_is_told_from_a_no_and_a_name_that_was_not_asked_about_has_no_row(book):
    row, = _run(book, {"NVDA": None}, [_signal()])
    assert (row["passed"], row["room"], row["decision"], row["confidence"], row["bought"], row["settled"]) == (None, None, None, None, 0, 1) and "anthropic_unavailable" in row["reasoning"]
    assert _run(book, {}, [_signal()], chain=_chain_fail_at(4)) == []


def test_the_question_is_kept_as_it_was_sent():
    sent = []
    with patch.object(review_answers, "keep", wraps=review_answers.keep):
        plain = _says({"NVDA": "BUY"})
        with patch(f"{__name__}._says", lambda answers: lambda payload, model: sent.append(l6_review.question(payload)) or plain(payload, model)):
            row, = _run("demo", {"NVDA": "BUY"}, [_signal()])
    assert row["question"] == sent[0] and json.loads(row["question"])["trade"] == {"target": 8.0, "sessions": 25}
    assert (row["form"], row["model"], row["tokens_in"], row["tokens_out"], row["book"], row["sector"]) == (l6_review.FORM, l6_review._SONNET_MODEL, 900, 60, "demo", "Technology") and row["seconds"] >= 0


def test_nothing_here_can_stop_a_trade(monkeypatch):
    """A row that cannot be written, and a rule that cannot be read: the cycle goes on, and what is not known is not called Claude's."""
    monkeypatch.setattr(wallet, "would_refuse", lambda *a: 1 / 0)
    row, = _run("demo", {"NVDA": "HOLD"}, [_signal()])
    assert (row["settled"], row["rule"]) == (None, "unread: ZeroDivisionError") and review_answers.outcome(row) == "not bought, whether Claude alone is not known"
    monkeypatch.setattr(db, "insert_review_answer", lambda row: 1 / 0)
    assert _run("demo", {"NVDA": "HOLD"}, [_signal()]) == []


CFG = {"max_position_size": 0.2, "l2_risk_sector_cap_max": 0.3, "starting_balance": 10_000.0, "l2_risk_max_positions_count": 99}


def test_the_wallet_is_asked_what_it_would_answer_and_answers_so(monkeypatch):
    """would_refuse against execute_trade itself, over what decides them."""
    seen = set()
    monkeypatch.setattr(wallet, "insert_trade", lambda row: 1)
    for held, size, price, caps, added in product((0.0, 900.0, 1_100.0, 2_000.0, 9_800.0), (0.2, 0.1, 0.004), (50.0, None), (None, {"Technology": 0.15}), (False, True)):
        monkeypatch.setattr(wallet, "get_portfolio_summary", lambda h=held: {"cash": 10_000.0 - h, "open_position_count": int(h > 0), "sector_exposure": {"Technology": round(h / 10_000, 3)}})
        monkeypatch.setattr(wallet, "get_open_trades", lambda h=held: [{"id": 1, "ticker": "OLD", "amount": h}] if h else [])
        first = {"id": 1, "amount": held, "price": 60.0} if added and held else None
        told = wallet.would_refuse("Technology", size, price, caps, CFG, first)
        result = {"ticker": "NVDA", "sector": "Technology", "l6_review": {"position_size_pct": size}, "l3_score": {"score": 0.7}}
        made = wallet.execute_trade(result, price, dynamic_caps=caps, cfg=CFG, add_to=first)
        assert told == result.get("outcome_reason") and (told is None) == (made is not None), (held, size, price, caps, added)
        seen.add(told)
    assert seen == {None, "sector_cap", "notional_too_small", "price_missing"}


def _row(k=0, **o):
    at = datetime.now(UTC) - timedelta(hours=20 - k)
    return {"at": at.isoformat(), "cycle": (at - timedelta(minutes=2)).isoformat(), "book": "demo", "ticker": f"N{k}", "sector": "Energy", "price": 100.0, "form": l6_review.FORM, "question": "{}",
            "passed": 1, "room": "yes", "decision": "BUY", "confidence": 0.8, "size": 0.1, "reasoning": "r", "bought": 1, "settled": 1, "rule": None, "model": "m", **o}


def test_the_page_gets_what_each_answer_settled_and_how_the_share_has_moved_since(monkeypatch):
    from backend.routers.signals_router import get_review_answers
    rows = [_row(0), _row(1), _row(2, book="live"), _row(3, passed=0, room="no", bought=0, decision="HOLD"), _row(4, passed=0, room="yes", bought=0, settled=0, rule="sector_cap", decision="HOLD"),
            _row(5, bought=0, settled=0, rule="notional_too_small"), _row(6, passed=None, room=None, bought=0, decision=None, confidence=None)]
    for r in rows:
        db.insert_review_answer(r)
    sold = _trade("N0", 1_000.0, timestamp=rows[0]["cycle"])
    db.close_trade(sold, price_exit=106.0, pnl=60.0, outcome="WIN", exit_reason="TP", exited_at=datetime.now(UTC).isoformat())
    for old in ("N1", "N3"):                                                                   # earlier purchases of a name it later bought again, and of one it refused
        db.close_trade(_trade(old, 1_000.0), price_exit=92.0, pnl=-80.0, outcome="LOSS", exit_reason="SL", exited_at="2026-12-02T15:00:00+00:00")
    _trade("N1", 1_000.0, timestamp=rows[1]["cycle"])
    monkeypatch.setattr(db, "latest_signals", lambda limit: [{"ticker": f"N{k}", "price": 103.0} for k in range(7)])
    d = get_review_answers()
    assert (d["asked"], d["names"], d["form"]) == (7, 7, l6_review.FORM)
    assert d["books"]["demo"] == {"asked": 6, "bought": {"n": 2, "change": 4.5}, "refused": {"n": 1, "change": 3.0}, "silent": 1, "others": {"sector cap": 1, "notional too small": 1}}
    assert d["books"]["live"]["bought"] == {"n": 1, "change": 3.0} and d["room"] == {"yes": {"yes": 4, "no": 1}, "no": {"yes": 0, "no": 1}, "unknown": {"yes": 0, "no": 0}}
    assert [(r["ticker"], r["outcome"], r["change"], r["sold"]) for r in reversed(d["latest"])] == [
        ("N0", "bought", 6.0, "TP"), ("N1", "bought", 3.0, None), ("N2", "bought", 3.0, None), ("N3", "not bought, Claude alone", 3.0, None),
        ("N4", "not bought, sector cap would have stopped it as well", 3.0, None), ("N5", "not bought, Claude's yes stopped by notional too small", 3.0, None),
        ("N6", "not bought, no answer from Claude", 3.0, None)]


def _check90(tmp_path, monkeypatch, kept, judged, table=True):
    from audit import _audit_core as core
    from audit import checks_gate as cg
    (tmp_path / "data").mkdir(parents=True)
    conn = sqlite3.connect(tmp_path / "data/apex.db")
    for t, size in (("live", "notional"), ("demo", "amount")):
        conn.execute(f"CREATE TABLE {t}_gate_history (timestamp, l6_review_pass, stop_code, ticker, cycle_started_at)")
        conn.execute(f"CREATE TABLE {'live_trades' if t == 'live' else 'trades'} (timestamp, {size})")
    conn.executemany("INSERT INTO demo_gate_history VALUES (?, ?, 'TRADE_EXECUTED', ?, ?)", [(c + ":30", p, t, c) for t, c, p in judged])
    if table:
        conn.execute("CREATE TABLE review_answers (book, ticker, cycle)")
        conn.executemany("INSERT INTO review_answers VALUES ('demo', ?, ?)", kept)
    conn.commit()
    conn.close()
    for m in (cg, core):
        monkeypatch.setattr(m, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check90(today=date(2026, 12, 29))
    return [(f[2], f[4]) for f in core.findings if "judgements in seven days" in f[4] or "could not be read" in f[4]]


JUDGED = [("HII", "2026-12-28T15:00", 1), ("GD", "2026-12-28T16:00", 0), ("XOM", "2026-12-28T16:00", None), ("OLD", "2026-12-14T16:00", 1)]


def test_an_answer_that_is_not_kept_is_told(tmp_path, monkeypatch):
    """GD is judged and has no row; XOM never came to Claude and OLD was judged before anything was kept."""
    assert _check90(tmp_path, monkeypatch, [("HII", "2026-12-28T15:00")], JUDGED) == [
        ("WARNING", "1 of Claude's 2 judgements in seven days are not kept (demo GD 2026-12-28): which purchases it settled cannot be read")]


def test_every_answer_kept_is_silence_and_a_table_that_never_came_is_not(tmp_path, monkeypatch):
    assert _check90(tmp_path / "a", monkeypatch, [(t, c) for t, c, _ in JUDGED], JUDGED) == []
    assert _check90(tmp_path / "b", monkeypatch, [], JUDGED, table=False)[0][1].startswith("2 of Claude's 2 judgements in seven days are not kept (demo GD 2026-12-28, demo HII 2026-12-28)")
