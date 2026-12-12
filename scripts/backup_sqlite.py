#!/usr/bin/env python3
"""Create and verify consistent SQLite backups for a single-host Noa deployment.

The script uses SQLite's online backup API, so WAL-backed databases can be copied
without stopping the API.  A manifest records hashes and integrity-check results.
Backups still contain user data and must be stored on encrypted, access-controlled
storage when copied off host.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MANIFEST_NAME = "manifest.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _integrity_check(path: Path) -> None:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()
    finally:
        connection.close()
    if not result or result[0] != "ok":
        raise RuntimeError(f"SQLite integrity check failed for {path.name}: {result!r}")


def _backup_database(source: Path, destination: Path) -> dict[str, Any]:
    source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    destination_connection = sqlite3.connect(destination)
    try:
        source_connection.backup(destination_connection)
    finally:
        destination_connection.close()
        source_connection.close()
    os.chmod(destination, 0o600)
    _integrity_check(destination)
    return {
        "name": source.name,
        "bytes": destination.stat().st_size,
        "sha256": _sha256(destination),
        "integrity_check": "ok",
    }


def create_backup(source_dir: Path, output_dir: Path, keep: int = 14) -> Path:
    source_dir = source_dir.expanduser().resolve()
    output_dir = output_dir.expanduser().resolve()
    databases = sorted(path for path in source_dir.glob("*.db") if path.is_file())
    if not databases:
        raise FileNotFoundError(f"No SQLite .db files found in {source_dir}")

    output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(output_dir, 0o700)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final_dir = output_dir / f"noa-sqlite-{timestamp}"
    if final_dir.exists():
        raise FileExistsError(f"Backup already exists: {final_dir}")

    temporary = Path(tempfile.mkdtemp(prefix=".partial-", dir=output_dir))
    os.chmod(temporary, 0o700)
    try:
        entries = [
            _backup_database(database, temporary / database.name)
            for database in databases
        ]
        manifest = {
            "format": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source": str(source_dir),
            "databases": entries,
        }
        manifest_path = temporary / MANIFEST_NAME
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.chmod(manifest_path, 0o600)
        temporary.rename(final_dir)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    verify_backup(final_dir)
    if keep > 0:
        backups = sorted(
            (path for path in output_dir.glob("noa-sqlite-*") if path.is_dir()),
            reverse=True,
        )
        for expired in backups[keep:]:
            shutil.rmtree(expired)
    return final_dir


def verify_backup(backup_dir: Path) -> dict[str, Any]:
    backup_dir = backup_dir.expanduser().resolve()
    manifest_path = backup_dir / MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != 1 or not isinstance(manifest.get("databases"), list):
        raise ValueError("Unsupported or malformed backup manifest")
    if not manifest["databases"]:
        raise ValueError("Backup manifest contains no databases")

    for entry in manifest["databases"]:
        name = entry.get("name")
        if not isinstance(name, str) or Path(name).name != name or not name.endswith(".db"):
            raise ValueError(f"Unsafe database name in manifest: {name!r}")
        database = backup_dir / name
        if not database.is_file():
            raise FileNotFoundError(f"Backup database missing: {name}")
        if database.stat().st_size != entry.get("bytes"):
            raise RuntimeError(f"Backup size mismatch: {name}")
        if _sha256(database) != entry.get("sha256"):
            raise RuntimeError(f"Backup hash mismatch: {name}")
        _integrity_check(database)
    return manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup = subparsers.add_parser("backup", help="create and immediately verify a backup")
    backup.add_argument("--source", type=Path, default=Path("memory_data"))
    backup.add_argument("--output", type=Path, default=Path("backups"))
    backup.add_argument("--keep", type=int, default=14)
    verify = subparsers.add_parser("verify", help="verify hashes and SQLite integrity")
    verify.add_argument("backup_dir", type=Path)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        if args.command == "backup":
            if args.keep < 1:
                raise ValueError("--keep must be at least 1")
            result = create_backup(args.source, args.output, args.keep)
            print(result)
        else:
            verify_backup(args.backup_dir)
            print(f"verified: {args.backup_dir}")
    except (OSError, ValueError, RuntimeError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(f"backup error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
