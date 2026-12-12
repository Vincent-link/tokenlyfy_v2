"""Repository transactions must release SQLite locks on every exit path."""

import sqlite3

import pytest

from hello_agents.infrastructure.database import SQLiteDatabase


def test_connection_commits_and_closes(tmp_path):
    database = SQLiteDatabase(str(tmp_path / "product.db"))
    with database.connect() as connection:
        connection.execute("CREATE TABLE lifecycle (value TEXT)")
        connection.execute("INSERT INTO lifecycle VALUES ('committed')")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
    with database.connect() as reopened:
        assert (
            reopened.execute("SELECT value FROM lifecycle").fetchone()[0] == "committed"
        )


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_connection_rolls_back_and_closes_on_exception(tmp_path, error):
    database = SQLiteDatabase(str(tmp_path / "product.db"))
    with database.connect() as setup:
        setup.execute("CREATE TABLE lifecycle (value TEXT)")
    with pytest.raises(error):
        with database.connect() as connection:
            connection.execute("INSERT INTO lifecycle VALUES ('uncommitted')")
            raise error("interrupted")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
    with database.connect() as reopened:
        assert reopened.execute("SELECT COUNT(*) FROM lifecycle").fetchone()[0] == 0
        reopened.execute("INSERT INTO lifecycle VALUES ('lock released')")
