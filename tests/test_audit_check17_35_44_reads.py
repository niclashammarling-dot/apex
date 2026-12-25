"""CHECKs 17, 35 and 44: a failed database read is "did not evaluate" with its error, a missing table keeps its
"never ran" reading (2026-12-07, item 6b, R175's form; vault raw/notes/2026-12/2026-12-02-apex-saturday-12-05-order.md
§ The sqlite3 error class). Until then any OperationalError read as "table missing", so a locked or corrupt database
named the wrong cause (CHECK 44 at CRITICAL), and CHECK 44's sub-check B skipped a date whose read failed."""
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest

MONDAY = date(2026, 12, 7)


@pytest.fixture
def run(tmp_path, monkeypatch):
    from audit import _audit_core as core
    from audit import checks_data as cd
    (tmp_path / "data").mkdir()

    class _Monday(date):
        @classmethod
        def today(cls):
            return MONDAY
    monkeypatch.setattr(cd, "date", _Monday)                 # 17 and 35 are silent at weekends
    monkeypatch.setattr(cd, "REPO", tmp_path)
    monkeypatch.setattr(core, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cd, "flag", core.flag)

    def go(num, sql=(), junk=False):
        db = tmp_path / "data/apex.db"
        if db.exists():
            db.unlink()
        if junk:
            db.write_bytes(b"not a database" * 100)
        else:
            conn = sqlite3.connect(db)
            for q, *args in sql:
                conn.execute(q, *args)
            conn.commit()
            conn.close()
        core.findings.clear()
        getattr(cd, f"check{num}")()
        return [(f[2], f[4]) for f in core.findings if f[0] == num]
    return go


def test_check17_a_missing_table_reads_never_ran(run):
    assert run(17) == [("WARNING", "sentiment_cache table missing — pre-fetch has never run")]


def test_check17_a_non_database_does_not_evaluate(run):
    out = run(17, junk=True)
    assert len(out) == 1 and out[0][1].startswith("did not evaluate: DatabaseError")


def test_check17_reads_a_fresh_cache(run):
    now = datetime.now(timezone.utc).isoformat()
    out = run(17, [("CREATE TABLE sentiment_cache (ticker TEXT, fetched_at TEXT)",),
                   ("INSERT INTO sentiment_cache VALUES ('AAPL', ?)", (now,))])
    assert not [o for o in out if "did not evaluate" in o[1] or "missing" in o[1]]


def test_check35_a_missing_table_reads_never_ran(run):
    out = run(35)
    assert [o[1].split(" table missing")[0] for o in out] == ["lock4_pcr_history", "pcr_history_alpaca"]


def test_check35_reads_the_table_that_decides_too(run):
    """Alpaca's is the one L5 decides by from 2026-12-28; until 2026-12-25 only yfinance's was read here."""
    today = date.today().isoformat()
    out = run(35, [("CREATE TABLE lock4_pcr_history (date TEXT)",), ("INSERT INTO lock4_pcr_history VALUES (?)", (today,)),
                   ("CREATE TABLE pcr_history_alpaca (date TEXT)",), ("INSERT INTO pcr_history_alpaca VALUES ('2026-11-23')",)])
    assert len(out) == 1 and out[0][0] == "WARNING" and out[0][1].startswith("last Alpaca observation is from 2026-11-23")


def test_check35_a_missing_column_does_not_read_as_a_missing_table(run):
    """The parent read every OperationalError, this one included, as "never run"."""
    out = run(35, [("CREATE TABLE lock4_pcr_history (pcr REAL)",), ("CREATE TABLE pcr_history_alpaca (pcr REAL)",)])
    assert len(out) == 2 and all(o[1].startswith("did not evaluate: OperationalError: no such column: date") for o in out)


def test_check44_a_missing_table_is_critical_never_ran(run):
    out = run(44)
    assert len(out) == 1 and out[0][0] == "CRITICAL" and "table missing" in out[0][1]


def test_check44_a_non_database_is_a_warning_not_a_critical(run):
    out = run(44, junk=True)
    assert out == [("WARNING", out[0][1])] and out[0][1].startswith("did not evaluate: DatabaseError")


def test_check44_one_bucket_over_20_dates_still_warns(run):
    """The read was restructured into one connection: sub-check B still fires on its own case."""
    today = date.today()
    rows = [((today - timedelta(days=k)).isoformat(), s, 0.8) for k in range(20) for s in ("A", "B", "C")]
    out = run(44, [("CREATE TABLE sector_posterior_history (date TEXT, sector TEXT, posterior REAL)",),
                   *[("INSERT INTO sector_posterior_history VALUES (?, ?, ?)", r) for r in rows]])
    assert out and out[0][0] == "WARNING" and "all in bucket 'bull'" in out[0][1]
