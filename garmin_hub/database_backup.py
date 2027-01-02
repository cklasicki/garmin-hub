"""Private SQLite backup and restore operations for the local data store."""

from __future__ import annotations

from datetime import datetime, timezone
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile

from .activity_store import ActivityStore
from .database import DB_NAME, SCHEMA_VERSION, connection
from .private_files import PrivateFileError, private_dir, private_open

REQUIRED_TABLES = frozenset({
    "activities", "metadata", "fit_imports", "fit_sessions", "fit_laps",
    "fit_records", "fit_events", "activity_hr_zones", "hr_zone_snapshots",
    "wellness_daily", "wellness_fetches",
})


def _verify_connection(db: sqlite3.Connection) -> None:
    check = db.execute("PRAGMA integrity_check").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    tables = {
        row[0]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        if not row[0].startswith("sqlite_")
    }
    if check != "ok":
        raise PrivateFileError("Kopia SQLite nie przechodzi integrity_check.")
    if version != SCHEMA_VERSION:
        raise PrivateFileError("Kopia ma nieobsługiwaną wersję schematu SQLite.")
    if not REQUIRED_TABLES.issubset(tables):
        raise PrivateFileError("Kopia nie zawiera kompletnego schematu Garmin Hub.")


def _backup_locked(store: ActivityStore, target: Path) -> None:
    """Write a consistent SQLite snapshot to target. Caller holds store lock."""
    with connection(store, create=False) as source:
        fd, temporary = tempfile.mkstemp(prefix=".backup-", suffix=".sqlite3", dir=target.parent)
        os.close(fd)
        try:
            with closing(sqlite3.connect(temporary)) as destination:
                source.backup(destination)
                _verify_connection(destination)
            os.chmod(temporary, 0o600)
            sync_fd = os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(sync_fd)
            finally:
                os.close(sync_fd)
            os.replace(temporary, target)
            dir_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            Path(temporary).unlink(missing_ok=True)


def backup_database(store: ActivityStore) -> dict:
    """Create and verify a timestamped backup in the private data directory."""
    store.prepare()
    backup_dir = store.root / "backups"
    private_dir(backup_dir)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    target = backup_dir / f"training-{timestamp}.sqlite3"
    with store.locked():
        _backup_locked(store, target)
    return {"status": "complete", "schema_version": SCHEMA_VERSION, "path": str(target)}


def _validate_backup(source: Path) -> None:
    try:
        fd = private_open(source, os.O_RDONLY)
        os.close(fd)
        uri = source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            _verify_connection(db)
    except (OSError, sqlite3.Error):
        raise PrivateFileError("Nie można zweryfikować prywatnej kopii bazy.") from None


def restore_database(store: ActivityStore, source: Path) -> dict:
    """Restore a verified v4 backup, keeping an automatic pre-restore backup."""
    store.prepare()
    source = Path(source).expanduser().absolute()
    target = store.root / DB_NAME
    if source.resolve() == target.resolve():
        raise PrivateFileError("Źródło odtworzenia musi być osobną kopią bazy.")
    _validate_backup(source)

    backup_dir = store.root / "backups"
    private_dir(backup_dir)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    safety_copy = backup_dir / f"pre-restore-{timestamp}.sqlite3"
    with store.locked():
        target_exists = target.exists()
        if target_exists:
            _backup_locked(store, safety_copy)
        fd, temporary = tempfile.mkstemp(prefix=".restore-", suffix=".sqlite3", dir=store.root)
        os.close(fd)
        try:
            uri = source.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as original, closing(sqlite3.connect(temporary)) as restored:
                original.backup(restored)
                try:
                    _verify_connection(restored)
                except PrivateFileError:
                    raise PrivateFileError("Kopia zmieniła się podczas odtwarzania; baza nie została podmieniona.")
            os.chmod(temporary, 0o600)
            sync_fd = os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(sync_fd)
            finally:
                os.close(sync_fd)
            os.replace(temporary, target)
            dir_fd = os.open(store.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except sqlite3.Error:
            raise PrivateFileError("Odtwarzanie bazy nie powiodło się; poprzednia baza pozostała bez zmian.") from None
        finally:
            Path(temporary).unlink(missing_ok=True)
    result = {"status": "complete", "schema_version": SCHEMA_VERSION, "restored_from": str(source)}
    if target_exists:
        result["pre_restore_backup"] = str(safety_copy)
    return result
