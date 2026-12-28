"""Read-only, bounded daily wellness ingest and descriptive 7/30-day trends."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json

from .api import ApiError
from .database import connection, _number, _text
from .sync import stop_after
from .training_analytics import today_local, _activity_stats, RUN_CATEGORIES

SOURCES = ("hrv", "sleep", "body_battery", "stress", "daily_summary", "vo2max")


def _get(item, path):
    for key in path.split("."):
        if not isinstance(item, dict):
            return None
        item = item.get(key)
    return item


# Explicit allowlist: no IDs, device metadata, free-text feedback, or time series.
FIELDS = {
    "hrv": {"hrv_night_ms":"lastNightAvg", "hrv_high_5min_ms":"lastNight5MinHigh",
            "hrv_weekly_ms":"weeklyAvg", "baseline_low_ms":"baseline.balancedLow",
            "baseline_upper_ms":"baseline.balancedUpper"},
    "sleep": {"sleep_s":"sleepTimeSeconds", "deep_s":"deepSleepSeconds",
              "light_s":"lightSleepSeconds", "rem_s":"remSleepSeconds",
              "awake_s":"awakeSleepSeconds", "sleep_score":"sleepScores.overall.value",
              "nap_s":"napTimeSeconds"},
    "body_battery": {"charged":"charged", "drained":"drained"},
    "stress": {"stress_avg":"values.overallStressLevel"},
    "daily_summary": {"resting_hr_bpm":"heartRate.restingValue", "min_hr_bpm":"heartRate.minValue",
                      "max_hr_bpm":"heartRate.maxValue", "battery_latest":"bodyBattery.latestValue",
                      "battery_max":"bodyBattery.maxValue", "battery_min":"bodyBattery.minValue",
                      "steps":"movement.steps.value", "stress_avg":"stress.avgLevel"},
    "vo2max": {"vo2max_precise":"vo2MaxPreciseValue", "vo2max_reported":"vo2MaxValue"},
}


def _endpoint(source, start, end):
    params = {"startDate": start.isoformat(), "endDate": end.isoformat()}
    paths = {
        "hrv": (f"/hrv-service/hrv/daily/{start}/{end}", None),
        "vo2max": (f"/metrics-service/metrics/maxmet/daily/{start}/{end}", None),
        "sleep": ("/sleep-service/sleep/dailySleepSummariesByDate", params),
        "body_battery": ("/wellness-service/wellness/bodyBattery/reports/daily", params),
        "stress": (f"/usersummary-service/stats/stress/daily/{start}/{end}", None),
        "daily_summary": ("/usersummary-service/v2/dailysummaries", params),
    }
    return paths[source]


def _bounded(path, item):
    v = _number(_get(item, path))
    if v is None:
        return None
    if path.startswith("sleepScores.") or path in ("values.overallStressLevel", "stress.avgLevel",
          "bodyBattery.latestValue", "bodyBattery.maxValue", "bodyBattery.minValue"):
        return v if v <= 100 else None
    if path.startswith("heartRate.") or path in ("lastNightAvg", "weeklyAvg", "lastNight5MinHigh"):
        return v if v > 0 else None  # zero isn't a valid HR/HRV measurement
    return v


def _normalize(source, payload, start, end):
    if source == "hrv":
        payload = _get(payload, "hrvSummaries")
    elif source == "daily_summary":
        payload = _get(payload, "data")
    if not isinstance(payload, list):
        return {}, 1, "unexpected_format"
    rows = {}
    conflicts = set()
    invalid = 0
    for outer in payload:
        if not isinstance(outer, dict):
            invalid += 1
            continue
        if source == "vo2max":
            candidates = [(channel, outer.get(channel)) for channel in ("generic", "cycling")
                          if outer.get(channel) is not None]
        else:
            candidates = [("daily", outer)]
        for channel, item in candidates:
            if not isinstance(item, dict):
                invalid += 1
                continue
            raw_date = item.get("date" if source == "body_battery" else "calendarDate")
            try:
                day = date.fromisoformat(raw_date)
                if raw_date != day.isoformat() or not start <= day <= end:
                    raise ValueError
            except (TypeError, ValueError):
                invalid += 1
                continue
            series = channel
            if source == "vo2max":
                # Keep separate source channels and sport; never mix cycling and running.
                sport = _text(item.get("sport")) or "UNKNOWN"
                series += ":" + sport.strip().upper()[:50]
            metrics = {k: _bounded(p, item) for k,p in FIELDS[source].items()}
            if source == "hrv":
                status = _text(item.get("status"))
                metrics["hrv_status"] = status[:50] if status else None
            if source == "daily_summary" and item.get("includesWellnessData") is False:
                metrics = {k: None for k in metrics}
            key = (day.isoformat(), series)
            if key in rows and rows[key] != metrics:
                conflicts.add(key)
            rows[key] = metrics
    for key in conflicts:
        rows.pop(key, None)
    invalid += len(conflicts)
    return rows, invalid, "invalid_records" if invalid else None


def sync_recovery(client, store, *, days=30, end=None):
    if not 1 <= days <= 30:
        raise ValueError("invalid_days")
    end = end or today_local()
    start = end - timedelta(days=days-1)
    run = datetime.now(timezone.utc).isoformat()
    result = {source: {"requests":0,"records":0,"invalid":0,"errors":0,"empty":0,"skipped":0}
              for source in SOURCES}
    stopped = False
    # Probe confirmed seven-day windows, so bound all requests to <=7 days.
    with store.locked(), connection(store) as db:
        cursor = start
        while cursor <= end:
            last = min(cursor+timedelta(days=6), end)
            for source in SOURCES:
                stats = result[source]
                rows, invalid = {}, 0
                reason = None
                if stopped:
                    status = "skipped"
                    reason = "previous_api_error"
                    stats["skipped"] += 1
                else:
                    stats["requests"] += 1
                    path, params = _endpoint(source, cursor, last)
                    try:
                        _, payload = client.get_json(path, params=params)
                        rows, invalid, reason = _normalize(source, payload, cursor, last)
                        status = "partial" if invalid else "complete" if rows else "empty"
                        stats["empty"] += status == "empty"
                    except ApiError as exc:
                        status, reason = "error", exc.code if exc.status is None else f"http_{exc.status}"
                        stats["errors"] += 1
                        stopped = stop_after(exc)
                stats["records"] += len(rows)
                stats["invalid"] += invalid
                with db:
                    db.executemany("INSERT INTO wellness_daily VALUES (?,?,?,?,?) ON CONFLICT(source,local_date,series) "
                                   "DO UPDATE SET fetched_utc=excluded.fetched_utc,metrics_json=excluded.metrics_json",
                                   ((source, d, series, run, json.dumps(metrics, allow_nan=False, sort_keys=True))
                                    for (d,series),metrics in rows.items()))
                    db.execute("INSERT INTO wellness_fetches VALUES (?,?,?,?,?,?,?,?)",
                               (run, source, cursor.isoformat(), last.isoformat(), status, len(rows), invalid, reason))
            cursor = last + timedelta(days=1)
    partial = any(x["errors"] or x["invalid"] or x["skipped"] for x in result.values())
    return {"status": "partial" if partial else "complete", "start_date": start.isoformat(),
            "end_date": end.isoformat(), "sources": result,
            "note":"Complete means requests/validation completed, not measurements on every date."}


def _rows(db, start, end):
    return [dict(row) for row in db.execute(
        "SELECT * FROM wellness_daily WHERE local_date BETWEEN ? AND ? ORDER BY local_date,source,series",
        (start.isoformat(), end.isoformat()))]


def recovery_status(store, days=30, end=None):
    if not 1 <= days <= 30:
        raise ValueError("invalid_days")
    end = end or today_local()
    start = end-timedelta(days=days-1)
    with store.locked(), connection(store, create=False) as db:
        rows = _rows(db,start,end)
        last_run = db.execute("SELECT MAX(run_utc) FROM wellness_fetches").fetchone()[0]
        fetches = [dict(x) for x in db.execute("SELECT source,status,COUNT(*) AS chunks FROM wellness_fetches "
                                              "WHERE run_utc=? GROUP BY source,status",(last_run,))]
    counts = {s:{"days_with_records":0,"days_with_measurements":0,"metric_days":{}} for s in SOURCES}
    for source in SOURCES:
        available = set()
        measured = set()
        metric_dates = defaultdict(set)
        for row in rows:
            if row["source"] != source:
                continue
            day = row["local_date"]
            available.add(day)
            for key,val in json.loads(row["metrics_json"]).items():
                if val is not None:
                    measured.add(day)
                    metric_dates[key].add(day)
        counts[source] = {"days_with_records":len(available),"days_with_measurements":len(measured),
                          "metric_days":{k:len(v) for k,v in sorted(metric_dates.items())}}
    return {"start_date":start.isoformat(),"end_date":end.isoformat(),"last_run_utc":last_run,
            "sources":counts,"last_run_chunks":fetches}


def recovery_daily(store, days=7, end=None):
    if not 1 <= days <= 30:
        raise ValueError("invalid_days")
    end = end or today_local()
    start = end-timedelta(days=days-1)
    with store.locked(), connection(store, create=False) as db:
        rows = _rows(db,start,end)
    by_day = defaultdict(list)
    for row in rows:
        row["metrics"] = json.loads(row.pop("metrics_json"))
        by_day[row.pop("local_date")].append(row)
    return [{"date": (start+timedelta(days=i)).isoformat(),
             "sources": by_day[(start+timedelta(days=i)).isoformat()]} for i in range(days)]


def trend_report(store, end=None):
    end = end or today_local()
    start = end-timedelta(days=29)
    with store.locked(), connection(store, create=False) as db:
        wellness = _rows(db,start,end)
        training = db.execute("""
            SELECT a.local_date,a.category,a.training_load,COALESCE(f.sessions,0) sessions,
                   f.timer_s,f.distance_m,z.z1_s,z.z2_s,z.z3_s,z.z4_s,z.z5_s
            FROM activities a LEFT JOIN (
                SELECT activity_id,COUNT(*) sessions,MAX(timer_s) timer_s,MAX(distance_m) distance_m
                FROM fit_sessions GROUP BY activity_id
            ) f USING(activity_id) LEFT JOIN activity_hr_zones z USING(activity_id)
            WHERE local_date BETWEEN ? AND ? ORDER BY local_date
        """,(start.isoformat(),end.isoformat())).fetchall()
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
    windows = []
    for days in (7,30):
        first = end-timedelta(days=days-1)
        eligible = [r for r in training if r["local_date"] >= first.isoformat()]
        series = defaultdict(list)
        for row in wellness:
            if row["local_date"] < first.isoformat():
                continue
            for key,val in json.loads(row["metrics_json"]).items():
                if type(val) in (float,int):
                    series[(row["source"],row["series"],key)].append((row["local_date"],val))
        metrics = []
        for (source,channel,key),values in sorted(series.items()):
            # Entries are unique per date/source/series. Do not mix channels.
            vals = [v for _,v in values]
            metrics.append({"source":source,"series":channel,"metric":key,"known_days":len(vals),
                            "missing_days":days-len(vals),"mean":round(sum(vals)/len(vals),3),
                            "latest":vals[-1],"latest_date":values[-1][0]})
        covered = (metadata.get("last_sync_status")=="complete" and metadata.get("last_import_status")=="complete"
                   and metadata.get("last_sync_start_date","9999")<=first.isoformat()
                   and metadata.get("last_sync_end_date","")>=end.isoformat())
        windows.append({"days":days,"start_date":first.isoformat(),"end_date":end.isoformat(),
                        "within_last_complete_activity_sync_window":covered,
                        "all_training":_activity_stats(eligible),
                        "running":_activity_stats([r for r in eligible if r["category"] in RUN_CATEGORIES]),
                        "crossfit":_activity_stats([r for r in eligible if r["category"]=="crossfit"]),
                        "wellness_metrics":metrics})
    return {"windows":windows,"note":"Descriptive trends from observed data only; no inferred readiness or recovery time."}
