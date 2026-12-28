"""Schema v4: source/date wellness projections and fetch history."""
MIGRATION_4 = """
BEGIN IMMEDIATE;
CREATE TABLE wellness_daily (
    source TEXT NOT NULL, local_date TEXT NOT NULL, series TEXT NOT NULL,
    fetched_utc TEXT NOT NULL, metrics_json TEXT NOT NULL,
    PRIMARY KEY (source,local_date,series)
);
CREATE INDEX wellness_date_idx ON wellness_daily(local_date);
CREATE TABLE wellness_fetches (
    run_utc TEXT NOT NULL, source TEXT NOT NULL, start_date TEXT NOT NULL,
    end_date TEXT NOT NULL, status TEXT NOT NULL, records INTEGER NOT NULL,
    invalid INTEGER NOT NULL, reason TEXT,
    PRIMARY KEY (run_utc,source,start_date)
);
PRAGMA user_version=4;
COMMIT;
"""
