"""Tests for ``gmail_client``: read-only access, retries, token safety, OAuth and queries."""

from __future__ import annotations

import json
import logging
import os
import re
import stat
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httplib2
import pytest
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.errors import HttpError

from landed_agent import gmail_client
from landed_agent.config import get_settings, reset_settings_cache
from landed_agent.errors import (
    ConfigError,
    ExternalServiceError,
    LandedError,
    MissingCredentialError,
    SchemaValidationError,
)
from landed_agent.gmail_client import (
    ATS_SENDER_DOMAINS,
    JOB_BOARD_DOMAINS,
    METADATA_HEADERS,
    SCOPES,
    EmailMessage,
    FixtureReader,
    GmailReader,
    authorize,
    build_queries,
    check_client_secrets,
    credential_status,
    domain_matches,
    get_reader,
    load_credentials,
    load_messages,
    parse_message,
    secure_token_file,
    write_token,
)

FIXTURES = Path(__file__).parent / "fixtures" / "gmail"
API = json.loads((FIXTURES / "api_messages.json").read_text(encoding="utf-8"))
READONLY = "https://www.googleapis.com/auth/gmail.readonly"
MODIFY = "https://www.googleapis.com/auth/gmail.modify"
CLIENT_SECRET = "fake-" + "client-secret"  # assembled at runtime (secret scanners)


# ── a fake Gmail service that only allows users().messages().list / get ─────────────────────

_LIST_PARAMS = {"userId", "q", "maxResults", "pageToken", "labelIds", "includeSpamTrash"}
_GET_PARAMS = {"userId", "id", "format", "metadataHeaders"}


class ForbiddenCallError(AssertionError):
    """A test double was asked for something other than messages().list / get."""


class _Strict:
    def __getattr__(self, name: str) -> Any:
        raise ForbiddenCallError(f"{type(self).__name__}.{name} is not allowed (read-only)")


class FakeRequest(_Strict):
    def __init__(self, outcome: Callable[[], Any]) -> None:
        self._outcome = outcome

    def execute(self, **kwargs: Any) -> Any:
        assert not kwargs
        return self._outcome()


class FakeMessages(_Strict):
    def __init__(self, service: FakeService) -> None:
        self._service = service

    def list(self, **kwargs: Any) -> FakeRequest:
        assert set(kwargs) <= _LIST_PARAMS, kwargs
        assert kwargs["userId"] == "me"
        assert 1 <= kwargs["maxResults"] <= 500
        self._service.calls.append(("list", kwargs))
        return FakeRequest(lambda: self._service.answer("list", kwargs))

    def get(self, **kwargs: Any) -> FakeRequest:
        assert set(kwargs) <= _GET_PARAMS, kwargs
        assert kwargs["userId"] == "me"
        assert kwargs["format"] == "metadata"
        assert kwargs["metadataHeaders"] == ["From", "Subject", "Date"]
        self._service.calls.append(("get", kwargs))
        return FakeRequest(lambda: self._service.answer("get", kwargs))


class FakeUsers(_Strict):
    def __init__(self, service: FakeService) -> None:
        self._service = service

    def messages(self) -> FakeMessages:
        return FakeMessages(self._service)

    def getProfile(self, **kwargs: Any) -> FakeRequest:  # noqa: N802 - Google's method name
        assert kwargs == {"userId": "me"}, kwargs
        self._service.calls.append(("profile", kwargs))
        return FakeRequest(lambda: self._service.answer("profile", kwargs))


class FakeService(_Strict):
    """Serves ``api_messages.json``; ``failures[kind]`` are raised first, in order."""

    def __init__(self, pages: list[dict[str, Any]] | None = None, **failures: list[Any]) -> None:
        self.pages = pages if pages is not None else API["list_pages"]
        self.messages_by_id: dict[str, Any] = dict(API["messages"])
        self.failures = {kind: list(items) for kind, items in failures.items()}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def users(self) -> FakeUsers:
        return FakeUsers(self)

    def answer(self, kind: str, kwargs: dict[str, Any]) -> Any:
        queue = self.failures.get(kind) or []
        if queue:
            raise queue.pop(0)
        if kind == "profile":
            return {"emailAddress": "chloe.lee@example.com", "messagesTotal": 3}
        if kind == "list":
            token = kwargs.get("pageToken")
            index = 0 if token is None else int(token.rsplit("-", 1)[1]) - 1
            return self.pages[index]
        return self.messages_by_id[kwargs["id"]]


def http_error(status: int, reason: str = "", message: str = "error") -> HttpError:
    body: dict[str, Any] = {"error": {"code": status, "message": message}}
    if reason:
        body["error"]["errors"] = [{"reason": reason, "message": message}]
    resp = httplib2.Response({"status": str(status), "reason": message})
    return HttpError(resp, json.dumps(body).encode("utf-8"), uri="https://gmail.invalid/x")


def reader(service: Any, **kwargs: Any) -> tuple[GmailReader, list[float]]:
    sleeps: list[float] = []
    kwargs.setdefault("min_interval_s", 0)
    return GmailReader(service, sleep=sleeps.append, **kwargs), sleeps


# ── token helpers ───────────────────────────────────────────────────────────────────────────


def token_info(**overrides: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "token": "fake-access-token",
        "refresh_token": "fake-refresh-token",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "landed-test.apps.googleusercontent.com",
        "client_secret": CLIENT_SECRET,
        "scopes": [READONLY],
        "expiry": "2099-01-01T00:00:00Z",
    }
    info.update(overrides)
    return info


def write_json(path: Path, data: Any, mode: int = 0o600) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(mode)
    return path


def client_secrets(path: Path, kind: str = "installed", **overrides: Any) -> Path:
    body = {
        "client_id": "landed-test.apps.googleusercontent.com",
        "client_secret": CLIENT_SECRET,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    body.update(overrides)
    return write_json(path, {kind: body}, 0o644)


@pytest.fixture
def mode_of(monkeypatch: pytest.MonkeyPatch) -> Callable[[Path], int]:
    """Verify native POSIX bits or the mode requested on the same file before replacement."""
    if os.name != "nt":
        return lambda path: stat.S_IMODE(path.stat().st_mode)

    # Windows chmod only toggles read-only. Track requests by file ID across os.replace.
    requested: dict[int, int] = {}
    chmod = Path.chmod

    def record(path: Path, mode: int) -> None:
        chmod(path, mode)
        requested[path.stat().st_ino] = mode

    monkeypatch.setattr(Path, "chmod", record)
    return lambda path: requested[path.stat().st_ino]


@pytest.fixture
def posix_mode(
    monkeypatch: pytest.MonkeyPatch, mode_of: Callable[[Path], int]
) -> Callable[[Path], int]:
    """Exercise the POSIX repair branch even on Windows. Native Windows checks stay separate."""
    if os.name == "nt":
        monkeypatch.setattr(gmail_client, "sys", SimpleNamespace(platform="linux"))
        monkeypatch.setattr(gmail_client, "_mode", mode_of)
    return mode_of


# ── constants and the read-only guarantee ───────────────────────────────────────────────────


def test_scope_is_exactly_gmail_readonly() -> None:
    assert SCOPES == (READONLY,)
    assert METADATA_HEADERS == ("From", "Subject", "Date")


def test_sources_never_mention_a_write_scope_or_method() -> None:
    src = Path(gmail_client.__file__).parent
    for path in sorted(src.glob("*.py")):  # every module, so later stages are covered too
        name, text = path.name, path.read_text(encoding="utf-8")
        assert "gmail.modify" not in text
        assert "gmail.send" not in text
        assert "gmail.compose" not in text
        assert "mail.google.com" not in text
        found = re.findall(
            r"\.(send|modify|trash|untrash|delete|batchModify|batchDelete|import_|insert|watch"
            r"|stop)\(\s*userId",
            text,
        )
        assert not found, (name, found)
        if name in {"gmail_client.py", "cli_gmail.py", "email_sync.py"}:
            resources = re.findall(r"\.(drafts|labels|settings|threads|history)\(\)", text)
            assert not resources, (name, resources)
    for method in ("send", "delete", "modify", "trash", "insert", "batch_modify"):
        assert not hasattr(GmailReader, method)


@pytest.mark.parametrize(
    ("address", "masked"),
    [
        ("chloe.lee@example.com", "ch…ee@example.com"),
        ("Chloe@Example.COM", "C…e@example.com"),
        ("abcde@example.com", "a…e@example.com"),
        ("abcd@example.com", "a…d@example.com"),
        ("ab@example.com", "a…@example.com"),
        ("x@example.com", "x…@example.com"),
        ('"john@doe"@example.com', '"j…e"@example.com'),  # the last @ separates the domain
        ("a@b@example.com", "a…b@example.com"),
        ("Chloe Lee <chloe.lee@example.com>", "…"),
        ("chloe.lee@example.com\nInjected: line", "…"),
        ("chloe.lee@" + "a" * 250 + ".com", "…"),
        ("chloe.lee@example", "…"),  # a domain without a dot
        ("not-an-address", "…"),
        ("@example.com", "…"),
        ("", "…"),
    ],
)
def test_mask_email(address: str, masked: str) -> None:
    assert gmail_client.mask_email(address) == masked


def test_account_email_reads_the_profile_only() -> None:
    service = FakeService()
    gmail, _ = reader(service)
    assert gmail.account_email() == "chloe.lee@example.com"
    assert service.calls == [("profile", {"userId": "me"})]


def test_account_email_ignores_a_malformed_profile() -> None:
    service = FakeService()
    service.answer = lambda kind, kwargs: ["not", "a", "profile"]  # type: ignore[method-assign]
    gmail, _ = reader(service)
    assert gmail.account_email() == ""


def test_account_email_retries_and_wraps_errors() -> None:
    service = FakeService(profile=[http_error(503), http_error(401, message="bad")])
    gmail, sleeps = reader(service, max_retries=2)
    with pytest.raises(LandedError):
        gmail.account_email()
    assert len(sleeps) == 1


def test_fake_service_refuses_write_methods() -> None:
    service = FakeService()
    with pytest.raises(ForbiddenCallError):
        service.users().messages().send(userId="me", body={})
    with pytest.raises(ForbiddenCallError):
        service.users().labels()
    with pytest.raises(ForbiddenCallError):
        service.users().messages().modify(userId="me", id="x", body={})


def test_ats_domains_cover_the_contract_list() -> None:
    for domain in ("greenhouse.io", "lever.co", "ashbyhq.com", "myworkday.com", "hackerrank.com"):
        assert domain in ATS_SENDER_DOMAINS
    assert JOB_BOARD_DOMAINS <= ATS_SENDER_DOMAINS


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        ("greenhouse.io", "greenhouse.io"),
        ("us.greenhouse-mail.io", "greenhouse-mail.io"),
        ("Hire.Lever.co", "lever.co"),
        ("evilgreenhouse.io", None),
        ("", None),
    ],
)
def test_domain_matches(domain: str, expected: str | None) -> None:
    assert domain_matches(domain, ["greenhouse.io", "greenhouse-mail.io", "lever.co"]) == expected


ZWSP, CYRILLIC_A, FULLWIDTH_A = "\u200b", "\u0430", "\uff41"
LOOKALIKES = [
    pytest.param(f"acme{ZWSP}.example", id="zero-width-space"),
    pytest.param(f"acme.exam{ZWSP}ple", id="zero-width-inside"),
    pytest.param(f"{CYRILLIC_A}cme.example", id="cyrillic-a"),
    pytest.param(f"{FULLWIDTH_A}cme.example", id="full-width-a"),
    pytest.param("acme\u00ad.example", id="soft-hyphen"),
    pytest.param("acme_.example", id="underscore"),
    pytest.param("-acme.example", id="leading-hyphen"),
    pytest.param(".acme.example", id="leading-dot"),
    pytest.param("acme..example", id="empty-label"),
    pytest.param("\u212aacme.example", id="kelvin-sign"),  # lower() would make it ASCII "k"
]


def test_a_kelvin_sign_never_becomes_an_ascii_k() -> None:
    """``"\u212a".lower() == "k"``: the ASCII check must come before lower-casing."""
    assert gmail_client._clean_domain("\u212aontoso.example") == ""
    assert domain_matches("\u212aontoso.example", ["kontoso.example"]) is None


@pytest.mark.parametrize("domain", LOOKALIKES)
def test_lookalike_domains_are_no_domain_evidence(domain: str) -> None:
    """Repro: ``acme<U+200B>.example`` used to be cleaned into ``acme.example``."""
    assert domain_matches(domain, ["acme.example"]) is None
    assert gmail_client._clean_domain(domain) == ""
    message = EmailMessage(
        message_id="m-look", sender=f"HR <hr@{domain}>", date="2026-12-01T00:00:00Z"
    )
    assert message.sender_domain == ""
    assert domain_matches(message.sender_domain, ["acme.example"]) is None


@pytest.mark.parametrize(
    ("domain", "cleaned"),
    [
        ("ACME.Example", "acme.example"),
        (" acme.example. ", "acme.example"),
        ("a-1.b2.io", "a-1.b2.io"),
        ("acme .example", ""),
    ],
)
def test_plain_domains_are_kept(domain: str, cleaned: str) -> None:
    assert gmail_client._clean_domain(domain) == cleaned
    assert bool(domain_matches(domain, ["acme.example", "b2.io"])) is bool(cleaned)


# ── EmailMessage / parse_message / load_messages ────────────────────────────────────────────


def test_parse_message_from_metadata_response() -> None:
    msg = parse_message(API["messages"]["18cc0a1b2c3d4e01"])
    assert msg.message_id == "18cc0a1b2c3d4e01"
    assert msg.thread_id == "18cc0a1b2c3d4e01"
    assert msg.sender == "Tailspin Payments Careers"
    assert msg.sender_email == "careers@tailspin.example"
    assert msg.sender_domain == "tailspin.example"
    assert msg.subject == "Résumé reçu — Tailspin Payments"  # RFC 2047 decoded
    assert msg.snippet == "Thank you for applying to Tailspin Payments & we'll be in touch soon."
    assert msg.date == datetime(2026, 12, 16, 17, 0, tzinfo=UTC)
    assert msg.labels == ["INBOX", "UNREAD"]


def test_parse_message_falls_back_to_date_header_and_lowercase_names() -> None:
    msg = parse_message(API["messages"]["18cc0a1b2c3d4e02"])
    assert msg.thread_id == "18c9f3a2b10e4d12"
    assert msg.sender == "Tailspin Payments"
    assert msg.subject == "OA reminder"
    assert msg.date == datetime(2026, 12, 17, 18, 30, tzinfo=UTC)


def test_parse_message_without_any_date_uses_now() -> None:
    raw = {"id": "abc", "payload": {"headers": [{"name": "Subject", "value": "Hi"}]}}
    before = datetime.now(UTC)
    msg = parse_message(raw)
    assert msg.thread_id == "abc"
    assert msg.date >= before - timedelta(seconds=1)
    assert msg.sender == ""


def test_parse_message_bad_internal_date_and_bad_header() -> None:
    raw = {
        "id": "abc",
        "internalDate": "not-a-number",
        "payload": {"headers": [{"name": "Date", "value": "garbage"}, {"value": "no name"}]},
    }
    assert parse_message(raw).date.tzinfo is not None


def test_email_message_cleans_untrusted_text() -> None:
    msg = EmailMessage(
        message_id="m-1",
        sender="Recruiter\x00 <Jobs@Fabrikam.Example>",
        subject="Line one\nline two\t" + "x" * 400,
        snippet="a\r\nb",
        date=datetime(2026, 12, 1, 9, 0),  # naive = UTC
    )
    assert msg.sender_email == "jobs@fabrikam.example"
    assert msg.sender_domain == "fabrikam.example"
    assert "\n" not in msg.subject
    assert len(msg.subject) <= 300
    assert msg.snippet == "a b"
    assert msg.date.tzinfo is UTC
    assert msg.thread_id == "m-1"
    assert msg.text.startswith("Line one line two")


def test_email_message_domain_from_sender_domain_only() -> None:
    msg = EmailMessage(
        message_id="m-2", sender="ATS", sender_domain="Hire.Lever.co", date="2026-12-01T00:00:00Z"
    )
    assert msg.sender_domain == "hire.lever.co"
    assert msg.sender_email == ""


@pytest.mark.parametrize("bad_id", ["", "has space", "has/slash", "x" * 200])
def test_email_message_rejects_unsafe_ids(bad_id: str) -> None:
    with pytest.raises(ValueError, match=r"message_id|thread_id|ID|id"):
        EmailMessage(message_id=bad_id, date="2026-12-01T00:00:00Z")


def test_email_message_decodes_encoded_words_and_keeps_broken_ones() -> None:
    good = EmailMessage(message_id="a", subject="=?UTF-8?Q?Caf=C3=A9?=", date="2026-12-01T00:00Z")
    assert good.subject == "Café"
    broken = EmailMessage(message_id="b", subject="=?bogus?Q?x?=", date="2026-12-01T00:00Z")
    assert broken.subject


def test_load_messages_fixture_files() -> None:
    simple = load_messages(FIXTURES / "messages.json")
    assert len(simple) == 13
    assert all(m.date.tzinfo for m in simple)


def test_load_messages_raw_list(tmp_path: Path) -> None:
    path = write_json(tmp_path / "raw.json", list(API["messages"].values()))
    messages = load_messages(path)
    assert messages[0].message_id == "18cc0a1b2c3d4e01"


def test_load_messages_errors(tmp_path: Path) -> None:
    with pytest.raises(LandedError) as missing:
        load_messages(tmp_path / "nope.json")
    assert missing.value.code == "file_not_found"
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(SchemaValidationError):
        load_messages(bad)
    with pytest.raises(SchemaValidationError):
        load_messages(write_json(tmp_path / "shape.json", {"items": []}))
    with pytest.raises(SchemaValidationError) as item:
        load_messages(write_json(tmp_path / "item.json", [{"message_id": "ok"}]))
    assert item.value.details["index"] == 0


# ── GmailReader ─────────────────────────────────────────────────────────────────────────────


def test_search_pages_dedupes_and_uses_metadata_only() -> None:
    service = FakeService()
    gmail, _ = reader(service)
    messages = gmail.search("newer_than:14d (from:greenhouse.io)", max_results=50)
    assert [m.message_id for m in messages] == [
        "18cc0a1b2c3d4e01",
        "18cc0a1b2c3d4e02",
        "18cc0a1b2c3d4e03",
    ]
    lists = [kw for kind, kw in service.calls if kind == "list"]
    assert lists[0] == {
        "userId": "me",
        "q": "newer_than:14d (from:greenhouse.io)",
        "maxResults": 50,
    }
    assert lists[1]["pageToken"] == "page-2"
    gets = [kw for kind, kw in service.calls if kind == "get"]
    assert len(gets) == 3
    assert {kind for kind, _ in service.calls} == {"list", "get"}


def test_list_ids_respects_max_results() -> None:
    service = FakeService()
    gmail, _ = reader(service, page_size=1000)
    assert gmail.list_ids("q", max_results=1) == (["18cc0a1b2c3d4e01"], True)
    assert service.calls == [("list", {"userId": "me", "q": "q", "maxResults": 1})]


def test_list_ids_reports_whether_the_cap_was_hit() -> None:
    gmail, _ = reader(FakeService())
    ids, capped = gmail.list_ids("q", max_results=50)
    assert (len(ids), capped) == (3, False)
    ids, capped = reader(FakeService())[0].list_ids("q", max_results=2)
    assert (len(ids), capped) == (2, True)  # stopped with another page waiting


def test_fixture_reader_records_queries_and_fetches() -> None:
    messages = load_messages(FIXTURES / "messages.json")
    fixture = FixtureReader(messages)
    assert fixture.list_ids("q", max_results=2) == (
        [messages[0].message_id, messages[1].message_id],
        True,
    )
    assert fixture.list_ids("q2")[1] is False
    assert fixture.get(messages[3].message_id) is messages[3]
    assert fixture.fetched == [messages[3].message_id]
    assert fixture.queries == ["q", "q2"]


def test_list_ids_empty_mailbox() -> None:
    gmail, _ = reader(FakeService(pages=[{"resultSizeEstimate": 0}]))
    assert gmail.search("q") == []


@pytest.mark.parametrize(
    "error",
    [
        http_error(429, "rateLimitExceeded"),
        http_error(500),
        http_error(503),
        http_error(403, "userRateLimitExceeded"),
        TimeoutError("read timed out"),
        ConnectionError("reset"),
    ],
)
def test_retryable_errors_are_retried_with_backoff(error: BaseException) -> None:
    service = FakeService(list=[error])
    gmail, sleeps = reader(service)
    assert gmail.list_ids("q", max_results=2) == (["18cc0a1b2c3d4e01", "18cc0a1b2c3d4e02"], True)
    assert len(sleeps) == 1
    assert 1 <= sleeps[0] <= 30


def test_retries_give_up_with_a_clear_error() -> None:
    service = FakeService(get=[http_error(503)] * 5)
    gmail, sleeps = reader(service, max_retries=3)
    with pytest.raises(ExternalServiceError) as err:
        gmail.get("18cc0a1b2c3d4e01")
    assert len(sleeps) == 2
    assert "重试 3 次" in err.value.why
    assert err.value.details["status"] == 503


def test_unauthorized_maps_to_setup_gmail() -> None:
    gmail, sleeps = reader(FakeService(list=[http_error(401)]))
    with pytest.raises(MissingCredentialError) as err:
        gmail.list_ids("q")
    assert "landed setup gmail" in err.value.fix
    assert sleeps == []


def test_refresh_error_during_request_maps_to_setup_gmail() -> None:
    gmail, _ = reader(FakeService(list=[RefreshError("invalid_grant")]))
    with pytest.raises(MissingCredentialError):
        gmail.list_ids("q")


def test_forbidden_without_rate_limit_is_not_retried() -> None:
    gmail, sleeps = reader(FakeService(list=[http_error(403, "accessNotConfigured")]))
    with pytest.raises(ExternalServiceError) as err:
        gmail.list_ids("q")
    assert "Gmail API" in err.value.why
    assert sleeps == []


def test_unexpected_errors_are_wrapped() -> None:
    gmail, sleeps = reader(FakeService(list=[http_error(400, message="Invalid query")]))
    with pytest.raises(ExternalServiceError) as err:
        gmail.list_ids("q")
    assert "400" in err.value.why
    assert sleeps == []
    gmail2, _ = reader(FakeService(list=[ValueError("boom")]))
    with pytest.raises(ExternalServiceError):
        gmail2.list_ids("q")


def test_landed_errors_pass_through() -> None:
    gmail, _ = reader(FakeService(list=[ConfigError("x", why="y", fix="z")]))
    with pytest.raises(ConfigError):
        gmail.list_ids("q")


def test_unparseable_message_is_an_external_error() -> None:
    service = FakeService()
    service.messages_by_id["broken"] = {"id": "", "payload": {}}
    gmail, _ = reader(service)
    with pytest.raises(ExternalServiceError) as err:
        gmail.get("broken")
    assert err.value.details["message_id"] == "broken"


def test_throttle_spaces_requests() -> None:
    gmail, sleeps = reader(FakeService(), min_interval_s=10)
    gmail.list_ids("q", max_results=2)
    gmail.get("18cc0a1b2c3d4e01")
    assert sleeps
    assert all(0 < s <= 10 for s in sleeps)


def test_reader_never_logs_message_content(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    service = FakeService(list=[http_error(503)])
    gmail, _ = reader(service)
    gmail.search('newer_than:14d ("Tailspin Payments")')
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "Résumé" not in logged
    assert "tailspin.example" not in logged
    assert "Thank you for applying" not in logged
    assert "Tailspin Payments" not in logged


def test_fixture_reader_records_queries() -> None:
    msgs = load_messages(FIXTURES / "messages.json")
    fixture = FixtureReader(msgs)
    assert len(fixture.search("q1", max_results=3)) == 3
    assert fixture.search("q2") == msgs
    assert fixture.queries == ["q1", "q2"]


# ── queries ─────────────────────────────────────────────────────────────────────────────────


def test_build_queries_contents() -> None:
    queries = build_queries(
        companies=["Tailspin Payments", 'Fab"rikam (AI)', "-Contoso", "X", "tailspin payments"],
        domains=["tailspin.example", "TAILSPIN.example", "not a domain"],
        lookback_days=14,
    )
    assert all(q.startswith("newer_than:14d -category:promotions (") for q in queries)
    main = queries[0]
    assert "from:greenhouse.io" in main
    assert "from:tailspin.example" in main
    assert main.count("from:tailspin.example") == 1
    assert '"Tailspin Payments"' in main
    assert main.lower().count('"tailspin payments"') == 1
    assert '"Fab rikam AI"' in main
    assert '"Contoso"' in main
    assert '"X"' not in main
    assert "from:linkedin.com" not in main
    assert any("from:linkedin.com" in q for q in queries[1:])


def test_build_queries_split_by_length() -> None:
    companies = [f"Company Number {i:03d}" for i in range(200)]
    queries = build_queries(companies=companies, domains=[], lookback_days=7, max_len=400)
    assert len(queries) > 5
    assert all(len(q) <= 400 for q in queries)
    joined = " ".join(queries)
    for name in companies:
        assert f'"{name}"' in joined
    for domain in ATS_SENDER_DOMAINS:
        assert f"from:{domain}" in joined
    assert all(q.startswith("newer_than:7d -category:promotions (") for q in queries)
    assert all(q.endswith(")") for q in queries)


def test_build_queries_overlong_term_gets_its_own_query() -> None:
    long_name = "L" * 300
    queries = build_queries(companies=[long_name], domains=[], lookback_days=0, max_len=100)
    assert queries[0].startswith("newer_than:1d -category:promotions (")
    assert any(f'"{long_name}"' in q for q in queries)


# ── token file safety ───────────────────────────────────────────────────────────────────────


def test_write_token_is_atomic_and_private(tmp_path: Path, mode_of: Callable[[Path], int]) -> None:
    path = tmp_path / "state" / "token.json"
    write_token(path, '{"a": 1}')
    assert mode_of(path) == 0o600
    write_token(path, '{"a": 2}')
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 2}
    assert mode_of(path) == 0o600
    assert sorted(p.name for p in path.parent.iterdir()) == ["token.json"]


def test_write_token_failure_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "secrets" / "token.json"
    write_token(path, "old")

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(gmail_client.os, "replace", fail)
    with pytest.raises(ConfigError) as err:
        write_token(path, "new")
    assert "landed setup gmail" in err.value.fix
    assert path.read_text(encoding="utf-8") == "old"
    assert sorted(p.name for p in path.parent.iterdir()) == ["token.json"]


def test_secure_token_file_fixes_group_readable(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, posix_mode: Callable[[Path], int]
) -> None:
    path = write_json(tmp_path / "token.json", token_info(), 0o644)
    caplog.set_level(logging.WARNING)
    assert secure_token_file(path) is True
    assert posix_mode(path) == 0o600
    assert "changed it to 600" in caplog.text
    assert secure_token_file(path) is False


def test_secure_token_file_refuses_when_chmod_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, posix_mode: Callable[[Path], int]
) -> None:
    path = write_json(tmp_path / "token.json", token_info(), 0o640)
    assert posix_mode(path) == 0o640

    def deny(self: Path, mode: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(Path, "chmod", deny)
    with pytest.raises(ConfigError) as err:
        secure_token_file(path)
    assert "chmod 600" in err.value.fix
    with pytest.raises(ConfigError):
        load_credentials(path)


def test_secure_token_file_is_skipped_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Windows has no group / other bits (st_mode reads 666): nothing to fix, no warning."""
    path = write_json(tmp_path / "token.json", token_info(), 0o666)
    chmods: list[int] = []
    monkeypatch.setattr(Path, "chmod", lambda self, mode: chmods.append(mode))
    monkeypatch.setattr(gmail_client.sys, "platform", "win32")
    caplog.set_level(logging.WARNING)
    assert secure_token_file(path) is False
    assert chmods == []
    assert caplog.text == ""


# ── load_credentials ────────────────────────────────────────────────────────────────────────


def test_no_token_tells_you_to_run_setup(tmp_path: Path) -> None:
    with pytest.raises(MissingCredentialError) as err:
        load_credentials(tmp_path / "token.json")
    assert "landed setup gmail" in err.value.fix
    assert err.value.code == "missing_credential"


def test_load_valid_token_without_refresh(tmp_path: Path) -> None:
    path = write_json(tmp_path / "token.json", token_info())
    creds = load_credentials(path, request=object())
    assert creds.valid
    assert list(creds.scopes) == [READONLY]


def test_load_token_fixes_insecure_mode(tmp_path: Path, posix_mode: Callable[[Path], int]) -> None:
    path = write_json(tmp_path / "token.json", token_info(), 0o664)
    load_credentials(path)
    assert posix_mode(path) == 0o600


@pytest.mark.parametrize(
    "scopes", [[READONLY, MODIFY], [MODIFY], f"{READONLY} https://mail.google.com/"]
)
def test_token_with_extra_scopes_is_refused(tmp_path: Path, scopes: Any) -> None:
    path = write_json(tmp_path / "token.json", token_info(scopes=scopes))
    with pytest.raises(ConfigError) as err:
        load_credentials(path)
    assert "gmail.readonly" in err.value.fix
    assert err.value.details["extra_scopes"]


@pytest.mark.parametrize("content", ["{oops", "[1, 2]"])
def test_unreadable_token(tmp_path: Path, content: str) -> None:
    path = tmp_path / "token.json"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    with pytest.raises(MissingCredentialError) as err:
        load_credentials(path)
    assert "landed setup gmail" in err.value.fix


def test_token_missing_fields(tmp_path: Path) -> None:
    info = token_info()
    del info["refresh_token"]
    path = write_json(tmp_path / "token.json", info)
    with pytest.raises(MissingCredentialError):
        load_credentials(path)


def _patch_refresh(monkeypatch: pytest.MonkeyPatch, behaviour: Callable[[Any], None]) -> list[Any]:
    from google.oauth2.credentials import Credentials

    seen: list[Any] = []

    def fake_refresh(self: Any, request: Any) -> None:
        seen.append(request)
        behaviour(self)

    monkeypatch.setattr(Credentials, "refresh", fake_refresh)
    return seen


def test_expired_token_is_refreshed_and_saved_privately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode_of: Callable[[Path], int]
) -> None:
    def ok(creds: Any) -> None:
        creds.token = "new-access-token"
        creds.expiry = datetime(2099, 1, 1)

    seen = _patch_refresh(monkeypatch, ok)
    path = write_json(tmp_path / "token.json", token_info(expiry="2000-01-01T00:00:00Z"))
    marker = object()
    creds = load_credentials(path, request=marker)
    assert seen == [marker]
    assert creds.token == "new-access-token"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["token"] == "new-access-token"
    assert saved["scopes"] == [READONLY]
    assert mode_of(path) == 0o600


def test_refresh_uses_a_default_transport(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from google.auth.transport.requests import Request

    seen = _patch_refresh(monkeypatch, lambda c: setattr(c, "expiry", datetime(2099, 1, 1)))
    path = write_json(tmp_path / "token.json", token_info(expiry="2000-01-01T00:00:00Z"))
    load_credentials(path)
    assert isinstance(seen[0], Request)


@pytest.mark.parametrize("scopes", [None, [], ""])
def test_a_token_without_scopes_is_refused(tmp_path: Path, scopes: Any) -> None:
    info = token_info()
    if scopes is None:
        del info["scopes"]
    else:
        info["scopes"] = scopes
    path = write_json(tmp_path / "token.json", info)
    with pytest.raises(MissingCredentialError) as err:
        load_credentials(path, refresh=False)
    assert "授权范围" in err.value.what
    assert "landed setup gmail" in err.value.fix


def test_expired_token_not_refreshed_when_asked(tmp_path: Path) -> None:
    path = write_json(tmp_path / "token.json", token_info(expiry="2000-01-01T00:00:00Z"))
    creds = load_credentials(path, refresh=False)
    assert not creds.valid


def test_revoked_refresh_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def revoked(_creds: Any) -> None:
        raise RefreshError("invalid_grant: Token has been expired or revoked.")

    _patch_refresh(monkeypatch, revoked)
    path = write_json(tmp_path / "token.json", token_info(expiry="2000-01-01T00:00:00Z"))
    before = path.read_text(encoding="utf-8")
    with pytest.raises(MissingCredentialError) as err:
        load_credentials(path, request=object())
    assert "7 天" in err.value.why
    assert "landed setup gmail" in err.value.fix
    assert path.read_text(encoding="utf-8") == before


def test_refresh_network_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(_creds: Any) -> None:
        raise TransportError("connection refused")

    _patch_refresh(monkeypatch, offline)
    path = write_json(tmp_path / "token.json", token_info(expiry="2000-01-01T00:00:00Z"))
    with pytest.raises(ExternalServiceError):
        load_credentials(path, request=object())


# ── client secrets and OAuth ────────────────────────────────────────────────────────────────


def test_check_client_secrets(tmp_path: Path) -> None:
    with pytest.raises(MissingCredentialError) as missing:
        check_client_secrets(tmp_path / "credentials.json")
    assert "landed setup gmail" in missing.value.fix
    assert check_client_secrets(client_secrets(tmp_path / "credentials.json")) == "installed"
    with pytest.raises(ConfigError, match="Desktop"):
        check_client_secrets(client_secrets(tmp_path / "web.json", kind="web"))
    with pytest.raises(ConfigError):
        check_client_secrets(client_secrets(tmp_path / "half.json", client_secret=""))
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(ConfigError):
        check_client_secrets(broken)
    with pytest.raises(ConfigError) as other:
        check_client_secrets(write_json(tmp_path / "other.json", ["x"]))
    assert other.value.details["client_type"] == "未知类型"


class FakeCreds:
    def __init__(self, scopes: list[str]) -> None:
        self.granted_scopes = scopes
        self.scopes = scopes

    def to_json(self) -> str:
        return json.dumps(token_info(scopes=self.scopes))


class FakeFlow:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.kwargs: dict[str, Any] = {}

    def run_local_server(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def _factory(flow: FakeFlow, calls: list[Any]) -> Callable[..., FakeFlow]:
    def make(path: str, *, scopes: list[str]) -> FakeFlow:
        calls.append((path, scopes))
        return flow

    return make


def test_authorize_saves_a_private_readonly_token(
    tmp_path: Path, mode_of: Callable[[Path], int]
) -> None:
    creds_path = client_secrets(tmp_path / "credentials.json")
    token_path = tmp_path / "token.json"
    flow, calls = FakeFlow(FakeCreds([READONLY])), []
    authorize(creds_path, token_path, flow_factory=_factory(flow, calls), open_browser=False)
    assert calls == [(str(creds_path), [READONLY])]
    assert flow.kwargs["host"] == gmail_client.OAUTH_REDIRECT_HOST
    assert flow.kwargs["port"] == 0
    assert flow.kwargs["open_browser"] is False
    assert flow.kwargs["prompt"] == "consent"
    assert flow.kwargs["timeout_seconds"] == 300
    assert flow.kwargs["authorization_prompt_message"].startswith("请复制下面的链接")
    assert "{url}" in flow.kwargs["authorization_prompt_message"]
    assert mode_of(token_path) == 0o600
    browser = FakeFlow(FakeCreds([READONLY]))
    authorize(creds_path, token_path, flow_factory=_factory(browser, []))
    assert browser.kwargs["open_browser"] is True
    assert browser.kwargs["authorization_prompt_message"].startswith("如果浏览器没有自动打开")
    assert json.loads(token_path.read_text(encoding="utf-8"))["scopes"] == [READONLY]


def test_authorize_refuses_extra_granted_scopes(tmp_path: Path) -> None:
    creds_path = client_secrets(tmp_path / "credentials.json")
    token_path = tmp_path / "token.json"
    flow = FakeFlow(FakeCreds([READONLY, MODIFY]))
    with pytest.raises(ConfigError):
        authorize(creds_path, token_path, flow_factory=_factory(flow, []))
    assert not token_path.exists()


def test_authorize_timeout_and_failure(tmp_path: Path) -> None:
    from google_auth_oauthlib.flow import WSGITimeoutError

    creds_path = client_secrets(tmp_path / "credentials.json")
    with pytest.raises(ExternalServiceError, match="超时"):
        authorize(
            creds_path,
            tmp_path / "t.json",
            flow_factory=_factory(FakeFlow(WSGITimeoutError("timed out")), []),
        )
    with pytest.raises(ExternalServiceError, match="没有完成"):
        authorize(
            creds_path,
            tmp_path / "t.json",
            flow_factory=_factory(FakeFlow(OSError("Address already in use")), []),
        )
    with pytest.raises(ConfigError):
        authorize(
            creds_path,
            tmp_path / "t.json",
            flow_factory=_factory(FakeFlow(ConfigError("x", why="y", fix="z")), []),
        )
    assert not (tmp_path / "t.json").exists()


def test_authorize_default_flow_reads_client_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow

    captured: dict[str, Any] = {}

    def fake_run(self: Any, **kwargs: Any) -> FakeCreds:
        captured["scope"] = self.oauth2session.scope
        captured["client_type"] = self.client_type
        captured["kwargs"] = kwargs
        return FakeCreds([READONLY])

    monkeypatch.setattr(InstalledAppFlow, "run_local_server", fake_run)
    authorize(client_secrets(tmp_path / "credentials.json"), tmp_path / "token.json")
    assert captured["scope"] == [READONLY]
    assert captured["client_type"] == "installed"
    assert captured["kwargs"]["open_browser"] is True


def test_authorize_without_client_file(tmp_path: Path) -> None:
    with pytest.raises(MissingCredentialError):
        authorize(tmp_path / "credentials.json", tmp_path / "token.json")


# ── credential_status / get_reader ──────────────────────────────────────────────────────────


def test_status_with_nothing_configured(landed_home: Path) -> None:
    status = credential_status(get_settings())
    assert status.credentials_exists is False
    assert status.token_exists is False
    assert status.authorized is False
    assert status.credentials_path == str(landed_home / "credentials.json")


def test_status_with_valid_files(landed_home: Path) -> None:
    client_secrets(landed_home / "credentials.json")
    write_json(landed_home / "token.json", token_info(), 0o644)
    status = credential_status(get_settings(), now=datetime(2026, 12, 19, tzinfo=UTC))
    assert status.credentials_ok
    assert status.token_mode_fixed is (os.name != "nt")
    assert status.token_mode == ("666" if os.name == "nt" else "600")
    assert status.readonly and status.authorized
    assert status.expired is False
    assert status.has_refresh_token is True
    assert status.expiry == datetime(2099, 1, 1, tzinfo=UTC)


def test_status_on_windows_never_claims_a_permission_fix(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`gmail status` must not show 「已从不安全的权限修复」 for every Windows token."""
    client_secrets(landed_home / "credentials.json")
    write_json(landed_home / "token.json", token_info(), 0o666)
    monkeypatch.setattr(gmail_client.sys, "platform", "win32")
    status = credential_status(get_settings(), now=datetime(2026, 12, 19, tzinfo=UTC))
    assert status.token_mode_fixed is False
    assert status.token_problem is None
    assert status.readonly and status.authorized


def test_status_reports_problems(landed_home: Path) -> None:
    client_secrets(landed_home / "credentials.json", kind="web")
    write_json(landed_home / "token.json", token_info(scopes=[MODIFY], expiry="bad"))
    status = credential_status(get_settings())
    assert status.credentials_ok is False
    assert status.credentials_problem
    assert status.readonly is False
    assert status.token_problem
    assert status.authorized is False
    assert status.expired is True


def test_status_with_unreadable_token(landed_home: Path) -> None:
    (landed_home / "token.json").write_text("nope", encoding="utf-8")
    os.chmod(landed_home / "token.json", 0o600)  # noqa: PTH101 - explicit mode
    status = credential_status(get_settings())
    assert status.token_problem
    assert status.authorized is False


def test_get_reader_requires_a_token(landed_home: Path) -> None:
    with pytest.raises(MissingCredentialError) as err:
        get_reader(get_settings())
    assert "landed setup gmail" in err.value.fix


def test_get_reader_builds_offline_service(
    landed_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GMAIL_TOKEN_PATH", str(landed_home / "state" / "tok.json"))
    reset_settings_cache()
    token = landed_home / "state" / "tok.json"
    token.parent.mkdir()
    write_json(token, token_info())
    gmail = get_reader(get_settings())  # static discovery document: no network
    assert isinstance(gmail, GmailReader)
    request = gmail._messages().list(userId="me", q="newer_than:1d", maxResults=1)
    assert request.method == "GET"
    assert "/gmail/v1/users/me/messages" in request.uri
    assert logging.getLogger("googleapiclient").level == logging.WARNING


def test_message_text_folds_curly_quotes() -> None:
    """Review repro: `&rsquo;` unescapes to ’ and no rule matched "won’t be extending an offer"."""
    raw = {
        "id": "m-q",
        "snippet": "We won&rsquo;t be extending an offer. &ldquo;Thanks&rdquo; ʼ′",
        "payload": {"headers": [{"name": "Subject", "value": "Fabrikam‘s update"}]},
    }
    msg = parse_message(raw)
    assert msg.snippet.startswith("We won’t")  # the stored text keeps what Gmail sent
    assert msg.text == "Fabrikam's update\nWe won't be extending an offer. \"Thanks\" ''"
    assert len(msg.text) == len(f"{msg.subject}\n{msg.snippet}")  # offsets stay valid
