"""Training context v2: versioned, pseudonymous, budgeted and freshness-checked export.

Offline only: reads the private SQLite projection and writes one private JSON file
(exports/training-context-v2.json, 600 in 700). v1 (ai_export.py) is not modified.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import json

from . import __version__
from .activity_store import ActivityStore, read_private, write_bytes
from .ai_export import (
    HRV_STATUSES, METHODS, STATES, SPORTS as SESSION_SPORTS, _date, _date_of_timestamp, _enum, _num,
    _series, _summary, _weekly,
)
from .classification import CATEGORIES
from .context_budget import encode, trim_to_budget
from .context_schema_v2 import (
    DEFAULT_MAX_CHARS, EXPORT_NAME_V2, FRESHNESS_DAYS, HISTORY_MONTHS, MAX_DAYS, MAX_MAX_CHARS,
    MIN_MAX_CHARS, PLAN_HORIZON_DAYS, SCHEMA_VERSION_V2, validate_context_v2,
)
from .database import connection
from .private_files import PrivateFileError, private_dir
from .recovery import FIELDS, SOURCES
from .training_analytics import ZONE_KEYS, today_local
from .training_planning import GOAL_TYPES, list_goals
from .training_summary_schema import SUMMARY_KEY, SUMMARY_METHOD, read_training_summary, refresh_training_summary

MAX_READ_BYTES = 16 * 1024 * 1024
WORKOUT_SPORTS = ("running", "crossfit", "walking", "strength", "rest", "other")


def _metric_from_sum(total, known: int, activities: int):
    return {"known_sum": round(total, 3) if known and total is not None else None,
            "known_activities": known, "missing_activities": activities - known}


def _goal_type(value):
    return value if value in GOAL_TYPES else "other"


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _freshness(meta, db, end: date):
    """Age of each source relative to the window end; stale sources make the export fail."""
    as_of = {
        "activities": _date(meta.get("last_sync_end_date")),
        "wellness": _date_of_timestamp(db.execute("SELECT MAX(fetched_utc) FROM wellness_daily").fetchone()[0]),
        "zones": _date_of_timestamp(db.execute("SELECT MAX(captured_utc) FROM hr_zone_snapshots").fetchone()[0]),
    }
    result, stale = [], []
    for source, limit in FRESHNESS_DAYS.items():
        value = as_of[source]
        if value is None:
            result.append({"source": source, "as_of": None, "age_days": None, "max_age_days": limit,
                           "status": "missing"})
            continue
        age = max(0, (end - date.fromisoformat(value)).days)
        status = "stale" if age > limit else "fresh"
        if status == "stale":
            stale.append(source)
        result.append({"source": source, "as_of": value, "age_days": age, "max_age_days": limit,
                       "status": status})
    if stale:
        raise PrivateFileError("Dane nieaktualne względem końca okna: " + ", ".join(stale)
                               + ". Uruchom synchronizację lub wybierz inny --end-date.")
    return result


def _profile(db):
    row = db.execute("SELECT profile_json FROM athlete_profile WHERE profile_id=1").fetchone()
    if row is None:
        return {"configured": False, "sessions_per_week": None, "available_days_count": 0}
    try:
        value = json.loads(row["profile_json"])
    except ValueError:
        value = {}
    per_week = value.get("sessions_per_week")
    days = value.get("available_days")
    return {"configured": True,
            "sessions_per_week": per_week if type(per_week) is int and per_week >= 0 else None,
            "available_days_count": len(days) if isinstance(days, list) else 0}


def _goal(db, end: date):
    row = db.execute("SELECT goal_type,event_date,target_time_s FROM training_goals "
                     "WHERE status='active' AND is_primary=1").fetchone()
    if row is None:
        return {"status": "unconfigured", "goal_type": None, "event_date": None,
                "days_to_event": None, "target_time_s": None}
    event = _date(row["event_date"])
    return {"status": "configured", "goal_type": _goal_type(row["goal_type"]), "event_date": event,
            "days_to_event": (date.fromisoformat(event) - end).days if event else None,
            "target_time_s": int(row["target_time_s"]) if row["target_time_s"] else None}


def _plans(db, start: date, end: date):
    items = []
    rows = db.execute("SELECT p.plan_id,p.status,g.goal_type FROM training_plans p "
                      "JOIN training_goals g USING(goal_id) WHERE p.status IN ('draft','active') "
                      "ORDER BY p.plan_id").fetchall()
    for number, row in enumerate(rows, 1):
        cycles = [{"cycle_type": c["cycle_type"], "start_date": c["start_date"], "end_date": c["end_date"]}
                  for c in db.execute("SELECT cycle_type,start_date,end_date FROM training_cycles "
                                      "WHERE plan_id=? ORDER BY start_date,sort_order,cycle_id", (row["plan_id"],))]
        items.append({"ref": f"p{number:04d}", "status": row["status"],
                      "goal_type": _goal_type(row["goal_type"]),
                      "cycles": [c for c in cycles if _date(c["start_date"]) and _date(c["end_date"])]})
    horizon = end + timedelta(days=PLAN_HORIZON_DAYS)
    weeks = {}
    first = _monday(start)
    while first <= horizon:
        weeks[first] = {"week_start": first.isoformat(), "planned": 0, "skipped": 0, "matched": 0,
                        "by_sport": {s: 0 for s in WORKOUT_SPORTS}}
        first += timedelta(days=7)
    for row in db.execute("SELECT w.local_date,w.sport,w.status,(m.workout_id IS NOT NULL) AS matched "
                          "FROM planned_workouts w LEFT JOIN planned_workout_matches m USING(workout_id) "
                          "WHERE w.local_date BETWEEN ? AND ?", (start.isoformat(), horizon.isoformat())):
        key = _monday(date.fromisoformat(row["local_date"]))
        if key not in weeks or row["sport"] not in WORKOUT_SPORTS:
            continue
        bucket = weeks[key]
        if row["status"] == "skipped":
            bucket["skipped"] += 1
        else:
            bucket["planned"] += 1
            bucket["by_sport"][row["sport"]] += 1
            bucket["matched"] += 1 if row["matched"] else 0
    return {"items": items, "planned_weeks": [weeks[k] for k in sorted(weeks)]}


def _activities(db, start: date, end: date):
    rows = db.execute("""
        SELECT a.activity_id,a.local_date,a.category,a.training_load,a.aerobic_effect,a.anaerobic_effect,
               z.z1_s,z.z2_s,z.z3_s,z.z4_s,z.z5_s,COALESCE(f.sessions,0) sessions,f.timer_s,f.distance_m,
               fi.status AS decoded_status,
               t.rpe,t.mood,t.fatigue,t.pain
        FROM activities a LEFT JOIN (SELECT activity_id,COUNT(*) sessions,MAX(timer_s) timer_s,
               MAX(distance_m) distance_m FROM fit_sessions GROUP BY activity_id) f USING(activity_id)
        LEFT JOIN activity_hr_zones z USING(activity_id)
        LEFT JOIN fit_imports fi USING(activity_id)
        LEFT JOIN training_feedback t USING(activity_id)
        WHERE a.local_date BETWEEN ? AND ? ORDER BY a.local_date,a.start_utc,a.activity_id
    """, (start.isoformat(), end.isoformat())).fetchall()
    activities, groups = [], []
    for number, raw in enumerate(rows, 1):
        row = dict(raw)
        aid = row.pop("activity_id")
        if _date(row["local_date"]) is None:
            continue
        category = row["category"] if row["category"] in CATEGORIES else "unknown"
        row["category"] = category
        groups.append(row)
        sessions = [_summary(r, category) for r in db.execute(
            "SELECT * FROM fit_sessions WHERE activity_id=? ORDER BY seq", (aid,))]
        laps = [_summary(r, category) for r in db.execute(
            "SELECT * FROM fit_laps WHERE activity_id=? ORDER BY seq", (aid,))]
        feedback = {"rpe": row["rpe"], "mood": row["mood"], "fatigue": row["fatigue"], "pain": row["pain"]}
        recorded = any(v is not None for v in feedback.values())
        activities.append({
            "ref": f"a{number:04d}", "date": row["local_date"], "category": category,
            "fit_status": row["decoded_status"] if row["decoded_status"] in ("decoded", "error")
            else "pending_or_unavailable",
            "training_load": _num(row["training_load"]), "aerobic_effect": _num(row["aerobic_effect"]),
            "anaerobic_effect": _num(row["anaerobic_effect"]),
            "garmin_reported_zone_s": {k: _num(row[k]) for k in ZONE_KEYS},
            "sessions": sessions, "laps": laps,
            "feedback": {"status": "recorded" if recorded else "not_entered", **feedback},
        })
    return activities, groups


def _wellness(db, start: date, days: int):
    by_day = defaultdict(list)
    for r in db.execute("SELECT * FROM wellness_daily WHERE local_date BETWEEN ? AND ? "
                        "ORDER BY local_date,source,series", (start.isoformat(), (start + timedelta(days=days - 1)).isoformat())):
        source = r["source"]
        if source not in SOURCES or _date(r["local_date"]) is None:
            continue
        data = json.loads(r["metrics_json"])
        metrics = {k: _num(data.get(k)) for k in FIELDS[source]}
        if source == "hrv":
            metrics["hrv_status"] = _enum(data.get("hrv_status"), HRV_STATUSES) if data.get("hrv_status") is not None else None
        by_day[r["local_date"]].append({"source": source, "series": _series(r["series"]),
                                        "fetched_date_utc": _date_of_timestamp(r["fetched_utc"]),
                                        "metrics": metrics})
    return [{"date": (start + timedelta(days=i)).isoformat(),
             "sources": by_day[(start + timedelta(days=i)).isoformat()]} for i in range(days)]


def _history(db, start: date):
    before = start.isoformat()[:7]
    months = []
    for row in read_training_summary(db, before=before, limit=HISTORY_MONTHS):
        months.append({"period": row["period"], "activities": row["activities"],
                       "category_counts": json.loads(row["categories_json"]),
                       "duration_s": _metric_from_sum(row["duration_s"], row["duration_known"], row["activities"]),
                       "distance_m": _metric_from_sum(row["distance_m"], row["distance_known"], row["activities"]),
                       "training_load": _metric_from_sum(row["training_load"], row["training_load_known"],
                                                         row["activities"])})
    return {"method": SUMMARY_METHOD, "months": months}


def _coverage(meta, db):
    last_run = db.execute("SELECT MAX(run_utc) FROM wellness_fetches").fetchone()[0]
    chunks = [{"source": r["source"], "status": r["status"], "chunks": r["chunks"]}
              for r in db.execute("SELECT source,status,COUNT(*) chunks FROM wellness_fetches "
                                  "WHERE run_utc=? GROUP BY source,status", (last_run,))
              if r["source"] in SOURCES and r["status"] in STATES]
    return {"last_sync_start": _date(meta.get("last_sync_start_date")),
            "last_sync_end": _date(meta.get("last_sync_end_date")),
            "last_sync_status": meta.get("last_sync_status") if meta.get("last_sync_status") in STATES else "unknown",
            "last_import_status": meta.get("last_import_status") if meta.get("last_import_status") in STATES else "unknown",
            "activities_without_date": db.execute("SELECT COUNT(*) FROM activities WHERE local_date IS NULL").fetchone()[0],
            "last_recovery_run_date_utc": _date_of_timestamp(last_run),
            "last_recovery_run_chunks": chunks}


def _profiles(db):
    return [{"captured_date_utc": _date_of_timestamp(r["captured_utc"]),
             "sport": _enum(r["sport"], SESSION_SPORTS), "method": _enum(r["method"], METHODS),
             **{k: _num(r[k]) for k in ("max_hr", "resting_hr", "threshold_hr",
                                        *(f"z{i}_floor" for i in range(1, 6)))}}
            for r in db.execute("SELECT s.* FROM hr_zone_snapshots s WHERE s.captured_utc="
                                "(SELECT MAX(t.captured_utc) FROM hr_zone_snapshots t WHERE t.sport=s.sport) "
                                "ORDER BY s.sport")]



def _build(db, days: int, end: date, freshness: list) -> dict:
    start = end - timedelta(days=days - 1)
    meta = dict(db.execute("SELECT key,value FROM metadata"))
    activities, groups = _activities(db, start, end)
    return {
        "schema_version": SCHEMA_VERSION_V2,
        "hub_version": __version__,
        "period": {"from": start.isoformat(), "through": end.isoformat(), "days": days},
        "source_freshness": freshness,
        "coverage": _coverage(meta, db),
        "athlete": {"goal": _goal(db, end), "profile": _profile(db)},
        "plans": _plans(db, start, end),
        "latest_zone_profiles": _profiles(db),
        "activities": activities,
        "wellness_daily": _wellness(db, start, days),
        "weekly": _weekly(groups, start, end),
        "training_history": _history(db, start),
        "semantics": {
            "historical_zone_bounds_known": False, "zone_seconds_mapping_live_verified": False,
            "fit_pace_basis": "timer_not_moving", "cadence_unit": "fit_cycles_per_min",
            "aggregation_basis": "single_fit_session_only", "raw_samples_included": False,
            "readiness_or_recovery_time_inferred": False, "free_text_included": False,
            "history_outside_window": "monthly_summary_only", "planned_horizon_days": PLAN_HORIZON_DAYS,
            "pseudonym_scope": "single_file", "stale_sources": "export_fails",
        },
    }


def _ensure_summary(db) -> None:
    """Migrated databases get their summary on first export; later it is kept by import/sync."""
    if db.execute("SELECT 1 FROM metadata WHERE key=?", (SUMMARY_KEY,)).fetchone() is None:
        with db:
            refresh_training_summary(db)


def export_context_v2(store: ActivityStore, days: int = 30, end: date | None = None,
                      max_chars: int = DEFAULT_MAX_CHARS) -> dict:
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ValueError("invalid_days")
    if type(max_chars) is not int or not MIN_MAX_CHARS <= max_chars <= MAX_MAX_CHARS:
        raise ValueError("invalid_max_chars")
    end = end or today_local()
    # Runs the legacy goal bootstrap first; it takes the store lock itself.
    list_goals(store)
    with store.locked():
        with connection(store, create=False) as db:
            _ensure_summary(db)
            freshness = _freshness(dict(db.execute("SELECT key,value FROM metadata")), db, end)
            data = _build(db, days, end, freshness)
        trim_to_budget(data, max_chars)
        text = encode(data)
        result = validate_context_v2(json.loads(text), len(text))
        path = store.root / "exports" / EXPORT_NAME_V2
        write_bytes(path, text.encode("utf-8"))
        return {**result, "path": str(path), "bytes": path.stat().st_size, "chars": len(text),
                "max_chars": max_chars}


def validate_saved_v2(store: ActivityStore) -> dict:
    with store.locked():
        path = store.root / "exports" / EXPORT_NAME_V2
        private_dir(path.parent)
        raw = read_private(path, MAX_READ_BYTES)
        try:
            text = raw.decode("utf-8")
            data = json.loads(text)
        except (ValueError, UnicodeError):
            raise PrivateFileError("Zapisany eksport v2 nie jest poprawnym JSON.") from None
        return validate_context_v2(data, len(text))
