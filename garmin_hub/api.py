"""Read-only Garmin REST client with bounded retry and renewable JWT cache."""

from __future__ import annotations

import json
import http.client
import logging
import math
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import nullcontext
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Callable

from .token_cache import MAX_LIFETIME, Token, TokenCache, jwt_expiry, key_fingerprint

BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
MAX_BODY = 25 * 1024 * 1024
RETRY_HTTP = frozenset({408, 429, 500, 502, 503, 504})
RETRY_CODES = frozenset({"network_or_tls_error", "network_error"})
REFRESH_MARGIN = 300

# These fixed labels are the only endpoint identifiers emitted into the log.
ROUTES = (
    (TOKEN_PATH, "token_exchange"),
    ("/activity-service/activity/activityTypes/simple", "activity_types"),
    ("/activitylist-service/activities/search/activities", "activities"),
    ("/download-service/files/activity/", "activity_file"),
    ("/activity-service/activity/", "activity_detail"),
    ("/biometric-service/heartRateZones/v2", "heart_rate_zones"),
    ("/hrv-service/hrv/", "hrv"),
    ("/metrics-service/metrics/maxmet/daily/", "vo2max"),
    ("/sleep-service/sleep/", "sleep"),
    ("/wellness-service/wellness/bodyBattery/", "body_battery"),
    ("/usersummary-service/stats/stress/", "stress"),
    ("/usersummary-service/v2/dailysummaries", "daily_summary"),
    ("/wellness-service/wellness/dailyHeartRate", "daily_heart_rate"),
)


class ApiError(Exception):
    def __init__(self, code: str, status: int | None = None, retry_after: str | None = None):
        self.code = code
        self.status = status
        self.retry_after = retry_after
        super().__init__(code if status is None else f"{code} (HTTP {status})")


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    content_type: str = ""
    retry_after: str | None = None


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 1.0
    max_backoff: float = 8.0
    max_retry_after: float = 30.0
    min_interval: float = 0.25

    def __post_init__(self):
        if self.max_attempts < 1 or any(not math.isfinite(v) or v < 0 for v in (
            self.base_delay, self.max_backoff, self.max_retry_after, self.min_interval
        )):
            raise ValueError("invalid_retry_policy")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def transport(method: str, path: str, headers: dict[str, str], timeout: float) -> Response:
    if not path.startswith("/") or path.startswith("//") or "\\" in path or "\r" in path or "\n" in path:
        raise ApiError("invalid_path")
    req = urllib.request.Request(BASE_URL + path, headers=headers, method=method)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            data = response.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                raise ApiError("response_too_large")
            return Response(response.status, data, response.headers.get_content_type(),
                            response.headers.get("Retry-After"))
    except urllib.error.HTTPError as error:
        status = error.code
        retry_after = error.headers.get("Retry-After") if error.headers else None
        error.close()
        raise ApiError("http_error", status, retry_after) from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, ssl.SSLError):
            raise ApiError("tls_error") from None
        raise ApiError("network_error") from None
    except ssl.SSLError:
        raise ApiError("tls_error") from None
    except (TimeoutError, OSError, http.client.HTTPException):
        raise ApiError("network_error") from None


Transport = Callable[[str, str, dict[str, str], float], Response]


def route_name(path: str) -> str:
    route = path.split("?", 1)[0]
    if route.startswith("/activity-service/activity/") and route.endswith("/workouts"):
        return "activity_workouts"
    for prefix, label in ROUTES:
        if (route.startswith(prefix) if prefix.endswith("/") else route == prefix):
            return label
    return "other_endpoint"


def retry_after_seconds(header: str | None, now: float) -> float | None:
    if not header:
        return None
    try:
        value = float(header)
        if math.isinf(value) and value > 0 and header.isascii() and header.isdecimal():
            return value  # A very large valid delta must defer, never retry early.
        return value if math.isfinite(value) and value >= 0 else None
    except ValueError:
        try:
            timestamp = parsedate_to_datetime(header).timestamp()
            return max(0.0, timestamp - now)
        except (ValueError, TypeError, OverflowError, OSError):
            return None


class Client:
    def __init__(self, *, timeout: float = 25, request: Transport = transport,
                 cache: TokenCache | None = None, policy: RetryPolicy | None = None,
                 logger: logging.Logger | None = None, clock: Callable[[], float] = time.time,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 jitter: Callable[[], float] = random.random):
        if timeout <= 0 or not math.isfinite(timeout):
            raise ValueError("invalid_timeout")
        self._request = request
        self._timeout = timeout
        self._cache = cache
        self._policy = policy or RetryPolicy()
        self._log = logger or logging.Logger("garmin_hub.noop", level=logging.CRITICAL + 1)
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._jitter = jitter
        self._last_request: float | None = None
        self._token: Token | None = None
        self._key: str | None = None
        self._fingerprint: str | None = None

    def _pace(self) -> None:
        if self._last_request is not None:
            wait = self._policy.min_interval - (self._monotonic() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._monotonic()

    def _send(self, method: str, path: str, headers: dict[str, str]) -> Response:
        label = route_name(path)
        for attempt in range(1, self._policy.max_attempts + 1):
            self._pace()
            try:
                response = self._request(method, path, headers, self._timeout)
                if not 200 <= response.status < 300:
                    raise ApiError("http_error", response.status, response.retry_after)
                self._log.info("request endpoint=%s method=%s status=%d attempt=%d",
                               label, method, response.status, attempt)
                return response
            except ApiError as exc:
                # Only allowlisted codes are logged; never log repr(exc) or a response.
                safe_code = exc.code if exc.code in (
                    "http_error", "network_error", "network_or_tls_error", "tls_error",
                    "invalid_path", "response_too_large"
                ) else "other_error"
                self._log.warning("request endpoint=%s method=%s status=%s code=%s attempt=%d",
                                  label, method, exc.status or "-", safe_code, attempt)
                retryable = exc.status in RETRY_HTTP or exc.code in RETRY_CODES
                if not retryable or attempt >= self._policy.max_attempts:
                    raise
                server_wait = retry_after_seconds(exc.retry_after, self._clock())
                if server_wait is not None and server_wait > self._policy.max_retry_after:
                    self._log.warning("retry_deferred endpoint=%s reason=server_wait_exceeds_limit", label)
                    raise
                delay = min(self._policy.max_backoff,
                            self._policy.base_delay * (2 ** (attempt - 1)) + max(0, min(1, self._jitter())))
                wait = max(delay, server_wait or 0)
                self._log.info("retry endpoint=%s wait_seconds=%.2f", label, wait)
                self._sleep(wait)
        raise AssertionError("unreachable")

    def authenticate(self, key: str, *, force_refresh: bool = False) -> str:
        # No credential is printed or logged. A changed API key never reuses old cache.
        if not key or not key.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise ApiError("invalid_api_key")
        self._key = key
        self._fingerprint = key_fingerprint(key, BASE_URL)
        self._token = None
        return self._refresh(force=force_refresh)

    def _refresh(self, *, force: bool = False, rejected_value: str | None = None) -> str:
        if self._key is None or self._fingerprint is None:
            raise ApiError("not_authenticated")
        context = self._cache.locked() if self._cache is not None else nullcontext()
        with context:
            now = self._clock()
            if self._cache is not None and not force:
                cached = self._cache.read(self._fingerprint, now)
                if cached and cached.valid(now, REFRESH_MARGIN) and cached.value != rejected_value:
                    self._token = cached
                    self._log.info("auth source=cache")
                    return "cache"
            # Drop a rejected cached token before attempting exchange.
            if rejected_value is not None and self._cache is not None:
                self._cache.clear()
            self._token = None
            response = self._send("POST", TOKEN_PATH, {
                "Authorization": "ApiKey " + self._key, "Accept": "*/*",
            })
            try:
                value = response.body.decode("utf-8").strip()
                if value.startswith("{"):
                    body = json.loads(value)
                    value = body.get("access_token") or body.get("accessToken") or ""
                now = self._clock()
                expiry = min(jwt_expiry(value), now + MAX_LIFETIME)
                if expiry <= now:
                    raise ValueError
                token = Token(value, expiry)
            except (UnicodeError, ValueError, AttributeError, TypeError):
                self._log.warning("auth code=unexpected_token_format")
                raise ApiError("unexpected_token_format", response.status) from None
            if self._cache is not None:
                self._cache.write(self._fingerprint, token, now)
            self._token = token
            self._log.info("auth source=exchange")
            return "exchange"

    def get(self, path: str, *, params: dict | None = None, accept: str = "*/*") -> Response:
        if self._key is None:
            raise ApiError("not_authenticated")
        if self._token is None or not self._token.valid(self._clock(), REFRESH_MARGIN):
            self._refresh()
        if params:
            path += "?" + urllib.parse.urlencode(params, doseq=True)

        def send() -> Response:
            assert self._token is not None
            return self._send("GET", path, {
                "Authorization": "Bearer " + self._token.value, "Accept": accept,
            })

        try:
            return send()
        except ApiError as exc:
            if exc.status != 401:
                raise
            assert self._token is not None
            rejected = self._token.value
            self._log.info("auth refresh_reason=unauthorized")
            self._refresh(rejected_value=rejected)
            # Exactly one replay after a rejected token. No recursive auth loop.
            try:
                return send()
            except ApiError as replay_error:
                if replay_error.status == 401:
                    rejected_again = self._token.value if self._token else None
                    self._token = None
                    if self._cache is not None and self._fingerprint is not None:
                        with self._cache.locked():
                            cached = self._cache.read(self._fingerprint, self._clock())
                            if cached is not None and cached.value == rejected_again:
                                self._cache.clear()
                raise

    def get_json(self, path: str, *, params: dict | None = None):
        response = self.get(path, params=params)
        if not response.body:
            return response.status, None
        try:
            return response.status, json.loads(response.body)
        except (ValueError, UnicodeError):
            raise ApiError("unexpected_json", response.status) from None
