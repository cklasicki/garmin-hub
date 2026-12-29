"""Private local configuration for the user's current training goal."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json

from .activity_store import ActivityStore, FitError, read_private, write_json
from .private_files import PrivateFileError

GOAL_FILE = "training-goal.json"
MAX_GOAL_BYTES = 4096
GOAL_TYPES = {"half_marathon", "marathon", "10k", "5k", "other"}


def get_goal(store: ActivityStore) -> dict:
    store.prepare()
    path = store.root / GOAL_FILE
    try:
        value = json.loads(read_private(path, MAX_GOAL_BYTES))
    except FileNotFoundError:
        return {"status": "unconfigured", "goal": None}
    except (ValueError, UnicodeError, FitError):
        raise PrivateFileError("Lokalny cel treningowy ma niepoprawny format.") from None
    if (not isinstance(value, dict) or value.get("schema_version") != 1
            or value.get("goal_type") not in GOAL_TYPES
            or not isinstance(value.get("event_name"), str)
            or not isinstance(value.get("event_date"), str)
            or type(value.get("target_time_s")) is not int
            or not 1 <= value["target_time_s"] <= 172800
            or not isinstance(value.get("updated_utc"), str)):
        raise PrivateFileError("Lokalny cel treningowy ma niepoprawny format.")
    try:
        event_date = date.fromisoformat(value["event_date"])
        datetime.fromisoformat(value["updated_utc"])
    except ValueError:
        raise PrivateFileError("Lokalny cel treningowy ma niepoprawny format.") from None
    if event_date.isoformat() != value["event_date"] or not 1 <= len(value["event_name"].strip()) <= 80:
        raise PrivateFileError("Lokalny cel treningowy ma niepoprawny format.")
    return {"status": "configured", "goal": {key: value[key] for key in (
        "goal_type", "event_name", "event_date", "target_time_s", "updated_utc")}}


def set_goal(store: ActivityStore, *, goal_type: str, event_name: str,
             event_date: date, target_time_s: int) -> dict:
    if goal_type not in GOAL_TYPES:
        raise ValueError("invalid_goal_type")
    if not isinstance(event_name, str) or not 1 <= len(event_name.strip()) <= 80:
        raise ValueError("invalid_event_name")
    if type(target_time_s) is not int or not 1 <= target_time_s <= 172800:
        raise ValueError("invalid_target_time")
    value = {
        "schema_version": 1,
        "goal_type": goal_type,
        "event_name": event_name.strip(),
        "event_date": event_date.isoformat(),
        "target_time_s": target_time_s,
        "updated_utc": datetime.now(timezone.utc).isoformat(),
    }
    with store.locked():
        write_json(store.root / GOAL_FILE, value)
    return get_goal(store)


def clear_goal(store: ActivityStore) -> dict:
    store.prepare()
    with store.locked():
        (store.root / GOAL_FILE).unlink(missing_ok=True)
    return {"status": "unconfigured", "goal": None}
