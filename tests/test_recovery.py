"""Contract tests using synthetic daily Garmin responses; no personal records."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from garmin_hub.activity_store import ActivityStore
from garmin_hub.api import ApiError
from garmin_hub.database import connection
from garmin_hub.recovery import sync_recovery, recovery_status, recovery_daily, trend_report

END = date(2026,1,7)


class FakeHealth:
    def __init__(self, fail=False, override=None):
        self.calls = []
        self.fail = fail
        self.override = override

    def get_json(self, path, params=None):
        self.calls.append((path,params))
        d = (params or {}).get("endDate",path.rsplit("/",1)[-1])
        if "hrv-service" in path:
            if self.fail:
                raise ApiError("http_error",429)
            value = {"hrvSummaries":[{"calendarDate":d,"lastNightAvg":45,
                     "weeklyAvg":44,"baseline":{"balancedLow":40,"balancedUpper":50},
                     "status":"BALANCED","userProfilePk":123456789}]}
        elif "sleep-service" in path:
            value = [{"calendarDate":d,"sleepTimeSeconds":25200,"deepSleepSeconds":0,
                      "sleepScores":{"overall":{"value":80}}}]
        elif "bodyBattery" in path:
            value = [{"date":d,"charged":50,"drained":40}]
        elif "stats/stress" in path:
            value = [{"calendarDate":d,"values":{"overallStressLevel":30}}]
        elif "dailysummaries" in path:
            value = {"data":[{"calendarDate":d,"heartRate":{"restingValue":49},
                             "bodyBattery":{"latestValue":65,"maxValue":90,"minValue":20},
                             "movement":{"steps":{"value":6000}}}]}
        else:
            value = [{"generic":{"calendarDate":d,"sport":"RUNNING","vo2MaxPreciseValue":45.3},
                      "cycling":{"calendarDate":d,"sport":"CYCLING","vo2MaxPreciseValue":48.5}}]
        if self.override is not None and "sleep-service" in path:
            value = self.override
        return 200,value


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=ActivityStore(Path(temp.name)/"data")

    def test_six_sources_and_idempotent_upsert(self):
        client=FakeHealth()
        for _ in range(2):
            out=sync_recovery(client,self.store,days=7,end=END)
            self.assertEqual(out["status"],"complete")
        self.assertEqual(len(client.calls),12)
        with self.store.locked(),connection(self.store) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM wellness_daily").fetchone()[0],7)
            payloads="".join(r[0] for r in db.execute("SELECT metrics_json FROM wellness_daily"))
            self.assertNotIn("123456789",payloads)
        status=recovery_status(self.store,7,END)
        self.assertEqual(status["sources"]["hrv"]["days_with_measurements"],1)
        self.assertEqual(status["sources"]["vo2max"]["days_with_measurements"],1)

    def test_chunks_bounded_and_no_missing_day_fabrication(self):
        client=FakeHealth()
        sync_recovery(client,self.store,days=30,end=END)
        self.assertEqual(len(client.calls),30)
        for path,params in client.calls:
            if params:
                self.assertLessEqual((date.fromisoformat(params["endDate"])-
                                      date.fromisoformat(params["startDate"])).days,6)
            else:
                first,last=path.split("/")[-2:]
                self.assertLessEqual((date.fromisoformat(last)-date.fromisoformat(first)).days,6)
        daily=recovery_daily(self.store,7,END)
        self.assertEqual(len(daily),7)
        self.assertTrue(any(not x["sources"] for x in daily))

    def test_429_stops_remaining_requests(self):
        client=FakeHealth(fail=True)
        result=sync_recovery(client,self.store,days=30,end=END)
        self.assertEqual(result["status"],"partial")
        self.assertEqual(len(client.calls),1)
        self.assertEqual(result["sources"]["sleep"]["skipped"],5)

    def test_conflicting_duplicates_and_preserved_history(self):
        sync_recovery(FakeHealth(),self.store,days=7,end=END)
        item={"calendarDate":END.isoformat(),"sleepTimeSeconds":100}
        other={**item,"sleepTimeSeconds":200}
        result=sync_recovery(FakeHealth(override=[item,other]),self.store,days=7,end=END)
        self.assertEqual(result["status"],"partial")
        self.assertEqual(result["sources"]["sleep"]["invalid"],1)
        latest=recovery_daily(self.store,1,END)[0]
        sleep=next(x for x in latest["sources"] if x["source"]=="sleep")
        self.assertEqual(sleep["metrics"]["sleep_s"],25200)

    def test_trends_known_days_and_separate_vo2max_channels(self):
        sync_recovery(FakeHealth(),self.store,days=7,end=END)
        report=trend_report(self.store,END)
        w7,w30=report["windows"]
        hrv=next(x for x in w7["wellness_metrics"] if x["metric"]=="hrv_night_ms")
        self.assertEqual((hrv["mean"],hrv["known_days"],hrv["missing_days"]),(45,1,6))
        vo2=[x for x in w30["wellness_metrics"] if x["metric"]=="vo2max_precise"]
        self.assertEqual(len(vo2),2)
        self.assertEqual({x["latest"] for x in vo2},{45.3,48.5})
        self.assertEqual(w7["all_training"]["activities"],0)

    def test_null_sleep_date_reported_and_other_sources_preserved(self):
        result=sync_recovery(FakeHealth(override=[{"calendarDate":None,"sleepTimeSeconds":None}]),
                             self.store,days=7,end=END)
        self.assertEqual(result["status"],"partial")
        self.assertEqual(result["sources"]["sleep"]["invalid"],1)
        self.assertEqual(result["sources"]["hrv"]["records"],1)
