"""Private, rebuildable SQLite projection of the local raw activity store."""
from __future__ import annotations

from contextlib import contextmanager, closing
from datetime import datetime, timezone
import math
import os
import sqlite3

from .activities import activity_id, local_day, type_key
from .activity_store import ActivityStore, FitError, read_private, sha256, MAX_METADATA_BYTES
from .classification import classify_with_rules, load_rules, read_local_record
from .private_files import PrivateFileError, private_open
from .fit_schema import MIGRATION_2
from .analytics_schema import MIGRATION_3
from .recovery_schema import MIGRATION_4
from .training_schema import MIGRATION_5
from .zone_schema import MIGRATION_6
from .training_summary_schema import MIGRATION_7, refresh_training_summary

DB_NAME = "training.sqlite3"
SCHEMA_VERSION = 7

# Source fields are the observed REST summary contract. Unit assumptions
# (Garmin distance in metres, durations in seconds) await live comparison.
METRICS = {
    "distance_m": "distance", "duration_s": "duration",
    "elapsed_s": "elapsedDuration", "moving_s": "movingDuration",
    "average_hr_bpm": "averageHR", "max_hr_bpm": "maxHR",
    "training_load": "activityTrainingLoad",
    "aerobic_effect": "aerobicTrainingEffect",
    "anaerobic_effect": "anaerobicTrainingEffect",
}
COLUMNS = (
    "activity_id", "local_date", "start_utc", "activity_name", "garmin_type",
    "category", "classification_source", "detail_status", "fit_status",
    "fit_count", *METRICS, "fit_cache_sha",
)


@contextmanager
def connection(store: ActivityStore, *, create: bool = True):
    """Call under the same store lock as sync/reclassify."""
    store.prepare()
    path = store.root / DB_NAME
    try:
        fd = private_open(path, os.O_RDWR | (os.O_CREAT if create else 0))
        os.close(fd)
    except FileNotFoundError:
        raise PrivateFileError("Brak bazy SQLite. Uruchom db import.") from None
    # SQLite uses sidecars; reject unsafe pre-existing files.
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            fd = private_open(store.root / (DB_NAME + suffix), os.O_RDONLY)
            os.close(fd)
        except FileNotFoundError:
            pass
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and create:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone():
                raise PrivateFileError("Nieznany schemat bazy SQLite.")
            # Single atomic schema migration; later migrations increment user_version.
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE activities (
                    activity_id TEXT PRIMARY KEY NOT NULL,
                    local_date TEXT, start_utc TEXT,
                    activity_name TEXT, garmin_type TEXT,
                    category TEXT NOT NULL, classification_source TEXT NOT NULL,
                    detail_status TEXT NOT NULL, fit_status TEXT NOT NULL,
                    fit_count INTEGER NOT NULL,
                    distance_m REAL, duration_s REAL, elapsed_s REAL, moving_s REAL,
                    average_hr_bpm REAL, max_hr_bpm REAL, training_load REAL,
                    aerobic_effect REAL, anaerobic_effect REAL
                );
                CREATE INDEX activities_date_category ON activities(local_date, category);
                CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                PRAGMA user_version = 1;
                COMMIT;
            """)
            version = 1
        if version == 1:
            db.executescript(MIGRATION_2)
            version = 2
        if version == 2:
            db.executescript(MIGRATION_3)
            version = 3
        if version == 3:
            db.executescript(MIGRATION_4)
            version = 4
        if version == 4:
            db.executescript(MIGRATION_5)
            version = 5
        if version == 5:
            db.executescript(MIGRATION_6)
            version = 6
        if version == 6:
            db.executescript(MIGRATION_7)
            version = 7
        if version != SCHEMA_VERSION:
            raise PrivateFileError("Nieobsługiwana wersja schematu SQLite; baza nie została zmieniona.")
        yield db


def _number(value):
    if type(value) not in (int, float):
        return None
    try:
        return float(value) if math.isfinite(value) and value >= 0 else None
    except OverflowError:
        return None


def _utc(value):
    if not isinstance(value, str) or len(value) < 19:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)  # startTimeGMT
        return parsed.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        return None


def _text(value):
    return value if isinstance(value, str) else None


def _row(store, aid, index_record, rules, summary):
    detail = None
    detail_status = index_record.get("detail_status", "cached_unverified")
    if detail_status in ("ok", "cached_unverified"):
        try:
            detail = read_local_record(store, aid, "detail.json")
        except PrivateFileError:
            detail_status = "missing_or_invalid"
    category = classify_with_rules(summary, detail, rules)
    fit_count = store.cached_fit_count(aid)
    day = local_day(summary)
    fit_status = index_record.get("fit_status", "missing_or_invalid")
    if fit_count:
        fit_status = "cached_valid"
    elif fit_status in ("cached", "downloaded"):
        fit_status = "missing_or_invalid"
    return (
        aid, day.isoformat() if day else None, _utc(summary.get("startTimeGMT")),
        _text(summary.get("activityName")), type_key(summary, "activityType") or None,
        category.category, category.source, detail_status,
        fit_status,
        fit_count or 0, *(_number(summary.get(source)) for source in METRICS.values()),
        sha256(read_private(store.activity_dir(aid) / "fit-manifest.json", MAX_METADATA_BYTES))
        if fit_count else None,
    )


def import_locked(store: ActivityStore, snapshot: dict | None = None) -> dict:
    """Import every cached activity, retaining older DB rows and never deleting raw files."""
    if snapshot is None:
        # Missing index is recoverable (e.g. interrupted first sync); a corrupt
        # index is not silently ignored because its freshness evidence matters.
        snapshot = store.load_index() if (store.root / "last-sync-index.json").exists() else {"activities": []}
    latest = {x["activity_id"]: x for x in snapshot["activities"]}
    rules = load_rules(store)
    scanned = imported = invalid = 0
    seen = set()
    sql = (
        "INSERT INTO activities (" + ",".join(COLUMNS) + ") VALUES (" +
        ",".join("?" for _ in COLUMNS) + ") ON CONFLICT(activity_id) DO UPDATE SET " +
        ",".join(f"{col}=excluded.{col}" for col in COLUMNS[1:])
    )
    with connection(store) as db, db:
        for folder in sorted((store.root / "activities").iterdir()):
            aid = folder.name
            if activity_id(aid) != aid:
                continue
            scanned += 1
            seen.add(aid)
            if folder.is_symlink() or not folder.is_dir():
                invalid += 1
                continue
            try:
                summary = read_local_record(store, aid, "summary.json")
                row = _row(store, aid, latest.get(aid, {}), rules, summary)
            except (PrivateFileError, FitError):
                invalid += 1
                continue
            db.execute(sql, row)
            db.execute("INSERT OR REPLACE INTO activity_hr_zones VALUES (?,?,?,?,?,?)",
                       (aid, *(_number(summary.get(f"hrTimeInZone_{i}")) for i in range(1, 6))))
            # Never expose decoded values for a changed/invalid FIT cache.
            db.execute("DELETE FROM fit_imports WHERE activity_id=? AND cache_sha IS NOT ?", (aid, row[-1]))
            imported += 1
        invalid += len(set(latest) - seen)
        refresh_training_summary(db)
        evidence = snapshot.get("report", {})
        for key in ("start_date", "end_date", "status", "generated_utc"):
            value = evidence.get(key)
            if isinstance(value, str):
                db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?)", ("last_sync_" + key, value))
        db.execute("INSERT OR REPLACE INTO metadata VALUES ('last_import_utc', ?)",
                   (datetime.now(timezone.utc).isoformat(),))
        db.execute("INSERT OR REPLACE INTO metadata VALUES ('last_import_status', ?)",
                   ("partial" if invalid else "complete",))
        total = db.execute("SELECT COUNT(*) FROM activities").fetchone()[0]
    return {"schema_version": SCHEMA_VERSION, "status": "partial" if invalid else "complete",
            "scanned": scanned, "imported": imported, "invalid": invalid, "total": total}


def import_cache(store: ActivityStore) -> dict:
    with store.locked():
        return import_locked(store)


def database_status(store: ActivityStore) -> dict:
    with store.locked(), connection(store, create=False) as db:
        row = db.execute("SELECT COUNT(*) AS total, MIN(local_date) AS start_date, "
                         "MAX(local_date) AS end_date, SUM(fit_count > 0) AS with_fit, "
                         "SUM(local_date IS NULL) AS missing_date FROM activities").fetchone()
        result = dict(row)
        result["with_fit"] = result["with_fit"] or 0
        result["missing_date"] = result["missing_date"] or 0
        result["schema_version"] = SCHEMA_VERSION
        result["classification"] = dict(db.execute(
            "SELECT category, COUNT(*) FROM activities GROUP BY category ORDER BY category").fetchall())
        result["metadata"] = dict(db.execute("SELECT key, value FROM metadata").fetchall())
        return result
