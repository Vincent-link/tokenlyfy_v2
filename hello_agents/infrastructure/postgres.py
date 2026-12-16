"""PostgreSQL connection pool and SQLite-compatible DB-API adapter for Noa."""

from __future__ import annotations

from contextlib import contextmanager
import os
import re
from typing import Any, Dict, Iterator, Sequence
import weakref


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


_PRAGMA_TABLE_INFO_RE = re.compile(
    r"^\s*PRAGMA\s+table_info\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*;?\s*$",
    re.IGNORECASE,
)
_SQLITE_MASTER_TABLE_RE = re.compile(
    r"FROM\s+sqlite_master\s+WHERE\s+type\s*=\s*'table'\s+AND\s+name\s*=",
    re.IGNORECASE,
)
_INSERT_OR_IGNORE_RE = re.compile(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", re.IGNORECASE)
_INSERT_CHAT_MESSAGES_RE = re.compile(
    r"^\s*INSERT\s+INTO\s+chat_messages\b", re.IGNORECASE
)


def _replace_qmark_placeholders(sql: str, *, escape_percent: bool) -> str:
    """Convert SQLite '?' placeholders to psycopg '%s' while skipping quoted literals."""
    out: list[str] = []
    in_single = False
    in_double = False
    i = 0
    length = len(sql)
    while i < length:
        ch = sql[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < length and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_single = not in_single
            out.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
        elif ch == "?" and not in_single and not in_double:
            out.append("%s")
        elif ch == "%" and escape_percent:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def translate_sql_for_postgres(
    sql: str,
    *,
    has_params: bool = False,
) -> tuple[str | None, bool]:
    """Translate repository SQL into PostgreSQL SQL.

    Returns ``(sql_or_none_if_noop, capture_returning_id)``.
    """
    stripped = sql.strip().rstrip(";")
    upper = stripped.upper()
    if upper in {"BEGIN IMMEDIATE", "BEGIN DEFERRED", "BEGIN EXCLUSIVE", "BEGIN"}:
        return None, False
    if upper.startswith("PRAGMA "):
        match = _PRAGMA_TABLE_INFO_RE.match(stripped)
        if match:
            table_name = match.group(1)
            return (
                "SELECT column_name AS name FROM information_schema.columns "
                f"WHERE table_schema = current_schema() AND table_name = '{table_name}' "
                "ORDER BY ordinal_position",
                False,
            )
        return None, False

    translated = _SQLITE_MASTER_TABLE_RE.sub(
        "FROM information_schema.tables WHERE table_schema = current_schema() AND table_name =",
        stripped,
    )
    translated = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "BIGSERIAL PRIMARY KEY",
        translated,
        flags=re.IGNORECASE,
    )
    if _INSERT_OR_IGNORE_RE.search(translated):
        translated = _INSERT_OR_IGNORE_RE.sub("INSERT INTO", translated, count=1)
        if "ON CONFLICT" not in translated.upper():
            translated = f"{translated} ON CONFLICT DO NOTHING"

    capture_id = False
    if _INSERT_CHAT_MESSAGES_RE.match(translated) and "RETURNING" not in translated.upper():
        translated = f"{translated} RETURNING id"
        capture_id = True

    translated = _replace_qmark_placeholders(translated, escape_percent=has_params)
    return translated, capture_id


class _NoOpCursor:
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


def _split_sql_statements(script: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []
    in_single = False
    i = 0
    length = len(script)
    while i < length:
        ch = script[i]
        if ch == "'":
            if in_single and i + 1 < length and script[i + 1] == "'":
                current.append("''")
                i += 2
                continue
            in_single = not in_single
            current.append(ch)
        elif ch == ";" and not in_single:
            stmt = "".join(current).strip()
            if stmt:
                statements.append(stmt)
            current = []
        else:
            current.append(ch)
        i += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


class _PostgresConnectionProxy:
    """Short-lived pooled psycopg connection proxy matching SQLiteDatabase's contract."""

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

    def execute(self, sql: str, params: Any = None) -> Any:
        conn = self._require_open()
        has_params = params is not None and len(params) > 0
        translated, capture_id = translate_sql_for_postgres(sql, has_params=has_params)
        if translated is None:
            return _NoOpCursor()
        cursor = conn.cursor(row_factory=_hybrid_row_factory)
        if has_params:
            cursor.execute(translated, tuple(params))
        else:
            cursor.execute(translated)
        lastrowid = None
        if capture_id:
            row = cursor.fetchone()
            if row is not None:
                lastrowid = int(row["id"])
        return _PostgresCursorAdapter(cursor, lastrowid=lastrowid)

    def executemany(self, sql: str, seq_of_params: Sequence[Any]) -> Any:
        conn = self._require_open()
        params_list = [tuple(item) for item in seq_of_params]
        if not params_list:
            return _NoOpCursor()
        translated, _ = translate_sql_for_postgres(sql, has_params=True)
        if translated is None:
            return _NoOpCursor()
        cursor = conn.cursor(row_factory=_hybrid_row_factory)
        cursor.executemany(translated, params_list)
        return _PostgresCursorAdapter(cursor)

    def executescript(self, sql_script: str) -> Any:
        conn = self._require_open()
        for statement in _split_sql_statements(sql_script):
            translated, _ = translate_sql_for_postgres(statement, has_params=False)
            if translated is None:
                continue
            with conn.cursor() as cursor:
                cursor.execute(translated)
        return _NoOpCursor()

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

    def open_connection(self) -> Any:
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
