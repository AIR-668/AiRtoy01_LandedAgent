"""form_filler: field matching (pure) and the guarded fill on real headless Chromium (offline).

The browser tests load the fictional forms in ``tests/fixtures/apply`` through a catch-all
route (see ``tests/apply_support.py``); nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import json
import unicodedata
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, ClassVar

import pytest

from landed_agent import form_filler as ff
from landed_agent.applicant_profile import ApplicantProfile, load_applicant_profile
from landed_agent.form_filler import (
    FieldIssue,
    FillReport,
    FormControl,
    OpenQuestion,
    Option,
    SubmitRouteGuard,
    looks_confirmed,
    match_key,
)
from landed_agent.submit_guard import ReviewReason, SubmitBlockedError, SubmitGuard
from tests.apply_support import PROFILE_EXAMPLE, SITE, FakeSite, require_chromium, site_context

PAGES = {
    "/jobs/1": "application_form.html",
    "/paths": "submit_paths.html",
    "/spa": "spa_application.html",
    "/host": "iframe_host.html",
    "/embed": "iframe_form.html",
    "/captcha": "captcha.html",
    "/login": "login.html",
    "/signup": "signup.html",
    "/steps": "multistep.html",
}


@pytest.fixture
def profile() -> ApplicantProfile:
    return load_applicant_profile(PROFILE_EXAMPLE)


@pytest.fixture
def resume(tmp_path: Path) -> Path:
    from tests.apply_support import write_pdf

    return write_pdf(tmp_path / "Avery_Lin_Resume.pdf")


def control(**fields: Any) -> FormControl:
    data: dict[str, Any] = {"frame": 0, "ref": "1", "kind": "text"}
    data.update(fields)
    return FormControl.model_validate(data)


# ── pure: matching ──────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("fields", "key"),
    [
        ({"label": "First Name *"}, "first_name"),
        ({"label": "Last name"}, "last_name"),
        ({"label": "Contact", "autocomplete": "email"}, "email"),
        ({"name": "job_application[phone]"}, "phone"),
        ({"label": "LinkedIn Profile"}, "linkedin"),
        ({"label": "Zip / Postal code"}, "postal_code"),
        (
            {"question": "Will you now or in the future require sponsorship for a visa?"},
            "requires_sponsorship",
        ),
        ({"question": "Are you legally authorized to work in the United States?"}, "authorized_us"),
        ({"label": "Veteran Status", "kind": "select"}, "veteran"),
    ],
)
def test_match_key_known_fields(fields: dict[str, Any], key: str) -> None:
    assert match_key(control(**fields)) == (key, False)


def test_match_key_never_guesses_unknown_questions() -> None:
    assert match_key(control(label="What is your favorite robot?")) == (None, False)


def test_match_key_mixed_authorization_and_sponsorship_is_ambiguous() -> None:
    question = "Are you authorized to work in the US without requiring visa sponsorship?"
    assert match_key(control(question=question)) == (None, True)


def test_screening_answers_win_over_patterns() -> None:
    screening = {"how_did_you_hear": "Company careers page"}
    found = match_key(control(label="How did you hear about us?"), screening)
    assert found == ("screening:how_did_you_hear", False)


def _options(*labels: str) -> list[Option]:
    return [Option(ref=str(i), value=str(i), label=label) for i, label in enumerate(labels)]


@pytest.mark.parametrize(
    ("value", "labels", "key", "expected"),
    [
        (True, ("Please select", "Yes", "No"), "authorized_us", "Yes"),
        (False, ("Select...", "Yes", "No"), "requires_sponsorship", "No"),
        (
            "United States",
            ("Canada", "United States of America"),
            "country",
            "United States of America",
        ),
        ("WA", ("Oregon", "Washington"), "state", "Washington"),
        (
            "Decline to self-identify",
            ("Male", "Female", "I don't wish to answer"),
            "gender",
            "I don't wish to answer",
        ),
        ("M.S.", ("Bachelor's Degree", "Master's Degree", "PhD"), "degree", "Master's Degree"),
        (
            "6",
            ("0-2 years", "3-5 years", "6-9 years", "10+ years"),
            "years_experience",
            "6-9 years",
        ),
        ("Seattle", ("Seattle", "Portland"), "city", "Seattle"),
    ],
)
def test_option_matching(
    value: str | bool, labels: tuple[str, ...], key: str, expected: str
) -> None:
    chosen = ff._match_option(value, _options(*labels), key=key)
    assert chosen is not None
    assert chosen.label == expected


@pytest.mark.parametrize(
    ("value", "labels", "key"),
    [
        ("Mars", ("Canada", "Mexico"), "country"),
        (True, ("Select...", "Option A", "Option B"), "authorized_us"),
        ("6", ("Junior", "Senior"), "years_experience"),
        ("", ("Yes", "No"), "city"),
    ],
)
def test_option_matching_refuses_to_guess(
    value: str | bool, labels: tuple[str, ...], key: str
) -> None:
    assert ff._match_option(value, _options(*labels), key=key) is None


def test_placeholder_and_disabled_options_are_never_chosen() -> None:
    options = [
        Option(value="", label="Please select"),
        Option(value="y", label="Yes", disabled=True),
        Option(value="n", label="No"),
    ]
    assert ff._match_option(True, options, key="authorized_us") is None
    chosen = ff._match_option(False, options, key="authorized_us")
    assert chosen is not None
    assert chosen.value == "n"


# ── pure: guards and reports ────────────────────────────────────────────────────────────────


def test_route_guard_decisions() -> None:
    guard = SubmitRouteGuard()
    assert guard.should_block("POST", navigation=True, resource_type="document")
    assert guard.should_block("PUT", navigation=False, resource_type="document")
    assert not guard.should_block("GET", navigation=True, resource_type="document")
    assert not guard.should_block("POST", navigation=False, resource_type="fetch")
    guard.strict = True
    assert guard.should_block("POST", navigation=False, resource_type="fetch")
    assert not guard.should_block("HEAD", navigation=False, resource_type="fetch")
    guard.allow = True
    assert not guard.should_block("POST", navigation=True, resource_type="document")


def test_guard_script_waits_for_the_allow_flag() -> None:
    assert "__landedAllowSubmit === true" in ff.SUBMIT_GUARD_JS
    for hook in ("requestSubmit", "proto.submit", "'submit'", "'click'"):
        assert hook in ff.SUBMIT_GUARD_JS


@pytest.mark.parametrize(
    ("url", "text", "before_url", "before_text", "expected"),
    [
        (f"{SITE}/submit", "Thank you for applying!", f"{SITE}/jobs/1", "Apply now", True),
        (f"{SITE}/jobs/1/thank-you", "", f"{SITE}/jobs/1", "", True),
        (f"{SITE}/jobs/1", "感谢您的申请", f"{SITE}/jobs/1", "", True),
        (
            f"{SITE}/jobs/1",
            "Thanks for your interest in joining us",
            f"{SITE}/jobs/1",
            "Thanks for your interest in joining us",
            False,
        ),
        (f"{SITE}/jobs/1", "Please fix the errors below", f"{SITE}/jobs/1", "", False),
        (f"{SITE}/complete-your-profile", "Step 2", f"{SITE}/jobs/1", "", False),
    ],
)
def test_looks_confirmed(
    url: str, text: str, before_url: str, before_text: str, expected: bool
) -> None:
    assert looks_confirmed(url, text, url_before=before_url, text_before=before_text) is expected


def test_review_reasons_from_report() -> None:
    issue = FieldIssue(ref="1", label="Robot", kind="text", required=True, reason="unknown")
    question = OpenQuestion(key="why", ref="2", label="Why?", required=True, kind="why_company")
    report = FillReport(
        captcha_detected=True,
        login_detected=True,
        account_creation_detected=True,
        unfilled_required=[issue],
        open_questions=[question],
        file_uploaded=False,
        resume_input=True,
    )
    assert report.review_reasons() == [
        ReviewReason.CAPTCHA,
        ReviewReason.ACCOUNT_CREATION,
        ReviewReason.OPEN_QUESTION,
        ReviewReason.UNKNOWN_REQUIRED_FIELD,
        ReviewReason.UPLOAD_FAILED,
    ]
    assert FillReport(file_uploaded=True, resume_input=True).review_reasons() == []


def test_no_resume_input_is_not_an_upload_failure() -> None:
    """A page without any résumé input (code review m9) does not raise UPLOAD_FAILED."""
    assert FillReport(file_uploaded=False, resume_input=False).review_reasons() == []


def test_optional_ambiguous_question_needs_review() -> None:
    skipped = FieldIssue(
        ref="1",
        label="I do not require sponsorship",
        kind="checkbox",
        required=False,
        reason="ambiguous_question",
    )
    report = FillReport(skipped=[skipped])
    assert report.ambiguous == [skipped]
    assert report.review_reasons() == [ReviewReason.OPEN_QUESTION]


# ── browser: the real thing on fictional pages ──────────────────────────────────────────────


def in_browser(site: FakeSite, body: Callable[[Any, ff.InstalledGuard], Awaitable[Any]]) -> Any:
    """Run ``body(context, guard)`` in a fresh guarded headless context."""
    require_chromium()

    async def main() -> Any:
        async with site_context(site) as context:
            guard = await ff.install_submit_guard(context)
            return await body(context, guard)

    return asyncio.run(main())


async def open_page(context: Any, path: str) -> Any:
    page = await context.new_page()
    await page.goto(SITE + path, wait_until="domcontentloaded")
    return page


def review_guard() -> SubmitGuard:
    guard = SubmitGuard("assist", headless=False)
    guard.start_filling()
    guard.require_review(ReviewReason.FINAL_SUBMIT)
    return guard


@pytest.mark.browser
def test_fill_main_form(profile: ApplicantProfile, resume: Path) -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, _guard: ff.InstalledGuard) -> dict[str, Any]:
        page = await open_page(context, "/jobs/1")
        report = await ff.fill_form(page, profile, resume)
        dom = await page.evaluate(
            """() => ({
                first: document.querySelector('#first_name').value,
                email: document.querySelector('#email').value,
                country: document.querySelector('#country').value,
                auth: document.querySelector('#auth').value,
                sponsor: (document.querySelector('[name=question_sponsor]:checked') || {}).value,
                hear: document.querySelector('#hear').value,
                veteran: document.querySelector('#veteran').value,
                resume: document.querySelector('#resume').files[0].name,
                cover: document.querySelector('#cover').files.length,
                consent: document.querySelector('input[name=consent]').checked,
                why: document.querySelector('#why').value,
                html: document.documentElement.outerHTML,
            })"""
        )
        return {"report": report, "dom": dom}

    out = in_browser(site, body)
    report: FillReport = out["report"]
    dom = out["dom"]
    assert dom["first"] == "Avery"
    assert dom["email"] == profile.email
    assert dom["country"] == "US"
    assert dom["auth"] == "1"
    assert dom["sponsor"] == "yes"
    assert dom["hear"] == "Company careers page"
    assert dom["veteran"] == "I am not a protected veteran"
    assert dom["resume"] == resume.name
    assert dom["cover"] == 0  # a cover letter file is never uploaded
    assert dom["consent"] is False  # consent is the human's
    assert dom["why"] == ""  # open questions are never typed without an approved answer
    assert profile.email not in dom["html"].replace(f'value="{profile.email}"', "")

    assert report.file_uploaded
    assert report.resume_field == "Resume/CV"
    labels = {f.label: f for f in report.fields}
    assert labels["Email"].value == "av***@example.com"
    assert labels["Phone"].value == "***-0142"
    assert labels["How did you hear about us?"].source == "screening"
    dumped = report.model_dump_json()
    assert profile.email not in dumped
    assert "010-0142" not in dumped

    unfilled = {i.label: i.reason for i in report.unfilled_required}
    assert unfilled == {
        "What is your favorite robot?": "unknown",
        "I agree to the privacy policy": "consent",
    }
    assert [(q.key, q.kind, q.required, q.max_length) for q in report.open_questions] == [
        ("question_why_us", "why_company", True, 1500)
    ]
    assert {i.label for i in report.skipped} >= {"Website", "Cover Letter (optional)"}
    assert report.review_reasons() == [
        ReviewReason.OPEN_QUESTION,
        ReviewReason.UNKNOWN_REQUIRED_FIELD,
    ]
    assert not report.captcha_detected
    assert not report.login_detected
    assert site.posts == []


@pytest.mark.browser
def test_answers_fill_open_questions_and_human_edits_are_kept(
    profile: ApplicantProfile, resume: Path
) -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, _guard: ff.InstalledGuard) -> tuple[FillReport, FillReport, str]:
        page = await open_page(context, "/jobs/1")
        await page.fill("#last_name", "Lin-Typed-By-Human")
        first = await ff.fill_form(page, profile, resume, answers={"question_why_us": "Draft A"})
        await page.fill("#first_name", "Ave")  # the human corrects a value we filled
        replaced = await ff.fill_form(page, profile, resume, answers={"question_why_us": "B"})
        replaced_why = await page.input_value("#why")  # a newer approved answer replaces ours
        await page.fill("#why", "My own words")
        second = await ff.fill_form(page, profile, resume, answers={"question_why_us": "C"})
        why = await page.input_value("#why")
        assert replaced_why == "B"
        assert {f.label: f.source for f in replaced.fields}["First Name"] == "page"
        return first, second, why + "|" + await page.input_value("#first_name")

    first, second, values = in_browser(site, body)
    by_label = {f.label: f for f in first.fields}
    assert by_label["Last Name"].source == "page"
    assert by_label["Last Name"].value == "Lin-Typed-By-Human"
    assert by_label["Why do you want to work at Contoso Robotics?"].source == "answer"
    assert all(q.answered for q in first.open_questions)
    assert ReviewReason.OPEN_QUESTION not in first.review_reasons()
    assert values == "My own words|Ave"  # the human's edits are never overwritten
    assert {f.label: f.source for f in second.fields}["First Name"] == "page"


@pytest.mark.browser
def test_every_submit_path_is_blocked_before_the_decision() -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, guard: ff.InstalledGuard) -> dict[str, Any]:
        page = await open_page(context, "/paths")
        for selector in (
            "#btn_submit",
            "#input_submit",
            "#btn_js_submit",
            "#btn_request_submit",
            "#xhr_submit",
            "#aria_submit",
            "#link_submit",
        ):
            await page.click(selector)
        await page.press("#name", "Enter")
        await page.evaluate("document.getElementById('btn_submit').click()")
        await page.evaluate("document.getElementById('f').submit()")
        await page.evaluate("document.getElementById('f').requestSubmit()")
        await page.evaluate(
            "document.getElementById('f').dispatchEvent(new Event('submit', {cancelable: true}))"
        )
        await page.wait_for_timeout(300)
        blocked = await guard.blocked_total()
        await page.click("#add_more")  # an ordinary button keeps working
        return {
            "blocked": blocked,
            "after_add": await guard.blocked_total(),
            "sent": await page.evaluate("document.body.dataset.sent || ''"),
            "url": page.url,
        }

    out = in_browser(site, body)
    assert site.posts == []
    assert out["sent"] == ""
    assert out["url"] == f"{SITE}/paths"
    assert out["blocked"] >= 12
    assert out["after_add"] == out["blocked"]


@pytest.mark.browser
def test_route_guard_blocks_a_post_even_when_page_script_lifts_the_flag() -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, guard: ff.InstalledGuard) -> int:
        page = await open_page(context, "/paths")
        await page.evaluate("window.__landedAllowSubmit = true")  # a hostile page script
        await page.click("#btn_submit")
        await page.wait_for_timeout(300)
        return len(guard.route_guard.blocked)

    assert in_browser(site, body) == 1
    assert site.posts == []


@pytest.mark.browser
def test_submit_only_after_can_submit(profile: ApplicantProfile, resume: Path) -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, installed: ff.InstalledGuard) -> dict[str, Any]:
        page = await open_page(context, "/jobs/1")
        await ff.fill_form(page, profile, resume, answers={"question_why_us": "Because."})
        await page.fill("#color", "R2-D2")  # the human answers the unknown question
        await page.check("input[name=consent]")
        guard = review_guard()
        with pytest.raises(SubmitBlockedError):
            await ff.click_submit(page, guard, route_guard=installed.route_guard)
        await page.click("#submit_app")  # a stray manual click while the guard is on
        await page.wait_for_timeout(200)
        posts_before = list(site.posts)
        guard.decide("submit")
        click = await ff.click_submit(page, guard, route_guard=installed.route_guard)
        await page.wait_for_load_state()
        confirmed = await ff.detect_confirmation(page)
        await ff.disarm_submit(page, installed.route_guard)
        return {
            "before": posts_before,
            "click": click,
            "confirmed": confirmed,
            "state": guard.state,
        }

    out = in_browser(site, body)
    assert out["before"] == []
    assert site.posts == [("POST", "/submit")]
    assert out["click"].label == "Submit Application"
    assert out["confirmed"]
    assert out["state"].value == "SUBMITTING"


@pytest.mark.browser
def test_release_hands_the_page_back_and_reinstall_guards_again() -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, guard: ff.InstalledGuard) -> list[tuple[str, str]]:
        page = await open_page(context, "/paths")
        await page.click("#xhr_submit")
        await guard.release()
        await page.click("#xhr_submit")  # the human's own click after start
        await page.wait_for_timeout(300)
        seen = list(site.posts)
        again = await ff.install_submit_guard(context)
        await page.click("#xhr_submit")
        await page.wait_for_timeout(300)
        assert await again.blocked_total() >= 1
        return seen

    seen = in_browser(site, body)
    assert seen == [("POST", "/api/submit")]
    assert site.posts == seen


@pytest.mark.browser
def test_iframe_form_is_filled_and_guarded(profile: ApplicantProfile, resume: Path) -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, guard: ff.InstalledGuard) -> tuple[FillReport, Any, int]:
        page = await open_page(context, "/host")
        await page.wait_for_timeout(300)
        report = await ff.fill_form(page, profile, resume)
        button = await ff.find_submit_button(page)
        await page.frames[1].click("button")
        await page.wait_for_timeout(200)
        return report, button, await guard.blocked_total()

    report, button, blocked = in_browser(site, body)
    assert {f.label for f in report.fields} >= {"First Name", "Last Name", "Email"}
    assert report.file_uploaded
    assert button is not None
    assert button.frame == 1
    assert blocked >= 1
    assert site.posts == []


@pytest.mark.browser
def test_detects_captcha_login_and_account_creation() -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, _guard: ff.InstalledGuard) -> dict[str, Any]:
        page = await open_page(context, "/captcha")
        found: dict[str, Any] = {"captcha": await ff.detect_captcha(page)}
        for path in ("/login", "/signup", "/jobs/1"):
            await page.goto(SITE + path)
            found[path] = (await ff.detect_login(page), await ff.detect_captcha(page))
        return found

    found = in_browser(site, body)
    assert found["captcha"] is not None
    assert found["captcha"].kind == "recaptcha"
    assert not found["captcha"].solved
    assert found["/login"] == ("login", None)
    assert found["/signup"] == ("account_creation", None)
    assert found["/jobs/1"] == (None, None)


@pytest.mark.browser
def test_spa_form_without_form_tag(profile: ApplicantProfile, resume: Path) -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, installed: ff.InstalledGuard) -> dict[str, Any]:
        page = await open_page(context, "/spa")
        report = await ff.fill_form(page, profile, resume)
        await page.click("#send")
        await page.wait_for_timeout(300)
        posts_blocked = list(site.posts)
        guard = review_guard()
        guard.decide("submit")
        await ff.click_submit(page, guard, route_guard=installed.route_guard)
        await page.wait_for_selector("text=Thank you for applying!")
        return {
            "report": report,
            "blocked": posts_blocked,
            "done": await ff.detect_confirmation(page),
        }

    out = in_browser(site, body)
    report: FillReport = out["report"]
    assert {f.label for f in report.fields} >= {"First name", "Last name", "Email address"}
    assert report.file_uploaded  # hidden file input
    assert report.unfilled_required == []
    assert out["blocked"] == []
    assert site.posts == [("POST", "/api/submit")]
    assert out["done"]


@pytest.mark.browser
def test_multistep_page_has_no_final_submit_button(profile: ApplicantProfile) -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, _guard: ff.InstalledGuard) -> Any:
        page = await open_page(context, "/steps")
        await ff.fill_form(page, profile, None)
        return await ff.find_submit_button(page)

    assert in_browser(site, body) is None


@pytest.mark.browser
def test_no_resume_means_upload_failed(profile: ApplicantProfile) -> None:
    site = FakeSite(pages=PAGES)

    async def body(context: Any, _guard: ff.InstalledGuard) -> FillReport:
        page = await open_page(context, "/jobs/1")
        return await ff.fill_form(page, profile, None)

    report = in_browser(site, body)
    assert not report.file_uploaded
    assert ReviewReason.UPLOAD_FAILED in report.review_reasons()
    assert json.loads(report.model_dump_json())["file_uploaded"] is False


# ── review round 1: regression tests ────────────────────────────────────────────────────────

PAGES_R1 = {
    **PAGES,
    "/tricky": "tricky_questions.html",
    "/signin": "login_signup_link.html",
    "/short": "no_file_input.html",
    "/get": "get_form.html",
}


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {"kind": "checkbox", "label": "I do not require visa sponsorship now or in the future"},
            (None, True),
        ),
        ({"kind": "checkbox", "label": "I am not willing to relocate"}, (None, True)),
        (
            {"kind": "select", "label": "Are you legally authorized to work in Canada?"},
            (None, True),
        ),
        (
            {"kind": "radio", "question": "Are you legally authorized to work in the UK?"},
            (None, True),
        ),
        ({"kind": "select", "label": "Do you need sponsorship to work in the EU?"}, (None, True)),
        (
            {
                "kind": "select",
                "label": "Are you legally authorized to work in the United States? (Yes/No)",
            },
            ("authorized_us", False),
        ),
        (
            {"kind": "radio", "question": "Will you require sponsorship?"},
            ("requires_sponsorship", False),
        ),
    ],
)
def test_yes_no_wording_that_could_flip_the_answer_is_ambiguous(
    fields: dict[str, Any], expected: tuple[str | None, bool]
) -> None:
    """Code review M3: negations and other countries are left for the human."""
    assert match_key(control(**fields)) == expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"kind": "textarea", "label": "Please state your salary expectations"}, None),
        ({"kind": "textarea", "label": "Why do you want to leave your current employer?"}, None),
        ({"kind": "textarea", "label": "Tell us about a project on GitHub you are proud of"}, None),
        ({"kind": "textarea", "label": "Why are you interested in this location?"}, None),
        ({"kind": "textarea", "label": "Describe what you do in your current role"}, None),
        ({"kind": "text", "label": "Please state your salary expectations"}, None),
        ({"kind": "textarea", "label": "Salary expectations"}, "salary_expectation"),
        ({"kind": "text", "label": "State"}, "state"),
        ({"kind": "text", "label": "State / Province"}, "state"),
        ({"kind": "text", "name": "state"}, "state"),
        ({"kind": "text", "label": "United States of America"}, None),
        ({"kind": "text", "label": "How did you hear about us (LinkedIn, Indeed, ...)?"}, None),
        ({"kind": "select", "label": "Where did you hear about this job? (e.g. GitHub)"}, None),
        ({"kind": "text", "label": "Referral source"}, None),
        ({"kind": "text", "label": "LinkedIn profile"}, "linkedin"),
    ],
)  # fmt: skip
def test_prose_questions_are_never_answered_from_the_profile(
    fields: dict[str, Any], expected: str | None
) -> None:
    """Code review M3: no bare ``state`` match; long textarea labels are open questions."""
    assert match_key(control(**fields))[0] == expected


@pytest.mark.parametrize(
    ("url", "text", "before_url", "before_text", "expected"),
    [
        (
            SITE + "/applied-scientist-ii/submit",
            "",
            SITE + "/jobs/applied-scientist-ii/apply",
            "",
            False,
        ),
        (
            SITE + "/jobs/Customer-Success-Manager#apply",
            "",
            SITE + "/jobs/Customer-Success-Manager",
            "",
            False,
        ),
        (SITE + "/apply", "Application completeness: 80%", SITE + "/apply", "", False),
        (SITE + "/apply/thank-you", "", SITE + "/apply", "", True),
        (SITE + "/apply#/confirmation", "", SITE + "/apply", "", True),
        (SITE + "/apply", "Application complete.", SITE + "/apply", "", True),
    ],
)  # fmt: skip
def test_confirmation_needs_a_new_signal(
    url: str, text: str, before_url: str, before_text: str, expected: bool
) -> None:
    """Code review M2: words in the old URL, hash changes and "completeness" are no proof."""
    assert looks_confirmed(url, text, url_before=before_url, text_before=before_text) is expected


@pytest.mark.parametrize(
    ("accept", "expected"),
    [
        ("", True),
        (".pdf,.doc", True),
        ("application/pdf", True),
        ("image/*", False),
        (".docx", False),
    ],
)
def test_accepts_pdf(accept: str, expected: bool) -> None:
    assert ff.accepts_pdf(accept) is expected


def test_values_are_masked_by_input_type_and_pattern() -> None:
    """Security m2: "Contact number" (tel) and "Login ID" (email) never show in full."""
    phone = "+1 (555) 010-0142"
    email = "avery.lin@example.com"
    assert "010-0142" not in ff.mask_value(None, phone, input_type="tel")
    assert email not in ff.mask_value(None, email, input_type="email")
    assert email not in ff.mask_value(None, f"reach me at {email}")
    assert "010-0142" not in ff.mask_value(None, f"call {phone}")


@pytest.mark.browser
def test_tricky_form_keeps_choices_and_leaves_ambiguous_questions(
    profile: ApplicantProfile, resume: Path
) -> None:
    """Code review M3 + minors m1 / m3 / m4 on one fictional page."""
    site = FakeSite(pages=PAGES_R1)

    async def body(context: Any, _guard: ff.InstalledGuard) -> dict[str, Any]:
        page = await open_page(context, "/tricky")
        report = await ff.fill_form(page, profile, resume)
        button = await ff.find_submit_button(page)
        dom = await page.evaluate(
            """() => ({
                nospons: nospons.checked, noreloc: noreloc.checked,
                ca: document.getElementById('ca').value,
                sp: document.querySelector('input[name=sp]:checked').value,
                gender: document.getElementById('gender').value,
                sal: sal.value, leave: leave.value, gh: gh.value, loc: loc.value,
                st: st.value, photo: photo.files.length,
                cv: cv.files.length ? cv.files[0].name : '',
                newsletter: nl.value,
            })"""
        )
        return {"report": report, "dom": dom, "button": button}

    out = in_browser(site, body)
    dom, report = out["dom"], out["report"]
    assert dom["nospons"] is False and dom["noreloc"] is False
    assert dom["ca"] == ""
    assert dom["sp"] == "no"  # the page's / human's choice is kept (profile says yes)
    assert dom["gender"] == "Female"
    assert dom["sal"] == dom["leave"] == dom["gh"] == dom["loc"] == ""
    assert dom["st"] == "WA"
    assert dom["photo"] == 0 and dom["cv"] == resume.name
    assert dom["newsletter"] == ""  # the footer form is not ours
    assert {i.label for i in report.ambiguous} == {
        "I do not require visa sponsorship now or in the future",
        "I am not willing to relocate",
    }
    assert any(i.reason == "ambiguous_question" for i in report.unfilled_required)
    assert {q.label for q in report.open_questions} >= {
        "Please state your salary expectations",
        "Why are you interested in this location?",
    }
    kept = {f.label: f.source for f in report.fields}
    assert kept["Will you require sponsorship?"] == "page"
    assert kept["Gender"] == "page"
    assert report.resume_input and report.file_uploaded
    assert out["button"] is not None and out["button"].label == "Save and Submit"


@pytest.mark.browser
def test_login_page_with_a_sign_up_link_is_a_login() -> None:
    """Code review m9: a "Sign up" link does not make a login page an account creation."""
    site = FakeSite(pages=PAGES_R1)

    async def body(context: Any, _guard: ff.InstalledGuard) -> tuple[Any, Any]:
        login = await ff.detect_login(await open_page(context, "/signin"))
        signup = await ff.detect_login(await open_page(context, "/signup"))
        return login, signup

    assert in_browser(site, body) == ("login", "account_creation")


@pytest.mark.browser
def test_page_without_a_file_input_is_not_an_upload_failure(
    profile: ApplicantProfile, resume: Path
) -> None:
    site = FakeSite(pages=PAGES_R1)

    async def body(context: Any, _guard: ff.InstalledGuard) -> FillReport:
        return await ff.fill_form(await open_page(context, "/short"), profile, resume)

    report = in_browser(site, body)
    assert not report.resume_input
    assert ReviewReason.UPLOAD_FAILED not in report.review_reasons()


@pytest.mark.browser
def test_route_guard_blocks_a_get_form_submit_and_navigation_to_its_action() -> None:
    """Security m1: lifting the in-page flag does not let a GET form submit through."""
    site = FakeSite(pages=PAGES_R1)

    async def body(context: Any, guard: ff.InstalledGuard) -> list[str]:
        page = await open_page(context, "/get")
        await guard.protect_page(page)
        await page.evaluate(
            "window.__landedAllowSubmit = true; document.getElementById('g').submit()"
        )
        await page.wait_for_timeout(500)
        await page.evaluate("location.assign('/submit-get?x=1')")
        await page.wait_for_timeout(500)
        assert page.url == SITE + "/get"  # still on the form (204, not an error page)
        assert await page.input_value("input[name=first_name]") == "Avery"
        await page.reload()  # the page itself may still reload
        return [b.path for b in guard.route_guard.blocked]

    blocked = in_browser(site, body)
    assert blocked.count("/submit-get") == 2
    assert "/submit-get" not in site.aborted  # never reached the site
    assert site.posts == []


def test_route_guard_get_rule_is_pure() -> None:
    guard = SubmitRouteGuard()
    guard.add_form_targets(
        [SITE + "/search", "ftp://example.com/file"], page_url=SITE + "/search?q=1"
    )
    assert guard.should_block(
        "GET", navigation=True, resource_type="document", url=SITE + "/search?q=2"
    )
    assert not guard.should_block(
        "GET", navigation=True, resource_type="document", url=SITE + "/search?q=1"
    )
    assert not guard.should_block(
        "GET", navigation=False, resource_type="xhr", url=SITE + "/search?q=2"
    )
    assert not guard.should_block(
        "GET", navigation=True, resource_type="document", url=SITE + "/other"
    )


@pytest.mark.browser
def test_field_refs_are_unique_across_frames() -> None:
    """Code review m2: refs carry a per-frame prefix; frames may reorder between scan and fill."""
    site = FakeSite(pages=PAGES_R1)

    async def body(context: Any, _guard: ff.InstalledGuard) -> tuple[list[FormControl], list[Any]]:
        page = await open_page(context, "/host")
        await page.wait_for_timeout(300)
        controls = await ff.scan_form(page)
        return controls, await ff._eval_all(page, "window.__landedRefPrefix || ''")

    controls, prefixes = in_browser(site, body)
    refs = [c.ref for c in controls] + [o.ref for c in controls for o in c.options]
    assert controls and len(set(refs)) == len([r for r in refs if r])
    assert len(prefixes) >= 2 and all(prefixes) and len(set(prefixes)) == len(prefixes)
    assert all(c.ref.split("-")[0] in prefixes for c in controls)


class _FakeLocator:
    def __init__(self, fail_trial: bool, fail_click: bool) -> None:
        self.fail_trial = fail_trial
        self.fail_click = fail_click
        self.clicks: list[bool] = []

    async def click(self, *, trial: bool = False, timeout: float = 0) -> None:
        self.clicks.append(trial)
        if trial and self.fail_trial:
            raise TimeoutError("covered")
        if not trial and self.fail_click:
            raise RuntimeError("target closed")


class _FakePage:
    url = SITE + "/jobs/1"
    frames: ClassVar[list[Any]] = []


def _click_with(locator: _FakeLocator, monkeypatch: pytest.MonkeyPatch) -> SubmitGuard:
    async def find(*_args: Any, **_kwargs: Any) -> _FakeLocator:
        return locator

    monkeypatch.setattr(ff, "_find", find)
    guard = review_guard()
    guard.decide("submit")
    button = ff.SubmitButton(frame=0, ref="r1-s1", label="Submit", score=3)
    route = SubmitRouteGuard()
    with pytest.raises(Exception) as info:
        asyncio.run(ff.click_submit(_FakePage(), guard, route_guard=route, button=button))
    guard._last_error = info.value  # type: ignore[attr-defined]
    assert route.allow is False
    return guard


def test_unclickable_button_changes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Code review M1: the trial click fails → nothing clicked, the guard never moved."""
    locator = _FakeLocator(fail_trial=True, fail_click=False)
    guard = _click_with(locator, monkeypatch)
    assert isinstance(guard._last_error, SubmitBlockedError)  # type: ignore[attr-defined]
    assert locator.clicks == [True]
    assert guard.state.value != "SUBMITTING"


def test_a_failing_real_click_is_an_unknown_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    """Code review M1: an error during the real click may mean the form went out."""
    locator = _FakeLocator(fail_trial=False, fail_click=True)
    guard = _click_with(locator, monkeypatch)
    assert isinstance(guard._last_error, ff.SubmitOutcomeUnknownError)  # type: ignore[attr-defined]
    assert locator.clicks == [True, False]
    assert guard.state.value == "SUBMITTING"  # the caller records it as unconfirmed


# ── review round 2 ──────────────────────────────────────────────────────────────────────────


_ELSE = (None, True)  # about someone / something else, or wording that could flip: the human
_NOT_THIS_BOX = (None, False)  # a yes/no box never takes a profile text value

_ROUND2_CASES = [
    ("select", "Country of citizenship", _ELSE),
    ("select", "Country of birth", _ELSE),
    ("text", "City of birth", _ELSE),
    ("select", "Nationality", _ELSE),
    ("text", "Passport country", _ELSE),
    ("text", "Emergency contact phone", _ELSE),
    ("text", "Previous employer", _ELSE),
    ("text", "Former job title", _ELSE),
    ("radio", "Are you authorized to work in the country where this job is located?", _ELSE),
    ("radio", "Are you unwilling to relocate?", _ELSE),
    ("radio", "Are you not willing to relocate?", _ELSE),
    ("radio", "Do you not want to relocate?", _ELSE),
    ("select", "State of residence", ("state", False)),
    ("checkbox", "Email me about future job openings", _NOT_THIS_BOX),
    ("radio", "Have you ever been terminated by an employer?", _NOT_THIS_BOX),
    ("radio", "Are you willing to relocate?", ("willing_to_relocate", False)),
    ("select", "Are you legally authorized to work in the U.S.?", ("authorized_us", False)),
    (
        "radio",
        "Do you now, or will you in the future, need an employer to sponsor your visa?",
        ("requires_sponsorship", False),
    ),
    ("text", "Email", ("email", False)),
    ("text", "Phone", ("phone", False)),
]


@pytest.mark.parametrize(("kind", "label", "expected"), _ROUND2_CASES)
def test_questions_about_someone_or_something_else_are_never_answered(
    kind: str, label: str, expected: tuple[str | None, bool]
) -> None:
    """Review round 2, Major 3: citizenship, birth, emergency contact, former employer and
    negated wording are not the applicant's profile values; a yes/no box takes yes/no only."""
    assert match_key(control(kind=kind, label=label)) == expected


# ── review rounds 3 and 4 ───────────────────────────────────────────────────────────────────


_ROUND3_ELSE = [
    ("select", "Country of origin"),
    ("select", "Home country"),
    ("select", "Country (of the job)"),
    ("text", "Office location for this role"),
    ("text", "Supervisor's phone number"),
    ("text", "Manager email"),
    ("text", "Recruiter email address"),
    ("text", "Hiring manager email"),
    ("text", "Alternate phone"),
    ("text", "Last employer"),
    ("radio", "Are you legally authorized to work in your country of residence?"),
    ("radio", "Do you have work authorization for the location of this role?"),
    ("radio", "Are you against relocating?"),
    ("radio", "Is relocation out of the question for you?"),
    ("radio", "Will you require sponsorship for a visa other than H-1B?"),
    # round 4
    ("text", "Spouse's employer"),
    ("text", "Your manager's name at current employer"),
    ("text", "Your supervisor's job title"),
    ("text", "City you would like to work in"),
    ("select", "Preferred work location"),
    ("text", "Preferred city"),
    ("text", "Which city do you want to work in?"),
]
_ROUND3_FILLED = [
    ("select", "Country", "country"),
    ("select", "Country *", "country"),
    ("select", "Country of residence", "country"),
    ("select", "Country / Region", "country"),
    ("select", "Location (Country)", "country"),
    ("select", "国家/地区", "country"),
    ("text", "Mobile phone number", "phone"),
    ("text", "Email address", "email"),
    ("text", "Legal first name", "first_name"),
    ("text", "Current employer", "current_company"),
    ("radio", "Are you able to relocate?", "willing_to_relocate"),
    ("radio", "Are you open to relocation?", "willing_to_relocate"),
    ("text", "Address line 1 city", "city"),
    # round 4
    ("select", "Country (required)", "country"),
    ("select", "Country (optional)", "country"),
    ("select", "State (required)", "state"),
    ("text", "Phone number (with country code)", "phone"),
    ("text", "Phone number, including area code", "phone"),
    ("text", "Current title (e.g. Engineering Manager)", "current_title"),
    ("text", "Preferred name", "preferred_name"),
    ("text", "City", "city"),
]


@pytest.mark.parametrize(("kind", "label"), _ROUND3_ELSE)
def test_questions_about_something_else_are_left_to_the_human(kind: str, label: str) -> None:
    """Rounds 3-4, Minor 2: origin, the job's country / location, another person's contact
    details or work, where the applicant would like to work, and flipping words (against, out
    of the question, other than) are never profile answers."""
    assert match_key(control(kind=kind, label=label)) == (None, True)


@pytest.mark.parametrize(("kind", "label", "key"), _ROUND3_FILLED)
def test_normal_questions_are_still_filled(kind: str, label: str, key: str) -> None:
    assert match_key(control(kind=kind, label=label)) == (key, False)


@pytest.mark.parametrize(
    "label",
    [
        "Phone country code",
        "Phone extension",
        "Mobile phone area code",
        "Dial code",
        # round 5: a required / optional mark after the label changes nothing
        "Phone country code (required)",
        "Phone Extension (optional)",
        "Phone extension 必填",
        "Phone area code *",
    ],
)
def test_a_part_of_the_phone_number_never_gets_the_whole_number(label: str) -> None:
    """Round 4: the country code / extension field is not the phone field."""
    assert match_key(control(kind="text", label=label)) == (None, False)
    assert match_key(control(kind="select", label=label)) == (None, False)
    assert match_key(control(kind="text", input_type="tel", label=label)) == (None, False)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Phone number, e.g. your supervisor's direct line", (None, True)),
        ("Email address (e.g. your recruiter's)", (None, True)),
        ("Email, for example your manager's address", (None, True)),
        ("Current title (e.g. Engineering Manager)", ("current_title", False)),
        ("Current employer (e.g. a hiring agency)", ("current_company", False)),
        ("Phone (required)", ("phone", False)),
    ],
)
def test_an_example_clause_is_ignored_only_for_work_fields(
    label: str, expected: tuple[str | None, bool]
) -> None:
    """Round 5: "e.g. your supervisor's line" still makes a phone field someone else's."""
    assert match_key(control(kind="text", label=label)) == expected


@pytest.mark.parametrize(
    ("ident", "expected"),
    [("country", "country"), ("countryCode", "country"), ("address_country", "country")],
)
def test_a_country_field_named_only_by_its_id_is_still_filled(ident: str, expected: str) -> None:
    assert match_key(control(kind="select", label="", name=ident)) == (expected, False)


@pytest.mark.parametrize(
    ("raw", "keep", "expected"),
    [
        ("Phone\u202eenohP", False, "PhoneenohP"),  # RIGHT-TO-LEFT OVERRIDE
        ("a\u2066b\u2069c", True, "abc"),  # bidi isolates
        ("Sub\u200bmit\ufeff", False, "Submit"),  # zero width space, BOM
        ("a\u2028b\u2029c", True, "a\nb\nc"),  # LINE / PARAGRAPH SEPARATOR
        ("a\u2028b\u2029c", False, "a b c"),
        ("café 中文", False, "café 中文"),  # letters stay
    ],
)
def test_clean_text_drops_format_characters(raw: str, keep: bool, expected: str) -> None:
    """Minor 4: every Unicode format character (Cf) goes; line separators become newlines."""
    cleaned = ff.clean_text(raw, keep_newlines=keep)
    assert cleaned == expected
    assert not any(unicodedata.category(char) == "Cf" for char in cleaned)
