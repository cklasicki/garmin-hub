"""WEB-023: running efficiency on hand-computed synthetic fixtures (no real activity data)."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import connection
from garmin_hub.running_efficiency import efficiency_report

END = date(2026, 1, 11)  # Sunday; ISO week 2026-01-05 .. 2026-01-11.
COMPLETE = {"last_sync_status": "complete", "last_import_status": "complete",
            "last_sync_start_date": "2025-11-01", "last_sync_end_date": "2026-01-11"}


def run(aid, day, category, distance, moving, hr, sessions=1):
    # sessions: number of FIT sessions stored for the activity (0 = no FIT)
    return {"aid": aid, "day": day, "category": category, "distance": distance,
            "moving": moving, "hr": hr, "sessions": sessions}


class RunningEfficiencyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = ActivityStore(Path(self._tmp.name) / "data")

    def tearDown(self):
        self._tmp.cleanup()

    def seed(self, runs, metadata=COMPLETE):
        with connection(self.store) as db, db:
            for r in runs:
                db.execute("INSERT INTO activities (activity_id,local_date,category,classification_source,"
                           "detail_status,fit_status,fit_count,distance_m,moving_s,average_hr_bpm) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (r["aid"], r["day"], r["category"], "test", "ok", "ok" if r["sessions"] else "unavailable",
                            r["sessions"], r["distance"], r["moving"], r["hr"]))
                for seq in range(1, r["sessions"] + 1):
                    db.execute("INSERT OR IGNORE INTO fit_imports (activity_id,cache_sha,decoder_version,status) "
                               "VALUES (?,?,?,?)", (r["aid"], "sha", "1", "decoded"))
                    db.execute("INSERT INTO fit_sessions (activity_id,seq,timer_s,distance_m) VALUES (?,?,?,?)",
                               (r["aid"], seq, r["moving"], r["distance"]))
            for key, value in metadata.items():
                db.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, value))

    def by_id(self, report):
        return {s["activity_id"]: s for s in report["sessions"]}

    def test_efficiency_and_speed_units(self):
        # 10 000 m in 3 000 s = 3.333 m/s = 12 km/h = 300 s/km; HR 150 -> EF = 200 m/min / 150 bpm
        self.seed([run("a1", "2026-01-11", "running_outdoor", 10000.0, 3000.0, 150.0)])
        session = self.by_id(efficiency_report(self.store, weeks=2, end=END))["a1"]
        self.assertTrue(session["included"])
        self.assertIsNone(session["exclusion_reason"])
        self.assertEqual(session["speed_kmh"], 12.0)
        self.assertEqual(session["pace_s_per_km"], 300.0)
        self.assertEqual(session["efficiency"], round(200 / 150, 3))

    def test_categories_stay_apart_and_all_summarises_them(self):
        self.seed([
            run("out", "2026-01-11", "running_outdoor", 10000.0, 3000.0, 150.0),   # EF 1.333
            run("tre", "2026-01-08", "running_treadmill", 8000.0, 2400.0, 140.0),  # EF 1.429
            run("unk", "2026-01-07", "running_unspecified", 8000.0, 2400.0, 140.0),
        ])
        report = efficiency_report(self.store, weeks=2, end=END)
        groups = report["groups"]
        self.assertEqual(groups["outdoor"]["summary"]["sessions"], 1)
        self.assertEqual(groups["treadmill"]["summary"]["sessions"], 1)
        self.assertEqual(groups["all"]["summary"]["sessions"], 2)
        self.assertEqual(groups["all"]["summary"]["median_efficiency"], round((1.333 + 1.429) / 2, 3))
        self.assertEqual(groups["outdoor"]["summary"]["median_efficiency"], 1.333)
        self.assertEqual(self.by_id(report)["unk"]["exclusion_reason"], "unspecified_category")
        self.assertEqual(report["exclusion_counts"], {"unspecified_category": 1})

    def test_exclusion_reasons(self):
        self.seed([
            run("short_time", "2026-01-10", "running_outdoor", 4000.0, 900.0, 150.0),   # 15 min
            run("short_dist", "2026-01-09", "running_outdoor", 2000.0, 1500.0, 150.0),  # 2 km
            run("no_hr", "2026-01-08", "running_outdoor", 10000.0, 3000.0, None),
            run("no_dist", "2026-01-07", "running_outdoor", None, 3000.0, 150.0),
            run("two_fit", "2026-01-06", "running_outdoor", 10000.0, 3000.0, 150.0, sessions=2),
            run("no_fit", "2026-01-05", "running_outdoor", 10000.0, 3000.0, 150.0, sessions=0),
        ])
        sessions = self.by_id(efficiency_report(self.store, weeks=1, end=END))
        self.assertEqual(sessions["short_time"]["exclusion_reason"], "too_short_time")
        self.assertEqual(sessions["short_dist"]["exclusion_reason"], "too_short_distance")
        self.assertEqual(sessions["no_hr"]["exclusion_reason"], "missing_heart_rate")
        self.assertEqual(sessions["no_dist"]["exclusion_reason"], "missing_distance")
        self.assertEqual(sessions["two_fit"]["exclusion_reason"], "not_single_fit_session")
        self.assertEqual(sessions["no_fit"]["exclusion_reason"], "not_single_fit_session")
        self.assertFalse(any(s["included"] for s in sessions.values()))

    def test_missing_heart_rate_is_null_not_zero(self):
        self.seed([run("no_hr", "2026-01-11", "running_outdoor", 10000.0, 3000.0, None)])
        session = self.by_id(efficiency_report(self.store, weeks=1, end=END))["no_hr"]
        self.assertIsNone(session["avg_hr_bpm"])
        self.assertIsNone(session["efficiency"])
        self.assertEqual(session["speed_kmh"], 12.0)

    def test_trend_matches_hand_computed_values(self):
        # previous 28 days (2025-11-17..2025-12-14): speed 3.0 m/s, HR 150 -> EF 1.2
        # recent 28 days (2025-12-15..2026-01-11): speed 3.5 m/s, HR 150 -> EF 1.4
        previous = [run(f"p{i}", day, "running_outdoor", 10800.0, 3600.0, 150.0)
                    for i, day in enumerate(["2025-11-20", "2025-11-25", "2025-12-01", "2025-12-10"])]
        recent = [run(f"r{i}", day, "running_outdoor", 12600.0, 3600.0, 150.0)
                  for i, day in enumerate(["2025-12-20", "2025-12-27", "2026-01-03", "2026-01-09"])]
        self.seed(previous + recent)
        trend = efficiency_report(self.store, weeks=2, end=END)["groups"]["outdoor"]["trend"]
        self.assertIsNone(trend["reason"])
        self.assertEqual(trend["previous_28d"]["median_efficiency"], 1.2)
        self.assertEqual(trend["recent_28d"]["median_efficiency"], 1.4)
        self.assertAlmostEqual(trend["change_pct"], 16.7, places=1)

    def test_trend_needs_minimum_samples(self):
        previous = [run(f"p{i}", day, "running_outdoor", 10800.0, 3600.0, 150.0)
                    for i, day in enumerate(["2025-11-20", "2025-11-25", "2025-12-01", "2025-12-10"])]
        recent = [run(f"r{i}", day, "running_outdoor", 12600.0, 3600.0, 150.0)
                  for i, day in enumerate(["2025-12-20", "2026-01-03", "2026-01-09"])]  # only 3
        self.seed(previous + recent)
        trend = efficiency_report(self.store, weeks=2, end=END)["groups"]["outdoor"]["trend"]
        self.assertIsNone(trend["change_pct"])
        self.assertEqual(trend["reason"], "insufficient_samples")

    def test_trend_incomplete_window(self):
        previous = [run(f"p{i}", day, "running_outdoor", 10800.0, 3600.0, 150.0)
                    for i, day in enumerate(["2025-11-20", "2025-11-25", "2025-12-01", "2025-12-10"])]
        recent = [run(f"r{i}", day, "running_outdoor", 12600.0, 3600.0, 150.0)
                  for i, day in enumerate(["2025-12-20", "2025-12-27", "2026-01-03", "2026-01-09"])]
        # last complete sync starts after the previous window, so it is not covered
        self.seed(previous + recent, metadata={**COMPLETE, "last_sync_start_date": "2025-12-01"})
        trend = efficiency_report(self.store, weeks=2, end=END)["groups"]["outdoor"]["trend"]
        self.assertIsNone(trend["change_pct"])
        self.assertEqual(trend["reason"], "incomplete_window")

    def test_weekly_series_uses_monday_to_sunday(self):
        self.seed([run("out", "2026-01-11", "running_outdoor", 10000.0, 3000.0, 150.0)])
        weekly = efficiency_report(self.store, weeks=2, end=END)["groups"]["outdoor"]["weekly"]
        self.assertEqual(len(weekly), 2)
        self.assertEqual(weekly[-1]["week_start"], "2026-01-05")
        self.assertEqual(weekly[-1]["week_end"], "2026-01-11")
        self.assertEqual(weekly[-1]["sessions"], 1)
        self.assertEqual(weekly[-1]["median_efficiency"], 1.333)
        self.assertIsNone(weekly[0]["median_efficiency"])

    def test_empty_database(self):
        self.seed([])  # the database must exist; an absent one is a PrivateFileError (503)
        report = efficiency_report(self.store, weeks=2, end=END)
        self.assertEqual(report["sessions"], [])
        self.assertEqual(report["groups"]["all"]["summary"]["sessions"], 0)
        self.assertIsNone(report["groups"]["all"]["summary"]["median_efficiency"])
        self.assertIsNone(report["groups"]["all"]["trend"]["change_pct"])

    def test_invalid_weeks(self):
        with self.assertRaises(ValueError):
            efficiency_report(self.store, weeks=53, end=END)


if __name__ == "__main__":
    unittest.main()
