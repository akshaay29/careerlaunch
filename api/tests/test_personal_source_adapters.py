"""spec-personal-sources: the Naukri and Wellfound actor inputs and mappings, the Unstop
mapping and fetch, the contact-data guards and the "cap below the actor's minimum" refusal.
Fixtures are trimmed from real outputs (2026-12-16) with synthetic contact data
(``example.test``) added. No network: httpx.MockTransport."""

import json
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.apify import personal_sources as ps
from app.adapters.apify.runner import ApifyProviderRunner
from app.adapters.job_boards import unstop
from app.adapters.job_boards.client import HttpJobBoardClient
from app.adapters.job_boards.http import USER_AGENT
from app.adapters.privacy import (
    has_contact,
    markdown_to_text,
    scrub_contacts,
    scrub_fields,
    strip_contacts,
)
from app.ports.provider_runner import ProviderChargeBelowMinimum, ProviderUnavailable
from app.ports.source_adapter import (
    APIFY_PERSONAL_SOURCES,
    PersonalProviderSource,
    SourceQuery,
    get_personal_source,
    install_personal_source,
)

FIXTURES = Path(__file__).parent / "fixtures" / "personal_sources"
TOKEN = "apify_api_PersonalFakeToken000000000000"  # ggignore -- fake test token
CONTACT_MARKERS = ("example.test", "9000000", "90000 0000", "A Recruiter", "555 0100")


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _no_contact(drafts: list[Any]) -> None:
    for draft in drafts:
        dumped = json.dumps(draft.model_dump(mode="json"), ensure_ascii=False)
        for marker in CONTACT_MARKERS:
            assert marker not in dumped, (marker, draft.source_job_id)
        assert not has_contact(draft.description)


# --------------------------------------------------------------------------- guards


def test_strip_contacts_at_any_depth() -> None:
    item = {
        "title": "x",
        "contactEmail": "a@example.test",
        "ContactPhone": "1",
        "extractedEmails": ["b@example.test"],
        "extractedPhones": ["2"],
        "companyEmails": ["c@example.test"],
        "recruiterName": "n",
        "recruiter_profile": {"email": "d@example.test"},
        "nested": [{"recruiterEmail": "e@example.test", "keep": 1}],
    }
    assert strip_contacts(item) == {"title": "x", "nested": [{"keep": 1}]}
    assert "contactEmail" in item  # the input is not changed


# (text, a literal that must be gone). Checked by literal digits and addresses, not by the
# scrubber's own patterns.
SCRUB_CASES: list[tuple[str, str]] = [
    ("Mail careers@example.test today", "careers@example.test"),
    ("Call +91 90000 00003 now", "90000 00003"),
    ("Call 9000000002", "9000000002"),
    ("WhatsApp 090000-00002", "00002"),
    ("US office +1 415 555 0100", "555 0100"),
    ("Office 080-12345678", "12345678"),
    ("Office 022-23456789", "23456789"),
    ("Office 080 2345 6789", "2345 6789"),
    ("Office (080) 2345 6789", "2345 6789"),
    ("Mobile 9000 000 002", "9000 000 002"),
    ("Mobile 900 000 0002", "900 000 0002"),
    ("Mobile 90 0000 0002", "90 0000 0002"),
    ("Dial 0091 90000 00002", "90000 00002"),
    ("Dial 00 91 9000000002", "9000000002"),
    ("US (415) 555-0132", "555-0132"),
    ("Toll-free 1800 123 4567", "123 4567"),
    ("Toll-free 18001234567", "18001234567"),
    ("Mail hr [at] example [dot] test", "example"),
    ("Mail hr(at)example(dot)test", "example"),
    ("Mail hr @ example.test", "example.test"),
    ("Mail hr\uff20example.test", "example.test"),
    ("Mail HR [AT] EXAMPLE [DOT] TEST", "EXAMPLE"),
]


@pytest.mark.parametrize(("text", "gone"), SCRUB_CASES)
def test_scrub_contacts(text: str, gone: str) -> None:
    scrubbed = scrub_contacts(text)
    assert gone not in scrubbed
    assert sum(c.isdigit() for c in scrubbed) < 7
    assert "@" not in scrubbed and "\uff20" not in scrubbed


@pytest.mark.parametrize(
    "text",
    [
        "x" * 20_000,
        "1 " * 10_000,
        "a." * 10_000 + "@",
        "@" * 20_000,
        "1-" * 10_000,
        "(at)" * 5_000,
        " " * 20_000 + "x",
        "a" * 19_990 + "@example.test",
    ],
)
def test_scrub_is_fast_on_hostile_text(text: str) -> None:
    started = time.perf_counter()
    scrub_contacts(text)
    markdown_to_text("**" * 10_000)
    assert time.perf_counter() - started < 0.5


def test_scrub_fields_cleans_every_text_field_and_the_link() -> None:
    fields = scrub_fields(
        {
            "title": "Backend Developer - call 9000000002",
            "company_raw": "Acme (hr@example.test)",
            "location_raw": "Bengaluru, 080-12345678",
            "salary": "3-5 LPA, ask 9000000005",
            "description": "Mail hr@example.test",
            "url": "https://jobs.example.org/apply?id=7&email=hr%40example.test&mobile=1&utm=x",
        }
    )
    assert fields is not None
    dumped = json.dumps(fields)
    for literal in ("9000000002", "9000000005", "12345678", "example.test", "mobile", "email"):
        assert literal not in dumped, literal
    assert fields["title"].startswith("Backend Developer")
    assert fields["url"] == "https://jobs.example.org/apply?id=7&utm=x"
    assert scrub_fields({"title": "9000000002", "url": "https://a.example.org/"}) is None


@pytest.mark.parametrize(
    "text", ["CTC 3,00,000 - 8,00,000 PA", "Batch 2024-2026", "0-2 years", "Version 10.2.3"]
)
def test_scrub_keeps_ordinary_numbers(text: str) -> None:
    assert scrub_contacts(text) == text


def test_markdown_to_text() -> None:
    text = markdown_to_text("## About\n\n**Bold** and [a link](https://x.test)\n- one\n* two")
    assert text == "About\n\nBold and a link\n• one\n• two"


# --------------------------------------------------------------------------- Naukri


def test_naukri_input() -> None:
    query = SourceQuery(
        role_titles=("Software Engineer", "backend developer", "Data Analyst"),
        locations=("Bengaluru, Karnataka", "Remote"),
        max_experience_years=0,
        limit=100,
    )
    built = ps.ApifyNaukriSource().run_input(ps.NAUKRI_ACTOR, query)
    assert built == {
        "searchQueries": ["Software Engineer", "backend developer"],
        "location": "Bengaluru",
        "experienceMin": 0,
        "experienceMax": 1,
        "freshness": 7,
        "sortBy": "date",
        "roleCategoryIds": ["1028"],
        "maxResults": 100,
        "fetchDetails": False,
        "descriptionFormat": "text",
        "descriptionMaxLength": 500,
    }
    assert "compact" not in built
    counts = ps.ApifyNaukriSource().search_counts(ps.NAUKRI_ACTOR, query)
    assert counts == {"searches": 2, "titles_dropped": 1}


@pytest.mark.parametrize(
    ("locations", "bucket", "location", "experience_max"),
    [
        ((), None, None, 2),
        (("India",), 3, None, 3),
        (("Remote, India",), 1, None, 1),
        (("Pune",), 2, "Pune", 2),
    ],
)
def test_naukri_input_location_and_experience(
    locations: tuple[str, ...], bucket: int | None, location: str | None, experience_max: int
) -> None:
    query = SourceQuery(role_titles=("SDE",), locations=locations, max_experience_years=bucket)
    built = ps.naukri_input(query)
    assert built.get("location") == location
    assert built["experienceMax"] == experience_max


def test_naukri_input_refuses_another_actor() -> None:
    with pytest.raises(ValueError):
        ps.ApifyNaukriSource().run_input("someone/else", SourceQuery(role_titles=("SDE",)))


def test_naukri_mapping() -> None:
    drafts, rejected = ps.ApifyNaukriSource().drafts_from_items(
        ps.NAUKRI_ACTOR, _load("naukri.json")
    )
    by_id = {d.source_job_id: d for d in drafts}
    # 4 jobs; the repost of the first is dropped as a duplicate; the id-less item and the
    # string are unmappable.
    assert set(by_id) == {"110323003865", "091226003983", "111126929412", "101226013057"}
    assert rejected == 2
    first = by_id["110323003865"]
    assert first.source == "naukri"
    assert first.company_raw.endswith("(consultant)")
    assert first.location_raw.startswith("Hybrid; ")
    assert "Bengaluru" in first.location_raw
    assert (first.experience_min_years, first.experience_max_years) == (0, 5)
    assert first.salary == "3-8 Lacs PA"
    assert first.job_type == "full_time"
    assert first.url.startswith("https://www.naukri.com/")
    assert first.posted_at == datetime(2026, 12, 15, 9, 46, 43, 154000, tzinfo=UTC)
    assert len(first.description) <= 2000
    assert by_id["111126929412"].location_raw.startswith("Remote")
    assert by_id["101226013057"].url == "https://careers.example.test/apply/123"
    _no_contact([d for d in drafts if d.source_job_id != "101226013057"])
    # The apply URL is the one place the synthetic domain may appear (it is a link out).
    assert not has_contact(by_id["101226013057"].description)


# --------------------------------------------------------------------------- Wellfound


def test_wellfound_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ps, "_utc_today", lambda: datetime(2026, 12, 16, 3, tzinfo=UTC))
    built = ps.ApifyWellfoundSource().run_input(
        ps.WELLFOUND_ACTOR, SourceQuery(role_titles=("Backend Engineer", "SDE"))
    )
    assert built == {
        "query": "Backend Engineer",
        "location": ["india"],
        "experienceLevel": "entry",
        "fromDate": "2026-12-02",
        "maxResults": 30,
        "descriptionFormat": "text",
        "descriptionMaxLength": 500,
    }
    assert ps.wellfound_input(SourceQuery())["query"] == "software engineer"


def test_wellfound_mapping() -> None:
    drafts, rejected = ps.ApifyWellfoundSource().drafts_from_items(
        ps.WELLFOUND_ACTOR, _load("wellfound.json")
    )
    assert rejected == 0 and len(drafts) == 3
    first = drafts[0]
    assert first.source == "wellfound" and first.source_job_id == "4981464"
    assert first.url == "https://wellfound.com/jobs/4981464-software-engineer"
    assert first.location_raw.startswith("Remote")
    assert first.job_type == "full_time"
    assert (first.experience_min_years, first.experience_max_years) == (2, None)
    assert first.description.startswith("About the role")
    assert "**" not in first.description and "](" not in first.description
    # The seniority filter at ingest (listings) drops it; the mapping keeps every title.
    assert any("Senior" in d.title for d in drafts)
    _no_contact(drafts)


# --------------------------------------------------------------------------- Unstop


def test_unstop_mapping() -> None:
    items, last_page = unstop.unstop_page(_load("unstop.json"))
    assert last_page == 1
    postings = unstop.map_unstop(items)
    assert len(postings) == len(items)
    by_id = {p.draft.source_job_id: p for p in postings}
    intern = by_id["1999001"]
    assert intern.draft.source == "unstop"
    assert intern.draft.job_type == "internship"
    assert intern.entry_level is True
    assert intern.remote is True
    assert intern.draft.salary == "₹4,000–7,000/month"
    # Registration closes at 00:00 IST on the 30th: the 29th is the last day.
    assert intern.draft.deadline == date(2026, 12, 29)
    assert intern.draft.url.startswith("https://unstop.com/")
    sales = by_id["1866791"]
    assert sales.draft.company_raw == "Savvyzo Pvt Ltd"
    assert sales.draft.salary == "₹3 LPA"
    assert sales.draft.deadline == date(2026, 12, 29)
    assert sales.draft.posted_at == datetime(2026, 12, 16, 3, 55, 53, tzinfo=UTC)
    assert "Hyderabad" in sales.draft.location_raw
    assert by_id["1867452"].entry_level is False  # experienced professionals only
    swe = by_id["1999002"]
    assert (swe.draft.experience_min_years, swe.draft.experience_max_years) == (0, 1)
    assert by_id["1865071"].draft.salary == "Unpaid"
    _no_contact([p.draft for p in postings])


@pytest.mark.parametrize(
    ("detail", "text"),
    [
        ({"min_salary": 420000, "max_salary": 600000, "pay_in": "annually"}, "₹4.2–6 LPA"),
        ({"min_salary": 1200000, "max_salary": None, "pay_in": "annually"}, "₹12 LPA"),
        ({"min_salary": 150000, "max_salary": 150000, "pay_in": "monthly"}, "₹1,50,000/month"),
        ({"min_salary": 1, "not_disclosed": True}, ""),
        ({"show_salary": 0, "min_salary": 1}, ""),
        ({}, ""),
        ({"min_salary": 500, "max_salary": 500, "pay_in": "weekly"}, "₹500/week"),
        ({"min_salary": 50000, "pay_in": "lump_sum"}, ""),
        ({"min_salary": 50000}, ""),
    ],
)
def test_unstop_salary(detail: dict[str, Any], text: str) -> None:
    assert unstop.salary_text(detail) == text


async def test_unstop_fetch_is_small_and_polite() -> None:
    seen: list[httpx.Request] = []
    page = _load("unstop.json")

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(json.dumps(page))
        body["data"]["last_page"] = 5
        return httpx.Response(200, json=body)

    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = HttpJobBoardClient(transport=httpx.MockTransport(handler), sleep=sleep)
    try:
        postings = await client.list_unstop()
    finally:
        await client.aclose()
    # At most MAX_PAGES pages of each type, one second apart.
    assert len(seen) == 2 * unstop.MAX_PAGES
    assert {r.url.params["opportunity"] for r in seen} == {"jobs", "internships"}
    assert all(r.url.params["oppstatus"] == "open" for r in seen)
    assert all(r.url.host == "unstop.com" for r in seen)
    assert all(r.headers["user-agent"] == USER_AGENT for r in seen)
    assert sleeps == [1.0] * len(seen)
    assert len({p.draft.source_job_id for p in postings}) == len(postings)


async def test_unstop_keeps_the_pages_read_when_a_later_page_fails() -> None:
    from app.ports.job_board import is_complete

    page = _load("unstop.json")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["page"] == "2":
            return httpx.Response(503)
        body = json.loads(json.dumps(page))
        body["data"]["last_page"] = 3
        return httpx.Response(200, json=body)

    client = HttpJobBoardClient(transport=httpx.MockTransport(handler), sleep=lambda s: _noop())
    try:
        postings = await client.list_unstop()
    finally:
        await client.aclose()
    assert postings and not is_complete(postings)


async def test_unstop_bad_payload() -> None:
    from app.ports.job_board import BoardFetchError

    client = HttpJobBoardClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []})),
        sleep=lambda s: _noop(),
    )
    with pytest.raises(BoardFetchError) as exc:
        await client.list_unstop()
    await client.aclose()
    assert exc.value.kind == "bad_payload"


async def _noop() -> None:
    return None


# --------------------------------------------------------------------------- the runner


async def test_charge_below_minimum_is_its_own_refusal() -> None:
    body = {
        "error": {
            "type": "max-total-charge-usd-below-minimum",
            "message": "Maximum cost per run is less than the allowed minimum of $0.50",
        }
    }
    runner = ApifyProviderRunner(
        "https://apify.test",
        "careerlaunch",
        transport=httpx.MockTransport(lambda r: httpx.Response(400, json=body)),
    )
    with pytest.raises(ProviderChargeBelowMinimum) as exc:
        await runner.start_run(
            SecretStr(TOKEN), ps.NAUKRI_ACTOR, {}, max_items=100, max_charge_usd=0.05
        )
    assert exc.value.minimum_usd == 0.5
    assert isinstance(exc.value, ProviderUnavailable)


# --------------------------------------------------------------------------- the port


def test_personal_sources_satisfy_the_port() -> None:
    for source in (ps.ApifyNaukriSource(), ps.ApifyWellfoundSource()):
        assert isinstance(source, PersonalProviderSource)
        install_personal_source(source)
        assert get_personal_source(source.source) is source
    assert set(APIFY_PERSONAL_SOURCES) == {"naukri", "wellfound", "indeed"}


def test_inputs_never_hold_credentials() -> None:
    query = SourceQuery(role_titles=("Session Engineer",), locations=("Pune",))
    for built in (ps.naukri_input(query), ps.wellfound_input(query)):
        keys = json.dumps(sorted(built)).casefold()
        assert not any(w in keys for w in ("cookie", "login", "password", "session", "token"))


@pytest.mark.parametrize(
    ("value", "day"),
    [
        ("2026-12-30 00:00:00 GMT+0530", date(2026, 12, 29)),
        ("2026-12-30T00:00:00+05:30", date(2026, 12, 29)),
        ("2026-12-29 23:59:59 GMT+0530", date(2026, 12, 29)),
        ("2026-12-29T18:30:00Z", date(2026, 12, 29)),  # 00:00 IST on the 30th
        ("2026-12-29T18:29:59Z", date(2026, 12, 29)),
        ("2026-12-30 00:00:00", date(2026, 12, 29)),  # no offset: India time
        ("2026-12-30 10:00:00", date(2026, 12, 30)),
        ("", None),
    ],
)
def test_unstop_deadline_is_the_last_day_to_register(value: str, day: date | None) -> None:
    assert unstop.deadline_day(value) == day


def test_unstop_without_a_place_is_not_india() -> None:
    item = {
        "id": 5,
        "title": "Software Engineer",
        "seo_url": "https://unstop.com/jobs/software-engineer-5",
        "jobDetail": {"type": "in_office"},
        "locations": [],
    }
    posting = unstop.map_item(item)
    assert posting is not None and posting.draft.location_raw == ""


@pytest.mark.parametrize(
    "text", ["Not disclosed by recruiter", "Not Disclosed", "not specified", "N/A"]
)
def test_naukri_undisclosed_salary_is_none(text: str) -> None:
    assert ps._salary(text) == ""
    assert ps._salary("3-5 Lacs PA") == "3-5 Lacs PA"


def test_job_type_filter_uses_the_type_the_listing_will_store() -> None:
    from app.modules.listings.personal import for_job_types
    from app.ports.source_adapter import ListingDraft

    def make(title: str, job_type: Any) -> ListingDraft:
        return ListingDraft(
            source="naukri",
            source_job_id=title.replace(" ", "-"),
            url="https://www.naukri.com/job-listings-x",
            title=title,
            job_type=job_type,
        )

    intern = make("Backend Intern", "full_time")  # the title wins: an internship
    job = make("Backend Developer", "full_time")
    untyped = make("Backend Developer II", None)
    assert for_job_types([intern, job, untyped], ["internship"]) == [intern, untyped]
    assert for_job_types([intern, job, untyped], ["full_time"]) == [job, untyped]
    assert for_job_types([intern, job], []) == [intern, job]
