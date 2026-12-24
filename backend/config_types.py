"""Type rule for runtime config writes, shared by the demo and live setters (2026-12-18).

Until then set_demo_config/set_live_config wrote whatever the settings form sent. A cleared non-nullable field
sent the string "" (`parseFloat("")` is NaN and the form kept the raw text), and an entered 0 sent "0"; either one
landed in the book's config file, which the gate reads as it stands (R150 b: no defaults). Found by the CHECK 11
control sweep (vault raw/notes/2026-12/2026-12-18-apex-control-sweep-blind-checks-and-distance-to-alarm.md).

The rule: a key keeps the kind of its stored value. A number takes a finite int or float (not a bool); a string takes a
non-empty string; None is refused for every key. A null is "no value" to the readers (missing_keys, R150 b), so a
saved null halts the book's entries with a CRITICAL: the settings form marked the profit-lock fields nullable and
sent null when they were cleared. The exit code reads a falsy trigger or trail as profit lock off, so the form now
sends 0 for a cleared nullable field.

`sectors_opened` is a list, and what stands in it matters: a name the closed list does not hold would open nothing and say
nothing, so it is refused (R220 b, 2026-12-23).
"""
import math

class ConfigTypeError(ValueError):
    """A runtime config write with a value of the wrong kind; nothing was written."""


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def refuse_wrong_types(current: dict, updates: dict, keys) -> None:
    """Raise ConfigTypeError naming every key in `keys` whose update is of the wrong kind for its stored value."""
    bad = []
    for k in keys:
        if k not in updates:
            continue
        new, old = updates[k], current.get(k)
        if new is None:
            ok = False
        elif _is_number(old):
            ok = _is_number(new) and math.isfinite(new)
        elif isinstance(old, str):
            ok = isinstance(new, str) and new != ""
        else:
            ok = type(new) is type(old)
        if not ok:
            bad.append(f"{k}={new!r} (stored {old!r})")
    if "sectors_opened" in keys and isinstance(updates.get("sectors_opened"), list):
        from backend.config import EXCLUDED_SECTORS
        unknown = [s for s in updates["sectors_opened"] if s not in EXCLUDED_SECTORS]
        if unknown:
            bad.append(f"sectors_opened={unknown!r}: not among the closed sectors {sorted(EXCLUDED_SECTORS)}")
    if "names_added_count" in keys and _is_number(updates.get("names_added_count")) and updates["names_added_count"]:
        from backend.ticker_config import index_names
        there, n = sum(map(len, index_names().values())), updates["names_added_count"]
        if n != int(n) or not 0 < n <= there:
            bad.append(f"names_added_count={n!r}: a whole number of names, at most the {there} of the index outside the roster")
    if "report_hold_days" in keys and _is_number(updates.get("report_hold_days")):
        n = updates["report_hold_days"]
        if n != int(n) or not 0 <= n <= 60:
            bad.append(f"report_hold_days={n!r}: a whole number of sessions, 0 to 60")
    if bad:
        raise ConfigTypeError("refused, wrong kind of value: " + "; ".join(bad))
