"""Reader-writer CI gate, part (b): every field a frontend/src card reads off an object has a backend source
(2026-12-18; design: vault raw/notes/2026-11/2026-11-02-apex-saturday-scopes-11-07.md § 12 result).

The 11-07 inventory found three blanks, all fixed: `timestamp_exit` (born 05-12), `pnl_pct` on the live card, and
`etf_consecutive_days` (renamed 05-09). This test keeps the set empty: a card that reads a name no backend source
produces fails at birth. A name that is not an API field goes into audit/reader_writer.NOT_API with its reason."""
import sqlite3
import subprocess
from pathlib import Path

import pytest

from audit import reader_writer as rw

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def universe(tmp_path_factory):
    import backend.db as db
    path = tmp_path_factory.mktemp("schema") / "schema.db"
    old = db.DB_PATH
    db.DB_PATH = path
    try:
        db.init_db()
    finally:
        db.DB_PATH = old
    conn = sqlite3.connect(path)
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    cols = {t: {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in tables}
    conn.close()
    return rw.backend_universe(cols)


def test_every_frontend_field_has_a_backend_source(universe):
    assert rw.inventory_a(universe) == {}, "frontend reads with no backend source (add a writer, fix the name, or " \
                                           "list a non-API name in audit/reader_writer.NOT_API with its reason)"


def test_a_planted_reader_is_caught(universe, tmp_path):
    card = tmp_path / "frontend/src/components/Planted.jsx"
    card.parent.mkdir(parents=True)
    card.write_text("export const C = ({ t }) => <td>{t.zz_planted_reader}</td>;\n")
    assert rw.inventory_a(universe, root=tmp_path) == {"frontend/src/components/Planted.jsx": ["zz_planted_reader"]}


def test_the_founding_blank_is_caught_on_its_parent(universe):
    # timestamp_exit: LiveTradeLog.jsx read it from 05-12 until 39db75f; no backend source has produced it.
    parent = subprocess.run(["git", "-C", str(ROOT), "show", "39db75f~1:frontend/src/components/LiveTradeLog.jsx"],
                            capture_output=True, text=True)
    if parent.returncode != 0:
        pytest.skip("history before 39db75f not available (shallow clone)")
    assert "timestamp_exit" in rw.frontend_reads(parent.stdout) and "timestamp_exit" not in universe


def test_each_not_api_name_has_a_reason():
    assert all(isinstance(v, str) and v for v in rw.NOT_API.values())
