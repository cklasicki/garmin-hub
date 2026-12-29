"""Private per-activity raw-data store and safe FIT extraction."""

from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import re
import stat
import tempfile
import threading
import time
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from .activities import activity_id
from .private_files import PrivateFileError, private_dir, private_open

MAX_FIT_BYTES = 64 * 1024 * 1024
MAX_FIT_TOTAL = 128 * 1024 * 1024
MAX_ZIP_ENTRIES = 100
MAX_METADATA_BYTES = 1024 * 1024
MAX_ARCHIVE_BYTES = 25 * 1024 * 1024
FIT_NAME = re.compile(r"activity(?:-[0-9]{3})?\.fit\Z")

_LOCK_STATE = threading.local()
_PROCESS_LOCK = threading.Lock()
# Ile czekać na blokadę (wspólną z synchronizacją) zanim odpowiemy błędem.
LOCK_WAIT_S = 10.0


class FitError(Exception):
    """Fixed diagnostic codes only; no attachment filenames or private payloads."""


def default_data_dir() -> Path:
    return Path.home() / ".local" / "share" / "garmin-training-data-hub"


def write_bytes(path: Path, data: bytes) -> None:
    private_dir(path.parent)
    try:
        fd = private_open(path, os.O_RDONLY)
        os.close(fd)
    except FileNotFoundError:
        pass
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def write_json(path: Path, value) -> None:
    write_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))


def read_private(path: Path, maximum: int) -> bytes:
    fd = private_open(path, os.O_RDONLY)
    with os.fdopen(fd, "rb") as file:
        value = file.read(maximum + 1)
    if len(value) > maximum:
        raise FitError("local_file_too_large")
    return value


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_fit(data: bytes) -> bool:
    return len(data) >= 12 and data[0] in (12, 14) and len(data) >= data[0] and data[8:12] == b".FIT"


def extract_fit(data: bytes) -> tuple[str, list[bytes]]:
    """Read only .fit entries with bounded decompression and fixed output names.

    Does not trust ZIP member paths. FIT header checks are basic, not a full parser.
    """
    if len(data) > MAX_ARCHIVE_BYTES:
        raise FitError("archive_too_large")
    if is_fit(data):
        return "fit", [data]
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise FitError("unexpected_file_format")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ZIP_ENTRIES:
                raise FitError("too_many_archive_entries")
            members = [x for x in entries if not x.is_dir() and x.filename.lower().endswith(".fit")]
            if not members:
                raise FitError("no_fit_entries")
            if sum(x.file_size for x in members) > MAX_FIT_TOTAL:
                raise FitError("fit_total_too_large")
            result = []
            for entry in members:
                # Reject encryption and symlink members; filenames are never used as output paths.
                kind = (entry.external_attr >> 16) & 0xF000
                if entry.flag_bits & 1 or kind == stat.S_IFLNK or entry.file_size > MAX_FIT_BYTES:
                    raise FitError("unsafe_fit_entry")
                with archive.open(entry) as file:
                    payload = file.read(MAX_FIT_BYTES + 1)
                if len(payload) > MAX_FIT_BYTES or len(payload) != entry.file_size or not is_fit(payload):
                    raise FitError("invalid_fit_entry")
                result.append(payload)
            if sum(map(len, result)) > MAX_FIT_TOTAL:
                raise FitError("fit_total_too_large")
            return "zip", result
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, zlib.error):
        raise FitError("invalid_zip") from None


class ActivityStore:
    def __init__(self, root: Path | None = None):
        self.root = root or default_data_dir()

    def prepare(self):
        # A custom --data-dir must not accidentally place real activity data in Git.
        resolved = self.root.resolve()
        if any((parent / ".git").exists() for parent in (resolved, *resolved.parents)):
            raise PrivateFileError("Magazyn aktywności musi znajdować się poza repozytorium Git.")
        private_dir(self.root)
        private_dir(self.root / "activities")

    @contextmanager
    def locked(self):
        self.prepare()
        key = (id(self), str(self.root.resolve()))
        held = getattr(_LOCK_STATE, "held", None)
        if held is None:
            held = _LOCK_STATE.held = set()
        if key in held:
            yield
            return
        with self._with_file_lock():
            yield

    @contextmanager
    def orchestration_locked(self):
        """Hold the normal cross-process sync lock around nested service calls."""
        self.prepare()
        key = (id(self), str(self.root.resolve()))
        held = getattr(_LOCK_STATE, "held", None)
        if held is None:
            held = _LOCK_STATE.held = set()
        if key in held:
            raise PrivateFileError("Orkiestracja synchronizacji już działa.")
        with self._with_file_lock():
            held.add(key)
            try:
                yield
            finally:
                held.discard(key)

    @contextmanager
    def _with_file_lock(self):
        # Requests from one process (e.g. parallel panel GETs) queue on this in-process
        # lock first, so they do not fail each other on the file lock below.
        if getattr(_LOCK_STATE, "file_locked", False):
            # Zagnieżdżone wejście w tym samym wątku: nie czekamy, od razu błąd.
            raise PrivateFileError("Inna synchronizacja już działa.")
        if not _PROCESS_LOCK.acquire(timeout=LOCK_WAIT_S):
            raise PrivateFileError("Inna synchronizacja już działa.")
        try:
            fd = private_open(self.root / "sync.lock", os.O_CREAT | os.O_RDWR)
            try:
                deadline = time.monotonic() + LOCK_WAIT_S
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise PrivateFileError("Inna synchronizacja już działa.") from None
                        time.sleep(0.2)
                _LOCK_STATE.file_locked = True
                try:
                    yield
                finally:
                    _LOCK_STATE.file_locked = False
            finally:
                os.close(fd)
        finally:
            _PROCESS_LOCK.release()

    def activity_dir(self, aid: str) -> Path:
        if activity_id(aid) != aid:
            raise ValueError("invalid_activity_id")
        path = self.root / "activities" / aid
        private_dir(path)
        return path

    def summary(self, aid: str, payload: dict):
        write_json(self.activity_dir(aid) / "summary.json", payload)

    def detail(self, aid: str, payload: dict):
        write_json(self.activity_dir(aid) / "detail.json", payload)

    def index(self, snapshot: dict):
        write_json(self.root / "last-sync-index.json", snapshot)

    def load_index(self) -> dict:
        self.prepare()
        try:
            data = read_private(self.root / "last-sync-index.json", 10 * MAX_METADATA_BYTES)
            parsed = json.loads(data)
            if not isinstance(parsed, dict) or not isinstance(parsed.get("activities"), list):
                raise ValueError
            return parsed
        except (FileNotFoundError, ValueError, UnicodeError, FitError):
            raise PrivateFileError("Brak poprawnego lokalnego indeksu. Uruchom sync.") from None

    def save_fit(self, aid: str, data: bytes) -> int:
        fmt, fit_files = extract_fit(data)
        folder = self.activity_dir(aid)
        files = []
        if fmt == "zip":
            write_bytes(folder / "original.zip", data)
            files.append({"name": "original.zip", "sha256": sha256(data), "size": len(data)})
        for index, fit in enumerate(fit_files, 1):
            name = "activity.fit" if len(fit_files) == 1 else f"activity-{index:03d}.fit"
            write_bytes(folder / name, fit)
            files.append({"name": name, "sha256": sha256(fit), "size": len(fit)})
        # Commit manifest last. The cache is considered valid only if all hashes match.
        write_json(folder / "fit-manifest.json", {"format": fmt, "fit_count": len(fit_files), "files": files})
        return len(fit_files)

    def cached_fit_count(self, aid: str) -> int | None:
        folder = self.activity_dir(aid)
        try:
            manifest = json.loads(read_private(folder / "fit-manifest.json", MAX_METADATA_BYTES))
            files = manifest["files"]
            count = manifest["fit_count"]
            fmt = manifest["format"]
            if type(count) is not int or count < 1 or count > MAX_ZIP_ENTRIES or fmt not in ("zip", "fit"):
                return None
            if not isinstance(files, list) or len(files) != count + (fmt == "zip"):
                return None
            names = set()
            fits = 0
            for entry in files:
                name = entry["name"]
                if not isinstance(name, str) or (name != "original.zip" and not FIT_NAME.fullmatch(name)) or name in names:
                    return None
                names.add(name)
                payload = read_private(folder / name, MAX_ARCHIVE_BYTES if name == "original.zip" else MAX_FIT_BYTES)
                if len(payload) != entry["size"] or sha256(payload) != entry["sha256"]:
                    return None
                if name != "original.zip":
                    if not is_fit(payload):
                        return None
                    fits += 1
            if fits != count or ("original.zip" in names) != (fmt == "zip"):
                return None
            return count
        except (FileNotFoundError, ValueError, TypeError, KeyError, UnicodeError, FitError):
            return None
