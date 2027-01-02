"""Strict allowlist schema and validator for the training context v2 export (schema_version 2).

Reuses the v1 leaf schemas (sessions, zones, groups, wellness metrics) so both contracts stay
aligned, but the v2 object itself is defined here and never accepts unknown keys.
"""
from __future__ import annotations

from datetime import date, timedelta
import math
import re

from .ai_export import (
    COUNT, DAY, GROUP, METRIC, NUM, SESSION, SERIES, SPORTS as SESSION_SPORTS, METHODS, STATES,
    WELLNESS_FIELDS, ZONE, _check, arr, en, obj, opt,
)
from .classification import CATEGORIES
from .private_files import PrivateFileError
from .recovery import FIELDS, SOURCES
from .training_planning import CYCLE_TYPES, GOAL_TYPES, MOODS, PLAN_STATUSES, SPORTS as WORKOUT_SPORTS
from .training_summary_schema import SUMMARY_METHODS

SOURCE_KEYS = {s: tuple(FIELDS[s]) + (("hrv_status",) if s == "hrv" else ()) for s in SOURCES}

SCHEMA_VERSION_V2 = 2
EXPORT_NAME_V2 = "training-context-v2.json"
MIN_MAX_CHARS = 5000
MAX_MAX_CHARS = 200000
DEFAULT_MAX_CHARS = 60000
MAX_DAYS = 30
PLAN_HORIZON_DAYS = 28
RECENT_DAYS = 7
HISTORY_MONTHS = 24
# Freshness thresholds in days, measured from the end of the export window.
FRESHNESS_DAYS = {"activities": 2, "wellness": 2, "zones": 30}
TRIM_ORDER = ("laps_older", "wellness_days", "laps_recent", "planned_weeks", "history_months")
GOAL_STATUSES = ("configured", "unconfigured")
FEEDBACK_STATUSES = ("recorded", "not_entered")
FRESHNESS_STATUSES = ("fresh", "stale", "missing")
FRESHNESS_SOURCES = tuple(FRESHNESS_DAYS)


def _plan_ref_ok(value):
    return isinstance(value, str) and re.fullmatch(r"p[0-9]{4,8}", value) is not None


def _period_ok(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{4}-[0-9]{2}", value) is None:
        return False
    try:
        date.fromisoformat(value + "-01")
    except ValueError:
        return False
    return True


def _check_v2(value, schema):
    """Leaf checks specific to v2; everything else delegates to the v1 validator."""
    if isinstance(schema, tuple):
        kind, content = schema
        if kind == "opt":
            return value is None or _check_v2(value, content)
        if kind == "enum":
            return any(type(value) is type(x) and value == x for x in content)
        if kind == "obj":
            return isinstance(value, dict) and set(value) == set(content) and all(
                _check_v2(value[k], s) for k, s in content.items())
        if kind == "arr":
            return isinstance(value, list) and all(_check_v2(x, content) for x in value)
        return False
    if schema == "plan_ref":
        return _plan_ref_ok(value)
    if schema == "period":
        return _period_ok(value)
    if schema == "counts":
        return isinstance(value, dict) and set(value) <= set(CATEGORIES) and all(
            type(v) is int and v >= 0 for v in value.values())
    if schema == "wellness":
        return isinstance(value, dict) and set(value) <= set(WELLNESS_FIELDS) and all(
            _check_v2(v, WELLNESS_FIELDS[k]) for k, v in value.items())
    if schema == "signed":
        return type(value) in (int, float) and math.isfinite(value)
    return _check(value, schema)


def _e(values):
    return en(tuple(values))


TRIM_COUNTS = obj({key: COUNT for key in TRIM_ORDER})
SCHEMA_V2 = obj({
    "schema_version": en((SCHEMA_VERSION_V2,)),
    "hub_version": "version",
    "period": obj({"from": "date", "through": "date", "days": COUNT}),
    "source_freshness": arr(obj({"source": _e(FRESHNESS_SOURCES), "as_of": DAY, "age_days": opt(COUNT),
                                 "max_age_days": COUNT, "status": _e(FRESHNESS_STATUSES)})),
    "coverage": obj({"budget": obj({"max_chars": COUNT, "trimmed": TRIM_COUNTS}),
                     "last_sync_start": DAY, "last_sync_end": DAY, "last_sync_status": en(STATES),
                     "last_import_status": en(STATES), "activities_without_date": COUNT,
                     "last_recovery_run_date_utc": DAY,
                     "last_recovery_run_chunks": arr(obj({"source": en(SOURCES), "status": en(STATES),
                                                           "chunks": COUNT}))}),
    "athlete": obj({"goal": obj({"status": _e(GOAL_STATUSES), "goal_type": opt(_e(sorted(GOAL_TYPES))),
                                 "event_date": DAY, "days_to_event": opt("signed"),
                                 "target_time_s": opt(COUNT)}),
                    # Only numeric profile fields: preferences and limitations are free text and stay out.
                    "profile": obj({"configured": en((True, False)), "sessions_per_week": opt(COUNT),
                                    "available_days_count": COUNT})}),
    "plans": obj({"items": arr(obj({"ref": "plan_ref", "status": _e(sorted(PLAN_STATUSES)),
                                    "goal_type": opt(_e(sorted(GOAL_TYPES))),
                                    "cycles": arr(obj({"cycle_type": _e(CYCLE_TYPES), "start_date": "date",
                                                       "end_date": "date"}))})),
                  "planned_weeks": arr(obj({"week_start": "date", "planned": COUNT, "skipped": COUNT,
                                            "matched": COUNT,
                                            "by_sport": obj({s: COUNT for s in sorted(WORKOUT_SPORTS)})}))}),
    "latest_zone_profiles": arr(obj({"captured_date_utc": DAY, "sport": en(SESSION_SPORTS),
                                     "method": en(METHODS),
                                     **{k: NUM for k in ("max_hr", "resting_hr", "threshold_hr",
                                                         *(f"z{i}_floor" for i in range(1, 6)))}})),
    "activities": arr(obj({"ref": "ref", "date": "date", "category": en(CATEGORIES),
                           "fit_status": en(("decoded", "error", "pending_or_unavailable")),
                           "training_load": NUM, "aerobic_effect": NUM, "anaerobic_effect": NUM,
                           "garmin_reported_zone_s": ZONE, "sessions": arr(SESSION), "laps": arr(SESSION),
                           "feedback": obj({"status": _e(FEEDBACK_STATUSES), "rpe": opt(COUNT),
                                            "mood": opt(_e(sorted(MOODS))), "fatigue": opt(COUNT),
                                            "pain": opt(COUNT)})})),
    "wellness_daily": arr(obj({"date": "date", "sources": arr(obj({"source": en(SOURCES), "series": en(SERIES),
                                                                   "fetched_date_utc": DAY, "metrics": "wellness"}))})),
    "weekly": arr(obj({"week_start": "date", "from": "date", "through": "date", "groups": arr(GROUP)})),
    "training_history": obj({
        "method": _e(sorted(SUMMARY_METHODS)),
        "months": arr(obj({"period": "period", "activities": COUNT, "category_counts": "counts",
                           "duration_s": METRIC, "distance_m": METRIC, "training_load": METRIC})),
    }),
    "semantics": obj({
        "historical_zone_bounds_known": en((False,)), "zone_seconds_mapping_live_verified": en((False,)),
        "fit_pace_basis": en(("timer_not_moving",)), "cadence_unit": en(("fit_cycles_per_min",)),
        "aggregation_basis": en(("single_fit_session_only",)), "raw_samples_included": en((False,)),
        "readiness_or_recovery_time_inferred": en((False,)), "free_text_included": en((False,)),
        "history_outside_window": en(("monthly_summary_only",)),
        "planned_horizon_days": en((PLAN_HORIZON_DAYS,)), "pseudonym_scope": en(("single_file",)),
        "stale_sources": en(("export_fails",)),
    }),
})


def validate_context_v2(data, text_length: int | None = None) -> dict:
    """Strict validation; raises PrivateFileError on any deviation. Returns a short summary."""
    if not _check_v2(data, SCHEMA_V2):
        raise PrivateFileError("Eksport v2 niezgodny ze schematem lub zawiera nieznane pola.")
    start = date.fromisoformat(data["period"]["from"])
    end = date.fromisoformat(data["period"]["through"])
    days = data["period"]["days"]
    if not 1 <= days <= MAX_DAYS or (end - start).days + 1 != days:
        raise PrivateFileError("Niepoprawny zakres eksportu.")
    expected = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    if [r["date"] for r in data["wellness_daily"]] != expected:
        raise PrivateFileError("Brak pełnego kalendarza wellness w eksporcie.")
    refs = [r["ref"] for r in data["activities"]]
    if len(set(refs)) != len(refs) or any(r["date"] not in expected for r in data["activities"]):
        raise PrivateFileError("Niepoprawne referencje lub daty aktywności.")
    plan_refs = [p["ref"] for p in data["plans"]["items"]]
    if len(set(plan_refs)) != len(plan_refs):
        raise PrivateFileError("Zduplikowane referencje planów.")
    for day in data["wellness_daily"]:
        for row in day["sources"]:
            keys = set(SOURCE_KEYS[row["source"]])
            if set(row["metrics"]) != keys:
                raise PrivateFileError("Niezgodne pola źródła wellness.")
    budget = data["coverage"]["budget"]
    if budget["max_chars"] < MIN_MAX_CHARS or budget["max_chars"] > MAX_MAX_CHARS:
        raise PrivateFileError("Niepoprawny limit budżetu.")
    if text_length is not None and text_length > budget["max_chars"]:
        raise PrivateFileError("Plik przekracza limit budżetu.")
    months = [m["period"] for m in data["training_history"]["months"]]
    if months != sorted(set(months)) or any(m >= start.isoformat()[:7] for m in months):
        raise PrivateFileError("Niepoprawne okresy historii.")
    return {"status": "valid", "schema_version": SCHEMA_VERSION_V2, "days": days,
            "activities": len(refs), "plans": len(plan_refs),
            "wellness_days_with_records": sum(bool(r["sources"]) for r in data["wellness_daily"]),
            "sessions": sum(len(r["sessions"]) for r in data["activities"]),
            "laps": sum(len(r["laps"]) for r in data["activities"]),
            "history_months": len(months), "trimmed": dict(budget["trimmed"])}

