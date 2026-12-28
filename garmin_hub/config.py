"""Local secrets; no credential is written to the project repository."""

from __future__ import annotations

import getpass
import os
import stat
import sys
import tempfile
from pathlib import Path


class ConfigError(Exception):
    pass


def config_path() -> Path:
    return Path.home() / ".config" / "garmin-training-data-hub" / ".env"


def validate_key(key: str) -> str:
    key = key.strip()
    if not key or not key.isascii() or any(ch.isspace() or ord(ch) < 33 or ord(ch) > 126 for ch in key):
        raise ConfigError("Nieprawidłowy lub pusty klucz API.")
    return key


def load_key() -> str:
    if "GARMIN_API_KEY" in os.environ:
        return validate_key(os.environ["GARMIN_API_KEY"])
    path = config_path()
    try:
        # Refuse symlinks and credentials accessible by other users.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ConfigError("Plik klucza musi należeć do Ciebie i mieć uprawnienia 600.")
            for line in file:
                if line.startswith("GARMIN_API_KEY="):
                    return validate_key(line.partition("=")[2])
    except FileNotFoundError:
        pass
    except OSError:
        raise ConfigError("Nie można bezpiecznie odczytać lokalnego pliku klucza.") from None
    raise ConfigError("Brak klucza. Uruchom ./garmin-hub configure.")


def configure(*, replace: bool = False) -> Path:
    path = config_path()
    if path.exists() and not replace:
        raise ConfigError("Klucz już istnieje. Użyj configure --replace, aby go zmienić.")
    if not sys.stdin.isatty():
        raise ConfigError("Konfigurację uruchom w interaktywnym terminalu WSL2.")
    key = validate_key(getpass.getpass("Wklej Personal API Key (znaki niewidoczne): "))
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if path.parent.is_symlink() or path.parent.stat().st_uid != os.getuid():
        raise ConfigError("Niebezpieczny katalog ustawień; konfiguracja przerwana.")
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=".key-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write("GARMIN_API_KEY=" + key + "\n")
        if replace:
            os.replace(tmp, path)
        else:
            # Atomic no-overwrite operation.
            try:
                os.link(tmp, path)
            except FileExistsError:
                raise ConfigError("Klucz już istnieje. Użyj configure --replace.") from None
        os.chmod(path, 0o600)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return path
