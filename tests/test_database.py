"""SQLite migration and offline cache-import acceptance tests."""
import io
import json
import sqlite3
import stat
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from garmin_hub.activity_store import ActivityStore, write_json
from garmin_hub.classification import reclassify, set_override
from garmin_hub.cli import main
from garmin_hub.database import DB_NAME, database_status, import_cache
from garmin_hub.private_files import PrivateFileError
from garmin_hub.sync import sync_activities
from test_activity_sync import FakeClient, activity, END


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = ActivityStore(Path(self.temp.name) / "data")
        self.path = self.store.root / DB_NAME

    def rows(self):
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute("SELECT * FROM activities ORDER BY activity_id")]

    def test_import_legacy_cache_offline_twice(self):
        self.store.prepare()
        self.store.summary("1", activity(1, "indoor_cardio", "CrossFit", distance=0,
                                         duration=1200, averageHR=140, startTimeGMT="2026-01-01 06:00:00"))
        with patch("garmin_hub.cli.load_key", side_effect=AssertionError("network forbidden")), \
             patch("sys.stdout", new=io.StringIO()):
            for _ in range(2):
                self.assertEqual(main(["db", "--data-dir", str(self.store.root), "import"]), 0)
            self.assertEqual(main(["db", "--data-dir", str(self.store.root), "status"]), 0)
        row, = self.rows()
        self.assertEqual(row["category"], "crossfit")
        self.assertEqual(row["distance_m"], 0)
        self.assertEqual(row["duration_s"], 1200)
        self.assertEqual(row["average_hr_bpm"], 140)
        self.assertIsNone(row["moving_s"])
        self.assertEqual(row["start_utc"], "2026-01-01T06:00:00+00:00")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(database_status(self.store)["schema_version"], 5)

    def test_sync_retains_history_and_updates_same_id(self):
        earlier = END - timedelta(days=40)
        sync_activities(FakeClient([activity(1, day=earlier.isoformat())]),
                        self.store, today=earlier, skip_fit=True)
        for duration in (1800, 1900):
            report = sync_activities(FakeClient([activity(2, day=END.isoformat(), duration=duration)]),
                                     self.store, today=END, skip_fit=True)
        self.assertEqual(report["database"]["total"], 2)
        self.assertEqual(self.rows()[1]["duration_s"], 1900)
        self.assertEqual(database_status(self.store)["start_date"], earlier.isoformat())

    def test_reclassification_updates_db(self):
        sync_activities(FakeClient([activity(1, "indoor_cardio", "Cardio")]), self.store,
                        today=END, skip_fit=True)
        set_override(self.store, "1", "crossfit")
        reclassify(self.store)
        self.assertEqual(self.rows()[0]["category"], "crossfit")
        self.assertEqual(self.rows()[0]["classification_source"], "manual_override")

    def test_invalid_cached_summary_does_not_remove_existing_row(self):
        sync_activities(FakeClient([activity(1), activity(2)]), self.store, today=END, skip_fit=True)
        write_json(self.store.activity_dir("1") / "summary.json", {"activityId": 99})
        report = import_cache(self.store)
        self.assertEqual((report["status"], report["invalid"], report["total"]), ("partial", 1, 2))

    def test_missing_indexed_folder_marks_partial(self):
        self.store.prepare()
        self.store.index({"activities": [{"activity_id": "1"}], "report": {}})
        self.assertEqual(import_cache(self.store)["invalid"], 1)

    def test_invalid_metrics_become_null_and_no_private_values_in_status(self):
        self.store.prepare()
        self.store.summary("1", activity(1, name="Secret Title", distance=-1, duration="12",
                                         movingDuration=True, averageHR=10**1000))
        import_cache(self.store)
        row, = self.rows()
        for key in ("distance_m", "duration_s", "moving_s", "average_hr_bpm"):
            self.assertIsNone(row[key])
        self.assertNotIn("Secret Title", json.dumps(database_status(self.store)))

    def test_future_schema_refused_without_modifying(self):
        import_cache(self.store)
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA user_version=9")
        with self.assertRaises(PrivateFileError):
            import_cache(self.store)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9)

    def test_symlink_database_refused(self):
        self.store.prepare()
        target = Path(self.temp.name) / "unrelated"
        target.write_text("unchanged")
        self.path.symlink_to(target)
        with self.assertRaises(PrivateFileError):
            import_cache(self.store)
        self.assertEqual(target.read_text(), "unchanged")

    def test_db_failure_keeps_raw_sync(self):
        with patch("garmin_hub.sync.import_locked", side_effect=sqlite3.OperationalError("private")):
            report = sync_activities(FakeClient([activity(1)]), self.store, today=END)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["database"]["status"], "error")
        self.assertEqual(self.store.load_index()["report"]["database"]["status"], "error")
        self.assertTrue((self.store.activity_dir("1") / "summary.json").exists())
        self.assertEqual(import_cache(self.store)["total"], 1)

    def test_bad_fit_cache_is_not_reported_valid(self):
        sync_activities(FakeClient([activity(1)]), self.store, today=END)
        self.assertEqual(self.rows()[0]["fit_count"], 1)
        (self.store.activity_dir("1") / "activity.fit").write_bytes(b"corrupt")
        import_cache(self.store)
        self.assertEqual(self.rows()[0]["fit_count"], 0)
        self.assertEqual(self.rows()[0]["fit_status"], "missing_or_invalid")
