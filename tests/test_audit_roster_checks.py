"""CHECKs 41, 42, 43 and 57 (and 5, merged into 43 as sub-check C on 2026-12-18) read the roster (data/tickers.json) since R176's definition role, 2026-12-14.

CHECK 5 searched config.py for a `SECTORS = [...]` list that never existed and was blind from 03-28 to 12-08; ported as
it stood it could never fire, so it was redesigned: a quoted string that is a near miss of a roster key (the founding
class, a sector name typo). CHECKs 41-43 and 57 were unexercised (tests/coverage/unexercised.txt); 41/42 passed on a
"SOXX" anywhere in config.py, 43 missed the 10 roster-only tickers (9 had no company name, ON hidden by "HON:")."""
import json

import pytest

ROSTER = {"Technology": {"etf": "XLK", "tickers": ["AAPL"]}, "Semiconductors": {"etf": "SOXX", "tickers": ["ON"]},
          "Defense": {"etf": "ITA", "tickers": ["LMT"]}, "Homebuilders": {"etf": "ITB", "tickers": ["MHO"]},
          "Transportation": {"etf": "IYT", "tickers": ["DAL"]}, "RealEstate": {"etf": "XLRE", "tickers": ["O"]}}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from audit import _audit_core as core
    from audit import checks_sector as cs
    monkeypatch.setattr(cs, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cs, "flag", core.flag)

    def write(rel, text):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def run(check, roster=ROSTER):
        if roster is not None:
            write("data/tickers.json", json.dumps(roster))
        core.findings.clear()
        getattr(cs, f"check{check}")()
        return [(f[2], f[3], f[4]) for f in core.findings if f[0] == check]
    run.write = write
    return run


def test_check43_c_flags_a_near_miss_and_not_the_key_or_a_display_label(repo):
    repo.write("frontend/src/companyNames.js", 'export const N = { AAPL: "A", ON: "O", LMT: "L", MHO: "M", DAL: "D", O: "R" };\n')
    repo.write("backend/sector_regime.py", 'CYCLICAL = {"Technology", "Semiconductors", "Homebuilders", "Transportation", "RealEstate"}\nDEFENSIVE = {"Defense"}\n')
    repo.write("backend/x.py", 'a = "Semiconductor"\nb = "Semiconductors"\nc = "Real Estate"\nd = "Entry"\n')
    repo.write("frontend/src/y.jsx", "const s = 'Realestate';\n")
    out = repo(43)
    assert all(m.startswith("sub-check C:") and s == "WARNING" for s, _, m in out), out
    assert [(w, m.split("'")[1]) for _, w, m in out] == [("backend/x.py:1", "Semiconductor"),
                                                          ("frontend/src/y.jsx:1", "Realestate")], out


def test_an_unreadable_roster_is_a_warning_not_clean(repo):
    repo.write("data/tickers.json", "{not json")
    for check in (41, 42, 43, 57):
        out = repo(check, roster=None)
        assert out and out[0][0] == "WARNING" and "did not evaluate" in out[0][2], (check, out)


def test_check41_42_read_the_roster_etf(repo):
    assert repo(41) == [] and repo(42) == []
    bad = {**ROSTER, "Defense": {"etf": "XAR", "tickers": ["LMT"]}}
    bad.pop("Transportation")
    assert any("Defense ETF is 'XAR', not ITA" in m for _, _, m in repo(41, bad))
    assert any('"Transportation" missing from the roster' in m for _, _, m in repo(42, bad))


def test_check43_reads_roster_tickers_with_a_whole_symbol_match(repo):
    repo.write("frontend/src/companyNames.js", 'export const N = { AAPL: "Apple", HON: "Honeywell", LMT: "L", MHO: "M", DAL: "D", O: "Realty" };\n')
    repo.write("backend/sector_regime.py", 'CYCLICAL = {"Technology", "Semiconductors", "Homebuilders", "Transportation", "RealEstate"}\nDEFENSIVE = {"Defense"}\n')
    out = repo(43)
    assert [m.split()[1] for _, _, m in out] == ["ON"], out      # "HON:" no longer hides ON


def test_check57_reads_the_roster_keys(repo, monkeypatch):
    import backend.regime.ipo_sentiment as ipo
    monkeypatch.setattr(ipo, "SIC_TO_SECTOR", [((1, 2), "Technology"), ((3, 4), "Health Care")])
    out = repo(57)
    assert out[0][0] == "CRITICAL" and "Health Care" in out[0][2], out


def test_the_real_repo_is_clean_on_the_ported_checks():
    from audit import _audit_core as core
    from audit import checks_sector as cs
    found = []
    old = cs.flag
    cs.flag = lambda *a: found.append(a)
    try:
        for c in (cs.check41, cs.check42, cs.check43):
            c()
    finally:
        cs.flag = old
    assert found == [], found
