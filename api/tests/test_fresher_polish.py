"""spec-fresher-polish, pure parts: seniority markers, the algo-4 penalties, contract job
types, city aliases in the same-Source duplicate rule, and Lever-style bullets. No database."""

from datetime import UTC, date, datetime

import pytest

from app.core import skills as core_skills
from app.modules.listings import dedupe, jobtype
from app.modules.listings.description import normalise
from app.modules.listings import relevance
from app.modules.listings.relevance import senior_marker
from app.modules.matching.scoring import (
    OLD_POSTING_DAYS,
    ScoringListing,
    ScoringProfile,
    age_days,
    score,
)
from app.modules.matching.weights import current_weights

W = current_weights()


@pytest.mark.parametrize(
    ("title", "company", "marker"),
    [
        ("Senior AI/LLM Engineer", "Kake", "Senior"),
        ("AI Lead Developer", "Continental", "Lead"),
        ("Sr. Backend Developer", "", "Sr"),
        ("Staff Software Engineer", "", "Staff"),
        ("Principal Engineer", "", "Principal"),
        ("Engineering Manager", "", "Manager"),
        ("Head of Data", "", "Head"),
        ("Director, Platform", "", "Director"),
        ("Solutions Architect", "", "Architect"),
        ("VP Engineering", "", "VP"),
        ("Software Engineer II", "", "II"),
        ("SDE III", "", "III"),
        ("Software Engineer L4", "", "L4"),
        ("Software Engineer, L3", "", None),
        ("SDE 1", "", None),
        ("Web 3.0 Developer", "", None),
        ("Team Lead Intern", "", None),
        ("Lead Trainee", "", None),
        ("Product Manager Intern", "", None),
        ("Data Analyst Intern 4", "", None),
        ("SDE Intern II", "", None),
        ("Associate Engineer", "Senior Living Co.", None),
        ("Engineer at LeadSquared", "LeadSquared", None),
        ("Applied AI Engineer", "OpenAI", None),
        ("Graduate Engineer Trainee", "", None),
        ("Senior Software Engineer Intern", "", "Senior"),
        ("Associate, Senior Living Co.", "Senior Living Co.", None),
        ("Lead Engineer, LeadSquared", "LeadSquared", "Lead"),
        ("Staff Engineer", "Staff", "Staff"),
        ("Software Engineer 2", "", "2"),
        ("SDE-2", "", "2"),
        ("SDE - II", "", "II"),
        ("Backend Engineer II (Bangalore)", "", "II"),
        ("Backend Developer 5", "", "5"),
    ],
)
def test_senior_marker(title: str, company: str, marker: str | None) -> None:
    assert senior_marker(title, company) == marker


# A bare number is a level only after a role noun or at the end of the title.
NOT_A_LEVEL = [
    "Software Engineer (0-2 years)",
    "React Developer (2+ years)",
    "Associate Software Engineer (1-3 Yrs)",
    "Fresher - 3 openings",
    "Fresher - 2 positions",
    "Data Analyst - Shift 2",
    "Web 3 Developer",
    "Software Engineer, Tier 2 support",
    "Software Engineer | Python 3",
    "Engineer, Unity 5",
    "Junior Developer (C++ / C# 5)",
    "Software Engineer, Payments II Team",
    "Class V teacher",
    "Associate - Head Office",
    "Software Engineer Intern - Senior Year",
    "Data Engineer Intern - Final Year",
]


@pytest.mark.parametrize("title", NOT_A_LEVEL)
def test_numbers_that_are_not_levels(title: str) -> None:
    assert senior_marker(title, "") is None
    assert relevance.is_too_senior(title) is False  # ingest shares the rule


def _profile(**overrides: object) -> ScoringProfile:
    values: dict = {
        "skills": frozenset({"python", "sql"}),
        "vocab_version": core_skills.VOCAB_VERSION,
        "role_titles": ("Software Engineer",),
    }
    values.update(overrides)
    return ScoringProfile(**values)


def _listing(title: str = "Software Engineer", **overrides: object) -> ScoringListing:
    values: dict = {
        "title": title,
        "skills": frozenset({"python", "sql"}),
        "vocab_version": core_skills.VOCAB_VERSION,
        "lexemes": frozenset(),
        "experience_min_years": 0,
    }
    values.update(overrides)
    return ScoringListing(**values)


def _names(listing: ScoringListing, profile: ScoringProfile) -> list[tuple[str, int]]:
    value, breakdown = score(profile, listing, W)
    assert breakdown.total == value
    return [(a.name, a.points) for a in breakdown.adjustments]


def test_seniority_costs_a_fresher_15_and_names_the_marker() -> None:
    value, breakdown = score(_profile(experience_max_years=0), _listing("Senior Engineer"), W)
    seniority = next(a for a in breakdown.adjustments if a.name == "seniority")
    assert seniority.points == -15 and seniority.title_marker == "Senior"
    assert breakdown.total == value


def test_seniority_applies_to_an_inferred_fresher_but_not_to_a_wider_bucket() -> None:
    inferred = _profile(inferred_level_years=0)
    assert ("seniority", -15) in _names(_listing("Senior Engineer"), inferred)
    assert all(n != "seniority" for n, _ in _names(_listing("Senior Engineer"), _profile()))
    two = _profile(experience_max_years=2)
    assert all(n != "seniority" for n, _ in _names(_listing("Senior Engineer"), two))


def test_unstated_experience_costs_5_only_with_a_fresher_preference() -> None:
    unstated = _listing(experience_min_years=None, job_type="full_time")
    assert ("unstated_experience", -5) in _names(unstated, _profile(experience_max_years=1))
    # An inferred bucket never penalises; an internship fits (level fit) instead.
    assert _names(unstated, _profile(inferred_level_years=0)) == []
    intern = _listing(experience_min_years=None, job_type="internship")
    assert [n for n, _ in _names(intern, _profile(experience_max_years=0))] == ["level_fit"]


def test_old_posting_costs_10_after_90_days_in_india() -> None:
    today = date(2026, 12, 16)
    # 23:00 UTC on 16 Sep is 17 Sep in India: 90 days, not old yet.
    boundary = _listing(age_basis=datetime(2026, 9, 16, 23, 0, tzinfo=UTC))
    assert age_days(boundary, today) == OLD_POSTING_DAYS
    assert all(n != "old_posting" for n, _ in _names(boundary, _profile(today=today)))
    old = _listing(age_basis=datetime(2019, 10, 1, tzinfo=UTC))
    value, breakdown = score(_profile(today=today), old, W)
    (penalty,) = [a for a in breakdown.adjustments if a.name == "old_posting"]
    assert penalty.points == -10 and penalty.age_days is not None and penalty.age_days > 2000
    # No today (an old caller): no age penalty.
    assert all(n != "old_posting" for n, _ in _names(old, _profile()))


@pytest.mark.parametrize(
    ("skills", "base", "expected"),
    [
        # Room for all three in full.
        ({"python"}, 53, [("seniority", -15), ("unstated_experience", -5), ("old_posting", -10)]),
        # The last one is cut to what is left.
        ({"python", "java", "go", "rust"}, 29,
         [("seniority", -15), ("unstated_experience", -5), ("old_posting", -9)]),
        # Nothing left after the first: no zero-point lines.
        ({"java"}, 11, [("seniority", -11)]),
    ],
)  # fmt: skip
def test_penalties_are_cut_to_what_is_left(
    skills: set[str], base: int, expected: list[tuple[str, int]]
) -> None:
    listing = _listing(
        "Senior Software Engineer",
        skills=frozenset(skills),
        experience_min_years=None,
        age_basis=datetime(2019, 1, 1, tzinfo=UTC),
    )
    profile = _profile(experience_max_years=0, today=date(2026, 12, 16))
    value, breakdown = score(profile, listing, W)
    assert sum(c.points for c in breakdown.components) == base
    assert [(a.name, a.points) for a in breakdown.adjustments] == expected
    assert value == breakdown.total == max(0, base + sum(p for _, p in expected))


@pytest.mark.parametrize(
    ("title", "given", "expected"),
    [
        ("Marketing Engineer Contractor", "internship", "contract"),
        ("Software Engineer (Contract)", None, "contract"),
        ("Contractual Data Analyst", "full_time", "contract"),
        ("Smart Contract Developer", None, None),
        ("Smart Contracts Engineer", "full_time", "full_time"),
        ("Software Engineer Intern", None, "internship"),
        ("Apprentice", None, None),
        ("Intern - 6 month contract", None, "internship"),
        ("Software Engineer Intern (Contract)", "contract", "internship"),
        ("Contract Management Analyst", "full_time", "full_time"),
        ("Analyst - Contract Management", None, None),
        ("Data Engineer - Contract", "full_time", "contract"),
        ("Software Engineer, Contract", None, "contract"),
        ("Engineer | Contract (6 months)", None, "contract"),
        ("Software Engineer (6 month contract)", None, "contract"),
        ("Contract to Hire - Java Developer", None, "contract"),
        ("Java Developer, Contract role", None, "contract"),
        ("Contracts Engineer", None, None),
    ],
)
def test_contract_titles(title: str, given: str | None, expected: str | None) -> None:
    assert jobtype.infer_job_type(title, given) == expected


def test_contract_counts_as_full_time_in_filters() -> None:
    assert jobtype.with_contract(["full_time"]) == ["full_time", "contract"]
    assert jobtype.with_contract(["internship"]) == ["internship"]
    assert jobtype.with_contract(["internship", "full_time", "full_time"]) == [
        "internship", "full_time", "contract",
    ]
    assert jobtype.with_contract([]) == []


def test_a_manual_listing_keeps_its_type() -> None:
    assert jobtype.infer_for_source("manual", "Contractor", "full_time") == "full_time"


def test_city_aliases_are_one_place_for_the_same_source_rule() -> None:
    key = "bosch|devops ci cd engineer|bengaluru"
    assert dedupe.location_key("bangalore, India") == dedupe.location_key("Bengaluru, India")
    assert dedupe.same_posting(
        "smartrecruiters", key, "bangalore, India", "smartrecruiters", key, "bengaluru, India"
    )
    assert dedupe.location_key("New Delhi") == "delhi"
    assert dedupe.location_key("Bangalore Bangalore") == "bengaluru bengaluru"
    assert dedupe.location_key("Bangalore, Bombay") == "bengaluru mumbai"
    # Satellite towns and Secunderabad are separate places.
    assert dedupe.location_key("Thane") == "thane"
    assert dedupe.location_key("Secunderabad") == "secunderabad"
    # Whole words only.
    assert dedupe.location_key("Bangaloreans Hub") == "bangaloreans hub"


def test_lever_dot_and_nested_o_markers_are_bullets() -> None:
    text = normalise("Role\n. Implement SaaS connectors\no Nested item\n... and more")
    assert text.split("\n") == [
        "Role",
        "• Implement SaaS connectors",
        "• Nested item",
        "... and more",
    ]


def test_resume_entries_are_cut_at_a_word_boundary() -> None:
    from app.modules.profile.extraction import MAX_ENTRY_CHARS, bounded_entry, tidy_entries

    long = "Developed a React dashboard for type-safe billing tools " * 10
    (entry,) = tidy_entries([long])
    assert len(entry) <= MAX_ENTRY_CHARS and entry.endswith("…")
    assert entry[:-1].split()[-1] in long.split()
    # An entry an older release cut mid-word at exactly 300 characters is re-cut on read.
    stored = long[:MAX_ENTRY_CHARS]
    assert not stored.endswith((" ", "."))
    fixed = bounded_entry(stored)
    assert fixed.endswith("…") and fixed[:-1].split()[-1] in long.split()
    assert bounded_entry(fixed) == fixed
    # A full sentence of exactly 300 characters stays.
    sentence = "x" * (MAX_ENTRY_CHARS - 1) + "."
    assert bounded_entry(sentence) == sentence
