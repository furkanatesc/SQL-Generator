"""Sprint 32.13 Task 2 — migration v5 `api_key_last_used`."""
import sqlite3

from app.migrations.app_db import APP_MIGRATIONS
from app.migrations.runner import migrate


def _conn(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "app.db"))
    conn.row_factory = sqlite3.Row
    return conn


def _cols(conn):
    return [r["name"] for r in conn.execute("PRAGMA table_info(api_keys)")]


def test_fresh_db_has_last_used_at_and_version_5(tmp_path):
    conn = _conn(tmp_path)
    migrate(conn, APP_MIGRATIONS)
    assert "last_used_at" in _cols(conn)
    assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 5


def test_upgrade_from_v4_keeps_rows_with_null_last_used(tmp_path):
    conn = _conn(tmp_path)
    migrate(conn, APP_MIGRATIONS[:4])
    assert "last_used_at" not in _cols(conn)
    conn.execute(
        "INSERT INTO api_keys (id, name, key_prefix, key_hash, created_at, revoked_at) "
        "VALUES ('k1', 'n', 'pre', 'h', 't', NULL)"
    )
    conn.commit()
    migrate(conn, APP_MIGRATIONS)
    assert "last_used_at" in _cols(conn)
    assert conn.execute("SELECT last_used_at FROM api_keys WHERE id='k1'").fetchone()[0] is None


def test_running_twice_is_noop(tmp_path):
    conn = _conn(tmp_path)
    migrate(conn, APP_MIGRATIONS)
    status = migrate(conn, APP_MIGRATIONS)
    assert status.applied == [] and status.current == 5
    assert _cols(conn).count("last_used_at") == 1
