from __future__ import annotations

from datetime import date
from pathlib import Path
import tempfile
import unittest

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import connection, import_cache
from garmin_hub.training_goal import set_goal
from garmin_hub.training_planning import (
    active_goal, archive_goal, calendar_data, clear_manual_match, create_cycle,
    create_goal, create_plan, get_feedback, get_profile, list_goals, manual_match,
    save_feedback, save_profile, save_workout, update_cycle, update_goal,
)


class TrainingPlanningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ActivityStore(Path(self.tmp.name) / "data")
        import_cache(self.store)
        with connection(self.store) as db, db:
            for aid, day, category, name in (
                ("run-a", "2030-04-30", "running_outdoor", "Synthetic Run A"),
                ("run-b", "2030-04-30", "running_outdoor", "Synthetic Run B"),
                ("crossfit-a", "2030-04-30", "crossfit", "Synthetic Circuit"),
            ):
                db.execute("INSERT INTO activities(activity_id,local_date,activity_name,category,classification_source,"
                           "detail_status,fit_status,fit_count) VALUES (?,?,?,?,?,?,?,?)",
                           (aid, day, name, category, "test", "ok", "unavailable", 0))

    def goal(self, name="Synthetic race", *, primary=False, priority=3):
        return create_goal(self.store, goal_type="half_marathon", event_name=name,
                           event_date=date(2030, 6, 20), distance_m=21097.5,
                           target_time_s=6900, priority=priority, is_primary=primary)

    def test_existing_single_goal_is_imported_once_into_goals_table(self):
        set_goal(self.store, goal_type="10k", event_name="Synthetic legacy goal",
                 event_date=date(2030, 5, 1), target_time_s=2700)
        goals = list_goals(self.store)["items"]
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["goal_id"], "legacy-default")
        self.assertEqual(active_goal(self.store)["goal"]["event_name"], "Synthetic legacy goal")
        self.assertEqual(len(list_goals(self.store)["items"]), 1)

    def test_profile_roundtrip_validates_availability_and_preserves_nulls(self):
        self.assertFalse(get_profile(self.store)["configured"])
        saved = save_profile(self.store, {
            "available_days": ["mon", "wed", "sat"], "sessions_per_week": 4,
            "preferred_times": ["morning"], "preferences": ["easy trails"],
            "limitations": ["synthetic shoulder limit"], "supplementary_sports": ["crossfit"],
        })
        self.assertTrue(saved["configured"])
        self.assertEqual(get_profile(self.store)["profile"]["sessions_per_week"], 4)
        with self.assertRaises(ValueError):
            save_profile(self.store, {"available_days": ["mon", "mon"]})

    def test_multiple_goals_primary_selection_and_archive_fallback(self):
        first = self.goal("Synthetic first")
        second = self.goal("Synthetic priority", primary=True, priority=1)
        self.assertTrue(second["is_primary"])
        self.assertFalse(next(x for x in list_goals(self.store)["items"] if x["goal_id"] == first["goal_id"])["is_primary"])
        self.assertEqual(active_goal(self.store)["goal"]["event_name"], "Synthetic priority")
        archived = archive_goal(self.store, second["goal_id"])
        self.assertEqual(archived["status"], "archived")
        self.assertEqual(active_goal(self.store)["goal"]["event_name"], "Synthetic first")
        updated = update_goal(self.store, first["goal_id"], goal_type="10k", event_name="Synthetic updated",
                              event_date=date(2030, 5, 1), distance_m=10000, target_time_s=3000,
                              priority=2, status="active", is_primary=True)
        self.assertTrue(updated["is_primary"])

    def test_periodization_hierarchy_and_date_bounds(self):
        goal = self.goal()
        plan = create_plan(self.store, goal_id=goal["goal_id"], title="Synthetic plan", status="active")
        macro = create_cycle(self.store, plan_id=plan["plan_id"], cycle_type="macro", title="Synthetic macro",
                             start_date=date(2030, 1, 1), end_date=date(2030, 12, 31))
        phase = create_cycle(self.store, plan_id=plan["plan_id"], cycle_type="phase", title="Synthetic base phase",
                             start_date=date(2030, 2, 1), end_date=date(2030, 5, 31), parent_id=macro["cycle_id"])
        meso = create_cycle(self.store, plan_id=plan["plan_id"], cycle_type="meso", title="Synthetic build",
                            start_date=date(2030, 3, 1), end_date=date(2030, 4, 30), parent_id=phase["cycle_id"])
        create_cycle(self.store, plan_id=plan["plan_id"], cycle_type="micro", title="Synthetic week",
                     start_date=date(2030, 3, 2), end_date=date(2030, 3, 8), parent_id=meso["cycle_id"])
        with self.assertRaises(ValueError):
            create_cycle(self.store, plan_id=plan["plan_id"], cycle_type="phase", title="Outside parent",
                         start_date=date(2029, 12, 1), end_date=date(2030, 2, 1), parent_id=macro["cycle_id"])
        with self.assertRaises(ValueError):
            update_cycle(self.store, meso["cycle_id"], cycle_type="meso", title="Too short",
                         start_date=date(2030, 3, 1), end_date=date(2030, 3, 3), parent_id=phase["cycle_id"])
        with self.assertRaises(ValueError):
            update_cycle(self.store, phase["cycle_id"], cycle_type="meso", title="Break hierarchy",
                         start_date=date(2030, 2, 1), end_date=date(2030, 5, 31), parent_id=macro["cycle_id"])
        with self.assertRaises(ValueError):
            update_cycle(self.store, macro["cycle_id"], cycle_type="phase", title="Self parent",
                         start_date=date(2030, 1, 1), end_date=date(2030, 12, 31), parent_id=macro["cycle_id"])

    def test_structured_workout_roundtrip_and_repeat_validation(self):
        goal = self.goal()
        plan = create_plan(self.store, goal_id=goal["goal_id"], title="Synthetic plan")
        workout = save_workout(self.store, plan_id=plan["plan_id"], local_date=date(2030, 4, 30),
                               sport="running", name="Synthetic intervals", steps=[
                                   {"type": "warmup", "duration_s": 600},
                                   {"type": "repeat", "repeat_count": 3, "steps": [
                                       {"type": "work", "distance_m": 800,
                                        "target": {"type": "pace", "unit": "s_per_km", "min": 290, "max": 310}},
                                       {"type": "recovery", "duration_s": 120},
                                   ]},
                                   {"type": "cooldown", "duration_s": 480},
                               ])
        self.assertEqual(workout["steps"][1]["repeat_count"], 3)
        self.assertEqual(workout["steps"][1]["steps"][0]["target"]["unit"], "s_per_km")
        with self.assertRaises(ValueError):
            save_workout(self.store, plan_id=plan["plan_id"], local_date=date(2030, 4, 30),
                         sport="running", name="Invalid repeat", steps=[
                             {"type": "repeat", "repeat_count": 1, "steps":[{"type":"work","duration_s":60}]}
                         ])

    def test_matching_avoids_ambiguous_auto_match_and_allows_manual_resolution(self):
        goal = self.goal()
        plan = create_plan(self.store, goal_id=goal["goal_id"], title="Synthetic plan")
        workout = save_workout(self.store, plan_id=plan["plan_id"], local_date=date(2030, 4, 30),
                               sport="running", name="Synthetic run", steps=[{"type":"work","distance_m":5000}])
        report = calendar_data(self.store, date(2030, 4, 30), date(2030, 4, 30))["matches"]
        self.assertEqual(report["items"][0]["status"], "ambiguous")
        self.assertEqual(len(report["items"][0]["candidates"]), 2)
        manual_match(self.store, workout["workout_id"], "run-a")
        report = calendar_data(self.store, date(2030, 4, 30), date(2030, 4, 30))["matches"]
        self.assertEqual(report["items"][0]["status"], "matched_manual")
        with self.assertRaises(ValueError):
            other = save_workout(self.store, plan_id=plan["plan_id"], local_date=date(2030, 4, 30),
                                 sport="running", name="Synthetic second run", steps=[{"type":"work","distance_m":5000}])
            manual_match(self.store, other["workout_id"], "run-a")
        clear_manual_match(self.store, workout["workout_id"])
        report = calendar_data(self.store, date(2030, 4, 30), date(2030, 4, 30))["matches"]
        self.assertEqual(report["summary"]["ambiguous"], 2)

    def test_feedback_is_editable_by_activity_id_for_multiple_same_day_sessions(self):
        first = save_feedback(self.store, "run-a", rpe=6, mood="good", fatigue=3, pain=0, notes="steady")
        second = save_feedback(self.store, "run-b", rpe=7, mood="tired", fatigue=5, pain=1, notes="synthetic note")
        self.assertEqual(first["local_date"], second["local_date"])
        edited = save_feedback(self.store, "run-a", rpe=5, mood="great", fatigue=2, pain=0, notes="edited")
        self.assertEqual(edited["rpe"], 5)
        self.assertEqual(get_feedback(self.store, "run-b")["feedback"]["notes"], "synthetic note")
        with self.assertRaises(ValueError):
            save_feedback(self.store, "run-a", rpe=11, mood=None, fatigue=None, pain=None)


if __name__ == "__main__":
    unittest.main()
