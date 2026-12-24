"""S23 in demo (Niclas 2026-12-23: "Troligt är värt att agera på. Sedan testa vidare för att bekräfta"; vault
2026-11-10-apex-s23-add-to-held-card.md): where a name may hold two open trades, a held name that passes every lock again at or
under what was paid is bought once more, as a trade of its own. With the count at 1, as both files have it today, nothing differs."""
import json
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend import db, live_config, wallet
from backend.gate import gate_runner
from backend.gate.lock_codes import FAIL, PASS
from tests.book_cfg import demo_cfg
from tests.test_gate_runners import _demo_patches, _signal
from tests.test_wallet import _clear, _gate_result, _open

KEY = "l1_eligibility_position_open_count"
NOW = datetime(2026, 12, 29, 16, 0, tzinfo=timezone.utc)                       # 11:00 in New York
BEFORE = (NOW - timedelta(days=1)).isoformat()


def _held(ticker="NVDA", price=100.0, ts=BEFORE, tid=7, **kw):
    return {"id": tid, "ticker": ticker, "price": price, "timestamp": ts, "amount": 150.0, "added_to": None, **kw}


@pytest.mark.parametrize("why, open_trades, price, count, had, may", [
    ("held since yesterday, at a lower price", [_held()], 95.0, 2, {}, True),
    ("at the price that was paid", [_held()], 100.0, 2, {}, True),
    ("over it", [_held()], 100.01, 2, {}, False),
    ("bought today", [_held(ts=NOW.replace(hour=14, minute=40).isoformat())], 95.0, 2, {}, False),
    ("yesterday evening in New York is still yesterday", [_held(ts=NOW.replace(hour=1, minute=30).isoformat())], 95.0, 2, {}, True),
    ("it has had its add", [_held(), _held(tid=9, price=96.0, added_to=7)], 90.0, 2, {7: 1}, False),
    ("its add is sold already", [_held()], 90.0, 2, {7: 1}, False),
    ("another name's add", [_held()], 90.0, 2, {5: 1}, True),
    ("the first is sold and the add runs on", [_held(tid=9, price=96.0, added_to=7)], 90.0, 2, {7: 1}, False),
    ("the book allows one trade a name", [_held()], 95.0, 1, {}, False),
    ("no price", [_held()], None, 2, {}, False),
    ("not held", [], 95.0, 2, {}, False)])
def test_which_names_may_be_added_to(why, open_trades, price, count, had, may):
    got = wallet.may_add(open_trades, [{"ticker": "NVDA", "price": price}], count, had, now=NOW)
    assert (got == {"NVDA": open_trades[0]}) if may else got == {}, why


def _cycle(count: int, held: list[dict], candidates: list[dict], had: dict[int, int] | None = None, **cfg):
    with ExitStack() as st:
        mocks = [st.enter_context(p) for p in _demo_patches(candidates, open_tickers={t["ticker"] for t in held}, cfg_overrides={KEY: count, "l1_eligibility_regime_on": False, **cfg})]
        mp = st.enter_context(pytest.MonkeyPatch.context())
        mp.setattr(gate_runner, "get_open_trades", lambda: held)
        mp.setattr(gate_runner, "get_added_to", lambda: had or {})
        out = gate_runner.run()
        rows = [c.args[0] for c in mocks[8].call_args_list]
        return {r["ticker"]: r for r in out}, mocks[10], {r["ticker"]: r for r in rows}


def test_a_cycle_adds_only_where_the_book_allows_two():
    yesterday = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    held = [_held(price=210.0, ts=yesterday)]
    out, trade, rows = _cycle(1, held, [_signal("NVDA", price=200.0), _signal("MSFT", sid=2)])
    assert "NVDA" not in out and rows["NVDA"]["gate_decision"].startswith("FILTERED_L1") and [c.args[0]["ticker"] for c in trade.call_args_list] == ["MSFT"]
    out, trade, _ = _cycle(2, held, [_signal("NVDA", price=200.0), _signal("MSFT", sid=2)])
    by = {c.args[0]["ticker"]: c.kwargs.get("add_to") for c in trade.call_args_list}
    assert by == {"NVDA": held[0], "MSFT": None}                                 # the new name is bought as before
    assert [v for k, v in out["NVDA"]["rule_states"].items() if k.endswith("POSITION_OPEN")] == [PASS]


def test_claude_is_told_that_the_name_is_held_and_only_then():
    since = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    for count, told in ((2, {"price_paid": 210.0, "since": since[:10]}), (1, None)):
        with ExitStack() as st:
            mocks = [st.enter_context(p) for p in _demo_patches([_signal("NVDA", price=200.0), _signal("MSFT", sid=2)], open_tickers={"NVDA"},
                                                                cfg_overrides={KEY: count, "l1_eligibility_regime_on": False})]
            mp = st.enter_context(pytest.MonkeyPatch.context())
            mp.setattr(gate_runner, "get_open_trades", lambda: [_held(price=210.0, ts=since)])
            mp.setattr(gate_runner, "get_added_to", dict)
            gate_runner.run()
            asked = {c.args[0]: c.args[3] for c in mocks[9].call_args_list}
        assert asked.get("NVDA", {}).get("already_held") == told and "already_held" not in asked["MSFT"]
    from backend.gate.l6_review import SYSTEM_PROMPT, SYSTEM_PROMPT_NO_LAYER, instruction
    waits = "may still be in play"
    for flags, plain in (({}, SYSTEM_PROMPT), ({"regime_layer": "off"}, SYSTEM_PROMPT_NO_LAYER)):
        held = instruction({**flags, "already_held": told or {}})
        assert instruction(flags) == plain and waits in plain and waits not in held and "already held" in held


def test_a_name_whose_add_is_sold_gets_no_second():
    held = [_held(price=210.0, ts=(datetime.now(timezone.utc) - timedelta(days=4)).isoformat())]
    out, trade, rows = _cycle(2, held, [_signal("NVDA", price=200.0), _signal("MSFT", sid=2)], had={7: 1})
    assert "NVDA" not in out and rows["NVDA"]["stop_code"].endswith("POSITION_OPEN") and [c.args[0]["ticker"] for c in trade.call_args_list] == ["MSFT"]


def test_a_full_book_asks_an_add_for_the_higher_score_too_and_the_add_takes_no_place():
    """As the test read it: engine_fast asks overflow_admits before it looks for a held name to add to (found 2026-12-23, when the
    first build let an add past a full book)."""
    yesterday = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    held = [_held(price=210.0, ts=yesterday), _held("AMD", tid=8, ts=yesterday)]
    full = {"l2_risk_max_positions_count": 2, "l2_risk_overflow_step": 0.9}
    out, trade, _ = _cycle(2, held, [_signal("NVDA", score=0.9, price=200.0), _signal("MSFT", sid=2)], **full)
    assert trade.call_args_list == [] and [out[t]["stop_code"] for t in ("NVDA", "MSFT")] == ["FILTERED_L2_RISK_OVERFLOW"] * 2
    out, trade, _ = _cycle(2, held, [_signal("NVDA", score=0.99, price=200.0), _signal("MSFT", score=0.95, sid=2)],
                           l2_risk_max_positions_count=2, l2_risk_overflow_step=0.01)
    assert [(c.args[0]["ticker"], (c.kwargs.get("add_to") or {}).get("id"), c.kwargs.get("overflow")) for c in trade.call_args_list] == [("NVDA", 7, True), ("MSFT", None, True)]
    assert not out["NVDA"].get("overflow_slot") and out["MSFT"]["overflow_slot"]        # only the new name took a place over the roof
    one_free = {"l2_risk_max_positions_count": 3, "l2_risk_overflow_step": 0.5}
    _, trade, _ = _cycle(2, held, [_signal("NVDA", score=0.9, price=200.0), _signal("MSFT", sid=2)], **one_free)
    assert [c.args[0]["ticker"] for c in trade.call_args_list] == ["NVDA", "MSFT"]   # the last place was still there after the add


@pytest.fixture
def book():
    _clear()
    yield demo_cfg(**{KEY: 2, "max_position_size": 0.15, "starting_balance": 2000, "l2_risk_sector_cap_max": 0.5, "l2_risk_max_positions_count": 1})
    _clear()


def test_the_wallet_books_the_add_beside_the_first_and_keeps_both_under_the_cap(book, monkeypatch):
    monkeypatch.setattr("backend.demo_config.starting_balance", lambda: 2000)
    first = _open("NVDA", price=100.0, amount=200.0, sector="Technology")
    held = next(t for t in db.get_open_trades() if t["id"] == first)
    res = _gate_result("NVDA", "Technology", 95.0)
    got = wallet.execute_trade(res, 95.0, cfg=book, add_to=held)
    assert got and got["amount"] == pytest.approx(0.15 * 2000 - 200.0)               # 100 dollars: the two at 15 % of the account
    states = res["rule_states"]
    assert [v for k, v in states.items() if k.endswith("POSITION_OPEN")] == [PASS] and not [k for k in states if "OVERFLOW" in k or "MAX_POSITIONS" in k]
    rows = sorted(db.get_open_trades(), key=lambda t: t["id"])                        # not by time: this host's clock steps back a second now and then
    assert [(t["price"], t["added_to"]) for t in rows] == [(100.0, None), (95.0, first)] and db.get_added_to() == {first: 1}
    assert db.get_portfolio_summary()["open_position_count"] == 1 and db.get_open_tickers() == {"NVDA"}   # places are names
    res = _gate_result("NVDA", "Technology", 95.0)
    assert wallet.execute_trade(res, 95.0, cfg=book) is None                          # without the first trade in hand the name is held
    assert res["outcome_reason"] in ("max_positions", "position_open")


def test_the_sector_is_asked_about_what_is_bought(book, monkeypatch):
    """The amount under the cap, as engine_fast asks: 100 of 2,000 dollars beside 200 is 15 % of the account and not the 28 % a whole
    position would make."""
    monkeypatch.setattr("backend.demo_config.starting_balance", lambda: 2000)
    first = _open("NVDA", price=100.0, amount=200.0, sector="Technology")
    held = next(t for t in db.get_open_trades() if t["id"] == first)
    tight = {**book, "l2_risk_sector_cap_max": 0.16, "l2_risk_max_positions_count": 9}
    assert wallet.execute_trade(_gate_result("AMD", "Technology", 95.0), 95.0, cfg=tight) is None
    assert wallet.execute_trade(_gate_result("NVDA", "Technology", 95.0), 95.0, cfg=tight, add_to=held)["amount"] == pytest.approx(100.0)


def test_no_room_under_the_cap_is_no_add(book, monkeypatch):
    monkeypatch.setattr("backend.demo_config.starting_balance", lambda: 2000)
    first = _open("NVDA", price=100.0, amount=290.0, sector="Technology")
    held = next(t for t in db.get_open_trades() if t["id"] == first)
    res = _gate_result("NVDA", "Technology", 95.0)
    assert wallet.execute_trade(res, 95.0, cfg=book, add_to=held) is None and res["outcome_reason"] == "notional_too_small"
    assert [v for k, v in res["rule_states"].items() if k.endswith("NOTIONAL_TOO_SMALL")] == [FAIL]


def test_each_trade_has_its_own_exits(book, monkeypatch):
    monkeypatch.setattr(wallet, "_catch_up", lambda *a, **k: None)
    monkeypatch.setattr(wallet, "get_demo_exit_config", lambda: demo_cfg(take_profit_pct=0.06, stop_loss_pct=0.08, max_hold_days=25))
    a = _open("NVDA", price=100.0, amount=200.0)
    b = db.insert_trade({**{k: None for k in ("sentiment_score", "claude_confidence", "claude_reasoning", "pnl")}, "timestamp": datetime.now(timezone.utc).isoformat(),
                         "ticker": "NVDA", "sector": "Energy", "action": "BUY", "price": 93.0, "shares": 1.0, "amount": 93.0, "signal_score": 0.7, "outcome": "OPEN", "added_to": a})
    monkeypatch.setattr(wallet, "_batch_prices", lambda tickers: {"NVDA": 99.0})       # 6.5 % over the add, 1 % under the first
    wallet.check_exits()
    left = db.get_open_trades()
    assert [t["id"] for t in left] == [a] and b != a


def test_live_refuses_a_second_trade_a_name_and_promote_never_carries_it(tmp_path, monkeypatch):
    path = tmp_path / "live_config.json"
    path.write_text((Path(__file__).resolve().parents[1] / "data/live_config.json").read_text())
    monkeypatch.setattr(live_config, "_CONFIG_PATH", path)
    from backend.config_types import ConfigTypeError
    with pytest.raises(ConfigTypeError, match="live holds one trade a name"):
        live_config.set_live_config({KEY: 2})
    assert json.loads(path.read_text())[KEY] == 1 and KEY not in live_config.demo_thresholds()
