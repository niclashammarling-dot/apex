"""
Ticker config manager — reads/writes data/tickers.json at runtime.

Stores per-sector ticker lists and ETF symbols. data/tickers.json is the roster's only source (R176 a, 2026-12-03,
fallback role built 2026-12-07): until then an unreadable file logged a WARNING and returned config.SECTORS, and a
readable one was merged over config.SECTORS, so an unreadable roster traded a universe nobody chose. Now:
  - a valid read refreshes the last good copy (data/tickers.last_good.json), written only from a valid read, its
    mtime refreshed at most hourly so its age is the time since the last valid read;
  - an unreadable file returns the copy, logging the cause and the copy's age;
  - with neither, get_sectors() raises RosterUnavailable with both causes;
  - edits read the file itself and refuse while it is unreadable; saves are atomic.
config.SECTORS' definition role is removed separately (INDEX "APEX R176's definition role", 12-12).

Usage:
    from backend.ticker_config import get_sectors, set_sector_tickers
"""
import hashlib
import json
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger

_CONFIG_PATH = Path(__file__).parent.parent / "data" / "tickers.json"
_LAST_GOOD_PATH = Path(__file__).parent.parent / "data" / "tickers.last_good.json"
_INDEX_PATH = Path(__file__).parent.parent / "data" / "index_names.json"     # the S&P 500's members outside the roster (scripts/index_names.py)
_TOUCH_EVERY_S = 3600


class RosterUnavailable(RuntimeError):
    """data/tickers.json could not be read (and, from get_sectors, no valid last good copy either)."""


def _read(path: Path) -> dict:
    """The roster in path; raises RosterUnavailable(cause) when it is missing, unreadable or not a roster."""
    if not path.exists():
        raise RosterUnavailable(f"{path.name} missing")
    try:
        stored = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise RosterUnavailable(f"{path.name} unreadable: {str(e)[:80]}")
    if not isinstance(stored, dict) or not stored:
        raise RosterUnavailable(f"{path.name} is not a roster (no sectors)")
    bad = [s for s, cfg in stored.items()
           if not isinstance(cfg, dict) or not isinstance(cfg.get("tickers"), list) or not cfg["tickers"]]
    if bad:
        raise RosterUnavailable(f"{path.name}: sector(s) without a ticker list: {', '.join(sorted(bad))}")
    return stored


def _read_primary() -> dict:
    return _read(_CONFIG_PATH)


def _keep_last_good(sectors: dict) -> None:
    """The last good copy's one writer: a valid read of the file. Written when it differs; otherwise its mtime is
    refreshed at most hourly, so the age shown is the time since the last valid read (demo_config's copy shows the
    last change instead, found 2026-12-03)."""
    try:
        if _LAST_GOOD_PATH.exists() and json.loads(_LAST_GOOD_PATH.read_text()) == sectors:
            if time.time() - _LAST_GOOD_PATH.stat().st_mtime >= _TOUCH_EVERY_S:
                os.utime(_LAST_GOOD_PATH)
            return
    except (OSError, ValueError):
        pass                                          # an unreadable copy is replaced by this valid read
    _atomic_write(_LAST_GOOD_PATH, sectors, "last good copy")


def _atomic_write(path: Path, data: dict, what: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except BaseException as e:
        if os.path.exists(tmp):
            os.unlink(tmp)
        if what == "last good copy" and isinstance(e, (OSError, TypeError, ValueError)):
            logger.error(f"ticker_config: last good copy not written — {e}")
            return
        raise


def _age(path: Path) -> str:
    try:
        return f"{max(0.0, time.time() - path.stat().st_mtime) / 3600:.1f} h old"      # never "-0.0": the host's clock steps back
    except OSError:
        return "age unknown"


def get_sectors() -> dict:
    """The roster: data/tickers.json, else its last good copy (logged with the cause and the copy's age). Raises
    RosterUnavailable with both causes when neither can be read: no cycle trades a universe nobody chose (R176 a)."""
    try:
        sectors = _read_primary()
    except RosterUnavailable as e:
        try:
            sectors = _read(_LAST_GOOD_PATH)
        except RosterUnavailable as lg:
            raise RosterUnavailable(f"{e}; {lg}")
        logger.error(f"ticker_config: {e} — using the last good copy ({_LAST_GOOD_PATH.name}, {_age(_LAST_GOOD_PATH)})")
        return sectors
    _keep_last_good(sectors)
    return sectors


def state() -> dict:
    """The roster's state for the Test tab: the file, the last good copy, and what get_sectors() returns."""
    out = {"path": f"data/{_CONFIG_PATH.name}", "last_good_path": f"data/{_LAST_GOOD_PATH.name}"}
    try:
        sectors = _read_primary()
        file = {"available": True, "cause": None, "sectors": len(sectors)}
    except RosterUnavailable as e:
        file = {"available": False, "cause": str(e), "sectors": 0}
    try:
        _read(_LAST_GOOD_PATH)
        read_at = datetime.fromtimestamp(_LAST_GOOD_PATH.stat().st_mtime, UTC).isoformat()
        last_good = {"valid": True, "last_valid_read": read_at, "cause": None}
    except RosterUnavailable as e:
        last_good = {"valid": False, "last_valid_read": None, "cause": str(e)}
    serving = "file" if file["available"] else "last_good" if last_good["valid"] else "unavailable"
    return {**out, **file, "last_good": last_good, "serving": serving}


def tradable_sectors() -> dict:
    """The sectors the system may trade: get_sectors() minus config.EXCLUDED_SECTORS, the one definition (2026-11-28,
    vault raw/notes/2026-11/2026-11-28-apex-one-tradable-universe-build-scope.md; Niclas 2026-11-20: "en enda definition
    som både pollen, kandidatfrågan och CHECK 87 läser, så att en exkluderad ticker aldrig blir kandidat alls").
    get_sectors() stays for the readers that observe every sector (held positions' exposure, RegimeBayes, the PCR
    collector, the audit, the engines)."""
    from backend.config import EXCLUDED_SECTORS
    return {s: cfg for s, cfg in get_sectors().items() if s not in EXCLUDED_SECTORS}


def tradable_tickers() -> set[str]:
    """Every ticker of tradable_sectors()."""
    return {t for cfg in tradable_sectors().values() for t in cfg["tickers"]}


# Three questions, three answers (R220 b, 2026-12-23; vault raw/notes/2026-12/2026-12-23-apex-r220-demo-opens-utilities-and-
# consumerstaples-scope.md item 2): what is shared and decides for live is tradable_sectors(), live's sectors, whatever demo
# tries; what a book may buy is open_sectors(its file); what is fetched and scored, once for both books, is polled_sectors().
# A book may buy names of the index beside the roster's (`names_added_count`, S37, 2026-12-23): so many as the count, by one lot over all its
# open sectors. They are in the last two answers and never in the first, and in no roster (scheduler._snapshot_sectors, _record_ticker_history).
# By lot and not by sector: a sector's past says nothing of its next (0.05), three whole sectors by chance cost 0.3 % a year, and a slice
# across all of them earned more at every step (S37 C).

def index_names() -> dict[str, list[str]]:
    """The index's members outside the roster, by sector. An unreadable file adds none: the book buys the roster's names, and says so."""
    try:
        names = json.loads(_INDEX_PATH.read_text(encoding="utf-8"))["names"]
        ours = {t for c in get_sectors().values() for t in c["tickers"]}
        return {s: [t for t in names[s] if t not in ours] for s in names}
    except (OSError, ValueError, KeyError, TypeError) as e:
        logger.error(f"ticker_config: {_INDEX_PATH.name} unreadable ({type(e).__name__}: {e}) — no name is added, the roster's only")
        return {}


def _lot(ticker: str) -> str:
    """A name's place in the one lot. A digest of the name itself, so a member that joins or leaves the index moves no other's place."""
    return hashlib.sha256(f"apex names by lot, drawn 2026-12-23: {ticker}".encode()).hexdigest()


def open_sectors(cfg: dict) -> dict:
    """The sectors a book may buy and their names: tradable_sectors(), the closed ones its own file opens (`sectors_opened`), and the first
    `names_added_count` of the index's other members there, by the lot."""
    tradable, opened, n = tradable_sectors(), set(cfg["sectors_opened"]), cfg["names_added_count"]
    out = {s: c for s, c in get_sectors().items() if s in tradable or s in opened}
    if not n:
        return out
    more = index_names()
    drawn = set(sorted((t for s in out for t in more.get(s, [])), key=_lot)[:n])
    return {s: {**c, "tickers": [*c["tickers"], *(t for t in more.get(s, []) if t in drawn)]} for s, c in out.items()}


def polled_sectors() -> dict:
    """The sectors open in at least one book. A book whose file gives no config enters nothing and has raised its own alarm,
    so it opens nothing here."""
    from backend.demo_config import DemoConfigUnavailable, get_demo_exit_config
    from backend.live_config import LiveConfigUnavailable, get_live_config
    books = [open_sectors({"sectors_opened": [], "names_added_count": 0})]
    for read in (get_live_config, get_demo_exit_config):
        try:
            books.append(open_sectors(read()))
        except (LiveConfigUnavailable, DemoConfigUnavailable):
            continue
    return {s: {**c, "tickers": list(dict.fromkeys(t for b in books if s in b for t in b[s]["tickers"]))}
            for s, c in get_sectors().items() if any(s in b for b in books)}


def set_sector_tickers(sector: str, tickers: list[str]) -> dict:
    """
    Replace the ticker list for a sector. ETF is preserved.
    Returns the full updated sectors dict.
    """
    current = _read_primary()   # edits refuse while the file is unreadable (R176 a)
    if sector not in current:
        raise ValueError(f"Unknown sector: {sector}")
    # Validate tickers — uppercase, 1–5 letters
    import re
    pattern = re.compile(r"^[A-Z]{1,5}$")
    clean = []
    for t in tickers:
        t = t.upper().strip()
        if not pattern.match(t):
            raise ValueError(f"Invalid ticker: '{t}'")
        clean.append(t)
    current[sector] = {**current[sector], "tickers": clean}
    _save(current)
    return current


def add_ticker(sector: str, ticker: str) -> dict:
    """Add a ticker to a sector if not already present."""
    import re
    ticker = ticker.upper().strip()
    if not re.compile(r"^[A-Z]{1,5}$").match(ticker):
        raise ValueError(f"Invalid ticker: '{ticker}'")
    current = _read_primary()   # refuses while the file is unreadable (R176 a)
    if sector not in current:
        raise ValueError(f"Unknown sector: {sector}")
    tickers = list(current[sector]["tickers"])
    if ticker not in tickers:
        tickers.append(ticker)
        current[sector] = {**current[sector], "tickers": tickers}
        _save(current)
    return current


def remove_ticker(sector: str, ticker: str) -> dict:
    """Remove a ticker from a sector."""
    ticker  = ticker.upper().strip()
    current = _read_primary()   # refuses while the file is unreadable (R176 a)
    if sector not in current:
        raise ValueError(f"Unknown sector: {sector}")
    tickers = [t for t in current[sector]["tickers"] if t != ticker]
    if len(tickers) < 1:
        raise ValueError("Each sector must have at least one ticker")
    current[sector] = {**current[sector], "tickers": tickers}
    _save(current)
    return current


def _save(sectors: dict) -> None:
    """Atomic: a reader never meets a half-written roster."""
    _atomic_write(_CONFIG_PATH, sectors, "roster")
    logger.info(f"ticker_config: saved to {_CONFIG_PATH}")
