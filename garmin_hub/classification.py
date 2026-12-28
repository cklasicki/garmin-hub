"""Private, user-defined classification rules and offline reclassification."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone

from .activities import Classification, activity_id, classify, normalized_key, type_key
from .activity_store import ActivityStore, FitError, read_private, write_json
from .private_files import PrivateFileError

CATEGORIES = (
    "running_outdoor", "running_treadmill", "running_unspecified", "crossfit",
    "walking", "cardio", "strength_training", "hiit", "other", "unknown",
)
MAX_RULE_BYTES = 1024 * 1024
MAX_RECORD_BYTES = 64 * 1024 * 1024


def empty_rules() -> dict:
    return {"version": 1, "rules": [], "overrides": {}}


def load_rules(store: ActivityStore) -> dict:
    try:
        value = json.loads(read_private(store.root / "classification.json", MAX_RULE_BYTES))
    except FileNotFoundError:
        return empty_rules()
    except (ValueError, UnicodeError, FitError):
        raise PrivateFileError("Niepoprawny plik lokalnych reguł klasyfikacji.") from None
    if not isinstance(value, dict) or value.get("version") != 1:
        raise PrivateFileError("Nieobsługiwana wersja lokalnych reguł klasyfikacji.")
    rules, overrides = value.get("rules"), value.get("overrides")
    if not isinstance(rules, list) or not isinstance(overrides, dict):
        raise PrivateFileError("Niepoprawny format lokalnych reguł klasyfikacji.")
    for rule in rules:
        if (not isinstance(rule, dict) or not isinstance(rule.get("type_key"), str)
                or not normalized_key(rule["type_key"]) or not isinstance(rule.get("name_contains"), str)
                or rule.get("category") not in CATEGORIES):
            raise PrivateFileError("Niepoprawna reguła klasyfikacji.")
    for aid, category in overrides.items():
        if activity_id(aid) != aid or category not in CATEGORIES:
            raise PrivateFileError("Niepoprawne ręczne nadpisanie klasyfikacji.")
    return value


def classify_with_rules(summary: dict, detail: dict | None, rules: dict) -> Classification:
    aid = activity_id(summary.get("activityId"))
    override = rules["overrides"].get(aid)
    if override is not None:
        return Classification(override, "manual_override")
    keys = {type_key(summary, "activityType"), type_key(detail, "activityTypeDTO")} - {""}
    names = [item.get("activityName") for item in (summary, detail or {})]
    names = [name.casefold() for name in names if isinstance(name, str)]
    # Most specific (name + type) wins; when equally specific, latest rule wins.
    for rule in sorted(reversed(rules["rules"]), key=lambda item: bool(item["name_contains"]), reverse=True):
        if normalized_key(rule["type_key"]) not in keys:
            continue
        condition = rule["name_contains"].casefold()
        if condition and not any(condition in name for name in names):
            continue
        return Classification(rule["category"], "custom_rule")
    return classify(summary, detail)


def read_local_record(store: ActivityStore, aid: str, filename: str) -> dict:
    if filename not in ("summary.json", "detail.json"):
        raise PrivateFileError("Nieobsługiwany rodzaj lokalnego rekordu.")
    try:
        value = json.loads(read_private(store.activity_dir(aid) / filename, MAX_RECORD_BYTES))
    except (FileNotFoundError, ValueError, UnicodeError, FitError):
        raise PrivateFileError("Brak poprawnego lokalnego rekordu aktywności. Uruchom sync.") from None
    if not isinstance(value, dict) or activity_id(value.get("activityId")) != aid:
        raise PrivateFileError("Niezgodny identyfikator lokalnego rekordu aktywności.")
    return value


def _reclassified_snapshot(store: ActivityStore, snapshot: dict, rules: dict):
    categories, sources = Counter(), Counter()
    updated = []
    changes = 0
    for old in snapshot["activities"]:
        aid = old.get("activity_id")
        if not isinstance(aid, str) or activity_id(aid) != aid:
            raise PrivateFileError("Nieprawidłowy identyfikator w lokalnym indeksie.")
        summary = read_local_record(store, aid, "summary.json")
        detail = read_local_record(store, aid, "detail.json") if old.get("detail_status") == "ok" else None
        category = classify_with_rules(summary, detail, rules)
        changes += old["category"] != category.category
        updated.append({**old, "category": category.category, "classification_source": category.source})
        categories[category.category] += 1
        sources[category.source] += 1
    # Retain the synchronization evidence (timestamp, window and download counts).
    report = {
        **snapshot["report"],
        "classification": dict(sorted(categories.items())),
        "classification_sources": dict(sorted(sources.items())),
        "classification_updated_utc": datetime.now(timezone.utc).isoformat(),
        "reclassified_count": changes,
    }
    return {"report": report, "activities": updated}


def reclassify(store: ActivityStore) -> dict:
    with store.locked():
        snapshot = store.load_index()
        updated = _reclassified_snapshot(store, snapshot, load_rules(store))
        store.index(updated)
        from .database import import_locked  # Avoid module-level circular import.
        try:
            updated["report"]["database"] = import_locked(store, updated)
        except (sqlite3.Error, PrivateFileError, OSError):
            updated["report"]["database"] = {"status": "error", "reason": "local_database_error"}
        store.index(updated)
        return updated["report"]


def add_rule(store: ActivityStore, *, type_key_value: str, name_contains: str, category: str) -> None:
    key = normalized_key(type_key_value)
    name = name_contains.strip()
    if not key or category not in CATEGORIES:
        raise PrivateFileError("Niepoprawna reguła klasyfikacji.")
    with store.locked():
        rules = load_rules(store)
        rules["rules"] = [x for x in rules["rules"] if not (
            normalized_key(x["type_key"]) == key and x["name_contains"].casefold() == name.casefold()
        )]
        rules["rules"].append({"type_key": key, "name_contains": name, "category": category})
        write_json(store.root / "classification.json", rules)


def remove_rule(store: ActivityStore, *, type_key_value: str, name_contains: str) -> None:
    key = normalized_key(type_key_value)
    name = name_contains.strip().casefold()
    if not key:
        raise PrivateFileError("Niepoprawny typ aktywności.")
    with store.locked():
        rules = load_rules(store)
        rules["rules"] = [x for x in rules["rules"] if not (
            normalized_key(x["type_key"]) == key and x["name_contains"].casefold() == name
        )]
        write_json(store.root / "classification.json", rules)


def set_override(store: ActivityStore, aid: str, category: str | None) -> None:
    if activity_id(aid) != aid or (category is not None and category not in CATEGORIES):
        raise PrivateFileError("Niepoprawny identyfikator lub kategoria.")
    with store.locked():
        snapshot = store.load_index()
        if not any(item.get("activity_id") == aid for item in snapshot["activities"]):
            raise PrivateFileError("Aktywność nie istnieje w lokalnym indeksie.")
        rules = load_rules(store)
        if category is None:
            rules["overrides"].pop(aid, None)
        else:
            rules["overrides"][aid] = category
        write_json(store.root / "classification.json", rules)
