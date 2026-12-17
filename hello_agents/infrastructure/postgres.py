"""PostgreSQL connection pool and explicit-dialect DB-API adapter for Noa."""

from __future__ import annotations

from contextlib import contextmanager
import os
from typing import Any, Dict, Iterator, Mapping, Sequence
import weakref

from sqlalchemy.sql import ClauseElement

from .database import _PG_DIALECT, compile_statement


class _HybridRow(dict[str, Any]):
    """Row mapping supporting both column-name (row['col']) and positional (row[0]) access."""

    __slots__ = ("_values",)

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _hybrid_row_factory(cursor: Any) -> Any:
    columns = [desc.name for desc in (cursor.description or ())]

    def make_row(values: Sequence[Any]) -> _HybridRow:
        return _HybridRow(columns, values)

    return make_row


class _EmptyCursor:
    rowcount = 0
    lastrowid = None

    def fetchone(self) -> Any:
        return None

    def fetchall(self) -> list[Any]:
        return []

    def __iter__(self) -> Iterator[Any]:
        return iter(())


class _PostgresCursorAdapter:
    def __init__(self, cursor: Any, *, lastrowid: int | None = None) -> None:
        self._cursor = cursor
        self.lastrowid = lastrowid

    @property
    def rowcount(self) -> int:
        return int(self._cursor.rowcount or 0)

    def fetchone(self) -> Any:
        return self._cursor.fetchone()

    def fetchall(self) -> list[Any]:
        return list(self._cursor.fetchall())

    def __iter__(self) -> Iterator[Any]:
        return iter(self._cursor)

    def close(self) -> None:
        self._cursor.close()


class _PostgresConnectionProxy:
    """Short-lived pooled psycopg connection proxy compiled via PostgreSQL SQLAlchemy dialect."""

    dialect = "postgresql"
    __slots__ = ("_conn", "_closed", "_owns_connection")

    def __init__(self, conn: Any, *, owns_connection: bool = False) -> None:
        self._conn = conn
        self._closed = False
        self._owns_connection = owns_connection

    def _require_open(self) -> Any:
        if self._closed or self._conn is None:
            raise RuntimeError("Cannot operate on a closed database connection.")
        return self._conn

    def execute(self, sql: ClauseElement | str, params: Any = None) -> Any:
        conn = self._require_open()
        if isinstance(sql, ClauseElement):
            mapping = params if isinstance(params, Mapping) else None
            sql_text, bound_params = compile_statement(
                sql, "postgresql", params=mapping
            )
            cursor = conn.cursor(row_factory=_hybrid_row_factory)
            if bound_params:
                cursor.execute(sql_text, bound_params)
            else:
                cursor.execute(sql_text)
            return _PostgresCursorAdapter(cursor)

        cursor = conn.cursor(row_factory=_hybrid_row_factory)
        has_params = params is not None and len(params) > 0
        if has_params:
            bound = params if isinstance(params, Mapping) else tuple(params)
            cursor.execute(sql, bound)
        else:
            cursor.execute(sql)
        return _PostgresCursorAdapter(cursor)

    def executemany(
        self, sql: ClauseElement | str, seq_of_params: Sequence[Any]
    ) -> Any:
        conn = self._require_open()
        raw_seq = list(seq_of_params)
        if not raw_seq:
            return _EmptyCursor()
        cursor = conn.cursor(row_factory=_hybrid_row_factory)
        if isinstance(sql, ClauseElement):
            compiled = sql.compile(dialect=_PG_DIALECT)
            rows = [
                dict(compiled.construct_params(dict(item)) or {}) for item in raw_seq
            ]
            cursor.executemany(str(compiled), rows)
            return _PostgresCursorAdapter(cursor)

        params_list = [
            dict(item) if isinstance(item, Mapping) else tuple(item) for item in raw_seq
        ]
        cursor.executemany(sql, params_list)
        return _PostgresCursorAdapter(cursor)

    def commit(self) -> None:
        self._require_open().commit()

    def rollback(self) -> None:
        self._require_open().rollback()

    def close(self) -> None:
        if self._closed:
            return
        conn = self._conn
        self._mark_closed()
        if self._owns_connection and conn is not None:
            conn.close()

    def __enter__(self) -> "_PostgresConnectionProxy":
        self._require_open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._closed or self._conn is None:
            return
        try:
            if exc_type is not None:
                self._conn.rollback()
            else:
                self._conn.commit()
        finally:
            if self._owns_connection:
                self.close()

    def _mark_closed(self) -> None:
        self._closed = True
        self._conn = None


def _close_pg_pool(pool: Any) -> None:
    try:
        pool.close()
    except Exception:
        pass


class PostgresDatabase:
    """Pooled PostgreSQL database implementing the ConnectionProvider contract."""

    dialect = "postgresql"

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int | None = None,
        max_size: int | None = None,
    ) -> None:
        from psycopg_pool import ConnectionPool

        self.dsn = dsn
        self.db_path = dsn
        if min_size is None:
            try:
                min_size = int(os.getenv("PG_POOL_MIN_SIZE", "2"))
            except ValueError:
                min_size = 2
        if max_size is None:
            try:
                max_size = int(os.getenv("PG_POOL_MAX_SIZE", "16"))
            except ValueError:
                max_size = 16
        self._min_size = max(1, min(int(min_size), 32))
        self._max_size = max(self._min_size, min(int(max_size), 64))
        self._pool = ConnectionPool(
            conninfo=dsn,
            min_size=self._min_size,
            max_size=self._max_size,
            open=True,
        )
        self._finalizer = weakref.finalize(self, _close_pg_pool, self._pool)

    @contextmanager
    def connect(self) -> Iterator[_PostgresConnectionProxy]:
        with self._pool.connection() as raw_conn:
            proxy = _PostgresConnectionProxy(raw_conn)
            try:
                yield proxy
                raw_conn.commit()
            except BaseException:
                raw_conn.rollback()
                raise
            finally:
                proxy._mark_closed()

    def open_connection(self) -> _PostgresConnectionProxy:
        import psycopg

        return _PostgresConnectionProxy(
            psycopg.connect(self.dsn),
            owns_connection=True,
        )

    def pool_stats(self) -> Dict[str, int]:
        stats = self._pool.get_stats()
        return {
            "idle": int(stats.get("pool_available", 0)),
            "checked_out": max(
                0,
                int(stats.get("pool_size", 0)) - int(stats.get("pool_available", 0)),
            ),
            "created": int(stats.get("connections_num", 0)),
            "pool_size": self._max_size,
        }

    def close(self) -> None:
        self._finalizer()
