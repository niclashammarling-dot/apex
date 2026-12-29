"""The weekly commentary's n rule in code: a sentence that judges a result on fewer than ten trades is taken out and the mail
says so. The texts are the model's own, from weekly_report_snapshots; W43 is the founding case (Niclas 2026-10-24)."""
import pytest

from backend import weekly_report as wr

# week -> (demo closed, live closed, the text as stored)
STORED = {
    "W43": (6, 4, "This week, the live trading system achieved a perfect 100% win rate across its four closed trades, resulting in a realized P&L of 146.31, which exceeds the median reference P&L of 52.795. In the demo environment, the win rate was high at 83.3%, with a realized P&L of 12.04, slightly above its reference median. The Energy sector showed strong performance across both demo and live trades, with significant contributions to P&L. Lock 1 Eligibility was the most significant filter in the gate funnel, excluding 772 of 816 candidates in the demo setup. Calibration did not result in any substantial threshold adjustments despite the high pass rates in sectors such as Energy (84%) and Healthcare (74.3%)."),
    "W48": (1, 0, "This week, both demo and live modes had no new trade entries, with all candidates blocked by the L1 Eligibility lock (226 in demo and 223 in live). The \"regime\" rule primarily accounted for this in both modes, stopping 196 candidates in demo and 154 in live. Demo mode saw a single closed trade in Real Estate, culminating in a loss of -$17.26. No live trades were closed this week, maintaining the balance without change."),
    "W50": (7, 5, "This week, the live trading system achieved a realized P&L of 32.16 with a win rate of 60%, within the reference median P&L of 33.115. The demo book also demonstrated positive performance, closing with a realized P&L of 15.83 and a win rate of 71.4%, significantly above its reference median of -3.2. In both demo and live sessions, Healthcare was the standout sector, delivering notable P&L, including 180.78 in live and 17.83 in demo. The majority of candidate stops occurred at the L1 Eligibility lock, with \"regime\" and \"position_open\" being the most frequent reasons for cessation. Additionally, the open positions signal a concentration in the Defense sector across both demo and live books."),
    "W51": (7, 8, "This week, the demo account experienced a significant decline with a realized P&L of -56.53, despite closing 7 trades. The live account also underperformed, closing 8 trades with a realized P&L of -99.47. The most substantial gate funnel filter across both accounts was the 'L1 · Eligibility' lock, particularly the 'regime' rule, which blocked 665 candidates in demo and 644 in live. Sector concentration was noted in both accounts with open positions in Defense, and additional open position in Communication for the live account. Calibration was triggered by high pass rates in Communication and RealEstate sectors, but no significant threshold adjustments were made."),
}
TAKEN_OUT = {"W43": 3, "W48": 0, "W50": 3, "W51": 2}


def _closed(n: int, new: int = 0) -> dict:
    """A week's closed trades, `new` of them bought in demo's new form."""
    return {"closed_total": n, "wins": n // 2, "realized_pnl": 1.0,
            "forms": {"new": {"closed": new, "wins": new, "a_trade": None}, "before": {"closed": n - new, "wins": (n - new) // 2, "a_trade": None}}}


def _ref(n):
    funnel = {"entered": 1, "total": 50, "locks": []}
    week = {"closed": {b: _closed(n) for b in wr.BOOKS}, "funnel": dict.fromkeys(wr.BOOKS, funnel), "partial": False}
    return {"weeks": [week] * 4, "sectors": {}}


def _guard(text, demo, live, ref_n=10, sectors=None):
    s = sectors or {"Energy": 2, "Healthcare": 3}
    pnl = {b: [{"sector": k, "n": n, "wins": 1, "pnl": 1.0} for k, n in s.items()] for b in wr.BOOKS}
    return wr._commentary_guard(text, _closed(demo), _closed(live), pnl, _ref(ref_n))


@pytest.mark.parametrize("week", list(STORED))
def test_the_models_own_weeks(week):
    demo, live, text = STORED[week]
    out, dropped = _guard(text, demo, live)
    assert len(dropped) == TAKEN_OUT[week]
    assert all(d in text and d not in out for d in dropped)
    if dropped:
        assert out.endswith(f"[{len(dropped)} sentences taken out: a rate or a comparison on fewer than 10 trades.]")
    else:
        assert out == text
    for sentence in wr._SENTENCE_END.split(text):
        assert (sentence in out) != (sentence in dropped)                          # nothing is lost without a word


def test_the_founding_sentences_go_and_the_funnel_stays():
    _, _, text = STORED["W43"]
    out, dropped = _guard(text, 6, 4)
    assert "a perfect 100% win rate" in dropped[0] and "83.3%" in dropped[1]
    assert out.startswith("Lock 1 Eligibility was the most significant filter")


def test_with_enough_trades_the_same_sentences_stand():
    _, _, text = STORED["W51"]
    assert _guard(text, 12, 14) == (text, [])
    out, dropped = _guard(text, 12, 14, ref_n=2)                                   # eight trades in the reference: nothing to hold it against
    assert len(dropped) == 2 and out != text


def test_only_the_book_that_is_short_loses_its_sentence():
    _, _, text = STORED["W51"]
    out, dropped = _guard(text, 7, 14)
    assert len(dropped) == 1 and "demo account" in dropped[0] and "live account also underperformed" in out


def test_a_sector_is_judged_on_its_own_trades():
    text = "Healthcare was the standout sector in demo."
    assert _guard(text, 20, 20, sectors={"Healthcare": 3})[1] == [text]
    assert _guard(text, 20, 20, sectors={"Healthcare": 11}) == (text, [])


def test_without_a_reference_nothing_can_be_called_high():
    text = "The live account outperformed."
    pnl = {b: [] for b in wr.BOOKS}
    assert wr._commentary_guard(text, _closed(20), _closed(20), pnl, None)[1] == [text]


def test_the_report_stores_what_was_taken_out(monkeypatch, tmp_path):
    from tests.test_weekly_report_snapshot import _quiet
    _quiet(monkeypatch, tmp_path, "2034-W10")
    monkeypatch.setattr(wr, "_gpt4o_commentary", lambda *a, **k: STORED["W43"][2])
    cap: dict = {}
    _, html, plain = wr.build_report(recal_changes=None, capture=cap)
    assert len(cap["commentary_dropped"]) == 3 and "a perfect 100% win rate" not in html + plain
    assert cap["commentary"] in html and "3 sentences taken out" in plain


def test_a_rate_on_demos_few_new_trades_goes_though_the_week_closed_many():
    text = "Demo's new form had a perfect win rate."
    pnl = {b: [] for b in wr.BOOKS}
    assert wr._commentary_guard(text, _closed(15, new=3), _closed(20), pnl, _ref(40))[1] == [text]
    assert wr._commentary_guard(text, _closed(30, new=15), _closed(20), pnl, _ref(40))[1] == []
