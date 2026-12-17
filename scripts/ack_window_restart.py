#!/usr/bin/env python3
"""Acknowledge a verified manual restart in the market window, so CHECK 82 reads it as INFO.

    scripts/ack_window_restart.py DATE HH:MM:SS REASON EVIDENCE

DATE and HH:MM:SS name the `ended before window close` line in logs/market_window_DATE.log (Stockholm time, as the
line prints it). Refused unless that line exists, a `starting uvicorn` follows it, and the pair is not already
acknowledged. REASON says why it was restarted; EVIDENCE what verified it as manual (the commit served after, a
session's record). Appends to audit/window_restart_acks.tsv; commit that file. Ruled 2026-12-17 (Niclas: "En info
markör kan sättas i efterhand när avbrottet verifierats som manuellt och då släpper larmet").
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ACKS = "audit/window_restart_acks.tsv"
HEADER = "date\tended_at\treason\tevidence\n"


def ack(repo: Path, date: str, ended_at: str, reason: str, evidence: str) -> str:
    log = repo / "logs" / f"market_window_{date}.log"
    if not log.exists():
        raise SystemExit(f"refused: no {log.relative_to(repo)}")
    lines = [ln for ln in log.read_text(errors="replace").splitlines() if " | " in ln]
    if not any(ln[11:19] == ended_at and "| ended before window close" in ln for ln in lines):
        raise SystemExit(f"refused: no `ended before window close` line at {ended_at} in {log.name}")
    if not any("| starting uvicorn" in ln and ln[11:19] > ended_at for ln in lines):
        raise SystemExit(f"refused: no `starting uvicorn` after {ended_at}: the window was lost, not restarted")
    for field in (reason, evidence):
        if not field.strip() or "\t" in field or "\n" in field:
            raise SystemExit("refused: reason and evidence must be non-empty single-line text without tabs")
    path = repo / ACKS
    text = path.read_text() if path.exists() else HEADER
    if any(ln.split("\t")[:2] == [date, ended_at] for ln in text.splitlines()[1:]):
        raise SystemExit(f"refused: {date} {ended_at} is already acknowledged")
    row = f"{date}\t{ended_at}\t{reason.strip()}\t{evidence.strip()}\n"
    path.write_text(text + row)
    return row


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit(__doc__)
    print(ack(REPO, *sys.argv[1:5]), end="")
