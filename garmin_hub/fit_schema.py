"""Schema v2: decoded, GPS-free FIT projection. Raw files remain authoritative."""

MIGRATION_2 = """
BEGIN IMMEDIATE;
ALTER TABLE activities ADD COLUMN fit_cache_sha TEXT;
CREATE TABLE fit_imports (
    activity_id TEXT PRIMARY KEY NOT NULL REFERENCES activities(activity_id) ON DELETE CASCADE,
    cache_sha TEXT, decoder_version TEXT NOT NULL, status TEXT NOT NULL, reason TEXT
);
CREATE TABLE fit_sessions (
    activity_id TEXT NOT NULL REFERENCES fit_imports(activity_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, start_utc TEXT, end_utc TEXT, sport TEXT, sub_sport TEXT,
    timer_s REAL, elapsed_s REAL, distance_m REAL, average_hr_bpm REAL, max_hr_bpm REAL,
    average_speed_mps REAL, max_speed_mps REAL, average_cadence_rpm REAL,
    average_power_w REAL, vertical_oscillation_mm REAL, ground_contact_ms REAL,
    step_length_mm REAL, vertical_ratio_pct REAL,
    PRIMARY KEY (activity_id, seq)
);
CREATE TABLE fit_laps (
    activity_id TEXT NOT NULL REFERENCES fit_imports(activity_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, start_utc TEXT, end_utc TEXT, sport TEXT, sub_sport TEXT,
    timer_s REAL, elapsed_s REAL, distance_m REAL, average_hr_bpm REAL, max_hr_bpm REAL,
    average_speed_mps REAL, max_speed_mps REAL, average_cadence_rpm REAL,
    average_power_w REAL, vertical_oscillation_mm REAL, ground_contact_ms REAL,
    step_length_mm REAL, vertical_ratio_pct REAL,
    PRIMARY KEY (activity_id, seq)
);
CREATE TABLE fit_records (
    activity_id TEXT NOT NULL REFERENCES fit_imports(activity_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, timestamp_utc TEXT, distance_m REAL, speed_mps REAL, hr_bpm REAL,
    cadence_rpm REAL, power_w REAL, vertical_oscillation_mm REAL, ground_contact_ms REAL,
    step_length_mm REAL, vertical_ratio_pct REAL,
    PRIMARY KEY (activity_id, seq)
);
CREATE TABLE fit_events (
    activity_id TEXT NOT NULL REFERENCES fit_imports(activity_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL, timestamp_utc TEXT, event TEXT, event_type TEXT,
    PRIMARY KEY (activity_id, seq)
);
PRAGMA user_version=2;
COMMIT;
"""
