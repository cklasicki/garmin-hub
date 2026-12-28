"""Offline summaries and explicitly hypothetical HR-zone comparisons."""
from __future__ import annotations

from collections import defaultdict
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .database import connection, _number, _text
from .private_files import PrivateFileError

ZONE_PATH = "/biometric-service/heartRateZones/v2"
RUN_CATEGORIES = {"running_outdoor", "running_treadmill", "running_unspecified"}
ZONE_KEYS = tuple(f"z{i}_s" for i in range(1, 6))
FLOOR_KEYS = tuple(f"z{i}_floor" for i in range(1, 6))
STOP_EVENTS = {"stop", "stop_all", "stop_disable", "stop_disable_all"}


def today_local():
    return datetime.now(ZoneInfo("Europe/Warsaw")).date()


def sync_zones(client, store, *, captured=None):
    """Keep immutable dated configurations; never infer historical validity."""
    _, value = client.get_json(ZONE_PATH)
    if not isinstance(value, list) or not value:
        raise PrivateFileError("Brak poprawnej listy konfiguracji stref Garmin.")
    stamp = (captured or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    rows = []
    seen = set()
    for item in value:
        if not isinstance(item, dict):
            raise PrivateFileError("Niepoprawna konfiguracja stref Garmin.")
        sport = _text(item.get("sport"))
        sport = sport.strip().upper() if sport else ""
        floors = [_number(item.get(f"zone{i}Floor")) for i in range(1, 6)]
        if (not sport or sport in seen or any(x is None or not 0 <= x <= 300 for x in floors)
                or any(x >= y for x, y in zip(floors, floors[1:]))):
            raise PrivateFileError("Niepoprawne lub niejednoznaczne granice stref Garmin.")
        max_hr = _number(item.get("maxHeartRateUsed")) or None
        if max_hr is not None and (not floors[-1] <= max_hr <= 300):
            raise PrivateFileError("Niespójne maksymalne tętno w konfiguracji Garmin.")
        seen.add(sport)
        rows.append((stamp, sport, _text(item.get("trainingMethod")), max_hr,
                     _number(item.get("restingHeartRateUsed")), _number(item.get("lactateThresholdHeartRateUsed")),
                     *floors))
    with store.locked(), connection(store) as db, db:
        db.executemany("INSERT INTO hr_zone_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    return {"status": "complete", "captured_utc": stamp, "profiles": len(rows), "sports": sorted(seen)}


def zone_profiles(store):
    with store.locked(), connection(store, create=False) as db:
        rows = db.execute("SELECT * FROM hr_zone_snapshots WHERE captured_utc="
                          "(SELECT MAX(captured_utc) FROM hr_zone_snapshots) ORDER BY sport")
        return [dict(row) for row in rows]


def historical_zones(store, limit):
    with store.locked(), connection(store, create=False) as db:
        rows = db.execute("SELECT a.activity_id,a.local_date,a.category,z.z1_s,z.z2_s,z.z3_s,z.z4_s,z.z5_s "
                          "FROM activities a LEFT JOIN activity_hr_zones z USING(activity_id) "
                          "ORDER BY a.local_date DESC,a.activity_id DESC LIMIT ?", (limit,))
        result = []
        for row in rows:
            item = dict(row)
            values = [item[k] for k in ZONE_KEYS]
            item["reported_total_s"] = sum(values) if all(x is not None for x in values) else None
            item["source"] = "garmin_rest_reported"
            item["historical_boundaries_known"] = False
            result.append(item)
        return result


def _epoch(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            return None
        return dt.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def active_intervals(session, events):
    """Conservative timer windows; refuse ambiguous or incomplete timer evidence."""
    start, end = _epoch(session["start_utc"]), _epoch(session["end_utc"])
    timer = session["timer_s"]
    if start is None or end is None or timer is None or end <= start or timer <= 0:
        return None
    tolerance = max(2, timer * .01)
    timer_events = [e for e in events if e["event"] == "timer"]
    if not timer_events:
        elapsed = session["elapsed_s"]
        if elapsed is not None and abs(elapsed - timer) <= tolerance and abs(end - start - timer) <= tolerance:
            return [(start, end)]
        return None
    points = []
    for e in timer_events:
        ts = _epoch(e["timestamp_utc"])
        kind = e["event_type"]
        if ts is None or kind not in STOP_EVENTS | {"start"}:
            return None
        if not start - 2 <= ts <= end + 2:
            return None
        points.append((min(max(ts, start), end), kind))
    points.sort(key=lambda t: t[0])
    deduplicated = []
    for ts, kind in points:
        state = "start" if kind == "start" else "stop"
        if not deduplicated or deduplicated[-1] != (ts, state):
            deduplicated.append((ts, state))
    points = deduplicated
    intervals = []
    opened = None
    for ts, kind in points:
        if kind == "start":
            if opened is not None:
                return None
            opened = ts
        else:
            if opened is None or ts < opened:
                return None
            if ts > opened:
                intervals.append((opened, ts))
            opened = None
    if opened is not None or not intervals or abs(sum(b-a for a,b in intervals) - timer) > tolerance:
        return None
    return intervals


def integrate_hr(intervals, records, floors, *, max_gap=10):
    """Left-hold HR between consecutive samples, only inside active timer windows."""
    samples = {}
    for rec in records:
        ts = _epoch(rec["timestamp_utc"])
        if ts is None:
            continue
        hr = _number(rec["hr_bpm"])
        if hr is None or not 1 <= hr <= 300:
            hr = None
        if ts in samples and samples[ts] != hr:
            samples[ts] = None  # conflicting duplicate, don't guess
        else:
            samples[ts] = hr
    times = sorted(samples)
    totals = [0.0] * 6
    interval_idx = 0
    for a, b in zip(times, times[1:]):
        if b-a > max_gap or samples[a] is None:
            continue
        while interval_idx < len(intervals) and intervals[interval_idx][1] <= a:
            interval_idx += 1
        if interval_idx == len(intervals):
            break
        lo, hi = intervals[interval_idx]
        # Never carry a reading from the paused segment into a restarted timer.
        if lo <= a < hi:
            totals[bisect_right(floors, samples[a])] += max(0, min(b, hi)-a)
    active = sum(b-a for a,b in intervals)
    known = sum(totals)
    return {"below_z1_s": round(totals[0], 3),
            **{name: round(totals[i], 3) for i, name in enumerate(ZONE_KEYS, 1)},
            "active_window_s": round(active, 3), "known_hr_s": round(known, 3),
            "unknown_hr_s": round(max(0, active-known), 3),
            "coverage_pct": round(known/active*100, 2) if active else None}


def compare_zones(store, aid, sport):
    """An explicit what-if comparison against the latest snapshot, not historical zones."""
    with store.locked(), connection(store, create=False) as db:
        profile = db.execute("SELECT * FROM hr_zone_snapshots WHERE sport=? AND captured_utc="
                             "(SELECT MAX(captured_utc) FROM hr_zone_snapshots)", (sport.upper(),)).fetchone()
        if profile is None:
            raise PrivateFileError("Brak wybranej konfiguracji stref. Uruchom zones sync i zones list.")
        sessions = db.execute("SELECT * FROM fit_sessions WHERE activity_id=?", (aid,)).fetchall()
        if len(sessions) != 1:
            raise PrivateFileError("Porównanie wymaga dokładnie jednej zdekodowanej sesji FIT.")
        events = db.execute("SELECT * FROM fit_events WHERE activity_id=? ORDER BY seq", (aid,)).fetchall()
        windows = active_intervals(sessions[0], events)
        if windows is None:
            raise PrivateFileError("Nie można wiarygodnie odtworzyć aktywnego czasu ze zdarzeń FIT.")
        records = db.execute("SELECT timestamp_utc,hr_bpm FROM fit_records WHERE activity_id=?", (aid,)).fetchall()
        return {"source": "fit_estimate_using_current_snapshot", "historical_boundaries_known": False,
                "snapshot": dict(profile), "max_sample_gap_s": 10,
                **integrate_hr(windows, records, [profile[k] for k in FLOOR_KEYS])}


def _metric(values):
    known = [v for v in values if v is not None]
    return {"known_sum": round(sum(known), 3) if known else None,
            "known_activities": len(known), "missing_activities": len(values)-len(known)}


def _activity_stats(rows):
    # FIT timer and distance only. Leave unknown, don't blend REST duration
    # (whose units/semantics have not been compared live) into FIT totals.
    out = {"activities": len(rows), "with_single_fit_session": sum(x["sessions"] == 1 for x in rows)}
    for key in ("timer_s", "distance_m", "training_load"):
        out[key] = _metric([x[key] if key == "training_load" or x["sessions"] == 1 else None for x in rows])
    zone_rows = [x for x in rows if all(x[k] is not None for k in ZONE_KEYS)]
    out["garmin_reported_zones"] = {
        "complete_activities": len(zone_rows), "missing_or_partial_activities": len(rows)-len(zone_rows),
        "seconds": {k: round(sum(x[k] for x in zone_rows), 3) if zone_rows else None for k in ZONE_KEYS},
        "historical_boundaries_known": False,
    }
    paired = [x for x in zone_rows if x["sessions"] == 1 and x["timer_s"] is not None]
    timer = sum(x["timer_s"] for x in paired)
    zone_time = sum(sum(x[k] for k in ZONE_KEYS) for x in paired)
    out["garmin_reported_zones"]["timer_comparison"] = {
        "paired_activities": len(paired), "timer_s": round(timer, 3) if paired else None,
        "reported_zone_s": round(zone_time, 3) if paired else None,
        "difference_timer_minus_zones_s": round(timer-zone_time, 3) if paired else None,
        "reported_zone_to_timer_pct": round(zone_time/timer*100, 2) if timer else None,
        "note": "Unallocated time may be below zone 1, missing HR or a source/time mismatch; not inferred.",
    }
    return out


def weekly_report(store, weeks, end=None):
    if not 1 <= weeks <= 52:
        raise ValueError("invalid_weeks")
    end = end or today_local()
    monday = end - timedelta(days=end.weekday())
    start = monday - timedelta(weeks=weeks-1)
    with store.locked(), connection(store, create=False) as db:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        rows = db.execute("""
            SELECT a.local_date,a.category,a.training_load,COALESCE(f.sessions,0) sessions,
                   f.timer_s,f.distance_m,z.z1_s,z.z2_s,z.z3_s,z.z4_s,z.z5_s
            FROM activities a LEFT JOIN (
                SELECT activity_id,COUNT(*) sessions,MAX(timer_s) timer_s,MAX(distance_m) distance_m
                FROM fit_sessions GROUP BY activity_id
            ) f USING(activity_id) LEFT JOIN activity_hr_zones z USING(activity_id)
            WHERE a.local_date BETWEEN ? AND ? ORDER BY local_date
        """, (start.isoformat(), end.isoformat())).fetchall()
        unknown_dates = db.execute("SELECT COUNT(*) FROM activities WHERE local_date IS NULL").fetchone()[0]
    grouped = defaultdict(list)
    for row in rows:
        day = date.fromisoformat(row["local_date"])
        grouped[day-timedelta(days=day.weekday())].append(row)
    result = []
    for i in range(weeks):
        first = start + timedelta(weeks=i)
        last = min(first + timedelta(days=6), end)
        items = grouped[first]
        categories = defaultdict(list)
        for row in items:
            categories[row["category"]].append(row)
        complete = (metadata.get("last_sync_status") == "complete"
                    and metadata.get("last_import_status") == "complete"
                    and metadata.get("last_sync_start_date", "9999") <= first.isoformat()
                    and metadata.get("last_sync_end_date", "") >= last.isoformat()
                    and not unknown_dates)
        result.append({"week_start": first.isoformat(), "through": last.isoformat(),
                       "calendar_week_complete": last.weekday() == 6,
                       "within_last_complete_sync_window": complete,
                       "all": _activity_stats(items),
                       "running": _activity_stats([x for x in items if x["category"] in RUN_CATEGORIES]),
                       "categories": {k: _activity_stats(v) for k,v in sorted(categories.items())}})
    return {"start_date": start.isoformat(), "end_date": end.isoformat(),
            "timezone": "Garmin activity local date; reporting end Europe/Warsaw",
            "unknown_activity_dates": unknown_dates,
            "sources": {"timer_s":"fit_single_session", "distance_m":"fit_single_session",
                        "training_load":"garmin_rest_reported",
                        "zones":"garmin_rest_reported; seconds mapping pending live comparison"},
            "weeks": result}
