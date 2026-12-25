"""The watchlist's rows: the scheduler adds the names in recovery and takes them away, and what a person put there stays (2026-12-25)."""
import pytest

import backend.db as db


@pytest.fixture(autouse=True)
def empty():
    conn = db.get_db()
    conn.execute("DELETE FROM watchlist")
    conn.commit()
    conn.close()


def _rows():
    return {r["ticker"]: r["source"] for r in db.get_watchlist()}


def test_a_name_a_person_put_there_is_never_the_schedulers_again():
    db.upsert_watchlist("DIS", "Communication")
    db.upsert_watchlist("DIS", "Communication", source="manual")
    db.upsert_watchlist("DIS", "Communication")
    db.upsert_watchlist("WAB", "Industrials")
    assert _rows() == {"DIS": "manual", "WAB": "auto"}
    assert db.prune_watchlist_auto({"NVDA"}) == 1 and _rows() == {"DIS": "manual"}
    assert db.prune_watchlist_auto(set()) == 0


def test_the_newest_stands_first_and_a_name_can_be_taken_out_once():
    db.upsert_watchlist("DIS", "Communication")
    db.upsert_watchlist("WAB", "Industrials")
    conn = db.get_db()
    conn.execute("UPDATE watchlist SET added_at = '2026-12-01' WHERE ticker = 'WAB'")
    conn.commit()
    conn.close()
    assert [r["ticker"] for r in db.get_watchlist()] == ["DIS", "WAB"]
    assert db.remove_watchlist("DIS") and not db.remove_watchlist("DIS")
