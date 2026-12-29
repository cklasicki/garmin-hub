from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from garmin_hub.activity_store import ActivityStore
from garmin_hub.services import HubServices


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.services = HubServices(ActivityStore(Path(self.tmp.name) / "data"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_service_methods_keep_existing_offline_contracts(self):
        self.services.import_cached_activities()
        status = self.services.database_status()
        self.assertEqual(status["schema_version"], 4)
        report = self.services.weekly_report(weeks=2, end=date(2026, 12, 28))
        self.assertEqual(report["end_date"], "2026-12-28")
        context = self.services.training_context(days=7, end=date(2026, 12, 28))
        self.assertEqual(context["schema_version"], 1)
        exported = json.loads(Path(context["path"]).read_text(encoding="utf-8"))
        self.assertEqual(exported["period"]["from"], "2026-12-22")

    def test_service_validates_public_limits(self):
        with self.assertRaises(ValueError):
            self.services.fit_summary(0)
        with self.assertRaises(ValueError):
            self.services.training_context(31)
        with self.assertRaises(ValueError):
            self.services.weekly_report(53)


if __name__ == "__main__":
    unittest.main()
