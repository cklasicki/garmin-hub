"""Synthetic HR-zone and weekly report tests; no account or personal data."""
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import import_cache, connection
from garmin_hub.fit_analytics import import_fit
from garmin_hub.private_files import PrivateFileError
from garmin_hub.training_analytics import (
    _activity_stats,
    sync_zones, zone_profiles, historical_zones, compare_zones, weekly_report,
    integrate_hr, active_intervals, ZONE_PATH,
)
from test_activity_sync import activity
from test_fit_analytics import synthetic_fit, MESSAGES

BASE = datetime(2026, 1, 5, tzinfo=timezone.utc)
FLOORS = [100, 120, 140, 160, 180]


def stamp(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def profile(sport="RUNNING", floors=FLOORS):
    return {"sport": sport, "trainingMethod": "LTHR", "maxHeartRateUsed": 200,
            "restingHeartRateUsed": 50, "lactateThresholdHeartRateUsed": 170,
            **{f"zone{i}Floor": x for i,x in enumerate(floors,1)}}


def record(seconds, hr):
    return {"timestamp_utc": stamp(seconds), "hr_bpm": hr}


def event(seconds, kind):
    return {"timestamp_utc": stamp(seconds), "event": "timer", "event_type": kind}


class Client:
    def __init__(self, value):
        self.value = value

    def get_json(self, path):
        if path != ZONE_PATH:
            raise AssertionError("unexpected network call")
        return 200, self.value


class ZoneTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ActivityStore(Path(temp.name)/"data")
        self.store.prepare()

    def test_snapshot_profiles_and_preserve_history(self):
        sync_zones(Client([profile(), profile("DEFAULT")]), self.store, captured=BASE)
        sync_zones(Client([profile(floors=[101,121,141,161,181])]), self.store,
                   captured=BASE+timedelta(days=1))
        current = {row["sport"]: row for row in zone_profiles(self.store)}
        self.assertEqual(current["RUNNING"]["z1_floor"], 101)
        self.assertEqual(current["DEFAULT"]["z1_floor"], 100)
        with self.store.locked(), connection(self.store) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM hr_zone_snapshots").fetchone()[0], 3)

    def test_invalid_snapshot_does_not_replace_previous(self):
        sync_zones(Client([profile()]), self.store, captured=BASE)
        with self.assertRaises(PrivateFileError):
            sync_zones(Client([profile(floors=[100, 90, 140, 160, 180])]), self.store,
                       captured=BASE+timedelta(days=1))
        self.assertEqual(zone_profiles(self.store)[0]["z1_floor"], 100)

    def test_historical_totals_keep_zero_and_null(self):
        self.store.summary("1", activity(1, hrTimeInZone_1=0, hrTimeInZone_2=30,
                                         hrTimeInZone_3=20, hrTimeInZone_4=0, hrTimeInZone_5=0))
        self.store.summary("2", activity(2, hrTimeInZone_1=0))
        import_cache(self.store)
        rows = {r["activity_id"]: r for r in historical_zones(self.store, 10)}
        self.assertEqual(rows["1"]["reported_total_s"], 50)
        self.assertFalse(rows["1"]["historical_boundaries_known"])
        self.assertIsNone(rows["2"]["reported_total_s"])
        self.assertIsNone(rows["2"]["z2_s"])

    def test_gap_pause_below_zone_and_boundary(self):
        start = BASE.timestamp()
        windows = [(start,start+10),(start+20,start+40)]
        samples = [record(0,90),record(5,120),record(10,180),record(19,170),
                   record(22,140),record(24,160),record(39,180),record(40,190)]
        result = integrate_hr(windows, samples, FLOORS)
        self.assertEqual(result["below_z1_s"], 5)
        self.assertEqual(result["z2_s"], 5)
        self.assertEqual(result["z3_s"], 2)
        self.assertEqual(result["z5_s"], 1)
        self.assertEqual(result["known_hr_s"], 13)
        self.assertEqual(result["unknown_hr_s"], 17)

    def test_timer_event_validation(self):
        session = {"start_utc": stamp(0), "end_utc": stamp(40), "elapsed_s": 40, "timer_s": 30}
        self.assertIsNone(active_intervals(session, []))
        windows = active_intervals(session, [event(0,"start"),event(10,"stop"),
                                              event(20,"start"),event(40,"stop_all")])
        self.assertEqual(sum(b-a for a,b in windows), 30)
        self.assertIsNone(active_intervals(session, [event(0,"start"), event(40,"stop_all")]))

    def test_explicit_comparison_no_historical_claim(self):
        self.store.summary("1", activity(1, "running"))
        self.store.save_fit("1", synthetic_fit())
        messages = {**MESSAGES, "session_mesgs": [{"start_time":BASE,"timestamp":BASE+timedelta(seconds=10),
                          "total_timer_time":10,"total_elapsed_time":10}],
                    "record_mesgs":[{"timestamp":BASE,"heart_rate":130},
                                    {"timestamp":BASE+timedelta(seconds=10),"heart_rate":150}],
                    "event_mesgs":[]}
        with patch("garmin_hub.fit_analytics.sdk_version",return_value="test"), \
             patch("garmin_hub.fit_analytics.decode",return_value=messages):
            import_fit(self.store)
        sync_zones(Client([profile()]),self.store,captured=BASE)
        result=compare_zones(self.store,"1","RUNNING")
        self.assertEqual(result["z2_s"],10)
        self.assertEqual(result["coverage_pct"],100)
        self.assertFalse(result["historical_boundaries_known"])

    def test_zone_timer_comparison_is_not_inferred_hr(self):
        row={"sessions":1,"timer_s":100,"distance_m":0,"training_load":10,
             "z1_s":20,"z2_s":10,"z3_s":0,"z4_s":0,"z5_s":0}
        compare=_activity_stats([row])["garmin_reported_zones"]["timer_comparison"]
        self.assertEqual(compare["reported_zone_to_timer_pct"],30)
        self.assertEqual(compare["difference_timer_minus_zones_s"],70)

    def test_weekly_groups_no_double_count_and_partial_windows(self):
        self.store.summary("1",activity(1,"running","Run",day="2026-01-05",startLatitude=50,
                                        startLongitude=20,activityTrainingLoad=50))
        self.store.summary("2",activity(2,"indoor_cardio","CrossFit",day="2026-01-11",
                                        activityTrainingLoad=40))
        self.store.summary("3",activity(3,"walking","Walk",day="2026-01-12"))
        self.store.save_fit("1",synthetic_fit())
        self.store.save_fit("2",synthetic_fit())
        self.store.index({"activities": [], "report":{"start_date":"2026-01-05",
                            "end_date":"2026-01-12","status":"complete"}})
        with patch("garmin_hub.fit_analytics.sdk_version",return_value="test"), \
             patch("garmin_hub.fit_analytics.decode",side_effect=[MESSAGES,{**MESSAGES,
                   "session_mesgs":MESSAGES["session_mesgs"]*2}]):
            import_fit(self.store)
        old,new=weekly_report(self.store,2,date(2026,1,12))["weeks"]
        self.assertEqual(old["all"]["activities"],2)
        self.assertEqual(old["running"]["distance_m"]["known_sum"],5000)
        self.assertEqual(old["all"]["timer_s"]["missing_activities"],1)
        self.assertEqual(old["all"]["training_load"]["known_sum"],90)
        self.assertTrue(old["within_last_complete_sync_window"])
        self.assertFalse(new["calendar_week_complete"])
        self.assertEqual(new["all"]["activities"],1)
        self.assertIsNone(new["all"]["timer_s"]["known_sum"])
