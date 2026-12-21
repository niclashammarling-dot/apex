"""Reader-writer CI gate, part (a): a removed writer fails while a reader remains (2026-12-21; design: vault
raw/notes/2026-11/2026-11-02-apex-saturday-scopes-11-07.md § 12 result; INDEX "APEX reader-writer CI gate").

Founding case: 0b4f32d (05-03) renamed the signal-trace key etf_consecutive_days to etf_signed_streak and left
RegimeBayes.jsx reading the old name; the row was blank until 067593e (11-07). Run by CI after the function ratchet and
by scripts/ci_local.sh, both against the change gate's base."""
import subprocess
from pathlib import Path

import pytest

from audit import reader_writer as rw

ROOT = Path(__file__).resolve().parents[1]


def _repo(tmp_path):
    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)
    git("init", "-q")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")

    def commit(files):
        for name, text in files.items():
            p = tmp_path / name
            if text is None:
                p.unlink()
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        git("add", "-A")
        git("commit", "-q", "-m", "c", "--allow-empty")
        return subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
    return commit


def test_the_founding_rename_fails_on_its_own_commit():
    have = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", "0b4f32d~1^{commit}"], capture_output=True)
    if have.returncode != 0:
        pytest.skip("history before 0b4f32d not available (shallow clone)")
    assert rw.removed_writers("0b4f32d~1", "0b4f32d") == {
        "etf_consecutive_days": ["frontend/src/components/RegimeBayes.jsx"]}


def test_a_removed_key_fails_while_read_and_passes_once_ported(tmp_path):
    commit = _repo(tmp_path)
    base = commit({"backend/m.py": 'def f():\n    return {"zz_key": 1, "kept": 2}\n',
                   "frontend/src/C.jsx": "export const C = ({ d }) => <td>{d.zz_key}{d.kept}</td>;\n"})
    renamed = commit({"backend/m.py": 'def f():\n    return {"zz_new": 1, "kept": 2}\n'})
    assert rw.removed_writers(base, renamed, root=tmp_path) == {"zz_key": ["frontend/src/C.jsx"]}
    ported = commit({"frontend/src/C.jsx": "export const C = ({ d }) => <td>{d.zz_new}{d.kept}</td>;\n"})
    assert rw.removed_writers(base, ported, root=tmp_path) == {}


def test_a_dropped_column_fails_while_sql_and_tests_read_it(tmp_path):
    # R007: a test reading a name nothing writes any more is a reader, and fails with the code it tested.
    commit = _repo(tmp_path)
    base = commit({"backend/db.py": 'S = """CREATE TABLE IF NOT EXISTS t (\n  id INTEGER PRIMARY KEY,\n'
                                    '  zz_col TEXT,\n  UNIQUE(id)\n)"""\n',
                   "audit/chk.py": 'Q = "SELECT zz_col FROM t WHERE id = 1"\n',
                   "tests/test_t.py": 'def test_t(row):\n    assert row["zz_col"]\n'})
    dropped = commit({"backend/db.py": 'S = """CREATE TABLE IF NOT EXISTS t (\n  id INTEGER PRIMARY KEY\n)"""\n'})
    assert rw.removed_writers(base, dropped, root=tmp_path) == {"zz_col": ["audit/chk.py", "tests/test_t.py"]}


def test_prose_is_not_a_reader_and_legacy_is_left_out(tmp_path, monkeypatch):
    commit = _repo(tmp_path)
    base = commit({"backend/m.py": 'def f():\n    return {"zz_key": 1, "zz_old": 2}\n',
                   "backend/n.py": 'def g():\n    """zz_key used to be returned by f."""\n'
                                   '    # zz_key too\n    raise ValueError("no zz_key here")\n'
                                   'R = {"x": 1}\nY = R.get("zz_old")\n'})
    head = commit({"backend/m.py": 'def f():\n    return {}\n'})
    assert rw.removed_writers(base, head, root=tmp_path) == {"zz_old": ["backend/n.py"]}
    monkeypatch.setitem(rw.LEGACY, "zz_old", "test: an intended legacy read")
    assert rw.removed_writers(base, head, root=tmp_path) == {}


def test_the_cli_exits_1_on_a_hit(tmp_path, capsys):
    commit = _repo(tmp_path)
    base = commit({"backend/m.py": 'D = {"zz_key": 1}\n', "tests/test_m.py": 'V = D["zz_key"]\n'})
    head = commit({"backend/m.py": 'D = {}\n'})
    assert rw._gate(["--base", base, "--head", head], root=tmp_path) == 1
    assert "'zz_key'" in capsys.readouterr().out
    assert rw._gate(["--base", head, "--head", head], root=tmp_path) == 0


def test_each_legacy_name_has_a_reason():
    assert all(isinstance(v, str) and v for v in rw.LEGACY.values())


def test_a_write_moved_to_a_config_file_or_a_helper_is_still_a_write(tmp_path):
    # The 12-21 corpus run's two false hits: b3406dad moved the config keys into data/demo_config.json, and 77545efd
    # moved states["earnings"] = ... into lock_codes.put(states, "earnings", ...). Neither removed its writer.
    commit = _repo(tmp_path)
    base = commit({"backend/cfg.py": 'D = {"zz_hold": 1}\n', "backend/st.py": 'def f(s):\n    s["zz_state"] = 1\n',
                   "frontend/src/C.jsx": "export const C = ({ c }) => <td>{c.zz_hold}{c.zz_state}</td>;\n"})
    head = commit({"backend/cfg.py": "D = {}\n", "data/demo_config.json": '{"book": {"zz_hold": 1}}',
                   "backend/st.py": 'def f(s):\n    put(s, "zz_state", 1)\n'})
    assert rw.removed_writers(base, head, root=tmp_path) == {}


def test_compared_values_absence_asserts_fstring_fragments_and_js_builtins_are_not_reads():
    # The 12-21 corpus run's false hits: l1_threshold / insider_cluster ("x" not in row), executed (== "executed"),
    # lock (f"lock{lid}_..."), floor (Math.floor).
    py = ('assert "zz_a" not in row\nok = kind == "zz_b"\nk = f"zz_c{n}_x"\nv = row["zz_d"]\nw = "zz_e" in row\n')
    assert rw.reads_in("tests/t.py", py) & {"zz_a", "zz_b", "zz_c", "zz_d", "zz_e"} == {"zz_d", "zz_e"}
    assert "floor" not in rw.reads_in("frontend/src/C.jsx", "const m = Math.floor(s / 60) + d.zz_f;\n")
