import io
import json
import os
import stat
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from garmin_hub.activities import activity_id, classify, collect_activities, detail_for
from garmin_hub.activity_store import ActivityStore, FitError, extract_fit
from garmin_hub.api import ApiError, Response
from garmin_hub.cli import main
from garmin_hub.private_files import PrivateFileError
from garmin_hub.sync import sync_activities

START = date(2026, 1, 1)
END = date(2026, 1, 30)
FIT = bytes([12, 0, 0, 0, 0, 0, 0, 0]) + b".FIT" + b"synthetic"


def activity(aid, key="running", name="Private title", day="2026-01-15", **extra):
    return {"activityId": aid, "activityType": {"typeKey": key}, "activityName": name,
            "startTimeLocal": day + "T08:00:00", **extra}


def zip_fit(name="original.fit", payload=FIT):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, payload)
    return data.getvalue()


class FakeClient:
    def __init__(self, items, *, page_cap=None, detail_fail=None, fit_fail=None, repeated=False):
        self.items = items
        self.page_cap = page_cap
        self.detail_fail = detail_fail or {}
        self.fit_fail = fit_fail or {}
        self.repeated = repeated
        self.calls = []

    def authenticate(self, *args, **kwargs):
        return "exchange"

    def get_json(self, path, *, params=None):
        self.calls.append(("json", path, params))
        if "/search/activities" in path:
            start = 0 if self.repeated else params["start"]
            limit = min(params["limit"], self.page_cap or params["limit"])
            return 200, self.items[start:start+limit]
        aid = path.rsplit("/", 1)[-1]
        if aid in self.detail_fail:
            raise ApiError("http_error", self.detail_fail[aid])
        return 200, {"activityId": int(aid), "summaryDTO": {"private": 142}}

    def get(self, path, *, accept=None):
        self.calls.append(("fit", path, None))
        aid = path.rsplit("/", 1)[-1]
        if aid in self.fit_fail:
            raise ApiError("http_error", self.fit_fail[aid])
        return Response(200, zip_fit())


class PaginationTests(unittest.TestCase):
    def test_short_pages_are_not_end(self):
        client = FakeClient([activity(i) for i in range(1, 6)], page_cap=2)
        result = collect_activities(client, START, END, page_size=20)
        self.assertTrue(result.complete)
        self.assertEqual(len(result.records), 5)
        self.assertEqual([x[2]["start"] for x in client.calls], [0, 2, 4, 5])
        self.assertTrue(all(x[2]["startDate"] == "2026-01-01" and x[2]["endDate"] == "2026-01-30" for x in client.calls))

    def test_exact_page_boundary(self):
        client = FakeClient([activity(i) for i in range(1, 5)])
        result = collect_activities(client, START, END, page_size=2)
        self.assertTrue(result.complete)
        self.assertEqual(result.pages, 3)

    def test_empty_history(self):
        result = collect_activities(FakeClient([]), START, END)
        self.assertTrue(result.complete)
        self.assertEqual(result.records, [])

    def test_duplicate_page_cannot_loop(self):
        result = collect_activities(FakeClient([activity(1)], repeated=True), START, END)
        self.assertFalse(result.complete)
        self.assertEqual(result.error_code, "pagination_no_progress")
        self.assertEqual(len(result.records), 1)

    def test_deduplicate_and_report_overlap(self):
        result = collect_activities(FakeClient([activity(1), activity(1), activity(2)]), START, END)
        self.assertEqual(len(result.records), 2)
        self.assertEqual(result.duplicates, 1)
        self.assertFalse(result.complete)

    def test_outside_window_and_missing_date(self):
        items = [activity(1, day="2025-12-31"), activity(2), {"activityId": 3}]
        result = collect_activities(FakeClient(items), START, END)
        self.assertEqual(len(result.records), 2)
        self.assertEqual(result.outside_window, 1)
        self.assertEqual(result.missing_local_date, 1)
        self.assertFalse(result.complete)

    def test_bad_ids(self):
        for value in (True, None, "../secret", 0, -1):
            self.assertIsNone(activity_id(value))
        self.assertEqual(activity_id("000123"), "123")

    def test_pagination_rate_limit_partial(self):
        client = FakeClient([activity(1)])
        real = client.get_json
        def get(path, params=None):
            if params and params.get("start") == 1:
                raise ApiError("http_error", 429)
            return real(path, params=params)
        client.get_json = get
        result = collect_activities(client, START, END)
        self.assertEqual(result.error_http, 429)
        self.assertEqual(len(result.records), 1)
        self.assertFalse(result.complete)

    def test_detail_identity_must_match(self):
        with self.assertRaises(ApiError):
            detail_for(FakeClient([]), "../")
        class BadDetail:
            def get_json(self, path):
                return 200, {"activityId": 999}
        with self.assertRaises(ApiError):
            detail_for(BadDetail(), "1")


class ClassificationTests(unittest.TestCase):
    def test_treadmill_explicit(self):
        self.assertEqual(classify(activity(1, "treadmill_running")).category, "running_treadmill")

    def test_generic_running_gps(self):
        item = activity(1, "running", startLatitude=50.0, startLongitude=20.0)
        self.assertEqual(classify(item).category, "running_outdoor")
        self.assertEqual(classify(activity(2)).category, "running_unspecified")

    def test_trail_outdoor(self):
        self.assertEqual(classify(activity(1, "trail_running")).category, "running_outdoor")

    def test_polish_treadmill_name(self):
        self.assertEqual(classify(activity(1, "running", "Bieżnia easy")).category, "running_treadmill")

    def test_crossfit_explicit_or_name(self):
        self.assertEqual(classify(activity(1, "cross_fit")).category, "crossfit")
        self.assertEqual(classify(activity(1, "strength_training", "CrossFit WOD")).category, "crossfit")

    def test_hiIT_and_strength_not_crossfit_without_evidence(self):
        self.assertEqual(classify(activity(1, "strength_training")).category, "strength_training")
        self.assertEqual(classify(activity(1, "hiit")).category, "hiit")

    def test_detail_disambiguates(self):
        detail = {"activityTypeDTO": {"typeKey": "treadmill_running"}}
        self.assertEqual(classify(activity(1), detail).category, "running_treadmill")

    def test_label_does_not_override_other_sport(self):
        self.assertEqual(classify(activity(1, "indoor_cycling", "CrossFit")).category, "other")
        self.assertEqual(classify(activity(1, "fitness_equipment", "Treadmill")).category, "other")
        self.assertEqual(classify(activity(1, "fitness_equipment", "Treadmill running")).category, "running_treadmill")

    def test_conflict(self):
        detail = {"activityTypeDTO": {"typeKey": "trail_running"}}
        self.assertEqual(classify(activity(1, "treadmill_running"), detail).category, "unknown")


class FitTests(unittest.TestCase):
    def test_original_and_direct_fit(self):
        self.assertEqual(extract_fit(zip_fit()), ("zip", [FIT]))
        self.assertEqual(extract_fit(FIT), ("fit", [FIT]))

    def test_zip_entry_path_not_used(self):
        with tempfile.TemporaryDirectory() as d:
            store = ActivityStore(Path(d) / "data")
            store.prepare()
            self.assertEqual(store.save_fit("12", zip_fit("../../unsafe.fit")), 1)
            folder = store.root / "activities" / "12"
            self.assertEqual((folder / "activity.fit").read_bytes(), FIT)
            self.assertFalse((store.root / "unsafe.fit").exists())
            self.assertEqual(stat.S_IMODE((folder / "original.zip").stat().st_mode), 0o600)
            self.assertEqual(store.cached_fit_count("12"), 1)

    def test_corrupt_cached_fit(self):
        with tempfile.TemporaryDirectory() as d:
            store = ActivityStore(Path(d) / "data")
            store.prepare()
            store.save_fit("12", zip_fit())
            (store.root / "activities" / "12" / "activity.fit").write_bytes(b"bad")
            self.assertIsNone(store.cached_fit_count("12"))

    def test_invalid_fit_and_bomb_limit(self):
        for blob in (b"<html>", zip_fit("abc.fit", b"invalid"), zip_fit("readme.txt")):
            with self.assertRaises(FitError):
                extract_fit(blob)
        with patch("garmin_hub.activity_store.MAX_FIT_BYTES", 10):
            with self.assertRaises(FitError):
                extract_fit(zip_fit())

    def test_multiple_fit_entries(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("a.fit", FIT)
            archive.writestr("b.fit", FIT)
        with tempfile.TemporaryDirectory() as d:
            s = ActivityStore(Path(d) / "data")
            s.prepare()
            self.assertEqual(s.save_fit("12", buffer.getvalue()), 2)
            self.assertEqual(s.cached_fit_count("12"), 2)
            self.assertTrue((s.root / "activities" / "12" / "activity-002.fit").exists())


class SyncTests(unittest.TestCase):
    def test_full_sync_and_private_report(self):
        with tempfile.TemporaryDirectory() as d:
            store = ActivityStore(Path(d) / "data")
            client = FakeClient([activity(987654321, "treadmill_running"), activity(22, "crossfit")], page_cap=1)
            report = sync_activities(client, store, today=END)
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["counts"]["details_saved"], 2)
            self.assertEqual(report["counts"]["fit_downloaded"], 2)
            self.assertEqual(report["classification"], {"crossfit": 1, "running_treadmill": 1})
            self.assertEqual(report["pagination"]["pages"], 3)
            data = json.dumps(report)
            for private in ("987654321", "Private title", "142"):
                self.assertNotIn(private, data)
            self.assertEqual(stat.S_IMODE(store.root.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((store.root / "activities" / "22" / "summary.json").stat().st_mode), 0o600)
            self.assertEqual(len(store.load_index()["activities"]), 2)
            second = sync_activities(client, store, today=END)
            self.assertEqual(second["counts"]["fit_cached"], 2)
            self.assertEqual(second["counts"]["fit_downloaded"], 0)

    def test_missing_fit_does_not_break_other_activities(self):
        with tempfile.TemporaryDirectory() as d:
            s = ActivityStore(Path(d) / "data")
            report = sync_activities(FakeClient([activity(1), activity(2)], fit_fail={"1": 404}), s, today=END)
            self.assertEqual(report["counts"]["fit_unavailable"], 1)
            self.assertEqual(report["counts"]["fit_downloaded"], 1)
            self.assertEqual(report["status"], "complete")

    def test_rate_limit_stops_remaining_network_calls(self):
        with tempfile.TemporaryDirectory() as d:
            s = ActivityStore(Path(d) / "data")
            client = FakeClient([activity(1), activity(2), activity(3)], detail_fail={"1": 429})
            report = sync_activities(client, s, today=END)
            self.assertEqual(report["status"], "partial")
            self.assertEqual(report["counts"]["summaries_saved"], 3)
            self.assertEqual(report["counts"]["details_skipped"], 2)
            self.assertEqual(report["counts"]["fit_skipped"], 3)
            self.assertFalse(any(c[0] == "fit" for c in client.calls))
            self.assertEqual(len(client.calls), 3)  # two list calls + one detail

    def test_skip_and_refresh_options(self):
        with tempfile.TemporaryDirectory() as d:
            s = ActivityStore(Path(d) / "data")
            c = FakeClient([activity(1)])
            result = sync_activities(c, s, today=END, skip_fit=True)
            self.assertEqual(result["status"], "complete")
            self.assertEqual(result["counts"]["fit_skipped"], 1)
            sync_activities(c, s, today=END)
            result = sync_activities(c, s, today=END, refresh_fit=True)
            self.assertEqual(result["counts"]["fit_downloaded"], 1)

    def test_cli_writes_aggregate_report_and_offline_list(self):
        import logging
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            report = Path(d) / "report.json"
            client = FakeClient([activity(77, day=date.today().isoformat())])
            with patch("garmin_hub.cli.Client", return_value=client), \
                 patch("garmin_hub.cli.load_key", return_value="secret"), \
                 patch("garmin_hub.cli.operational_logger", return_value=logging.Logger("test")), \
                 patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(main(["sync", "--data-dir", str(root), "--output", str(report)]), 0)
                self.assertEqual(main(["activities", "--data-dir", str(root)]), 0)
            self.assertEqual(json.loads(report.read_text())["counts"]["summaries_saved"], 1)

    def test_data_directory_inside_git_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".git").mkdir()
            with self.assertRaises(PrivateFileError):
                ActivityStore(root / "data").prepare()

    def test_concurrent_sync_lock(self):
        with tempfile.TemporaryDirectory() as d:
            s = ActivityStore(Path(d) / "data")
            with s.locked():
                with self.assertRaises(PrivateFileError):
                    with s.locked():
                        pass


if __name__ == "__main__":
    unittest.main()
