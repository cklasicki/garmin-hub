"""Discover response shapes without persisting payload values or activity IDs."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta, timezone

from .api import ApiError, Client

MAX_FIELDS = 300
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,80}\Z")


def shape(value) -> dict:
    """Summarize field names and types, including heterogeneous array items.

    Results contain no leaf values. Dynamic/numeric keys are generalized.
    This is metadata, not a formal JSON Schema.
    """
    fields: dict[str, set[str]] = {}

    def visit(item, path: str, depth: int) -> None:
        if len(fields) >= MAX_FIELDS and path not in fields:
            return
        if item is None:
            kind = "null"
        elif isinstance(item, bool):
            kind = "boolean"
        elif isinstance(item, int):
            kind = "integer"
        elif isinstance(item, float):
            kind = "number"
        elif isinstance(item, str):
            kind = "string"
        elif isinstance(item, list):
            kind = "array"
        elif isinstance(item, dict):
            kind = "object"
        else:
            kind = "unknown"
        fields.setdefault(path, set()).add(kind)
        if depth >= 7:
            return
        if isinstance(item, dict):
            for key, child in list(item.items())[:100]:
                safe_key = key if _FIELD_NAME.fullmatch(key) else "[dynamic-key]"
                visit(child, f"{path}.{safe_key}", depth + 1)
        elif isinstance(item, list):
            for child in item[:5]:
                visit(child, path + "[]", depth + 1)

    visit(value, "$", 0)
    result = {"fields": {p: sorted(types) for p, types in sorted(fields.items())}}
    if isinstance(value, (list, dict)):
        result["root_item_count"] = len(value)
    return result


def find_activity_id(value) -> str | None:
    candidates = value if isinstance(value, list) else []
    if isinstance(value, dict):
        for key in ("activities", "activityList", "activityDTOs", "data"):
            if isinstance(value.get(key), list):
                candidates = value[key]
                break
    for item in candidates:
        if isinstance(item, dict):
            raw = item.get("activityId")
            if isinstance(raw, (str, int)) and not isinstance(raw, bool):
                raw = str(raw)
                if raw.isascii() and raw.isdecimal() and len(raw) <= 30 and int(raw) > 0:
                    return raw
    return None


def describe_download(data: bytes) -> dict:
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = [item for item in archive.infolist() if not item.is_dir()]
            return {"format": "zip", "entry_count": len(entries),
                    "fit_entry_count": sum(item.filename.lower().endswith(".fit") for item in entries)}
    if len(data) >= 12 and data[8:12] == b".FIT":
        return {"format": "fit"}
    return {"format": "unknown", "byte_count": len(data)}


def run_probe(client: Client, *, days: int = 30, include_fit: bool = False,
              today: date | None = None, on_result=lambda item: None) -> dict:
    end = today or date.today()
    start = end - timedelta(days=days - 1)
    # A one-week health sample is sufficient to discover data fields.
    health_start = end - timedelta(days=min(days, 7) - 1)
    health_dates = {"startDate": health_start.isoformat(), "endDate": end.isoformat()}
    report = {
        "probe_version": 1,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "activity_window_days": days,
        "activity_sample_limit": 5,
        "health_sample_days": min(days, 7),
        "raw_values_stored": False,
        "endpoints": [],
    }
    stopped = False

    def record(item):
        report["endpoints"].append(item)
        on_result(item)

    def json_call(name, path, params=None):
        nonlocal stopped
        if stopped:
            record({"name": name, "status": "skipped", "reason": "previous_401_429_or_network_error"})
            return None
        try:
            status, value = client.get_json(path, params=params)
            record({"name": name, "status": "ok" if value not in (None, [], {}) else "empty",
                    "http": status, **shape(value)})
            return value
        except ApiError as exc:
            record({"name": name, "status": "error", "http": exc.status, "reason": exc.code})
            if exc.status in (401, 429) or exc.code in ("network_or_tls_error", "network_error", "tls_error"):
                stopped = True
            return None

    json_call("activity_types", "/activity-service/activity/activityTypes/simple")
    activities = json_call("activities", "/activitylist-service/activities/search/activities", {
        "start": 0, "limit": 5, "startDate": start.isoformat(), "endDate": end.isoformat(),
    })
    aid = find_activity_id(activities)
    if aid:
        json_call("activity_detail", f"/activity-service/activity/{aid}")
        json_call("activity_workouts", f"/activity-service/activity/{aid}/workouts")
    else:
        for name in ("activity_detail", "activity_workouts"):
            record({"name": name, "status": "skipped", "reason": "no_activity_id_in_sample"})
    if not include_fit or not aid or stopped:
        record({"name": "activity_file", "status": "skipped", "reason":
                "not_requested" if not include_fit else "previous_error_or_missing_activity"})
    else:
        try:
            response = client.get(f"/download-service/files/activity/{aid}",
                accept="application/zip, application/x-zip-compressed, application/octet-stream")
            info = describe_download(response.body)
            record({"name": "activity_file",
                    "status": "ok" if info["format"] != "unknown" else "unexpected_format",
                    "http": response.status, **info})
        except (zipfile.BadZipFile, OSError):
            record({"name": "activity_file", "status": "error", "reason": "invalid_archive"})
        except ApiError as exc:
            record({"name": "activity_file", "status": "error", "http": exc.status, "reason": exc.code})
            if exc.status in (401, 429) or exc.code in ("network_or_tls_error", "network_error", "tls_error"):
                stopped = True

    for name, path, params in [
        ("heart_rate_zones", "/biometric-service/heartRateZones/v2", None),
        ("hrv_daily", f"/hrv-service/hrv/daily/{health_start}/{end}", None),
        ("vo2max", f"/metrics-service/metrics/maxmet/daily/{health_start}/{end}", None),
        ("sleep", "/sleep-service/sleep/dailySleepSummariesByDate", health_dates),
        ("body_battery", "/wellness-service/wellness/bodyBattery/reports/daily", health_dates),
        ("stress", f"/usersummary-service/stats/stress/daily/{health_start}/{end}", None),
        ("daily_summary", "/usersummary-service/v2/dailysummaries", health_dates),
        ("daily_heart_rate", "/wellness-service/wellness/dailyHeartRate", {"date": end.isoformat()}),
    ]:
        json_call(name, path, params)
    return report
