"""Tests for landed_agent.db."""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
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


def test_concurrent_first_use_migrates_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """8 connections racing on a fresh file: no UNIQUE error, every version applied once."""
    extra = [
        "CREATE TABLE demo (id INTEGER PRIMARY KEY, note TEXT);",
        "INSERT INTO demo (note) VALUES ('applied; once');",
    ]
    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, *extra])
    path = tmp_path / "landed.db"
    barrier = threading.Barrier(8)
    results: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            conn = db.connect(path)
            try:
                barrier.wait()
                version = db.migrate(conn)
            finally:
                conn.close()
        except BaseException as exc:  # collected and asserted below
            with lock:
                errors.append(exc)
            return
        with lock:
            results.append(version)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    assert results == [len(db.MIGRATIONS)] * 8
    conn = db.connect(path)
    try:
        versions = [r[0] for r in conn.execute("SELECT version FROM schema_version")]
        assert sorted(versions) == list(range(1, len(db.MIGRATIONS) + 1))
        assert conn.execute("SELECT note FROM demo").fetchall()[0][0] == "applied; once"
        assert conn.execute("SELECT COUNT(*) FROM demo").fetchone()[0] == 1
    finally:
        conn.close()


def test_migrate_commits_an_open_transaction_first(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "landed.db")
    try:
        saved = conn.isolation_level
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.execute("INSERT INTO notes VALUES ('kept')")
        assert conn.in_transaction
        db.migrate(conn)
        assert conn.isolation_level == saved  # restored after the manual transactions
        other = db.connect(tmp_path / "landed.db")
        try:
            assert other.execute("SELECT body FROM notes").fetchone()[0] == "kept"
        finally:
            other.close()
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("", []),
        ("  ;\n ; ", []),
        ("CREATE TABLE a (x); CREATE TABLE b (y)", ["CREATE TABLE a (x);", "CREATE TABLE b (y)"]),
        ("INSERT INTO a VALUES ('x; y');", ["INSERT INTO a VALUES ('x; y');"]),
        (
            "CREATE TRIGGER t AFTER INSERT ON a BEGIN UPDATE a SET x = 1; END;\nSELECT 1;",
            ["CREATE TRIGGER t AFTER INSERT ON a BEGIN UPDATE a SET x = 1; END;", "SELECT 1;"],
        ),
    ],
)
def test_split_statements(script: str, expected: list[str]) -> None:
    assert db.split_statements(script) == expected


def test_wal_switch_retries_while_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class Conn:
        def execute(self, sql: str) -> None:
            calls.append(sql)
            if len(calls) < 3:
                raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("landed_agent.db.time.sleep", lambda _s: None)
    db._enable_wal(Conn())  # type: ignore[arg-type]
    assert calls == ["PRAGMA journal_mode=WAL"] * 3

    class Broken:
        def execute(self, sql: str) -> None:
            raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(sqlite3.OperationalError, match="disk"):
        db._enable_wal(Broken())  # type: ignore[arg-type]


def test_v3_adds_the_intel_results_ledger_to_an_existing_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "landed.db"
    with monkeypatch.context() as patch:  # a database created before v3
        patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:2])
        conn = db.connect(path)
        assert db.migrate(conn) == 2
        conn.execute(
            "INSERT INTO applications (job_id, applied_at) VALUES ('acme-x', '2026-12-01')"
        )
        conn.commit()
        conn.close()
    conn = db.connect(path)
    try:
        assert db.migrate(conn) == len(db.MIGRATIONS) >= 3
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(intel_results)")}
        assert columns == {"path", "sha256", "provider", "written_at"}
        assert conn.execute("SELECT job_id FROM applications").fetchone()["job_id"] == "acme-x"
        conn.execute(
            "INSERT INTO intel_results VALUES ('.landed/intel/search/a.json', 'ab', 'tavily', 'x')"
        )
        with pytest.raises(sqlite3.IntegrityError):  # one row per results file
            conn.execute(
                "INSERT INTO intel_results VALUES ('.landed/intel/search/a.json', 'cd', 'exa', 'y')"
            )
    finally:
        conn.close()


# ── open_readonly (Stage 9: one shared read-only opener for doctor and the briefing) ─────────


def _ledger(path: Path) -> None:
    conn = db.connect(path)
    try:
        db.migrate(conn)
        conn.execute(
            "INSERT INTO llm_usage (ts, day, model, purpose, cost_usd) VALUES (?, ?, ?, ?, ?)",
            ("2026-12-19T09:00:00+00:00", "2026-12-19", "gpt-x", "scout", 0.25),
        )
        conn.commit()
    finally:
        conn.close()


def _listing(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def test_open_readonly_reads_without_creating_or_changing_files(tmp_path: Path) -> None:
    # Windows forbids '?'. A literal '%3F' still exercises escaping in the file URI.
    filename = "landed%3F.db" if os.name == "nt" else "landed?.db"
    path = tmp_path / "My Data #1" / filename
    path.parent.mkdir()
    _ledger(path)
    before, data = _listing(path.parent), path.read_bytes()
    with contextlib.closing(db.open_readonly(path)) as conn:
        assert conn.execute("SELECT SUM(cost_usd) FROM llm_usage").fetchone()[0] == 0.25
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("DELETE FROM llm_usage")
    assert _listing(path.parent) == before  # no -wal / -shm left behind
    assert path.read_bytes() == data


def test_open_readonly_reads_through_an_open_wal(tmp_path: Path) -> None:
    path = tmp_path / "landed.db"
    writer = db.connect(path)
    try:
        db.migrate(writer)
        writer.execute(
            "INSERT INTO llm_usage (ts, day, model, purpose, cost_usd) VALUES (?, ?, ?, ?, ?)",
            ("2026-12-19T09:00:00+00:00", "2026-12-19", "gpt-x", "prep", 0.5),
        )
        writer.commit()
        assert path.with_name("landed.db-wal").exists()
        with contextlib.closing(db.open_readonly(path)) as conn:
            assert conn.execute("SELECT SUM(cost_usd) FROM llm_usage").fetchone()[0] == 0.5
    finally:
        writer.close()


def test_open_readonly_refuses_missing_files_and_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(FileNotFoundError):
        db.open_readonly(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()  # never created
    folder = tmp_path / "folder.db"
    folder.mkdir()
    with pytest.raises(IsADirectoryError):
        db.open_readonly(folder)
    fifo = tmp_path / "pipe.db"
    if hasattr(os, "mkfifo"):
        os.mkfifo(fifo)
    else:
        # Keep the existence and directory probes real, simulating only the file type.
        fifo.touch()
        is_file = Path.is_file
        monkeypatch.setattr(Path, "is_file", lambda path: path != fifo and is_file(path))
    with pytest.raises(OSError, match="not a regular file"):
        db.open_readonly(fifo)


def test_open_readonly_empty_and_foreign_files(tmp_path: Path) -> None:
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    with (
        contextlib.closing(db.open_readonly(empty)) as conn,
        pytest.raises(sqlite3.OperationalError, match="no such table"),
    ):
        conn.execute("SELECT 1 FROM llm_usage")
    assert empty.read_bytes() == b""
    text = tmp_path / "notes.db"
    text.write_text("not a database, just text " * 40, encoding="utf-8")
    with pytest.raises(sqlite3.DatabaseError), contextlib.closing(db.open_readonly(text)) as conn:
        conn.execute("SELECT 1 FROM llm_usage")
