"""Schema v7: deterministic monthly training summary (history outside the export window).

Rows are derived only from the local activities projection and are rebuilt on every
import (sync and db import). ``method`` names the producer, so a model-generated
summary can be stored later next to ``deterministic_v1`` without a schema change.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import json

SUMMARY_METHOD = "deterministic_v1"
SUMMARY_METHODS = (SUMMARY_METHOD,)
SUMMARY_KEY = "training_summary_utc"

MIGRATION_7 = """
BEGIN IMMEDIATE;
CREATE TABLE training_summary (
    method TEXT NOT NULL CHECK(method IN ('deterministic_v1')),
    period TEXT NOT NULL CHECK(length(period) = 7),
    activities INTEGER NOT NULL CHECK(activities >= 0),
    categories_json TEXT NOT NULL,
    duration_s REAL, duration_known INTEGER NOT NULL CHECK(duration_known >= 0),
    distance_m REAL, distance_known INTEGER NOT NULL CHECK(distance_known >= 0),
    training_load REAL, training_load_known INTEGER NOT NULL CHECK(training_load_known >= 0),
    updated_utc TEXT NOT NULL,
    PRIMARY KEY(method, period)
);
PRAGMA user_version=7;
COMMIT;
"""


def _sum(values):
    known = [v for v in values if v is not None]
    return (round(sum(known), 3) if known else None), len(known)


def refresh_training_summary(db, method: str = SUMMARY_METHOD) -> int:
    """Rebuild the monthly rows from ``activities``. Call inside the caller's transaction."""
    if method not in SUMMARY_METHODS:
        raise ValueError("unknown_summary_method")
    buckets: dict[str, list] = {}
    for row in db.execute("SELECT local_date,category,duration_s,distance_m,training_load "
                          "FROM activities WHERE local_date IS NOT NULL"):
        try:
            period = date.fromisoformat(row["local_date"]).isoformat()[:7]
        except (TypeError, ValueError):
            continue
        buckets.setdefault(period, []).append(row)
    stamp = datetime.now(timezone.utc).isoformat()
    db.execute("DELETE FROM training_summary WHERE method=?", (method,))
    for period in sorted(buckets):
        rows = buckets[period]
        categories: dict[str, int] = {}
        for row in rows:
            category = row["category"] or "unknown"
            categories[category] = categories.get(category, 0) + 1
        duration, duration_known = _sum([r["duration_s"] for r in rows])
        distance, distance_known = _sum([r["distance_m"] for r in rows])
        load, load_known = _sum([r["training_load"] for r in rows])
        db.execute("INSERT INTO training_summary VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (method, period, len(rows), json.dumps(dict(sorted(categories.items())), ensure_ascii=False),
                    duration, duration_known, distance, distance_known, load, load_known, stamp))
    db.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES (?,?)", (SUMMARY_KEY, stamp))
    return len(buckets)


def read_training_summary(db, before: str, method: str = SUMMARY_METHOD, limit: int = 24) -> list[dict]:
    """Complete months strictly before ``before`` (YYYY-MM), newest ``limit`` kept, oldest first."""
    rows = db.execute("SELECT * FROM training_summary WHERE method=? AND period<? "
                      "ORDER BY period DESC LIMIT ?", (method, before, limit)).fetchall()
    return [dict(row) for row in reversed(rows)]
