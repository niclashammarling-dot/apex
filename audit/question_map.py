"""
The question map (audit/QUESTIONS.md) read into the pyramid (Niclas 2026-10-21: "underhållas
automatiskt utifrån det arbete vi gör … siffrorna ska komma ur vårt arbete med att kartlägga hur vi
får svar på alla våra frågor").

Each question's references are resolved against the registers they name, each row gets a state read
from its register, and each question rolls up to answered / partial / open. Nothing here holds a
state of its own: the map holds the questions, the registers hold the rows.

Row states (QUESTIONS.md § Derivation):
  S        signal register first status word; adopted/discarded answered. `parked` waits for what its row names and is its own
           state, not answered (2026-12-25). A word outside S_WORDS or GAP_WORDS is no state: unknown_words lists it, and
           tests/test_question_map.py refuses it (S51 stood as "struck" on 12-24 and was read as open)
  GAP      PRODUCTION_GAP parity column first word; yes/closed/n/a answered; a row whose parity cell carries
           `kept: R-nnn (why)` reads "kept", answered (R183: a ruling accepted its measured bound)
  CHECK    audit/state/latest.json: evaluated with no WARNING/CRITICAL finding answered; `idle` (ran, nothing due to
           judge, 2026-12-16) is its own state and open, never clean. "clean, fired only in its test" (2026-12-25): answered, since
           every check has a test that makes it fire, but no run since 2026-09-12 has seen it do so (audit/state/fired.json)
  PARAM    every number something that runs steers by, in the layer it acts in (`PARAM-*`, audit/parameters.py ACTS_IN,
           2026-12-25), of one tier (PARAM-money) or by name (PARAM:<name>). Its state is its PARAMETERS.json kind; reviews live on
           INDEX (R132). Answered by kind except a money-tier chosen value (R183 a, 2026-12-09): "unmeasured", open, until its
           review records a measurement or a ruling keeps it ("kept", answered; PARAMETERS.json `kept: "R-nnn (why)"`). One nobody
           has written a source for is "no source", open; one that no code reads is "read by nothing", open. A finished test's
           constants stand in no layer (finished_tests says how many).
  LIGHT    G5's two halves (R256 d, 2026-12-30), read from the light the newest publish wrote (audit/light.py): "green" answered. G5 is not read
           from Q-OPS's rows, where one warning tonight leaves the question partly answered: a warning may stand three days
  kept     where the vault's ruling-positions.tsv is reachable, each kept row is confirmed against it: the ruling is
           ruled and its row names the parameter or GAP row, else "kept-unconfirmed", open (R183: "kept ett svar och
           inte en stämpel"); unreachable, the map says so in kept_unread
  M        never answered
An unreadable register raises RegisterUnread: a pyramid of zeros is never shown for a broken reader.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from audit import light as lowest
from audit.parameters import KEPT, acts_in, applied, of_finished_tests, read_by_nothing

REPO = Path(__file__).resolve().parent.parent
MAP = REPO / "audit" / "QUESTIONS.md"
SIGNALS = REPO / "backend" / "backtest" / "SIGNAL_REGISTER.md"
GAPS = REPO / "backend" / "backtest" / "PRODUCTION_GAP.md"
CHECKS = REPO / "audit" / "CHECKS.md"
STATE = REPO / "audit" / "state" / "latest.json"
PARAMS = REPO / "audit" / "PARAMETERS.json"
FIRED = REPO / "audit" / "state" / "fired.json"        # {check: the last day a run had a finding of it}, written by publish_state
VAULT_NOTES = Path("/mnt/c/Users/Nix/Niclas-KB/raw/notes")
RULINGS = Path("/mnt/c/Users/Nix/Niclas-KB/Vault/data/ruling-positions.tsv")

# Card verdicts (2026-10-31, pyramid ruling A of 2026-10-24): one word in the card's frontmatter. A question whose
# cards all carry an unanswered verdict is a break in the chain, shown as such.
CARD_VERDICTS = {"supported", "not-supported", "reverses", "unanswered", "pending", "instrument"}
CARD_UNANSWERED = {"unanswered", "pending"}
CARD_FIELDS_FROM = "2026-10-24"   # cards from the 10-24 backfill on carry the fields; older notes predate the rule

S_ANSWERED = {"adopted", "discarded"}
S_WORDS = S_ANSWERED | {"open", "parked"}
GAP_ANSWERED = {"yes", "closed", "n/a"}
GAP_WORDS = GAP_ANSWERED | {"no", "partial", "off-both", "optional", "different", "engine-only", "kept"}
M_WORDS = {"open", "waits", "set aside"}      # a missing row's state; one that is answered leaves the table
PARAM_OPEN = {"unmeasured", "kept-unconfirmed", "no source", "read by nothing"}
UNFIRED = "clean, fired only in its test"
REF = re.compile(r"^(S\d+|GAP-\d+b?|CHECK-\d+|CHECK-\*|PARAM-(?:\*|money|ops)|LIGHT-(?:layer|stops)|Q-[A-Z]+|G\d|O3|M\d+)$")


class RegisterUnread(Exception):
    pass


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _first_word(s: str) -> str:
    m = re.match(r"[*_`\s]*([A-Za-z/-]+)", s)
    return m.group(1).lower() if m else ""


def parse_map(text: str) -> dict:
    """Questions (top and layers) and missing rows, keyed by id, in file order."""
    qs, missing, section, columns = {}, {}, None, []
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        if section == "missing rows" and line.startswith("| id "):
            columns = _cells(line)
        if not line.startswith("| ") or line.startswith("| id ") or line.startswith("|---"):
            continue
        c = _cells(line)
        if section == "top":
            qid, q, up, thr, refs = c[:5]
        elif section == "layers":
            (qid, q, up, refs), thr = c[:4], None
        elif section == "missing rows":
            row = dict(zip(columns, c, strict=False))
            state, _, until = row.get("state", "open").partition(":")
            missing[c[0]] = {"what": row.get("in short") or row["missing"], "state": state.strip(), "until": until.strip(), "needed_by": row["needed by"]}
            continue
        else:
            continue
        qs[qid] = {"question": q, "answers": [x.strip() for x in up.split(",") if x.strip() not in ("", "—")],
                   "threshold": thr, "refs": [x.strip() for x in refs.split(",") if x.strip()]}
    if not qs:
        raise RegisterUnread(f"{MAP}: no questions parsed")
    return {"questions": qs, "missing": missing}


def signal_states(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        c = _cells(line) if line.startswith("| S") else []
        if c and re.fullmatch(r"S\d+", c[0]):
            out[c[0]] = _first_word(c[4])
    if not out:
        raise RegisterUnread(f"{SIGNALS}: no S-rows parsed")
    return out


def gap_states(text: str) -> dict[str, str]:
    """Numbered rows of § Live gate path; the parity column is the fourth."""
    out = {}
    section = text.split("## Live gate path", 1)[-1].split("\n## ", 1)[0] if "## Live gate path" in text else ""
    for line in section.splitlines():
        c = _cells(line) if line.startswith("| ") else []
        if c and re.fullmatch(r"\d+b?", c[0]) and len(c) >= 4:
            word = _first_word(c[3])
            out[f"GAP-{c[0]}"] = "kept" if word not in GAP_ANSWERED and KEPT.search(c[3]) else word
    if not out:
        raise RegisterUnread(f"{GAPS}: no numbered rows parsed")
    return out


def check_ids(text: str) -> list[int]:
    """Active CHECK ids from the registry: the active section only (Pending and Retired left out, 2026-12-16)."""
    from audit._audit_core import registry_sections, RegistryUnreadable
    try:
        ids = [int(c[1]) for c in registry_sections(text)["active"]]
    except RegistryUnreadable as e:
        raise RegisterUnread(str(e)) from None
    if not ids:
        raise RegisterUnread(f"{CHECKS}: no CHECK rows parsed")
    return ids


def fired_checks(path: Path | None = None) -> dict[int, str] | None:
    """{check: the last day a run had a WARNING or CRITICAL of it}, None when no publish has written it here."""
    try:
        return {int(k): v for k, v in json.loads((path or FIRED).read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        return None


def light_states(light: dict | None) -> dict[str, str]:
    if not light:
        return {"LIGHT-layer": "not read", "LIGHT-stops": "not read"}
    late, stops = [s for s in light["layer"]["standing"] if s["days"] > s["may"]], light["stops"]
    return {"LIGHT-layer": "green" if light["layer"]["green"] else f"{len(late)} past their time",
            "LIGHT-stops": "green" if stops["green"] else f"{stops['read']} of {stops['of']} sessions"}


def check_states(state: dict, ids: list[int], fired: dict[int, str] | None = None) -> dict[str, str]:
    evaluated = {int(x) for x in state.get("evaluated", [])}
    skipped = {int(x[0] if isinstance(x, list) else x) for x in state.get("skipped", [])}
    idle = {int(x[0]) for x in state.get("idle", [])}
    worst: dict[int, str] = {}
    rank = {"INFO": 0, "WARNING": 1, "CRITICAL": 2}
    for f in state.get("findings", []):
        n, sev = int(f[0]), f[2]
        if rank.get(sev, 0) > rank.get(worst.get(n, "INFO"), 0):
            worst[n] = sev
    out = {}
    for n in ids:
        if n in worst:
            out[f"CHECK-{n}"] = worst[n].lower()
        elif n in skipped:
            out[f"CHECK-{n}"] = "skipped"
        elif n in idle:
            out[f"CHECK-{n}"] = "idle"      # ran, nothing due to judge: not answered (2026-12-16, guard-return class B)
        elif n in evaluated:
            out[f"CHECK-{n}"] = "clean" if fired is None or n in fired else UNFIRED
        else:
            out[f"CHECK-{n}"] = "not run"
    return out


def param_states(params: dict, today: date, values: dict | None = None, finished=(), unread=()) -> dict[str, tuple[str, str]]:
    """{name: (tier, state)} for every registered number and, with `values` (parameters.applied), for those without an entry
    ("no source"); `finished` stand nowhere and `unread` are "read by nothing". State is the kind, except a money-tier chosen value: "unmeasured", or "kept" when a
    well-formed `kept` names the ruling that keeps it (R183 a). No review date is read here (R132, 2026-11-23): a
    money value's review is a dated INDEX line, which the opener, CAPACITY and the age reader read; PARAMETERS.json
    holds only a pointer, so the date exists in one place. `today` is kept for callers."""
    def state(p: dict) -> str:
        if p.get("tier") == "money" and p.get("kind") == "chosen":
            return "kept" if KEPT.fullmatch(f"kept: {p.get('kept', '')}") else "unmeasured"
        return p.get("kind", "")
    out = {name: (p.get("tier", ""), state(p)) for name, p in params.items()}
    out |= {name: ("", "no source") for name in values or () if name not in params}
    out |= {name: (out[name][0], "read by nothing") for name in unread if name in out}
    return {name: v for name, v in out.items() if name not in finished}


_OF_CHECK = re.compile(r"^audit/.*::_?C(?:HECK)?(\d+)_")


def param_layers(names, questions: dict) -> dict[str, str]:
    """{name: the layer it acts in}. The audit's own numbers stand where their CHECK stands in the map."""
    at = {r: qid for qid, q in questions.items() if qid.startswith("Q-") for r in q["refs"] if r.startswith("CHECK-")}
    out = {}
    for name in names:
        m = _OF_CHECK.match(name)
        out[name] = at.get(f"CHECK-{m[1]}", "Q-OPS") if m else acts_in(name)
    return out


def _ruling_rows(path: Path) -> dict[str, str]:
    """{R-id: question, position, ruling and note text} for ruled rows of the vault's ruling-positions.tsv."""
    import csv
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if not rows or "ruling" not in rows[0]:
        raise RegisterUnread(f"{path}: no ruling rows parsed")
    return {r["id"]: " ".join(r.get(k) or "" for k in ("question", "position", "ruling", "note"))
            for r in rows if (r.get("ruling") or "").strip()}


def confirm_kept(gap_text: str, params: dict, gap_rows: dict[str, str], param_rows: dict[str, tuple[str, str]],
                 rulings: Path = RULINGS) -> tuple[list[str], str | None]:
    """R183: a kept row is answered only when its ruling is ruled and names it (the parameter's NAME, or GAP-n).
    Downgrades unconfirmed rows in place to "kept-unconfirmed" and returns (their refs, None), or ([], why) when the
    vault is unreachable, in which case kept rows stay kept and the map says the confirmation was not read."""
    claims: list[tuple[str, str, str]] = []           # (ref, ruling id, subject the ruling row must name)
    for line in gap_text.splitlines():
        c = _cells(line) if line.startswith("| ") else []
        if c and re.fullmatch(r"\d+b?", c[0]) and gap_rows.get(f"GAP-{c[0]}") == "kept":
            claims.append((f"GAP-{c[0]}", KEPT.search(c[3]).group(1), f"GAP-{c[0]}"))
    for name, (tier, st) in param_rows.items():
        if st == "kept":
            claims.append((f"PARAM:{name}", KEPT.fullmatch(f"kept: {params[name]['kept']}").group(1),
                           name.rsplit("::", 1)[-1].rsplit(":", 1)[-1]))
    if not claims:
        return [], None
    try:
        ruled = _ruling_rows(rulings)
    except (OSError, RegisterUnread) as e:
        return [], f"ruling positions not read at {rulings} ({type(e).__name__}); kept rows taken as written"
    bad = []
    for ref, rid, subject in claims:
        if not re.search(rf"(?<![\w-]){re.escape(subject)}(?![\w-])", ruled.get(rid, "")):
            bad.append(f"{ref}: {rid} " + ("is not ruled or not in the log" if rid not in ruled
                                           else f"does not name {subject}"))
            if ref.startswith("GAP-"):
                gap_rows[ref] = "kept-unconfirmed"
            else:
                name = ref[len("PARAM:"):]
                param_rows[name] = (param_rows[name][0], "kept-unconfirmed")
    return bad, None


def kind_of(ref: str) -> str:
    return "PARAM" if ref.startswith("PARAM:") else re.match(r"[A-Z]+", ref).group(0)


def answered(ref: str, state: str) -> bool:
    if ref.startswith("S"):
        return state in S_ANSWERED
    if ref.startswith("GAP-"):
        return state in GAP_ANSWERED or state == "kept"
    if ref.startswith("CHECK-"):
        return state in ("clean", UNFIRED)
    if ref.startswith("LIGHT-"):
        return state == "green"
    if ref.startswith("PARAM:"):
        return state not in PARAM_OPEN    # by its kind, but a money-tier chosen value is open until measured or kept
    return False


def _frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    fm = {}
    for line in text[3:end].splitlines():
        if ":" in line and not line.startswith((" ", "-")):
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip()
    return fm


def card_index(notes: Path = VAULT_NOTES) -> dict:
    """Test cards by the question they answer (2026-10-31). Niclas 2026-10-24: "pyramiden visar att varje lager samlar
    viss information för att svara på en fråga. Detta behöver kopplas från botten till toppen"; ruled A: every card's
    frontmatter carries `answers:` (Q-/G- ids, comma-separated or a [list]), `delivers:` (one line, what it gives the
    layer above), `verdict:` (one word of CARD_VERDICTS) and `next:` (the card or question it points to). Read from the
    cards themselves, no hand-typed numbers. Returns {"cards": {qid: [card]}, "invalid": [...]}; an unreachable vault
    raises RegisterUnread, never an empty map."""
    if not notes.is_dir():
        raise RegisterUnread(f"vault notes not reachable at {notes} (cards unread)")
    by_q: dict[str, list[dict]] = {}
    invalid, unfielded = [], []
    for f in sorted(notes.rglob("*.md")):
        try:
            fm = _frontmatter(f.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if "answers" not in fm:
            # A card that names no question is invisible to the pyramid: listed, so the gap shows (2026-10-31).
            if f.stem.endswith(("-card", "-preregistration")) and f.stem >= CARD_FIELDS_FROM:
                unfielded.append(f.stem)
            continue
        ids = [x.strip() for x in fm["answers"].strip("[]").split(",") if x.strip()]
        card = {"slug": f.stem, "verdict": fm.get("verdict", ""), "delivers": fm.get("delivers", "").strip('"'),
                "next": fm.get("next", "").strip('"'), "date": fm.get("date", "")}
        bad = [i for i in ids if not REF.match(i) or not i.startswith(("Q-", "G", "O3"))]
        if card["verdict"] not in CARD_VERDICTS or not ids or bad or not card["delivers"]:
            invalid.append({"slug": f.stem, "why": f"verdict {card['verdict']!r}, answers {ids}, delivers "
                                                   f"{'set' if card['delivers'] else 'missing'}"})
            continue
        for i in ids:
            by_q.setdefault(i, []).append(card)
    for cards in by_q.values():
        cards.sort(key=lambda c: c["date"], reverse=True)
    return {"cards": by_q, "invalid": invalid, "unfielded": unfielded}


def derive(m: dict, rows: dict[str, str], checks_all: list[str], params: dict[str, tuple[str, str]]) -> dict:
    """Roll every question up from its rows. rows: {ref: state} for S, GAP and CHECK."""
    qs = m["questions"]
    named = {r for q in qs.values() for r in q["refs"] if r.startswith("CHECK-") and r != "CHECK-*"}
    layers = param_layers(params, qs)
    unresolved = []

    def expand(ref: str, qid: str) -> list[tuple[str, str]]:
        if ref == "CHECK-*":
            return [(c, rows[c]) for c in checks_all if c not in named]
        if ref == "PARAM-*":
            return [(f"PARAM:{n}", st) for n, (_, st) in params.items() if layers[n] == qid]
        if ref.startswith("PARAM-"):
            tier = ref.split("-", 1)[1]
            return [(f"PARAM:{n}", k) for n, (t, k) in params.items() if t == tier]
        if ref.startswith("PARAM:") and ref[6:] in params:
            # One named PARAMETERS.json entry (2026-11-23): an M row whose missing row is one parameter (M11) is
            # replaced by that entry, not by its whole tier, which would pull every money parameter into the question.
            return [(ref, params[ref[6:]][1])]
        if ref in rows:
            return [(ref, rows[ref])]
        if ref in m["missing"]:
            return [(ref, "missing")]
        unresolved.append(ref)
        # One label for every ref no register holds. Until 2026-11-07 a GAP ref read "port-regime" (rows added there
        # reached master's PRODUCTION_GAP only at the merge, M6); that branch merged 10-24 and is deleted.
        return [(ref, "unresolved")]

    out: dict[str, dict] = {}
    row_sets: dict[str, dict[str, bool]] = {}

    def roll(qid: str, seen: tuple = ()) -> dict:
        if qid in out:
            return out[qid]
        q = qs[qid]
        leaves, children = [], []
        for ref in q["refs"]:
            if ref in qs:
                if ref in seen:
                    raise RegisterUnread(f"question map cycle through {ref}")
                children.append(ref)
                roll(ref, seen + (qid,))
            else:
                leaves += expand(ref, qid)
        counts: dict[str, int] = {}
        for ref, st in leaves:
            key = f"{kind_of(ref)}:{st}"
            counts[key] = counts.get(key, 0) + 1
        score = {"answered": 1.0, "partial": 0.5, "open": 0.0}
        flags = [float(answered(r, s)) for r, s in leaves] + [score[out[c]["state"]] for c in children]
        state = "open" if not flags or not any(flags) else "answered" if all(f == 1.0 for f in flags) else "partial"
        scored = q["threshold"] is None or q["threshold"].lower().startswith("set")
        # Answered-row share (2026-12-03, R030, the 12-05 order's core 4): every distinct row under the question,
        # through its children, answered or not. It is 100 % exactly when the state is answered. The mean of the flags
        # above is not it: a partial child counts 0.5 however far it has come (G5 read 50.0 % with 238 of 246 rows
        # answered); the 11-10 figures (G1 40.0 ... G5 88.1 %) were this row share.
        rows_under = {r: answered(r, s) for r, s in leaves}
        for c in children:
            rows_under.update(row_sets[c])
        row_sets[qid] = rows_under
        n_answered = sum(rows_under.values())
        share = n_answered / len(rows_under) if rows_under else 0.0
        out[qid] = {"id": qid, "question": q["question"], "answers": q["answers"], "threshold": q["threshold"],
                    "scored": scored, "state": state, "share": share, "rows_answered": n_answered,
                    "rows_total": len(rows_under), "children": children, "counts": counts,
                    "rows": [{"ref": r, "state": s, "answered": answered(r, s)} for r, s in leaves],
                    "missing": [r for r, s in leaves if s == "missing"]}
        return out[qid]

    for qid in qs:
        roll(qid)
    breaks = [{"id": k, **v} for k, v in m["missing"].items()]
    return {"questions": out, "breaks": breaks, "unresolved": sorted(set(unresolved))}


def build(today: date | None = None) -> dict:
    """Read every register and derive. Raises RegisterUnread on any unreadable source."""
    today = today or date.today()
    for p in (MAP, SIGNALS, GAPS, CHECKS, PARAMS):
        if not p.exists():
            raise RegisterUnread(f"{p} missing")
    m = parse_map(MAP.read_text(encoding="utf-8"))
    ids = check_ids(CHECKS.read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    gap_text = GAPS.read_text(encoding="utf-8")
    gaps = gap_states(gap_text)
    registry = json.loads(PARAMS.read_text())["parameters"]
    values = applied()
    finished = of_finished_tests(values)
    params = param_states(registry, today, values, finished, read_by_nothing(values))
    signals, fired = signal_states(SIGNALS.read_text(encoding="utf-8")), fired_checks()
    out_of_words = {k: v for k, v in signals.items() if v not in S_WORDS} | {k: v for k, v in gaps.items() if v not in GAP_WORDS}
    kept_bad, kept_unread = confirm_kept(gap_text, registry, gaps, params)
    light = lowest.read()
    rows = {**signals, **gaps, **check_states(state, ids, fired), **light_states(light)}
    out = derive(m, rows, [f"CHECK-{n}" for n in ids], params)
    out["kept_unconfirmed"], out["kept_unread"] = kept_bad, kept_unread
    out["light"] = light
    out["finished_tests"], out["unknown_words"], out["fired_unread"] = len(finished), out_of_words, fired is None
    try:
        ci = card_index()
        for qid, q in out["questions"].items():
            cards = ci["cards"].get(qid, [])
            q["cards"] = cards
            q["card_break"] = bool(cards) and all(c["verdict"] in CARD_UNANSWERED for c in cards)
        out["cards_unread"] = None
        out["cards_invalid"] = ci["invalid"]
        out["cards_unfielded"] = ci["unfielded"]
        out["cards_unmapped"] = sorted(set(ci["cards"]) - set(out["questions"]))
    except RegisterUnread as e:   # the pyramid still renders from the registers; the missing cards say so
        out["cards_unread"] = str(e)
    out["as_of"] = {"checks_run": state.get("generated_at"), "derived": today.isoformat(),
                    "checks_state_present": bool(state)}
    return out
