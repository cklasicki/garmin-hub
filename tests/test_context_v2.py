"""Training context v2 acceptance tests on a synthetic local store (no network, temp dirs only)."""
import copy
import json
import stat
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from garmin_hub.activity_store import ActivityStore
from garmin_hub.context_budget import trim_to_budget
from garmin_hub.context_schema_v2 import validate_context_v2
from garmin_hub.context_v2 import export_context_v2, validate_saved_v2
from garmin_hub.database import connection, import_cache
from garmin_hub.fit_analytics import import_fit
from garmin_hub.private_files import PrivateFileError
from garmin_hub.recovery import sync_recovery
from garmin_hub.services import HubServices
from garmin_hub.training_analytics import sync_zones
from garmin_hub.training_summary_schema import read_training_summary
from test_activity_sync import activity
from test_fit_analytics import MESSAGES, synthetic_fit
from test_recovery import FakeHealth
from test_training_analytics import Client, profile

END = date(2026, 1, 7)
OLD_DAY = "2025-11-10"
SECRET = ("SENTINEL_V2_LIMIT", "SENTINEL_V2_PREF", "SENTINEL_V2_NAME", "SENTINEL_V2_NOTE", "SENTINEL_V2_EVENT", "SENTINEL_V2_PLAN",
          "SENTINEL_V2_LAT", "SENTINEL_V2_TOKEN", "987654321", "987654322", "51.123456")


class ContextV2Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ActivityStore(Path(temp.name) / "data")
        self.store.prepare()
        self.services = HubServices(self.store)

    def set_metadata(self, key, value):
        with self.store.locked(), connection(self.store) as db, db:
            db.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES (?,?)", (key, value))

    def populate(self):
        self.store.summary("987654321", activity(987654321, "running", "SENTINEL_V2_NAME", day=END.isoformat(),
                                                 startLatitude=51.123456, activityTrainingLoad=50,
                                                 hrTimeInZone_1=20))
        self.store.save_fit("987654321", synthetic_fit())
        with patch("garmin_hub.fit_analytics.sdk_version", return_value="test"), \
             patch("garmin_hub.fit_analytics.decode", return_value=MESSAGES):
            import_fit(self.store)
        # Older activity without FIT: only summary totals, no training load (must stay missing, not zero).
        self.store.summary("987654322", activity(987654322, "running", "Example Run", day=OLD_DAY))
        sync_recovery(FakeHealth(), self.store, days=7, end=END)
        sync_zones(Client([profile()]), self.store)
        import_cache(self.store)
        self.set_metadata("last_sync_end_date", END.isoformat())
        self.set_metadata("last_sync_start_date", (END - timedelta(days=6)).isoformat())
        self.set_metadata("last_sync_status", "complete")
        self.services.save_activity_feedback("987654321", rpe=6, mood="good", fatigue=3, pain=0,
                                             notes="SENTINEL_V2_NOTE")
        self.services.set_training_goal(goal_type="10k", event_name="SENTINEL_V2_EVENT",
                                        event_date=END + timedelta(days=60), target_time_s=3000)
        self.services.save_athlete_profile({"available_days": ["mon", "thu"], "sessions_per_week": 4,
                                            "limitations": ["SENTINEL_V2_LIMIT"], "preferences": ["SENTINEL_V2_PREF"]})
        goal_id = self.services.training_goals()["items"][0]["goal_id"]
        plan = self.services.create_training_plan(goal_id=goal_id, title="SENTINEL_V2_PLAN")
        self.services.create_training_cycle(plan_id=plan["plan_id"], cycle_type="macro", title="Example Block",
                                            start_date=END, end_date=END + timedelta(days=30))
        self.services.save_planned_workout(plan_id=plan["plan_id"], local_date=END + timedelta(days=10),
                                           sport="rest", name="Example Rest", steps=[])

    def export(self, **kwargs):
        return export_context_v2(self.store, **{"days": 7, "end": END, **kwargs})

    def test_complete_export_is_valid_private_and_pseudonymous(self):
        self.populate()
        result = self.export()
        raw = Path(result["path"]).read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(result["activities"], 1)
        self.assertEqual(result["plans"], 1)
        self.assertEqual(data["activities"][0]["ref"], "a0001")
        self.assertEqual(data["plans"]["items"][0]["ref"], "p0001")
        for token in SECRET:
            self.assertNotIn(token, raw)
        for key in ("activity_id", "latitude", "longitude", "deviceId", "notes", "event_name", "title"):
            self.assertNotIn(f'"{key}"', raw)
        self.assertEqual(stat.S_IMODE(Path(result["path"]).stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(Path(result["path"]).parent.stat().st_mode), 0o700)
        self.assertEqual(validate_saved_v2(self.store)["status"], "valid")
        self.assertEqual(Path(result["path"]).name, "training-context-v2.json")

    def test_feedback_has_scales_but_no_free_text(self):
        self.populate()
        data = json.loads(Path(self.export()["path"]).read_text())
        feedback = data["activities"][0]["feedback"]
        self.assertEqual(feedback, {"status": "recorded", "rpe": 6, "mood": "good", "fatigue": 3, "pain": 0})
        self.assertNotIn("notes", json.dumps(data))

    def test_goal_plans_and_future_planned_week_are_exported(self):
        self.populate()
        data = json.loads(Path(self.export()["path"]).read_text())
        self.assertEqual(data["athlete"]["goal"]["status"], "configured")
        self.assertEqual(data["athlete"]["goal"]["days_to_event"], 60)
        self.assertEqual(data["athlete"]["profile"], {"configured": True, "sessions_per_week": 4,
                                                      "available_days_count": 2})
        self.assertEqual(data["plans"]["items"][0]["cycles"][0]["cycle_type"], "macro")
        weeks = [w for w in data["plans"]["planned_weeks"] if w["planned"]]
        self.assertEqual(len(weeks), 1)
        self.assertEqual(weeks[0]["by_sport"]["rest"], 1)
        self.assertGreater(weeks[0]["week_start"], END.isoformat())

    def test_missing_values_stay_null_and_counted(self):
        self.populate()
        data = json.loads(Path(self.export(days=30)["path"]).read_text())
        history = data["training_history"]["months"]
        self.assertEqual([m["period"] for m in history], ["2025-11"])
        self.assertEqual(history[0]["training_load"]["known_sum"], None)
        self.assertEqual(history[0]["training_load"]["missing_activities"], 1)
        self.assertEqual(sum(history[0]["category_counts"].values()), 1)
        self.assertIsNone(history[0]["distance_m"]["known_sum"])
        self.assertEqual(data["activities"][0]["garmin_reported_zone_s"]["z2_s"], None)

    def test_history_summary_is_refreshed_on_import(self):
        self.populate()
        with self.store.locked(), connection(self.store, create=False) as db:
            rows = read_training_summary(db, before="2026-01")
        self.assertEqual([r["period"] for r in rows], ["2025-11"])
        self.store.summary("987654323", activity(987654323, "running", "Example Run", day="2025-10-03"))
        import_cache(self.store)
        with self.store.locked(), connection(self.store, create=False) as db:
            rows = read_training_summary(db, before="2026-01")
        self.assertEqual([r["period"] for r in rows], ["2025-10", "2025-11"])

    def test_stale_source_fails_export_without_writing(self):
        self.populate()
        self.set_metadata("last_sync_end_date", (END - timedelta(days=5)).isoformat())
        with self.assertRaises(PrivateFileError) as ctx:
            self.export()
        self.assertIn("activities", str(ctx.exception))
        self.assertFalse((self.store.root / "exports" / "training-context-v2.json").exists())

    def test_missing_sync_is_reported_not_zeroed(self):
        self.populate()
        with self.store.locked(), connection(self.store) as db, db:
            db.execute("DELETE FROM metadata WHERE key='last_sync_end_date'")
        data = json.loads(Path(self.export()["path"]).read_text())
        states = {row["source"]: row["status"] for row in data["source_freshness"]}
        self.assertEqual(states["activities"], "missing")
        self.assertEqual(states["wellness"], "fresh")

    def test_budget_trims_in_documented_order_and_reports_it(self):
        self.populate()
        full = self.export(days=30)
        small = self.export(days=30, max_chars=20000)
        self.assertLessEqual(small["chars"], 20000)
        data = json.loads(Path(small["path"]).read_text())
        trimmed = data["coverage"]["budget"]["trimmed"]
        self.assertGreater(full["chars"], small["chars"])
        self.assertGreater(trimmed["laps_older"] + trimmed["laps_recent"] + trimmed["wellness_days"]
                           + trimmed["planned_weeks"] + trimmed["history_months"], 0)
        self.assertEqual(data["activities"][0]["ref"], "a0001")
        self.assertEqual(len(data["wellness_daily"]), 30)

    def test_budget_failure_is_explicit(self):
        self.populate()
        with self.assertRaises(PrivateFileError):
            self.export(days=30, max_chars=5000)

    def test_validator_rejects_unknown_keys_bad_types_and_duplicates(self):
        self.populate()
        valid = json.loads(Path(self.export()["path"]).read_text())
        validate_context_v2(copy.deepcopy(valid))
        cases = {
            "unknown_key": lambda d: d["activities"][0].update(latitude=51.1),
            "free_text": lambda d: d["activities"][0]["feedback"].update(notes="x"),
            "bad_type": lambda d: d["period"].update(days="7"),
            "missing_key": lambda d: d.pop("semantics"),
            "duplicate_ref": lambda d: d["activities"].append(copy.deepcopy(d["activities"][0])),
            "bad_plan_ref": lambda d: d["plans"]["items"][0].update(ref="ID-1"),
            "window_mismatch": lambda d: d["period"].update(through="2026-02-01"),
            "history_not_before_window": lambda d: d["training_history"]["months"].append(
                {**copy.deepcopy(d["training_history"]["months"][0]), "period": "2026-01"}),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                broken = copy.deepcopy(valid)
                mutate(broken)
                with self.assertRaises(PrivateFileError):
                    validate_context_v2(broken)

    def test_budget_trim_keeps_valid_calendar(self):
        self.populate()
        data = json.loads(Path(self.export()["path"]).read_text())
        for day in data["wellness_daily"]:
            day["sources"] = []
        trim_to_budget(data, 60000)
        validate_context_v2(data)

    def test_cli_defaults_to_v2_and_v1_is_kept(self):
        self.populate()
        from garmin_hub.cli import main
        base = ["export", "--data-dir", str(self.store.root)]
        with patch("garmin_hub.cli.load_key", side_effect=AssertionError("network")), \
             patch("garmin_hub.cli.Client", side_effect=AssertionError("network")):
            self.assertEqual(main(base + ["chatgpt", "--days", "7", "--end-date", END.isoformat()]), 0)
            self.assertTrue((self.store.root / "exports" / "training-context-v2.json").exists())
            self.assertEqual(main(base + ["validate"]), 0)
            self.assertEqual(main(base + ["chatgpt", "--context-version", "1", "--days", "7",
                                          "--end-date", END.isoformat()]), 0)
            self.assertEqual(main(base + ["validate", "--context-version", "1"]), 0)
            with self.assertRaises(SystemExit):
                main(base + ["chatgpt", "--context-version", "1", "--max-chars", "9000"])


class ContextV2MigrationTests(unittest.TestCase):
    def test_empty_database_migrates_to_schema_7_with_summary_table(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = ActivityStore(Path(temp.name) / "data")
        with store.locked(), connection(store) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)
            self.assertIsNotNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='training_summary'").fetchone())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM training_summary").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
