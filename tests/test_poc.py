import io
import base64
import time
import json
import os
import stat
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from garmin_hub.api import ApiError, Client, Response, TOKEN_PATH, RetryPolicy
from garmin_hub.config import ConfigError, configure, load_key, validate_key
from garmin_hub.cli import main, write_report
from garmin_hub.probe import describe_download, find_activity_id, run_probe, shape


def fake_jwt(exp=None, suffix="signature"):
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp if exp is not None else time.time() + 3600}).encode()).decode().rstrip("=")
    return "header." + payload + "." + suffix


def test_client(**kwargs):
    return Client(policy=RetryPolicy(max_attempts=1, min_interval=0), **kwargs)


class FakeTransport:
    def __init__(self, fail_at=None, failure_status=429):
        self.calls = []
        self.token = fake_jwt()
        self.fail_at = fail_at
        self.failure_status = failure_status

    def __call__(self, method, path, headers, timeout):
        self.calls.append((method, path, headers, timeout))
        if self.fail_at and self.fail_at in path:
            return Response(self.failure_status, b"sensitive error response")
        if method == "POST":
            return Response(200, self.token.encode())
        if "/search/activities" in path:
            return Response(200, b'[{"activityId":123456789,"activityName":"PRIVATE","averageHR":142}]')
        if "/download-service/" in path:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("123456789_private.fit", b"private fit data")
            return Response(200, buffer.getvalue())
        return Response(200, b'{"value":7,"private":"never-output"}')


class ClientTests(unittest.TestCase):
    def test_auth_and_get(self):
        fake = FakeTransport()
        client = test_client(request=fake)
        client.authenticate("test-key")
        result = client.get_json("/test", params={"start": 0, "limit": 5})
        self.assertEqual(result[0], 200)
        self.assertEqual(fake.calls[0][:2], ("POST", TOKEN_PATH))
        self.assertEqual(fake.calls[0][2]["Authorization"], "ApiKey test-key")
        self.assertEqual(fake.calls[1][2]["Authorization"], "Bearer " + fake.token)
        self.assertIn("start=0&limit=5", fake.calls[1][1])

    def test_invalid_token_safe_error(self):
        c = test_client(request=lambda *args: Response(200, b"secret not a token"))
        with self.assertRaises(ApiError) as err:
            c.authenticate("key")
        self.assertEqual(err.exception.code, "unexpected_token_format")
        self.assertNotIn("secret", str(err.exception))

    def test_json_variant(self):
        c = test_client(request=lambda *args: Response(200, json.dumps({"access_token": fake_jwt()}).encode()))
        c.authenticate("key")

    def test_no_get_without_token(self):
        with self.assertRaises(ApiError):
            test_client(request=FakeTransport()).get("/test")

    def test_http_error_does_not_expose_payload(self):
        c = test_client(request=lambda *args: Response(401, b"PRIVATE"))
        with self.assertRaises(ApiError) as ctx:
            c.authenticate("key")
        self.assertEqual(ctx.exception.status, 401)
        self.assertNotIn("PRIVATE", str(ctx.exception))


class ConfigTests(unittest.TestCase):
    def test_validate(self):
        self.assertEqual(validate_key("  ABC123  "), "ABC123")
        for value in ("", "a\nb", "ą", "a b"):
            with self.assertRaises(ConfigError):
                validate_key(value)

    def test_configure_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / ".config" / ".env"
            with patch("garmin_hub.config.config_path", return_value=path), \
                 patch("garmin_hub.config.sys.stdin.isatty", return_value=True), \
                 patch("garmin_hub.config.getpass.getpass", return_value="local-secret"), \
                 patch.dict(os.environ, {}, clear=True):
                configure()
                self.assertEqual(load_key(), "local-secret")
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                with self.assertRaises(ConfigError):
                    configure()
                os.chmod(path, 0o644)
                with self.assertRaises(ConfigError):
                    load_key()

    def test_environment_overrides(self):
        with patch.dict(os.environ, {"GARMIN_API_KEY": "env-secret"}, clear=True):
            self.assertEqual(load_key(), "env-secret")


class ProbeTests(unittest.TestCase):
    def test_shape_never_includes_leaf_values(self):
        data = [{"activityId": 123456789, "activityName": "PRIVATE", "metric": None},
                {"metric": 5, "extra": True, "2026-12-28": "hello"}]
        report = shape(data)
        encoded = json.dumps(report)
        for actual in ["PRIVATE", "123456789", "hello", "2026-12-28"]:
            self.assertNotIn(actual, encoded)
        self.assertEqual(report["fields"]["$[].metric"], ["integer", "null"])
        self.assertIn("$[].[dynamic-key]", report["fields"])

    def test_activity_id_validation(self):
        self.assertEqual(find_activity_id({"data": [{"activityId": 101}]}), "101")
        self.assertIsNone(find_activity_id([{"activityId": "../bad"}]))
        self.assertIsNone(find_activity_id([{"activityId": True}]))
        self.assertIsNone(find_activity_id([{"activityId": 0}]))

    def test_download_detection(self):
        self.assertEqual(describe_download(b"\x00"*8+b".FIT")["format"], "fit")
        self.assertEqual(describe_download(b"html")["format"], "unknown")

    def test_complete_probe(self):
        fake = FakeTransport()
        c = test_client(request=fake)
        c.authenticate("secret")
        result = run_probe(c, today=date(2026, 12, 28), include_fit=True)
        self.assertEqual(len(result["endpoints"]), 13)
        self.assertTrue(all(x["status"] == "ok" for x in result["endpoints"]))
        fit = next(x for x in result["endpoints"] if x["name"] == "activity_file")
        self.assertEqual(fit["fit_entry_count"], 1)
        self.assertTrue(any("startDate=2026-11-29" in call[1] for call in fake.calls))
        self.assertTrue(any("2026-12-22/2026-12-28" in call[1] for call in fake.calls))
        encoded = json.dumps(result)
        for value in ("123456789", "PRIVATE", "never-output", "fake.test.token", "secret"):
            self.assertNotIn(value, encoded)

    def test_no_fit_by_default(self):
        fake = FakeTransport()
        c = test_client(request=fake)
        c.authenticate("secret")
        run_probe(c)
        self.assertFalse(any("/download-service/" in x[1] for x in fake.calls))

    def test_rate_limit_stops_further_calls(self):
        fake = FakeTransport(fail_at="/search/activities")
        c = test_client(request=fake)
        c.authenticate("secret")
        report = run_probe(c, include_fit=True)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(report["endpoints"][1]["http"], 429)
        self.assertTrue(all(x["status"] == "skipped" for x in report["endpoints"][2:]))

    def test_other_http_error_keeps_diagnostic_running(self):
        fake = FakeTransport(fail_at="/hrv-service/", failure_status=403)
        c = test_client(request=fake)
        c.authenticate("secret")
        report = run_probe(c)
        self.assertEqual(next(x for x in report["endpoints"] if x["name"] == "hrv_daily")["http"], 403)
        self.assertEqual(report["endpoints"][-1]["status"], "ok")

    def test_report_secure_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "reports" / "report.json"
            write_report(path, {"test": True})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(json.loads(path.read_text()), {"test": True})

    def test_cli_probe_writes_report(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "probe.json"
            with patch("garmin_hub.cli.Client", return_value=test_client(request=FakeTransport())), \
                 patch("garmin_hub.cli.load_key", return_value="secret"), \
                 patch("garmin_hub.cli.operational_logger", return_value=__import__("logging").Logger("test")), \
                 patch("sys.stdout", new=io.StringIO()):
                code = main(["probe", "--include-fit", "--output", str(path)])
            self.assertEqual(code, 0)
            self.assertEqual(len(json.loads(path.read_text())["endpoints"]), 13)


if __name__ == "__main__":
    unittest.main()
