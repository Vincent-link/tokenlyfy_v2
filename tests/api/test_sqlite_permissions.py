import os
import stat

import pytest

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.utils.sqlite_security import prepare_sqlite_storage, secure_sqlite_artifacts


pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX permission modes only")


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_trading_storage_secures_directory_database_and_wal_sidecars(tmp_path):
    data_directory = tmp_path / "runtime-data"
    data_directory.mkdir(mode=0o777)
    db_path = data_directory / "users.db"
    db_path.touch(mode=0o666)
    os.chmod(data_directory, 0o777)
    os.chmod(db_path, 0o666)

    storage = TradingStorage(str(db_path), migrate_json=False)
    connection = storage._connect()
    try:
        connection.execute(
            "INSERT INTO user_profiles(user_id) VALUES (?)",
            ("permissions-test",),
        )
        connection.commit()

        assert _mode(data_directory) == 0o700
        assert _mode(db_path) == 0o600
        assert _mode(f"{db_path}-wal") == 0o600
        assert _mode(f"{db_path}-shm") == 0o600

        os.chmod(db_path, 0o666)
        os.chmod(f"{db_path}-wal", 0o666)
        os.chmod(f"{db_path}-shm", 0o666)
        second_connection = storage._connect()
        try:
            assert _mode(db_path) == 0o600
            assert _mode(f"{db_path}-wal") == 0o600
            assert _mode(f"{db_path}-shm") == 0o600
        finally:
            second_connection.close()
    finally:
        connection.close()


def test_permission_helper_preserves_existing_database_bytes(tmp_path):
    data_directory = tmp_path / "existing-data"
    data_directory.mkdir(mode=0o777)
    db_path = data_directory / "existing.db"
    expected = b"existing database bytes"
    db_path.write_bytes(expected)
    os.chmod(db_path, 0o666)

    assert prepare_sqlite_storage(str(db_path)) == str(db_path)
    assert db_path.read_bytes() == expected
    assert _mode(data_directory) == 0o700
    assert _mode(db_path) == 0o600


def test_permission_helper_only_touches_named_sqlite_artifacts(tmp_path):
    db_path = tmp_path / "app.db"
    unrelated = tmp_path / "unrelated.txt"
    prepare_sqlite_storage(str(db_path))
    unrelated.write_text("leave me alone", encoding="utf-8")
    os.chmod(unrelated, 0o644)

    for suffix in ("-wal", "-shm"):
        artifact = tmp_path / f"app.db{suffix}"
        artifact.touch(mode=0o666)
        os.chmod(artifact, 0o666)

    secure_sqlite_artifacts(str(db_path))

    assert _mode(db_path) == 0o600
    assert _mode(tmp_path / "app.db-wal") == 0o600
    assert _mode(tmp_path / "app.db-shm") == 0o600
    assert _mode(unrelated) == 0o644


def test_permission_helper_works_without_follow_symlinks_chmod_like_linux(
    tmp_path, monkeypatch
):
    data_directory = tmp_path / "linux-sim"
    data_directory.mkdir(mode=0o777)
    db_path = data_directory / "linux.db"
    db_path.touch(mode=0o666)
    os.chmod(data_directory, 0o777)
    os.chmod(db_path, 0o666)

    real_chmod = os.chmod

    def linux_chmod(path, mode, *, follow_symlinks=True, **kwargs):
        if not follow_symlinks:
            raise NotImplementedError("chmod: follow_symlinks unavailable on this platform")
        return real_chmod(path, mode, **kwargs)

    monkeypatch.setattr(os, "chmod", linux_chmod)

    prepare_sqlite_storage(str(db_path))
    assert _mode(data_directory) == 0o700
    assert _mode(db_path) == 0o600

    symlink_db = data_directory / "symlink.db"
    symlink_db.symlink_to(db_path)
    with pytest.raises(OSError):
        secure_sqlite_artifacts(str(symlink_db))


def test_secure_sqlite_artifacts_skips_open_on_compliant_files_and_preserves_wal_locks(
    tmp_path, monkeypatch
):
    import subprocess
    import sys

    db_path = tmp_path / "wal-locks.db"
    storage = TradingStorage(str(db_path), migrate_json=False)
    try:
        with storage.connect() as conn:
            conn.execute("INSERT INTO user_profiles(user_id) VALUES (?)", ("lock-owner",))
        assert (tmp_path / "wal-locks.db-shm").exists()

        # Already 0o600: securing artifacts must never open()+close() the inode,
        # which on POSIX would drop all process fcntl WAL locks.
        def forbid_open(*_args, **_kwargs):
            raise AssertionError("os.open must not run on already-compliant SQLite files")

        monkeypatch.setattr(os, "open", forbid_open)
        secure_sqlite_artifacts(str(db_path))
        monkeypatch.undo()

        # Because our pooled connection still holds valid WAL fcntl locks, an
        # external process opening and closing the DB must NOT unlink -shm.
        subprocess.run(
            [
                sys.executable,
                "-c",
                f"import sqlite3; c=sqlite3.connect({str(db_path)!r}); c.execute('SELECT COUNT(*) FROM user_profiles').fetchone(); c.close()",
            ],
            check=True,
        )
        assert (tmp_path / "wal-locks.db-shm").exists()
        with storage.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM user_profiles").fetchone()[0] == 1
    finally:
        storage.close()
