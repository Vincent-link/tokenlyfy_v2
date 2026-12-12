"""Connection contract shared by HTTP services and background workers."""

from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from typing import ContextManager, Iterator, Protocol
from hello_agents.utils.sqlite_security import (
    prepare_sqlite_storage,
    secure_sqlite_artifacts,
)


class ConnectionProvider(Protocol):
    def connect(self) -> ContextManager[sqlite3.Connection]: ...


class SQLiteDatabase:
    def __init__(self, path: str):
        self.db_path = prepare_sqlite_storage(path)

    def open_connection(self) -> sqlite3.Connection:
        secure_sqlite_artifacts(self.db_path)
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            secure_sqlite_artifacts(self.db_path)
            return connection
        except BaseException:
            connection.close()
            raise

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = self.open_connection()
        try:
            with connection:
                yield connection
        finally:
            connection.close()


class Repository:
    def __init__(self, database: SQLiteDatabase):
        self.database = database
        self.db_path = database.db_path

    def connect(self) -> ContextManager[sqlite3.Connection]:
        return self.database.connect()
