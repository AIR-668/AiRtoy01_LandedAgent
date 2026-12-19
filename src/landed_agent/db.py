"""SQLite state database (dedup, status history, LLM usage) with forward-only migrations.

``MIGRATIONS[i]`` is the SQL script that upgrades the schema from version ``i`` to ``i + 1``.
Later stages *append* scripts; never edit or reorder an existing one.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from landed_agent.errors import LandedError

__all__ = ["MIGRATIONS", "connect", "migrate", "schema_version"]

logger = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # v1 — LLM usage ledger (llm.UsageLedger)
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
]

_VERSION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT    NOT NULL
)
"""


def connect(path: Path) -> sqlite3.Connection:
    """Open (creating parent directories) the SQLite database at ``path``.

    The connection uses WAL journaling, enforces foreign keys and returns :class:`sqlite3.Row`
    rows. The caller owns the connection and must close it.
    """
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
    except sqlite3.Error as exc:
        raise LandedError(
            f"无法打开本地数据库 `{path}`。",
            why=f"SQLite 报错：{exc}",
            fix="确认这个目录可写、文件没有损坏；也可以在 `.env` 中用 LANDED_DB_PATH 换一个位置。",
            code="db_error",
            title="无法打开本地数据库",
        ) from exc
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    """Return the current schema version (0 for a fresh database)."""
    conn.execute(_VERSION_TABLE)
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return int(row[0] or 0)


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every pending migration in order (idempotent) and return the schema version.

    Each migration runs in its own transaction together with its ``schema_version`` row, so a
    failure leaves the database at the previous version.
    """
    current = schema_version(conn)
    conn.commit()
    if current > len(MIGRATIONS):
        logger.warning(
            "Database schema v%d is newer than this version of Landed Agent (v%d).",
            current,
            len(MIGRATIONS),
        )
        return current
    for version in range(current + 1, len(MIGRATIONS) + 1):
        script = MIGRATIONS[version - 1]
        applied_at = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            # executescript() cannot bind parameters; BEGIN keeps the script and its version
            # row in one transaction.
            conn.executescript(f"BEGIN;\n{script}\n;")
            conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                (version, applied_at),
            )
            conn.commit()
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.rollback()
            raise LandedError(
                f"无法把本地数据库升级到 v{version}，数据库保持原样。",
                why=f"SQLite 报错：{exc}",
                fix="先备份再删除这个数据库文件（位置见 `landed config paths`），"
                "下次运行会自动重建；如果问题重复出现，请提交 issue。",
                code="db_migration_failed",
                title="本地数据库升级失败",
            ) from exc
        logger.debug("Applied database migration v%d", version)
    return len(MIGRATIONS)
