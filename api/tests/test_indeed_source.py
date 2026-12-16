"""spec-indeed-source: the Indeed actor input (one boolean query, the datePosted window), the
mapping of ``valig/indeed-jobs-scraper`` items (company, place, job type, experience, pay, the
low-pay and bond flags, the link), contact-data guards and the search window of the next run.

``fixtures/personal_sources/indeed.json`` is trimmed from real runs (2026-12-16) with the
employer data cut down to its name; nothing in it is contact data. No network."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.adapters.apify import ApifyIndeedSource
from app.adapters.apify import indeed_source as ind
from app.adapters.privacy import has_contact
from app.modules.listings import personal
from app.ports.source_adapter import (
    APIFY_PERSONAL_SOURCES,
    PERSONAL_SOURCES,
    SourceQuery,
)

FIXTURES = Path(__file__).parent / "fixtures" / "personal_sources"
TODAY = date(2026, 12, 17)


def _load() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "indeed.json").read_text(encoding="utf-8"))


def _by_title(title: str, employer: str | None = "*") -> dict[str, Any]:
    for item in _load():
        name = (item.get("employer") or {}).get("name")
        if item["title"] == title and (employer == "*" or name == employer):
            return item
    raise KeyError(title)


def _item(**overrides: Any) -> dict[str, Any]:
    """A synthetic, well-formed Indeed item."""
    item: dict[str, Any] = {
        "key": "abc123def4567890",
        "url": "https://in.indeed.com/viewjob?jk=abc123def4567890",
        "jobUrl": "http://in.indeed.com/job/backend-developer-abc123def4567890",
        "title": "Backend Developer",
        "datePublished": "2026-12-15T10:20:44.386Z",
        "expired": False,
        "isRepost": False,
        "jobTypes": {"CF3CP": "Full-time"},
        "attributes": {},
        "baseSalary": {"min": 18000, "max": 25000, "unitOfWork": "MONTH", "currencyCode": "INR"},
        "location": {"countryCode": "IN", "admin1Code": "TS", "admin3Code": "HYD", "city": ""},
        "employer": {"name": "Acme Software"},
        "description": {"text": "Build APIs.\nExperience: 0-1 Years\nLocation: Hyderabad, Telangana"},
    }
    item.update(overrides)
    return item


def _draft(**overrides: Any) -> Any:
    draft = ind.indeed_item(_item(**overrides))
    assert draft is not None
    return draft


# --------------------------------------------------------------------------- the input


def test_indeed_is_a_personal_apify_source() -> None:
    assert "indeed" in PERSONAL_SOURCES and "indeed" in APIFY_PERSONAL_SOURCES
    source = ApifyIndeedSource()
    assert source.source == "indeed" and source.actor == "valig/indeed-jobs-scraper"


def test_the_input_is_one_boolean_query_of_at_most_three_terms() -> None:
    query = SourceQuery(
        role_titles=("Backend Developer", "Software Engineer", "Data Engineer", "QA Engineer"),
        limit=100,
    )
    run_input = ind.indeed_input(query)
    assert run_input == {
        "country": "in",
        "title": 'fresher "Backend Developer" OR fresher "Software Engineer" '
        'OR "Backend Developer intern"',
        "location": "",
        "limit": 100,
        "datePosted": "7",
    }
    assert run_input["title"].count(" OR ") == 2


def test_a_single_title_gets_a_fresher_and_an_intern_term() -> None:
    query = SourceQuery(role_titles=("Frontend Developer",))
    assert ind.indeed_title(query) == 'fresher "Frontend Developer" OR "Frontend Developer intern"'


def test_a_title_that_already_says_intern_is_not_prefixed_or_doubled() -> None:
    query = SourceQuery(role_titles=("Software Intern", "Python Developer"))
    title = ind.indeed_title(query)
    assert title == '"Software Intern" OR fresher "Python Developer" OR "Python Developer intern"'


def test_experienced_students_search_the_plain_titles() -> None:
    query = SourceQuery(role_titles=("Backend Developer", "Go Developer"), max_experience_years=3)
    assert ind.indeed_title(query) == '"Backend Developer" OR "Go Developer"'
    assert "fresher" in ind.indeed_title(SourceQuery(role_titles=("X Dev",), max_experience_years=1))


def test_a_title_cannot_change_the_shape_of_the_query() -> None:
    hostile = 'Dev" OR (company:evil) AND NOT "x'
    title = ind.indeed_title(SourceQuery(role_titles=(hostile, "a" * 300)))
    assert title.count('"') % 2 == 0
    assert "(" not in title and ")" not in title
    assert ":" not in title
    # Every term is one quoted phrase (an operator word inside it is just a word), the join
    # between them the only unquoted OR.
    unquoted = re.sub(r'"[^"]*"', "", title)
    assert set(unquoted.split()) <= {"OR", "fresher"}
    assert all(len(term) < 100 for term in title.split(" OR "))


def test_no_role_title_is_no_run() -> None:
    with pytest.raises(ValueError):
        ind.indeed_input(SourceQuery())
    with pytest.raises(ValueError):
        ind.indeed_input(SourceQuery(role_titles=('"()"', "  ")))


def test_the_place_is_the_first_preferences_place() -> None:
    query = SourceQuery(role_titles=("Dev",), locations=("India", "Remote", "Pune, Maharashtra"))
    assert ind.indeed_input(query)["location"] == "Pune"


def test_real_words_in_a_title_are_never_cut_out() -> None:
    query = SourceQuery(
        role_titles=("Research and Development Engineer", "Data Analyst or Engineer"),
        max_experience_years=3,
    )
    assert ind.indeed_title(query) == (
        '"Research and Development Engineer" OR "Data Analyst or Engineer"'
    )
    assert ind.indeed_title(SourceQuery(role_titles=("Not Only Python Dev",), max_experience_years=3)) == (
        '"Not Only Python Dev"'
    )


def test_a_long_title_is_cut_at_a_word_not_in_the_middle_of_one() -> None:
    long = "Senior Principal Distinguished Associate Staff Software Development Engineer"
    term = ind.indeed_title(SourceQuery(role_titles=(long,), max_experience_years=3)).strip('"')
    assert len(term) <= 60 and long.startswith(term) and long[len(term)] == " "
    one_word = "x" * 100
    assert len(ind.indeed_title(SourceQuery(role_titles=(one_word,), max_experience_years=3))) <= 62


def test_the_limit_never_passes_300_and_follows_the_query() -> None:
    assert ind.indeed_input(SourceQuery(role_titles=("Dev",), limit=1000))["limit"] == 300
    assert ind.indeed_input(SourceQuery(role_titles=("Dev",), limit=100))["limit"] == 100
    assert ind.indeed_input(SourceQuery(role_titles=("Dev",), limit=20))["limit"] == 20


@pytest.mark.parametrize(
    ("days_back", "expected"),
    [(None, "7"), (0, "1"), (1, "1"), (2, "3"), (3, "3"), (4, "7"), (7, "7"), (8, "14"), (40, "14")],
)
def test_date_posted_is_the_smallest_window_that_reaches_back(
    days_back: int | None, expected: str
) -> None:
    since = None if days_back is None else TODAY - timedelta(days=days_back)
    assert ind.date_posted(since, TODAY) == expected


def test_the_input_holds_no_credential() -> None:
    run_input = ind.indeed_input(SourceQuery(role_titles=("Dev",)))
    flat = json.dumps(run_input).casefold()
    for word in ("cookie", "password", "token", "session", "login"):
        assert word not in flat


def test_search_counts_and_input_check_the_actor() -> None:
    source = ApifyIndeedSource()
    query = SourceQuery(role_titles=("A", "B", "C", "D"))
    assert source.search_counts(ind.INDEED_ACTOR, query) == {"searches": 3, "titles_dropped": 1}
    with pytest.raises(ValueError):
        source.run_input("someone/else", query)


# --------------------------------------------------------------------------- the mapping


def test_the_fixture_maps_and_keeps_the_rows() -> None:
    drafts, rejected = ApifyIndeedSource().drafts_from_items(ind.INDEED_ACTOR, _load())
    assert len(drafts) == 10 and rejected == 0
    assert {d.source for d in drafts} == {"indeed"}
    for draft in drafts:
        assert len(draft.description) <= 2000
        assert not has_contact(draft.description)
        assert "*" not in draft.description


def test_the_id_is_the_key_and_the_link_is_https_viewjob() -> None:
    draft = _draft()
    assert draft.source_job_id == "abc123def4567890"
    assert draft.url == "https://in.indeed.com/viewjob?jk=abc123def4567890"


def test_a_company_careers_link_is_kept_as_the_link() -> None:
    item = _by_title("Junior Software Developer - 0 to 2 Years")
    draft = ind.indeed_item(item)
    assert draft is not None and draft.url == "https://www.smarther.co/career/"
    # and an http indeed redirect with no viewjob url is upgraded to https
    only = _item(url=None, jobUrl="http://in.indeed.com/job/x-abc")
    assert ind.indeed_item(only).url == "https://in.indeed.com/job/x-abc"  # type: ignore[union-attr]


def test_a_missing_company_is_labelled() -> None:
    item = _by_title("DevOps Engineer", None)
    assert (item["employer"] or {}).get("name") is None
    draft = ind.indeed_item(item)
    assert draft is not None and draft.company_raw == "Company not shown"
    assert _draft(employer={"name": "  "}).company_raw == "Company not shown"
    assert _draft(employer=None).company_raw == "Company not shown"
    assert _draft(employer={"name": "Acme Software"}).company_raw == "Acme Software"


def test_expired_and_unmappable_rows_are_rejected() -> None:
    items = [
        _item(),
        _item(key="exp0000000000001", expired=True),
        _item(key="bad id with spaces", title="Dev"),
        _item(key="nourl000000000001", url=None, jobUrl=None),
        _item(key="notitle000000001", title="   "),
        "not a dict",
        _item(),  # the same key twice is kept once
    ]
    drafts, rejected = ApifyIndeedSource().drafts_from_items(ind.INDEED_ACTOR, items)
    assert [d.source_job_id for d in drafts] == ["abc123def4567890"]
    assert rejected == 5


def test_a_repost_is_kept() -> None:
    draft = ind.indeed_item(_by_title("GET (Graduate Engineer Trainee)"))
    assert draft is not None


@pytest.mark.parametrize("value", ["not a date", "20261216", "1999-01-01T00:00:00Z", "2099-01-01", 12.5])
def test_garbage_posting_dates_are_none(value: Any) -> None:
    assert _draft(datePublished=value).posted_at is None
    assert _draft(datePublished=None).posted_at is None


def test_a_good_posting_date_is_read() -> None:
    assert _draft().posted_at == datetime(2026, 12, 15, 10, 20, 44, 386000, tzinfo=UTC)


# --------------------------------------------------------------------------- the place


def test_the_empty_city_is_read_from_the_description() -> None:
    item = _by_title("Full Stack Developer Intern", "DM Websoft LLP")
    assert item["location"]["city"] == ""
    draft = ind.indeed_item(item)
    assert draft is not None and draft.location_raw == "Ahmedabad, Gujarat, India"


def test_a_place_with_a_work_mode_in_brackets_is_cleaned() -> None:
    body = "Location:* Pune, Maharashtra (On-site)"
    assert ind.text_place(body) == "Pune, Maharashtra"
    assert ind.text_place("Location: \u2022 Ameerpet, Hyderabad, Telangana") == "Hyderabad, Telangana"  # an unknown locality is left out, never guessed
    assert ind.text_place("Location: In person") is None
    assert ind.text_place("Location: Remote") is None
    assert ind.text_place("locations, as required.") is None
    assert ind.text_place("Location: Somewhere in the Netherlands near Utrecht") is None


def test_the_empty_city_falls_back_to_the_codes() -> None:
    draft = _draft(description={"text": "No place here."})
    assert draft.location_raw == "Hyderabad, Telangana"
    state_only = _draft(
        description={"text": "x"},
        location={"admin1Code": "MH", "admin3Code": "", "city": ""},
    )
    assert state_only.location_raw == "Maharashtra, India"
    unknown_city = _draft(
        description={"text": "x"},
        location={"admin1Code": "UP", "admin3Code": "DXN", "city": ""},
    )
    assert unknown_city.location_raw == "Uttar Pradesh, India"


def test_no_place_at_all_is_india() -> None:
    draft = _draft(description={"text": "x"}, location={"countryCode": "IN", "city": ""})
    assert draft.location_raw == "India"
    assert _draft(description={"text": "x"}, location=None).location_raw == "India"


def test_a_remote_job_says_remote() -> None:
    item = _by_title("DevOps Engineer", None)
    assert item["location"]["city"] == "Remote"
    draft = ind.indeed_item(item)
    assert draft is not None and draft.location_raw.startswith("Remote")
    bare = _draft(description={"text": "x"}, location={"city": "Remote", "admin3Code": ""})
    assert bare.location_raw == "Remote"


def test_a_hybrid_job_says_hybrid() -> None:
    draft = _draft(attributes={"X": "Hybrid"})
    assert draft.location_raw.startswith("Hybrid")


@pytest.mark.parametrize(("code", "city"), [("BOM", "Mumbai"), ("BLR", "Bengaluru"), ("MAA", "Chennai"), ("PNQ", "Pune")])
def test_metro_codes_read_as_cities(code: str, city: str) -> None:
    place = ind.code_place({"admin1Code": "MH", "admin3Code": code})
    assert place is not None and place.startswith(city)


# --------------------------------------------------------------------------- job type


@pytest.mark.parametrize(
    ("labels", "kind"),
    [
        ({"a": "Internship"}, "internship"),
        ({"a": "Fresher", "b": "Internship"}, "internship"),
        ({"a": "Full-time"}, "full_time"),
        ({"a": "Permanent", "b": "Fresher", "c": "Full-time"}, "full_time"),
        ({"a": "Contractual / Temporary"}, "contract"),
        ({"a": "Full-time", "b": "Internship"}, None),  # offers both: the title decides
        ({"a": "Full-time", "b": "Contractual / Temporary"}, None),
        ({"a": "Fresher"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_the_job_type_reads_the_labels_not_the_codes(labels: Any, kind: str | None) -> None:
    assert _draft(jobTypes=labels).job_type == kind


# --------------------------------------------------------------------------- experience


@pytest.mark.parametrize(
    ("line", "years"),
    [
        ("Experience: 0-1 Years", (0, 1)),
        ("Experience:* 1–3 Years (Freshers with strong knowledge may apply)", (1, 3)),
        ("Experience: Fresher (0 to 1 Year)*", (0, 1)),
        ("Experience : *3–6 years", (3, 6)),
        ("Experience: 6 months", (0, 1)),
        ("Experience: 6-12 months", (0, 1)),
        ("Experience: 2 years", (2, None)),
        ("Experience: 2+ years", (2, None)),
        ("Experience: Freshers with arrears/backlogs can also apply", (0, 1)),
        ("Experience: *Fresher", (0, 1)),
        ("Experience writing test plans and reports", (None, None)),
        ("Experience: negotiable", (None, None)),
    ],
)
def test_experience_is_parsed_from_the_description(line: str, years: tuple) -> None:
    draft = _draft(
        description={"text": f"Build things.\n{line}\nMore text."}, jobTypes={"a": "Full-time"}
    )
    assert (draft.experience_min_years, draft.experience_max_years) == years


def test_experience_falls_back_to_the_title_then_the_fresher_label() -> None:
    from_title = _draft(title="Junior Developer - 0 to 2 Years", description={"text": "x"})
    assert (from_title.experience_min_years, from_title.experience_max_years) == (0, 2)
    label = _draft(description={"text": "x"}, jobTypes={"7EQCZ": "Fresher", "CF3CP": "Full-time"})
    assert (label.experience_min_years, label.experience_max_years) == (0, 1)
    none = _draft(description={"text": "x"}, jobTypes={"CF3CP": "Full-time"})
    assert (none.experience_min_years, none.experience_max_years) == (None, None)


def test_the_description_line_beats_the_fresher_label() -> None:
    draft = _draft(
        description={"text": "Experience: 1-3 Years"},
        jobTypes={"7EQCZ": "Fresher", "CF3CP": "Full-time"},
    )
    assert (draft.experience_min_years, draft.experience_max_years) == (1, 3)


def test_the_fixture_experience_reads() -> None:
    intern = ind.indeed_item(_by_title("Full Stack Developer Intern", "DM Websoft LLP"))
    assert intern is not None and (intern.experience_min_years, intern.experience_max_years) == (0, 1)
    boomlet = ind.indeed_item(_by_title("Junior Software Developer", "Boomlet Media"))
    assert boomlet is not None and (boomlet.experience_min_years, boomlet.experience_max_years) == (0, 1)
    jaipur = ind.indeed_item(_by_title("Full Stack Developer Intern", "Logical Infosoft Pvt. Ltd"))
    assert jaipur is not None and (jaipur.experience_min_years, jaipur.experience_max_years) == (1, 3)


# --------------------------------------------------------------------------- pay


@pytest.mark.parametrize(
    ("base", "text"),
    [
        ({"min": 18000, "max": 25000, "unitOfWork": "MONTH", "currencyCode": "INR"}, "₹18,000 - ₹25,000 a month"),
        ({"min": 240000, "max": 270000, "unitOfWork": "YEAR", "currencyCode": "INR"}, "₹2.4 - 2.7 lakh a year"),
        ({"min": 243000, "max": 809000, "unitOfWork": "YEAR", "currencyCode": "INR"}, "₹2.43 - 8.09 lakh a year"),
        ({"min": 700000, "max": 1200000, "unitOfWork": "YEAR", "currencyCode": "INR"}, "₹7 - 12 lakh a year"),
        ({"min": 5000, "max": 7000, "unitOfWork": "DAY", "currencyCode": "INR"}, "₹5,000 - ₹7,000 a day"),
        ({"min": 12595.08984375, "max": 25000, "unitOfWork": "MONTH", "currencyCode": "INR"}, "₹12,595 - ₹25,000 a month"),
        ({"min": 10000, "max": None, "unitOfWork": "MONTH", "currencyCode": "INR"}, "from ₹10,000 a month"),
        ({"min": None, "max": 30000, "unitOfWork": "MONTH", "currencyCode": "INR"}, "up to ₹30,000 a month"),
        ({"min": 15000, "max": 15000, "unitOfWork": "MONTH", "currencyCode": "INR"}, "₹15,000 a month"),
        ({"min": 125000, "max": 150000, "unitOfWork": "MONTH", "currencyCode": "INR"}, "₹1,25,000 - ₹1,50,000 a month"),
        ({"min": None, "max": None, "unitOfWork": "MONTH", "currencyCode": "INR"}, ""),
        ({"min": None, "max": None, "unitOfWork": None, "currencyCode": None}, ""),
        ({"min": 1000, "max": 2000, "unitOfWork": "MONTH", "currencyCode": "USD"}, ""),
        ({"min": 1000, "max": 2000, "unitOfWork": "FORTNIGHT", "currencyCode": "INR"}, ""),
        ({"min": -5, "max": 0, "unitOfWork": "MONTH", "currencyCode": "INR"}, ""),
        ({"min": "x", "max": True, "unitOfWork": "MONTH", "currencyCode": "INR"}, ""),
        (None, ""),
        ("5000", ""),
    ],
)
def test_pay_is_shown_as_stated(base: Any, text: str) -> None:
    assert ind.pay_text(base) == text
    assert len(ind.pay_text(base)) <= 120


def test_a_reversed_range_is_put_right() -> None:
    base = {"min": 25000, "max": 18000, "unitOfWork": "MONTH", "currencyCode": "INR"}
    assert ind.pay_text(base) == "₹18,000 - ₹25,000 a month"


def test_the_pay_reaches_the_draft() -> None:
    assert _draft().salary == "₹18,000 - ₹25,000 a month"
    assert _draft(baseSalary=None).salary == ""
    fixture = ind.indeed_item(_by_title("Software Developer", "Platinum Hospitals Pvt Ltd."))
    assert fixture is not None and fixture.salary == "₹18,000 - ₹25,000 a month"


# --------------------------------------------------------------------------- the flags


@pytest.mark.parametrize(
    ("base", "low"),
    [
        ({"min": 5000, "max": 7000, "unitOfWork": "MONTH", "currencyCode": "INR"}, True),
        ({"min": 5000, "max": 9999, "unitOfWork": "MONTH", "currencyCode": "INR"}, True),
        ({"min": 5000, "max": 10000, "unitOfWork": "MONTH", "currencyCode": "INR"}, False),
        ({"min": 5000, "max": 25000, "unitOfWork": "MONTH", "currencyCode": "INR"}, False),
        ({"min": 8000, "max": None, "unitOfWork": "MONTH", "currencyCode": "INR"}, True),
        ({"min": None, "max": 9000, "unitOfWork": "MONTH", "currencyCode": "INR"}, True),
        ({"min": 96000, "max": 108000, "unitOfWork": "YEAR", "currencyCode": "INR"}, True),
        ({"min": 120000, "max": 120000, "unitOfWork": "YEAR", "currencyCode": "INR"}, False),
        ({"min": 240000, "max": 270000, "unitOfWork": "YEAR", "currencyCode": "INR"}, False),
        ({"min": 5000, "max": 7000, "unitOfWork": "DAY", "currencyCode": "INR"}, False),
        ({"min": 300, "max": 400, "unitOfWork": "HOUR", "currencyCode": "INR"}, False),
        ({"min": 20, "max": 30, "unitOfWork": "HOUR", "currencyCode": "INR"}, True),
        ({"min": None, "max": None, "unitOfWork": "MONTH", "currencyCode": "INR"}, False),
        ({"min": 5000, "max": 7000, "unitOfWork": "MONTH", "currencyCode": "USD"}, False),
        ({"min": 5000, "max": 7000, "unitOfWork": "MONTH", "currencyCode": None}, False),
        (None, False),
    ],
)
def test_low_pay_is_under_ten_thousand_a_month(base: Any, low: bool) -> None:
    assert ("low_pay" in ind.pay_flags(base, "")) is low
    assert ("low_pay" in _draft(baseSalary=base).flags) is low


@pytest.mark.parametrize(
    "text",
    [
        "A 2 year service bond applies.",
        "Candidates must sign a bond of 1 year.",
        "Bond period: 24 months",
        "mandatory service agreement for 3 years",
        "Employment bond of Rs 50,000",
        "There is a 1-year bond after training",
        "training bond",
        "Bond: 12 months",
    ],
)
def test_a_service_bond_is_flagged(text: str) -> None:
    assert ind.pay_flags(None, text) == ("bond",)
    assert _draft(description={"text": text}).flags == ("bond",)


@pytest.mark.parametrize(
    "text",
    [
        "Work in a team-bonding culture.",
        "We build bond trading systems.",
        "Experience with bonds and derivatives.",
        "Service level agreement monitoring.",
        "A strong bond with customers.",
        "",
    ],
)
def test_other_uses_of_the_word_are_not_a_bond(text: str) -> None:
    assert ind.pay_flags(None, text) == ()


def test_both_flags_come_together() -> None:
    base = {"min": 5000, "max": 8000, "unitOfWork": "MONTH", "currencyCode": "INR"}
    assert ind.pay_flags(base, "2 year service bond") == ("low_pay", "bond")


def test_the_fixture_flags() -> None:
    day = ind.indeed_item(_by_title("Dot Net Trainee - .net"))
    # 5,000-7,000 a day is not low pay; its text says "Bond Period: 1 Year (Mandatory)".
    assert day is not None and day.flags == ("bond",)
    assert (day.experience_min_years, day.experience_max_years) == (0, 1)
    assert day.location_raw == "Kochi, Kerala"
    month = ind.indeed_item(_by_title("Software Developer", "Platinum Hospitals Pvt Ltd."))
    assert month is not None and month.flags == ()


# --------------------------------------------------------------------------- contact data


def test_contact_fields_and_text_never_reach_a_draft() -> None:
    item = _item(
        description={
            "text": "Mail hr.desk@example.test or call 9000000002 / +91 90000 00003.\n"
            "Experience: 0-1 Years\nLocation: Pune, Maharashtra"
        },
        title="Backend Developer hr@example.test",
        recruiterName="A Recruiter",
        recruiter={"email": "r@example.test", "phone": "9000000004"},
        contactEmail="c@example.test",
        extractedEmails=["e@example.test"],
        extractedPhones=["9000000005"],
        employer={"name": "Acme 9000000006 Software", "ceoName": "A Person", "companyPageUrl": "https://in.indeed.com/cmp/Acme"},
        jobUrl="https://careers.acme-corp.test/apply?email=a@example.test&id=7",
    )
    drafts, rejected = ApifyIndeedSource().drafts_from_items(ind.INDEED_ACTOR, [item])
    assert rejected == 0 and len(drafts) == 1
    dumped = json.dumps(drafts[0].model_dump(mode="json"), ensure_ascii=False)
    for marker in ("example.test", "9000000", "A Recruiter", "A Person", "90000 00003"):
        assert marker not in dumped, marker
    assert not has_contact(drafts[0].description)
    assert drafts[0].url is not None and "email=" not in drafts[0].url


def test_a_hostile_description_is_bounded() -> None:
    import time

    started = time.perf_counter()
    draft = _draft(description={"text": "a." * 20_000 + "x" * 20_000})
    assert time.perf_counter() - started < 0.5
    assert len(draft.description) <= 2000


# --------------------------------------------------------------------------- the window


NOW = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("hours_ago", "same", "days"),
    [
        (23, True, 1),
        (23.9, True, 2),
        (24, True, 2),
        (25, True, 2),
        (47, True, 2),
        (49, True, 3),
        (3, True, 1),
        (24 * 6, True, 7),
        (24 * 13, True, 14),
        (24 * 40, True, 14),
        (23, False, 7),  # a changed search starts a week back
    ],
)
def test_the_window_reaches_the_last_succeeded_run(hours_ago: float, same: bool, days: int) -> None:
    last = NOW - timedelta(hours=hours_ago)
    assert personal.indeed_since(NOW, last, same) == NOW.date() - timedelta(days=days)


def test_without_an_earlier_run_the_window_is_a_week() -> None:
    assert personal.indeed_since(NOW, None, True) == NOW.date() - timedelta(days=7)
    assert ind.date_posted(personal.indeed_since(NOW, None, True), NOW.date()) == "7"


def test_the_buckets_a_daily_run_asks_for() -> None:
    """A daily run 23 h after the last asks for 1 day, one 25 h after asks for 3."""
    one = personal.indeed_since(NOW, NOW - timedelta(hours=23), True)
    three = personal.indeed_since(NOW, NOW - timedelta(hours=25), True)
    assert ind.date_posted(one, NOW.date()) == "1"
    assert ind.date_posted(three, NOW.date()) == "3"


def test_the_search_signature_ignores_case_and_spacing_but_not_the_search() -> None:
    base = {
        "role_titles": ["Backend  Developer", "Go Developer"],
        "locations": ["Pune"],
        "job_types": ["internship", "full_time"],
        "max_experience_years": ["1"],
    }
    same = {**base, "role_titles": ["backend developer", "GO DEVELOPER"], "job_types": ["full_time", "internship"]}
    assert personal.indeed_signature(base) == personal.indeed_signature(same)
    for change in (
        {"role_titles": ["Go Developer", "Backend Developer"]},
        {"role_titles": ["Backend Developer"]},
        {"locations": ["Delhi"]},
        {"job_types": ["internship"]},
        {"max_experience_years": ["3"]},
    ):
        assert personal.indeed_signature({**base, **change}) != personal.indeed_signature(base), change
    # the fourth title is not part of the search (only three are used)
    four = {**base, "role_titles": ["a", "b", "c", "d"]}
    assert personal.indeed_signature(four) == personal.indeed_signature({**four, "role_titles": ["a", "b", "c", "z"]})
    assert personal.indeed_signature(None) == personal.indeed_signature({})


def test_the_spec_costs() -> None:
    spec = personal.spec("indeed")
    assert spec.paid and spec.incremental
    assert spec.max_items == 100 and str(spec.max_charge_usd) == "0.05"
    assert float(spec.estimated_run_usd) == pytest.approx(0.011)
    assert float(spec.estimated_monthly_usd) == pytest.approx(0.33)
    assert spec.cadence == timedelta(hours=24) and spec.manual_cooldown == timedelta(hours=2)


# --------------------------------------------------------------------------- patch round (PR 46)


def test_a_posting_with_no_company_has_no_fingerprint() -> None:
    from app.modules.listings.fingerprint import fingerprint

    anonymous = _draft(employer={"name": None})
    assert anonymous.company_raw == "Company not shown"
    assert fingerprint(anonymous.company_raw, anonymous.title, anonymous.location_raw) is None
    named = _draft()
    assert fingerprint(named.company_raw, named.title, named.location_raw) is not None


@pytest.mark.parametrize(
    "text",
    [
        "We offer no service bond.",
        "There is no service agreement or bond.",
        "Without any bond or lock-in.",
        "No lock-in period.",
        "Your employment agreement is shared at the offer stage.",
        "We sign a service agreement with clients.",
        "Bond duration models for fixed income.",
        "Services agreement review and bond pricing.",
        "Nil bond.",
        "There is no bond and no bond period.",
    ],
)
def test_negated_or_unrelated_bond_words_are_not_flagged(text: str) -> None:
    assert ind.pay_flags(None, text) == ()


def test_the_real_bond_wording_is_still_flagged() -> None:
    assert ind.pay_flags(None, "Salary 3 LPA\nBond Period: 1 Year (Mandatory)") == ("bond",)
    assert ind.pay_flags(None, "No relocation. Service bond of 2 years.") == ("bond",)
    assert ind.pay_flags(None, "A lock-in period of 18 months applies.") == ("bond",)


@pytest.mark.parametrize(
    "job_url",
    [
        "https://acme.com/careers/apply/hr@acme.com/9876543210?ref=a",
        "https://acme.com/careers/apply/hr%40acme.com",
        "https://acme.com/jobs?contact=hr@acme.com",
    ],
)
def test_a_careers_link_with_contact_data_falls_back_to_the_indeed_page(job_url: str) -> None:
    draft = _draft(jobUrl=job_url)
    assert draft.url == "https://in.indeed.com/viewjob?jk=abc123def4567890"
    assert not has_contact(draft.url)


def test_a_careers_link_loses_its_userinfo_and_fragment() -> None:
    draft = _draft(jobUrl="https://hr%40acme.com:pw@acme.com/x")
    assert draft.url == "https://acme.com/x"
    draft = _draft(jobUrl="https://acme.com/careers#email=hr@acme.com")
    assert draft.url == "https://acme.com/careers"
    assert _draft(jobUrl="https://acme.com:8443/jobs/7?ref=a").url == "https://acme.com:8443/jobs/7?ref=a"
    for bad in ("https://acme.com:notaport/x", "https://[bad/x"):
        # An unparsable link falls back to the Indeed page (and never raises).
        assert _draft(jobUrl=bad).url == "https://in.indeed.com/viewjob?jk=abc123def4567890"


def test_an_absurd_pay_figure_is_not_a_pay_and_never_kills_the_run() -> None:
    huge = {"min": 10**400, "max": 10**400, "unitOfWork": "MONTH", "currencyCode": "INR"}
    assert ind.pay_text(huge) == "" and ind.monthly_top(huge) is None
    assert ind.pay_text({**huge, "min": 1e13, "max": 2e13}) == ""
    assert ind.pay_text({**huge, "min": float("inf"), "max": float("nan")}) == ""
    drafts, rejected = ind.indeed_drafts(
        [_item(baseSalary=huge), _item(key="ffffeeee11112222"), "junk", None]
    )
    assert len(drafts) == 2 and rejected == 2
    assert drafts[0].salary == "" and drafts[0].flags == ()


def test_one_item_that_raises_is_one_rejected_item() -> None:
    from app.adapters.apify.personal_sources import _mapped

    def boom(item: dict[str, Any]) -> Any:
        if item["n"] == 1:
            raise OverflowError("int too large to convert to float")
        return ind.indeed_item(_item(key=f"k{item['n']:015d}"))

    drafts, rejected = _mapped([{"n": 0}, {"n": 1}, {"n": 2}], boom)
    assert len(drafts) == 2 and rejected == 1


@pytest.mark.parametrize(
    ("body", "place"),
    [
        ("Location: Noida, hr@acme.com", "Noida"),
        ("Location: Call 9876543210 now", None),
        ("Location: USA, with India team support", None),
        ("Location: As per company requirement in India", None),
        ("Location: Pune. Apply now!", "Pune"),
        ("Location: Pune / Mumbai", "Pune, Mumbai"),
        ("Location: Remote, India", None),
    ],
)
def test_only_real_place_words_are_kept_from_the_text(body: str, place: str | None) -> None:
    assert ind.text_place(body) == place


def test_the_place_follows_the_text_then_the_city_then_the_codes() -> None:
    item = _item(
        location={"admin1Code": "UP", "admin3Code": "DEL", "city": "Noida"},
        description={"text": "No place here."},
    )
    assert ind.indeed_item(item).location_raw == "Noida"  # type: ignore[union-attr]
    junk = _item(
        location={"admin1Code": "KA", "admin3Code": "BLR", "city": ""},
        description={"text": "Location: As per company requirement in India"},
    )
    assert ind.indeed_item(junk).location_raw == "Bengaluru, Karnataka"  # type: ignore[union-attr]
    foreign = _item(
        location={"admin1Code": "KA", "admin3Code": "BLR", "city": ""},
        description={"text": "Location: USA, with India team support"},
    )
    assert ind.indeed_item(foreign).location_raw == "Bengaluru, Karnataka"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("text", "low", "high"),
    [
        ("Experience: Fresher (2024-2025 batch)", 0, 1),
        ("Experience: 2024-2025 batch\nExperience: 0-1 Years", 0, 1),
        ("Experience: Fresher\nExperience: 3-5 Years", 0, 1),
        ("Experience: 1-3 Years (Fresher welcome)", 1, 3),
        ("Experience: as required\nExperience: 6 months", 0, 1),
    ],
)
def test_a_first_experience_line_that_says_nothing_valid_is_not_the_end(
    text: str, low: int, high: int
) -> None:
    assert ind.parse_experience(text, "Dev", []) == (low, high)


def test_a_range_of_years_is_not_experience_when_nothing_else_says_so() -> None:
    assert ind.parse_experience("Experience: 2024-2025 batch", "Dev", []) == (None, None)


def test_yearly_ranges_use_lakh_and_crore_units() -> None:
    def year(low: float, high: float) -> str:
        return ind.pay_text({"min": low, "max": high, "unitOfWork": "YEAR", "currencyCode": "INR"})

    assert year(10_000_000, 15_000_000) == "₹1 - 1.5 crore a year"
    assert year(5_000_000, 15_000_000) == "₹50 lakh - ₹1.5 crore a year"
    assert year(10_000_000, 10_000_000) == "₹1 crore a year"
    assert year(240_000, 270_000) == "₹2.4 - 2.7 lakh a year"
    assert year(50_000, 120_000) == "₹50,000 - ₹1,20,000 a year"


def test_pay_is_rounded_half_up_in_the_text_and_in_the_low_pay_check() -> None:
    base = {"min": 5000, "max": 9999.5, "unitOfWork": "MONTH", "currencyCode": "INR"}
    assert ind.pay_text(base) == "₹5,000 - ₹10,000 a month"
    assert "low_pay" not in ind.pay_flags(base, "")  # shown as 10,000, so not low
    assert "low_pay" in ind.pay_flags({**base, "max": 9999.4}, "")
    assert ind.pay_text({**base, "max": 2.5, "min": 0.5}) == "₹1 - ₹3 a month"


def test_a_repost_is_dropped_when_its_original_is_in_the_same_dataset() -> None:
    original = _item(key="aaaa111122223333")
    repost = _item(key="bbbb111122223333", isRepost=True)
    other = _item(key="cccc111122223333", isRepost=True, title="Data Engineer")
    drafts, rejected = ind.indeed_drafts([repost, original, other])
    assert sorted(d.source_job_id for d in drafts) == ["aaaa111122223333", "cccc111122223333"]
    assert rejected == 1  # a repost with no original in the dataset is kept: no link to follow
    only, rejected = ind.indeed_drafts([repost])
    assert len(only) == 1 and rejected == 0


def test_the_wide_window_size_and_what_it_costs() -> None:
    spec = personal.spec("indeed")
    assert spec.max_items == 100 and ind.INDEED_MAX_RESULTS == personal.INDEED_WIDE_ITEMS == 300
    assert str(spec.estimate_for(300)) == "0.0310"  # under the run's USD 0.05 cap
    assert spec.estimate_for(300) < spec.max_charge_usd
    assert spec.affordable_items(300, spec.max_charge_usd) == 300
    # A Student whose per-run cap is lower gets what it pays for, never less than the usual run.
    from decimal import Decimal

    assert spec.affordable_items(300, Decimal("0.02")) == 190
    assert spec.affordable_items(300, Decimal("0.005")) == 100


def test_indeed_dedupes_at_the_lowest_rank_and_never_over_an_ats_or_aggregator_copy() -> None:
    from app.modules.listings import fingerprint as fp

    assert fp.precedence("indeed") == fp.precedence("linkedin") == fp.LINKEDIN_PRECEDENCE == 1
    assert fp.precedence("indeed") < fp.precedence("remoteok") < fp.precedence("greenhouse")  # type: ignore[operator]
    draft = _draft()
    key = fp.fingerprint(draft.company_raw, draft.title, draft.location_raw)
    assert key is not None
    # The same company, title and city from LinkedIn is the same key: one card.
    assert key == fp.fingerprint("Acme Software", "Backend Developer", "Hyderabad, Telangana")


def test_the_estimates_stay_for_the_usual_run() -> None:
    spec = personal.spec("indeed")
    assert str(spec.estimated_run_usd) == "0.0110" and str(spec.estimated_monthly_usd) == "0.33"
