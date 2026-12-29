"""Schema v5: private athlete profile, goals, plans, workouts and feedback."""

MIGRATION_5 = """
BEGIN IMMEDIATE;
CREATE TABLE athlete_profile (
    profile_id INTEGER PRIMARY KEY CHECK(profile_id = 1),
    profile_json TEXT NOT NULL,
    updated_utc TEXT NOT NULL
);
CREATE TABLE training_goals (
    goal_id TEXT PRIMARY KEY NOT NULL,
    goal_type TEXT NOT NULL,
    event_name TEXT NOT NULL,
    event_date TEXT NOT NULL,
    distance_m REAL,
    target_time_s INTEGER,
    priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 5),
    status TEXT NOT NULL CHECK(status IN ('active', 'archived')),
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0, 1)),
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    CHECK(distance_m IS NULL OR distance_m > 0),
    CHECK(target_time_s IS NULL OR target_time_s > 0)
);
CREATE UNIQUE INDEX one_primary_active_goal ON training_goals(is_primary)
    WHERE is_primary = 1 AND status = 'active';
CREATE INDEX training_goals_date ON training_goals(status, event_date, priority);
CREATE TABLE training_plans (
    plan_id TEXT PRIMARY KEY NOT NULL,
    goal_id TEXT NOT NULL REFERENCES training_goals(goal_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft', 'active', 'archived')),
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL
);
CREATE INDEX training_plans_goal ON training_plans(goal_id, status, updated_utc);
CREATE TABLE training_cycles (
    cycle_id TEXT PRIMARY KEY NOT NULL,
    plan_id TEXT NOT NULL REFERENCES training_plans(plan_id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES training_cycles(cycle_id) ON DELETE CASCADE,
    cycle_type TEXT NOT NULL CHECK(cycle_type IN ('macro', 'phase', 'meso', 'micro')),
    title TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    CHECK(start_date <= end_date)
);
CREATE INDEX training_cycles_plan_dates ON training_cycles(plan_id, start_date, end_date);
CREATE TABLE planned_workouts (
    workout_id TEXT PRIMARY KEY NOT NULL,
    plan_id TEXT NOT NULL REFERENCES training_plans(plan_id) ON DELETE CASCADE,
    cycle_id TEXT REFERENCES training_cycles(cycle_id) ON DELETE SET NULL,
    local_date TEXT NOT NULL,
    sport TEXT NOT NULL CHECK(sport IN ('running', 'crossfit', 'walking', 'strength', 'rest', 'other')),
    name TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('planned', 'skipped')),
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL
);
CREATE INDEX planned_workouts_date ON planned_workouts(local_date, status);
CREATE TABLE planned_workout_matches (
    workout_id TEXT PRIMARY KEY NOT NULL REFERENCES planned_workouts(workout_id) ON DELETE CASCADE,
    activity_id TEXT NOT NULL UNIQUE REFERENCES activities(activity_id) ON DELETE CASCADE,
    match_type TEXT NOT NULL CHECK(match_type = 'manual'),
    created_utc TEXT NOT NULL
);
CREATE TABLE training_feedback (
    activity_id TEXT PRIMARY KEY NOT NULL REFERENCES activities(activity_id) ON DELETE CASCADE,
    local_date TEXT,
    rpe INTEGER CHECK(rpe IS NULL OR rpe BETWEEN 1 AND 10),
    mood TEXT CHECK(mood IS NULL OR mood IN ('great', 'good', 'neutral', 'tired', 'poor')),
    fatigue INTEGER CHECK(fatigue IS NULL OR fatigue BETWEEN 0 AND 10),
    pain INTEGER CHECK(pain IS NULL OR pain BETWEEN 0 AND 10),
    notes TEXT NOT NULL DEFAULT '',
    updated_utc TEXT NOT NULL
);
CREATE INDEX training_feedback_date ON training_feedback(local_date);
PRAGMA user_version=5;
COMMIT;
"""
