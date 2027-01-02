"""Schema v6: zone configuration observation metadata (no rows removed or rewritten)."""

MIGRATION_6 = """
BEGIN IMMEDIATE;
ALTER TABLE hr_zone_snapshots ADD COLUMN first_seen_utc TEXT;
ALTER TABLE hr_zone_snapshots ADD COLUMN last_seen_utc TEXT;
ALTER TABLE hr_zone_snapshots ADD COLUMN observations INTEGER NOT NULL DEFAULT 1 CHECK(observations >= 1);
UPDATE hr_zone_snapshots SET first_seen_utc = captured_utc, last_seen_utc = captured_utc;
CREATE INDEX hr_zone_snapshots_sport_time ON hr_zone_snapshots(sport, captured_utc);
PRAGMA user_version=6;
COMMIT;
"""
