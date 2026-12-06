"""Use the time the user mentions ("around 9 AM", "at 14:05") to narrow the search range.

Why time and not service names: users describe the SYMPTOM ("could not log in", "checkout failing"),
which is usually not the root-cause service, and almost never write a service name. A clock time
is the one reliable, deterministic scope signal in the description.

The hint only narrows the range. If nothing anomalous is found inside the narrowed range,
the caller falls back to the full requested range, so a wrong guess cannot hide an incident.
"""
import re
from datetime import timedelta

MARGIN = timedelta(hours=1)

_AMPM = re.compile(r"\b(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*([ap])\.?m\b", re.IGNORECASE)
# 24-hour "14:05"; the lookahead stops "9:30 am" from also matching here
_H24 = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?!\s*[ap]\.?m\b)(?!\d)", re.IGNORECASE)


def time_hints(description):
    """Clock times mentioned in the text, as sorted unique (hour, minute) tuples in 24h form."""
    text = description or ""
    found = set()
    for h, m, ap in _AMPM.findall(text):
        hour = int(h) % 12 + (12 if ap.lower() == "p" else 0)
        found.add((hour, int(m or 0)))
    for h, m in _H24.findall(text):
        found.add((int(h), int(m)))
    return sorted(found)


def scoped_range(description, start, end, margin=MARGIN):
    """Return (start, end, scope). scope is None when the description gives no usable time hint.

    The hint is applied to the day of `start`, so it is skipped for ranges longer than a day,
    where the day itself would be a guess.
    """
    if end - start > timedelta(days=1):
        return start, end, None
    hints = time_hints(description)
    if not hints:
        return start, end, None

    def at(hm):
        return start.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)

    lo = max(start, at(hints[0]) - margin)
    hi = min(end, at(hints[-1]) + margin)
    if lo >= hi:  # the hint lies outside the requested range
        return start, end, None
    scope = {
        "hints": [f"{h:02d}:{m:02d}" for h, m in hints],
        "start": str(lo),
        "end": str(hi),
        "used": True,
    }
    return lo, hi, scope


def collect_scoped(collect, description, start, end):
    """Run `collect(start, end)` on the narrowed range first, then on the full range if that finds nothing.

    `collect` is passed in (instead of imported) so callers keep using their own, patchable reference.
    Returns (evidence_or_None, scope_or_None).
    """
    s, e, scope = scoped_range(description, start, end)
    if scope:
        evidence = collect(s, e)
        if evidence is not None:
            return evidence, scope
        scope = {**scope, "used": False, "note": "nothing anomalous in the hinted range; searched the full range"}
    return collect(start, end), scope
