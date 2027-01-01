"""WEB-024: aerobic decoupling from FIT samples of comparable running sessions.

Descriptive only. Decoupling = (EF first half - EF second half) / EF first half * 100, where
EF = speed [m/min] / heart rate [bpm], time-weighted over each half of the moving time.
A positive value means lower efficiency in the second half. Sessions that do not meet every
rule are excluded with a reason; a missing value is null, never zero.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import median

from .database import connection
from .load_analytics import _covered
from .running_efficiency import CATEGORY_SCOPE, RUN_CATEGORY_SQL, SCOPE_LABELS, SCOPE_MEMBERS, SCOPES
from .training_analytics import today_local

MIN_MOVING_S = 30 * 60
MAX_GAP_S = 10.0
MIN_COVERAGE = 0.8
MIN_WEEK_SAMPLES = 4
SESSION_TYPE = {"outdoor": "Na zewnątrz", "treadmill": "Bieżnia", "unspecified": "Nieokreślony"}


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _halves(points: list[tuple[datetime, float | None, float | None]]) -> dict:
    """Time-weighted EF for each half. points are (time, speed_mps, hr_bpm) sorted by time."""
    start, end = points[0][0], points[-1][0]
    middle = start + (end - start) / 2
    sums = {1: [0.0, 0.0, 0.0], 2: [0.0, 0.0, 0.0]}  # speed*dt, hr*dt, dt
    valid_s = 0.0
    total_s = (end - start).total_seconds()
    for (prev_t, _, _), (t, speed, hr) in zip(points, points[1:]):
        dt = (t - prev_t).total_seconds()
        if speed is None or hr is None or speed <= 0 or hr <= 0:
            continue
        half = 1 if t <= middle else 2
        sums[half][0] += speed * dt
        sums[half][1] += hr * dt
        sums[half][2] += dt
        valid_s += dt
    ef = {}
    for half in (1, 2):
        speed_dt, hr_dt, dt = sums[half]
        ef[half] = round((speed_dt / dt) * 60 / (hr_dt / dt), 3) if dt > 0 else None
    return {"coverage": round(valid_s / total_s, 3) if total_s > 0 else 0.0, "ef": ef}


def _session(row, points: list[tuple[datetime, float | None, float | None]]) -> dict:
    scope = CATEGORY_SCOPE.get(row["category"], "unspecified")
    moving = row["moving_s"]
    result = {
        "activity_id": row["activity_id"], "local_date": row["local_date"], "category": row["category"],
        "scope": scope, "moving_s": round(moving, 1) if moving and moving > 0 else None,
        "samples": len(points), "first_half_efficiency": None, "second_half_efficiency": None,
        "decoupling_pct": None, "included": False, "exclusion_reason": None,
    }
    reason = None
    if scope == "unspecified":
        reason = "unspecified_category"
    elif not moving or moving <= 0:
        reason = "missing_time"
    elif row["sessions"] != 1:
        reason = "not_single_fit_session"
    elif moving < MIN_MOVING_S:
        reason = "too_short_time"
    elif len(points) < 2:
        reason = "no_samples"
    elif any((b[0] - a[0]).total_seconds() > MAX_GAP_S for a, b in zip(points, points[1:])):
        reason = "sample_gap"
    if reason is None:
        halves = _halves(points)
        if halves["coverage"] < MIN_COVERAGE or halves["ef"][1] is None or halves["ef"][2] is None:
            reason = "insufficient_samples"
        else:
            result["first_half_efficiency"] = halves["ef"][1]
            result["second_half_efficiency"] = halves["ef"][2]
            result["decoupling_pct"] = round((halves["ef"][1] - halves["ef"][2]) / halves["ef"][1] * 100, 1)
            result["included"] = True
    result["exclusion_reason"] = reason
    return result


def _stats(sessions: list[dict]) -> dict:
    values = [s["decoupling_pct"] for s in sessions if s["included"]]
    return {"sessions": len(values),
            "median_decoupling_pct": round(median(values), 1) if values else None}


def _scope_rows(sessions: list[dict], scope: str) -> list[dict]:
    return [s for s in sessions if s["included"] and s["scope"] in SCOPE_MEMBERS[scope]]


def decoupling_report(store, *, weeks: int = 12, end: date | None = None) -> dict:
    if not 1 <= weeks <= 52:
        raise ValueError("invalid_weeks")
    end = end or today_local()
    monday = end - timedelta(days=end.weekday())
    series_start = monday - timedelta(weeks=weeks - 1)
    placeholders = ",".join("?" * len(RUN_CATEGORY_SQL))
    params = (series_start.isoformat(), end.isoformat(), *RUN_CATEGORY_SQL)
    with store.locked(), connection(store, create=False) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        activities = db.execute(f"""
            SELECT a.activity_id,a.local_date,a.category,a.moving_s,COALESCE(f.sessions,0) sessions
            FROM activities a LEFT JOIN (
                SELECT activity_id,COUNT(*) sessions FROM fit_sessions GROUP BY activity_id
            ) f USING(activity_id)
            WHERE a.local_date BETWEEN ? AND ? AND a.category IN ({placeholders})
            ORDER BY a.local_date, a.activity_id
        """, params).fetchall()
        records = db.execute(f"""
            SELECT r.activity_id,r.timestamp_utc,r.speed_mps,r.hr_bpm
            FROM fit_records r JOIN activities a USING(activity_id)
            WHERE a.local_date BETWEEN ? AND ? AND a.category IN ({placeholders})
            ORDER BY r.activity_id, r.seq
        """, params).fetchall()
        unknown_dates = db.execute("SELECT COUNT(*) FROM activities WHERE local_date IS NULL").fetchone()[0]

    by_activity: dict[str, list] = defaultdict(list)
    for row in records:
        when = _parse(row["timestamp_utc"])
        if when is not None:
            by_activity[row["activity_id"]].append((when, row["speed_mps"], row["hr_bpm"]))

    sessions = []
    for row in activities:
        points = sorted(by_activity.get(row["activity_id"], []), key=lambda p: p[0])
        sessions.append(_session(row, points))

    groups = {}
    for scope in SCOPES:
        weekly = []
        for week in range(weeks):
            first = series_start + timedelta(weeks=week)
            last = first + timedelta(days=6)
            in_week = [s for s in _scope_rows(sessions, scope)
                       if first.isoformat() <= s["local_date"] <= last.isoformat()]
            stats = _stats(in_week)
            reason = None
            if stats["sessions"] and stats["sessions"] < MIN_WEEK_SAMPLES:
                reason = "insufficient_samples"
                stats["median_decoupling_pct"] = None
            elif not stats["sessions"]:
                reason = "no_sessions"
            weekly.append({"week_start": first.isoformat(), "week_end": last.isoformat(),
                           "window_complete": _covered(metadata, first, last),
                           **stats, "reason": reason})
        groups[scope] = {"label": SCOPE_LABELS[scope], "summary": _stats(_scope_rows(sessions, scope)),
                         "weekly": weekly}

    exclusions: dict[str, int] = defaultdict(int)
    for s in sessions:
        if s["exclusion_reason"]:
            exclusions[s["exclusion_reason"]] += 1

    return {
        "end_date": end.isoformat(),
        "start_date": series_start.isoformat(),
        "weeks": weeks,
        "units": {"decoupling": "%", "efficiency": "m/min na 1 bpm", "moving_time": "s"},
        "criteria": {"min_moving_s": MIN_MOVING_S, "max_sample_gap_s": MAX_GAP_S,
                     "min_coverage": MIN_COVERAGE, "single_fit_session": True,
                     "min_week_samples": MIN_WEEK_SAMPLES},
        "groups": groups,
        "sessions": sessions,
        "exclusion_counts": dict(exclusions),
        "unknown_local_date_activities": unknown_dates,
        "definitions": {
            "decoupling": "(EF pierwszej połowy − EF drugiej połowy) / EF pierwszej połowy × 100. Dodatnia wartość = niższa efektywność w drugiej połowie.",
            "efficiency": "Prędkość [m/min] / średnie tętno [bpm], liczona z próbek FIT, ważona czasem trwania próbek.",
            "halves": "Połowy wyznaczane po czasie ruchu, nie po liczbie próbek.",
            "coverage": "Część czasu z prawidłową prędkością i tętnem; poniżej 80 % sesja jest wykluczona.",
            "missing": "Brak próbek, przerwa dłuższa niż 10 s lub zbyt mało danych wyklucza sesję z powodem; brak nie jest zerem.",
            "limits": "Temperatura, nawodnienie, zmęczenie i interwały nie są korygowane ani rozpoznawane.",
        },
    }
