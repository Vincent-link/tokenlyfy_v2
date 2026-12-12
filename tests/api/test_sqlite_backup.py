from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from scripts.backup_sqlite import create_backup, verify_backup


def _database(path: Path, value: str = "kept") -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE records (value TEXT NOT NULL)")
        connection.execute("INSERT INTO records VALUES (?)", (value,))
        connection.commit()
    finally:
        connection.close()


def test_online_backup_is_readable_and_manifest_is_verifiable(tmp_path: Path) -> None:
    source = tmp_path / "data"
    output = tmp_path / "backups"
    source.mkdir()
    _database(source / "users.db", "expected")

    backup = create_backup(source, output)
    manifest = verify_backup(backup)

    assert [entry["name"] for entry in manifest["databases"]] == ["users.db"]
    connection = sqlite3.connect(backup / "users.db")
    try:
        assert connection.execute("SELECT value FROM records").fetchone() == ("expected",)
    finally:
        connection.close()


def test_verify_rejects_tampered_database(tmp_path: Path) -> None:
    source = tmp_path / "data"
    source.mkdir()
    _database(source / "users.db")
    backup = create_backup(source, tmp_path / "backups")

    with (backup / "users.db").open("ab") as handle:
        handle.write(b"tampered")

    with pytest.raises(RuntimeError, match="size mismatch"):
        verify_backup(backup)


def test_verify_rejects_manifest_path_traversal(tmp_path: Path) -> None:
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / "manifest.json").write_text(
        json.dumps(
            {
                "format": 1,
                "databases": [
                    {"name": "../secret.db", "bytes": 0, "sha256": "invalid"}
                ],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="Unsafe database name"):
        verify_backup(backup)


def test_backup_requires_at_least_one_database(tmp_path: Path) -> None:
    source = tmp_path / "empty"
    source.mkdir()
    with pytest.raises(FileNotFoundError):
        create_backup(source, tmp_path / "backups")
