"""WEB-025: recovery dashboard on synthetic wellness rows (no Garmin access, no real data)."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import connection
from garmin_hub.recovery_dashboard import recovery_dashboard

END = date(2026, 1, 11)


class RecoveryDashboardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = ActivityStore(Path(self._tmp.name) / "data")
        with connection(self.store) as db, db:
            pass  # create the database; an absent one is a PrivateFileError (503)

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, source, day, series, metrics):
        with connection(self.store) as db, db:
            db.execute("INSERT OR REPLACE INTO wellness_daily (source,local_date,series,fetched_utc,metrics_json) "
                       "VALUES (?,?,?,?,?)", (source, day, series, "2026-01-12T00:00:00+00:00", json.dumps(metrics)))

    def metric(self, report, key, series=None):
        return next(m for m in report["metrics"] if m["key"] == key and (series is None or m["series"] == series))

    def test_mean_uses_known_days_only(self):
        self.put("hrv", "2026-01-05", "daily", {"hrv_night_ms": 50.0, "hrv_weekly_ms": None})
        self.put("hrv", "2026-01-06", "daily", {"hrv_night_ms": None, "hrv_weekly_ms": None})
        self.put("hrv", "2026-01-07", "daily", {"hrv_night_ms": 60.0, "hrv_weekly_ms": None})
        self.put("hrv", "2026-01-11", "daily", {"hrv_night_ms": 70.0, "hrv_weekly_ms": None})
        report = recovery_dashboard(self.store, days=7, end=END)
        hrv = self.metric(report, "hrv_night_ms")
        self.assertEqual(hrv["known_days"], 3)
        self.assertEqual(hrv["missing_days"], 4)
        self.assertEqual(hrv["mean"], 60.0)
        self.assertEqual(hrv["latest"], 70.0)
        self.assertEqual(hrv["latest_date"], "2026-01-11")
        self.assertEqual(hrv["source"], "hrv")
        self.assertEqual(hrv["field"], "hrv_night_ms")

    def test_missing_day_is_null_not_zero(self):
        self.put("sleep", "2026-01-10", "daily", {"sleep_s": 25200.0})
        report = recovery_dashboard(self.store, days=7, end=END)
        by_day = {row["date"]: row["values"] for row in report["daily"]}
        self.assertIsNone(by_day["2026-01-09"]["sleep_s"])
        self.assertEqual(by_day["2026-01-10"]["sleep_s"], 25200.0)
        self.assertEqual(len(report["daily"]), 7)

    def test_window_size_changes_coverage(self):
        self.put("body_battery", "2026-01-01", "daily", {"charged": 80.0, "drained": None})
        self.put("body_battery", "2026-01-11", "daily", {"charged": 40.0, "drained": None})
        week = self.metric(recovery_dashboard(self.store, days=7, end=END), "body_battery_charged")
        month = self.metric(recovery_dashboard(self.store, days=30, end=END), "body_battery_charged")
        self.assertEqual((week["known_days"], week["mean"]), (1, 40.0))
        self.assertEqual((month["known_days"], month["mean"]), (2, 60.0))

    def test_vo2max_channels_are_not_mixed(self):
        self.put("vo2max", "2026-01-10", "generic:RUNNING", {"vo2max_precise": 52.0})
        self.put("vo2max", "2026-01-11", "cycling:CYCLING", {"vo2max_precise": 45.0})
        report = recovery_dashboard(self.store, days=7, end=END)
        running = self.metric(report, "vo2max_precise", "generic:RUNNING")
        cycling = self.metric(report, "vo2max_precise", "cycling:CYCLING")
        self.assertEqual((running["known_days"], running["mean"]), (1, 52.0))
        self.assertEqual((cycling["known_days"], cycling["mean"]), (1, 45.0))
        self.assertEqual({p["series"] for p in report["vo2max_points"]}, {"generic:RUNNING", "cycling:CYCLING"})

    def test_hrv_baseline_is_a_source_field_not_a_judgement(self):
        self.put("hrv", "2026-01-11", "daily", {"baseline_low_ms": 48.0, "baseline_upper_ms": 62.0})
        report = recovery_dashboard(self.store, days=7, end=END)
        self.assertEqual(self.metric(report, "hrv_baseline_low_ms")["latest"], 48.0)
        # no computed index in the output: only Garmin field keys, never readiness/score-like names
        keys = set(report) | {k for m in report["metrics"] for k in m} | {k for row in report["daily"] for k in row["values"]}
        self.assertFalse({k for k in keys if "readiness" in k or "gotow" in k or "index" in k})

    def test_last_sync_is_reported(self):
        with connection(self.store) as db, db:
            db.execute("INSERT INTO wellness_fetches (run_utc,source,start_date,end_date,status,records,invalid,reason) "
                       "VALUES (?,?,?,?,?,?,?,?)",
                       ("2026-01-12T06:00:00+00:00", "hrv", "2026-01-05", "2026-01-11", "complete", 7, 0, None))
        report = recovery_dashboard(self.store, days=7, end=END)
        self.assertEqual(report["last_sync_utc"], "2026-01-12T06:00:00+00:00")
        self.assertEqual(report["last_sync_chunks"], [{"source": "hrv", "status": "complete", "chunks": 1}])

    def test_empty_database(self):
        report = recovery_dashboard(self.store, days=7, end=END)
        self.assertIsNone(self.metric(report, "hrv_night_ms")["mean"])
        self.assertEqual(self.metric(report, "hrv_night_ms")["known_days"], 0)
        self.assertTrue(all(v is None for row in report["daily"] for v in row["values"].values()))
        self.assertEqual(report["vo2max_points"], [])

    def test_invalid_days(self):
        for days in (0, 31):
            with self.assertRaises(ValueError):
                recovery_dashboard(self.store, days=days, end=END)


if __name__ == "__main__":
    unittest.main()
