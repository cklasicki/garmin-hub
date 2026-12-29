"""WEB-021: 7/30/90-day activity history with partial pages and overlapping windows (synthetic data)."""

import argparse
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from garmin_hub.activity_store import ActivityStore
from garmin_hub.cli import sync_days
from garmin_hub.database import connection
from garmin_hub.api import ApiError
from garmin_hub.sync import MAX_ACTIVITY_SYNC_DAYS, sync_activities
from garmin_hub.sync_orchestration import SyncOrchestrator

TODAY = date(2026, 12, 29)


def activity(aid: int, day: date) -> dict:
    return {"activityId": aid, "activityType": {"typeKey": "running"}, "activityName": "Synthetic",
            "startTimeLocal": day.isoformat() + "T08:00:00"}


class PagedClient:
    """Returns activities newest-first, in pages capped below the requested limit."""

    def __init__(self, items, *, page_cap=7):
        self.items = sorted(items, key=lambda x: x["startTimeLocal"], reverse=True)
        self.page_cap = page_cap

    def authenticate(self, *args, **kwargs):
        return "exchange"

    def get_json(self, path, *, params=None):
        if "/search/activities" in path:
            start = params["start"]
            limit = min(params["limit"], self.page_cap)
            # Server-side date filter, as in the real API.
            matching = [x for x in self.items
                        if params["startDate"] <= x["startTimeLocal"][:10] <= params["endDate"]]
            return 200, matching[start:start + limit]
        aid = int(path.rsplit("/", 1)[-1])
        return 200, {"activityId": aid, "summaryDTO": {}}


class ExtendedHistoryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = ActivityStore(Path(self._tmp.name) / "data")

    def tearDown(self):
        self._tmp.cleanup()

    def _db_count(self) -> int:
        with connection(self.store) as db:
            return db.execute("SELECT COUNT(*) FROM activities").fetchone()[0]

    def _items_across(self, days_ago_list, start_id=1):
        return [activity(start_id + i, TODAY - timedelta(days=d)) for i, d in enumerate(days_ago_list)]

    def test_90_day_window_pages_through_partial_pages_and_reports_coverage(self):
        # Within the 90-day window: 0, 10, 30, 45, 60, 89 days ago. Outside: 90 and 120 days ago.
        items = self._items_across([0, 10, 30, 45, 60, 89, 90, 120])
        client = PagedClient(items, page_cap=2)

        report = sync_activities(client, self.store, days=90, today=TODAY, skip_fit=True)

        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["counts"]["summaries_saved"], 6)
        coverage = report["coverage"]
        self.assertTrue(coverage["window_complete"])
        self.assertEqual(coverage["requested_start_date"], (TODAY - timedelta(days=89)).isoformat())
        self.assertEqual(coverage["requested_end_date"], TODAY.isoformat())
        self.assertEqual(coverage["activity_days"], 6)
        self.assertEqual(coverage["first_activity_date"], (TODAY - timedelta(days=89)).isoformat())
        self.assertEqual(coverage["last_activity_date"], TODAY.isoformat())
        self.assertEqual(self._db_count(), 6)

    def test_overlapping_shorter_window_keeps_older_database_rows(self):
        items = self._items_across([1, 20, 50, 80])
        client = PagedClient(items, page_cap=3)

        sync_activities(client, self.store, days=90, today=TODAY, skip_fit=True)
        self.assertEqual(self._db_count(), 4)

        # A later 7-day sync sees only the recent activity; the older rows must stay.
        report = sync_activities(client, self.store, days=7, today=TODAY, skip_fit=True)
        self.assertEqual(report["counts"]["summaries_saved"], 1)
        self.assertEqual(self._db_count(), 4)

    def test_overlap_of_30_and_90_day_windows_is_idempotent(self):
        items = self._items_across([3, 25, 70])
        client = PagedClient(items, page_cap=2)

        sync_activities(client, self.store, days=90, today=TODAY, skip_fit=True)
        report = sync_activities(client, self.store, days=30, today=TODAY, skip_fit=True)

        self.assertEqual(report["counts"]["summaries_saved"], 2)
        self.assertEqual(self._db_count(), 3)

    def test_window_limit_is_90_days(self):
        client = PagedClient([], page_cap=20)
        with self.assertRaises(ValueError):
            sync_activities(client, self.store, days=MAX_ACTIVITY_SYNC_DAYS + 1, today=TODAY, skip_fit=True)
        report = sync_activities(client, self.store, days=MAX_ACTIVITY_SYNC_DAYS, today=TODAY, skip_fit=True)
        self.assertEqual(report["days"], 90)

    def test_orchestrator_and_cli_enforce_the_same_limit(self):
        orchestrator = SyncOrchestrator.__new__(SyncOrchestrator)  # validation runs before any state use
        with self.assertRaises(ValueError):
            orchestrator.start(days=MAX_ACTIVITY_SYNC_DAYS + 1)
        self.assertEqual(sync_days("90"), 90)
        with self.assertRaises(argparse.ArgumentTypeError):
            sync_days("91")
        with self.assertRaises(argparse.ArgumentTypeError):
            sync_days("0")

    def test_partial_pagination_is_reported_not_hidden(self):
        class Failing(PagedClient):
            def get_json(self, path, *, params=None):
                if "/search/activities" in path and params["start"] >= 4:
                    raise ApiError("http_error", 503)
                return super().get_json(path, params=params)

        client = Failing(self._items_across([1, 2, 3, 4, 5, 6]), page_cap=2)
        report = sync_activities(client, self.store, days=90, today=TODAY, skip_fit=True)

        self.assertEqual(report["status"], "partial")
        self.assertFalse(report["coverage"]["window_complete"])
        self.assertIn("pagination:http_error", report["issues"])


if __name__ == "__main__":
    unittest.main()
