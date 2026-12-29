"""Bounded, local-only query projections used by the web dashboard."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
import sqlite3

from .activity_store import ActivityStore
from .database import connection


SORTS = {"date_desc", "date_asc", "distance_desc", "duration_desc", "name_asc"}
MAX_CHART_POINTS = 1200


def _activity_rows(db: sqlite3.Connection, start: date, end: date, category: str | None = None):
    sql = """
        SELECT a.activity_id,a.local_date,a.start_utc,a.activity_name,a.garmin_type,
               a.category,a.classification_source,a.detail_status,a.fit_status,a.fit_count,
               a.training_load,s.sessions,s.timer_s,s.distance_m,s.average_hr_bpm,s.max_hr_bpm,
               s.average_speed_mps,s.average_cadence_rpm
        FROM activities a LEFT JOIN (
            SELECT activity_id,COUNT(*) AS sessions,
                   CASE WHEN COUNT(*)=1 THEN MAX(timer_s) END AS timer_s,
                   CASE WHEN COUNT(*)=1 THEN MAX(distance_m) END AS distance_m,
                   CASE WHEN COUNT(*)=1 THEN MAX(average_hr_bpm) END AS average_hr_bpm,
                   CASE WHEN COUNT(*)=1 THEN MAX(max_hr_bpm) END AS max_hr_bpm,
                   CASE WHEN COUNT(*)=1 THEN MAX(average_speed_mps) END AS average_speed_mps,
                   CASE WHEN COUNT(*)=1 THEN MAX(average_cadence_rpm) END AS average_cadence_rpm
            FROM fit_sessions GROUP BY activity_id
        ) s USING(activity_id)
        WHERE a.local_date BETWEEN ? AND ?
    """
    params: list[object] = [start.isoformat(), end.isoformat()]
    if category:
        sql += " AND a.category=?"
        params.append(category)
    return db.execute(sql, params).fetchall()


def _aggregate(values: list[float | None]) -> dict:
    known = [value for value in values if value is not None and math.isfinite(value)]
    return {
        "known_sum": round(sum(known), 3) if known else None,
        "known_activities": len(known),
        "missing_activities": len(values) - len(known),
    }


def _public_activity(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["fit_sessions"] = item.pop("sessions") or 0
    item["single_fit_session"] = item["fit_sessions"] == 1
    for key in ("timer_s", "distance_m", "training_load", "average_hr_bpm", "max_hr_bpm",
                "average_speed_mps", "average_cadence_rpm"):
        if item.get(key) is not None and not math.isfinite(item[key]):
            item[key] = None
    return item


def dashboard_data(store: ActivityStore, start: date, end: date) -> dict:
    if start > end:
        raise ValueError("invalid_date_range")
    if (end - start).days > 365:
        raise ValueError("date_range_too_large")
    with store.locked(), connection(store, create=False) as db:
        rows = _activity_rows(db, start, end)
        categories: dict[str, int] = {}
        daily: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            categories[row["category"]] = categories.get(row["category"], 0) + 1
            daily.setdefault(row["local_date"], []).append(row)

        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        history = []
        for offset in range((end - start).days + 1):
            day = (start + timedelta(days=offset)).isoformat()
            day_rows = daily.get(day, [])
            history.append({
                "date": day,
                "activities": len(day_rows),
                "distance_m": _aggregate([row["distance_m"] for row in day_rows]),
                "timer_s": _aggregate([row["timer_s"] for row in day_rows]),
                "training_load": _aggregate([row["training_load"] for row in day_rows]),
            })

        return {
            "range": {"start_date": start.isoformat(), "end_date": end.isoformat()},
            "summary": {
                "activities": len(rows),
                "with_fit": sum(row["fit_count"] > 0 for row in rows),
                "distance_m": _aggregate([row["distance_m"] for row in rows]),
                "timer_s": _aggregate([row["timer_s"] for row in rows]),
                "training_load": _aggregate([row["training_load"] for row in rows]),
            },
            "categories": [{"category": key, "activities": value}
                           for key, value in sorted(categories.items(), key=lambda pair: (-pair[1], pair[0]))],
            "history": history,
            "freshness": {
                "last_sync_start_date": metadata.get("last_sync_start_date"),
                "last_sync_end_date": metadata.get("last_sync_end_date"),
                "last_sync_status": metadata.get("last_sync_status"),
                "last_sync_generated_utc": metadata.get("last_sync_generated_utc"),
                "last_import_utc": metadata.get("last_import_utc"),
                "last_import_status": metadata.get("last_import_status"),
            },
            "recent": [_public_activity(row) for row in sorted(
                rows, key=lambda row: (row["local_date"] or "", row["activity_id"]), reverse=True
            )[:5]],
        }


def activity_page(store: ActivityStore, *, start: date | None, end: date | None,
                  category: str | None, search: str | None, fit: str,
                  sort: str, page: int, page_size: int) -> dict:
    if sort not in SORTS or fit not in {"any", "available", "missing"}:
        raise ValueError("invalid_activity_filter")
    if start and end and start > end:
        raise ValueError("invalid_date_range")
    clauses: list[str] = []
    params: list[object] = []
    if start:
        clauses.append("a.local_date>=?")
        params.append(start.isoformat())
    if end:
        clauses.append("a.local_date<=?")
        params.append(end.isoformat())
    if category:
        clauses.append("a.category=?")
        params.append(category)
    if search:
        clauses.append("lower(COALESCE(a.activity_name,'')) LIKE ? ESCAPE '\\'")
        escaped = search.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.append(f"%{escaped}%")
    if fit == "available":
        clauses.append("a.fit_count>0")
    elif fit == "missing":
        clauses.append("a.fit_count=0")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    order = {
        "date_desc": "a.local_date DESC,a.activity_id DESC",
        "date_asc": "a.local_date ASC,a.activity_id ASC",
        "distance_desc": "s.distance_m DESC,a.local_date DESC,a.activity_id DESC",
        "duration_desc": "s.timer_s DESC,a.local_date DESC,a.activity_id DESC",
        "name_asc": "lower(COALESCE(a.activity_name,'')) ASC,a.activity_id ASC",
    }[sort]
    with store.locked(), connection(store, create=False) as db:
        total = db.execute("SELECT COUNT(*) FROM activities a" + where, params).fetchone()[0]
        rows = db.execute("""
            SELECT a.activity_id,a.local_date,a.start_utc,a.activity_name,a.garmin_type,
                   a.category,a.classification_source,a.detail_status,a.fit_status,a.fit_count,
                   a.training_load,s.sessions,s.timer_s,s.distance_m,s.average_hr_bpm,s.max_hr_bpm,
                   s.average_speed_mps,s.average_cadence_rpm
            FROM activities a LEFT JOIN (
                SELECT activity_id,COUNT(*) AS sessions,
                       CASE WHEN COUNT(*)=1 THEN MAX(timer_s) END AS timer_s,
                       CASE WHEN COUNT(*)=1 THEN MAX(distance_m) END AS distance_m,
                       CASE WHEN COUNT(*)=1 THEN MAX(average_hr_bpm) END AS average_hr_bpm,
                       CASE WHEN COUNT(*)=1 THEN MAX(max_hr_bpm) END AS max_hr_bpm,
                       CASE WHEN COUNT(*)=1 THEN MAX(average_speed_mps) END AS average_speed_mps,
                       CASE WHEN COUNT(*)=1 THEN MAX(average_cadence_rpm) END AS average_cadence_rpm
                FROM fit_sessions GROUP BY activity_id
            ) s USING(activity_id)
        """ + where + f" ORDER BY {order} LIMIT ? OFFSET ?",
            (*params, page_size, (page - 1) * page_size)).fetchall()
        categories = [row[0] for row in db.execute(
            "SELECT DISTINCT category FROM activities ORDER BY category")]
        return {"items": [_public_activity(row) for row in rows], "total": total,
                "page": page, "page_size": page_size, "categories": categories}


def activity_detail(store: ActivityStore, activity_id: str, *, max_points: int = MAX_CHART_POINTS) -> dict:
    if not activity_id or len(activity_id) > 40 or not activity_id.isascii() or not activity_id.isalnum():
        raise ValueError("invalid_activity_id")
    if not 100 <= max_points <= MAX_CHART_POINTS:
        raise ValueError("invalid_chart_limit")
    with store.locked(), connection(store, create=False) as db:
        activity = db.execute("SELECT * FROM activities WHERE activity_id=?", (activity_id,)).fetchone()
        if activity is None:
            raise KeyError("activity_not_found")
        import_row = db.execute("SELECT status,reason,decoder_version FROM fit_imports WHERE activity_id=?",
                                (activity_id,)).fetchone()
        sessions = [dict(row) for row in db.execute(
            "SELECT seq,start_utc,end_utc,sport,sub_sport,timer_s,elapsed_s,distance_m,average_hr_bpm,max_hr_bpm,"
            "average_speed_mps,max_speed_mps,average_cadence_rpm,average_power_w FROM fit_sessions "
            "WHERE activity_id=? ORDER BY seq", (activity_id,))]
        laps = [dict(row) for row in db.execute(
            "SELECT seq,start_utc,end_utc,sport,sub_sport,timer_s,elapsed_s,distance_m,average_hr_bpm,max_hr_bpm,"
            "average_speed_mps,max_speed_mps,average_cadence_rpm,average_power_w FROM fit_laps "
            "WHERE activity_id=? ORDER BY seq", (activity_id,))]
        zones_row = db.execute("SELECT z1_s,z2_s,z3_s,z4_s,z5_s FROM activity_hr_zones WHERE activity_id=?",
                               (activity_id,)).fetchone()
        if not import_row or import_row["status"] != "decoded":
            return {"activity": dict(activity), "fit": {"status": import_row["status"] if import_row else "unavailable",
                    "reason": import_row["reason"] if import_row else None, "decoder_version": None,
                    "sessions": sessions, "laps": laps, "records": [], "record_count": 0,
                    "sampled": False, "gaps": [], "gaps_count": 0,
                    "garmin_reported_zones": dict(zones_row) if zones_row else None}}

        record_count = db.execute("SELECT COUNT(*) FROM fit_records WHERE activity_id=?", (activity_id,)).fetchone()[0]
        stride = max(1, math.ceil(record_count / max_points))
        gap_before: set[int] = set()
        gaps = []
        gaps_count = 0
        pending_gap = False
        previous_time = None
        for timestamp_row in db.execute("SELECT seq,timestamp_utc FROM fit_records WHERE activity_id=? ORDER BY seq",
                                        (activity_id,)):
            raw = timestamp_row["timestamp_utc"]
            try:
                current = datetime.fromisoformat(raw) if raw else None
            except (TypeError, ValueError):
                current = None
            if current is not None and previous_time is not None:
                try:
                    delta = (current - previous_time).total_seconds()
                except TypeError:
                    delta = 0
                if delta > 10:
                    gaps_count += 1
                    pending_gap = True
                    if len(gaps) < 50:
                        gaps.append({"from_utc": previous_time.isoformat(), "to_utc": current.isoformat(),
                                     "duration_s": round(delta, 3)})
            if timestamp_row["seq"] % stride == 0 or timestamp_row["seq"] == record_count:
                if pending_gap:
                    gap_before.add(timestamp_row["seq"])
                    pending_gap = False
            previous_time = current

        records = db.execute("""
            SELECT seq,timestamp_utc,distance_m,speed_mps,hr_bpm,cadence_rpm,power_w
            FROM fit_records WHERE activity_id=? AND (seq % ? = 0 OR seq=?) ORDER BY seq LIMIT ?
        """, (activity_id, stride, record_count, max_points)).fetchall()
        sampled_records = []
        for row in records:
            item = dict(row)
            item["gap_before"] = item["seq"] in gap_before
            sampled_records.append(item)
        return {"activity": dict(activity), "fit": {"status": "decoded", "reason": None,
                "decoder_version": import_row["decoder_version"], "sessions": sessions, "laps": laps,
                "records": sampled_records, "record_count": record_count,
                "sampled": len(sampled_records) < record_count, "sample_stride": stride,
                "gaps": gaps, "gaps_count": gaps_count,
                "garmin_reported_zones": dict(zones_row) if zones_row else None}}
