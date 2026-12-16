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
