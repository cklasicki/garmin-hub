"""WEB-023: running efficiency (speed relative to heart rate) in comparable sessions.

Descriptive only. Efficiency factor = speed [m/min] / average heart rate [bpm], per session.
Outdoor and treadmill runs are kept apart; the "all" scope is an informational summary of both.
A session enters a result only when it passes every comparability rule; the reason for each
exclusion is returned. Missing values are null, never zero. Intervals and run quality are not
recognised, so medians reduce, but do not remove, the effect of unusual sessions.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import median

from .database import connection
from .load_analytics import _covered
from .training_analytics import today_local

MIN_MOVING_S = 20 * 60
MIN_DISTANCE_M = 3000.0
MIN_TREND_SAMPLES = 4
TREND_DAYS = 28
SCOPES = ("outdoor", "treadmill", "all")
SCOPE_LABELS = {"outdoor": "Bieg na zewnątrz", "treadmill": "Bieżnia", "all": "Bieg ogółem"}
SCOPE_MEMBERS = {"outdoor": ("outdoor",), "treadmill": ("treadmill",), "all": ("outdoor", "treadmill")}
CATEGORY_SCOPE = {"running_outdoor": "outdoor", "running_treadmill": "treadmill"}
RUN_CATEGORY_SQL = ("running_outdoor", "running_treadmill", "running_unspecified")


def _session(row) -> dict:
    scope = CATEGORY_SCOPE.get(row["category"], "unspecified")
    distance, moving, hr = row["distance_m"], row["moving_s"], row["average_hr_bpm"]
    speed_mps = distance / moving if distance and moving and distance > 0 and moving > 0 else None
    reason = None
    if scope == "unspecified":
        reason = "unspecified_category"
    elif not moving or moving <= 0:
        reason = "missing_time"
    elif not distance or distance <= 0:
        reason = "missing_distance"
    elif not hr or hr <= 0:
        reason = "missing_heart_rate"
    elif row["sessions"] != 1:
        reason = "not_single_fit_session"
    elif moving < MIN_MOVING_S:
        reason = "too_short_time"
    elif distance < MIN_DISTANCE_M:
        reason = "too_short_distance"
    hr_valid = hr is not None and hr > 0
    return {
        "activity_id": row["activity_id"],
        "local_date": row["local_date"],
        "category": row["category"],
        "scope": scope,
        "included": reason is None,
        "exclusion_reason": reason,
        "distance_km": round(distance / 1000, 3) if distance and distance > 0 else None,
        "moving_s": round(moving, 1) if moving and moving > 0 else None,
        "speed_kmh": round(speed_mps * 3.6, 2) if speed_mps else None,
        "pace_s_per_km": round(1000 / speed_mps, 1) if speed_mps else None,
        "avg_hr_bpm": hr if hr_valid else None,
        "efficiency": round(speed_mps * 60 / hr, 3) if speed_mps and hr_valid else None,
    }


def _stats(sessions: list[dict]) -> dict:
    """Medians over included sessions only; None when there are none."""
    def med(key):
        values = [s[key] for s in sessions if s[key] is not None]
        return round(median(values), 3) if values else None
    return {
        "sessions": len(sessions),
        "median_efficiency": med("efficiency"),
        "median_speed_kmh": med("speed_kmh"),
        "median_pace_s_per_km": med("pace_s_per_km"),
        "median_avg_hr_bpm": med("avg_hr_bpm"),
    }


def _scope_rows(sessions: list[dict], scope: str) -> list[dict]:
    members = SCOPE_MEMBERS[scope]
    return [s for s in sessions if s["included"] and s["scope"] in members]


def _trend(sessions: list[dict], end: date, metadata: dict, scope: str) -> dict:
    recent_first = end - timedelta(days=TREND_DAYS - 1)
    previous_first = recent_first - timedelta(days=TREND_DAYS)
    rows = _scope_rows(sessions, scope)
    recent = [s for s in rows if recent_first.isoformat() <= s["local_date"] <= end.isoformat()]
    previous = [s for s in rows if previous_first.isoformat() <= s["local_date"] < recent_first.isoformat()]
    result = {"recent_28d": _stats(recent), "previous_28d": _stats(previous),
              "change_pct": None, "reason": None}
    if not _covered(metadata, previous_first, end):
        result["reason"] = "incomplete_window"
    elif len(recent) < MIN_TREND_SAMPLES or len(previous) < MIN_TREND_SAMPLES:
        result["reason"] = "insufficient_samples"
    else:
        base = result["previous_28d"]["median_efficiency"]
        now = result["recent_28d"]["median_efficiency"]
        if base:
            result["change_pct"] = round((now / base - 1) * 100, 1)
    return result


def efficiency_report(store, *, weeks: int = 12, end: date | None = None) -> dict:
    if not 1 <= weeks <= 52:
        raise ValueError("invalid_weeks")
    end = end or today_local()
    monday = end - timedelta(days=end.weekday())
    series_start = monday - timedelta(weeks=weeks - 1)
    fetch_start = min(series_start, end - timedelta(days=2 * TREND_DAYS - 1))
    placeholders = ",".join("?" * len(RUN_CATEGORY_SQL))
    with store.locked(), connection(store, create=False) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        rows = db.execute(f"""
            SELECT a.activity_id,a.local_date,a.category,a.distance_m,a.moving_s,a.average_hr_bpm,
                   COALESCE(f.sessions,0) sessions
            FROM activities a LEFT JOIN (
                SELECT activity_id,COUNT(*) sessions FROM fit_sessions GROUP BY activity_id
            ) f USING(activity_id)
            WHERE a.local_date BETWEEN ? AND ? AND a.category IN ({placeholders})
            ORDER BY a.local_date, a.activity_id
        """, (fetch_start.isoformat(), end.isoformat(), *RUN_CATEGORY_SQL)).fetchall()
        unknown_dates = db.execute("SELECT COUNT(*) FROM activities WHERE local_date IS NULL").fetchone()[0]

    all_sessions = [_session(row) for row in rows]
    series_first, series_last = series_start.isoformat(), end.isoformat()
    sessions = [s for s in all_sessions if series_first <= s["local_date"] <= series_last]

    exclusions: dict[str, int] = defaultdict(int)
    for s in sessions:
        if s["exclusion_reason"]:
            exclusions[s["exclusion_reason"]] += 1

    groups = {}
    for scope in SCOPES:
        weekly = []
        for week in range(weeks):
            first = series_start + timedelta(weeks=week)
            last = first + timedelta(days=6)
            in_week = [s for s in _scope_rows(sessions, scope)
                       if first.isoformat() <= s["local_date"] <= last.isoformat()]
            weekly.append({"week_start": first.isoformat(), "week_end": last.isoformat(),
                           "window_complete": _covered(metadata, first, last), **_stats(in_week)})
        groups[scope] = {
            "label": SCOPE_LABELS[scope],
            "summary": _stats(_scope_rows(sessions, scope)),
            "trend": _trend(all_sessions, end, metadata, scope),
            "weekly": weekly,
        }

    return {
        "end_date": end.isoformat(),
        "start_date": series_start.isoformat(),
        "weeks": weeks,
        "units": {"speed": "km/h", "pace": "s/km", "efficiency": "m/min na 1 bpm", "hr": "bpm"},
        "criteria": {"min_moving_s": MIN_MOVING_S, "min_distance_m": MIN_DISTANCE_M,
                     "single_fit_session": True, "min_trend_samples": MIN_TREND_SAMPLES,
                     "trend_days": TREND_DAYS},
        "groups": groups,
        "sessions": sessions,
        "exclusion_counts": dict(exclusions),
        "unknown_local_date_activities": unknown_dates,
        "definitions": {
            "efficiency": "Prędkość [m/min] podzielona przez średnie tętno [bpm]. Wyższa = więcej tempa przy tym samym tętnie.",
            "speed": "Dystans podzielony przez czas ruchu z podsumowania aktywności.",
            "trend": "Mediana ostatnich 28 dni względem poprzednich 28 dni, w procentach. Wymaga pełnego okna z synchronizacji i minimum 4 sesji w każdym oknie.",
            "scopes": "Bieg na zewnątrz i bieżnia są liczone osobno; bieg ogółem jest zestawieniem informacyjnym.",
            "missing": "Brak czasu, dystansu lub tętna wyklucza sesję z powodem; brak nie jest zerem.",
            "limits": "Interwały i jakość treningu nie są rozpoznawane; pogoda, zmęczenie i sen nie są korygowane.",
        },
    }
