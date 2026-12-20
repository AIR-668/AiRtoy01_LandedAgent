"""SQLite state database (dedup, status history, LLM usage) with forward-only migrations.

``MIGRATIONS[i]`` is the SQL script that upgrades the schema from version ``i`` to ``i + 1``.
Later stages *append* scripts; never edit or reorder an existing one. :func:`open_readonly` is
the one way to *look* at the database (``doctor``, the briefing): it never creates or changes a
file.
"""

from __future__ import annotations

import errno
import logging
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from landed_agent.errors import LandedError

__all__ = [
    "MIGRATIONS",
    "connect",
    "migrate",
    "open_readonly",
    "schema_version",
    "split_statements",
]

logger = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # v1 — LLM usage ledger (llm.UsageLedger). ok: 1 = success, 0 = failed, -1 = in flight
    # (a budget reservation costed at its worst-case estimate until the call settles).
    """
    CREATE TABLE IF NOT EXISTS llm_usage (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        ts                TEXT    NOT NULL,
        day               TEXT    NOT NULL,
        model             TEXT    NOT NULL,
        purpose           TEXT    NOT NULL,
        prompt_tokens     INTEGER NOT NULL DEFAULT 0,
        completion_tokens INTEGER NOT NULL DEFAULT 0,
        cost_usd          REAL    NOT NULL DEFAULT 0,
        ok                INTEGER NOT NULL DEFAULT 1
    );
    CREATE INDEX IF NOT EXISTS idx_llm_usage_day ON llm_usage (day);
    """,
    # v2 — dedup, applications, status history, processed emails (dedup_store.DedupStore)
    """
    CREATE TABLE IF NOT EXISTS jobs_seen (
        url_hash    TEXT PRIMARY KEY,
        fingerprint TEXT NOT NULL,
        company     TEXT NOT NULL,
        title       TEXT NOT NULL,
        location    TEXT NOT NULL DEFAULT '',
        url         TEXT NOT NULL,
        source      TEXT NOT NULL DEFAULT '',
        first_seen  TEXT NOT NULL,
        job_id      TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_jobs_seen_fingerprint ON jobs_seen (fingerprint);
    CREATE INDEX IF NOT EXISTS idx_jobs_seen_job_id ON jobs_seen (job_id);

    CREATE TABLE IF NOT EXISTS applications (
        job_id     TEXT PRIMARY KEY,
        applied_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS status_history (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id      TEXT NOT NULL,
        from_status TEXT,
        to_status   TEXT NOT NULL,
        note        TEXT NOT NULL DEFAULT '',
        source      TEXT NOT NULL DEFAULT 'manual',
        at          TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_status_history_job ON status_history (job_id, at);

    CREATE TABLE IF NOT EXISTS processed_emails (
        message_id   TEXT PRIMARY KEY,
        thread_id    TEXT,
        job_id       TEXT,
        category     TEXT NOT NULL,
        processed_at TEXT NOT NULL
    );
    """,
    # v3 — search results files `landed intel search` wrote with a live provider (cli_prep):
    # only these, unchanged (same sha256), may drive a live `intel fetch --from`.
    """
    CREATE TABLE IF NOT EXISTS intel_results (
        path       TEXT PRIMARY KEY,
        sha256     TEXT NOT NULL,
        provider   TEXT NOT NULL,
        written_at TEXT NOT NULL
    );
    """,
]

_VERSION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT    NOT NULL
)
"""


_BUSY_TIMEOUT_S = 10.0


def _enable_wal(conn: sqlite3.Connection) -> None:
    """Switch to WAL, retrying while another connection holds the lock.

    Converting a fresh file to WAL needs an exclusive lock and SQLite reports ``database is
    locked`` immediately (without the busy handler) when several processes create it at once.
    """
    deadline = time.monotonic() + _BUSY_TIMEOUT_S
    delay = 0.005
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.1)


def connect(path: Path) -> sqlite3.Connection:
    """Open (creating parent directories) the SQLite database at ``path``.

    The connection uses WAL journaling, enforces foreign keys and returns :class:`sqlite3.Row`
    rows. The caller owns the connection and must close it.
    """
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(path, timeout=_BUSY_TIMEOUT_S)
        conn.row_factory = sqlite3.Row
        _enable_wal(conn)
        conn.execute("PRAGMA foreign_keys=ON")
    except sqlite3.Error as exc:
        if conn is not None:
            conn.close()
        raise LandedError(
            f"无法打开本地数据库 `{path}`。",
            why=f"SQLite 报错：{exc}",
            fix="确认这个目录可写、文件没有损坏；也可以在 `.env` 中用 LANDED_DB_PATH 换一个位置。",
            code="db_error",
            title="无法打开本地数据库",
        ) from exc
    return conn


def open_readonly(path: Path) -> sqlite3.Connection:
    """Open an existing SQLite database without creating, migrating or writing anything.

    For commands that only look (``doctor``, the briefing's cost line). The database is opened
    through a ``file:`` URI (``Path.as_uri``: spaces, ``#`` and ``?`` are percent-encoded):
    ``?immutable=1`` when no ``-wal`` file exists (nobody has it open; SQLite then creates no
    ``-wal`` / ``-shm`` either), otherwise ``?mode=ro``, which reads through the write-ahead
    log. A missing path or one that is not a regular file is refused before SQLite sees it
    (``mode=ro`` never creates a file; a directory would only fail later with "disk I/O
    error"). A 0-byte file opens; queries on it report ``no such table``. The caller owns the
    connection and must close it.

    Raises:
        FileNotFoundError: ``path`` does not exist.
        IsADirectoryError: ``path`` is a directory.
        OSError: ``path`` is another kind of non-regular file (FIFO, socket, device).
        sqlite3.Error: SQLite cannot open it.
    """
    path = Path(path).expanduser()
    if not path.exists():
        raise FileNotFoundError(errno.ENOENT, "database file not found", str(path))
    if path.is_dir():
        raise IsADirectoryError(errno.EISDIR, "database path is a directory", str(path))
    if not path.is_file():
        raise OSError(errno.EINVAL, "database path is not a regular file", str(path))
    wal = path.with_name(path.name + "-wal")
    uri = path.resolve().as_uri() + ("?mode=ro" if wal.exists() else "?immutable=1")
    return sqlite3.connect(uri, uri=True)


def schema_version(conn: sqlite3.Connection) -> int:
    """Return the current schema version (0 for a fresh database)."""
    try:
        row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    except sqlite3.OperationalError:  # no schema_version table yet
        return 0
    return int(row[0] or 0)


def split_statements(script: str) -> list[str]:
    """Split an SQL script into complete statements (``;`` inside strings / triggers is kept).

    Used instead of ``executescript()``, which would COMMIT the surrounding transaction.
    """
    statements: list[str] = []
    buffer = ""
    pieces = script.split(";")
    for index, piece in enumerate(pieces):
        buffer += piece
        if index < len(pieces) - 1:
            buffer += ";"
        if sqlite3.complete_statement(buffer):
            if buffer.strip(" \t\r\n;"):
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip(" \t\r\n;"):
        statements.append(buffer.strip())
    return statements


def _migration_error(version: int, exc: sqlite3.Error) -> LandedError:
    return LandedError(
        f"无法把本地数据库升级到 v{version}，数据库保持原样。",
        why=f"SQLite 报错：{exc}",
        fix="先备份再删除这个数据库文件（位置见 `landed config paths`），"
        "下次运行会自动重建；如果问题重复出现，请提交 issue。",
        code="db_migration_failed",
        title="本地数据库升级失败",
    )


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every pending migration in order (idempotent) and return the schema version.

    Safe under concurrency (threads or processes sharing the file): each migration runs in its
    own ``BEGIN IMMEDIATE`` transaction together with its ``schema_version`` row, and the
    version is re-read inside that transaction, so a version applied meanwhile by another
    connection is skipped. A failure rolls back and leaves the previous version.
    """
    target = len(MIGRATIONS)
    current = schema_version(conn)
    if current >= target:
        if current > target:
            logger.warning(
                "Database schema v%d is newer than this version of Landed Agent (v%d).",
                current,
                target,
            )
        return current
    if conn.in_transaction:
        conn.commit()
    saved_isolation = conn.isolation_level
    conn.isolation_level = None  # manual transaction control below
    try:
        while True:
            version = 0
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(_VERSION_TABLE)
                current = schema_version(conn)
                if current >= len(MIGRATIONS):
                    conn.execute("COMMIT")
                    return current
                version = current + 1
                for statement in split_statements(MIGRATIONS[version - 1]):
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                    (version, datetime.now(UTC).isoformat(timespec="seconds")),
                )
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise _migration_error(version or current + 1, exc) from exc
            logger.debug("Applied database migration v%d", version)
    finally:
        conn.isolation_level = saved_isolation
