from __future__ import annotations

import asyncio
import re
import sqlite3
import tempfile
import time
from pathlib import Path
import unittest
from unittest.mock import patch

try:
    import httpx
    from fastapi.routing import APIRoute
    from garmin_hub.web_api import PRODUCTION_HOSTS, create_app
except ImportError:  # web extra is optional for base installs
    httpx = None
    create_app = None
    APIRoute = None
    PRODUCTION_HOSTS = frozenset()

from garmin_hub.database import connection, import_cache
from garmin_hub.activity_store import ActivityStore

# "testserver" is a test-only host; production allowlist never contains it.
TEST_HOSTS = PRODUCTION_HOSTS | {"testserver"}
SYNTHETIC_ORIGIN_SENTINEL = "SENTINEL_NOT_EXPORTED_ORIGIN"


def db_snapshot(data_dir: Path) -> tuple:
    """Content of every table plus file listing of the data directory."""
    tables = {}
    db_path = data_dir / "training.sqlite3"
    if db_path.exists():
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            for name in names:
                tables[name] = sorted(repr(row) for row in db.execute(f'SELECT * FROM "{name}"'))
    files = sorted((str(path.relative_to(data_dir)), path.stat().st_size, path.stat().st_mtime_ns)
                   for path in data_dir.rglob("*") if path.is_file())
    return tables, files


@unittest.skipIf(httpx is None, "install the development extra")
class WebApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        import_cache(ActivityStore(self.data_dir))
        self.app = create_app(self.data_dir, allowed_hosts=TEST_HOSTS)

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
        self.assertEqual(status["schema_version"], 7)
        self.assertEqual(status["total"], 0)
        self.assertIn("classification", status)

    def test_missing_database_is_reported_without_initializing_it(self):
        client = httpx.AsyncClient
        app = create_app(Path(self.tmp.name) / "not-initialized", allowed_hosts=TEST_HOSTS)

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


@unittest.skipIf(httpx is None, "install the development extra")
class LocalGuardTests(unittest.TestCase):
    """Host/Origin allowlist, CORS absence, security headers and sanitized errors."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        import_cache(ActivityStore(self.data_dir))
        self.app = create_app(self.data_dir, allowed_hosts=TEST_HOSTS)
        self.addCleanup(self.tmp.cleanup)

    def send(self, method: str, path: str, *, host: str = "testserver", headers: dict | None = None,
             json: dict | None = None, app=None, raise_app_exceptions: bool = True):
        merged = {"host": host, **(headers or {})}

        async def run():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app or self.app, raise_app_exceptions=raise_app_exceptions),
                base_url=f"http://{host}",
            ) as client:
                return await client.request(method, path, json=json, headers=merged)

        return asyncio.run(run())

    def mutating_routes(self):
        routes = []
        for route in self.app.routes:
            if isinstance(route, APIRoute):
                for method in sorted(route.methods & {"POST", "PUT", "PATCH", "DELETE"}):
                    routes.append((method, re.sub(r"\{[^}]+\}", "synthetic-id", route.path)))
        return routes

    def test_mutating_routes_are_discovered(self):
        self.assertGreaterEqual(len(self.mutating_routes()), 15)

    def test_hostile_origins_are_rejected_on_every_mutating_route_without_db_change(self):
        before = db_snapshot(self.data_dir)
        hostile = [
            "http://evil.example", "null", "http://localhost:3000", "http://127.0.0.1:9999",
            "http://localhost:8000/path", "http://localhost:8000?q=1", "http://localhost:8000#frag",
            "http://user@localhost:8000", "ftp://localhost:8000", "http://localhost.evil.example",
            "", f"http://{SYNTHETIC_ORIGIN_SENTINEL}.example",
        ]
        routes = self.mutating_routes()
        self.assertTrue(routes)
        for method, path in routes:
            for origin in hostile:
                with self.subTest(method=method, path=path, origin=origin):
                    response = self.send(method, path, host="testserver", headers={"origin": origin}, json={})
                    self.assertEqual(response.status_code, 403)
                    self.assertNotIn(SYNTHETIC_ORIGIN_SENTINEL, response.text)
        self.assertEqual(db_snapshot(self.data_dir), before)

    def test_hostile_host_headers_are_rejected_on_every_mutating_route_without_db_change(self):
        before = db_snapshot(self.data_dir)
        hosts = ["evil.example", "localhost.evil.example", "user@localhost", "user@localhost:8000",
                 "localhost:99999", "", "localhost/path", "127.0.0.2"]
        for method, path in self.mutating_routes():
            for host in hosts:
                with self.subTest(method=method, path=path, host=host):
                    response = self.send(method, path, host=host or "x", headers={"host": host}, json={})
                    self.assertEqual(response.status_code, 400)
        self.assertEqual(db_snapshot(self.data_dir), before)

    def test_production_allowlist_rejects_testserver_and_accepts_loopback(self):
        app = create_app(self.data_dir)
        self.assertEqual(self.send("GET", "/api/v1/health", host="testserver", app=app).status_code, 400)
        self.assertEqual(self.send("GET", "/api/v1/health", host="127.0.0.1:8000", app=app).status_code, 200)
        self.assertEqual(self.send("GET", "/api/v1/health", host="localhost:8000", app=app).status_code, 200)
        self.assertEqual(self.send("GET", "/api/v1/health", host="[::1]:8000", app=app).status_code, 200)

    def test_origin_port_must_match_host_port(self):
        before = db_snapshot(self.data_dir)
        response = self.send("PUT", "/api/v1/profile", host="localhost:8000",
                             headers={"origin": "http://localhost:3000"}, json={})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(db_snapshot(self.data_dir), before)

    def test_same_origin_and_vite_dev_proxy_origin_are_accepted(self):
        for host, origin in (("127.0.0.1:8000", "http://127.0.0.1:8000"),
                             ("localhost:5173", "http://localhost:5173")):
            with self.subTest(host=host):
                response = self.send("PUT", "/api/v1/profile", host=host,
                                     headers={"origin": origin}, json={})
                self.assertEqual(response.status_code, 200)

    def test_requests_without_origin_are_not_blocked_by_origin_check(self):
        response = self.send("PUT", "/api/v1/profile", json={})
        self.assertEqual(response.status_code, 200)

    def test_no_cors_headers_for_any_origin(self):
        response = self.send("GET", "/api/v1/health", headers={"origin": "http://evil.example"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("access-control-allow-origin", response.headers)
        preflight = self.send("OPTIONS", "/api/v1/profile", headers={
            "origin": "http://evil.example", "access-control-request-method": "PUT"})
        self.assertNotIn("access-control-allow-origin", preflight.headers)

    def test_api_responses_are_not_cached_and_have_security_headers(self):
        response = self.send("GET", "/api/v1/dashboard?start_date=2031-01-01&end_date=2031-01-02")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertEqual(response.headers["x-frame-options"], "DENY")
        self.assertNotIn("content-security-policy", response.headers)

    def test_guard_rejections_also_carry_security_headers(self):
        response = self.send("GET", "/api/v1/health", host="evil.example")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-frame-options"], "DENY")

    def test_frontend_html_has_strict_csp_without_inline_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            (dist / "assets").mkdir(parents=True)
            (dist / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
            app = create_app(self.data_dir, frontend_dir=dist, allowed_hosts=TEST_HOSTS)
            response = self.send("GET", "/", app=app)
        self.assertEqual(response.status_code, 200)
        policy = response.headers["content-security-policy"]
        for directive in ("default-src 'self'", "script-src 'self'", "frame-ancestors 'none'",
                          "object-src 'none'", "base-uri 'none'", "form-action 'self'"):
            self.assertIn(directive, policy)
        self.assertNotIn("'unsafe-inline'", policy.split("style-src")[0])
        self.assertNotIn("unsafe-eval", policy)
        self.assertNotIn("script-src 'unsafe-inline'", policy)
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_unexpected_errors_are_sanitized(self):
        secret = "SENTINEL_NOT_EXPORTED_TRACE /home/synthetic/path"
        self.app.state.services.database_status = lambda: (_ for _ in ()).throw(RuntimeError(secret))
        response = self.send("GET", "/api/v1/status", raise_app_exceptions=False)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"detail": "Wewnętrzny błąd lokalnego serwera."})
        self.assertNotIn(secret, response.text)
        self.assertNotIn("Traceback", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_business_errors_do_not_echo_exception_text(self):
        response = self.send("GET", "/api/v1/activities/%2e%2e%2fsecret/feedback")
        self.assertIn(response.status_code, (404, 422))
        self.assertNotIn("Traceback", response.text)
        self.assertNotIn("File \"", response.text)

    def test_unknown_api_paths_return_json_404_not_the_spa(self):
        response = self.send("GET", "/api/docs")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "Nie znaleziono endpointu API."})
        self.assertEqual(self.send("GET", "/api/openapi.json").status_code, 404)

    def test_static_paths_cannot_escape_the_frontend_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / "dist"
            dist.mkdir()
            (dist / "index.html").write_text("<!doctype html>INDEX", encoding="utf-8")
            (root / "outside.txt").write_text("SENTINEL_OUTSIDE_DIST", encoding="utf-8")
            app = create_app(self.data_dir, frontend_dir=dist, allowed_hosts=TEST_HOSTS)
            for path in ("/../outside.txt", "/%2e%2e/outside.txt", "/..%2foutside.txt",
                         "/%2e%2e%2foutside.txt", "/%252e%252e/outside.txt", "/assets/../../outside.txt",
                         "/index.html/../../outside.txt"):
                with self.subTest(path=path):
                    response = self.send("GET", path, app=app)
                    self.assertNotIn("SENTINEL_OUTSIDE_DIST", response.text)

    def test_dev_api_docs_flag_is_off_by_default_and_opt_in(self):
        self.assertEqual(self.send("GET", "/api/docs").status_code, 404)
        self.assertEqual(self.send("GET", "/api/v1/settings").json()["api_docs_path"], None)
        dev = create_app(self.data_dir, allowed_hosts=TEST_HOSTS, dev_api_docs=True)
        self.assertEqual(self.send("GET", "/api/docs", app=dev).status_code, 200)
        self.assertEqual(self.send("GET", "/api/openapi.json", app=dev).status_code, 200)
        self.assertEqual(self.send("GET", "/api/v1/settings", app=dev).json()["api_docs_path"], "/api/docs")


@unittest.skipIf(httpx is None, "install the development extra")
class NoAutomaticPlanWritesTests(unittest.TestCase):
    """Sync and analytics must never create or change plans, goals, profiles or matches."""

    WRITE_METHODS = ("save_planned_workout", "update_planned_workout", "delete_planned_workout",
                     "create_training_plan", "create_training_cycle", "update_training_cycle",
                     "create_training_goal", "update_training_goal", "archive_training_goal",
                     "set_training_goal", "clear_training_goal", "save_athlete_profile",
                     "match_workout", "clear_workout_match", "save_activity_feedback")

    def test_sync_and_analytics_do_not_call_plan_write_services(self):
        from garmin_hub.services import HubServices
        from garmin_hub.sync_orchestration import SyncOrchestrator

        class EmptyClient:
            def authenticate(self, *args, **kwargs):
                return "exchange"

            def get_json(self, path, *, params=None):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            import_cache(ActivityStore(data_dir))
            services = HubServices(ActivityStore(data_dir))
            orchestrator = SyncOrchestrator(services, client_factory=EmptyClient,
                                            key_loader=lambda: "SYNTHETIC_TEST_KEY_NOT_REAL")
            app = create_app(data_dir, allowed_hosts=TEST_HOSTS)
            patches = [patch.object(HubServices, name, autospec=True) for name in self.WRITE_METHODS]
            mocks = [p.start() for p in patches]
            try:
                orchestrator.start(days=1)
                for _ in range(500):
                    if orchestrator.status()["status"] != "running":
                        break
                    time.sleep(0.01)
                for path in ("/api/v1/load", "/api/v1/running-efficiency", "/api/v1/aerobic-decoupling",
                             "/api/v1/recovery/dashboard", "/api/v1/dashboard"):
                    response = asyncio.run(self._get(app, path))
                    self.assertIn(response.status_code, (200, 503))
            finally:
                for p in patches:
                    p.stop()
            for name, mock in zip(self.WRITE_METHODS, mocks):
                with self.subTest(service=name):
                    mock.assert_not_called()

    @staticmethod
    async def _get(app, path):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            return await client.get(path)


if __name__ == "__main__":
    unittest.main()
