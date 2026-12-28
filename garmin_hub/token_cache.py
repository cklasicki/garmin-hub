"""Secure, local JWT cache. Token claims are only used for refresh timing."""

from __future__ import annotations

import base64
import binascii
import fcntl
import hashlib
import json
import math
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .private_files import atomic_private_write, private_dir, private_open

MAX_TOKEN_BYTES = 64 * 1024
MAX_LIFETIME = 24 * 60 * 60
JWT_RE = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\Z")


def default_cache_path() -> Path:
    return Path.home() / ".cache" / "garmin-training-data-hub" / "access-token.json"


def key_fingerprint(key: str, origin: str) -> str:
    return hashlib.sha256((origin + "\0" + key).encode("utf-8")).hexdigest()


def jwt_expiry(token: str) -> float:
    # Not an authenticity check. Garmin verifies the Bearer token server-side.
    try:
        if not isinstance(token, str) or len(token) > MAX_TOKEN_BYTES or not JWT_RE.fullmatch(token):
            raise ValueError
        encoded = token.split(".")[1]
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        payload = json.loads(raw)
        exp = payload["exp"]
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            raise ValueError
        exp = float(exp)
        if not math.isfinite(exp) or exp <= 0:
            raise ValueError
        return exp
    except (ValueError, KeyError, TypeError, OverflowError, UnicodeError, binascii.Error):
        raise ValueError("invalid_jwt_expiry") from None


@dataclass(frozen=True)
class Token:
    value: str = field(repr=False)
    expires_at: float

    def valid(self, now: float, margin: float = 0) -> bool:
        return self.expires_at > now + margin


class TokenCache:
    def __init__(self, path: Path | None = None):
        self.path = path or default_cache_path()

    @contextmanager
    def locked(self):
        private_dir(self.path.parent)
        fd = private_open(self.path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def read(self, fingerprint: str, now: float) -> Token | None:
        try:
            fd = private_open(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return None
        try:
            with os.fdopen(fd, "rb") as file:
                data = file.read(MAX_TOKEN_BYTES * 2 + 1)
            if len(data) > MAX_TOKEN_BYTES * 2:
                return None
            value = json.loads(data)
            if value.get("fingerprint") != fingerprint:
                return None
            token = value["access_token"]
            exp = jwt_expiry(token)
            issued_at = value["cached_at"]
            if isinstance(issued_at, bool) or not isinstance(issued_at, (int, float)):
                return None
            if not math.isfinite(issued_at) or issued_at > now:
                return None
            return Token(token, min(exp, issued_at + MAX_LIFETIME))
        except (ValueError, KeyError, TypeError, AttributeError, OSError, UnicodeError, OverflowError):
            return None

    def write(self, fingerprint: str, token: Token, now: float) -> None:
        # Never overwrite an unexpected file type, symlink or insecure cache.
        try:
            fd = private_open(self.path, os.O_RDONLY)
            os.close(fd)
        except FileNotFoundError:
            pass
        atomic_private_write(self.path, json.dumps({
            "version": 1, "fingerprint": fingerprint,
            "access_token": token.value, "cached_at": now,
        }) + "\n")

    def clear(self) -> None:
        try:
            fd = private_open(self.path, os.O_RDONLY)
            os.close(fd)
            self.path.unlink()
        except FileNotFoundError:
            pass
