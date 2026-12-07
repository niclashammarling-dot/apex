"""db.get_ticker_thresholds in R175's form (2026-12-07): "no such table" is the not-yet-calibrated state and reads {};
any other database error raises instead of reading as "no calibration" (found by the handled-exception census probe,
vault raw/notes/2026-12/2026-12-07-apex-handled-exception-census-probe.md). The failure is induced on the real
function with a real sqlite3 error."""
import sqlite3

import pytest

from backend import db


class _Conn:
    def __init__(self, err):
        self.err = err

    def execute(self, *a):
        raise self.err

    def close(self):
        pass


def test_no_table_yet_reads_as_no_calibration(monkeypatch):
    monkeypatch.setattr(db, "get_db", lambda: _Conn(sqlite3.OperationalError("no such table: ticker_thresholds")))
    assert db.get_ticker_thresholds() == {}


@pytest.mark.parametrize("err", [sqlite3.OperationalError("database is locked"),
                                 sqlite3.DatabaseError("database disk image is malformed")])
def test_any_other_database_error_raises(monkeypatch, err):
    # Fails on the parent: it returned {} and the gate ran on the default threshold.
    monkeypatch.setattr(db, "get_db", lambda: _Conn(err))
    with pytest.raises(type(err)):
        db.get_ticker_thresholds()


def test_saved_thresholds_are_read_back():
    db.save_ticker_thresholds({"Technology": 0.71})
    assert db.get_ticker_thresholds()["Technology"] == 0.71


def test_the_sector_regime_path_no_longer_reads_a_database_error_as_no_calibration(monkeypatch):
    # Fails on the parent: sector_regime._get_ticker_thresholds caught it and returned {}.
    from backend import sector_regime
    monkeypatch.setattr(db, "get_db", lambda: _Conn(sqlite3.OperationalError("database is locked")))
    with pytest.raises(sqlite3.OperationalError):
        sector_regime._get_ticker_thresholds()
    monkeypatch.setattr(db, "get_db", lambda: _Conn(sqlite3.OperationalError("no such table: ticker_thresholds")))
    assert sector_regime._get_ticker_thresholds() == {}
