"""Private athlete planning, structured workouts and post-activity feedback."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import math
import uuid

from .activity_store import ActivityStore
from .database import connection
from .private_files import PrivateFileError
from .training_goal import get_goal

GOAL_TYPES = {"half_marathon", "marathon", "10k", "5k", "other"}
GOAL_STATUSES = {"active", "archived"}
PLAN_STATUSES = {"draft", "active", "archived"}
SPORTS = {"running", "crossfit", "walking", "strength", "rest", "other"}
CYCLE_TYPES = ("macro", "phase", "meso", "micro")
CYCLE_PARENT = {"macro": None, "phase": "macro", "meso": "phase", "micro": "meso"}
CYCLE_CHILD = {"macro": "phase", "phase": "meso", "meso": "micro", "micro": None}
MOODS = {"great", "good", "neutral", "tired", "poor"}
TARGET_UNITS = {"hr": "bpm", "pace": "s_per_km", "power": "w", "cadence": "spm"}
DEFAULT_PROFILE = {
    "available_days": [], "sessions_per_week": None, "preferred_times": [],
    "preferences": [], "limitations": [], "supplementary_sports": [],
}


@contextmanager
def _db(store: ActivityStore):
    with store.locked(), connection(store) as db, db:
        yield db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 64 or not all(
        char.isalnum() or char == "-" for char in value
    ):
        raise ValueError("invalid_identifier")
    return value


def _row_dict(row):
    return dict(row) if row is not None else None


def _decode_json(value: str, reason: str):
    try:
        result = json.loads(value)
    except (ValueError, UnicodeError):
        raise PrivateFileError(reason) from None
    if not isinstance(result, (dict, list)):
        raise PrivateFileError(reason)
    return result


def _bootstrap_legacy_goal(store: ActivityStore, db) -> None:
    marker = db.execute("SELECT 1 FROM metadata WHERE key='legacy_goal_imported_v5'").fetchone()
    if marker:
        return
    legacy = get_goal(store)
    goal = legacy.get("goal")
    if goal:
        stamp = goal.get("updated_utc") or _now()
        db.execute(
            "INSERT OR IGNORE INTO training_goals(goal_id,goal_type,event_name,event_date,distance_m,"
            "target_time_s,priority,status,is_primary,created_utc,updated_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("legacy-default", goal["goal_type"], goal["event_name"], goal["event_date"], None,
             goal["target_time_s"], 3, "active", 1, stamp, stamp),
        )
    db.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES ('legacy_goal_imported_v5','complete')")


def get_profile(store: ActivityStore) -> dict:
    with _db(store) as db:
        row = db.execute("SELECT profile_json,updated_utc FROM athlete_profile WHERE profile_id=1").fetchone()
        if not row:
            return {"configured": False, "profile": dict(DEFAULT_PROFILE), "updated_utc": None}
        profile = _decode_json(row["profile_json"], "Lokalny profil treningowy ma niepoprawny format.")
        return {"configured": True, "profile": profile, "updated_utc": row["updated_utc"]}


def save_profile(store: ActivityStore, profile: dict) -> dict:
    if not isinstance(profile, dict):
        raise ValueError("invalid_profile")
    value = {**DEFAULT_PROFILE, **profile}
    weekdays = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
    if (not isinstance(value["available_days"], list)
            or len(value["available_days"]) > 7
            or any(day not in weekdays for day in value["available_days"])
            or len(set(value["available_days"])) != len(value["available_days"])):
        raise ValueError("invalid_available_days")
    sessions = value["sessions_per_week"]
    if sessions is not None and (type(sessions) is not int or not 1 <= sessions <= 14):
        raise ValueError("invalid_sessions_per_week")
    for key in ("preferred_times", "preferences", "limitations", "supplementary_sports"):
        rows = value[key]
        if (not isinstance(rows, list) or len(rows) > 20
                or any(not isinstance(item, str) or not 1 <= len(item.strip()) <= 120 for item in rows)):
            raise ValueError(f"invalid_{key}")
        value[key] = [item.strip() for item in rows]
    stamp = _now()
    with _db(store) as db:
        db.execute("INSERT INTO athlete_profile(profile_id,profile_json,updated_utc) VALUES (1,?,?) "
                   "ON CONFLICT(profile_id) DO UPDATE SET profile_json=excluded.profile_json,"
                   "updated_utc=excluded.updated_utc", (json.dumps(value, ensure_ascii=False), stamp))
    return {"configured": True, "profile": value, "updated_utc": stamp}


def _goal(row) -> dict:
    value = dict(row)
    value["is_primary"] = bool(value["is_primary"])
    return value


def list_goals(store: ActivityStore, *, include_archived: bool = False) -> dict:
    with _db(store) as db:
        _bootstrap_legacy_goal(store, db)
        query = "SELECT * FROM training_goals"
        if not include_archived:
            query += " WHERE status='active'"
        query += " ORDER BY is_primary DESC, priority ASC, event_date ASC, goal_id"
        return {"items": [_goal(row) for row in db.execute(query)], "include_archived": include_archived}


def _validate_goal(goal_type: str, event_name: str, event_date: date, distance_m,
                   target_time_s, priority: int, status: str, is_primary: bool) -> None:
    if goal_type not in GOAL_TYPES:
        raise ValueError("invalid_goal_type")
    if not isinstance(event_name, str) or not 1 <= len(event_name.strip()) <= 80:
        raise ValueError("invalid_event_name")
    if not isinstance(event_date, date):
        raise ValueError("invalid_event_date")
    if distance_m is not None and (type(distance_m) not in (int, float)
                                   or not math.isfinite(distance_m) or not 100 <= distance_m <= 200_000):
        raise ValueError("invalid_goal_distance")
    if target_time_s is not None and (type(target_time_s) is not int or not 60 <= target_time_s <= 172_800):
        raise ValueError("invalid_target_time")
    if type(priority) is not int or not 1 <= priority <= 5:
        raise ValueError("invalid_goal_priority")
    if status not in GOAL_STATUSES or (type(is_primary) is not bool):
        raise ValueError("invalid_goal_status")
    if is_primary and status != "active":
        raise ValueError("archived_goal_cannot_be_primary")


def _set_primary(db, goal_id: str) -> None:
    db.execute("UPDATE training_goals SET is_primary=0 WHERE status='active'")
    db.execute("UPDATE training_goals SET is_primary=1 WHERE goal_id=? AND status='active'", (goal_id,))


def create_goal(store: ActivityStore, *, goal_type: str, event_name: str, event_date: date,
                distance_m: float | None = None, target_time_s: int | None = None,
                priority: int = 3, status: str = "active", is_primary: bool = False) -> dict:
    _validate_goal(goal_type, event_name, event_date, distance_m, target_time_s, priority, status, is_primary)
    goal_id, stamp = uuid.uuid4().hex, _now()
    with _db(store) as db:
        _bootstrap_legacy_goal(store, db)
        existing_primary = db.execute("SELECT 1 FROM training_goals WHERE status='active' AND is_primary=1").fetchone()
        primary = is_primary or (status == "active" and not existing_primary)
        if primary:
            db.execute("UPDATE training_goals SET is_primary=0 WHERE status='active'")
        db.execute(
            "INSERT INTO training_goals(goal_id,goal_type,event_name,event_date,distance_m,target_time_s,"
            "priority,status,is_primary,created_utc,updated_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (goal_id, goal_type, event_name.strip(), event_date.isoformat(), distance_m, target_time_s,
             priority, status, int(primary), stamp, stamp),
        )
        if primary:
            _set_primary(db, goal_id)
        return _goal(db.execute("SELECT * FROM training_goals WHERE goal_id=?", (goal_id,)).fetchone())


def update_goal(store: ActivityStore, goal_id: str, *, goal_type: str, event_name: str, event_date: date,
                distance_m: float | None = None, target_time_s: int | None = None,
                priority: int = 3, status: str = "active", is_primary: bool = False) -> dict:
    goal_id = _identifier(goal_id)
    _validate_goal(goal_type, event_name, event_date, distance_m, target_time_s, priority, status, is_primary)
    with _db(store) as db:
        _bootstrap_legacy_goal(store, db)
        if not db.execute("SELECT 1 FROM training_goals WHERE goal_id=?", (goal_id,)).fetchone():
            raise KeyError("goal_not_found")
        db.execute("UPDATE training_goals SET goal_type=?,event_name=?,event_date=?,distance_m=?,target_time_s=?,"
                   "priority=?,status=?,is_primary=0,updated_utc=? WHERE goal_id=?",
                   (goal_type, event_name.strip(), event_date.isoformat(), distance_m, target_time_s,
                    priority, status, _now(), goal_id))
        if is_primary and status == "active":
            _set_primary(db, goal_id)
        elif status == "active" and not db.execute(
            "SELECT 1 FROM training_goals WHERE status='active' AND is_primary=1"
        ).fetchone():
            _set_primary(db, goal_id)
        return _goal(db.execute("SELECT * FROM training_goals WHERE goal_id=?", (goal_id,)).fetchone())


def archive_goal(store: ActivityStore, goal_id: str) -> dict:
    goal_id = _identifier(goal_id)
    with _db(store) as db:
        _bootstrap_legacy_goal(store, db)
        row = db.execute("SELECT * FROM training_goals WHERE goal_id=?", (goal_id,)).fetchone()
        if not row:
            raise KeyError("goal_not_found")
        was_primary = bool(row["is_primary"])
        db.execute("UPDATE training_goals SET status='archived',is_primary=0,updated_utc=? WHERE goal_id=?",
                   (_now(), goal_id))
        if was_primary:
            next_goal = db.execute("SELECT goal_id FROM training_goals WHERE status='active' "
                                   "ORDER BY priority,event_date,goal_id LIMIT 1").fetchone()
            if next_goal:
                _set_primary(db, next_goal["goal_id"])
        return _goal(db.execute("SELECT * FROM training_goals WHERE goal_id=?", (goal_id,)).fetchone())


def active_goal(store: ActivityStore) -> dict:
    goals = list_goals(store)["items"]
    goal = next((item for item in goals if item["is_primary"]), None)
    if not goal:
        return {"status": "unconfigured", "goal": None}
    return {"status": "configured", "goal": {key: goal[key] for key in (
        "goal_type", "event_name", "event_date", "target_time_s", "updated_utc")}}


def set_active_goal(store: ActivityStore, *, goal_type: str, event_name: str,
                    event_date: date, target_time_s: int) -> dict:
    current = active_goal(store)["goal"]
    if current:
        goals = list_goals(store)["items"]
        row = next(item for item in goals if item["is_primary"])
        updated = update_goal(store, row["goal_id"], goal_type=goal_type, event_name=event_name,
                              event_date=event_date, distance_m=row["distance_m"],
                              target_time_s=target_time_s, priority=row["priority"], status="active", is_primary=True)
    else:
        updated = create_goal(store, goal_type=goal_type, event_name=event_name,
                              event_date=event_date, target_time_s=target_time_s, is_primary=True)
    return {"status": "configured", "goal": {key: updated[key] for key in (
        "goal_type", "event_name", "event_date", "target_time_s", "updated_utc")}}


def clear_active_goal(store: ActivityStore) -> dict:
    current = active_goal(store)["goal"]
    if current:
        row = next(item for item in list_goals(store)["items"] if item["is_primary"])
        archive_goal(store, row["goal_id"])
    return {"status": "unconfigured", "goal": None}


def list_plans(store: ActivityStore, *, goal_id: str | None = None) -> list[dict]:
    with _db(store) as db:
        _bootstrap_legacy_goal(store, db)
        if goal_id is None:
            rows = db.execute("SELECT * FROM training_plans ORDER BY updated_utc DESC,plan_id")
        else:
            rows = db.execute("SELECT * FROM training_plans WHERE goal_id=? ORDER BY updated_utc DESC,plan_id",
                              (_identifier(goal_id),))
        return [dict(row) for row in rows]


def create_plan(store: ActivityStore, *, goal_id: str, title: str, status: str = "draft") -> dict:
    goal_id = _identifier(goal_id)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100 or status not in PLAN_STATUSES:
        raise ValueError("invalid_plan")
    plan_id, stamp = uuid.uuid4().hex, _now()
    with _db(store) as db:
        _bootstrap_legacy_goal(store, db)
        if not db.execute("SELECT 1 FROM training_goals WHERE goal_id=?", (goal_id,)).fetchone():
            raise KeyError("goal_not_found")
        db.execute("INSERT INTO training_plans VALUES (?,?,?,?,?,?)",
                   (plan_id, goal_id, title.strip(), status, stamp, stamp))
        return dict(db.execute("SELECT * FROM training_plans WHERE plan_id=?", (plan_id,)).fetchone())


def list_cycles(store: ActivityStore, *, plan_id: str) -> list[dict]:
    plan_id = _identifier(plan_id)
    with _db(store) as db:
        return [dict(row) for row in db.execute(
            "SELECT * FROM training_cycles WHERE plan_id=? ORDER BY start_date,sort_order,cycle_id", (plan_id,)
        )]


def _validate_cycle(db, plan_id: str, cycle_type: str, title: str,
                    start_date: date, end_date: date, parent_id: str | None,
                    current_id: str | None = None) -> None:
    if cycle_type not in CYCLE_TYPES or not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
        raise ValueError("invalid_cycle")
    if not isinstance(start_date, date) or not isinstance(end_date, date) or start_date > end_date:
        raise ValueError("invalid_cycle_dates")
    expected_parent = CYCLE_PARENT[cycle_type]
    if expected_parent is None and parent_id is not None:
        raise ValueError("macrocycle_cannot_have_parent")
    if expected_parent is not None and parent_id is None:
        raise ValueError("cycle_parent_required")
    if parent_id is not None:
        if current_id is not None and parent_id == current_id:
            raise ValueError("cycle_cannot_parent_itself")
        row = db.execute("SELECT plan_id,cycle_type,start_date,end_date FROM training_cycles WHERE cycle_id=?",
                         (_identifier(parent_id),)).fetchone()
        if not row:
            raise KeyError("parent_cycle_not_found")
        if row["plan_id"] != plan_id or row["cycle_type"] != expected_parent:
            raise ValueError("invalid_cycle_parent")
        if start_date.isoformat() < row["start_date"] or end_date.isoformat() > row["end_date"]:
            raise ValueError("cycle_outside_parent")
    if current_id:
        children = db.execute("SELECT cycle_type,start_date,end_date FROM training_cycles WHERE parent_id=?",
                              (current_id,)).fetchall()
        if any(row["cycle_type"] != CYCLE_CHILD[cycle_type] for row in children):
            raise ValueError("cycle_type_would_invalidate_child")
        child_start = min((row["start_date"] for row in children), default=None)
        child_end = max((row["end_date"] for row in children), default=None)
        if child_start and (start_date.isoformat() > child_start or end_date.isoformat() < child_end):
            raise ValueError("cycle_would_exclude_child")


def create_cycle(store: ActivityStore, *, plan_id: str, cycle_type: str, title: str,
                 start_date: date, end_date: date, parent_id: str | None = None,
                 sort_order: int = 0) -> dict:
    plan_id = _identifier(plan_id)
    if type(sort_order) is not int or not -1000 <= sort_order <= 1000:
        raise ValueError("invalid_cycle_order")
    cycle_id, stamp = uuid.uuid4().hex, _now()
    with _db(store) as db:
        if not db.execute("SELECT 1 FROM training_plans WHERE plan_id=?", (plan_id,)).fetchone():
            raise KeyError("plan_not_found")
        _validate_cycle(db, plan_id, cycle_type, title, start_date, end_date, parent_id)
        db.execute("INSERT INTO training_cycles VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (cycle_id, plan_id, parent_id, cycle_type, title.strip(), start_date.isoformat(),
                    end_date.isoformat(), sort_order, stamp, stamp))
        return dict(db.execute("SELECT * FROM training_cycles WHERE cycle_id=?", (cycle_id,)).fetchone())


def update_cycle(store: ActivityStore, cycle_id: str, *, cycle_type: str, title: str,
                 start_date: date, end_date: date, parent_id: str | None = None,
                 sort_order: int = 0) -> dict:
    cycle_id = _identifier(cycle_id)
    if type(sort_order) is not int or not -1000 <= sort_order <= 1000:
        raise ValueError("invalid_cycle_order")
    with _db(store) as db:
        current = db.execute("SELECT * FROM training_cycles WHERE cycle_id=?", (cycle_id,)).fetchone()
        if not current:
            raise KeyError("cycle_not_found")
        _validate_cycle(db, current["plan_id"], cycle_type, title, start_date, end_date, parent_id, cycle_id)
        db.execute("UPDATE training_cycles SET parent_id=?,cycle_type=?,title=?,start_date=?,end_date=?,"
                   "sort_order=?,updated_utc=? WHERE cycle_id=?",
                   (parent_id, cycle_type, title.strip(), start_date.isoformat(), end_date.isoformat(),
                    sort_order, _now(), cycle_id))
        return dict(db.execute("SELECT * FROM training_cycles WHERE cycle_id=?", (cycle_id,)).fetchone())


def validate_steps(sport: str, steps) -> list[dict]:
    if sport not in SPORTS or not isinstance(steps, list) or len(steps) > 100:
        raise ValueError("invalid_workout_steps")
    if sport == "rest":
        if steps:
            raise ValueError("rest_workout_has_no_steps")
        return []
    if not steps:
        raise ValueError("workout_steps_required")

    def validate(items, depth=0):
        if depth > 3 or not isinstance(items, list) or not items or len(items) > 50:
            raise ValueError("invalid_step_group")
        result = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("invalid_step")
            kind = item.get("type")
            if kind == "repeat":
                count, nested = item.get("repeat_count"), item.get("steps")
                if type(count) is not int or not 2 <= count <= 50:
                    raise ValueError("invalid_repeat_count")
                result.append({"type": "repeat", "repeat_count": count,
                               "steps": validate(nested, depth + 1), "name": str(item.get("name", "Powtórzenia"))[:80]})
                continue
            if kind not in {"warmup", "work", "recovery", "cooldown"}:
                raise ValueError("invalid_step_type")
            duration_s, distance_m = item.get("duration_s"), item.get("distance_m")
            if (duration_s is None) == (distance_m is None):
                raise ValueError("step_needs_one_duration_or_distance")
            normalized = {"type": kind}
            if duration_s is not None:
                if type(duration_s) not in (int, float) or not math.isfinite(duration_s) or not 1 <= duration_s <= 86_400:
                    raise ValueError("invalid_step_duration")
                normalized["duration_s"] = float(duration_s)
            if distance_m is not None:
                if type(distance_m) not in (int, float) or not math.isfinite(distance_m) or not 1 <= distance_m <= 200_000:
                    raise ValueError("invalid_step_distance")
                normalized["distance_m"] = float(distance_m)
            name = item.get("name")
            if name is not None:
                if not isinstance(name, str) or len(name) > 80:
                    raise ValueError("invalid_step_name")
                normalized["name"] = name.strip()
            target = item.get("target")
            if target is not None:
                if not isinstance(target, dict) or target.get("type") not in TARGET_UNITS:
                    raise ValueError("invalid_target_type")
                target_type, unit = target["type"], target.get("unit")
                low, high = target.get("min"), target.get("max")
                if unit != TARGET_UNITS[target_type]:
                    raise ValueError("invalid_target_unit")
                if (type(low) not in (int, float) or not math.isfinite(low) or low < 0
                        or high is not None and (type(high) not in (int, float) or not math.isfinite(high) or high < low)):
                    raise ValueError("invalid_target_range")
                normalized["target"] = {"type": target_type, "unit": unit,
                                         "min": float(low), "max": float(high) if high is not None else None}
            result.append(normalized)
        return result

    return validate(steps)


def _workout(row) -> dict:
    value = dict(row)
    value["steps"] = _decode_json(value.pop("steps_json"), "Struktura treningu ma niepoprawny format.")
    return value


def list_workouts(store: ActivityStore, *, start_date: date, end_date: date,
                  plan_id: str | None = None) -> list[dict]:
    if start_date > end_date:
        raise ValueError("invalid_date_range")
    sql = "SELECT * FROM planned_workouts WHERE local_date BETWEEN ? AND ?"
    args = [start_date.isoformat(), end_date.isoformat()]
    if plan_id:
        sql += " AND plan_id=?"
        args.append(_identifier(plan_id))
    sql += " ORDER BY local_date,created_utc,workout_id"
    with _db(store) as db:
        return [_workout(row) for row in db.execute(sql, args)]


def save_workout(store: ActivityStore, *, plan_id: str, local_date: date, sport: str,
                 name: str, notes: str = "", steps=None, cycle_id: str | None = None,
                 status: str = "planned", workout_id: str | None = None,
                 require_existing: bool = False) -> dict:
    plan_id = _identifier(plan_id)
    if not isinstance(local_date, date) or sport not in SPORTS:
        raise ValueError("invalid_workout")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError("invalid_workout_name")
    if not isinstance(notes, str) or len(notes) > 2000 or status not in {"planned", "skipped"}:
        raise ValueError("invalid_workout_details")
    clean_steps = validate_steps(sport, steps if steps is not None else [])
    workout_id = _identifier(workout_id) if workout_id else uuid.uuid4().hex
    stamp = _now()
    with _db(store) as db:
        if not db.execute("SELECT 1 FROM training_plans WHERE plan_id=?", (plan_id,)).fetchone():
            raise KeyError("plan_not_found")
        if cycle_id:
            cycle_id = _identifier(cycle_id)
            cycle = db.execute("SELECT plan_id,start_date,end_date FROM training_cycles WHERE cycle_id=?",
                               (cycle_id,)).fetchone()
            if not cycle:
                raise KeyError("cycle_not_found")
            if cycle["plan_id"] != plan_id or not cycle["start_date"] <= local_date.isoformat() <= cycle["end_date"]:
                raise ValueError("workout_outside_cycle")
        existing = db.execute("SELECT created_utc FROM planned_workouts WHERE workout_id=?", (workout_id,)).fetchone()
        if require_existing and not existing:
            raise KeyError("workout_not_found")
        if existing:
            db.execute("UPDATE planned_workouts SET plan_id=?,cycle_id=?,local_date=?,sport=?,name=?,notes=?,"
                       "steps_json=?,status=?,updated_utc=? WHERE workout_id=?",
                       (plan_id, cycle_id, local_date.isoformat(), sport, name.strip(), notes.strip(),
                        json.dumps(clean_steps, ensure_ascii=False, allow_nan=False), status, stamp, workout_id))
        else:
            db.execute("INSERT INTO planned_workouts VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (workout_id, plan_id, cycle_id, local_date.isoformat(), sport, name.strip(), notes.strip(),
                        json.dumps(clean_steps, ensure_ascii=False, allow_nan=False), status, stamp, stamp))
        return _workout(db.execute("SELECT * FROM planned_workouts WHERE workout_id=?", (workout_id,)).fetchone())


def delete_workout(store: ActivityStore, workout_id: str) -> None:
    workout_id = _identifier(workout_id)
    with _db(store) as db:
        db.execute("DELETE FROM planned_workouts WHERE workout_id=?", (workout_id,))


def get_feedback(store: ActivityStore, activity_id: str) -> dict:
    activity_id = _identifier(activity_id)
    with _db(store) as db:
        if not db.execute("SELECT 1 FROM activities WHERE activity_id=?", (activity_id,)).fetchone():
            raise KeyError("activity_not_found")
        row = db.execute("SELECT activity_id,local_date,rpe,mood,fatigue,pain,notes,updated_utc "
                         "FROM training_feedback WHERE activity_id=?", (activity_id,)).fetchone()
        return {"activity_id": activity_id, "feedback": dict(row) if row else None}


def save_feedback(store: ActivityStore, activity_id: str, *, rpe: int | None, mood: str | None,
                  fatigue: int | None, pain: int | None, notes: str = "") -> dict:
    activity_id = _identifier(activity_id)
    for name, value, low, high in (("rpe", rpe, 1, 10), ("fatigue", fatigue, 0, 10), ("pain", pain, 0, 10)):
        if value is not None and (type(value) is not int or not low <= value <= high):
            raise ValueError(f"invalid_{name}")
    if mood is not None and mood not in MOODS:
        raise ValueError("invalid_mood")
    if not isinstance(notes, str) or len(notes) > 2000:
        raise ValueError("invalid_notes")
    stamp = _now()
    with _db(store) as db:
        activity = db.execute("SELECT local_date FROM activities WHERE activity_id=?", (activity_id,)).fetchone()
        if not activity:
            raise KeyError("activity_not_found")
        db.execute("INSERT INTO training_feedback VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(activity_id) DO UPDATE SET "
                   "local_date=excluded.local_date,rpe=excluded.rpe,mood=excluded.mood,fatigue=excluded.fatigue,"
                   "pain=excluded.pain,notes=excluded.notes,updated_utc=excluded.updated_utc",
                   (activity_id, activity["local_date"], rpe, mood, fatigue, pain, notes.strip(), stamp))
        return dict(db.execute("SELECT activity_id,local_date,rpe,mood,fatigue,pain,notes,updated_utc "
                               "FROM training_feedback WHERE activity_id=?", (activity_id,)).fetchone())


def delete_feedback(store: ActivityStore, activity_id: str) -> None:
    with _db(store) as db:
        db.execute("DELETE FROM training_feedback WHERE activity_id=?", (_identifier(activity_id),))


def _compatible(sport: str, category: str, activity_name: str | None) -> bool:
    name = (activity_name or "").casefold()
    if sport == "running":
        return category.startswith("running")
    if sport == "crossfit":
        return category == "crossfit" or "crossfit" in name
    if sport == "walking":
        return category in {"walking", "hiking"}
    if sport == "strength":
        return category in {"strength", "strength_training", "indoor_cardio"}
    return sport == "other" and category not in {"rest"}


def _match_report(db, start_date: date, end_date: date) -> dict:
    padded_start = (start_date - timedelta(days=1)).isoformat()
    padded_end = (end_date + timedelta(days=1)).isoformat()
    workouts = [dict(row) for row in db.execute(
        "SELECT w.*,m.activity_id AS manual_activity_id FROM planned_workouts w "
        "LEFT JOIN planned_workout_matches m USING(workout_id) "
        "WHERE w.local_date BETWEEN ? AND ? AND w.status='planned' ORDER BY w.local_date,w.workout_id",
        (padded_start, padded_end))]
    activities = [dict(row) for row in db.execute(
        "SELECT activity_id,local_date,activity_name,category,fit_status FROM activities "
        "WHERE local_date BETWEEN ? AND ? ORDER BY local_date,activity_id", (padded_start, padded_end))]
    by_id = {item["activity_id"]: item for item in activities}
    used = {row["activity_id"] for row in db.execute("SELECT activity_id FROM planned_workout_matches")}
    result = []
    auto_used = set()
    for workout in workouts:
        if not start_date.isoformat() <= workout["local_date"] <= end_date.isoformat():
            continue
        if workout["sport"] == "rest":
            result.append({"workout_id": workout["workout_id"], "status": "not_applicable",
                           "activity": None, "candidates": []})
            continue
        if workout["manual_activity_id"]:
            activity = by_id.get(workout["manual_activity_id"])
            result.append({"workout_id": workout["workout_id"], "status": "matched_manual",
                           "activity": activity, "candidates": [activity] if activity else []})
            continue
        candidates = [a for a in activities if a["activity_id"] not in used | auto_used
                      and a["local_date"] and abs((date.fromisoformat(a["local_date"])
                                                    - date.fromisoformat(workout["local_date"])).days) <= 1
                      and _compatible(workout["sport"], a["category"], a["activity_name"])]
        candidates.sort(key=lambda a: (abs((date.fromisoformat(a["local_date"])
                                             - date.fromisoformat(workout["local_date"])).days), a["activity_id"]))
        if not candidates:
            status, selected = "unknown", None
        elif len(candidates) == 1 or (
            abs((date.fromisoformat(candidates[0]["local_date"]) - date.fromisoformat(workout["local_date"])).days)
            < abs((date.fromisoformat(candidates[1]["local_date"]) - date.fromisoformat(workout["local_date"])).days)
        ):
            status, selected = "matched_auto", candidates[0]
            auto_used.add(selected["activity_id"])
        else:
            status, selected = "ambiguous", None
        result.append({"workout_id": workout["workout_id"], "status": status,
                       "activity": selected, "candidates": candidates if status == "ambiguous" else ([selected] if selected else [])})
    return {"items": result, "summary": {
        "planned": len(result),
        "matched": sum(item["status"].startswith("matched_") for item in result),
        "ambiguous": sum(item["status"] == "ambiguous" for item in result),
        "unknown": sum(item["status"] == "unknown" for item in result),
    }}


def calendar_data(store: ActivityStore, start_date: date, end_date: date) -> dict:
    if start_date > end_date:
        raise ValueError("invalid_date_range")
    if (end_date - start_date).days > 366:
        raise ValueError("range_too_wide")
    with _db(store) as db:
        planned = [_workout(row) for row in db.execute(
            "SELECT * FROM planned_workouts WHERE local_date BETWEEN ? AND ? ORDER BY local_date,workout_id",
            (start_date.isoformat(), end_date.isoformat()))]
        actual = [dict(row) for row in db.execute(
            "SELECT activity_id,local_date,activity_name,category,training_load,fit_status "
            "FROM activities WHERE local_date BETWEEN ? AND ? ORDER BY local_date,activity_id",
            (start_date.isoformat(), end_date.isoformat()))]
        matches = _match_report(db, start_date, end_date)
    by_workout = {item["workout_id"]: item for item in matches["items"]}
    events = []
    for item in planned:
        match = by_workout.get(item["workout_id"])
        events.append({"id": f"planned:{item['workout_id']}", "kind": "planned",
                       "workout_id": item["workout_id"], "title": item["name"],
                       "start": item["local_date"], "sport": item["sport"],
                       "status": match["status"] if match else item["status"],
                       "activity_id": match["activity"]["activity_id"] if match and match["activity"] else None})
    for item in actual:
        events.append({"id": f"actual:{item['activity_id']}", "kind": "actual",
                       "activity_id": item["activity_id"], "title": item["activity_name"] or item["category"],
                       "start": item["local_date"], "sport": item["category"], "status": "completed"})
    return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
            "events": events, "matches": matches}


def manual_match(store: ActivityStore, workout_id: str, activity_id: str) -> dict:
    workout_id, activity_id = _identifier(workout_id), _identifier(activity_id)
    with _db(store) as db:
        if not db.execute("SELECT 1 FROM planned_workouts WHERE workout_id=?", (workout_id,)).fetchone():
            raise KeyError("workout_not_found")
        if not db.execute("SELECT 1 FROM activities WHERE activity_id=?", (activity_id,)).fetchone():
            raise KeyError("activity_not_found")
        used = db.execute("SELECT workout_id FROM planned_workout_matches WHERE activity_id=?", (activity_id,)).fetchone()
        if used and used["workout_id"] != workout_id:
            raise ValueError("activity_already_matched")
        db.execute("INSERT INTO planned_workout_matches VALUES (?,?, 'manual', ?) "
                   "ON CONFLICT(workout_id) DO UPDATE SET activity_id=excluded.activity_id,"
                   "match_type='manual',created_utc=excluded.created_utc", (workout_id, activity_id, _now()))
        return {"workout_id": workout_id, "activity_id": activity_id, "status": "matched_manual"}


def clear_manual_match(store: ActivityStore, workout_id: str) -> None:
    with _db(store) as db:
        db.execute("DELETE FROM planned_workout_matches WHERE workout_id=?", (_identifier(workout_id),))
