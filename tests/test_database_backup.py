from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import connection
from garmin_hub.database_backup import backup_database, restore_database
from garmin_hub.private_files import PrivateFileError


class DatabaseBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ActivityStore(Path(self.tmp.name) / "data")
        with connection(self.store) as db, db:
            db.execute("INSERT INTO metadata VALUES ('sentinel', 'before')")
            db.execute(
                "INSERT INTO activities (activity_id, category, classification_source, detail_status, fit_status, fit_count) "
                "VALUES ('synthetic-1', 'crossfit', 'test', 'ok', 'downloaded', 1)"
            )
            db.execute("INSERT INTO fit_imports (activity_id, decoder_version, status) VALUES ('synthetic-1', 'test', 'decoded')")
            db.execute("INSERT INTO fit_sessions (activity_id, seq, timer_s) VALUES ('synthetic-1', 0, 1800)")
            db.execute(
                "INSERT INTO wellness_daily (source, local_date, series, fetched_utc, metrics_json) "
                "VALUES ('synthetic', '2026-12-28', 'daily', '2026-12-29T00:00:00Z', '{\"steps\":1234}')"
            )

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_is_private_verified_and_restorable(self):
        report = backup_database(self.store)
        backup = Path(report["path"])
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["schema_version"], 5)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

        with connection(self.store) as db, db:
            db.execute("UPDATE metadata SET value='after' WHERE key='sentinel'")
        restored = restore_database(self.store, backup)
        self.assertEqual(restored["status"], "complete")
        self.assertIn("pre_restore_backup", restored)
        with connection(self.store, create=False) as db:
            self.assertEqual(db.execute("SELECT value FROM metadata WHERE key='sentinel'").fetchone()[0], "before")
            self.assertEqual(db.execute("SELECT category FROM activities WHERE activity_id='synthetic-1'").fetchone()[0], "crossfit")
            self.assertEqual(db.execute("SELECT timer_s FROM fit_sessions WHERE activity_id='synthetic-1'").fetchone()[0], 1800)
            self.assertEqual(db.execute("SELECT metrics_json FROM wellness_daily WHERE local_date='2026-12-28'").fetchone()[0], '{"steps":1234}')

    def test_backup_directory_is_private_and_backups_stay_inside_it(self):
        report = backup_database(self.store)
        backup_dir = self.store.root / "backups"
        self.assertEqual(stat.S_IMODE(backup_dir.stat().st_mode), 0o700)
        backup = Path(report["path"])
        self.assertEqual(backup.parent, backup_dir)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in self.store.root.iterdir() if p.name.startswith("training-")), [])
        leftovers = [p for p in backup_dir.iterdir() if p.name.startswith(".backup-")]
        self.assertEqual(leftovers, [])

    def test_backup_refuses_loose_backup_directory(self):
        backup_dir = self.store.root / "backups"
        backup_dir.mkdir(mode=0o700, parents=True)
        os.chmod(backup_dir, 0o755)
        with self.assertRaises(PrivateFileError):
            backup_database(self.store)
        self.assertEqual(list(backup_dir.glob("training-*.sqlite3")), [])

    def test_invalid_or_wrong_schema_backup_is_rejected_without_change(self):
        report = backup_database(self.store)
        source = Path(report["path"])
        source.write_text("not a database", encoding="utf-8")
        os.chmod(source, 0o600)
        with self.assertRaises(PrivateFileError):
            restore_database(self.store, source)
        with connection(self.store, create=False) as db:
            self.assertEqual(db.execute("SELECT value FROM metadata WHERE key='sentinel'").fetchone()[0], "before")

    def test_restore_refuses_unprivate_input(self):
        source = Path(self.tmp.name) / "loose.sqlite3"
        with sqlite3.connect(source) as db:
            db.execute("PRAGMA user_version=4")
        os.chmod(source, 0o644)
        with self.assertRaises(PrivateFileError):
            restore_database(self.store, source)

    def test_restore_refuses_unsupported_schema(self):
        source = Path(self.tmp.name) / "old.sqlite3"
        with sqlite3.connect(source) as db:
            db.execute("PRAGMA user_version=3")
        os.chmod(source, 0o600)
        with self.assertRaises(PrivateFileError):
            restore_database(self.store, source)

    def test_restore_refuses_incomplete_schema(self):
        source = Path(self.tmp.name) / "incomplete.sqlite3"
        with sqlite3.connect(source) as db:
            db.execute("PRAGMA user_version=4")
            db.execute("CREATE TABLE unrelated (value TEXT)")
        os.chmod(source, 0o600)
        with self.assertRaises(PrivateFileError):
            restore_database(self.store, source)


if __name__ == "__main__":
    unittest.main()
