"""S6 part 1's EDGAR inventory (scripts/s6_edgar_inventory.py): CIK parsing never guesses, coverage reads the frames."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("s6inv", Path(__file__).resolve().parents[1] / "scripts" / "s6_edgar_inventory.py")
s6 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s6)


def test_quarters_run_from_2016q1_to_the_last_closed_quarter():
    qs = s6.quarters()
    assert qs[0] == "CY2016Q1" and qs[-1] == "CY2026Q3" and len(qs) == 43


def test_sp400_links_with_a_ticker_are_unresolved_not_guessed():
    html = ('<tr><td><a href="x">AA</a></td><td><a href="https://www.sec.gov/cgi-bin/browse-edgar?CIK=AA&amp;action=g">x</a></td></tr>'
            '<tr><td><a href="y">ACM</a></td><td><a href="https://www.sec.gov/cgi-bin/browse-edgar?CIK=868857&amp;action=g">x</a></td></tr>')
    ok, bad = s6.sp400_ciks(html)
    assert ok == {"ACM": 868857} and bad == {"AA": "AA"}


def test_coverage_counts_any_concept_of_a_field():
    qs = ["CY2016Q1", "CY2016Q2"]
    frames = {("Revenues", "CY2016Q1"): {7}, ("RevenueFromContractWithCustomerExcludingAssessedTax", "CY2016Q2"): {7},
              ("Assets", "CY2016Q2"): {7}}
    cov = s6.coverage(frames, 7, qs)
    assert cov["revenue"] == [1, 1] and cov["assets"] == [0, 1] and cov["gross_profit"] == [0, 0]


def test_sp500_ciks_read_the_cik_column():
    html = ("<table><tr><th>Symbol</th><th>Security</th><th>CIK</th></tr>"
            "<tr><td>MMM</td><td>3M</td><td>66740</td></tr></table>")
    assert s6.sp500_ciks(html) == {"MMM": 66740}


def test_frames_periods_and_ciks():
    assert s6._period("bal", "CY2016Q1") == "CY2016Q1I" and s6._period("flow", "CY2016Q1") == "CY2016Q1"
    assert s6.frame_ciks({"data": [{"cik": 7}, {"cik": "8"}]}) == {7, 8}


def test_main_end_to_end_on_stubbed_frames(tmp_path, monkeypatch):
    import json

    class R:
        def __init__(self, url):
            self.status_code = 404 if "GrossProfit" in url else 200
            self.url = url
        def raise_for_status(self):
            pass
        def json(self):
            return {"data": [{"cik": 66740, "val": 1}]}
    calls = []
    monkeypatch.setattr("requests.get", lambda url, headers, timeout: calls.append(url) or R(url))
    monkeypatch.setattr(s6.time, "sleep", lambda s: None)
    monkeypatch.setattr(s6, "quarters", lambda: ["CY2016Q1"])
    cand = tmp_path / "c.csv"
    cand.write_text("sector,ticker,index,in_universe\nIndustrials,MMM,500,False\nIndustrials,AA,400,False\n")
    sp500 = tmp_path / "a.html"
    sp500.write_text("<table><tr><th>Symbol</th><th>CIK</th></tr><tr><td>MMM</td><td>66740</td></tr></table>")
    sp400 = tmp_path / "b.html"
    sp400.write_text('<tr><td><a href="x">AA</a></td><td><a href="https://www.sec.gov/cgi-bin/browse-edgar?CIK=AA&amp;a">x</a></td></tr>')
    s6.main(str(cand), str(sp500), str(sp400), str(tmp_path / "out"))
    recs = [json.loads(l) for l in (tmp_path / "out" / "s6-inventory.jsonl").read_text().splitlines()]
    assert recs[0]["cik"] == 66740 and recs[0]["coverage"]["assets"] == 1.0 and recs[0]["coverage"]["gross_profit"] == 0.0
    assert recs[1]["cik"] is None and recs[1]["unresolved"] == "AA"
    n = len(calls)
    s6.main(str(cand), str(sp500), str(sp400), str(tmp_path / "out"))     # frames saved: a rerun fetches none
    assert len(calls) == n
    summary = json.loads((tmp_path / "out" / "s6-inventory-summary.json").read_text())
    assert summary["resolved"] == 1 and summary["sectors"]["Industrials"]["names"] == 2
