"""Minimal read-only diagnostic client. No third-party runtime dependencies."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
MAX_BODY = 25 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, code: str, status: int | None = None):
        self.code = code
        self.status = status
        super().__init__(code if status is None else f"{code} (HTTP {status})")


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    content_type: str = ""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # A token must never follow a redirect to another host.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def transport(method: str, path: str, headers: dict[str, str], timeout: float) -> Response:
    if not path.startswith("/") or path.startswith("//"):
        raise ApiError("invalid_path")
    req = urllib.request.Request(BASE_URL + path, headers=headers, method=method)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            data = response.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                raise ApiError("response_too_large")
            return Response(response.status, data, response.headers.get_content_type())
    except urllib.error.HTTPError as error:
        # Error response bodies may expose private data. Do not retain or print.
        status = error.code
        error.close()
        raise ApiError("http_error", status) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ApiError("network_or_tls_error") from None


Transport = Callable[[str, str, dict[str, str], float], Response]


class Client:
    def __init__(self, *, timeout: float = 25, request: Transport = transport):
        self._request = request
        self._timeout = timeout
        self._token: str | None = None

    def authenticate(self, key: str) -> None:
        self._token = None
        response = self._request("POST", TOKEN_PATH, {
            "Authorization": "ApiKey " + key,
            "Accept": "*/*",
        }, self._timeout)
        if not 200 <= response.status < 300:
            raise ApiError("http_error", response.status)
        try:
            token = response.body.decode("utf-8").strip()
            # Garmin's official Python client receives plain-text JWT.
            # Also tolerate a conventional JSON response if the contract changes.
            if token.startswith("{"):
                value = json.loads(token)
                token = value.get("access_token") or value.get("accessToken") or ""
            if not isinstance(token, str) or not token.isascii() or not token or any(ord(c) < 33 or ord(c) > 126 for c in token):
                raise ValueError
            # Expected JWT structure; never decode or expose token claims here.
            if len(token.split(".")) != 3 or not all(token.split(".")):
                raise ValueError
        except (UnicodeError, ValueError, AttributeError, TypeError):
            raise ApiError("unexpected_token_format", response.status) from None
        self._token = token

    def get(self, path: str, *, params: dict | None = None, accept: str = "*/*") -> Response:
        if not self._token:
            raise ApiError("not_authenticated")
        if params:
            path += "?" + urllib.parse.urlencode(params, doseq=True)
        response = self._request("GET", path, {
            "Authorization": "Bearer " + self._token,
            "Accept": accept,
        }, self._timeout)
        if not 200 <= response.status < 300:
            raise ApiError("http_error", response.status)
        return response

    def get_json(self, path: str, *, params: dict | None = None):
        response = self.get(path, params=params)
        if not response.body:
            return response.status, None
        try:
            return response.status, json.loads(response.body)
        except (ValueError, UnicodeError):
            raise ApiError("unexpected_json", response.status) from None
