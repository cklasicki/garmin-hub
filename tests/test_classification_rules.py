"""Regression cases for named indoor-cardio profiles and local overrides."""

import io
import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from garmin_hub.activities import classify
from garmin_hub.activity_store import ActivityStore, write_json
from garmin_hub.classification import (
    add_rule, classify_with_rules, empty_rules, load_rules, reclassify, remove_rule, set_override,
)
from garmin_hub.cli import main
from garmin_hub.private_files import PrivateFileError
from garmin_hub.sync import sync_activities
from test_activity_sync import FakeClient, activity, END


class NamedProfileTests(unittest.TestCase):
    def test_indoor_cardio_named_crossfit(self):
        for name in ("CrossFit", "cross fit", "Cross-Fit WOD"):
            summary = activity(1, "indoor_cardio", name)
            detail = {"activityTypeDTO": {"typeKey": "indoor_cardio"}, "activityName": name}
            result = classify(summary, detail)
            self.assertEqual(result.category, "crossfit")
            self.assertEqual(result.source, "activity_name")

    def test_crossfit_name_in_detail_only(self):
        self.assertEqual(classify(activity(1, "indoor_cardio", "Cardio"),
            {"activityTypeDTO": {"typeKey": "indoor_cardio"}, "activityName": "CrossFit"}).category, "crossfit")

    def test_indoor_cardio_without_label_not_crossfit(self):
        self.assertEqual(classify(activity(1, "indoor_cardio", "Cardio")).category, "cardio")

    def test_walking(self):
        self.assertEqual(classify(activity(1, "walking", "Walking")).category, "walking")
        self.assertEqual(classify(activity(1, "walking", "CrossFit")).category, "walking")


class UserRulesTests(unittest.TestCase):
    def test_custom_rule_name_specificity_and_manual_priority(self):
        with tempfile.TemporaryDirectory() as root:
            store = ActivityStore(Path(root) / "data")
            add_rule(store, type_key_value="indoor_cardio", name_contains="WOD", category="crossfit")
            add_rule(store, type_key_value="indoor_cardio", name_contains="", category="cardio")
            rules = load_rules(store)
            self.assertEqual(classify_with_rules(activity(1, "indoor_cardio", "WOD AM"), None, rules).category, "crossfit")
            self.assertEqual(classify_with_rules(activity(1, "indoor_cardio", "Bike"), None, rules).category, "cardio")
            rules["overrides"]["1"] = "other"
            self.assertEqual(classify_with_rules(activity(1, "indoor_cardio", "WOD AM"), None, rules).source, "manual_override")
            self.assertEqual(stat.S_IMODE((store.root / "classification.json").stat().st_mode), 0o600)
            remove_rule(store, type_key_value="indoor_cardio", name_contains="wod")
            self.assertEqual(len(load_rules(store)["rules"]), 1)

    def test_offline_reclassification_synthetic_activities(self):
        with tempfile.TemporaryDirectory() as root:
            store = ActivityStore(Path(root) / "data")
            items = [activity(i, "indoor_cardio", "CrossFit") for i in range(1, 4)]
            items += [activity(i, "walking", "Walking") for i in range(4, 5)]
            items += [activity(i, "running", "Run", startLatitude=50, startLongitude=20) for i in range(5, 7)]
            report = sync_activities(FakeClient(items), store, today=END, skip_fit=True)
            index = store.load_index()
            # Simulate the old index from v0.1.2 without modifying stored raw records.
            for record in index["activities"]:
                if record["category"] in ("crossfit", "walking"):
                    record["category"], record["classification_source"] = "other", "other_type"
            index["report"]["classification"] = {"other": 4, "running_outdoor": 2}
            store.index(index)
            with patch("garmin_hub.cli.load_key", side_effect=AssertionError("network not allowed")), \
                 patch("garmin_hub.cli.Client", side_effect=AssertionError("network not allowed")), \
                 patch("sys.stdout", new=io.StringIO()):
                output = Path(root) / "report.json"
                self.assertEqual(main(["reclassify", "--data-dir", str(store.root), "--output", str(output)]), 0)
            result = json.loads(output.read_text())
            self.assertEqual(result["classification"], {"crossfit": 3, "running_outdoor": 2, "walking": 1})
            self.assertEqual(result["reclassified_count"], 4)
            self.assertEqual(result["counts"], report["counts"])
            self.assertEqual(result["generated_utc"], report["generated_utc"])
            self.assertEqual(reclassify(store)["reclassified_count"], 0)

    def test_override_persists_across_sync(self):
        with tempfile.TemporaryDirectory() as root:
            store = ActivityStore(Path(root) / "data")
            items = [activity(1, "indoor_cardio", "Cardio")]
            sync_activities(FakeClient(items), store, today=END, skip_fit=True)
            set_override(store, "1", "crossfit")
            self.assertEqual(reclassify(store)["classification"], {"crossfit": 1})
            self.assertEqual(sync_activities(FakeClient(items), store, today=END, skip_fit=True)["classification"], {"crossfit": 1})
            set_override(store, "1", None)
            self.assertEqual(reclassify(store)["classification"], {"cardio": 1})

    def test_invalid_rules_refused(self):
        with tempfile.TemporaryDirectory() as root:
            store = ActivityStore(Path(root) / "data")
            store.prepare()
            write_json(store.root / "classification.json", {"version": 1, "rules": [], "overrides": {"1": "nonsense"}})
            with self.assertRaises(PrivateFileError):
                load_rules(store)


if __name__ == "__main__":
    unittest.main()
