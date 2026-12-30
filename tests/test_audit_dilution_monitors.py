"""CHECK 67/68/69 (and the shared _dilution_monitor): a floor breach is attributed to the added
tickers only when the composite without them clears the floor (2026-10-21). On 10-20 all three
fired CRITICAL with "Action: remove …" while the original tickers alone sat below the same floor
(Industrials: added 0.307, original 0.302), and the market-wide suppression had lapsed because its
60-day peak window had rolled past the decline."""
import sqlite3
from datetime import datetime, timedelta, timezone

from audit import _audit_core as core
from audit import checks_sector as cs


def _db(tmp_path, avg, scores):
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data" / "apex.db")
    con.execute("CREATE TABLE sector_snapshots (sector TEXT, avg_score REAL, timestamp TEXT)")
    con.execute("CREATE TABLE signals (ticker TEXT, sector TEXT, signal_score REAL, timestamp TEXT)")
    now = datetime.now(timezone.utc)
    con.execute("INSERT INTO sector_snapshots VALUES ('Industrials', ?, ?)", (avg, now.isoformat()))
    con.executemany("INSERT INTO signals VALUES (?, 'Industrials', ?, ?)",
                    [(t, s, (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")) for t, s in scores.items()])
    con.commit()
    con.close()


def _run(monkeypatch, tmp_path):
    monkeypatch.setattr(cs, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "idle", [])
    monkeypatch.setattr(cs, "flag", core.flag)
    monkeypatch.setattr(cs, "_decline_cache", {"v": (False, "test: no market-wide decline")})
    cs.check67()
    return [(f[2], f[4]) for f in core.findings if f[0] == 67]


ORIG = {"CAT": 0.30, "DE": 0.31, "GE": 0.30, "HON": 0.30, "UNP": 0.30}


def test_level_breach_is_nothing_to_judge_not_a_removal(monkeypatch, tmp_path):
    """INFO every night from 2026-10-21 to 12-22; its own state since (nothing_to_judge): the level is not the additions'."""
    _db(tmp_path, 0.304, {**ORIG, "ETN": 0.31, "PWR": 0.30, "TT": 0.31})
    assert _run(monkeypatch, tmp_path) == []
    assert [(i[0], "removing them would not clear it" in i[3]) for i in core.idle] == [(67, True)]


def test_breach_caused_by_the_additions_stays_critical(monkeypatch, tmp_path):
    # Originals at 0.60, additions at 0.10: without them the composite clears 0.48.
    _db(tmp_path, 0.41, {t: 0.60 for t in ORIG} | {"ETN": 0.10, "PWR": 0.10, "TT": 0.10})
    out = _run(monkeypatch, tmp_path)
    assert [s for s, _ in out] == ["CRITICAL"] and "Without ETN/PWR/TT: 0.5975" in out[0][1]


def test_no_recent_signals_keeps_the_severity_and_says_so(monkeypatch, tmp_path):
    _db(tmp_path, 0.30, {})
    out = _run(monkeypatch, tmp_path)
    assert [s for s, _ in out] == ["CRITICAL"] and "not computable" in out[0][1]


def test_the_market_wide_decline_reads_each_sectors_newest_level_and_its_peak(monkeypatch, tmp_path):
    """The question itself, which every test above answers for it. Two of three sectors stand under three quarters of their own peak."""
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data" / "apex.db")
    con.execute("CREATE TABLE sector_snapshots (sector TEXT, avg_score REAL, timestamp TEXT)")
    at = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    con.executemany("INSERT INTO sector_snapshots VALUES (?, ?, ?)", [
        ("Defense", 0.80, at(30)), ("Defense", 0.20, at(1)), ("Defense", 0.75, at(10)),       # the newest is neither the last written nor the lowest day's
        ("Energy", 0.70, at(20)), ("Energy", 0.50, at(1)),
        ("Finance", 0.95, at(90)), ("Finance", 0.60, at(20)), ("Finance", 0.58, at(1))])        # its peak lies outside the sixty days
    con.commit()
    monkeypatch.setattr(cs, "REPO", tmp_path)
    monkeypatch.setattr(cs, "_decline_cache", {})
    suppress, words = cs._market_wide_decline()
    assert suppress is True and words.startswith("2/3 sectors") and "Defense, Energy" in words
    # and it goes over the table a fixed number of times, not once for each of its rows (200 s of the audit, 2026-12-30)
    plan = " ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + cs._LEVEL_AND_PEAK, ("-60 days",)))
    con.close()
    assert "CORRELATED" not in plan and "SCAN" in plan


def test_check63_uses_the_same_rule(monkeypatch, tmp_path):
    # CHECK 63 (Healthcare, ISRG/TMO) shares _dilution_monitor since 2026-10-21.
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data" / "apex.db")
    con.execute("CREATE TABLE sector_snapshots (sector TEXT, avg_score REAL, timestamp TEXT)")
    con.execute("CREATE TABLE signals (ticker TEXT, sector TEXT, signal_score REAL, timestamp TEXT)")
    now = datetime.now(timezone.utc)
    con.execute("INSERT INTO sector_snapshots VALUES ('Healthcare', 0.50, ?)", (now.isoformat(),))
    ts = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    con.executemany("INSERT INTO signals VALUES (?, 'Healthcare', ?, ?)",
                    [(t, 0.50, ts) for t in ("LLY", "UNH", "JNJ", "ABT", "MRK")] + [("ISRG", 0.50, ts), ("TMO", 0.50, ts)])
    con.commit(); con.close()
    monkeypatch.setattr(cs, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "idle", [])
    monkeypatch.setattr(cs, "flag", core.flag)
    monkeypatch.setattr(cs, "_decline_cache", {"v": (False, "")})
    cs.check63()
    assert core.findings == [] and [(i[0], "without ISRG/TMO" in i[3]) for i in core.idle] == [(63, True)]
