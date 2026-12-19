"""Tests for landed_agent.db."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest

from landed_agent import db
from landed_agent.errors import LandedError


def test_connect_creates_parents_and_sets_pragmas(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "landed.db"
    conn = db.connect(path)
    try:
        assert path.exists()
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.row_factory is sqlite3.Row
    finally:
        conn.close()


def test_connect_failure_is_a_landed_error(tmp_path: Path) -> None:
    directory = tmp_path / "is_a_dir.db"
    directory.mkdir()
    with pytest.raises(LandedError) as info:
        db.connect(directory)
    assert info.value.code == "db_error"
    assert "LANDED_DB_PATH" in info.value.fix


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "landed.db")
    try:
        assert db.schema_version(conn) == 0
        assert db.migrate(conn) == len(db.MIGRATIONS)
        assert db.migrate(conn) == len(db.MIGRATIONS)
        rows = conn.execute("SELECT version FROM schema_version ORDER BY version").fetchall()
        assert [r["version"] for r in rows] == list(range(1, len(db.MIGRATIONS) + 1))
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(llm_usage)")}
        assert columns == {
            "id",
            "ts",
            "day",
            "model",
            "purpose",
            "prompt_tokens",
            "completion_tokens",
            "cost_usd",
            "ok",
        }
    finally:
        conn.close()


def test_migrate_applies_appended_migrations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = db.connect(tmp_path / "landed.db")
    try:
        db.migrate(conn)
        extra = "CREATE TABLE demo (id INTEGER PRIMARY KEY);"
        monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, extra])
        assert db.migrate(conn) == len(db.MIGRATIONS)
        assert conn.execute("SELECT COUNT(*) FROM demo").fetchone()[0] == 0
    finally:
        conn.close()


def test_failed_migration_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conn = db.connect(tmp_path / "landed.db")
    try:
        before = db.migrate(conn)
        broken = "CREATE TABLE half (id INTEGER); THIS IS NOT SQL;"
        monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, broken])
        with pytest.raises(LandedError) as info:
            db.migrate(conn)
        assert info.value.code == "db_migration_failed"
        assert db.schema_version(conn) == before
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        assert "half" not in tables
    finally:
        conn.close()


def test_newer_database_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    conn = db.connect(tmp_path / "landed.db")
    try:
        db.migrate(conn)
        conn.execute("INSERT INTO schema_version VALUES (99, 'later')")
        conn.commit()
        with caplog.at_level(logging.WARNING, logger="landed_agent.db"):
            assert db.migrate(conn) == 99
        assert "newer" in caplog.text
    finally:
        conn.close()
