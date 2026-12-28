"""Activity list contracts, pagination and conservative sport classification."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date

from .api import ApiError, Client

ACTIVITIES_PATH = "/activitylist-service/activities/search/activities"
PAGE_SIZE = 20
MAX_PAGES = 200
ID_PATTERN = re.compile(r"[0-9]{1,30}\Z")


def activity_id(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    raw = str(value)
    if not ID_PATTERN.fullmatch(raw) or int(raw) <= 0:
        return None
    return str(int(raw))


def local_day(item: dict) -> date | None:
    value = item.get("startTimeLocal")
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def activity_array(value) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("activities", "activityList", "activityDTOs", "data"):
            if isinstance(value.get(key), list):
                return value[key]
    raise ApiError("unexpected_activity_list")


@dataclass
class ActivityPageResult:
    records: list[dict] = field(default_factory=list)
    pages: int = 0
    exhausted: bool = False
    duplicates: int = 0
    invalid_records: int = 0
    outside_window: int = 0
    missing_local_date: int = 0
    error_code: str | None = None
    error_http: int | None = None

    @property
    def complete(self) -> bool:
        return self.exhausted and not self.error_code and not (
            self.invalid_records or self.outside_window or self.missing_local_date or self.duplicates
        )

    def metadata(self) -> dict:
        return {
            "pages": self.pages, "exhausted": self.exhausted, "complete": self.complete,
            "unique_activities": len(self.records), "duplicates": self.duplicates,
            "invalid_records": self.invalid_records, "outside_window": self.outside_window,
            "missing_local_date": self.missing_local_date,
            "error_code": self.error_code, "error_http": self.error_http,
        }


def collect_activities(client: Client, start: date, end: date,
                       *, page_size: int = PAGE_SIZE, max_pages: int = MAX_PAGES) -> ActivityPageResult:
    if start > end or not 1 <= page_size <= 100 or not 1 <= max_pages <= MAX_PAGES:
        raise ValueError("invalid_activity_window")
    result = ActivityPageResult()
    seen: set[str] = set()
    offset = 0
    for _ in range(max_pages):
        try:
            _, value = client.get_json(ACTIVITIES_PATH, params={
                "start": offset, "limit": page_size,
                "startDate": start.isoformat(), "endDate": end.isoformat(),
            })
            page = activity_array(value)
        except ApiError as exc:
            result.error_code, result.error_http = exc.code, exc.status
            break
        result.pages += 1
        if not page:
            result.exhausted = True
            break
        new_ids = 0
        for item in page:
            aid = activity_id(item.get("activityId")) if isinstance(item, dict) else None
            if aid is None:
                result.invalid_records += 1
                continue
            if aid in seen:
                result.duplicates += 1
                continue
            seen.add(aid)
            new_ids += 1
            day = local_day(item)
            if day is None:
                result.missing_local_date += 1
                # Preserve the record; server-side date filtering is still in effect.
            elif not start <= day <= end:
                result.outside_window += 1
                continue
            result.records.append(item)
        if not new_ids:
            result.error_code = "pagination_no_progress"
            break
        # A short page does not guarantee exhaustion; request the next offset.
        offset += len(page)
    else:
        result.error_code = "pagination_page_limit"
    return result


def detail_for(client: Client, aid: str) -> dict:
    if activity_id(aid) != aid:
        raise ApiError("invalid_activity_id")
    _, value = client.get_json(f"/activity-service/activity/{aid}")
    if not isinstance(value, dict) or activity_id(value.get("activityId")) != aid:
        raise ApiError("unexpected_activity_detail")
    return value


def normalized_key(value) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")


def type_key(item: dict | None, key: str) -> str:
    value = item.get(key) if isinstance(item, dict) else None
    return normalized_key(value.get("typeKey")) if isinstance(value, dict) else ""


def has_gps(summary: dict, detail: dict | None) -> bool:
    data = [summary]
    if isinstance(detail, dict) and isinstance(detail.get("summaryDTO"), dict):
        data.append(detail["summaryDTO"])
    for item in data:
        for first, second in (("startLatitude", "startLongitude"), ("endLatitude", "endLongitude")):
            lat, lon = item.get(first), item.get(second)
            if (
                type(lat) in (int, float) and type(lon) in (int, float)
                and math.isfinite(lat) and math.isfinite(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180 and (lat != 0 or lon != 0)
            ):
                return True
    return False


@dataclass(frozen=True)
class Classification:
    category: str
    source: str


TREADMILL = {"treadmill_running", "treadmill", "running_treadmill"}
OUTDOOR = {"trail_running", "street_running", "road_running", "outdoor_running"}
RUNNING = {"running", "track_running", "indoor_running", "virtual_running", "ultra_run", "ultra_running"}
CROSS_FIT = {"crossfit", "cross_fit"}
STRENGTH = {"strength_training", "strength"}
HIIT = {"hiit", "high_intensity_interval_training"}
GENERIC_TRAINING = {"fitness_equipment", "training", "cardio_training", "cardio", "indoor_cardio", "other", "generic"}
WALKING = {"walking", "indoor_walking", "casual_walking", "speed_walking"}
_TREADMILL_NAME = re.compile(r"\b(treadmill|bieżni\w*|biezni\w*)\b", re.IGNORECASE)
_CROSSFIT_NAME = re.compile(r"\bcross[\s_-]*fit\b", re.IGNORECASE)
_RUN_NAME = re.compile(r"\b(run(?:ning)?|bieg\w*)\b", re.IGNORECASE)


def classify(summary: dict, detail: dict | None = None) -> Classification:
    # Detail can disambiguate a generic activity-list type; explicit conflicts are not guessed.
    keys = {type_key(summary, "activityType"), type_key(detail, "activityTypeDTO")} - {""}
    names = [item.get("activityName", "") for item in (summary, detail or {})]
    names = [name for name in names if isinstance(name, str)]
    has_treadmill_name = any(_TREADMILL_NAME.search(name) for name in names)
    has_crossfit_name = any(_CROSSFIT_NAME.search(name) for name in names)
    treadmill = bool(keys & TREADMILL)
    outdoor = bool(keys & OUTDOOR)
    crossfit = bool(keys & CROSS_FIT)
    running = bool(keys & (RUNNING | TREADMILL | OUTDOOR))
    walking = bool(keys & WALKING)
    if (treadmill and outdoor) or (crossfit and running) or (walking and (running or crossfit)):
        return Classification("unknown", "conflicting_type")
    if treadmill:
        return Classification("running_treadmill", "explicit_type")
    if outdoor:
        return Classification("running_outdoor", "explicit_type")
    if crossfit:
        return Classification("crossfit", "explicit_type")
    if running:
        if has_treadmill_name:
            return Classification("running_treadmill", "activity_name")
        # An indoor/virtual type alone does not establish a treadmill session.
        if not keys.intersection({"indoor_running", "virtual_running"}) and has_gps(summary, detail):
            return Classification("running_outdoor", "gps_metadata")
        return Classification("running_unspecified", "generic_running_type")
    if has_crossfit_name and keys <= (GENERIC_TRAINING | STRENGTH | HIIT):
        return Classification("crossfit", "activity_name")
    if has_treadmill_name and keys <= GENERIC_TRAINING and any(_RUN_NAME.search(name) for name in names):
        return Classification("running_treadmill", "activity_name")
    if walking:
        return Classification("walking", "explicit_type")
    if keys & STRENGTH:
        return Classification("strength_training", "explicit_type")
    if keys & HIIT:
        return Classification("hiit", "explicit_type")
    if keys & {"indoor_cardio", "cardio_training", "cardio"}:
        return Classification("cardio", "explicit_type")
    if keys:
        return Classification("other", "other_type")
    return Classification("unknown", "missing_type")
