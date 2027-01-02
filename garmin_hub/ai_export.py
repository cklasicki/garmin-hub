"""Private, explicitly shared, versioned training context (no raw identifiers or GPS)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import json
import math
import re

from . import __version__
from .activity_store import read_private, write_json
from .classification import CATEGORIES
from .database import connection, _number
from .fit_analytics import SUMMARY_COLUMNS
from .private_files import PrivateFileError, private_dir
from .recovery import FIELDS, SOURCES
from .training_analytics import today_local, RUN_CATEGORIES, ZONE_KEYS, _activity_stats

EXPORT_VERSION = 1
EXPORT_NAME = "training-context.json"
MAX_EXPORT_BYTES = 16 * 1024 * 1024
SESSION_FIELDS = tuple(k for k in SUMMARY_COLUMNS if k not in ("start_utc", "end_utc", "sport", "sub_sport"))
SPORTS = ("DEFAULT", "RUNNING", "CYCLING", "SWIMMING", "WALKING", "FITNESS_EQUIPMENT",
          "TRAINING", "HIIT", "GENERIC", "OTHER", "MULTISPORT", "UNKNOWN")
METHODS = ("LACTATE_THRESHOLD", "MAX_HEART_RATE", "HEART_RATE_RESERVE", "HR_MAX",
           "HR_RESERVE", "LTHR", "HRR", "BPM", "PERCENT_MAX_HR", "PERCENT_HRR", "UNKNOWN")
HRV_STATUSES = ("BALANCED", "UNBALANCED", "LOW", "POOR", "NONE", "UNKNOWN",
                "INSUFFICIENT_DATA", "NOT_ENOUGH_DATA", "OFF_BASELINE")
STATES = ("complete", "partial", "error", "empty", "skipped", "unknown")
SERIES = ("daily", *("generic:"+s for s in SPORTS), *("cycling:"+s for s in SPORTS))


def _enum(value, allowed, default="UNKNOWN"):
    value = value.upper() if isinstance(value,str) else None
    return value if value in allowed else default


def _date(value):
    try:
        # Keep calendar dates only, never full timestamps.
        d = date.fromisoformat(value)
        return d.isoformat() if value == d.isoformat() else None
    except (ValueError,TypeError):
        return None


def _date_of_timestamp(value):
    return _date(value[:10]) if isinstance(value,str) else None


def _num(value):
    n = _number(value)
    return round(n,3) if n is not None else None


def _summary(row, category):
    data = {k:_num(row[k]) for k in SESSION_FIELDS}
    distance,timer = data["distance_m"],data["timer_s"]
    data["timer_pace_s_per_km"] = round(timer*1000/distance,2) if category in RUN_CATEGORIES and distance and timer else None
    return data


def _series(value):
    if value == "daily":
        return value
    if isinstance(value,str) and ":" in value:
        channel,sport = value.split(":",1)
        if channel in ("generic","cycling"):
            return channel+":"+_enum(sport,SPORTS)
    return "daily"


def _stat_group(rows, label):
    stats = _activity_stats(rows)
    # Omit free-text notes from export; fixed units/semantics specified in contract.
    stats["garmin_reported_zones"]["timer_comparison"].pop("note")
    return {"group":label,**stats}


def _groups(rows):
    by_category=defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row)
    return [_stat_group(rows,"all"),
            _stat_group([r for r in rows if r["category"] in RUN_CATEGORIES],"running"),
            *(_stat_group(rs,k) for k,rs in sorted(by_category.items()))]


def _mean(values):
    return round(sum(values)/len(values),3) if values else None


def _weekly(rows,start,end):
    buckets=defaultdict(list)
    for row in rows:
        day=date.fromisoformat(row["local_date"])
        buckets[day-timedelta(days=day.weekday())].append(row)
    first=start-timedelta(days=start.weekday())
    result=[]
    while first<=end:
        result.append({"week_start":first.isoformat(),"from":max(start,first).isoformat(),
                       "through":min(end,first+timedelta(days=6)).isoformat(),
                       "groups":_groups(buckets[first])})
        first+=timedelta(days=7)
    return result


def _trend(rows,wellness,start,end):
    result=[]
    for target in (7,30):
        first=max(start,end-timedelta(days=target-1))
        actual_days=(end-first).days+1
        series=defaultdict(dict)
        for day in wellness:
            if day["date"]<first.isoformat():
                continue
            for source in day["sources"]:
                for metric,val in source["metrics"].items():
                    if type(val) in (int,float):
                        series[(source["source"],source["series"],metric)][day["date"]]=val
        result.append({"target_days":target,"actual_days":actual_days,"from":first.isoformat(),
                       "through":end.isoformat(),"groups":_groups([r for r in rows if r["local_date"]>=first.isoformat()]),
                       "wellness_metrics":[{"source":s,"series":channel,"metric":k,
                           "known_days":len(vals),"missing_days":actual_days-len(vals),
                           "mean":_mean(list(vals.values())),"latest":vals[max(vals)],
                           "latest_date":max(vals)} for (s,channel,k),vals in sorted(series.items())]})
    return result


def _build(db,days,end):
    start=end-timedelta(days=days-1)
    meta=dict(db.execute("SELECT key,value FROM metadata"))
    activity_rows=db.execute("""
        SELECT a.activity_id,a.local_date,a.category,a.training_load,a.aerobic_effect,a.anaerobic_effect,
               z.z1_s,z.z2_s,z.z3_s,z.z4_s,z.z5_s,COALESCE(f.sessions,0) sessions,f.timer_s,f.distance_m,
               fi.status AS decoded_status
        FROM activities a LEFT JOIN (SELECT activity_id,COUNT(*) sessions,MAX(timer_s) timer_s,
               MAX(distance_m) distance_m FROM fit_sessions GROUP BY activity_id) f USING(activity_id)
        LEFT JOIN activity_hr_zones z USING(activity_id)
        LEFT JOIN fit_imports fi USING(activity_id)
        WHERE a.local_date BETWEEN ? AND ? ORDER BY local_date,a.start_utc,a.activity_id
    """,(start.isoformat(),end.isoformat())).fetchall()
    activities=[]
    groups=[]
    for i,raw in enumerate(activity_rows,1):
        row=dict(raw)
        aid=row.pop("activity_id")
        if _date(row["local_date"]) is None:
            continue
        category=row["category"] if row["category"] in CATEGORIES else "unknown"
        row["category"]=category
        groups.append(row)
        sessions=[_summary(r,category) for r in db.execute("SELECT * FROM fit_sessions WHERE activity_id=? ORDER BY seq",(aid,))]
        laps=[_summary(r,category) for r in db.execute("SELECT * FROM fit_laps WHERE activity_id=? ORDER BY seq",(aid,))]
        activities.append({"ref":f"a{i:04d}","date":row["local_date"],"category":category,
                           "fit_status":row["decoded_status"] if row["decoded_status"] in ("decoded","error") else "pending_or_unavailable",
                           "training_load":_num(row["training_load"]),"aerobic_effect":_num(row["aerobic_effect"]),
                           "anaerobic_effect":_num(row["anaerobic_effect"]),
                           "garmin_reported_zone_s":{k:_num(row[k]) for k in ZONE_KEYS},
                           "sessions":sessions,"laps":laps})
    well=defaultdict(list)
    for r in db.execute("SELECT * FROM wellness_daily WHERE local_date BETWEEN ? AND ? ORDER BY local_date,source,series",
                        (start.isoformat(),end.isoformat())):
        source=r["source"]
        if source not in SOURCES or _date(r["local_date"]) is None:
            continue
        data=json.loads(r["metrics_json"])
        metrics={k:_num(data.get(k)) for k in FIELDS[source]}
        if source=="hrv":
            metrics["hrv_status"]=_enum(data.get("hrv_status"),HRV_STATUSES) if data.get("hrv_status") is not None else None
        well[r["local_date"]].append({"source":source,"series":_series(r["series"]),
             "fetched_date_utc":_date_of_timestamp(r["fetched_utc"]),"metrics":metrics})
    wellness=[{"date":(start+timedelta(days=i)).isoformat(),"sources":well[(start+timedelta(days=i)).isoformat()]}
              for i in range(days)]
    profiles=[]
    for r in db.execute("SELECT s.* FROM hr_zone_snapshots s WHERE s.captured_utc="
                        "(SELECT MAX(t.captured_utc) FROM hr_zone_snapshots t WHERE t.sport=s.sport) ORDER BY s.sport"):
        profiles.append({"captured_date_utc":_date_of_timestamp(r["captured_utc"]),
                         "sport":_enum(r["sport"],SPORTS),"method":_enum(r["method"],METHODS),
                         **{k:_num(r[k]) for k in ("max_hr","resting_hr","threshold_hr",*(f"z{i}_floor" for i in range(1,6)))}})
    last_recovery_run=db.execute("SELECT MAX(run_utc) FROM wellness_fetches").fetchone()[0]
    recovery_chunks=[{"source":r["source"],"status":r["status"],"chunks":r["chunks"]}
                     for r in db.execute("SELECT source,status,COUNT(*) chunks FROM wellness_fetches "
                                         "WHERE run_utc=? GROUP BY source,status",(last_recovery_run,))
                     if r["source"] in SOURCES and r["status"] in STATES]
    coverage={"last_sync_start":_date(meta.get("last_sync_start_date")),
              "last_sync_end":_date(meta.get("last_sync_end_date")),
              "last_sync_status":meta.get("last_sync_status") if meta.get("last_sync_status") in STATES else "unknown",
              "last_import_status":meta.get("last_import_status") if meta.get("last_import_status") in STATES else "unknown",
              "activities_without_date":db.execute("SELECT COUNT(*) FROM activities WHERE local_date IS NULL").fetchone()[0],
              "last_recovery_run_date_utc":_date_of_timestamp(last_recovery_run),
              "last_recovery_run_chunks":recovery_chunks}
    return {"schema_version":EXPORT_VERSION,"hub_version":__version__,"period":{"from":start.isoformat(),"through":end.isoformat(),"days":days},
            "coverage":coverage,"latest_zone_profiles":profiles,"activities":activities,"wellness_daily":wellness,
            "weekly":_weekly(groups,start,end),"trends":_trend(groups,wellness,start,end),
            "semantics":{"historical_zone_bounds_known":False,"zone_seconds_mapping_live_verified":False,
                         "fit_pace_basis":"timer_not_moving","cadence_unit":"fit_cycles_per_min",
                         "aggregation_basis":"single_fit_session_only","raw_samples_included":False,
                         "readiness_or_recovery_time_inferred":False}}


# A small strict schema validator without new dependencies. Every field is allowlisted;
# unknown keys and arbitrary strings are rejected rather than silently exported.
def obj(fields):
    return ("obj",fields)
def arr(item):
    return ("arr",item)
def en(values):
    return ("enum",tuple(values))
def opt(schema):
    return ("opt",schema)

NUM=opt("num")
DAY=opt("date")
COUNT="count"
N={k:NUM for k in SESSION_FIELDS}
SESSION=obj({**N,"timer_pace_s_per_km":NUM})
ZONE=obj({k:NUM for k in ZONE_KEYS})
METRIC=obj({"known_sum":NUM,"known_activities":COUNT,"missing_activities":COUNT})
COMPARE=obj({"paired_activities":COUNT,"timer_s":NUM,"reported_zone_s":NUM,
             "difference_timer_minus_zones_s":opt("signed"),"reported_zone_to_timer_pct":NUM})
GROUP=obj({"group":en(("all","running",*CATEGORIES)),"activities":COUNT,"with_single_fit_session":COUNT,
           "timer_s":METRIC,"distance_m":METRIC,"training_load":METRIC,
           "garmin_reported_zones":obj({"complete_activities":COUNT,"missing_or_partial_activities":COUNT,
                      "seconds":ZONE,"historical_boundaries_known":en((False,)),"timer_comparison":COMPARE})})
WELLNESS_FIELDS={k:NUM for fields in FIELDS.values() for k in fields}
WELLNESS_FIELDS["hrv_status"]=opt(en(HRV_STATUSES))
TREND_METRIC=obj({"source":en(SOURCES),"series":en(SERIES),"metric":en(tuple(WELLNESS_FIELDS)),
                  "known_days":COUNT,"missing_days":COUNT,"mean":NUM,"latest":NUM,"latest_date":"date"})
SCHEMA=obj({
    "schema_version":en((EXPORT_VERSION,)),"hub_version":"version",
    "period":obj({"from":"date","through":"date","days":COUNT}),
    "coverage":obj({"last_sync_start":DAY,"last_sync_end":DAY,"last_sync_status":en(STATES),
                    "last_import_status":en(STATES),"activities_without_date":COUNT,"last_recovery_run_date_utc":DAY,
                    "last_recovery_run_chunks":arr(obj({"source":en(SOURCES),"status":en(STATES),"chunks":COUNT}))}),
    "latest_zone_profiles":arr(obj({"captured_date_utc":DAY,"sport":en(SPORTS),"method":en(METHODS),
                         **{k:NUM for k in ("max_hr","resting_hr","threshold_hr",*(f"z{i}_floor" for i in range(1,6)))}})),
    "activities":arr(obj({"ref":"ref","date":"date","category":en(CATEGORIES),
                         "fit_status":en(("decoded","error","pending_or_unavailable")),
                         "training_load":NUM,"aerobic_effect":NUM,"anaerobic_effect":NUM,
                         "garmin_reported_zone_s":ZONE,"sessions":arr(SESSION),"laps":arr(SESSION)})),
    "wellness_daily":arr(obj({"date":"date","sources":arr(obj({"source":en(SOURCES),"series":en(SERIES),
                        "fetched_date_utc":DAY,"metrics":"wellness"}))})),
    "weekly":arr(obj({"week_start":"date","from":"date","through":"date","groups":arr(GROUP)})),
    "trends":arr(obj({"target_days":COUNT,"actual_days":COUNT,"from":"date","through":"date",
                      "groups":arr(GROUP),"wellness_metrics":arr(TREND_METRIC)})),
    "semantics":obj({"historical_zone_bounds_known":en((False,)),"zone_seconds_mapping_live_verified":en((False,)),
                     "fit_pace_basis":en(("timer_not_moving",)),"cadence_unit":en(("fit_cycles_per_min",)),
                     "aggregation_basis":en(("single_fit_session_only",)),"raw_samples_included":en((False,)),
                     "readiness_or_recovery_time_inferred":en((False,))}),
})


def _check(value,schema):
    if isinstance(schema,tuple):
        kind,content=schema
        if kind=="opt":
            return value is None or _check(value,content)
        if kind=="enum":
            return any(type(value) is type(x) and value==x for x in content)
        if kind=="obj":
            return isinstance(value,dict) and set(value)==set(content) and all(_check(value[k],s) for k,s in content.items())
        if kind=="arr":
            return isinstance(value,list) and all(_check(x,content) for x in value)
    if schema=="wellness":
        return isinstance(value,dict) and set(value)<=set(WELLNESS_FIELDS) and all(_check(v,WELLNESS_FIELDS[k]) for k,v in value.items())
    if schema=="date":
        return _date(value) is not None
    if schema=="version":
        return isinstance(value,str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:a[0-9]+|b[0-9]+|rc[0-9]+)?",value) is not None
    if schema=="ref":
        return isinstance(value,str) and re.fullmatch(r"a[0-9]{4,8}",value) is not None
    if schema=="count":
        return type(value) is int and value>=0
    if schema in ("num","signed"):
        try:
            return type(value) in (int,float) and math.isfinite(value) and (schema=="signed" or value>=0)
        except OverflowError:
            return False
    return False


def validate_export(data):
    if not _check(data,SCHEMA):
        raise PrivateFileError("Eksport niezgodny ze schematem lub zawiera nieznane pola.")
    start=date.fromisoformat(data["period"]["from"])
    end=date.fromisoformat(data["period"]["through"])
    days=data["period"]["days"]
    if not 1<=days<=30 or (end-start).days+1!=days:
        raise PrivateFileError("Niepoprawny zakres eksportu.")
    expected=[(start+timedelta(days=i)).isoformat() for i in range(days)]
    if [r["date"] for r in data["wellness_daily"]]!=expected:
        raise PrivateFileError("Brak pełnego kalendarza wellness w eksporcie.")
    refs=[r["ref"] for r in data["activities"]]
    if len(set(refs))!=len(refs) or any(r["date"] not in expected for r in data["activities"]):
        raise PrivateFileError("Niepoprawne referencje lub daty aktywności.")
    for day in data["wellness_daily"]:
        for row in day["sources"]:
            keys=set(FIELDS[row["source"]])|({"hrv_status"} if row["source"]=="hrv" else set())
            if set(row["metrics"])!=keys:
                raise PrivateFileError("Niezgodne pola źródła wellness.")
    return {"status":"valid","schema_version":EXPORT_VERSION,"days":days,
            "activities":len(refs),"wellness_days_with_records":sum(bool(r["sources"]) for r in data["wellness_daily"]),
            "sessions":sum(len(r["sessions"]) for r in data["activities"]),
            "laps":sum(len(r["laps"]) for r in data["activities"])}


def export_chatgpt(store,days=30,end=None):
    if not 1<=days<=30:
        raise ValueError("invalid_days")
    end=end or today_local()
    with store.locked(),connection(store,create=False) as db:
        data=_build(db,days,end)
        result=validate_export(data)
        encoded=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False).encode("utf-8")
        if len(encoded)>MAX_EXPORT_BYTES:
            raise PrivateFileError("Eksport przekracza limit rozmiaru; wybierz krótszy okres.")
        path=store.root/"exports"/EXPORT_NAME
        write_json(path,data)
        return {**result,"path":str(path),"bytes":path.stat().st_size}


def validate_saved(store):
    with store.locked():
        path=store.root/"exports"/EXPORT_NAME
        private_dir(path.parent)
        data=json.loads(read_private(path,MAX_EXPORT_BYTES))
        return validate_export(data)
