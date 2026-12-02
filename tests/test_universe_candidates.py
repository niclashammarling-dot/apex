"""Universe candidates (2026-12-02): each metric on a series with a known answer, the GICS mapping, the table's
membership rules, the fetch's chunk fallback and request arguments, and one end-to-end run on fixtures."""
import json
import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import universe_candidates_2026_12 as uc

AS_OF = date(2026, 12, 1)


def _sessions(n, end="2026-12-01"):
    return pd.bdate_range(end=end, periods=n)


def _bars(close, volume=1_000.0):
    idx = _sessions(len(close))
    return pd.DataFrame({"close": np.asarray(close, float), "volume": volume}, index=idx)


def test_map_sector_reads_the_sub_industry_first():
    assert uc.map_sector("Information Technology", "Semiconductors") == "Semiconductors"
    assert uc.map_sector("Industrials", "Aerospace & Defense") == "Defense"
    assert uc.map_sector("Industrials", "Rail Transportation") == "Transportation"
    assert uc.map_sector("Consumer Discretionary", "Homebuilding") == "Homebuilders"
    assert uc.map_sector("Industrials", "Building Products") == "Industrials"
    assert uc.map_sector("Financials", "Banks") == "Financials"
    assert uc.map_sector("Unknown Sector", "Unknown Sub") is None


def test_cagr_is_exact_on_a_doubling_and_none_on_short_history():
    idx = pd.bdate_range("2023-11-01", "2026-12-01")
    t = (idx - idx[0]).days.values
    close = pd.Series(100 * 2 ** (t / t[-1]), index=idx)
    anchor_px = close[close.index <= pd.Timestamp("2023-12-01")].iloc[-1]
    assert uc.cagr_3y(close, AS_OF) == pytest.approx((close.iloc[-1] / anchor_px) ** (1 / 3) - 1)
    assert uc.cagr_3y(close[close.index >= "2024-06-03"], AS_OF) is None
    assert uc.cagr_3y(close.iloc[:0], AS_OF) is None


def test_momentum_skips_the_last_month():
    close = pd.Series(np.r_[np.full(232, 100.0), np.full(21, 150.0)])   # 253 points; the jump is the last month
    assert uc.momentum_12_1(close) == pytest.approx(0.0)
    close.iloc[-22] = 120.0
    assert uc.momentum_12_1(close) == pytest.approx(0.2)
    assert uc.momentum_12_1(close.iloc[:200]) is None


def test_volatility_drawdown_and_dollar_volume():
    steady = pd.Series(100 * 1.001 ** np.arange(300))
    assert uc.volatility(steady) == pytest.approx(0.0, abs=1e-12)
    assert uc.volatility(steady.iloc[:100]) is None
    assert uc.max_drawdown(pd.Series([100, 120, 90, 130, 117])) == pytest.approx(90 / 120 - 1)
    assert uc.max_drawdown(pd.Series([100.0])) is None
    c, v = pd.Series(np.full(70, 10.0)), pd.Series(np.r_[np.full(7, 1.0), np.full(63, 5.0)])
    assert uc.median_dollar_volume(c, v) == pytest.approx(50.0)
    assert uc.median_dollar_volume(c.iloc[:10], v.iloc[:10]) is None


def test_etf_correlation_identical_inverse_and_missing():
    rng = np.random.default_rng(1)
    s = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))), index=_sessions(300))
    inv = pd.Series(100 * np.exp(-np.cumsum(np.log(s).diff().fillna(0).values)), index=s.index)
    assert uc.etf_correlation(s, s) == pytest.approx(1.0)
    assert uc.etf_correlation(s, inv) < -0.99
    assert uc.etf_correlation(s, None) is None
    assert uc.etf_correlation(s.iloc[:100], s.iloc[:100]) is None


def test_row_metrics_flags_stale_flat_and_missing():
    assert uc.row_metrics(None, None, AS_OF)["flag"] == "no bars"
    b = _bars(100 * 1.001 ** np.arange(800), volume=1e6)
    m = uc.row_metrics(b, b["close"], AS_OF)
    assert m["flag"] == "" and m["bars"] == 800 and m["corr_etf"] == pytest.approx(1.0)
    stale = b.iloc[:-5]
    assert "stale: last bar" in uc.row_metrics(stale, None, AS_OF)["flag"]
    flat = b.copy()
    flat.iloc[-10:, 0] = 77.0
    assert "flat last 10 sessions" in uc.row_metrics(flat, None, AS_OF)["flag"]
    short = b.iloc[-300:]
    assert "history < 3y" in uc.row_metrics(short, None, AS_OF)["flag"]
    assert uc.row_metrics(b, None, date(2000, 1, 1))["flag"] == "no bars"


HTML = """<table><tr><th>Symbol</th><th>Security</th><th>GICS Sector</th><th>GICS Sub-Industry</th></tr>
<tr><td>AAA</td><td>Alpha</td><td>Information Technology</td><td>Semiconductors</td></tr>
<tr><td>BBB</td><td>Beta</td><td>Industrials</td><td>Rail Transportation</td></tr>
<tr><td>CCC</td><td>Gamma</td><td>Financials</td><td>Banks</td></tr>
<tr><td>DDD</td><td>Delta</td><td>Information Technology</td><td>Semiconductors</td></tr>
<tr><td>EEE</td><td>Eps</td><td>Mystery</td><td>Nothing</td></tr></table>"""

SECTORS = {"Semiconductors": {"etf": "SOXX", "tickers": ["DDD", "ZZZ"]},
           "Transportation": {"etf": "IYT", "tickers": []},
           "Financials": {"etf": "XLF", "tickers": []}}


def test_parse_constituents_and_refusal():
    rows = uc.parse_constituents(HTML, "500")
    assert [r["symbol"] for r in rows] == ["AAA", "BBB", "CCC", "DDD", "EEE"] and rows[0]["index"] == "500"
    with pytest.raises(ValueError):
        uc.parse_constituents("<table><tr><th>X</th></tr><tr><td>1</td></tr></table>", "400")


def test_build_table_membership_rules():
    cons = uc.parse_constituents(HTML, "500")
    up = _bars(100 * 1.002 ** np.arange(800))
    down = _bars(100 * 0.999 ** np.arange(800))
    bars = {"AAA": up, "DDD": down, "BBB": up, "ZZZ": up, "SOXX": up, "IYT": up}
    df, unmapped = uc.build_table(cons, bars, SECTORS, {"Financials"}, AS_OF)
    assert unmapped == ["EEE: Mystery / Nothing"]
    assert "CCC" not in set(df.ticker)                                  # excluded sector
    semis = df[df.sector == "Semiconductors"]
    assert list(semis.ticker) == ["AAA", "ZZZ", "DDD"]                  # by CAGR, the declining incumbent last
    assert semis.set_index("ticker").loc["DDD", "in_universe"] and not semis.set_index("ticker").loc["AAA", "in_universe"]
    assert semis.set_index("ticker").loc["ZZZ", "index"] == "—"         # in the universe, in neither list
    assert uc.universe_map(SECTORS) == {"DDD": "Semiconductors", "ZZZ": "Semiconductors"}
    md = uc.to_markdown(df, SECTORS)
    assert "## Semiconductors (ETF SOXX): 3 names, 2 in the universe" in md and "| 1 | AAA |" in md


class _Resp:
    def __init__(self, df):
        self.df = df


class _Client:
    """Serves bars for known symbols; a request containing BAD raises, as an invalid symbol does."""

    def __init__(self, known):
        self.known, self.requests = known, []

    def get_stock_bars(self, req):
        syms = req.symbol_or_symbols if isinstance(req.symbol_or_symbols, list) else [req.symbol_or_symbols]
        self.requests.append(req)
        if "BAD" in syms:
            raise ValueError("invalid symbol: BAD")
        frames = []
        for s in syms:
            if s in self.known:
                idx = pd.date_range("2026-11-25 05:00", periods=3, freq="D", tz="UTC")
                frames.append(pd.DataFrame({"symbol": s, "timestamp": idx, "close": [1.0, 2.0, 3.0],
                                            "volume": [10, 10, 10], "open": 1.0}))
        if not frames:
            return _Resp(pd.DataFrame())
        return _Resp(pd.concat(frames).set_index(["symbol", "timestamp"]))


def test_fetch_bars_requests_sip_adjusted_and_isolates_a_bad_symbol():
    from alpaca.data.enums import Adjustment, DataFeed
    c = _Client({"A", "B", "C"})
    got, failed = uc.fetch_bars(c, ["A", "BAD", "B", "C", "NONE"], pd.Timestamp("2026-11-01", tz="UTC"),
                                pd.Timestamp("2026-12-01", tz="UTC"), chunk=3)
    assert set(got) == {"A", "B", "C"}
    assert list(got["A"].columns) == ["close", "volume"] and got["A"].index[0] == pd.Timestamp("2026-11-25")
    assert failed[0].startswith("BAD: ValueError") and "NONE: no bars returned" in failed
    assert all(r.adjustment == Adjustment.ALL and r.feed == DataFeed.SIP for r in c.requests)


def test_main_end_to_end_on_fixtures(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "sp500.html").write_text(HTML)
    (tmp_path / "raw" / "sp400.html").write_text(HTML.replace("AAA", "FFF"))

    class _Full(_Client):
        def get_stock_bars(self, req):
            syms = req.symbol_or_symbols
            idx = pd.date_range("2023-06-01 05:00", "2026-12-01 05:00", freq="B", tz="UTC")
            frames = [pd.DataFrame({"symbol": s, "timestamp": idx, "close": 100 * 1.001 ** np.arange(len(idx)),
                                    "volume": 1e6}) for s in syms if s in self.known]
            return _Resp(pd.concat(frames).set_index(["symbol", "timestamp"]) if frames else pd.DataFrame())

    client = _Full({"AAA", "BBB", "DDD", "FFF", "ZZZ", "SOXX", "IYT"})
    assert uc.main([str(tmp_path)], client=client, sectors=SECTORS, excluded={"Financials"}) == 0
    meta = json.loads((tmp_path / "producer.json").read_text())
    assert meta["as_of"] == "2026-12-01" and meta["gics_unmapped"] == ["EEE: Mystery / Nothing"]
    assert set(meta["raw_sha256"]) == {"500", "400"} and meta["bars"].startswith("Alpaca daily, feed SIP")
    df = pd.read_csv(tmp_path / "candidates.csv")
    assert set(df.ticker) == {"AAA", "FFF", "BBB", "DDD", "ZZZ"} and not df.cagr_3y.isna().any()
    assert (tmp_path / "candidates.md").read_text().startswith("# Universe candidates as of 2026-12-01")
    uc.main([str(tmp_path), "--as-of", "2026-11-30"], client=client, sectors=SECTORS, excluded={"Financials"})
    assert json.loads((tmp_path / "producer.json").read_text())["as_of"] == "2026-11-30"


def test_main_refuses_without_etf_bars(tmp_path):
    (tmp_path / "raw").mkdir()
    for f in ("sp500.html", "sp400.html"):
        (tmp_path / "raw" / f).write_text(HTML)
    with pytest.raises(SystemExit, match="no sector ETF returned a bar before today"):
        uc.main([str(tmp_path)], client=_Client(set()), sectors=SECTORS, excluded={"Financials"})


def test_last_completed_session_leaves_out_todays_forming_bar():
    b = _bars(np.arange(1.0, 6.0), volume=1.0)            # sessions 2026-11-25 .. 2026-12-01
    assert uc.last_completed_session({"X": b}, date(2026, 12, 1)) == date(2026, 11, 30)
    assert uc.last_completed_session({"X": b, "Y": b.iloc[:-3]}, date(2026, 12, 2)) == date(2026, 12, 1)
    with pytest.raises(SystemExit):
        uc.last_completed_session({"X": b}, date(2026, 11, 1))
