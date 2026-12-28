"""Schema v3: Garmin-reported zone totals and dated configuration snapshots."""

MIGRATION_3 = """
BEGIN IMMEDIATE;
CREATE TABLE activity_hr_zones (
    activity_id TEXT PRIMARY KEY NOT NULL REFERENCES activities(activity_id) ON DELETE CASCADE,
    z1_s REAL, z2_s REAL, z3_s REAL, z4_s REAL, z5_s REAL
);
CREATE TABLE hr_zone_snapshots (
    captured_utc TEXT NOT NULL, sport TEXT NOT NULL, method TEXT,
    max_hr REAL, resting_hr REAL, threshold_hr REAL,
    z1_floor REAL NOT NULL, z2_floor REAL NOT NULL, z3_floor REAL NOT NULL,
    z4_floor REAL NOT NULL, z5_floor REAL NOT NULL,
    PRIMARY KEY (captured_utc, sport)
);
PRAGMA user_version=3;
COMMIT;
"""
