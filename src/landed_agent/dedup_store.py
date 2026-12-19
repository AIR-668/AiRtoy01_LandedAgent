"""SQLite-backed dedup and history store (INTERFACES §3).

Machine-only state that is cheap to rebuild and never authoritative for a job's status (the vault
is the single source of truth, ADR 0001):

* ``jobs_seen`` — every posting we have looked at, keyed by the hash of its normalised URL, plus a
  company + title fingerprint that catches the same job re-posted under a different URL;
* ``status_history`` — an append-only log of status changes (implements ``StatusHistorySink``);
* ``processed_emails`` — Gmail message IDs already handled by ``/sync-gmail`` (idempotency).
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel

from landed_agent import db

__all__ = [
    "TRACKING_PARAMS",
    "DedupStore",
    "StatusChange",
    "fingerprint",
    "normalize_url",
    "url_hash",
]

TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        # ad / analytics click IDs — safe to drop on every host
        "gclid",
        "gbraid",
        "wbraid",
        "fbclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "trk",
        "trkinfo",
        "trackingid",
        "tracking_id",
        "lever-source",
        "lever-origin",
        "gh_src",
        "gh_jid_src",
    }
)
# Generic names that are tracking on most career sites but could be a real ID elsewhere: dropped
# only when the value is not a plain number (``source=LinkedIn`` goes, ``ref=4711`` stays).
SOFT_TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        "ref",
        "refid",
        "ref_id",
        "referrer",
        "src",
        "source",
        "cmp",
        "campaign",
        "ccuid",
        "jobsource",
        "from",
    }
)
# LinkedIn-only navigation parameters (meaningful IDs on other hosts, e.g. ``position=101``).
LINKEDIN_PARAMS: frozenset[str] = frozenset(
    {
        "currentjobid",
        "eboid",
        "lipi",
        "position",
        "pagenum",
        "alternatechannel",
        "originalsubdomain",
        "refid",
        "trackingid",
    }
)
_HOST_ALIASES = {"job-boards.greenhouse.io": "boards.greenhouse.io"}
_TRACKING_PREFIXES = ("utm_", "_hs", "hsa_", "pk_", "mtm_")
_LINKEDIN_JOB = re.compile(r"/jobs/view/(?:[^/]*-)?(\d{6,})")
_COMPANY_SUFFIX = re.compile(
    r"\b(incorporated|inc|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|gmbh|plc|s\.a|ag)\b\.?",
)
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def _is_tracking(key: str, value: str, host: str) -> bool:
    k = key.lower()
    if k in TRACKING_PARAMS or k.startswith(_TRACKING_PREFIXES):
        return True
    if k in SOFT_TRACKING_PARAMS and not value.strip().isdigit():
        return True
    return host.endswith("linkedin.com") and k in LINKEDIN_PARAMS


def normalize_url(url: str) -> str:
    """Return a canonical form of a job URL so that tracking variants hash identically.

    Lower-cases scheme and host, drops ``www.``-insensitive differences only for LinkedIn job
    links (canonicalised to ``https://www.linkedin.com/jobs/view/<id>``), removes fragments,
    tracking parameters and trailing slashes, and sorts the remaining query parameters.
    """
    raw = url.strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    scheme = (parts.scheme or "https").lower()
    if scheme == "http":
        scheme = "https"
    host = (parts.hostname or "").lower()
    host = _HOST_ALIASES.get(host, host)
    if parts.port and parts.port not in (80, 443):
        host = f"{host}:{parts.port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")

    if host.endswith("linkedin.com"):
        match = _LINKEDIN_JOB.search(path)
        if match:
            return f"https://www.linkedin.com/jobs/view/{match.group(1)}"
        query_id = dict(parse_qsl(parts.query)).get("currentJobId")
        if query_id and query_id.isdigit():
            return f"https://www.linkedin.com/jobs/view/{query_id}"

    path = path.rstrip("/") or "/"
    if host == "jobs.lever.co" and path.endswith("/apply"):
        path = path.removesuffix("/apply") or "/"
    query = urlencode(
        sorted(
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=False)
            if not _is_tracking(k, v, host)
        )
    )
    return urlunsplit((scheme, host, path, query, ""))


def url_hash(url: str) -> str:
    """Return the 16-hex-char SHA-256 prefix of :func:`normalize_url`."""
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()[:16]


def _row_key(url: str | None, fp: str) -> str:
    """Primary key of a ``jobs_seen`` row: the URL hash, or ``fp:<fingerprint>`` without a URL.

    Referral or manually added jobs often have no URL; keying them on the fingerprint keeps them
    from colliding on the hash of the empty string.
    """
    return url_hash(url) if url and normalize_url(url) else "fp:" + fp


def _norm_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(_NON_WORD.sub(" ", text).split())


def fingerprint(company: str, title: str, location: str = "") -> str:
    """Return a 16-hex-char fingerprint of company + title (+ location).

    Case, punctuation, whitespace and legal suffixes (Inc, LLC, Ltd, Corp, …) are ignored;
    seniority words are kept on purpose ("Senior" and "Staff" roles are different jobs).
    """
    company_norm = _norm_text(_COMPANY_SUFFIX.sub(" ", company.casefold()))
    key = "|".join((company_norm, _norm_text(title), _norm_text(location)))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str:
    """UTC ISO-8601 so that string comparison equals time comparison (naive = local time)."""
    return (value or _now()).astimezone(UTC).isoformat(timespec="seconds")


class StatusChange(BaseModel):
    """One row of the status history."""

    job_id: str
    from_status: str
    to_status: str
    note: str = ""
    source: str = "manual"
    at: datetime


class DedupStore:
    """Dedup fingerprints, status history and processed-email ledger in one SQLite file.

    Use as a context manager (``with DedupStore(path) as store: ...``) or call :meth:`close`.
    Implements the ``StatusHistorySink`` protocol used by ``vault_io.set_status``.
    """

    def __init__(self, db_path: Path) -> None:
        self.path = Path(db_path)
        self._conn: sqlite3.Connection = db.connect(self.path)
        db.migrate(self._conn)

    # ── lifecycle ────────────────────────────────────────────────────────────────────────────
    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # ── jobs_seen ────────────────────────────────────────────────────────────────────────────
    def is_seen(
        self,
        *,
        url: str | None = None,
        company: str | None = None,
        title: str | None = None,
        location: str = "",
    ) -> bool:
        """Return True when the URL hash or the company + title fingerprint is already known."""
        if (
            url
            and normalize_url(url)
            and self._conn.execute(
                "SELECT 1 FROM jobs_seen WHERE url_hash = ?", (url_hash(url),)
            ).fetchone()
        ):
            return True
        if company and title:
            fp = fingerprint(company, title, location)
            row = self._conn.execute("SELECT 1 FROM jobs_seen WHERE fingerprint = ?", (fp,))
            if row.fetchone():
                return True
        return False

    def mark_seen(
        self,
        *,
        url: str,
        company: str,
        title: str,
        source: str,
        location: str = "",
        job_id: str | None = None,
        seen_at: datetime | None = None,
    ) -> bool:
        """Record a posting; return True if it was new (neither URL nor fingerprint known)."""
        new = not self.is_seen(url=url, company=company, title=title, location=location)
        fp = fingerprint(company, title, location)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO jobs_seen
                    (url_hash, fingerprint, company, title, location, url, source,
                     first_seen, job_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url_hash) DO UPDATE SET
                    job_id = COALESCE(jobs_seen.job_id, excluded.job_id)
                """,
                (
                    _row_key(url, fp),
                    fp,
                    company,
                    title,
                    location,
                    normalize_url(url),
                    source,
                    _iso(seen_at),
                    job_id,
                ),
            )
        return new

    def link_job(
        self,
        *,
        url: str,
        job_id: str,
        company: str = "",
        title: str = "",
        location: str = "",
    ) -> None:
        """Attach a vault ``job_id`` to a previously seen posting (URL, or company + title)."""
        key = _row_key(url, fingerprint(company, title, location))
        with self._conn:
            self._conn.execute("UPDATE jobs_seen SET job_id = ? WHERE url_hash = ?", (job_id, key))

    def mark_applied(self, job_id: str, *, applied_at: datetime | None = None) -> None:
        """Remember that ``job_id`` was submitted (prevents duplicate applications)."""
        with self._conn:
            self._conn.execute(
                "INSERT INTO applications (job_id, applied_at) VALUES (?, ?) "
                "ON CONFLICT(job_id) DO NOTHING",
                (job_id, _iso(applied_at)),
            )

    def is_applied(self, job_id: str) -> bool:
        """Return True if :meth:`mark_applied` was called for ``job_id``."""
        row = self._conn.execute("SELECT 1 FROM applications WHERE job_id = ?", (job_id,))
        return row.fetchone() is not None

    # ── status_history (StatusHistorySink) ───────────────────────────────────────────────────
    def record_status(
        self,
        job_id: str,
        from_status: str,
        to_status: str,
        *,
        note: str = "",
        source: str = "manual",
        at: datetime | None = None,
    ) -> None:
        """Append one status change to the history log."""
        with self._conn:
            self._conn.execute(
                "INSERT INTO status_history (job_id, from_status, to_status, note, source, at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (job_id, str(from_status), str(to_status), note, source, _iso(at)),
            )

    def status_history(
        self, job_id: str | None = None, *, since: datetime | None = None
    ) -> list[StatusChange]:
        """Return status changes, oldest first, optionally filtered by job and start time."""
        sql = "SELECT job_id, from_status, to_status, note, source, at FROM status_history"
        clauses: list[str] = []
        params: list[str] = []
        if job_id is not None:
            clauses.append("job_id = ?")
            params.append(job_id)
        if since is not None:
            clauses.append("at >= ?")
            params.append(_iso(since))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY at, id"
        return [StatusChange(**dict(row)) for row in self._conn.execute(sql, params)]

    # ── processed_emails ─────────────────────────────────────────────────────────────────────
    def is_email_processed(self, message_id: str) -> bool:
        """Return True if the Gmail message was already handled."""
        row = self._conn.execute(
            "SELECT 1 FROM processed_emails WHERE message_id = ?", (message_id,)
        )
        return row.fetchone() is not None

    def mark_email_processed(
        self,
        message_id: str,
        *,
        thread_id: str | None,
        job_id: str | None,
        category: str,
        processed_at: datetime | None = None,
    ) -> None:
        """Record a handled Gmail message (idempotent)."""
        with self._conn:
            self._conn.execute(
                "INSERT INTO processed_emails "
                "(message_id, thread_id, job_id, category, processed_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(message_id) DO NOTHING",
                (message_id, thread_id, job_id, category, _iso(processed_at)),
            )

    # ── misc ─────────────────────────────────────────────────────────────────────────────────
    def stats(self) -> dict[str, int]:
        """Return row counts per table."""
        tables = ("jobs_seen", "applications", "status_history", "processed_emails")
        return {
            table: int(self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608
            for table in tables
        }
