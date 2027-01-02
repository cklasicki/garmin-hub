"""Synthetic FIT tests: no Garmin account, location, or personal data."""
import importlib.util
import struct
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from garmin_hub.activity_store import ActivityStore, FitError
from garmin_hub.database import import_cache, connection
from garmin_hub.fit_analytics import decode, fit_laps, fit_status, fit_summary, import_fit
from test_activity_sync import activity

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
MESSAGES = {
    "session_mesgs": [{"start_time": NOW, "timestamp": NOW, "sport": "running",
                       "total_timer_time": 1800, "total_distance": 5000,
                       "avg_heart_rate": 145, "avg_cadence": 85,
                       "enhanced_avg_speed": 2.8, "avg_speed": 1.0,
                       "avg_stance_time": 245}],
    "lap_mesgs": [{"start_time": NOW, "total_timer_time": 360, "total_distance": 1000}],
    "record_mesgs": [{"timestamp": NOW, "heart_rate": 140, "enhanced_speed": 2.5,
                      "position_lat": 123, "position_long": 456}, {"timestamp": NOW}],
    "event_mesgs": [{"timestamp": NOW, "event": "timer", "event_type": "start"}],
}


def crc(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return value


def synthetic_fit():
    """Minimal protocol-compliant single-session FIT, built from scratch."""
    data = bytearray()

    def message(local, global_id, fields, values):
        data.extend(struct.pack("<BBBH", 0x40 | local, 0, 0, global_id))
        data.append(len(fields))
        for number, size, base_type in fields:
            data.extend((number, size, base_type))
        data.append(local)
        data.extend(values)

    # FIT epoch is seconds since 1989-12-31.
    timestamp = int(NOW.timestamp()) - 631065600
    # file_id.type = activity; record timestamp/heart rate; lap and session
    # use time scale 1000 and distance scale 100.
    message(0, 0, [(0, 1, 0)], bytes([4]))
    message(1, 20, [(253, 4, 0x86), (3, 1, 2)], struct.pack("<IB", timestamp, 140))
    for local, global_id in ((2, 19), (3, 18)):
        fields = [(253, 4, 0x86), (2, 4, 0x86), (8, 4, 0x86),
                  (9, 4, 0x86)]
        values = struct.pack("<IIII", timestamp + 1800, timestamp, 1800000, 500000)
        if global_id == 18:
            fields += [(5, 1, 0), (16, 1, 2)]
            values += bytes([1, 145])
        message(local, global_id, fields, values)
    header = struct.pack("<BBHI4s", 12, 0x20, 2100, len(data), b".FIT")
    return header + data + struct.pack("<H", crc(header + data))


class FitProjectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ActivityStore(Path(temp.name) / "data")
        self.store.prepare()
        self.store.summary("1", activity(1, "running", "Running", startLatitude=50, startLongitude=20))
        self.store.save_fit("1", synthetic_fit())

    def test_import_idempotence_and_metric_units(self):
        with patch("garmin_hub.fit_analytics.sdk_version", return_value="test"), \
             patch("garmin_hub.fit_analytics.decode", return_value=MESSAGES) as decoder:
            self.assertEqual(import_fit(self.store)["counts"]["decoded"], 1)
            self.assertEqual(import_fit(self.store)["counts"]["cached"], 1)
            self.assertEqual(decoder.call_count, 1)
        result = fit_status(self.store)
        self.assertEqual((result["sessions"], result["laps"], result["records"], result["events"]), (1, 1, 2, 1))
        row, = fit_summary(self.store, 10)
        self.assertEqual(row["timer_pace_s_per_km"], 360)
        self.assertEqual(row["average_speed_mps"], 2.8)
        self.assertEqual(row["average_cadence_rpm"], 85)
        self.assertEqual(fit_laps(self.store, "1")[0]["timer_pace_s_per_km"], 360)
        with self.store.locked(), connection(self.store) as db:
            cols = [row[1] for row in db.execute("PRAGMA table_info(fit_records)")]
            self.assertNotIn("position_lat", cols)
            self.assertIsNone(db.execute("SELECT hr_bpm FROM fit_records WHERE seq=2").fetchone()[0])

    def test_changed_cache_removes_stale_projection(self):
        with patch("garmin_hub.fit_analytics.sdk_version", return_value="test"), \
             patch("garmin_hub.fit_analytics.decode", return_value=MESSAGES):
            import_fit(self.store)
        (self.store.activity_dir("1") / "activity.fit").write_bytes(b"corrupt")
        import_cache(self.store)
        self.assertEqual(fit_status(self.store)["sessions"], 0)

    def test_multi_session_preserved_no_aggregate(self):
        messages = {**MESSAGES, "session_mesgs": MESSAGES["session_mesgs"] * 2}
        with patch("garmin_hub.fit_analytics.sdk_version", return_value="test"), \
             patch("garmin_hub.fit_analytics.decode", return_value=messages):
            import_fit(self.store)
        self.assertEqual(fit_status(self.store)["decoded"], 1)
        self.assertEqual(len(fit_summary(self.store, 1)), 2)

    def test_decode_failure_isolated(self):
        self.store.summary("2", activity(2))
        self.store.save_fit("2", synthetic_fit())
        with patch("garmin_hub.fit_analytics.sdk_version", return_value="test"), \
             patch("garmin_hub.fit_analytics.decode", side_effect=[FitError("fit_crc_error"), MESSAGES]):
            report = import_fit(self.store)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["counts"]["decoded"], 1)
        self.assertEqual(report["reasons"], {"fit_crc_error": 1})

    def test_v1_migration_preserves_rows(self):
        import_cache(self.store)
        with self.store.locked(), connection(self.store) as db, db:
            for name in ("training_summary", "training_feedback", "planned_workout_matches", "planned_workouts", "training_cycles",
                         "training_plans", "training_goals", "athlete_profile", "wellness_daily",
                         "wellness_fetches", "activity_hr_zones", "hr_zone_snapshots", "fit_sessions",
                         "fit_laps", "fit_records", "fit_events", "fit_imports"):
                db.execute("DROP TABLE " + name)
            db.execute("DELETE FROM metadata WHERE key='legacy_goal_imported_v5'")
            db.execute("ALTER TABLE activities DROP COLUMN fit_cache_sha")
            db.execute("PRAGMA user_version=1")
        import_cache(self.store)
        with self.store.locked(), connection(self.store) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM activities").fetchone()[0], 1)


@unittest.skipUnless(importlib.util.find_spec("garmin_fit_sdk"), "FIT SDK not installed")
class RealSdkTests(unittest.TestCase):
    def test_synthetic_binary_fit(self):
        messages = decode(synthetic_fit())
        session, = messages["session_mesgs"]
        self.assertAlmostEqual(session["total_distance"], 5000)
        self.assertAlmostEqual(session["total_timer_time"], 1800)
        self.assertEqual(session["avg_heart_rate"], 145)
        self.assertEqual(messages["record_mesgs"][0]["heart_rate"], 140)

    def test_crc_failure(self):
        raw = bytearray(synthetic_fit())
        raw[-1] ^= 1
        with self.assertRaises(FitError):
            decode(bytes(raw))
