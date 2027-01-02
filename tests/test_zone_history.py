"""Zone configuration history, unit-quality flags and REST vs FIT comparison.

All data is hand-built and synthetic: no FIT files, no Garmin responses, temp directories only.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    import httpx
    from garmin_hub.web_api import PRODUCTION_HOSTS, create_app
    TEST_HOSTS = PRODUCTION_HOSTS | {"testserver"}  # test-only host, never in production
except ImportError:  # web extra is optional for base installs
    httpx = None
    create_app = None
    TEST_HOSTS = frozenset()

from garmin_hub.activity_store import ActivityStore
from garmin_hub.cli import main
from garmin_hub.database import connection, import_cache
from garmin_hub.private_files import PrivateFileError
from garmin_hub.services import HubServices
from garmin_hub.training_analytics import (
    ZONE_PATH,
    compare_rest_vs_fit,
    compare_zones,
    historical_zones,
    sync_zones,
    validate_zone_units,
    zone_profiles,
    zone_quality,
)

FLOORS_A = [100, 120, 140, 160, 180]
FULL_ZONES = {1: 0, 2: 90, 3: 10, 4: 0, 5: 0}
FLOORS_B = [105, 125, 145, 165, 185]
T0 = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
T1 = datetime(2026, 1, 10, 12, tzinfo=timezone.utc)
T2 = datetime(2026, 1, 20, 12, tzinfo=timezone.utc)


def configuration(floors=FLOORS_A, sport="RUNNING"):
    return [{"sport": sport, "trainingMethod": "LTHR", "maxHeartRateUsed": 190,
             "restingHeartRateUsed": 50, "lactateThresholdHeartRateUsed": 170,
             **{f"zone{i}Floor": x for i, x in enumerate(floors, 1)}}]


class FakeZoneClient:
    def __init__(self, value):
        self.value = value

    def get_json(self, path):
        if path != ZONE_PATH:
            raise AssertionError("unexpected network call")
        return 200, self.value


def run_activity(aid, day, *, hour=8, duration=3600, zones=None, type_key="running", **extra):
    stamp = f"2026-01-{day:02d}T{hour:02d}:00:00"
    zones = zones or {}
    return {"activityId": aid, "activityType": {"typeKey": type_key}, "activityName": "Synthetic activity",
            "startTimeGMT": stamp, "startTimeLocal": stamp, "duration": duration,
            **{f"hrTimeInZone_{i}": zones.get(i) for i in range(1, 6)}, **extra}


def add_fit(store, aid, *, start, timer, records, events=()):
    """Insert a decoded synthetic FIT projection directly (records are (datetime, hr) pairs)."""
    with store.locked(), connection(store) as db, db:
        db.execute("INSERT INTO fit_imports (activity_id, cache_sha, decoder_version, status, reason) "
                   "VALUES (?,?,?,?,?)", (aid, None, "synthetic", "ok", None))
        db.execute("INSERT INTO fit_sessions (activity_id, seq, start_utc, end_utc, timer_s, elapsed_s) "
                   "VALUES (?,?,?,?,?,?)", (aid, 0, start.isoformat(),
                                           (start + timedelta(seconds=timer)).isoformat(), timer, timer))
        for seq, (ts, hr) in enumerate(records):
            db.execute("INSERT INTO fit_records (activity_id, seq, timestamp_utc, hr_bpm) VALUES (?,?,?,?)",
                       (aid, seq, ts.isoformat(), hr))
        for seq, (ts, kind) in enumerate(events):
            db.execute("INSERT INTO fit_events (activity_id, seq, timestamp_utc, event, event_type) "
                       "VALUES (?,?,?,?,?)", (aid, seq, ts.isoformat(), "timer", kind))


class ZoneHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "data"
        self.store = ActivityStore(self.root)
        self.store.prepare()

    def timeline(self):
        """Two identical syncs (T0, T1) then a changed configuration (T2)."""
        sync_zones(FakeZoneClient(configuration(FLOORS_A)), self.store, captured=T0)
        sync_zones(FakeZoneClient(configuration(FLOORS_A)), self.store, captured=T1)
        sync_zones(FakeZoneClient(configuration(FLOORS_B)), self.store, captured=T2)

    def snapshot_rows(self):
        with self.store.locked(), connection(self.store) as db:
            return [dict(row) for row in db.execute("SELECT * FROM hr_zone_snapshots ORDER BY captured_utc")]

    # Snapshot deduplication and observation metadata

    def test_identical_sync_is_deduplicated_and_counted(self):
        first = sync_zones(FakeZoneClient(configuration()), self.store, captured=T0)
        second = sync_zones(FakeZoneClient(configuration()), self.store, captured=T1)
        self.assertEqual((first["new_snapshots"], first["unchanged_snapshots"]), (1, 0))
        self.assertEqual((second["new_snapshots"], second["unchanged_snapshots"]), (0, 1))
        rows = self.snapshot_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["observations"], 2)
        self.assertEqual(rows[0]["first_seen_utc"], T0.isoformat(timespec="microseconds"))
        self.assertEqual(rows[0]["last_seen_utc"], T1.isoformat(timespec="microseconds"))

    def test_changed_boundary_creates_new_snapshot(self):
        self.timeline()
        self.assertEqual(len(self.snapshot_rows()), 2)
        current, = zone_profiles(self.store, "running")
        self.assertEqual(current["z1_floor"], 105)
        self.assertEqual(current["boundary_basis"], "unproven")

    def test_boundary_basis_needs_two_syncs_and_never_claims_proof(self):
        sync_zones(FakeZoneClient(configuration()), self.store, captured=T0)
        self.assertEqual(zone_profiles(self.store)[0]["boundary_basis"], "unproven")
        sync_zones(FakeZoneClient(configuration()), self.store, captured=T1)
        profile = zone_profiles(self.store)[0]
        self.assertEqual(profile["boundary_basis"], "observed_between_syncs")
        self.assertIsNone(profile["valid_from"])
        self.assertIsNone(profile["valid_to"])
        self.assertFalse(profile["historical_boundaries_known"])

    def test_invalid_boundary_above_300_is_rejected_and_not_stored(self):
        bad = configuration([100, 120, 140, 160, 310])
        with self.assertRaises(PrivateFileError):
            sync_zones(FakeZoneClient(bad), self.store, captured=T0)
        self.assertEqual(self.snapshot_rows(), [])

    # Historical reference: observed configuration only, never back-filled

    def test_activity_before_first_sync_gets_none_and_nulls(self):
        self.timeline()
        self.store.summary("101", run_activity("101", 1, zones={1: 10, 2: 20, 3: 0, 4: 0, 5: 0}))
        import_cache(self.store)
        row = {r["activity_id"]: r for r in historical_zones(self.store, 10)}["101"]
        self.assertEqual(row["zone_reference"]["status"], "none")
        self.assertEqual(row["zone_reference"]["reason"], "before_first_zone_sync")
        self.assertIsNone(row["zone_reference"]["snapshot"])
        self.assertIsNone(row["fit_estimate"]["zones_s"])
        self.assertEqual(row["fit_estimate"]["reason"], "before_first_zone_sync")
        self.assertIsNone(row["rest_vs_fit"]["difference_s"])

    def test_windows_between_and_after_syncs_are_unknown_not_current(self):
        self.timeline()
        for aid, day in (("102", 5), ("103", 15), ("104", 25)):
            self.store.summary(aid, run_activity(aid, day))
        import_cache(self.store)
        rows = {r["activity_id"]: r for r in historical_zones(self.store, 10)}
        self.assertEqual(rows["102"]["zone_reference"]["status"], "observed_snapshot")
        self.assertEqual(rows["102"]["zone_reference"]["snapshot"]["z1_floor"], FLOORS_A[0])
        self.assertEqual(rows["102"]["zone_reference"]["snapshot"]["boundary_basis"], "observed_between_syncs")
        self.assertEqual(rows["103"]["zone_reference"]["reason"], "change_window_between_syncs")
        self.assertEqual(rows["104"]["zone_reference"]["reason"], "after_last_zone_sync")
        for aid in ("103", "104"):
            self.assertEqual(rows[aid]["zone_reference"]["status"], "unknown")
            self.assertIsNone(rows[aid]["zone_reference"]["snapshot"])
            self.assertEqual(rows[aid]["fit_estimate"]["reason"], "zone_reference_unknown")

    def test_activity_without_start_time_is_unknown(self):
        self.timeline()
        self.store.summary("105", {"activityId": "105", "activityType": {"typeKey": "running"},
                                       "startTimeLocal": "2026-01-05T08:00:00"})
        import_cache(self.store)
        row = {r["activity_id"]: r for r in historical_zones(self.store, 10)}["105"]
        self.assertEqual(row["zone_reference"]["reason"], "activity_start_unknown")

    def test_legacy_duplicate_rows_merge_into_one_span(self):
        sync_zones(FakeZoneClient(configuration()), self.store, captured=T0)
        with self.store.locked(), connection(self.store) as db, db:
            # Pre-v6 behaviour: identical configuration stored once per sync.
            db.execute("INSERT INTO hr_zone_snapshots (captured_utc, sport, method, max_hr, resting_hr, "
                       "threshold_hr, z1_floor, z2_floor, z3_floor, z4_floor, z5_floor, first_seen_utc, "
                       "last_seen_utc, observations) SELECT ?, sport, method, max_hr, resting_hr, threshold_hr, "
                       "z1_floor, z2_floor, z3_floor, z4_floor, z5_floor, ?, ?, 1 FROM hr_zone_snapshots",
                       (T1.isoformat(), T1.isoformat(), T1.isoformat()))
        profile, = zone_profiles(self.store)
        self.assertEqual(profile["observations"], 2)
        self.assertEqual(profile["boundary_basis"], "observed_between_syncs")

    # Schema migration

    def test_v5_database_gains_observation_columns_without_losing_rows(self):
        import_cache(self.store)
        with self.store.locked(), connection(self.store) as db, db:
            db.execute("DROP INDEX hr_zone_snapshots_sport_time")
            db.execute("ALTER TABLE hr_zone_snapshots DROP COLUMN observations")
            db.execute("ALTER TABLE hr_zone_snapshots DROP COLUMN last_seen_utc")
            db.execute("ALTER TABLE hr_zone_snapshots DROP COLUMN first_seen_utc")
            db.execute("INSERT INTO hr_zone_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (T0.isoformat(), "RUNNING", "LTHR", 190, 50, 170, *FLOORS_A))
            db.execute("DROP TABLE training_summary")
            db.execute("PRAGMA user_version=5")
        with self.store.locked(), connection(self.store) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)
            row = dict(db.execute("SELECT * FROM hr_zone_snapshots").fetchone())
        self.assertEqual(row["first_seen_utc"], T0.isoformat())
        self.assertEqual(row["last_seen_utc"], T0.isoformat())
        self.assertEqual(row["observations"], 1)
        self.assertEqual(row["z5_floor"], FLOORS_A[-1])

    # Unit validation: flags only, never corrected

    def test_profile_unit_flags(self):
        self.assertEqual(validate_zone_units({f"zone{i}Floor": x for i, x in enumerate(FLOORS_A, 1)}, None), [])
        high = {f"zone{i}Floor": x for i, x in enumerate([100, 120, 140, 160, 310], 1)}
        self.assertEqual(validate_zone_units(high, None), ["floor_out_of_range"])
        unordered = {f"zone{i}Floor": x for i, x in enumerate([100, 90, 140, 160, 180], 1)}
        self.assertEqual(validate_zone_units(unordered, None), ["floors_not_increasing"])

    def test_summary_unit_flags(self):
        active = 1000
        over = {f"hrTimeInZone_{i}": v for i, v in enumerate([600, 500, 0, 0, 0], 1)}
        self.assertEqual(validate_zone_units(None, over, active), ["zone_sum_exceeds_active_time"])
        milliseconds = {f"hrTimeInZone_{i}": v for i, v in enumerate([600000, 400000, 0, 0, 0], 1)}
        self.assertEqual(validate_zone_units(None, milliseconds, active),
                         ["zone_sum_exceeds_active_time", "possible_milliseconds"])
        negative = {f"hrTimeInZone_{i}": v for i, v in enumerate([-5, 100, 0, 0, 0], 1)}
        self.assertIn("negative_zone_time", validate_zone_units(None, negative, active))
        text = {"hrTimeInZone_1": "10", "hrTimeInZone_2": None}
        self.assertEqual(validate_zone_units(None, text, active), ["zone_time_not_numeric"])
        within = {f"hrTimeInZone_{i}": v for i, v in enumerate([995, 4, 0, 0, 0], 1)}
        self.assertEqual(validate_zone_units(None, within, active), [])

    # REST vs FIT comparison

    def test_rest_vs_fit_difference_in_seconds_and_points(self):
        self.timeline()
        self.store.summary("102", run_activity("102", 5, zones=FULL_ZONES))
        import_cache(self.store)
        start = datetime(2026, 1, 5, 8, tzinfo=timezone.utc)
        # 130 bpm sits in zone 2 of FLOORS_A; 100 s active, samples every 5 s (no gaps).
        records = [(start + timedelta(seconds=s), 130) for s in range(0, 101, 5)]
        add_fit(self.store, "102", start=start, timer=100, records=records)
        result = compare_rest_vs_fit(self.store, "102", "RUNNING")
        comparison = result["rest_vs_fit"]
        self.assertEqual(comparison["status"], "compared")
        self.assertEqual(result["fit_estimate"]["coverage_pct"], 100.0)
        self.assertEqual(comparison["difference_s"]["z2_s"], -10.0)
        self.assertEqual(comparison["difference_s"]["z3_s"], 10.0)
        self.assertEqual(comparison["difference_pct_points"]["z2_s"], -10.0)
        self.assertEqual(comparison["uncertainty"]["level"], "medium")
        self.assertIn("zone_boundaries_not_proven", comparison["uncertainty"]["reasons"])
        self.assertNotIn("fit_sample_gaps", comparison["uncertainty"]["reasons"])

    def test_sample_gaps_lower_coverage_and_raise_uncertainty(self):
        self.timeline()
        self.store.summary("108", run_activity("108", 6, zones={2: 10}))
        import_cache(self.store)
        start = datetime(2026, 1, 6, 8, tzinfo=timezone.utc)
        records = [(start + timedelta(seconds=s), 130) for s in (0, 5, 20, 25)]
        add_fit(self.store, "108", start=start, timer=30, records=records)
        result = compare_rest_vs_fit(self.store, "108", "RUNNING")
        self.assertAlmostEqual(result["fit_estimate"]["coverage_pct"], 33.33, places=2)
        self.assertEqual(result["rest_vs_fit"]["uncertainty"]["level"], "high")
        self.assertIn("fit_sample_gaps", result["rest_vs_fit"]["uncertainty"]["reasons"])

    def test_missing_fit_samples_and_sessions_are_null_with_reason(self):
        self.timeline()
        self.store.summary("106", run_activity("106", 5, zones={2: 60}))
        self.store.summary("107", run_activity("107", 5, hour=9, zones={2: 60}))
        import_cache(self.store)
        start = datetime(2026, 1, 5, 8, tzinfo=timezone.utc)
        add_fit(self.store, "106", start=start, timer=60, records=[])
        without = compare_rest_vs_fit(self.store, "107", "RUNNING")
        self.assertEqual(without["rest_vs_fit"]["status"], "unavailable")
        self.assertEqual(without["rest_vs_fit"]["reason"], "no_fit_session")
        self.assertIsNone(without["fit_estimate"]["zones_s"])
        empty = compare_rest_vs_fit(self.store, "106", "RUNNING")
        self.assertEqual(empty["rest_vs_fit"]["reason"], "no_fit_samples")
        self.assertIsNone(empty["fit_estimate"]["coverage_pct"])

    def test_what_if_comparison_is_labelled_current_snapshot(self):
        self.timeline()
        self.store.summary("102", run_activity("102", 5, zones={2: 90}))
        import_cache(self.store)
        start = datetime(2026, 1, 5, 8, tzinfo=timezone.utc)
        add_fit(self.store, "102", start=start, timer=10,
                records=[(start, 130), (start + timedelta(seconds=10), 150)])
        result = compare_zones(self.store, "102", "RUNNING")
        self.assertEqual(result["source"], "fit_estimate_using_current_snapshot")
        self.assertEqual(result["snapshot"]["z1_floor"], FLOORS_B[0])
        self.assertIn("uncertainty", result)

    # Null-not-zero and quality report

    def test_missing_garmin_zone_values_are_null_not_zero(self):
        self.timeline()
        self.store.summary("111", run_activity("111", 5))
        import_cache(self.store)
        row = {r["activity_id"]: r for r in historical_zones(self.store, 10)}["111"]
        self.assertIsNone(row["z1_s"])
        self.assertIsNone(row["reported_total_s"])
        self.assertEqual(row["garmin_reported"]["reason"], "garmin_zone_values_missing")
        self.assertEqual(row["quality_flags"], [])

    def test_sport_filter_and_limit(self):
        self.timeline()
        self.store.summary("112", run_activity("112", 5))
        self.store.summary("113", run_activity("113", 6, type_key="walking"))
        import_cache(self.store)
        running = historical_zones(self.store, 10, "RUNNING")
        self.assertEqual({r["activity_id"] for r in running}, {"112"})
        walking = historical_zones(self.store, 10, "WALKING")
        self.assertEqual({r["activity_id"] for r in walking}, {"113"})
        self.assertEqual(len(historical_zones(self.store, 1)), 1)

    def test_quality_report_counts_flags_and_reasons(self):
        self.timeline()
        self.store.summary("109", run_activity("109", 5, duration=100, zones={1: 200}))
        self.store.summary("110", run_activity("110", 6, duration=3600, zones={1: 3600}))
        self.store.summary("111", run_activity("111", 7))
        import_cache(self.store)
        report = zone_quality(self.store, date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(report["activities"], 3)
        self.assertEqual(report["activities_with_flags"], 1)
        self.assertEqual(report["flags"], {"zone_sum_exceeds_active_time": 1})
        self.assertEqual(report["garmin_zone_values"]["garmin_zone_values_missing"], 1)
        self.assertEqual(report["zone_reference"]["observed_snapshot"], 3)
        self.assertEqual(report["historical_boundaries_known"], False)

    def test_quality_report_is_read_only(self):
        self.timeline()
        with self.store.locked(), connection(self.store) as db:
            before = db.execute("SELECT COUNT(*) FROM hr_zone_snapshots").fetchone()[0]
        zone_quality(self.store, date(2026, 1, 1), date(2026, 1, 31))
        with self.store.locked(), connection(self.store) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM hr_zone_snapshots").fetchone()[0], before)

    def test_services_validate_quality_range(self):
        services = HubServices(self.store)
        with self.assertRaises(ValueError):
            services.zone_quality(date(2026, 2, 1), date(2026, 1, 1))


class ZoneCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "data"
        self.store = ActivityStore(self.root)
        self.store.prepare()
        sync_zones(FakeZoneClient(configuration()), self.store, captured=T0)
        sync_zones(FakeZoneClient(configuration()), self.store, captured=T1)
        self.store.summary("112", run_activity("112", 5, zones={2: 60}))
        import_cache(self.store)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["zones", "--data-dir", str(self.root), *argv])
        return code, out.getvalue()

    def test_list_and_history_json_with_sport_filter(self):
        code, text = self.run_cli("list", "--sport", "running")
        self.assertEqual(code, 0)
        self.assertEqual([row["sport"] for row in json.loads(text)], ["RUNNING"])
        code, text = self.run_cli("history", "--sport", "RUNNING", "--json", "--limit", "5")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)[0]["activity_id"], "112")

    def test_history_plain_output_is_a_summary(self):
        code, text = self.run_cli("history", "--limit", "5")
        self.assertEqual(code, 0)
        self.assertIn("konfiguracja=observed_snapshot", text)

    def test_quality_command_emits_json_counts(self):
        code, text = self.run_cli("quality", "--start", "2026-01-01", "--end", "2026-01-31")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["activities"], 1)

    def test_quality_rejects_inverted_range(self):
        with self.assertRaises(SystemExit):
            self.run_cli("quality", "--start", "2026-02-01", "--end", "2026-01-01")


@unittest.skipIf(httpx is None, "install the web extra")
class ZoneApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data_dir = Path(temp.name) / "data"
        store = ActivityStore(self.data_dir)
        sync_zones(FakeZoneClient(configuration()), store, captured=T0)
        sync_zones(FakeZoneClient(configuration()), store, captured=T1)
        store.summary("102", run_activity("102", 5, zones=FULL_ZONES))
        store.summary("101", run_activity("101", 1, zones={2: 60}))
        import_cache(store)
        start = datetime(2026, 1, 5, 8, tzinfo=timezone.utc)
        add_fit(store, "102", start=start, timer=100,
                records=[(start + timedelta(seconds=s), 130) for s in range(0, 101, 5)])
        self.app = create_app(self.data_dir, allowed_hosts=TEST_HOSTS)

    def get(self, path, headers=None):
        async def request():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                         base_url="http://testserver") as client:
                return await client.get(path, headers=headers)
        return asyncio.run(request())

    def test_profiles_endpoint_shape(self):
        response = self.get("/api/v1/zones/profiles?sport=running")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["valid_period"], "not_proven")
        self.assertEqual(body["items"][0]["boundary_basis"], "observed_between_syncs")
        self.assertIsNone(body["items"][0]["valid_from"])

    def test_history_endpoint_uses_null_with_reason(self):
        body = self.get("/api/v1/zones/history?limit=10&sport=RUNNING").json()
        rows = {row["activity_id"]: row for row in body["items"]}
        self.assertEqual(rows["101"]["zone_reference"]["status"], "none")
        self.assertIsNone(rows["101"]["fit_estimate"]["coverage_pct"])
        self.assertEqual(rows["101"]["fit_estimate"]["reason"], "before_first_zone_sync")
        self.assertEqual(rows["102"]["zone_reference"]["status"], "observed_snapshot")
        self.assertEqual(rows["102"]["fit_estimate"]["source"], "fit_estimate_using_observed_snapshot")

    def test_compare_endpoint_returns_both_views_and_404_for_unknown(self):
        body = self.get("/api/v1/zones/compare?activity_id=102&sport=RUNNING").json()
        self.assertEqual(body["rest_vs_fit"]["rest_vs_fit"]["status"], "compared")
        self.assertIn("what_if_current_snapshot", body)
        self.assertEqual(self.get("/api/v1/zones/compare?activity_id=missing&sport=RUNNING").status_code, 404)

    def test_compare_endpoint_reports_missing_what_if_without_error(self):
        body = self.get("/api/v1/zones/compare?activity_id=101&sport=RUNNING").json()
        self.assertEqual(body["what_if_current_snapshot"]["status"], "unavailable")

    def test_quality_endpoint_and_validation(self):
        response = self.get("/api/v1/zones/quality?start_date=2026-01-01&end_date=2026-01-31")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["activities"], 2)
        self.assertEqual(self.get("/api/v1/zones/quality?start_date=2026-02-01&end_date=2026-01-01").status_code, 422)

    def test_remote_host_is_rejected(self):
        response = self.get("/api/v1/zones/profiles", headers={"host": "example.com"})
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
