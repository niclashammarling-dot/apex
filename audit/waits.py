"""Rows that wait for something to happen, and whether it has (CHECK 115, built 2026-12-25; Niclas 2026-12-16: "Pending behöver en aktiv
kontroll, inte en sovande vakt"; vault raw/notes/2026-12/2026-12-22-apex-waiting-rows-get-an-active-watcher-scope.md).

A row that waits had no reader for the day its condition came: of 45 such rows read by hand on 2026-12-22 five waited for what had already
happened. So the row says what it waits for in a form this file can ask, `wakes(<form> <what>)`, and is asked every night. More than one:
all must hold.

  rows GAP-8, GAP-9, M5       each is answered on the map (audit/question_map.py); a missing row (M) is, once it has left the map
  count <table> <where> >= N  so many rows in data/apex.db, read-only; a table backend/db_schema.py makes at its next start holds none yet
  files <glob> >= N           so many files under the repository
  file <repo>:<path>:<regex>  the text is there (repo: apex or vault); `absent` the text, or the file, is gone
  date "<INDEX title>"        a day on that INDEX row, which has its own readers: it never wakes here, and is unread when the row is gone
  words <what>                no machine can tell: listed, and read at the Monday planning

Which rows wait: SIGNAL_REGISTER.md's `parked` and `open, **gated**` rows, and the vault INDEX's APEX rows with an open `[gate: …]`.
States: waiting (with how far), woken, unreadable, and asleep, a row that waits and does not say for what. A woken row stays woken until its
own text changes: it is given its day or parked anew, never closed by its waking.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REGISTER = "backend/backtest/SIGNAL_REGISTER.md"
FORM = re.compile(r"wakes\((rows|count|files|file|absent|date|words) ([^()]*)\)")
GATE = re.compile(r"`\[gate:.*?\]`")
OVER = re.compile(r"→ (?:woke|opened|resolved|superseded|done|dropped|struck|answered|closed)")


def waiting_rows(register: str, index: str) -> list[tuple[str, str, str]]:
    """(where, the row's name, the text that says what it waits for) for every row that waits."""
    out = []
    for line in register.splitlines():
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        if re.match(r"\| S\d+b? \|", line) and len(c) > 4 and re.match(r"\W*(?:parked\b|open, \**gated\b)", c[4]):
            out.append((REGISTER, c[0], c[4]))
    for line in index.splitlines():
        if m := re.match(r"- \*\*(APEX.*?)\*\*", line):
            tags = [t for t in GATE.findall(line) if not OVER.search(t)]
            if tags:
                out.append(("vault wiki/_index/INDEX.md", m[1], " ".join(tags)))
    return out


def _rows(what: str, states: dict[str, bool]) -> tuple[str, str]:
    names = [x.strip() for x in what.split(",")]
    unknown = [n for n in names if n not in states and not re.fullmatch(r"M\d+", n)]
    if unknown:
        return "unreadable", f"{', '.join(unknown)} stand(s) nowhere on the map"
    left = [n for n in names if not states.get(n, True)]             # an M row off the map has its own register row now
    return ("waiting", f"{len(names) - len(left)} of {len(names)} answered, left: {', '.join(left)}") if left else ("woken", f"{', '.join(names)} answered")


def _made() -> str:
    """The code that makes the tables."""
    file = REPO / "backend/db_schema.py"
    return file.read_text(encoding="utf-8") if file.exists() else ""


def _count(what: str, db: Path) -> tuple[str, str]:
    m = re.fullmatch(r"(\w+) (.+) >= (\d+)", what.strip())
    if not m:
        return "unreadable", f"`count {what}` is not `<table> <where> >= N`"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (m[1],)).fetchone() and f"CREATE TABLE IF NOT EXISTS {m[1]} (" in _made():
            return "waiting", f"0 of {m[3]}, and no table before the backend's next start"
        n = con.execute(f"SELECT COUNT(*) FROM {m[1]} WHERE {m[2]}").fetchone()[0]
    finally:
        con.close()
    return ("woken" if n >= int(m[3]) else "waiting"), f"{n} of {m[3]}"


def _files(what: str) -> tuple[str, str]:
    m = re.fullmatch(r"(\S+) >= (\d+)", what)
    if not m:
        return "unreadable", f"`files {what}` is not `<glob> >= N`"
    n = sum(1 for _ in REPO.glob(m[1]))
    return ("woken" if n >= int(m[2]) else "waiting"), f"{n} of {m[2]} files"


def _text(form: str, what: str, vault: Path) -> tuple[str, str]:
    repo, path, pattern = what.split(":", 2)
    file = {"apex": REPO, "vault": vault}[repo] / path
    if form == "file" and not file.exists():
        return "unreadable", f"{repo}:{path} is not there"
    hit = file.exists() and re.search(pattern, file.read_text(encoding="utf-8", errors="replace"), re.M)
    return ("woken" if bool(hit) is (form == "file") else "waiting"), f"`{pattern}` {'stands' if hit else 'does not stand'} in {path}"


def state(text: str, *, states: dict[str, bool], db: Path, vault: Path, titles: set[str]) -> tuple[str, str]:
    """(asleep | unreadable | waiting | woken, how far) for one row's text."""
    said = []
    for form, what in FORM.findall(text):
        what = what.strip()
        try:
            if form == "rows":
                said.append(_rows(what, states))
            elif form == "count":
                said.append(_count(what, db))
            elif form == "files":
                said.append(_files(what))
            elif form in ("file", "absent"):
                said.append(_text(form, what, vault))
            elif form == "date":
                title = what.strip('"')
                said.append(("waiting", f'a day on INDEX "{title}"') if any(t.startswith(title) for t in titles) else ("unreadable", f'no INDEX row "{title}"'))
            else:
                said.append(("waiting", what))
        except (sqlite3.Error, OSError, ValueError, KeyError, re.error) as e:
            said.append(("unreadable", f"`{form} {what}`: {type(e).__name__}: {e}"))
    if not said:
        return "asleep", "it does not say what it waits for: `wakes(…)`, audit/waits.py"
    worst = next(s for s in ("unreadable", "waiting", "woken") if any(a == s for a, _ in said))
    return worst, "; ".join(t for a, t in said if a == worst)


def read(register: str, index: str, vault: Path, db: Path, states: dict[str, bool]) -> list[dict]:
    titles = set(re.findall(r"^- \*\*(.+?)\*\*", index, re.M))
    out = []
    for where, name, text in waiting_rows(register, index):
        s, how = state(text, states=states, db=db, vault=vault, titles=titles)
        out.append({"where": where, "row": name, "state": s, "how": how})
    return out


def map_states() -> dict[str, bool]:
    """{row: answered} for every row on the pyramid."""
    from audit import question_map as qm
    return {r["ref"]: bool(r["answered"]) for q in qm.build()["questions"].values() for r in q["rows"]}
