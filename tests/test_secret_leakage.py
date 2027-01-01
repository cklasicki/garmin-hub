"""The Garmin key and token must never appear in API responses, headers or local files (synthetic values)."""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import httpx
    from garmin_hub.web_api import PRODUCTION_HOSTS, create_app
except ImportError:  # web extra is optional for base installs
    httpx = None
    create_app = None
    PRODUCTION_HOSTS = frozenset()

from garmin_hub.activity_store import ActivityStore
from garmin_hub.database import import_cache
from garmin_hub.safe_logging import operational_logger

SYNTHETIC_KEY = "SYNTHETIC_TEST_KEY_NOT_REAL"
SYNTHETIC_TOKEN = "eyJSYNTHETICHEADER.eyJSYNTHETICPAYLOAD.SYNTHETIC_SIGNATURE_NOT_REAL"
READ_PATHS = ("/api/v1/health", "/api/v1/settings", "/api/v1/status", "/api/v1/sync", "/api/v1/goal",
              "/api/v1/profile", "/api/v1/goals", "/api/v1/plans", "/api/v1/dashboard", "/")


@unittest.skipIf(httpx is None, "install the development extra")
class SecretLeakageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir(mode=0o700)
        patcher = patch.dict(os.environ, {"HOME": str(self.home), "GARMIN_API_KEY": SYNTHETIC_KEY})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.data_dir = Path(self.tmp.name) / "data"
        import_cache(ActivityStore(self.data_dir))

    def fetch(self, app, path):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                         base_url="http://127.0.0.1:8000") as client:
                return await client.get(path)
        return asyncio.run(run())

    def test_key_is_never_returned_by_api(self):
        app = create_app(self.data_dir)
        for path in READ_PATHS:
            with self.subTest(path=path):
                response = self.fetch(app, path)
                self.assertNotIn(SYNTHETIC_KEY, response.text)
                self.assertNotIn(SYNTHETIC_KEY, str(response.headers))
        settings = self.fetch(app, "/api/v1/settings").json()
        self.assertIs(settings["garmin_key_configured"], True)

    def test_key_and_token_are_not_written_to_local_logs_or_data_after_reads(self):
        token_file = self.home / ".cache" / "garmin-training-data-hub" / "access-token.json"
        token_file.parent.mkdir(parents=True, mode=0o700)
        token_file.write_text('{"access_token": "%s"}' % SYNTHETIC_TOKEN, encoding="utf-8")
        os.chmod(token_file, 0o600)
        logger = operational_logger(self.home / ".local" / "state" / "garmin-training-data-hub" / "client.log")
        logger.info("operation finished code=ok")
        for handler in logger.handlers:
            handler.close()
        app = create_app(self.data_dir)
        for path in READ_PATHS:
            response = self.fetch(app, path)
            self.assertNotIn(SYNTHETIC_TOKEN, response.text)
        for path in self.home.rglob("*"):
            if path.is_file() and path != token_file:
                data = path.read_bytes()
                self.assertNotIn(SYNTHETIC_KEY.encode(), data, str(path.name))
                self.assertNotIn(SYNTHETIC_TOKEN.encode(), data, str(path.name))
        for path in self.data_dir.rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                self.assertNotIn(SYNTHETIC_KEY.encode(), data, str(path.name))
                self.assertNotIn(SYNTHETIC_TOKEN.encode(), data, str(path.name))


if __name__ == "__main__":
    unittest.main()
