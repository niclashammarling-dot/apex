"""M5 (B′) probe's pure parts (scripts/m5b_probe.py, 2026-12-15): name normalisation, the exact-only CIK match,
dollar volume per year, and the sector-by-SIC crosstab the probe's read rests on."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("m5b", Path(__file__).parent.parent / "scripts" / "m5b_probe.py")
m5b = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m5b)


def test_norm_drops_suffixes_and_punctuation_but_keeps_the_name():
    assert m5b.norm("The Walt Disney Co.") == "walt disney"
    assert m5b.norm("Activision Blizzard, Inc.") == "activision blizzard"
    assert m5b.norm("AT&T INC.") == "at and t"
    assert m5b.norm(None) == "" and m5b.norm("") == ""


def test_match_is_exact_only_and_says_why_not():
    idx = {"activision blizzard": {718877}, "first republic bank": set(), "dup": {1, 2}}
    assert m5b.match("Activision Blizzard Inc", idx) == (718877, "exact")
    assert m5b.match("Activision Blizzard Inc Class A", idx) == (718877, "exact")
    assert m5b.match("Dup Corp", idx) == (None, "ambiguous")
    assert m5b.match("First Republic Bank", idx) == (None, "none")      # an empty entry is a hole, not a match
    assert m5b.match(None, idx) == (None, "no_name")


def test_dollar_volume_is_the_yearly_median_of_close_times_volume():
    bars = [{"t": "2016-01-04T05:00:00Z", "c": 10.0, "v": 100}, {"t": "2016-01-05T05:00:00Z", "c": 20.0, "v": 100},
            {"t": "2016-01-06T05:00:00Z", "c": 30.0, "v": 100}, {"t": "2017-01-03T05:00:00Z", "c": 5.0, "v": 10},
            {"t": "2017-01-04T05:00:00Z", "c": None, "v": 10}]
    assert m5b.dv_by_year(bars) == {"2016": 2000.0, "2017": 50.0}


def test_crosstab_and_summary_count_holes():
    recs = [{"symbol": "XOM", "set": "today", "apex_sector": "Energy", "sic": "2911", "match": "exact", "dv": {"2016": 1}},
            {"symbol": "CVX", "set": "today", "apex_sector": "Energy", "sic": "2911", "match": "exact", "dv": {"2016": 1}},
            {"symbol": "NEE", "set": "today", "apex_sector": "Utilities", "sic": None, "match": "none", "dv": {}},
            {"symbol": "FRC", "set": "left", "apex_sector": None, "sic": None, "match": "none", "dv": {"2020": 1},
             "errors": []}]
    assert m5b.crosstab(recs) == {"Energy": {"29": 2}, "Utilities": {"none": 1}}
    s = m5b.summary(recs)
    assert s["left"]["cik_none"] == 1 and s["left"]["sic"] == 0 and s["left_unmatched"] == ["FRC"]
    assert s["today"]["n"] == 3 and s["today"]["sic"] == 2
