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

from garmin_hub.database import import_cache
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

    def get(self, path: str):
        async def request():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                base_url="http://testserver",
            ) as client:
                return await client.get(path)

        return asyncio.run(request())

    def test_health_is_local_and_has_no_user_data(self):
        response = self.get("/api/v1/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_dashboard_status_uses_shared_database_service(self):
        response = self.get("/api/v1/status")
        self.assertEqual(response.status_code, 200)
        status = response.json()
        self.assertEqual(status["schema_version"], 4)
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


if __name__ == "__main__":
    unittest.main()
