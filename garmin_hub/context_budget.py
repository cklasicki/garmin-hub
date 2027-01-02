"""Size budget for the training context v2 export.

The export is trimmed in a fixed order until the encoded file fits ``max_chars``.
Each removal is counted in ``coverage.budget.trimmed`` so the reader sees what was dropped:

1. ``laps_older``     – laps of activities older than RECENT_DAYS before the window end (oldest first);
                        sessions and activity-level totals are kept.
2. ``wellness_days``  – wellness source entries of days (oldest first); the day stays with ``sources: []``.
3. ``laps_recent``    – laps of the remaining activities (oldest first).
4. ``planned_weeks``  – planned-week buckets from the far future inward.
5. ``history_months`` – monthly history summary rows, oldest first.

Sessions, activity totals, coverage, freshness and semantics are never trimmed.
If the file still does not fit after step 5, the export fails instead of truncating silently.
"""
from __future__ import annotations

from datetime import date, timedelta
import json

from .context_schema_v2 import MAX_MAX_CHARS, MIN_MAX_CHARS, RECENT_DAYS, TRIM_ORDER
from .private_files import PrivateFileError


def encode(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _laps_units(data, older_than: date | None):
    units = []
    for activity in data["activities"]:
        if not activity["laps"]:
            continue
        day = date.fromisoformat(activity["date"])
        if older_than is None or day < older_than:
            units.append(activity)
    return units


def _units(data, key: str):
    through = date.fromisoformat(data["period"]["through"])
    if key == "laps_older":
        return _laps_units(data, through - timedelta(days=RECENT_DAYS - 1))
    if key == "laps_recent":
        return _laps_units(data, None)
    if key == "wellness_days":
        return [day for day in data["wellness_daily"] if day["sources"]]
    if key == "planned_weeks":
        return list(reversed(data["plans"]["planned_weeks"]))
    if key == "history_months":
        return list(data["training_history"]["months"])
    raise ValueError("unknown_trim_key")


def _remove(data, key: str, unit) -> None:
    if key in ("laps_older", "laps_recent"):
        unit["laps"] = []
    elif key == "wellness_days":
        unit["sources"] = []
    elif key == "planned_weeks":
        data["plans"]["planned_weeks"].remove(unit)
    elif key == "history_months":
        data["training_history"]["months"].remove(unit)


def trim_to_budget(data: dict, max_chars: int) -> dict:
    """Trim ``data`` in place until its encoded size fits; returns the trimmed counters."""
    if not MIN_MAX_CHARS <= max_chars <= MAX_MAX_CHARS:
        raise ValueError("invalid_max_chars")
    trimmed = {key: 0 for key in TRIM_ORDER}
    data["coverage"]["budget"] = {"max_chars": max_chars, "trimmed": trimmed}
    if len(encode(data)) <= max_chars:
        return trimmed
    for key in TRIM_ORDER:
        for unit in _units(data, key):
            if len(encode(data)) <= max_chars:
                return trimmed
            _remove(data, key, unit)
            trimmed[key] += 1
        if len(encode(data)) <= max_chars:
            return trimmed
    raise PrivateFileError("Kontekst nie mieści się w budżecie po przycięciu; zmniejsz --days lub zwiększ --max-chars.")
