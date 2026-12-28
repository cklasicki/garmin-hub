"""Permissions and atomic writes for WSL/Linux private data."""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path


class PrivateFileError(Exception):
    """The local path is not private or cannot be accessed safely."""


def private_dir(path: Path) -> None:
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PrivateFileError("Katalog cache/logów musi należeć do Ciebie i mieć uprawnienia 700.")
    except OSError:
        raise PrivateFileError("Nie można przygotować prywatnego katalogu.") from None


def private_open(path: Path, flags: int, mode: int = 0o600) -> int:
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, mode)
    except FileNotFoundError:
        raise
    except OSError:
        raise PrivateFileError("Nie można bezpiecznie otworzyć prywatnego pliku.") from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise PrivateFileError("Prywatny plik musi być zwykłym plikiem z uprawnieniami 600.")
    return fd


def atomic_private_write(path: Path, content: str) -> None:
    private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
