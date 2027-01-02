from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest

try:
    import httpx
    from garmin_hub.web_api import create_app
except ImportError:  # web extra is optional for base installs
    httpx = None
    create_app = None

from garmin_hub.database import connection, import_cache
from garmin_hub.activity_store import ActivityStore


@unittest.skipIf(httpx is None, "install the development extra")
class WebApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        import_cache(ActivityStore(self.data_dir))
        self.app = create_app(self.data_dir)

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, method: str, path: str, *, json: dict | None = None):
        async def request():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://testserver",
            ) as client:
                return await client.request(method, path, json=json)

        return asyncio.run(request())

    def get(self, path: str):
        return self.request("GET", path)

    def test_health_is_local_and_has_no_user_data(self):
        response = self.get("/api/v1/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_dashboard_status_uses_shared_database_service(self):
        response = self.get("/api/v1/status")
        self.assertEqual(response.status_code, 200)
        status = response.json()
        self.assertEqual(status["schema_version"], 6)
        self.assertEqual(status["total"], 0)
        self.assertIn("classification", status)

    def test_missing_database_is_reported_without_initializing_it(self):
        client = httpx.AsyncClient
        app = create_app(Path(self.tmp.name) / "not-initialized")

        async def request():
            async with client(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as session:
                return await session.get("/api/v1/status")

        response = asyncio.run(request())
        self.assertEqual(response.status_code, 503)
        self.assertFalse((Path(self.tmp.name) / "not-initialized" / "training.sqlite3").exists())

    def test_planning_and_feedback_api_roundtrip(self):
        profile = self.request("PUT", "/api/v1/profile", json={
            "available_days": ["mon", "wed", "sat"], "sessions_per_week": 4,
            "preferred_times": ["morning"], "preferences": ["easy runs"],
            "limitations": ["synthetic limitation"], "supplementary_sports": ["crossfit"],
        })
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.json()["profile"]["sessions_per_week"], 4)
        goal = self.request("POST", "/api/v1/goals", json={
            "goal_type": "half_marathon", "event_name": "Synthetic HM", "event_date": "2031-06-20",
            "distance_m": 21097.5, "target_time_s": 6900, "priority": 1, "is_primary": True,
        })
        self.assertEqual(goal.status_code, 201)
        plan = self.request("POST", "/api/v1/plans", json={
            "goal_id": goal.json()["goal_id"], "title": "Synthetic plan", "status": "active",
        })
        self.assertEqual(plan.status_code, 201)
        workout = self.request("POST", "/api/v1/workouts", json={
            "plan_id": plan.json()["plan_id"], "local_date": "2031-04-30", "sport": "running",
            "name": "Synthetic intervals", "steps": [{"type": "work", "distance_m": 800,
                "target": {"type": "pace", "unit": "s_per_km", "min": 290, "max": 310}}],
        })
        self.assertEqual(workout.status_code, 201)
        self.assertEqual(workout.json()["steps"][0]["target"]["unit"], "s_per_km")
        with connection(ActivityStore(self.data_dir)) as db, db:
            db.execute("INSERT INTO activities(activity_id,local_date,activity_name,category,classification_source,"
                       "detail_status,fit_status,fit_count) VALUES (?,?,?,?,?,?,?,?)",
                       ("synthetic-run", "2031-04-30", "Synthetic Run", "running_outdoor", "test",
                        "ok", "unavailable", 0))
        calendar = self.get("/api/v1/calendar?start_date=2031-04-30&end_date=2031-04-30")
        self.assertEqual(calendar.status_code, 200)
        self.assertEqual(calendar.json()["matches"]["items"][0]["status"], "matched_auto")
        feedback = self.request("PUT", "/api/v1/activities/synthetic-run/feedback", json={
            "rpe": 6, "mood": "good", "fatigue": 3, "pain": 0, "notes": "synthetic note",
        })
        self.assertEqual(feedback.status_code, 200)
        self.assertEqual(self.get("/api/v1/activities/synthetic-run/feedback").json()["feedback"]["rpe"], 6)
        invalid = self.request("PUT", "/api/v1/activities/synthetic-run/feedback", json={"rpe": 11})
        self.assertEqual(invalid.status_code, 422)


if __name__ == "__main__":
    unittest.main()
