"""WEB-024: aerobic decoupling on hand-computed synthetic FIT-like samples (no real activity data)."""

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from garmin_hub.activity_store import ActivityStore
from garmin_hub.aerobic_decoupling import decoupling_report
from garmin_hub.database import connection

END = date(2026, 1, 11)  # Sunday; ISO week 2026-01-05 .. 2026-01-11.
COMPLETE = {"last_sync_status": "complete", "last_import_status": "complete",
            "last_sync_start_date": "2025-11-01", "last_sync_end_date": "2026-01-11"}
START = datetime(2026, 1, 11, 8, 0, tzinfo=timezone.utc)


def steady(hr_first, hr_second, *, speed=3.0, duration=3600, step=5, drop=(), hr_missing_after=None):
    """Samples every `step` seconds (FIT records are ~1 s; the 10 s gap rule needs denser samples). HR changes at the middle (time-based)."""
    out = []
    for k in range(0, duration // step + 1):
        t = k * step
        if k in drop:
            continue
        hr = hr_first if t <= duration / 2 else hr_second
        if hr_missing_after is not None and t > hr_missing_after:
            hr = None
        out.append((t, speed, hr))
    return out


def run(aid, day, category, moving, records, sessions=1):
    return {"aid": aid, "day": day, "category": category, "moving": moving,
            "records": records, "sessions": sessions}


class AerobicDecouplingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = ActivityStore(Path(self._tmp.name) / "data")

    def tearDown(self):
        self._tmp.cleanup()

    def seed(self, runs, metadata=COMPLETE):
        with connection(self.store) as db, db:
            for r in runs:
                db.execute("INSERT INTO activities (activity_id,local_date,category,classification_source,"
                           "detail_status,fit_status,fit_count,moving_s) VALUES (?,?,?,?,?,?,?,?)",
                           (r["aid"], r["day"], r["category"], "test", "ok", "ok", r["sessions"], r["moving"]))
                db.execute("INSERT INTO fit_imports (activity_id,cache_sha,decoder_version,status) "
                           "VALUES (?,?,?,?)", (r["aid"], "sha", "1", "decoded"))
                for seq in range(1, r["sessions"] + 1):
                    db.execute("INSERT INTO fit_sessions (activity_id,seq,timer_s,distance_m) VALUES (?,?,?,?)",
                               (r["aid"], seq, r["moving"], 10000.0))
                for seq, (t, speed, hr) in enumerate(r["records"], 1):
                    when = (START + timedelta(seconds=t)).isoformat()
                    db.execute("INSERT INTO fit_records (activity_id,seq,timestamp_utc,speed_mps,hr_bpm) "
                               "VALUES (?,?,?,?,?)", (r["aid"], seq, when, speed, hr))
            for key, value in metadata.items():
                db.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, value))

    def by_id(self, report):
        return {s["activity_id"]: s for s in report["sessions"]}

    def test_decoupling_matches_hand_computed_value(self):
        # speed 3.0 m/s; HR 140 in the first half, 150 in the second.
        # EF1 = 3*60/140 = 1.286, EF2 = 3*60/150 = 1.2, decoupling = (1 - 140/150) * 100 = 6.67 %
        self.seed([run("a1", "2026-01-11", "running_outdoor", 3600.0, steady(140.0, 150.0))])
        session = self.by_id(decoupling_report(self.store, weeks=2, end=END))["a1"]
        self.assertTrue(session["included"])
        self.assertIsNone(session["exclusion_reason"])
        self.assertEqual(session["first_half_efficiency"], 1.286)
        self.assertEqual(session["second_half_efficiency"], 1.2)
        self.assertEqual(session["decoupling_pct"], 6.7)

    def test_no_drift_gives_zero(self):
        self.seed([run("a1", "2026-01-11", "running_outdoor", 3600.0, steady(145.0, 145.0))])
        session = self.by_id(decoupling_report(self.store, weeks=2, end=END))["a1"]
        self.assertEqual(session["decoupling_pct"], 0.0)

    def test_session_below_30_minutes_is_excluded(self):
        self.seed([run("short", "2026-01-11", "running_outdoor", 1500.0, steady(140.0, 150.0, duration=1500))])
        session = self.by_id(decoupling_report(self.store, weeks=2, end=END))["short"]
        self.assertFalse(session["included"])
        self.assertEqual(session["exclusion_reason"], "too_short_time")
        self.assertIsNone(session["decoupling_pct"])

    def test_gap_longer_than_10_seconds_excludes_session(self):
        # two consecutive samples dropped -> 15 s gap (> 10 s)
        self.seed([run("gap", "2026-01-11", "running_outdoor", 3600.0, steady(140.0, 150.0, drop=(100, 101)))])
        session = self.by_id(decoupling_report(self.store, weeks=2, end=END))["gap"]
        self.assertEqual(session["exclusion_reason"], "sample_gap")

    def test_low_hr_coverage_is_insufficient(self):
        # HR missing after 1200 s: about 2/3 of the time is valid -> below the 80 % threshold
        self.seed([run("cov", "2026-01-11", "running_outdoor", 3600.0,
                       steady(140.0, 150.0, hr_missing_after=1200))])
        session = self.by_id(decoupling_report(self.store, weeks=2, end=END))["cov"]
        self.assertFalse(session["included"])
        self.assertEqual(session["exclusion_reason"], "insufficient_samples")

    def test_session_without_samples(self):
        self.seed([run("none", "2026-01-11", "running_outdoor", 3600.0, [])])
        session = self.by_id(decoupling_report(self.store, weeks=2, end=END))["none"]
        self.assertEqual(session["exclusion_reason"], "no_samples")

    def test_more_than_one_fit_session_is_excluded(self):
        self.seed([run("two", "2026-01-11", "running_outdoor", 3600.0, steady(140.0, 150.0), sessions=2)])
        session = self.by_id(decoupling_report(self.store, weeks=2, end=END))["two"]
        self.assertEqual(session["exclusion_reason"], "not_single_fit_session")

    def test_treadmill_separate_and_unspecified_excluded(self):
        self.seed([
            run("out", "2026-01-11", "running_outdoor", 3600.0, steady(140.0, 150.0)),
            run("tre", "2026-01-10", "running_treadmill", 3600.0, steady(140.0, 140.0)),
            run("unk", "2026-01-09", "running_unspecified", 3600.0, steady(140.0, 150.0)),
        ])
        report = decoupling_report(self.store, weeks=2, end=END)
        self.assertEqual(report["groups"]["outdoor"]["summary"]["sessions"], 1)
        self.assertEqual(report["groups"]["treadmill"]["summary"]["sessions"], 1)
        self.assertEqual(report["groups"]["all"]["summary"]["sessions"], 2)
        self.assertEqual(self.by_id(report)["unk"]["exclusion_reason"], "unspecified_category")

    def test_weekly_median_needs_four_sessions(self):
        days = ["2026-01-05", "2026-01-06", "2026-01-07"]
        self.seed([run(f"w{i}", day, "running_outdoor", 3600.0, steady(140.0, 150.0))
                   for i, day in enumerate(days)])
        weekly = decoupling_report(self.store, weeks=1, end=END)["groups"]["outdoor"]["weekly"]
        self.assertIsNone(weekly[0]["median_decoupling_pct"])
        self.assertEqual(weekly[0]["reason"], "insufficient_samples")

        self.seed([run("w9", "2026-01-08", "running_outdoor", 3600.0, steady(140.0, 150.0))])
        weekly = decoupling_report(self.store, weeks=1, end=END)["groups"]["outdoor"]["weekly"]
        self.assertEqual(weekly[0]["median_decoupling_pct"], 6.7)
        self.assertIsNone(weekly[0]["reason"])

    def test_empty_database(self):
        self.seed([])
        report = decoupling_report(self.store, weeks=2, end=END)
        self.assertEqual(report["sessions"], [])
        self.assertIsNone(report["groups"]["all"]["summary"]["median_decoupling_pct"])

    def test_invalid_weeks(self):
        with self.assertRaises(ValueError):
            decoupling_report(self.store, weeks=53, end=END)


if __name__ == "__main__":
    unittest.main()
