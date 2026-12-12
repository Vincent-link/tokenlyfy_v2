"""Least-privilege filesystem setup for application-owned SQLite databases."""

from __future__ import annotations

import os
import stat
from typing import Final


SQLITE_DIRECTORY_MODE: Final[int] = 0o700
SQLITE_FILE_MODE: Final[int] = 0o600
_SQLITE_ARTIFACT_SUFFIXES: Final[tuple[str, ...]] = ("", "-wal", "-shm")


def _require_regular_file(path: str) -> None:
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise OSError(f"SQLite artifact must be a regular file: {path}")


def secure_sqlite_artifacts(db_path: str) -> None:
    """Set restrictive modes on an existing DB and its SQLite sidecars.

    Only files derived from the configured database path are touched.  Missing
    WAL/SHM files are expected and ignored; SQLite creates future sidecars with
    the already-restricted database mode.
    """

    if os.name != "posix" or db_path == ":memory:":
        return
    for suffix in _SQLITE_ARTIFACT_SUFFIXES:
        artifact = f"{db_path}{suffix}"
        try:
            _require_regular_file(artifact)
            os.chmod(artifact, SQLITE_FILE_MODE, follow_symlinks=False)
        except FileNotFoundError:
            # WAL/SHM files are transient and may disappear between lstat and
            # chmod when the final SQLite connection closes.
            continue


def prepare_sqlite_storage(db_path: str) -> str:
    """Create and secure exactly one configured SQLite directory and file.

    Existing database contents are never truncated.  The immediate parent is
    treated as the application's configured data directory; ancestors are not
    traversed or chmodded, which keeps this safe for mounted container volumes.
    """

    if db_path == ":memory:":
        return db_path

    absolute_path = os.path.abspath(os.fspath(db_path))
    data_directory = os.path.dirname(absolute_path)
    os.makedirs(data_directory, mode=SQLITE_DIRECTORY_MODE, exist_ok=True)

    if os.name != "posix":
        return absolute_path

    directory_mode = os.lstat(data_directory).st_mode
    if stat.S_ISLNK(directory_mode) or not stat.S_ISDIR(directory_mode):
        raise OSError(f"SQLite data directory must be a real directory: {data_directory}")
    os.chmod(data_directory, SQLITE_DIRECTORY_MODE, follow_symlinks=False)

    flags = os.O_RDWR | os.O_CREAT
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(absolute_path, flags, SQLITE_FILE_MODE)
    try:
        os.fchmod(descriptor, SQLITE_FILE_MODE)
    finally:
        os.close(descriptor)

    secure_sqlite_artifacts(absolute_path)
    return absolute_path
