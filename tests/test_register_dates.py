"""Register forward dates point to the INDEX tag they quote (audit/register_dates.py, CHECK 103; 2026-11-29, R154 (b)).

Founding cases as positive controls: S22's "Scope vault INDEX 2026-12-05" with no INDEX line (11-23); QUESTIONS.md M5's
"scope 2026-10-31" with no pointer (11-23); M14's "build APEX Saturday 2026-12-05" after R137 a parked the trial store
(11-27), where the quoted entry carries only a gate. The id-collision case is the reason for the pointer form: another
entry that names the same id and carries the date does not pair the line.

The INDEX is read through the vault's entries.py. CI has no vault, so these tests build a minimal one in tmp_path whose
entries.py has the same three functions; the last test reads the real vault and is skipped by name where it is absent.
"""
import subprocess
from datetime import date

import pytest

from audit import register_dates as rd

TODAY = date(2026, 11, 29)

FAKE_ENTRIES = '''
import re
def section_entries(text, heading):
    m = re.search(r"^## " + re.escape(heading) + r"[^\\n]*\\n(.*?)(?=^## |\\Z)", text, re.S | re.M)
    if not m:
        return None
    out = []
    for ln in m.group(1).split("\\n"):
        if ln.startswith("- "):
            out.append(ln)
        elif ln.startswith("  ") and out:
            out[-1] += "\\n" + ln
    return out
def open_text(entry, root=None):
    return re.sub(r"`?\\[[^\\]]*→ resolved[^\\]]*\\]`?", "", entry)
def bracket_spans(line):
    return re.findall(r"\\[[^\\]]*\\]", line)
'''

INDEX = """# INDEX

## Pending Commitments

- **APEX M4 reset path: a Settings button that resets a drawdown halt after confirmation** text. `[ready: APEX Saturday 2026-12-05: scope ruling; review 2026-12-05]`
- **APEX: three proposals from Niclas's overview, adopted 2026-10-21** the trial store. `[gate: parked by R137 a; wakes when Q-DAT's open rows are answered]`
- **APEX M5 survivorship-free universe: scope** names M14 too. `[ready: APEX Saturday, M5 (A) before the trial store; review 2026-12-05]`
- **APEX config readers via `.get()` on the money path** the demo half.
  - demo sub-bullet `[ready: APEX Saturday 2026-12-12; review 2026-12-12]`
- **APEX old row** `[ready: was 2026-12-19 → resolved 2026-11-20]`

## Pending Review
"""


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "Vault" / "scripts").mkdir(parents=True)
    (tmp_path / "Vault" / "scripts" / "entries.py").write_text(FAKE_ENTRIES)
    (tmp_path / "wiki" / "_index").mkdir(parents=True)
    (tmp_path / "wiki" / "_index" / "INDEX.md").write_text(INDEX)
    return tmp_path


def _check(vault, rel, line, today=TODAY):
    found, skipped = rd.problems([(rel, 7, line)], today, vault)
    assert skipped is None
    return [m for _, _, m in found]


def test_a_quoted_entry_whose_open_tag_carries_the_date_passes(vault):
    line = '| M4 | stop rule | G7 | a Settings button is filed for 2026-12-05 (vault INDEX "APEX M4 reset path") |'
    assert _check(vault, "audit/QUESTIONS.md", line) == []


def test_a_sub_bullet_tag_and_a_title_with_backticks_pair(vault):
    line = '| M12 | one value | Q-OPS | vault INDEX "APEX config readers via .get() on the money path", APEX Saturday 2026-12-12 |'
    assert _check(vault, "audit/QUESTIONS.md", line) == []


def test_the_s22_case_a_date_with_no_pointer_is_refused(vault):
    out = _check(vault, "backend/backtest/SIGNAL_REGISTER.md", "| S22 | VIX bonus | ledger | open | Scope vault INDEX 2026-12-05. |")
    assert out == [('S22: 2026-12-05 is a forward date and the line quotes no INDEX title '
                    '(write `vault INDEX "<title>"` beside it, or strike or correct the date)')]


def test_the_m5_case_is_refused_on_the_day_it_was_written(vault):
    out = _check(vault, "audit/QUESTIONS.md", "| M5 | survivorship | Q-DAT | scope 2026-10-31 |", today=date(2026, 10, 25))
    assert len(out) == 1 and out[0].startswith("M5: 2026-10-31 is a forward date")


def test_the_m14_case_a_parked_entry_carries_no_open_tag(vault):
    line = '| M14 | trial store | Q-VER | build APEX Saturday 2026-12-05 (vault INDEX "APEX: three proposals from Niclas") |'
    out = _check(vault, "audit/QUESTIONS.md", line)
    assert len(out) == 1 and out[0].startswith("M14: 2026-12-05 is in no open tag of the quoted INDEX entry (APEX: three proposals")


def test_an_id_named_by_another_entry_with_the_date_does_not_pair(vault):
    # the M5 entry names M14 and carries 2026-12-05 in an open tag; row-id pairing passed this, the pointer form does not
    line = "| M14 | trial store | Q-VER | build APEX Saturday 2026-12-05 |"
    assert len(_check(vault, "audit/QUESTIONS.md", line)) == 1


def test_a_pointer_to_no_entry_and_a_closed_tag_are_refused(vault):
    out = _check(vault, "audit/QUESTIONS.md", '| M1 | x | G1 | 2026-12-05 (vault INDEX "APEX no such row") |')
    assert out == ['M1: 2026-12-05: INDEX "APEX no such row" names no Pending Commitments entry']
    out = _check(vault, "audit/QUESTIONS.md", '| M2 | x | G3 | read 2026-12-19 (vault INDEX "APEX old row") |')
    assert len(out) == 1 and "in no open tag" in out[0]


def test_records_pass_past_today_and_struck_dates(vault):
    assert _check(vault, "audit/QUESTIONS.md", "| M7 | x | Q-VER | ruled 2026-11-23, review 2026-11-29 |") == []
    assert _check(vault, "backend/backtest/SIGNAL_REGISTER.md", "| S22 | x | y | ~~Scope vault INDEX 2026-12-05~~ (no such line) |") == []


def test_production_gap_rows_are_named_gap_n(vault):
    out = _check(vault, "backend/backtest/PRODUCTION_GAP.md", "| 33 | reset path | live | filed 2026-12-05 |")
    assert out[0].startswith("GAP-33: 2026-12-05")
    assert rd.row_id("audit/QUESTIONS.md", "prose without a table") == "(no row id)"


def test_no_forward_date_never_reads_the_vault(tmp_path):
    assert rd.problems([("audit/QUESTIONS.md", 1, "| M7 | ruled 2026-11-23 |")], TODAY, tmp_path / "absent") == ([], None)


def test_no_vault_is_skipped_by_name_not_clean(tmp_path):
    found, skipped = rd.problems([("audit/QUESTIONS.md", 1, "| M4 | 2026-12-05 |")], TODAY, tmp_path / "absent")
    assert found == [] and skipped.startswith(f"no vault at {tmp_path / 'absent'} (1 register line(s)")


def test_index_without_the_section_raises(vault):
    (vault / "wiki" / "_index" / "INDEX.md").write_text("# INDEX\n\n## Other\n")
    with pytest.raises(ValueError, match="no '## Pending Commitments' section"):
        rd.index_entries(vault, rd.load_vault_lib(vault))


def test_load_vault_lib_without_entries_raises(tmp_path):
    with pytest.raises((ImportError, FileNotFoundError)):
        rd.load_vault_lib(tmp_path)


def test_register_lines_reads_the_three_registers_and_refuses_a_missing_one(tmp_path):
    lines = rd.register_lines()
    assert {r for r, _, _ in lines} == set(rd.REGISTERS)
    with pytest.raises(FileNotFoundError, match="register missing: audit/QUESTIONS.md"):
        rd.register_lines(tmp_path)


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_staged_added_lines_reads_only_added_register_lines(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    q = tmp_path / "audit" / "QUESTIONS.md"
    q.parent.mkdir()
    q.write_text("| id |\n| M1 | old 2026-12-05 |\n")
    (tmp_path / "other.md").write_text("x\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    q.write_text("| id |\n| M1 | old 2026-12-05 |\n| M2 | new 2026-12-12 |\n")
    (tmp_path / "other.md").write_text("y 2026-12-30\n")
    _git(tmp_path, "add", "-A")
    assert rd.staged_added_lines(tmp_path) == [("audit/QUESTIONS.md", 3, "| M2 | new 2026-12-12 |")]


def test_main_exit_codes(vault, monkeypatch, capsys):
    monkeypatch.setenv("APEX_VAULT", str(vault))
    monkeypatch.setattr(rd, "staged_added_lines", lambda repo=rd.REPO: [("audit/QUESTIONS.md", 3, "| M2 | 2026-12-05 |")])
    assert rd.main(["--staged", "--today", "2026-11-29"]) == 1
    assert "refused, 1 forward date(s)" in capsys.readouterr().err
    monkeypatch.setattr(rd, "register_lines", lambda repo=rd.REPO: [("audit/QUESTIONS.md", 3, "| M2 | 2026-11-01 |")])
    assert rd.main(["--all", "--today", "2026-11-29"]) == 0
    monkeypatch.setenv("APEX_VAULT", str(vault / "absent"))
    assert rd.main(["--staged", "--today", "2026-11-29"]) == 0
    assert "skipped: no vault at" in capsys.readouterr().err
    assert rd.main([]) == 2
    monkeypatch.setenv("APEX_VAULT", str(vault))
    (vault / "Vault" / "scripts" / "entries.py").write_text("raise RuntimeError('broken reader')\n")
    assert rd.main(["--staged", "--today", "2026-11-29"]) == 2
    assert "could not be read (RuntimeError: broken reader)" in capsys.readouterr().err
    monkeypatch.delenv("APEX_VAULT")
    assert rd.vault_root() == rd.DEFAULT_VAULT


def _run103(monkeypatch, **kw):
    from audit import _audit_core as core
    from audit import checks_code as cc
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cc, "flag", core.flag)
    cc.check103(**kw)
    return [(f[2], f[3], f[4]) for f in core.findings if f[0] == 103], list(core.skipped)


def test_check103_warns_on_the_m14_case(vault, monkeypatch):
    line = '| M14 | trial store | Q-VER | build APEX Saturday 2026-12-05 (vault INDEX "APEX: three proposals") |'
    out, _ = _run103(monkeypatch, lines=[("audit/QUESTIONS.md", 99, line)], today=TODAY, vault=vault)
    warn = [o for o in out if o[0] == "WARNING"]
    assert len(warn) == 1 and warn[0][1] == "audit/QUESTIONS.md:99" and warn[0][2].startswith("M14: 2026-12-05 is in no open tag")
    assert any(o[0] == "INFO" and o[2].startswith("1 register line(s) with a forward date in 1 lines; 1 date(s)") for o in out)


def test_check103_skips_by_name_without_a_vault_and_warns_on_a_broken_reader(vault, monkeypatch, tmp_path):
    out, skipped = _run103(monkeypatch, lines=[], today=TODAY, vault=tmp_path / "absent")
    assert out == [] and skipped and skipped[0][0] == 103
    (vault / "Vault" / "scripts" / "entries.py").write_text("raise RuntimeError('broken reader')\n")
    out, _ = _run103(monkeypatch, lines=[("audit/QUESTIONS.md", 1, "| M4 | 2026-12-05 |")], today=TODAY, vault=vault)
    assert out[0][0] == "WARNING" and "could not read the registers or the vault INDEX: RuntimeError: broken reader" in out[0][2]


def test_check103_is_in_the_nightly_run_and_the_hook_runs_the_staged_form():
    import inspect

    from audit import checks_code as cc
    assert "check103()" in inspect.getsource(cc.run)
    hook = (rd.REPO / "scripts" / "git-hooks" / "pre-commit").read_text()
    assert "-m audit.register_dates --staged" in hook


@pytest.mark.skipif(not rd.index_path(rd.vault_root()).exists(), reason="no vault on this machine (CI): the real INDEX is not read")
def test_the_real_index_reads_through_the_vaults_own_reader():
    # format compatibility only: whether the registers are paired today is CHECK 103's nightly question, not the suite's
    ents = rd.index_entries(rd.vault_root(), rd.load_vault_lib(rd.vault_root()))
    assert len(ents) > 50 and any(tags for _, tags in ents)
    assert all(t and "**" not in t for t, _ in ents)
