"""Connection contract shared by HTTP services and background workers."""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import os
import re
import sqlite3
import threading
from typing import Any, ContextManager, Dict, Iterator, Mapping, Protocol, Sequence
import weakref

from sqlalchemy import Table, text
from sqlalchemy.dialects import (
    postgresql as postgresql_dialect,
    sqlite as sqlite_dialect,
)
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlalchemy.sql import ClauseElement
from sqlalchemy.sql.compiler import SQLCompiler

from hello_agents.utils.sqlite_security import (
    prepare_sqlite_storage,
    secure_sqlite_artifacts,
)

_SQLITE_DIALECT = sqlite_dialect.dialect()
_PG_DIALECT = postgresql_dialect.dialect()
_VALID_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ConnectionProvider(Protocol):
    def connect(self) -> ContextManager[Any]: ...


def is_postgres_dsn(value: str | None) -> bool:
    raw = str(value or "").strip().lower()
    return raw.startswith(("postgresql://", "postgres://", "postgresql+psycopg://"))


def normalize_postgres_dsn(value: str) -> str:
    raw = value.strip()
    if raw.lower().startswith("postgresql+psycopg://"):
        return "postgresql://" + raw[len("postgresql+psycopg://") :]
    return raw


def db_integrity_errors() -> tuple[type[BaseException], ...]:
    errors: list[type[BaseException]] = [sqlite3.IntegrityError]
    try:
        import psycopg

        errors.append(psycopg.IntegrityError)
    except ImportError:
        pass
    return tuple(errors)


def db_operational_errors() -> tuple[type[BaseException], ...]:
    errors: list[type[BaseException]] = [sqlite3.Error]
    try:
        import psycopg

        errors.append(psycopg.Error)
    except ImportError:
        pass
    return tuple(errors)


def conn_dialect(conn: Any) -> str:
    """Return canonical SQL dialect name ('sqlite' or 'postgresql') for a connection."""
    return "postgresql" if getattr(conn, "dialect", "sqlite") == "postgresql" else "sqlite"


def is_postgres_conn(conn: Any) -> bool:
    """Return True when ``conn`` targets PostgreSQL."""
    return conn_dialect(conn) == "postgresql"


def dialect_insert(conn_or_dialect: Any, table: Table) -> Any:
    """Build a dialect-specific INSERT supporting ON CONFLICT clauses."""
    dialect_name = (
        conn_or_dialect
        if isinstance(conn_or_dialect, str)
        else conn_dialect(conn_or_dialect)
    )
    if dialect_name == "postgresql":
        return postgresql_dialect.insert(table)
    return sqlite_dialect.insert(table)


def compile_statement(
    stmt: ClauseElement,
    dialect_name: str,
    params: Mapping[str, Any] | None = None,
) -> tuple[str, Any]:
    """Compile a SQLAlchemy Core statement for SQLite (qmark) or PostgreSQL (pyformat)."""
    dialect = _PG_DIALECT if dialect_name == "postgresql" else _SQLITE_DIALECT
    compiled = stmt.compile(dialect=dialect)
    raw_params = dict(params) if params is not None else None
    if isinstance(compiled, SQLCompiler):
        state = compiled.construct_expanded_state(raw_params)
        sql_text = state.statement
        bound: Mapping[str, Any] = state.parameters
        if dialect.paramstyle == "qmark":
            return sql_text, tuple(bound[key] for key in (state.positiontup or ()))
        return sql_text, dict(bound)
    raw_bound = (
        compiled.construct_params(raw_params)
        if raw_params is not None
        else compiled.params
    )
    bound = raw_bound if raw_bound is not None else {}
    if dialect.paramstyle == "qmark":
        positiontup = getattr(compiled, "positiontup", None) or ()
        return str(compiled), tuple(bound[key] for key in positiontup)
    return str(compiled), dict(bound)


def run_sql(
    conn: Any,
    stmt: ClauseElement | str,
    params: Mapping[str, Any] | Sequence[Any] | None = None,
) -> Any:
    """Compile (when needed) and execute a statement on SQLite or PostgreSQL."""
    if isinstance(stmt, ClauseElement):
        mapping = params if isinstance(params, Mapping) else None
        sql_text, compiled_params = compile_statement(
            stmt, conn_dialect(conn), params=mapping
        )
        if compiled_params:
            return conn.execute(sql_text, compiled_params)
        return conn.execute(sql_text)
    if params is None:
        return conn.execute(stmt)
    return conn.execute(stmt, params)


def ensure_tables(conn: Any, tables: Sequence[Table]) -> None:
    """Create tables and indexes idempotently from SQLAlchemy Core definitions."""
    dialect_name = conn_dialect(conn)
    dialect = _PG_DIALECT if dialect_name == "postgresql" else _SQLITE_DIALECT
    for table in tables:
        table_sql = str(CreateTable(table, if_not_exists=True).compile(dialect=dialect))
        conn.execute(table_sql)
        for index in sorted(table.indexes, key=lambda idx: idx.name or ""):
            index_sql = str(
                CreateIndex(index, if_not_exists=True).compile(dialect=dialect)
            )
            conn.execute(index_sql)


def table_exists(conn: Any, table_name: str) -> bool:
    """Check whether ``table_name`` exists on SQLite or the current PostgreSQL schema."""
    if not _VALID_IDENT_RE.fullmatch(table_name):
        raise ValueError(f"Invalid SQL table identifier: {table_name!r}")
    if is_postgres_conn(conn):
        stmt = text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = :name"
        )
    else:
        stmt = text(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"
        )
    return run_sql(conn, stmt, {"name": table_name}).fetchone() is not None


def table_columns(conn: Any, table_name: str) -> set[str]:
    """Return existing column names for ``table_name`` without regex PRAGMA translation."""
    if not _VALID_IDENT_RE.fullmatch(table_name):
        raise ValueError(f"Invalid SQL table identifier: {table_name!r}")
    if is_postgres_conn(conn):
        stmt = text(
            "SELECT column_name AS name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = :name "
            "ORDER BY ordinal_position"
        )
        rows = run_sql(conn, stmt, {"name": table_name}).fetchall()
        return {str(row["name"]) for row in rows}
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(row["name"]) for row in rows}


def acquire_write_lock(conn: Any, *lock_keys: str) -> None:
    """Serialize a read-modify-write critical section across SQLite and PostgreSQL."""
    if is_postgres_conn(conn):
        lock_stmt = text(
            "SELECT pg_advisory_xact_lock(hashtextextended(CAST(:lock_key AS TEXT), 0))"
        )
        for key in sorted({str(item) for item in lock_keys if item}):
            run_sql(conn, lock_stmt, {"lock_key": key})
        return
    conn.execute("BEGIN IMMEDIATE")


def create_database(
    path: str | None = None,
    *,
    dsn: str | None = None,
) -> Any:
    """Create a pooled PostgreSQL database when a PG DSN is configured, else pooled SQLite."""
    candidate_dsn = dsn
    if candidate_dsn is None and path and is_postgres_dsn(path):
        candidate_dsn = path
    if candidate_dsn is None and path is None:
        env_dsn = (os.getenv("DATABASE_URL") or "").strip()
        if is_postgres_dsn(env_dsn):
            candidate_dsn = env_dsn
    if candidate_dsn and is_postgres_dsn(candidate_dsn):
        from .postgres import PostgresDatabase

        return PostgresDatabase(normalize_postgres_dsn(candidate_dsn))
    assert path is not None, "SQLite path is required when DATABASE_URL is not PostgreSQL"
    return SQLiteDatabase(path)


class _PooledConnectionProxy:
    """Short-lived checkout wrapper enforcing closed-after-exit semantics."""

    dialect = "sqlite"
    __slots__ = ("_conn", "_closed", "_discard")

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn: sqlite3.Connection | None = conn
        self._closed = False
        self._discard = False

    def _require_open(self) -> sqlite3.Connection:
        if self._closed or self._conn is None:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return self._conn

    @property
    def row_factory(self) -> Any:
        return self._require_open().row_factory

    @row_factory.setter
    def row_factory(self, value: Any) -> None:
        self._require_open().row_factory = value

    @property
    def in_transaction(self) -> bool:
        return self._require_open().in_transaction

    def execute(self, sql: Any, params: Any = None) -> sqlite3.Cursor:
        raw = self._require_open()
        if isinstance(sql, ClauseElement):
            mapping = params if isinstance(params, Mapping) else None
            sql_text, compiled_params = compile_statement(sql, "sqlite", params=mapping)
            return raw.execute(sql_text, compiled_params)
        if params is None:
            return raw.execute(sql)
        return raw.execute(sql, params)

    def executemany(self, sql: Any, seq_of_params: Sequence[Any]) -> Any:
        raw = self._require_open()
        if isinstance(sql, ClauseElement):
            compiled = sql.compile(dialect=_SQLITE_DIALECT)
            order = getattr(compiled, "positiontup", None) or ()
            rows = []
            for item in seq_of_params:
                bound = compiled.construct_params(dict(item))
                rows.append(tuple(bound[k] for k in order) if bound is not None else ())
            return raw.executemany(str(compiled), rows)
        return raw.executemany(sql, seq_of_params)

    def executescript(self, sql_script: str) -> sqlite3.Cursor:
        return self._require_open().executescript(sql_script)

    def cursor(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        return self._require_open().cursor(*args, **kwargs)

    def commit(self) -> None:
        self._require_open().commit()

    def rollback(self) -> None:
        self._require_open().rollback()

    def close(self) -> None:
        if not self._closed and self._conn is not None:
            self._discard = True
            self._closed = True
            try:
                self._conn.close()
            finally:
                self._conn = None

    def _mark_closed(self) -> None:
        self._closed = True
        self._conn = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._require_open(), name)


def _close_pool_connections(pool: deque[sqlite3.Connection]) -> None:
    while pool:
        conn = pool.popleft()
        try:
            conn.close()
        except Exception:
            pass


class SQLiteDatabase:
    dialect = "sqlite"

    def __init__(self, path: str, *, pool_size: int | None = None):
        self.db_path = prepare_sqlite_storage(path)
        if pool_size is None:
            try:
                pool_size = int(os.getenv("SQLITE_POOL_SIZE", "16"))
            except ValueError:
                pool_size = 16
        self._pool_size = max(1, min(int(pool_size), 64))
        self._pool: deque[sqlite3.Connection] = deque()
        self._pool_lock = threading.Lock()
        self._memory_lock = threading.Lock()
        self._artifacts_secured = False
        self._closed = False
        self._created_count = 0
        self._reused_count = 0
        self._checked_out = 0
        self._finalizer = weakref.finalize(self, _close_pool_connections, self._pool)

    def _configure_connection(self, connection: sqlite3.Connection) -> None:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        if self.db_path != ":memory:":
            connection.execute("PRAGMA synchronous = NORMAL")

    def open_connection(self) -> sqlite3.Connection:
        """Open a dedicated unpooled connection and enforce artifact permissions."""
        secure_sqlite_artifacts(self.db_path)
        connection = sqlite3.connect(self.db_path, timeout=10)
        try:
            self._configure_connection(connection)
            secure_sqlite_artifacts(self.db_path)
            return connection
        except BaseException:
            connection.close()
            raise

    def _create_pooled_connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.db_path,
            timeout=10,
            check_same_thread=False,
        )
        try:
            self._configure_connection(connection)
            should_secure = False
            with self._pool_lock:
                if not self._artifacts_secured:
                    self._artifacts_secured = True
                    should_secure = True
            if should_secure:
                try:
                    secure_sqlite_artifacts(self.db_path)
                except BaseException:
                    with self._pool_lock:
                        self._artifacts_secured = False
                    raise
            return connection
        except BaseException:
            connection.close()
            raise

    def _checkout(self) -> sqlite3.Connection:
        with self._pool_lock:
            if self._closed:
                raise sqlite3.ProgrammingError("SQLiteDatabase pool is closed.")
            if self._pool:
                conn = self._pool.pop()
                self._reused_count += 1
                self._checked_out += 1
                return conn
            self._checked_out += 1
        try:
            conn = self._create_pooled_connection()
        except BaseException:
            with self._pool_lock:
                self._checked_out = max(0, self._checked_out - 1)
            raise
        with self._pool_lock:
            self._created_count += 1
        return conn

    def _checkin(self, conn: sqlite3.Connection, *, discard: bool) -> None:
        should_close = discard
        with self._pool_lock:
            self._checked_out = max(0, self._checked_out - 1)
            if not should_close and not self._closed and len(self._pool) < self._pool_size:
                self._pool.append(conn)
                return
            should_close = True
        if should_close:
            try:
                conn.close()
            except Exception:
                pass

    def _evict_idle_connections(self) -> None:
        with self._pool_lock:
            stale = list(self._pool)
            self._pool.clear()
        for conn in stale:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _should_discard_connection(exc: BaseException) -> bool:
        return isinstance(exc, sqlite3.Error) and not isinstance(
            exc, sqlite3.IntegrityError
        )

    @contextmanager
    def connect(self) -> Iterator[_PooledConnectionProxy]:
        if self.db_path == ":memory:":
            with self._memory_lock:
                raw_conn = self._checkout()
                proxy = _PooledConnectionProxy(raw_conn)
                discard = False
                try:
                    yield proxy
                    if not proxy._discard and raw_conn.in_transaction:
                        raw_conn.commit()
                except BaseException as exc:
                    if self._should_discard_connection(exc):
                        discard = True
                    if not proxy._discard:
                        try:
                            if raw_conn.in_transaction:
                                raw_conn.rollback()
                        except Exception:
                            discard = True
                    raise
                finally:
                    discard = discard or proxy._discard
                    proxy._mark_closed()
                    self._checkin(raw_conn, discard=discard)
            return

        raw_conn = self._checkout()
        proxy = _PooledConnectionProxy(raw_conn)
        discard = False
        evict_idle = False
        try:
            yield proxy
            if not proxy._discard and raw_conn.in_transaction:
                raw_conn.commit()
        except BaseException as exc:
            if self._should_discard_connection(exc):
                discard = True
                if isinstance(exc, sqlite3.OperationalError) and (
                    "disk i/o error" in str(exc).lower()
                ):
                    evict_idle = True
            if not proxy._discard:
                try:
                    if raw_conn.in_transaction:
                        raw_conn.rollback()
                except Exception:
                    discard = True
            raise
        finally:
            discard = discard or proxy._discard
            proxy._mark_closed()
            self._checkin(raw_conn, discard=discard)
            if evict_idle:
                self._evict_idle_connections()

    def pool_stats(self) -> Dict[str, int]:
        with self._pool_lock:
            return {
                "idle": len(self._pool),
                "checked_out": self._checked_out,
                "created": self._created_count,
                "reused": self._reused_count,
                "pool_size": self._pool_size,
            }

    def close(self) -> None:
        with self._pool_lock:
            self._closed = True
            pending = list(self._pool)
            self._pool.clear()
        for conn in pending:
            try:
                conn.close()
            except Exception:
                pass


class Repository:
    def __init__(self, database: Any):
        self.database = database
        self.db_path = getattr(database, "db_path", "")

    def connect(self) -> ContextManager[Any]:
        return self.database.connect()
