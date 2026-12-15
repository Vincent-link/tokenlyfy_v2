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


def _chmod_no_follow(path: str, mode: int, *, expect_dir: bool) -> None:
    """Apply mode without following symlinks on both macOS and Linux.

    Avoids opening and closing SQLite artifacts whenever possible: on POSIX,
    calling ``close()`` on any descriptor to an inode releases all ``fcntl``
    advisory locks held by the process on that inode, which can invalidate
    active SQLite WAL ``-shm`` locks held by other connections in the same
    process.
    """

    kind_label = "real directory" if expect_dir else "regular file"
    st = os.lstat(path)
    is_expected = stat.S_ISDIR(st.st_mode) if expect_dir else stat.S_ISREG(st.st_mode)
    if stat.S_ISLNK(st.st_mode) or not is_expected:
        raise OSError(f"SQLite path must be a {kind_label}: {path}")
    if stat.S_IMODE(st.st_mode) == mode:
        return

    if os.chmod in os.supports_follow_symlinks:
        try:
            os.chmod(path, mode, follow_symlinks=False)
            return
        except NotImplementedError:
            pass

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    if expect_dir:
        flags |= getattr(os, "O_DIRECTORY", 0)

    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        if exc.errno in (getattr(os, "ELOOP", -1), getattr(os, "ENOTDIR", -1)):
            raise OSError(f"SQLite path must be a {kind_label}: {path}") from exc
        # Fallback if the owner previously removed read bits (e.g. 0o000): verify
        # type via lstat and use chmod without following symlinks when supported.
        if exc.errno == getattr(os, "EACCES", -1):
            st_mode = os.lstat(path).st_mode
            is_expected = stat.S_ISDIR(st_mode) if expect_dir else stat.S_ISREG(st_mode)
            if stat.S_ISLNK(st_mode) or not is_expected:
                raise OSError(f"SQLite path must be a {kind_label}: {path}") from exc
            if os.chmod in os.supports_follow_symlinks:
                try:
                    os.chmod(path, mode, follow_symlinks=False)
                    return
                except NotImplementedError:
                    pass
            os.chmod(path, mode)
            return
        raise

    try:
        st_mode = os.fstat(descriptor).st_mode
        is_expected = stat.S_ISDIR(st_mode) if expect_dir else stat.S_ISREG(st_mode)
        if not is_expected:
            raise OSError(f"SQLite path must be a {kind_label}: {path}")
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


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
            _chmod_no_follow(artifact, SQLITE_FILE_MODE, expect_dir=False)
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
    _chmod_no_follow(data_directory, SQLITE_DIRECTORY_MODE, expect_dir=True)

    try:
        os.lstat(absolute_path)
    except FileNotFoundError:
        flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_CLOEXEC", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(absolute_path, flags, SQLITE_FILE_MODE)
        except FileExistsError:
            _require_regular_file(absolute_path)
            _chmod_no_follow(absolute_path, SQLITE_FILE_MODE, expect_dir=False)
        else:
            try:
                os.fchmod(descriptor, SQLITE_FILE_MODE)
            finally:
                os.close(descriptor)
    else:
        _require_regular_file(absolute_path)
        _chmod_no_follow(absolute_path, SQLITE_FILE_MODE, expect_dir=False)

    secure_sqlite_artifacts(absolute_path)
    return absolute_path
