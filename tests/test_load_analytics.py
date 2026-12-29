"""WEB-022: rolling 7/28-day load, weekly series and acute:chronic ratio on hand-computed synthetic fixtures."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import connection
from garmin_hub.load_analytics import load_report

END = date(2026, 1, 11)  # Sunday; the ISO week is 2026-01-05 .. 2026-01-11.
COMPLETE = {"last_sync_status": "complete", "last_import_status": "complete",
            "last_sync_start_date": "2025-12-01", "last_sync_end_date": "2026-01-11"}


def base_activities(walking_load=10.0):
    # (id, local_date, category, training_load, FIT sessions as [(timer_s, distance_m)])
    return [
        ("a1", "2026-01-11", "running_outdoor", 50.0, [(3000.0, 9000.0)]),
        ("a2", "2026-01-10", "crossfit", 40.0, []),
        ("a3", "2026-01-08", "running_treadmill", 30.0, [(1000.0, 2000.0), (500.0, 1000.0)]),
        ("a4", "2026-01-05", "walking", walking_load, []),
        ("a5", "2025-12-20", "running_outdoor", 100.0, []),   # inside 28-day window only
        ("a6", "2025-12-10", "running_outdoor", 200.0, []),   # outside the 28-day window
    ]


class LoadAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = ActivityStore(Path(self._tmp.name) / "data")

    def tearDown(self):
        self._tmp.cleanup()

    def seed(self, activities, metadata=COMPLETE):
        with connection(self.store) as db, db:
            for aid, day, category, load, sessions in activities:
                db.execute("INSERT INTO activities (activity_id,local_date,category,classification_source,"
                           "detail_status,fit_status,fit_count,training_load) VALUES (?,?,?,?,?,?,?,?)",
                           (aid, day, category, "test", "ok", "ok" if sessions else "unavailable",
                            len(sessions), load))
                if sessions:
                    db.execute("INSERT INTO fit_imports (activity_id,cache_sha,decoder_version,status) "
                               "VALUES (?,?,?,?)", (aid, "sha", "1", "decoded"))
                    for seq, (timer, dist) in enumerate(sessions, 1):
                        db.execute("INSERT INTO fit_sessions (activity_id,seq,timer_s,distance_m) VALUES (?,?,?,?)",
                                   (aid, seq, timer, dist))
            for key, value in metadata.items():
                db.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, value))

    def test_ratio_matches_hand_computed_fixture(self):
        self.seed(base_activities())
        latest = load_report(self.store, weeks=2, end=END)["latest"]["groups"]

        # all: acute 7d = 50+40+30+10 = 130 -> 130/7; chronic 28d = 130+100 = 230 -> 230/28
        self.assertEqual(latest["all"]["acute_7d"]["training_load"]["known_sum"], 130.0)
        self.assertEqual(latest["all"]["chronic_28d"]["training_load"]["known_sum"], 230.0)
        self.assertEqual(latest["all"]["ratio"], round((130 / 7) / (230 / 28), 3))
        self.assertEqual(latest["all"]["ratio_status"], "ok")

        # running: acute = 50+30 = 80; chronic = 80+100 = 180
        self.assertEqual(latest["running"]["ratio"], round((80 / 7) / (180 / 28), 3))

    def test_missing_load_is_not_zero_and_blocks_ratio(self):
        self.seed(base_activities(walking_load=None))
        report = load_report(self.store, weeks=2, end=END)
        latest = report["latest"]["groups"]["all"]
        self.assertIsNone(latest["ratio"])
        self.assertEqual(latest["ratio_status"], "missing_training_load")
        week = report["weekly"][-1]["groups"]["all"]
        self.assertEqual(week["training_load"]["known_sum"], 120.0)
        self.assertEqual(week["training_load"]["missing_activities"], 1)

    def test_incomplete_sync_window_blocks_ratio_and_marks_week(self):
        self.seed(base_activities(), metadata={**COMPLETE, "last_sync_start_date": "2026-01-06"})
        report = load_report(self.store, weeks=2, end=END)
        self.assertEqual(report["latest"]["groups"]["all"]["ratio_status"], "incomplete_window")
        self.assertIsNone(report["latest"]["groups"]["all"]["ratio"])
        self.assertFalse(report["weekly"][-1]["window_complete"])

    def test_no_recorded_chronic_load_gives_no_ratio(self):
        zeros = [(aid, day, cat, 0.0, s) for aid, day, cat, _, s in base_activities()]
        self.seed(zeros)
        latest = load_report(self.store, weeks=2, end=END)["latest"]["groups"]["all"]
        self.assertIsNone(latest["ratio"])
        self.assertEqual(latest["ratio_status"], "no_load_in_chronic_window")

    def test_single_session_rule_for_time_and_distance(self):
        self.seed(base_activities())
        week = load_report(self.store, weeks=2, end=END)["weekly"][-1]["groups"]["all"]
        # Only a1 has exactly one FIT session; a3 (two sessions) and no-FIT activities are missing.
        self.assertEqual(week["timer_s"]["known_sum"], 3000.0)
        self.assertEqual(week["timer_s"]["missing_activities"], 3)
        self.assertEqual(week["distance_m"]["known_sum"], 9000.0)

    def test_sport_groups_and_unknown_categories(self):
        self.seed([
            ("b1", "2026-01-11", "running_treadmill", 10.0, []),
            ("b2", "2026-01-10", "strength_training", 20.0, []),
            ("b3", "2026-01-09", "unknown", 30.0, []),
            ("b4", "2026-01-08", "cardio", 40.0, []),
        ])
        week = load_report(self.store, weeks=1, end=END)["weekly"][0]["groups"]
        self.assertEqual(week["running"]["activities"], 1)
        self.assertEqual(week["crossfit"]["activities"], 0)
        self.assertEqual(week["other"]["activities"], 3)  # strength, unknown and cardio
        self.assertEqual(week["all"]["activities"], 4)

    def test_weekly_series_covers_monday_to_sunday(self):
        self.seed(base_activities())
        weeks = load_report(self.store, weeks=2, end=END)["weekly"]
        self.assertEqual([w["week_start"] for w in weeks], ["2025-12-29", "2026-01-05"])
        self.assertEqual([w["week_end"] for w in weeks], ["2026-01-04", "2026-01-11"])

    def test_empty_database_reports_no_values_not_zeros(self):
        self.seed([])
        report = load_report(self.store, weeks=1, end=END)
        latest = report["latest"]["groups"]["all"]
        self.assertIsNone(latest["ratio"])
        self.assertIsNone(latest["acute_7d"]["training_load"]["known_sum"])
        self.assertEqual(latest["acute_7d"]["activities"], 0)

    def test_invalid_weeks_rejected(self):
        with self.assertRaises(ValueError):
            load_report(self.store, weeks=0, end=END)


if __name__ == "__main__":
    unittest.main()
