"""WEB-022: rolling 7/28-day training load, weekly series and acute:chronic ratio.

Descriptive only. The ratio compares the last 7 days with the average of the last 28 days;
it is not a readiness, injury or training recommendation. Missing values are never summed
as zero. A ratio is returned only when the whole 28-day window is covered by the last
complete activity sync and no activity in it lacks a Garmin training load.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .database import connection
from .training_analytics import RUN_CATEGORIES, _metric, today_local

ACUTE_DAYS = 7
CHRONIC_DAYS = 28
GROUPS = ("all", "running", "crossfit", "walking", "other")
RATIO_READING = ("Stosunek średniego dziennego obciążenia z 7 dni do średniego dziennego obciążenia "
                 "z 28 dni. Wyższy = ostatni tydzień mocniejszy niż przeciętnie w ostatnich 4 tygodniach. "
                 "Opis, nie ocena.")


def _group(category: str) -> str:
    if category in RUN_CATEGORIES:
        return "running"
    if category == "crossfit":
        return "crossfit"
    if category == "walking":
        return "walking"
    return "other"


def _window(acts: list[dict]) -> dict:
    """Sums over known values only. FIT time and distance only from single-session activities."""
    load = [a["load"] for a in acts]
    timer = [a["timer_s"] if a["single"] else None for a in acts]
    dist = [a["distance_m"] if a["single"] else None for a in acts]
    return {
        "activities": len(acts),
        "activity_days": len({a["day"] for a in acts}),
        "training_load": _metric(load),
        "timer_s": _metric(timer),
        "distance_m": _metric(dist),
    }


def _covered(metadata: dict, first: date, last: date) -> bool:
    return (metadata.get("last_sync_status") == "complete"
            and metadata.get("last_import_status") == "complete"
            and metadata.get("last_sync_start_date", "9999") <= first.isoformat()
            and metadata.get("last_sync_end_date", "") >= last.isoformat())


def _ratio(acute: dict, chronic: dict, covered: bool) -> tuple[float | None, str]:
    if not covered:
        return None, "incomplete_window"
    load_a, load_c = acute["training_load"], chronic["training_load"]
    if load_a["missing_activities"] or load_c["missing_activities"]:
        return None, "missing_training_load"
    # Covered window and no missing load: no known activities means zero recorded load.
    sum_a = load_a["known_sum"] or 0.0
    sum_c = load_c["known_sum"] or 0.0
    if sum_c == 0:
        return None, "no_load_in_chronic_window"
    return round((sum_a / ACUTE_DAYS) / (sum_c / CHRONIC_DAYS), 3), "ok"


def _rolling(by_day: dict, day: date, group: str, metadata: dict) -> dict:
    acute_first = day - timedelta(days=ACUTE_DAYS - 1)
    chronic_first = day - timedelta(days=CHRONIC_DAYS - 1)

    def collect(first: date) -> list[dict]:
        out = []
        for offset in range((day - first).days + 1):
            for act in by_day.get(first + timedelta(days=offset), ()):
                if group == "all" or act["group"] == group:
                    out.append(act)
        return out

    acute = _window(collect(acute_first))
    chronic = _window(collect(chronic_first))
    ratio, status = _ratio(acute, chronic, _covered(metadata, chronic_first, day))
    return {"acute_7d": acute, "chronic_28d": chronic, "ratio": ratio, "ratio_status": status}


def load_report(store, *, weeks: int = 12, end: date | None = None) -> dict:
    if not 1 <= weeks <= 52:
        raise ValueError("invalid_weeks")
    end = end or today_local()
    monday = end - timedelta(days=end.weekday())
    series_start = monday - timedelta(weeks=weeks - 1)
    fetch_start = min(series_start, end - timedelta(days=CHRONIC_DAYS - 1))
    with store.locked(), connection(store, create=False) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        rows = db.execute("""
            SELECT a.local_date,a.category,a.training_load,COALESCE(f.sessions,0) sessions,
                   f.timer_s,f.distance_m
            FROM activities a LEFT JOIN (
                SELECT activity_id,COUNT(*) sessions,MAX(timer_s) timer_s,MAX(distance_m) distance_m
                FROM fit_sessions GROUP BY activity_id
            ) f USING(activity_id)
            WHERE a.local_date BETWEEN ? AND ?
        """, (fetch_start.isoformat(), end.isoformat())).fetchall()
        unknown_dates = db.execute("SELECT COUNT(*) FROM activities WHERE local_date IS NULL").fetchone()[0]

    by_day: dict[date, list[dict]] = defaultdict(list)
    for row in rows:
        day = date.fromisoformat(row["local_date"])
        group = _group(row["category"])
        act = {"day": day, "group": group, "load": row["training_load"],
               "single": row["sessions"] == 1, "timer_s": row["timer_s"], "distance_m": row["distance_m"]}
        by_day[day].append(act)

    daily = []
    for offset in range((end - series_start).days + 1):
        day = series_start + timedelta(days=offset)
        daily.append({"date": day.isoformat(),
                      "groups": {g: _rolling(by_day, day, g, metadata) for g in GROUPS}})

    weekly = []
    for week in range(weeks):
        first = series_start + timedelta(weeks=week)
        last = first + timedelta(days=6)
        acts_by_group = {g: [] for g in GROUPS}
        for offset in range(7):
            for act in by_day.get(first + timedelta(days=offset), ()):
                acts_by_group["all"].append(act)
                acts_by_group[act["group"]].append(act)
        weekly.append({"week_start": first.isoformat(), "week_end": last.isoformat(),
                       "window_complete": _covered(metadata, first, last),
                       "groups": {g: _window(acts_by_group[g]) for g in GROUPS}})

    latest = daily[-1]
    return {
        "end_date": end.isoformat(),
        "start_date": series_start.isoformat(),
        "weeks": weeks,
        "latest": {"date": latest["date"], "groups": {
            g: {**latest["groups"][g], "ratio_reading": RATIO_READING} for g in GROUPS}},
        "daily_rolling": daily,
        "weekly": weekly,
        "unknown_local_date_activities": unknown_dates,
        "definitions": {
            "training_load": "Garmin REST activityTrainingLoad, jednostki do porównania live.",
            "timer_s_distance_m": "Tylko aktywności z dokładnie jedną sesją FIT; pozostałe są brakiem.",
            "missing": "Brak wartości nie jest zerem; wpływa na known_sum i missing_activities.",
            "ratio": "acute_7d/7 podzielone przez chronic_28d/28; tylko przy pełnym oknie i bez braków obciążenia.",
            "window_complete": "Okno jest w ostatniej kompletnej synchronizacji aktywności.",
        },
    }
