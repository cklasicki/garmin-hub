"""Offline summaries, dated zone configuration history and explicit zone comparisons."""
from __future__ import annotations

import math
from collections import Counter, defaultdict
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
# Garmin keeps zone configuration per sport; the activity-to-sport mapping below
# is an approximation chosen here (Garmin does not publish it) and is labelled as such.
ZONE_SPORT_BY_CATEGORY = {"walking": "WALKING", **{c: "RUNNING" for c in RUN_CATEGORIES}}
DEFAULT_ZONE_SPORT = "DEFAULT"
FINGERPRINT_KEYS = ("method", "max_hr", "resting_hr", "threshold_hr", *FLOOR_KEYS)
SNAPSHOT_FIELDS = ("method", "max_hr", "resting_hr", "threshold_hr", *FLOOR_KEYS)
SOURCE_REST = "garmin_rest_reported"
SOURCE_FIT_OBSERVED = "fit_estimate_using_observed_snapshot"
SOURCE_FIT_CURRENT = "fit_estimate_using_current_snapshot"
ACTIVITY_ZONE_SQL = """
SELECT a.activity_id, a.local_date, a.start_utc, a.category, a.duration_s,
       z.z1_s, z.z2_s, z.z3_s, z.z4_s, z.z5_s, f.sessions, f.timer_s
FROM activities a
LEFT JOIN activity_hr_zones z USING(activity_id)
LEFT JOIN (SELECT activity_id, COUNT(*) sessions, MAX(timer_s) timer_s
           FROM fit_sessions GROUP BY activity_id) f USING(activity_id)
"""


def today_local():
    return datetime.now(ZoneInfo("Europe/Warsaw")).date()


def _real(value):
    """Finite non-bool number or None; never coerces text or booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _parse_configuration(value):
    if not isinstance(value, list) or not value:
        raise PrivateFileError("Brak poprawnej listy konfiguracji stref Garmin.")
    configs, seen = [], set()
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
        configs.append({"sport": sport, "method": _text(item.get("trainingMethod")), "max_hr": max_hr,
                        "resting_hr": _number(item.get("restingHeartRateUsed")),
                        "threshold_hr": _number(item.get("lactateThresholdHeartRateUsed")),
                        **{key: x for key, x in zip(FLOOR_KEYS, floors)}})
    return configs


def sync_zones(client, store, *, captured=None):
    """Store one row per distinct configuration; unchanged configurations only bump observation metadata.

    Validity periods are never inferred: Garmin returns only the current configuration.
    """
    _, value = client.get_json(ZONE_PATH)
    configs = _parse_configuration(value)
    stamp = (captured or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="microseconds")
    created = unchanged = 0
    with store.locked(), connection(store) as db, db:
        for config in configs:
            latest = db.execute(
                "SELECT captured_utc," + ",".join(FINGERPRINT_KEYS) + " FROM hr_zone_snapshots "
                "WHERE sport=? ORDER BY captured_utc DESC LIMIT 1", (config["sport"],)).fetchone()
            values = tuple(config[key] for key in FINGERPRINT_KEYS)
            if latest is not None and tuple(latest[key] for key in FINGERPRINT_KEYS) == values:
                db.execute("UPDATE hr_zone_snapshots SET last_seen_utc=?, observations=observations+1 "
                           "WHERE captured_utc=? AND sport=?", (stamp, latest["captured_utc"], config["sport"]))
                unchanged += 1
            else:
                db.execute("INSERT INTO hr_zone_snapshots (captured_utc, sport, method, max_hr, resting_hr, "
                           "threshold_hr, z1_floor, z2_floor, z3_floor, z4_floor, z5_floor, "
                           "first_seen_utc, last_seen_utc, observations) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (stamp, config["sport"], *values, stamp, stamp, 1))
                created += 1
    return {"status": "complete", "captured_utc": stamp, "profiles": len(configs),
            "sports": sorted(c["sport"] for c in configs),
            "new_snapshots": created, "unchanged_snapshots": unchanged}


def _epoch(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            return None
        return dt.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def _boundary_basis(observations, first, last):
    # 'proven' is deliberately never assigned: no source establishes validity periods.
    return "observed_between_syncs" if observations >= 2 and first != last else "unproven"


def _zone_spans(db, sport=None):
    """Merge consecutive identical configurations per sport into observed spans (oldest first)."""
    query = "SELECT * FROM hr_zone_snapshots" + (" WHERE sport=?" if sport else "") + " ORDER BY sport, captured_utc"
    spans = defaultdict(list)
    current = {}
    for row in db.execute(query, (sport,) if sport else ()).fetchall():
        fingerprint = tuple(row[key] for key in FINGERPRINT_KEYS)
        first = row["first_seen_utc"] or row["captured_utc"]
        last = row["last_seen_utc"] or row["captured_utc"]
        observations = row["observations"] or 1
        open_span = current.get(row["sport"])
        if open_span is not None and open_span["_fingerprint"] == fingerprint:
            open_span["last_seen_utc"] = last
            open_span["observations"] += observations
            continue
        open_span = {"sport": row["sport"], "captured_utc": row["captured_utc"], "first_seen_utc": first,
                     "last_seen_utc": last, "observations": observations, "_fingerprint": fingerprint,
                     **{key: row[key] for key in SNAPSHOT_FIELDS}}
        current[row["sport"]] = open_span
        spans[row["sport"]].append(open_span)
    for items in spans.values():
        for span in items:
            span.pop("_fingerprint")
            span["boundary_basis"] = _boundary_basis(span["observations"], span["first_seen_utc"],
                                                     span["last_seen_utc"])
            span["valid_from"] = None
            span["valid_to"] = None
            span["historical_boundaries_known"] = False
    return spans


def zone_profiles(store, sport=None):
    """Latest observed configuration per sport (a sport unchanged since an older sync keeps its span)."""
    with store.locked(), connection(store, create=False) as db:
        spans = _zone_spans(db, sport.upper() if sport else None)
    return [spans[name][-1] for name in sorted(spans)]


def _zone_reference(spans, start_s):
    """Which observed configuration was in force at the activity start; never the current one by default."""
    if start_s is None:
        return {"status": "unknown", "reason": "activity_start_unknown", "snapshot": None}
    if not spans:
        return {"status": "none", "reason": "no_zone_snapshot", "snapshot": None}
    for index, span in enumerate(spans):
        if start_s < _epoch(span["first_seen_utc"]):
            if index == 0:
                return {"status": "none", "reason": "before_first_zone_sync", "snapshot": None}
            return {"status": "unknown", "reason": "change_window_between_syncs", "snapshot": None}
        if start_s <= _epoch(span["last_seen_utc"]):
            return {"status": "observed_snapshot", "reason": None, "snapshot": span}
    return {"status": "unknown", "reason": "after_last_zone_sync", "snapshot": None}


def validate_zone_units(profile, summary, active_s=None):
    """Return quality flag codes; values are never corrected."""
    flags = []
    if profile is not None:
        floors = [profile.get(f"zone{i}Floor", profile.get(f"z{i}_floor")) for i in range(1, 6)]
        numbers = [_real(x) for x in floors]
        if any(x is None or not 0 <= x <= 300 for x in numbers):
            flags.append("floor_out_of_range")
        elif any(x >= y for x, y in zip(numbers, numbers[1:])):
            flags.append("floors_not_increasing")
    if summary is not None:
        times = [summary.get(f"hrTimeInZone_{i}") for i in range(1, 6)]
        if any(x is not None and _real(x) is None for x in times):
            flags.append("zone_time_not_numeric")
        numbers = [_real(x) for x in times]
        if any(x is not None and x < 0 for x in numbers):
            flags.append("negative_zone_time")
        known = [x for x in numbers if x is not None and x >= 0]
        if known and active_s and active_s > 0:
            total = sum(known)
            tolerance = max(5.0, active_s * 0.01)
            if total > active_s + tolerance:
                flags.append("zone_sum_exceeds_active_time")
                if abs(total / 1000 - active_s) <= tolerance:
                    flags.append("possible_milliseconds")
    return flags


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


def _uncertainty(basis, coverage_pct):
    reasons = ["zone_boundaries_not_proven"]
    if basis != "observed_between_syncs":
        reasons.append("single_zone_observation")
    if coverage_pct is None:
        reasons.append("fit_coverage_unavailable")
    elif coverage_pct < 100:
        reasons.append("fit_sample_gaps")
    return {"level": "medium" if len(reasons) == 1 else "high", "reasons": reasons}


def _fit_inputs(db, aid):
    """Timer windows and HR samples for one activity, or (None, None, reason)."""
    sessions = db.execute("SELECT * FROM fit_sessions WHERE activity_id=?", (aid,)).fetchall()
    if not sessions:
        return None, None, "no_fit_session"
    if len(sessions) != 1:
        return None, None, "multiple_fit_sessions"
    events = db.execute("SELECT * FROM fit_events WHERE activity_id=? ORDER BY seq", (aid,)).fetchall()
    windows = active_intervals(sessions[0], events)
    if windows is None:
        return None, None, "fit_timer_windows_unavailable"
    records = db.execute("SELECT timestamp_utc,hr_bpm FROM fit_records WHERE activity_id=?", (aid,)).fetchall()
    if not records:
        return None, None, "no_fit_samples"
    return windows, records, None


def compare_zones(store, aid, sport):
    """An explicit what-if comparison against the latest snapshot, not historical zones."""
    with store.locked(), connection(store, create=False) as db:
        spans = _zone_spans(db, sport.upper()).get(sport.upper())
        if not spans:
            raise PrivateFileError("Brak wybranej konfiguracji stref. Uruchom zones sync i zones list.")
        profile = spans[-1]
        windows, records, reason = _fit_inputs(db, aid)
        if reason == "no_fit_session" or reason == "multiple_fit_sessions":
            raise PrivateFileError("Porównanie wymaga dokładnie jednej zdekodowanej sesji FIT.")
        if reason:
            raise PrivateFileError("Nie można wiarygodnie odtworzyć aktywnego czasu ze zdarzeń FIT."
                                   if reason != "no_fit_samples" else "Brak próbek tętna w FIT.")
        result = integrate_hr(windows, records, [profile[k] for k in FLOOR_KEYS])
    return {"source": SOURCE_FIT_CURRENT, "historical_boundaries_known": False,
            "snapshot": profile, "max_sample_gap_s": 10,
            "uncertainty": _uncertainty(profile["boundary_basis"], result["coverage_pct"]), **result}


def _garmin_block(row):
    zones = {key: row[key] for key in ZONE_KEYS}
    present = [value for value in zones.values() if value is not None]
    if not present:
        reason = "garmin_zone_values_missing"
    elif len(present) < len(ZONE_KEYS):
        reason = "garmin_zone_values_incomplete"
    else:
        reason = None
    return {"source": SOURCE_REST, "zones_s": zones,
            "total_s": round(sum(present), 3) if reason is None else None, "reason": reason}


def _rest_vs_fit(garmin, estimate, fit_reason, uncertainty):
    if estimate is None or garmin["reason"] is not None:
        reason = fit_reason if estimate is None else garmin["reason"]
        return {"status": "unavailable", "reason": reason, "difference_s": None,
                "difference_pct_points": None, "uncertainty": uncertainty}
    active = estimate["active_window_s"]
    difference_s = {k: round(garmin["zones_s"][k] - estimate[k], 3) for k in ZONE_KEYS}
    return {"status": "compared", "reason": None, "difference_s": difference_s,
            "difference_pct_points": {k: round(v / active * 100, 2) for k, v in difference_s.items()}
            if active else None,
            "uncertainty": uncertainty}


def _activity_view(db, row, spans, zone_sport):
    """One activity: Garmin-reported zones, the configuration in force, FIT estimate and comparison."""
    garmin = _garmin_block(row)
    single = row["sessions"] == 1
    active_s = row["timer_s"] if single and row["timer_s"] else row["duration_s"]
    flags = validate_zone_units(None, {f"hrTimeInZone_{i}": row[k] for i, k in enumerate(ZONE_KEYS, 1)},
                                active_s)
    reference = _zone_reference(spans.get(zone_sport, []), _epoch(row["start_utc"]))
    snapshot = reference["snapshot"]
    estimate = fit_reason = None
    if snapshot is not None:
        windows, records, fit_reason = _fit_inputs(db, row["activity_id"])
        if fit_reason is None:
            estimate = integrate_hr(windows, records, [snapshot[k] for k in FLOOR_KEYS])
    elif reference["status"] == "unknown":
        fit_reason = "zone_reference_unknown"
    else:
        fit_reason = reference["reason"]
    coverage = estimate["coverage_pct"] if estimate else None
    basis = snapshot["boundary_basis"] if snapshot else "unproven"
    uncertainty = _uncertainty(basis, coverage)
    fit_block = {"source": SOURCE_FIT_OBSERVED, "status": "available" if estimate else "unavailable",
                 "reason": fit_reason, "active_s": estimate["active_window_s"] if estimate else None,
                 "zones_s": {k: estimate[k] for k in ZONE_KEYS} if estimate else None,
                 "coverage_pct": coverage}
    return {
        "activity_id": row["activity_id"], "local_date": row["local_date"], "category": row["category"],
        "zone_sport": zone_sport, "zone_sport_basis": "approximate_from_category",
        **{k: row[k] for k in ZONE_KEYS}, "reported_total_s": garmin["total_s"],
        "source": SOURCE_REST, "historical_boundaries_known": False,
        "garmin_reported": garmin,
        "zone_reference": {"status": reference["status"], "reason": reference["reason"],
                           "snapshot": {k: snapshot[k] for k in (
                               "sport", "captured_utc", "first_seen_utc", "last_seen_utc", "observations",
                               "boundary_basis", "valid_from", "valid_to", *SNAPSHOT_FIELDS)} if snapshot else None},
        "fit_estimate": fit_block,
        "rest_vs_fit": _rest_vs_fit(garmin, estimate, fit_reason, uncertainty),
        "quality_flags": flags,
    }


def _zone_sport(category):
    return ZONE_SPORT_BY_CATEGORY.get(category, DEFAULT_ZONE_SPORT)


def historical_zones(store, limit, sport=None):
    """Most recent activities with Garmin-reported zones; observed configuration only, never back-filled."""
    with store.locked(), connection(store, create=False) as db:
        spans = _zone_spans(db)
        result = []
        for row in db.execute(ACTIVITY_ZONE_SQL + " ORDER BY a.local_date DESC, a.activity_id DESC").fetchall():
            zone_sport = _zone_sport(row["category"])
            if sport and zone_sport != sport.upper():
                continue
            result.append(_activity_view(db, row, spans, zone_sport))
            if len(result) == limit:
                break
    return result


def compare_rest_vs_fit(store, aid, sport):
    """Garmin REST zones vs FIT estimate using the configuration observed for this activity's time."""
    sport = sport.upper()
    with store.locked(), connection(store, create=False) as db:
        row = db.execute(ACTIVITY_ZONE_SQL + " WHERE a.activity_id=?", (aid,)).fetchone()
        if row is None:
            raise KeyError(aid)
        return _activity_view(db, row, _zone_spans(db), sport)


def zone_quality(store, start, end):
    """Counts of quality flags and null reasons in a local-date range; read-only."""
    with store.locked(), connection(store, create=False) as db:
        spans = _zone_spans(db)
        rows = db.execute(ACTIVITY_ZONE_SQL + " WHERE a.local_date BETWEEN ? AND ? ORDER BY a.activity_id",
                          (start.isoformat(), end.isoformat())).fetchall()
        views = [_activity_view(db, row, spans, _zone_sport(row["category"])) for row in rows]
        without_date = db.execute("SELECT COUNT(*) FROM activities WHERE local_date IS NULL").fetchone()[0]
    flags = Counter(flag for view in views for flag in view["quality_flags"])
    profile_flags = {}
    for name, items in sorted(spans.items()):
        found = validate_zone_units(items[-1], None)
        if found:
            profile_flags[name] = found
    return {
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "activities": len(views), "activities_without_local_date": without_date,
        "activities_with_flags": sum(bool(view["quality_flags"]) for view in views),
        "flags": dict(sorted(flags.items())),
        "profile_flags": profile_flags,
        "garmin_zone_values": dict(Counter(view["garmin_reported"]["reason"] or "complete" for view in views)),
        "zone_reference": dict(Counter(view["zone_reference"]["status"] for view in views)),
        "zone_reference_reasons": dict(Counter(view["zone_reference"]["reason"] for view in views
                                               if view["zone_reference"]["reason"])),
        "fit_estimate": dict(Counter(view["fit_estimate"]["reason"] or "available" for view in views)),
        "source": SOURCE_REST,
        "historical_boundaries_known": False,
    }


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
