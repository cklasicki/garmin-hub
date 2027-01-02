"""Private export acceptance tests against a synthetic local store."""
import copy
import json
import os
import stat
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from garmin_hub.activity_store import ActivityStore
from garmin_hub.ai_export import export_chatgpt,validate_saved,validate_export
from garmin_hub.database import import_cache
from garmin_hub.fit_analytics import import_fit
from garmin_hub.private_files import PrivateFileError
from garmin_hub.recovery import sync_recovery
from garmin_hub.services import HubServices
from garmin_hub.training_analytics import sync_zones
from test_activity_sync import activity
from test_fit_analytics import MESSAGES, synthetic_fit
from test_training_analytics import Client, profile
from test_recovery import FakeHealth

END=date(2026,1,7)
DATE_KEYS={"fetched_date_utc","captured_date_utc","last_recovery_run_date_utc"}


def _normalize_golden(value):
    """Wall-clock dates (fetch times) and the package version vary; everything else is fixed."""
    if isinstance(value,dict):
        return {k:("<date>" if k in DATE_KEYS and v is not None else "<version>" if k=="hub_version"
                   else _normalize_golden(v)) for k,v in value.items()}
    if isinstance(value,list):
        return [_normalize_golden(v) for v in value]
    return value


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=ActivityStore(Path(temp.name)/"data")
        self.store.prepare()

    def populate(self,name="SECRET ROUTE NAME",**extra):
        fields={"startLatitude":51.123456,"startLongitude":20.123456,"activityTrainingLoad":50,"hrTimeInZone_1":20}
        fields.update(extra)
        self.store.summary("987654321",activity(987654321,"running",name,day=END.isoformat(),**fields))
        self.store.save_fit("987654321",synthetic_fit())
        with patch("garmin_hub.fit_analytics.sdk_version",return_value="test"), \
             patch("garmin_hub.fit_analytics.decode",return_value=MESSAGES):
            import_fit(self.store)
        sync_recovery(FakeHealth(),self.store,days=7,end=END)
        sync_zones(Client([profile()]),self.store)

    def test_complete_export_no_identifiers_location_or_raw_samples(self):
        self.populate()
        result=export_chatgpt(self.store,7,END)
        raw=Path(result["path"]).read_text()
        data=json.loads(raw)
        self.assertEqual(result["activities"],1)
        self.assertEqual(result["sessions"],1)
        self.assertEqual(result["laps"],1)
        self.assertEqual(result["wellness_days_with_records"],1)
        for token in ("987654321","SECRET ROUTE NAME","51.123456","20.123456","123456789",
                      "activity_id","fetched_utc","start_utc","position_lat","position_long","cache_sha"):
            self.assertNotIn(token,raw)
        self.assertEqual(data["activities"][0]["ref"],"a0001")
        self.assertEqual(data["activities"][0]["sessions"][0]["timer_pace_s_per_km"],360)
        self.assertFalse(data["semantics"]["raw_samples_included"])
        self.assertEqual(stat.S_IMODE(Path(result["path"]).stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(Path(result["path"]).parent.stat().st_mode),0o700)
        self.assertEqual(validate_saved(self.store)["status"],"valid")
        self.assertEqual(data["trends"][1]["actual_days"],7)

    def test_sentinels_planted_in_private_fields_never_reach_export(self):
        sentinels = ("SENTINEL_NOT_EXPORTED_NAME", "SENTINEL_NOT_EXPORTED_NOTE", "SENTINEL_NOT_EXPORTED_DEVICE",
                     "SENTINEL_NOT_EXPORTED_ACCOUNT", "SENTINEL_NOT_EXPORTED_PLACE", "SENTINEL_NOT_EXPORTED_TOKEN",
                     "SYNTHETIC_TEST_KEY_NOT_REAL", "55.555501", "-3.333302", "123450001")
        self.populate("SENTINEL_NOT_EXPORTED_NAME", deviceId="SENTINEL_NOT_EXPORTED_DEVICE",
                      ownerDisplayName="SENTINEL_NOT_EXPORTED_ACCOUNT", locationName="SENTINEL_NOT_EXPORTED_PLACE",
                      description="SENTINEL_NOT_EXPORTED_NOTE", accessToken="SENTINEL_NOT_EXPORTED_TOKEN",
                      startLatitude=55.555501, startLongitude=-3.333302, ownerId=123450001)
        HubServices(self.store).save_activity_feedback("987654321", rpe=6, mood="good", fatigue=3, pain=0,
                                                       notes="SENTINEL_NOT_EXPORTED_NOTE")
        with patch.dict(os.environ,{"GARMIN_API_KEY":"SYNTHETIC_TEST_KEY_NOT_REAL"}):
            result=export_chatgpt(self.store,7,END)
        raw=Path(result["path"]).read_bytes()
        for sentinel in sentinels:
            with self.subTest(sentinel=sentinel):
                self.assertNotIn(sentinel.encode(),raw)
        self.assertEqual(validate_saved(self.store)["status"],"valid")

    def test_validator_rejects_injected_private_keys(self):
        self.populate()
        data=json.loads(Path(export_chatgpt(self.store,7,END)["path"]).read_text())
        for key,value in (("latitude",51.1),("deviceId","SENTINEL_NOT_EXPORTED_DEVICE"),
                          ("ownerDisplayName","SENTINEL_NOT_EXPORTED_ACCOUNT"),
                          ("garminActivityId",987654321),("note","SENTINEL_NOT_EXPORTED_NOTE")):
            with self.subTest(key=key):
                contaminated=copy.deepcopy(data)
                contaminated["activities"][0][key]=value
                with self.assertRaises(PrivateFileError):
                    validate_export(contaminated)
                contaminated=copy.deepcopy(data)
                contaminated[key]=value
                with self.assertRaises(PrivateFileError):
                    validate_export(contaminated)

    def test_strict_validation_rejects_unknown_key_and_free_text(self):
        self.populate()
        path=Path(export_chatgpt(self.store,7,END)["path"])
        data=json.loads(path.read_text())
        contaminated=copy.deepcopy(data)
        contaminated["activities"][0]["gps"]=[1,2]
        with self.assertRaises(PrivateFileError):
            validate_export(contaminated)
        contaminated=copy.deepcopy(data)
        contaminated["activities"][0]["category"]="SECRET"
        with self.assertRaises(PrivateFileError):
            validate_export(contaminated)
        contaminated=copy.deepcopy(data)
        contaminated["wellness_daily"].pop()
        with self.assertRaises(PrivateFileError):
            validate_export(contaminated)

    def test_empty_export_explicit_calendar_and_null(self):
        import_cache(self.store)
        result=export_chatgpt(self.store,30,END)
        data=json.loads(Path(result["path"]).read_text())
        self.assertEqual(result["activities"],0)
        self.assertEqual(len(data["wellness_daily"]),30)
        self.assertEqual(data["trends"][0]["groups"][0]["distance_m"]["known_sum"],None)
        self.assertEqual(data["trends"][1]["actual_days"],30)

    def test_export_is_offline_and_idempotent(self):
        self.populate()
        with patch("garmin_hub.cli.load_key",side_effect=AssertionError("network not allowed")), \
             patch("garmin_hub.cli.Client",side_effect=AssertionError("network not allowed")):
            from garmin_hub.cli import main
            for _ in range(2):
                self.assertEqual(main(["export","--data-dir",str(self.store.root),"chatgpt",
                                      "--context-version","1","--days","7","--end-date",END.isoformat()]),0)
            self.assertEqual(main(["export","--data-dir",str(self.store.root),"validate",
                                   "--context-version","1"]),0)

    def test_v1_output_matches_golden_contract(self):
        """Regression guard: v1 (schema_version 1) must stay byte-for-byte equivalent in content."""
        self.populate()
        result=export_chatgpt(self.store,7,END)
        data=json.loads(Path(result["path"]).read_text())
        expected=json.loads((Path(__file__).parent/"fixtures"/"ai_export_v1_expected.json").read_text())
        self.assertEqual(_normalize_golden(data),expected)

    def test_symlink_export_refused(self):
        import_cache(self.store)
        outside=self.store.root.parent/"external"
        outside.mkdir(mode=0o700)
        (self.store.root/"exports").symlink_to(outside,target_is_directory=True)
        with self.assertRaises(PrivateFileError):
            export_chatgpt(self.store,7,END)
        self.assertFalse((outside/"training-context.json").exists())
