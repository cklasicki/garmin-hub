from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
import tempfile
import threading
import unittest

import httpx

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import connection, import_cache
from garmin_hub.private_files import PrivateFileError
from garmin_hub.services import HubServices
from garmin_hub.sync_orchestration import SyncOrchestrator
from garmin_hub.web_api import PRODUCTION_HOSTS, create_app

TEST_HOSTS = PRODUCTION_HOSTS | {"testserver"}  # test-only host, never in production


def seed_data(store: ActivityStore) -> None:
    import_cache(store)
    with store.locked(), connection(store) as db, db:
        rows = [
            ("1001", "2030-05-01", "Synthetic Circuit", "crossfit", 1, 61.5),
            ("1002", "2030-04-30", "Synthetic Run", "running_outdoor", 1, 90.0),
            ("1003", "2030-04-28", "Synthetic Walk", "walking", 0, None),
        ]
        for aid, day, name, category, fit_count, load in rows:
            db.execute("INSERT INTO activities(activity_id,local_date,activity_name,category,classification_source,"
                       "detail_status,fit_status,fit_count,training_load) VALUES (?,?,?,?,?,?,?,?,?)",
                       (aid, day, name, category, "test", "ok", "cached_valid" if fit_count else "unavailable", fit_count, load))
        for aid, sport, timer, distance_m in (("1001", "training", 3200.0, None), ("1002", "running", 1800.0, 5000.0)):
            db.execute("INSERT INTO fit_imports VALUES (?,?,?,?,?)", (aid, "cache", "1/test", "decoded", None))
            db.execute("INSERT INTO fit_sessions(activity_id,seq,start_utc,end_utc,sport,sub_sport,timer_s,elapsed_s,"
                       "distance_m,average_hr_bpm,max_hr_bpm,average_speed_mps) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (aid, 1, "2030-04-30T07:00:00+00:00", "2030-04-30T08:00:00+00:00", sport, "generic", timer,
                        timer + 20, distance_m, 142.0, 168.0, 2.8 if distance_m else None))
        db.execute("INSERT INTO fit_laps(activity_id,seq,timer_s,distance_m,average_hr_bpm,max_hr_bpm) VALUES (?,?,?,?,?,?)",
                   ("1002", 1, 900.0, 2500.0, 140.0, 155.0))
        for seq, stamp, hr, speed in ((1, "2030-04-30T07:00:00+00:00", 120, 2.4),
                                      (2, "2030-04-30T07:00:05+00:00", 125, 2.6),
                                      (3, "2030-04-30T07:00:25+00:00", 140, 2.9)):
            db.execute("INSERT INTO fit_records(activity_id,seq,timestamp_utc,speed_mps,hr_bpm) VALUES (?,?,?,?,?)",
                       ("1002", seq, stamp, speed, hr))
        db.execute("INSERT OR REPLACE INTO metadata VALUES ('last_sync_status','complete')")
        db.execute("INSERT OR REPLACE INTO metadata VALUES ('last_import_status','complete')")


class DashboardApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.store = ActivityStore(self.data_dir)
        seed_data(self.store)
        self.app = create_app(self.data_dir, Path(self.tmp.name) / "no-front-end", allowed_hosts=TEST_HOSTS)

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, method: str, path: str, **kwargs):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                         base_url="http://testserver") as client:
                return await client.request(method, path, **kwargs)
        return asyncio.run(run())

    def test_dashboard_sums_only_known_fit_metrics_and_preserves_nulls(self):
        response = self.request("GET", "/api/v1/dashboard?start_date=2030-04-28&end_date=2030-05-01")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["summary"]["activities"], 3)
        self.assertEqual(payload["summary"]["distance_m"], {
            "known_sum": 5000.0, "known_activities": 1, "missing_activities": 2,
        })
        self.assertEqual(payload["summary"]["training_load"]["known_sum"], 151.5)
        self.assertEqual(payload["freshness"]["last_sync_status"], "complete")
        self.assertEqual(payload["goal"]["status"], "unconfigured")

    def test_legacy_goal_endpoint_uses_private_sqlite_and_can_be_cleared(self):
        created = self.request("PUT", "/api/v1/goal", json={
            "goal_type": "10k", "event_name": "Synthetic race", "event_date": "2030-05-01",
            "target_time_s": 2700,
        })
        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["goal"]["target_time_s"], 2700)
        self.assertEqual(self.request("GET", "/api/v1/goal").json()["status"], "configured")
        with connection(self.store) as db:
            self.assertEqual(db.execute("SELECT target_time_s FROM training_goals WHERE is_primary=1").fetchone()[0], 2700)
        self.assertEqual(self.request("DELETE", "/api/v1/goal").json(), {"status": "unconfigured", "goal": None})
        invalid = self.request("PUT", "/api/v1/goal", json={
            "goal_type": "unknown", "event_name": "Goal", "event_date": "2030-05-01", "target_time_s": 1,
        })
        self.assertEqual(invalid.status_code, 422)

    def test_activity_filters_sort_and_pagination_are_deterministic(self):
        response = self.request("GET", "/api/v1/activities?category=running_outdoor&fit=available&page_size=1")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["activity_id"], "1002")
        self.assertEqual(payload["categories"], ["crossfit", "running_outdoor", "walking"])
        escaped = self.request("GET", "/api/v1/activities?search=%25")
        self.assertEqual(escaped.json()["total"], 0)
        bad_range = self.request("GET", "/api/v1/activities?start_date=2030-05-01&end_date=2030-04-01")
        self.assertEqual(bad_range.status_code, 422)

    def test_detail_keeps_gap_and_reports_fit_status(self):
        response = self.request("GET", "/api/v1/activities/1002")
        self.assertEqual(response.status_code, 200)
        payload = response.json()["fit"]
        self.assertEqual(payload["status"], "decoded")
        self.assertEqual(payload["record_count"], 3)
        self.assertEqual(payload["gaps"][0]["duration_s"], 20.0)
        self.assertTrue(payload["records"][2]["gap_before"])
        self.assertEqual(len(payload["laps"]), 1)
        self.assertEqual(self.request("GET", "/api/v1/activities/9999").status_code, 404)

    def test_dashboard_range_is_bounded_and_static_app_has_spa_fallback(self):
        too_wide = self.request("GET", "/api/v1/dashboard?start_date=2024-01-01&end_date=2030-05-01")
        self.assertEqual(too_wide.status_code, 422)
        frontend = Path(self.tmp.name) / "frontend"
        (frontend / "assets").mkdir(parents=True)
        (frontend / "index.html").write_text("<main>dashboard bundle</main>", encoding="utf-8")
        (frontend / "assets" / "app.js").write_text("console.log('app')", encoding="utf-8")
        self.app = create_app(self.data_dir, frontend, allowed_hosts=TEST_HOSTS)
        self.assertIn("dashboard bundle", self.request("GET", "/").text)
        self.assertIn("dashboard bundle", self.request("GET", "/activities/1002").text)
        self.assertEqual(self.request("GET", "/assets/app.js").status_code, 200)

    def test_request_guard_rejects_non_local_host_and_cross_site_post(self):
        remote_host = self.request("GET", "/api/v1/health", headers={"host": "remote.example"})
        self.assertEqual(remote_host.status_code, 400)
        cross_site = self.request("POST", "/api/v1/sync", headers={"origin": "https://evil.example"},
                                  json={"days": 30})
        self.assertEqual(cross_site.status_code, 403)

    def test_store_lock_is_reentrant_for_same_store_only(self):
        with self.store.orchestration_locked():
            with self.store.locked():
                self.assertTrue(True)
            with self.assertRaises(PrivateFileError):
                with ActivityStore(self.data_dir).locked():
                    pass


class SyncOrchestratorTests(unittest.TestCase):
    def test_only_one_manual_job_runs_and_status_has_safe_stages(self):
        tmp = tempfile.TemporaryDirectory()
        store = ActivityStore(Path(tmp.name) / "data")
        entered = threading.Event()
        release = threading.Event()

        class FakeClient:
            def authenticate(self, key):
                self.key_seen = key

        class FakeServices:
            def __init__(self):
                self.store = store

            def sync_activities(self, client, *, days, progress):
                entered.set()
                release.wait(timeout=2)
                progress(1, 1)
                return {"status": "complete", "counts": {"summaries_saved": 1}}

            def fit_import(self): return {"status": "complete", "counts": {"decoded": 1}}
            def sync_recovery(self, client, *, days): return {"status": "complete", "sources": {}}
            def sync_heart_rate_zones(self, client): return {"status": "complete", "profiles": 2}

        orchestrator = SyncOrchestrator(FakeServices(), client_factory=FakeClient, key_loader=lambda: "test-key")
        initial = orchestrator.start(days=14)
        self.assertEqual(initial["status"], "running")
        self.assertTrue(entered.wait(timeout=1))
        with self.assertRaises(RuntimeError):
            orchestrator.start(days=7)
        release.set()
        for _ in range(100):
            if orchestrator.status()["status"] != "running":
                break
            threading.Event().wait(0.01)
        status = orchestrator.status()
        self.assertEqual(status["status"], "complete")
        self.assertEqual(status["stages"]["zones"]["result"]["profiles"], 2)
        self.assertEqual(status["stages"]["export"]["status"], "skipped")
        self.assertNotIn("test-key", str(status))
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
