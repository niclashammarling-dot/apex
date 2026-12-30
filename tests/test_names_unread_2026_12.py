"""The companies no test has read (backend/backtest/names_unread_2026_12.py): who was traded a quarter, what a symbol was then, which of its
quarters are one company, and which sector's fund it follows. No network: every source is handed in."""
import io
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import names_unread_2026_12 as nu


def test_the_quarters_and_the_session_before_each():
    days = ["2016-12-29", "2016-12-30", "2017-01-03", "2017-03-31", "2017-04-03", "2017-04-04"]
    assert nu.quarters(days) == [("2017-01-03", "2016-12-30"), ("2017-04-03", "2017-03-31")]


def _finra(rows):
    return "\n".join(["Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market", *(f"20200331|{s}|1|0|2|Q" for s in rows), str(len(rows))])


def test_finras_file_gives_ordinary_symbols_alone_and_the_facilities_are_added_before_the_one_file():
    assert nu.symbols_of(_finra(["A", "BRK/B", "ABRpD", "SPCEw", "TOOLONG", "ZEN"])) == {"A", "BRK.B", "ZEN"}
    asked = []

    def get(url):
        asked.append(url)
        return _finra([f"{a}{b}{c}{'Q' if 'FNSQ' in url else 'Y'}" for a in "ABCDEFGHIJKLM" for b in "ABCDEFGHIJKLM" for c in "ABCDEFGHIJKLM"])
    assert len(nu.traded("2017-03-31", get)) == 2 * 13 ** 3 and len(asked) == 2 and len(nu.traded("2020-03-31", lambda u: get(u) + "\n" + get("FNSQ"))) == 2 * 13 ** 3
    with pytest.raises(RuntimeError, match="names 1 symbols"):
        nu.traded("2020-03-31", lambda u: _finra(["A"]))


def _zip(text):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("cnsfails.txt", text)
    return b.getvalue()


def test_what_a_symbol_was_is_read_from_both_halves_wherever_the_file_lies():
    page = '<a href="/files/data/fails-deliver-data/cnsfails202003a.zip">x</a> <a href="/files/node/add/data_distribution/cnsfails202003b_1.zip">y</a>'
    files = nu.halves(page)
    assert files == {"202003a": "https://www.sec.gov/files/data/fails-deliver-data/cnsfails202003a.zip", "202003b": "https://www.sec.gov/files/node/add/data_distribution/cnsfails202003b_1.zip"}
    head = "SETTLEMENT DATE|CUSIP|SYMBOL|QUANTITY (FAILS)|DESCRIPTION|PRICE\n"
    bodies = {files["202003a"]: _zip(head + "20200302|1|ZEN|5|OLD NAME|9\n20200302|2|BRKB|5|BERKSHIRE|9\n"), files["202003b"]: _zip(head + "20200316|1|ZEN|5|ZENDESK INC COM|9\ntrailer\n")}
    said = nu.undelivered("2020-03", files, bodies.get)
    assert said == {"ZEN": ("1", "ZENDESK INC COM"), "BRKB": ("2", "BERKSHIRE")} and nu.undelivered("2020-04", files, bodies.get) == {}
    assert nu.described({"ZEN", "BRK.B", "NOBODY"}, said) == {"ZEN": ("1", "ZENDESK INC COM"), "BRK.B": ("2", "BERKSHIRE")}


@pytest.mark.parametrize(("then", "now", "company"), [
    ("SIX FLAGS ENTMT CORP", "Global X Magnificent Six ETF", True), ("GRUBHUB INC COM STK (DE)", "Just Eat Takeaway.com N.V. American Depositary Shares", True),
    ("FINANCIAL SECTOR SPDR", "State Street Financial Select Sector SPDR ETF", False), ("", "Some Bond Fund", False), ("CREDIT SUISSE AG NASS BR VLC S", "", False),
    ("INVESCO QQQ TR", "", False), ("INVESCO MORTGAGE CAPITAL INC C", "Invesco Mortgage Capital Inc", True), ("EQUITY RESIDENTIAL PPTYS TR SH", "Equity Residential", True),
    ("ALIBABA GROUP HLDG LTD SPONSOR", "", False), ("CHURCHILL CAP CORP IV UNIT", "", False), ("SOME ACQUISITION CORP", "", False), ("", "", True)])
def test_a_company_is_told_from_a_fund_a_note_and_a_receipt(then, now, company):
    assert nu.is_company("X", then, now, set()) is company


@pytest.mark.parametrize("then", ["CREDIT SUISSE AG NASSAU BRH VE", "INVESTMENT MANAGERS SER TR II", "INVEST MANAGERS SER TR II TRAD", "SSGA ACTIVE TRUST", "VOLATILITY SHS TR",
                                  "DEUTSCHE X-TRACKERS MSCI EAFE", "AMPLIFY COMMODITY TRUST BREAKW", "BANK MONTREAL QUE MICROSECT U", "BANK MONTREAL QUE S&P 500 INDE",
                                  "COLLABORATIVE INVT SER TR TUTT", "PERSHING SQUARE TONTINE HOLDIN", "SOCIAL CAPITAL HEDOSOPHIA HOLD"])
def test_what_the_first_list_let_through_goes_out_when_it_is_read_again(then):
    q = {"first": "2017-01-03", "names": ["GONE", "ARKB", "BMO", "HR"],
         "said": {"GONE": ["1", then], "ARKB": ["", ""], "BMO": ["2", "BANK OF MONTREAL"], "HR": ["3", "HEALTHCARE REALTY TRUST INCORP"]}}
    assert nu.still_companies([q])[0]["names"] == ["BMO", "HR"]


def test_a_symbol_listed_among_the_funds_counts_only_when_it_is_the_same_paper():
    assert not nu.is_company("XLF", "FINANCIAL SECTOR SPDR", "Financial Select Sector", {"XLF"}) and nu.is_company("SIX", "SIX FLAGS ENTMT CORP", "Magnificent Thing", {"SIX"})


def _bar(day, v, price):
    return {"t": f"{day}T04:00:00Z", "v": v, "vw": price, "c": price, "o": price, "h": price, "l": price}


def test_the_most_traded_outside_are_chosen_one_class_a_company(monkeypatch):
    monkeypatch.setattr(nu, "LIST", 2)
    monkeypatch.setattr(nu, "SPARE", 1)
    bars = {s: [_bar("2020-03-30", v, p), _bar("2020-03-31", v, p)] for s, v, p in (("IN", 9e6, 50), ("INB", 8e6, 50), ("BIG", 7e6, 50), ("BIGB", 6e6, 50), ("CHEAP", 9e9, 4), ("FUND", 5e6, 50), ("MID", 4e6, 50),
                                                                                ("SMALL", 3e6, 50), ("LEAST", 1e6, 50))}
    bars["GONE"] = [_bar("2020-03-30", 9e6, 50)]
    t = nu.turnover(bars, "2020-03-31")
    assert "GONE" not in t.index and t.at["MID", "dollars"] == 2 * 4e6 * 50
    said = {"IN": ("111111100", "IN CORP"), "INB": ("111111200", "IN CORP CL B"), "BIG": ("222222100", "BIG CORP"), "BIGB": ("222222200", "BIG CORP CL B"), "FUND": ("3", "SOME INDEX FUND")}
    assert nu.chosen(t, {"IN"}, said, {}, set()) == ["BIG", "MID", "SMALL"]


def _prices(days, closes):
    return pd.DataFrame({"date": days, **{c: closes for c in ia.FIELDS.values()}})


def test_quarters_that_agree_on_their_common_days_are_one_company_and_a_symbol_taken_over_is_another():
    a, b, other = _prices(["d1", "d2", "d3"], [1.0, 2.0, 3.0]), _prices(["d2", "d3", "d4"], [2.0, 3.0, 4.0]), _prices(["d3", "d4", "d5"], [30.0, 40.0, 50.0])
    got = nu.one_company([a, b, other])
    assert [g["date"].tolist() for g in got] == [["d1", "d2", "d3", "d4"], ["d3", "d4", "d5"]] and got[0]["Close"].tolist() == [1, 2, 3, 4]


@pytest.fixture
def laid(tmp_path, monkeypatch):
    """Two quarters: ONE follows the fund AAA, TWO the fund BBB and changes hands, ETFX is the market itself, YOUNG lacks a year."""
    monkeypatch.setattr(nu.archive, "producer", lambda why, *a: {"commit": "c"})
    monkeypatch.setattr(nu.dr, "YEAR", 200)
    rng, days = np.random.default_rng(1), pd.bdate_range("2019-01-01", periods=420).strftime("%Y-%m-%d").tolist()
    m, a, b = (rng.normal(0, 0.01, len(days)) for _ in range(3))
    moves = pd.DataFrame({"SPY": m, "AAA": m + a, "BBB": m + b, "QQQ": m + rng.normal(0, 0.01, len(days))}, index=days)
    close = {"ONE": 10 * np.cumprod(1 + m + a + rng.normal(0, 0.01, len(days))), "TWO": 20 * np.cumprod(1 + m + b + rng.normal(0, 0.01, len(days))),
             "ETFX": 30 * np.cumprod(1 + m), "YOUNG": 40 * np.cumprod(1 + rng.normal(0, 0.01, len(days)))}
    q1, q2 = days[210], days[280]

    def part(first, last, names):
        return pd.concat([_prices(days[first:last], close[n][first:last] * k).assign(ticker=n) for n, k in names.items()])
    daily = {q1: pd.concat([part(0, 300, {"ONE": 1, "TWO": 1, "ETFX": 1}), part(150, 300, {"YOUNG": 1})]), q2: pd.concat([part(70, 370, {"ONE": 1}), part(70, 370, {"TWO": 3})])}
    names = ["ONE", "ETFX", "YOUNG", "TWO"]
    said = []
    nu.lay_down(tmp_path, [{"first": q1, "names": names}, {"first": q2, "names": names}], daily, moves, {"Alpha": "AAA", "Beta": "BBB"}, said.append)
    return tmp_path, q1, q2, said


def test_the_lists_are_laid_down_as_the_indexs_members_are(laid):
    folder, q1, q2, said = laid
    rows = ia.members(folder / "members.csv")
    assert ia.on(rows, q1) == {"ONE", "TWO"} and ia.on(rows, q2) == {"ONE", "TWO~2"}                       # TWO's prices are another company's the second time
    assert {t: ia.sectors(folder / "current.csv")[t] for t in ("ONE", "TWO", "TWO~2")} == {"ONE": "Alpha", "TWO": "Beta", "TWO~2": "Beta"}
    told = json.loads((folder / "unread.json").read_text())
    assert told["taken for funds by their days"] == ["ETFX"] and told["a quarter"] == {q1: 2, q2: 2} and "3 companies" in said[0]
    assert set(pd.read_parquet(folder / "bars.parquet")["ticker"]) == {"ONE", "TWO", "TWO~2"}


def test_many_follows_every_page_and_refuses_the_quarter_no_test_may_read(monkeypatch):
    pages = [{"bars": {"A": [_bar("2020-03-30", 1, 1)]}, "next_page_token": "t"}, {"bars": {"A": [_bar("2020-03-31", 1, 1)], "B": [_bar("2020-03-31", 1, 1)]}, "next_page_token": None}]
    asked = []

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opened(req, timeout):
        asked.append(req.full_url)
        return Answer(json.dumps(pages[len(asked) - 1]).encode())
    monkeypatch.setattr(nu.urllib.request, "urlopen", opened)
    got = nu.asked(["A", "B"], "2020-01-01", "2020-03-31", "2020-03-31", "raw", {}, nu.lp.Pace(100000))
    assert [len(got[s]) for s in "AB"] == [2, 1] and "asof=2020-03-31" in asked[0] and "page_token=t" in asked[1]
    with pytest.raises(nu.unread.UnreadQuarter):
        nu.many(["A"], "2026-12-01", "2026-12-29", "2026-12-29", "raw", {}, nu.lp.Pace(100000))


def test_a_name_made_again_takes_the_place_of_its_stored_rows_alone(laid, monkeypatch):
    folder, q1, q2, _ = laid
    s30 = folder / "s30"
    s30.mkdir()
    (s30 / "runs_IS.json").write_text(json.dumps({"sector_etf": {"Alpha": "AAA", "Beta": "BBB"}}))
    exits = {"take_profit_pct": 0.06, "stop_loss_pct": 0.08, "profit_lock_trigger_pct": 0.04, "profit_lock_trail_pct": 0.01, "max_hold_days": 25}
    monkeypatch.setattr(nu.rb, "files", lambda: (exits, {}))
    days = pd.bdate_range(q1, periods=100)
    market = pd.DataFrame(1.0, index=days, columns=pd.MultiIndex.from_product([["SPY", "AAA"], ["Close"]]))
    monkeypatch.setattr(nu.rb, "_prepare", lambda w, outdir: {"raw_data": market, "trading_days": [d.date() for d in days]})
    made, pnl = [], 0.01

    def job(names):
        made.append(list(names))
        return [(n, d, 0.5, 0.0, 0.0, 0.0, 0.0, d, pnl, "TP", 3, pnl, "TP", 3, 10.0) for n in names for d in (q1, q2)]
    monkeypatch.setattr(ia, "_chunk_job", job)

    def rows(w):
        d = pd.read_parquet(folder / f"trades_{w}.parquet")
        return {(t, day): x for t, day, x in zip(d["ticker"], d["date"], d["pnl"])}
    nu.trades(folder, s30, 1, lambda m: None)
    first = {("ONE", q1): 0.01, ("ONE", q2): 0.01, ("TWO", q1): 0.01, ("TWO~2", q2): 0.01}
    assert made == [["ONE", "TWO", "TWO~2"]] * 2 and rows("OOS") == rows("IS") == first
    pnl = 0.02
    nu.trades(folder, s30, 1, lambda m: None)
    assert len(made) == 2                                                                             # a stored window stands
    nu.trades(folder, s30, 1, lambda m: None, frozenset({"ONE"}))
    assert made[2:] == [["ONE"]] * 2 and rows("IS") == {**first, ("ONE", q1): 0.02, ("ONE", q2): 0.02}
    assert set(json.loads((folder / "trades_OOS.json").read_text())["made again"]) == {"ONE"}
    bars = pd.read_parquet(folder / "bars.parquet")
    bars[bars["ticker"] != "TWO"].to_parquet(folder / "bars.parquet")
    nu.trades(folder, s30, 1, lambda m: None, frozenset({"TWO"}))
    assert len(made) == 4 and set(rows("OOS")) == {("ONE", q1), ("ONE", q2), ("TWO~2", q2)}             # its prices are gone, and so are its trades
