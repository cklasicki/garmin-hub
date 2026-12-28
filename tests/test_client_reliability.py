import base64
import io
import json
import logging
import os
import ssl
import stat
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from garmin_hub.api import ApiError, Client, Response, RetryPolicy, retry_after_seconds, route_name, transport
from garmin_hub.private_files import PrivateFileError
from garmin_hub.safe_logging import operational_logger
from garmin_hub.token_cache import TokenCache, jwt_expiry, Token, key_fingerprint

NOW = 1_800_000_000


def jwt(exp=NOW + 3600, suffix="signature"):
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return "header." + payload + "." + suffix


class Clock:
    def __init__(self):
        self.now = NOW
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class Scripted:
    def __init__(self, items):
        self.items = list(items)
        self.calls = []

    def __call__(self, method, path, headers, timeout):
        self.calls.append((method, path, headers, timeout))
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class ReliabilityTests(unittest.TestCase):
    def make_client(self, script, cache=None, policy=None, logger=None, clock=None):
        clock = clock or Clock()
        return Client(request=script, cache=cache,
                      policy=policy or RetryPolicy(min_interval=0),
                      clock=lambda: clock.now, monotonic=lambda: clock.now,
                      sleep=clock.sleep, jitter=lambda: 0, logger=logger), clock

    def test_cache_survives_two_client_instances(self):
        with tempfile.TemporaryDirectory() as root:
            cache = TokenCache(Path(root) / "token.json")
            a, _ = self.make_client(Scripted([Response(200, jwt().encode())]), cache)
            self.assertEqual(a.authenticate("secret"), "exchange")
            script = Scripted([Response(200, b"[]")])
            b, _ = self.make_client(script, cache)
            self.assertEqual(b.authenticate("secret"), "cache")
            b.get_json("/test")
            self.assertEqual([x[0] for x in script.calls], ["GET"])
            self.assertEqual(stat.S_IMODE(cache.path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(cache.path.with_suffix(".lock").stat().st_mode), 0o600)

    def test_changed_key_rejects_cached_token(self):
        with tempfile.TemporaryDirectory() as root:
            cache = TokenCache(Path(root) / "token.json")
            a, _ = self.make_client(Scripted([Response(200, jwt().encode())]), cache)
            a.authenticate("key-one")
            s = Scripted([Response(200, jwt(suffix="new").encode())])
            b, _ = self.make_client(s, cache)
            self.assertEqual(b.authenticate("key-two"), "exchange")
            self.assertEqual(s.calls[0][2]["Authorization"], "ApiKey key-two")

    def test_force_refresh(self):
        with tempfile.TemporaryDirectory() as root:
            cache = TokenCache(Path(root) / "token.json")
            s = Scripted([Response(200, jwt().encode()), Response(200, jwt(suffix="new").encode())])
            c, _ = self.make_client(s, cache)
            c.authenticate("secret")
            self.assertEqual(c.authenticate("secret", force_refresh=True), "exchange")
            self.assertEqual(len(s.calls), 2)

    def test_refresh_before_expiry(self):
        clock = Clock()
        s = Scripted([Response(200, jwt(NOW + 360).encode()),
                      Response(200, jwt(NOW + 3600, "new").encode()), Response(200, b"[]")])
        c, _ = self.make_client(s, clock=clock)
        c.authenticate("secret")
        clock.now += 70
        c.get("/test")
        self.assertEqual([call[0] for call in s.calls], ["POST", "POST", "GET"])
        self.assertTrue(s.calls[-1][2]["Authorization"].endswith(".new"))

    def test_expired_jwt_rejected(self):
        c, _ = self.make_client(Scripted([Response(200, jwt(NOW - 1).encode())]))
        with self.assertRaises(ApiError) as ctx:
            c.authenticate("secret")
        self.assertEqual(ctx.exception.code, "unexpected_token_format")

    def test_401_refresh_and_replay_once(self):
        s = Scripted([Response(200, jwt().encode()), Response(401, b"bad"),
                      Response(200, jwt(suffix="new").encode()), Response(200, b"[]")])
        c, _ = self.make_client(s)
        c.authenticate("secret")
        c.get_json("/test")
        self.assertEqual([x[0] for x in s.calls], ["POST", "GET", "POST", "GET"])
        self.assertTrue(s.calls[-1][2]["Authorization"].endswith(".new"))

    def test_second_401_does_not_loop(self):
        s = Scripted([Response(200, jwt().encode()), Response(401, b"bad"),
                      Response(200, jwt(suffix="new").encode()), Response(401, b"bad")])
        c, _ = self.make_client(s)
        c.authenticate("secret")
        with self.assertRaises(ApiError) as err:
            c.get("/test")
        self.assertEqual(err.exception.status, 401)
        self.assertEqual(len(s.calls), 4)

    def test_429_obeys_retry_after(self):
        s = Scripted([Response(200, jwt().encode()),
                      Response(429, b"private", retry_after="5"),
                      Response(200, b"[]")])
        c, clock = self.make_client(s)
        c.authenticate("secret")
        c.get("/test")
        self.assertEqual(clock.sleeps, [5])

    def test_retry_after_date(self):
        from datetime import datetime, timezone
        from email.utils import format_datetime
        self.assertEqual(retry_after_seconds(format_datetime(datetime.fromtimestamp(NOW+7, timezone.utc)), NOW), 7)
        self.assertIsNone(retry_after_seconds("invalid", NOW))
        self.assertIsNone(retry_after_seconds("-1", NOW))

    def test_long_retry_after_defers(self):
        s = Scripted([Response(200, jwt().encode()),
                      Response(429, b"private", retry_after="120")])
        c, clock = self.make_client(s)
        c.authenticate("secret")
        with self.assertRaises(ApiError):
            c.get("/test")
        self.assertEqual(len(s.calls), 2)
        self.assertEqual(clock.sleeps, [])

    def test_503_and_network_error_bounded(self):
        s = Scripted([Response(200, jwt().encode()), Response(503, b""),
                      ApiError("network_error"), Response(200, b"[]")])
        c, clock = self.make_client(s)
        c.authenticate("secret")
        c.get("/test")
        self.assertEqual(clock.sleeps, [1, 2])

    def test_max_attempts(self):
        s = Scripted([Response(200, jwt().encode())] + [Response(503, b"")] * 3)
        c, clock = self.make_client(s)
        c.authenticate("secret")
        with self.assertRaises(ApiError) as err:
            c.get("/test")
        self.assertEqual(err.exception.status, 503)
        self.assertEqual(len(s.calls), 4)
        self.assertEqual(clock.sleeps, [1, 2])

    def test_403_404_and_tls_not_retried(self):
        for error in (Response(403, b""), Response(404, b""), ApiError("tls_error")):
            s = Scripted([Response(200, jwt().encode()), error])
            c, clock = self.make_client(s)
            c.authenticate("secret")
            with self.assertRaises(ApiError):
                c.get("/test")
            self.assertEqual(len(s.calls), 2)
            self.assertEqual(clock.sleeps, [])

    def test_pacing(self):
        s = Scripted([Response(200, jwt().encode()), Response(200, b"[]")])
        c, clock = self.make_client(s, policy=RetryPolicy(min_interval=.25))
        c.authenticate("secret")
        c.get("/test")
        self.assertEqual(clock.sleeps, [.25])

    def test_corrupt_cache_recovers(self):
        with tempfile.TemporaryDirectory() as root:
            cache = TokenCache(Path(root) / "token.json")
            cache.path.write_text("invalid json")
            cache.path.chmod(0o600)
            c, _ = self.make_client(Scripted([Response(200, jwt().encode())]), cache)
            self.assertEqual(c.authenticate("secret"), "exchange")

    def test_insecure_cache_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            cache = TokenCache(Path(root) / "token.json")
            cache.path.write_text("bad")
            cache.path.chmod(0o644)
            c, _ = self.make_client(Scripted([]), cache)
            with self.assertRaises(PrivateFileError):
                c.authenticate("secret")

    def test_symlink_cache_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            cache = TokenCache(Path(root) / "token.json")
            target = Path(root) / "other"
            target.write_text("private")
            target.chmod(0o600)
            cache.path.symlink_to(target)
            c, _ = self.make_client(Scripted([]), cache)
            with self.assertRaises(PrivateFileError):
                c.authenticate("secret")
            self.assertEqual(target.read_text(), "private")

    def test_clear_cache(self):
        with tempfile.TemporaryDirectory() as root:
            cache = TokenCache(Path(root) / "token.json")
            s = Scripted([Response(200, jwt().encode())])
            c, _ = self.make_client(s, cache)
            c.authenticate("secret")
            with cache.locked():
                cache.clear()
            self.assertFalse(cache.path.exists())

    def test_log_never_emits_sensitive_values(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "client.log"
            logger = operational_logger(path)
            s = Scripted([Response(200, jwt().encode()), Response(503, b"private_error"),
                          Response(200, b'{"name":"private_name"}')])
            c, _ = self.make_client(s, logger=logger)
            c.authenticate("secret_api_key")
            c.get("/activity-service/activity/987654321", params={"private": "secret_query"})
            for h in list(logger.handlers):
                h.close()
            text = path.read_text()
            self.assertIn("endpoint=activity_detail", text)
            self.assertIn("status=503", text)
            self.assertIn("retry", text)
            for value in ("secret_api_key", jwt(), "987654321", "private_error", "private_name", "secret_query"):
                self.assertNotIn(value, text)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_route_name_safe_unknown(self):
        self.assertEqual(route_name("/private/user/123?token=abc"), "other_endpoint")
        self.assertEqual(route_name("/activity-service/activity/987/workouts"), "activity_workouts")

    def test_http_transport_rejects_unsafe_paths(self):
        for path in ("//other.com", "https://other.com", "/\\other.com", "/foo\r\n"):
            with self.assertRaises(ApiError):
                transport("GET", path, {}, 1)


if __name__ == "__main__":
    unittest.main()
