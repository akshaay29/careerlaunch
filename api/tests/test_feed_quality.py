"""spec-feed-quality, pure parts: city aliases, internship from the title, the algo-3 Match
Score (short skill lists, level fit), the provisional feed's duplicate collapse, and resume
text clean-up. No database."""

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.core import skills as core_skills
from app.modules.listings import jobtype, places
from app.modules.listings import service as listings_service
from app.modules.listings.fingerprint import fingerprint, location_bucket
from app.modules.matching import scoring
from app.modules.matching import service as matching_service
from app.modules.matching.schemas import ScoreAdjustment, ScoreBreakdown
from app.modules.matching.scoring import ScoringListing, ScoringProfile, score
from app.modules.matching.weights import ALGO_VERSION, current_weights
from app.modules.profile.extraction import clean_text, interpret, split_sections, tidy_entries

# --------------------------------------------------------------------------- 1. city aliases


@pytest.mark.parametrize(
    ("term", "expected"),
    [
        ("Bengaluru", ("bangalore", "bengaluru")),
        ("bangalore", ("bangalore", "bengaluru")),
        ("Bengaluru, India", ("bangalore", "bengaluru")),
        ("Gurgaon", ("gurugram", "gurgaon")),
        # Mumbai includes its satellites (Thane, Navi Mumbai).
        ("Bombay", ("navi mumbai", "bombay", "mumbai", "thane")),
        ("Madras", ("chennai", "madras")),
        ("Calcutta", ("calcutta", "kolkata")),
        ("Secunderabad", ("secunderabad", "hyderabad")),
        ("New Delhi", ("delhi ncr", "new delhi", "delhi", "ncr")),
        ("NCR", ("delhi ncr", "new delhi", "delhi", "ncr")),
        ("Greater Noida", ("greater noida", "noida")),
        ("Trivandrum", ("thiruvananthapuram", "trivandrum")),
        ("Cochin", ("cochin", "kochi")),
        ("Mysore", ("mysore", "mysuru")),
        ("Baroda", ("vadodara", "baroda")),
        ("Pondicherry", ("pondicherry", "puducherry")),
        # A satellite matches only itself.
        ("Thane", ("thane",)),
        ("Navi Mumbai", ("navi mumbai",)),
        # Not a city (or only part of one): no expansion.
        ("Beng", ()),
        ("Remote", ()),
        ("India", ()),
        ("Bangaloreans", ()),
    ],
)
def test_city_aliases(term: str, expected: tuple[str, ...]) -> None:
    assert places.city_aliases(term) == expected


def test_city_aliases_of_two_cities_and_odd_spacing() -> None:
    assert places.city_aliases("Pune or  new delhi") == (
        "delhi ncr", "new delhi", "delhi", "pune", "ncr",
    )


def test_alias_regex_is_word_bounded() -> None:
    pattern = places.alias_regex(places.city_aliases("Delhi"))
    assert pattern.search("New Delhi, Delhi, India")
    assert pattern.search("Delhi  NCR")
    assert pattern.search("NCR")
    assert not pattern.search("Incredible place")  # "ncr" inside a word
    assert not pattern.search("Gurugram, Haryana")
    assert places.alias_sql_regex(("delhi ncr", "ncr")) == r"\m(?:delhi[[:space:]]+ncr|ncr)\M"


def test_the_fingerprint_reads_puducherry_as_a_city() -> None:
    assert location_bucket("Pondicherry, India") == "puducherry"
    assert location_bucket("Puducherry") == "puducherry"
    assert fingerprint("Acme", "SDE", "Bangalore") == fingerprint("Acme", "SDE", "Bengaluru")


@pytest.mark.parametrize(
    ("location", "term", "expected"),
    [
        ("bangalore, India", "Bengaluru", True),
        ("Bengaluru, Karnataka, India", "Bangalore", True),
        ("Bengaluru", "Beng", True),  # the plain substring still works
        ("Gurugram, Haryana", "Gurgaon", True),
        ("Mumbai", "Bombay", True),
        ("Thane, Maharashtra", "Mumbai", True),
        ("Mumbai", "Thane", False),
        ("Pune", "Bengaluru", False),
        ("Noida", "Delhi", False),
        (None, "Bengaluru", False),
    ],
)
def test_location_matches(location: str | None, term: str, expected: bool) -> None:
    assert matching_service.location_matches(location, term) is expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("backend", "backend:*"),
        ("backend bangalore", "backend:* & (bangalore:* | bengaluru:*)"),
        # Multi-word spellings are phrases of prefixes; "new delhi" is read as one city.
        (
            "new delhi sde",
            "((delhi:* <-> ncr:*) | (new:* <-> delhi:*) | delhi:* | ncr:*) & sde:*",
        ),
        ("thane", "thane:*"),
    ],
)
def test_search_tsquery_expands_city_tokens(query: str, expected: str) -> None:
    assert listings_service.search_tsquery(listings_service.search_tokens(query)) == expected


# --------------------------------------------------------------------------- 3. internship


@pytest.mark.parametrize(
    ("title", "job_type", "expected"),
    [
        ("Software Engineer Intern", None, "internship"),
        ("Software Engineer Intern", "full_time", "internship"),
        ("Intern - Software Development Associate", "full_time", "internship"),
        ("Full Stack Development Internship in Gurgaon", None, "internship"),
        ("Summer Analyst 2027", None, "internship"),
        ("SDE Interns (6 months)", None, "internship"),
        ("Business Development Interns, DevOps Intern (AWS)", None, "internship"),
        ("Industrial Training - Embedded", "full_time", "internship"),
        # Weak terms fill a missing type only.
        ("Apprentice - Engineer", None, "internship"),
        ("Apprentice - Engineer", "full_time", "full_time"),
        ("Graduate Trainee Engineer", None, "internship"),
        ("Graduate Trainee Engineer", "full_time", "full_time"),
        # Word-bounded; staff roles; other types kept.
        ("Internal Tools Engineer", None, None),
        ("International Sales Engineer", "full_time", "full_time"),
        ("Head of Interns", None, None),
        ("Intern Recruiter", "full_time", "full_time"),
        ("Internship Program Manager", None, None),
        ("Software Engineer", None, None),
        ("Software Engineer Intern", "part_time", "part_time"),
        ("Software Engineer Intern", "contract", "contract"),
        ("Backend Engineer", "internship", "internship"),
    ],
)
def test_infer_job_type(title: str, job_type: str | None, expected: str | None) -> None:
    assert jobtype.infer_job_type(title, job_type) == expected


# --------------------------------------------------------------------------- 2. Match Score

W = current_weights()


def _profile(**overrides: object) -> ScoringProfile:
    values: dict = {
        "skills": frozenset({"python", "sql"}),
        "vocab_version": core_skills.VOCAB_VERSION,
        "role_titles": (),
    }
    values.update(overrides)
    return ScoringProfile(**values)


def _listing(skill_ids: set[str], **overrides: object) -> ScoringListing:
    values: dict = {
        "title": "Engineer",
        "skills": frozenset(skill_ids),
        "vocab_version": core_skills.VOCAB_VERSION,
        "lexemes": frozenset(),
    }
    values.update(overrides)
    return ScoringListing(**values)


def _skills_component(breakdown: ScoreBreakdown):  # noqa: ANN202
    return next(c for c in breakdown.components if c.name == "skills")


def test_algo_version_is_3() -> None:
    assert ALGO_VERSION == 3


@pytest.mark.parametrize(
    ("matched", "listed", "expected"),
    [(2, 2, 4 / 6), (1, 1, 3 / 5), (8, 10, 10 / 14), (15, 24, 17 / 28), (3, 10, 0.3),
     (0, 2, 0.0), (1, 2, 0.5), (0, 0, 0.0)],
)
def test_skill_evidence_ratio(matched: int, listed: int, expected: float) -> None:
    assert scoring.skill_evidence_ratio(matched, listed) == pytest.approx(expected)


def test_two_of_two_counts_less_than_eight_of_ten() -> None:
    profile = _profile(skills=frozenset(core_skills.sorted_ids(
        ["python", "sql", "docker", "git", "linux", "aws", "react", "java"]
    )))
    two = _listing({"python", "sql"})
    ten_ids = [*profile.skills, "go", "rust"]
    ten = _listing(set(core_skills.sorted_ids(ten_ids)))
    _, small = score(profile, two, W)
    _, large = score(profile, ten, W)
    assert len(large.matched_skills) == 8 and len(large.missing_skills) == 2
    small_skills, large_skills = _skills_component(small), _skills_component(large)
    assert small_skills.points < large_skills.points
    # 2 of 2: 67 % of 70 = 47, not 70; explained by undamped_points.
    assert small_skills.points == 47 and small_skills.undamped_points == 70
    assert large_skills.points == 50 and large_skills.undamped_points == 56


def test_a_low_ratio_is_never_raised() -> None:
    _, breakdown = score(
        _profile(), _listing({"python", "go", "rust", "java", "kotlin", "scala"}), W
    )
    component = _skills_component(breakdown)
    assert component.points == 12 and component.undamped_points is None  # 1 / 6 of 70


def test_level_fit_for_a_fresher_bucket() -> None:
    fresher = _profile(experience_max_years=0)
    value, breakdown = score(fresher, _listing({"python"}, experience_min_years=0), W)
    base, _ = score(_profile(), _listing({"python"}, experience_min_years=0), W)
    assert value == base + scoring.LEVEL_FIT_BONUS
    (bonus,) = breakdown.adjustments
    assert bonus.name == "level_fit" and bonus.points == 10
    assert (bonus.listing_min_years, bonus.student_max_years) == (0, 0)
    assert not bonus.inferred and not bonus.internship
    assert breakdown.total == value


def test_level_fit_within_a_wider_bucket_and_the_penalty_above_it() -> None:
    upto1 = _profile(experience_max_years=1)
    _, fits = score(upto1, _listing({"python"}, experience_min_years=1), W)
    assert [a.name for a in fits.adjustments] == ["level_fit"]
    _, over = score(upto1, _listing({"python"}, experience_min_years=3), W)
    assert [(a.name, a.points) for a in over.adjustments] == [("experience", -10)]


def test_an_unstated_listing_is_neutral_unless_it_is_an_internship() -> None:
    fresher = _profile(experience_max_years=0)
    _, unstated = score(fresher, _listing({"python"}, job_type="full_time"), W)
    assert unstated.adjustments == []
    _, intern = score(fresher, _listing({"python"}, job_type="internship"), W)
    (bonus,) = intern.adjustments
    assert bonus.name == "level_fit" and bonus.internship and bonus.listing_min_years is None
    # A stated minimum wins over the type: an internship asking for 2 years does not fit.
    _, senior_intern = score(
        fresher, _listing({"python"}, job_type="internship", experience_min_years=2), W
    )
    assert [a.name for a in senior_intern.adjustments] == ["experience"]


def test_no_bucket_no_level_fit() -> None:
    _, breakdown = score(_profile(), _listing({"python"}, experience_min_years=0), W)
    assert breakdown.adjustments == []


def test_an_inferred_bucket_gives_the_bonus_but_never_a_penalty() -> None:
    inferred = _profile(inferred_level_years=0)
    _, fits = score(inferred, _listing({"python"}, experience_min_years=0), W)
    (bonus,) = fits.adjustments
    assert bonus.name == "level_fit" and bonus.inferred
    _, over = score(inferred, _listing({"python"}, experience_min_years=5), W)
    assert over.adjustments == []
    # An explicit bucket wins over the inferred one.
    _, explicit = score(
        _profile(experience_max_years=2, inferred_level_years=0),
        _listing({"python"}, experience_min_years=2),
        W,
    )
    assert not explicit.adjustments[0].inferred


def test_the_bonus_is_capped_at_100() -> None:
    profile = _profile(role_titles=("Engineer",), experience_max_years=0)
    listing = _listing({"python", "sql"}, experience_min_years=0, lexemes=frozenset(
        {"engin", "python", "sql"}
    ))
    value, breakdown = score(profile, listing, W)
    assert value <= 100 and breakdown.total == value


def test_only_level_fit_may_add_points() -> None:
    with pytest.raises(ValueError, match="only a level_fit"):
        ScoreAdjustment(name="experience", points=5)
    assert ScoreAdjustment(name="level_fit", points=10).points == 10


def test_an_algo_2_breakdown_still_validates() -> None:
    old = {
        "algo_version": 2, "weights_version": 1, "vocab_version": "v",
        "matched_skills": [], "missing_skills": [],
        "components": [{"name": "skills", "points": 50, "max_points": 70},
                       {"name": "text", "points": 10, "max_points": 30}],
        "adjustments": [{"name": "experience", "points": -10, "listing_min_years": 3,
                         "student_max_years": 1}],
    }
    breakdown = ScoreBreakdown.model_validate(old)
    assert breakdown.total == 50
    assert matching_service._stored_breakdown(50, old) is not None


@pytest.mark.parametrize(
    ("experience", "batch_year", "today", "expected"),
    [
        (None, 2027, date(2026, 12, 15), 0),  # still studying
        (None, 2026, date(2026, 12, 15), 0),  # graduates this year
        (None, 2025, date(2026, 12, 15), 0),  # graduated last year
        (None, 2024, date(2026, 12, 15), None),
        (None, None, date(2026, 12, 15), None),
        (2, 2027, date(2026, 12, 15), None),  # an explicit bucket: nothing inferred
    ],
)
def test_inferred_level_years(
    experience: int | None, batch_year: int | None, today: date, expected: int | None
) -> None:
    prefs = SimpleNamespace(experience_max_years=experience, batch_year=batch_year)
    assert matching_service.inferred_level_years(prefs, today) == expected  # type: ignore[arg-type]


def test_build_profile_carries_the_inferred_bucket() -> None:
    prefs = SimpleNamespace(
        role_titles=["Backend"], experience_max_years=None, batch_year=2027, batch_filter=False
    )
    profile = matching_service.build_profile(None, prefs, today=date(2026, 12, 15))  # type: ignore[arg-type]
    assert profile.inferred_level_years == 0 and profile.experience_max_years is None
    assert matching_service.build_profile(None, None).inferred_level_years is None


# --------------------------------------------------------------------------- 4. collapse


def _item(fp: str | None, *, source: str = "smartrecruiters", pin: int = 0,
          seen: int = 0) -> listings_service.BrowseItem:
    listing = SimpleNamespace(
        id=uuid.uuid7(), fingerprint=fp, source=source, pin_count=pin,
        first_seen_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(days=seen),
    )
    return listings_service.BrowseItem(listing, "label")  # type: ignore[arg-type]


def test_collapse_keeps_one_copy_per_fingerprint() -> None:
    a, b, c = _item("bosch|adas|bengaluru"), _item("bosch|adas|bengaluru", seen=1), _item(
        "bosch|adas|bengaluru", seen=2
    )
    pune = _item("bosch|adas|pune")
    none = _item(None)
    scored = {i.listing.id: 16 for i in (a, b, c, pune, none)}
    kept = matching_service.collapse_duplicates([a, b, c, pune, none], scored, min_score=None)
    # The newest copy of the Bengaluru group, the Pune one and the one with no fingerprint.
    assert kept == [c, pune, none]


def test_collapse_prefers_pin_then_precedence_then_score() -> None:
    linkedin = _item("x|y|z", source="linkedin", seen=5)
    ats = _item("x|y|z", source="greenhouse")
    scored = {linkedin.listing.id: 90, ats.listing.id: 60}
    assert matching_service.collapse_duplicates(
        [linkedin, ats], scored, min_score=None
    ) == [ats]
    # Below the threshold the better copy is not shown, so it does not hide the other.
    assert linkedin in matching_service.collapse_duplicates([linkedin, ats], scored, min_score=70)
    pinned = _item("x|y|z", source="linkedin", pin=1)
    scored[pinned.listing.id] = 10
    kept = matching_service.collapse_duplicates([linkedin, ats, pinned], scored, min_score=None)
    # A pinned copy always shows; it also outranks the rest.
    assert kept == [pinned]


def test_collapse_never_hides_a_pinned_copy() -> None:
    first, second = _item("k", pin=1), _item("k", pin=2, seen=1)
    scored = {first.listing.id: 50, second.listing.id: 50}
    assert matching_service.collapse_duplicates([first, second], scored, min_score=None) == [
        first, second,
    ]


def test_collapse_with_shown_at_hides_copies_of_a_shown_job() -> None:
    high, low = _item("k", source="linkedin"), _item("k", source="greenhouse")
    scored = {high.listing.id: 80, low.listing.id: 50}
    kept = matching_service.collapse_duplicates([high, low], scored, min_score=None, shown_at=70)
    assert low not in kept


# --------------------------------------------------------------------------- 5. resume text


def test_clean_text_strips_cid_codes_and_odd_whitespace() -> None:
    text = "(cid:136) Built APIs in Django(cid:12)\nDSA,DBMS,OS​ and 1,000 users"
    assert clean_text(text) == "• Built APIs in Django\nDSA, DBMS, OS and 1,000 users"


def test_entries_rejoin_lines_split_mid_sentence() -> None:
    text = (
        "Experience\n"
        "Software Intern, Acme (2024)\n"
        "(cid:136) Built a REST API using Django and\n"
        "PostgreSQL for the billing team\n"
        "(cid:136) Cut build times by 40% with\n"
        "caching\n"
        "\n"
        "Data Analyst Intern, Beta (2023)\n"
    )
    sections = split_sections(clean_text(text))
    assert sections["experience"] == [
        "Software Intern, Acme (2024)\n"
        "• Built a REST API using Django and PostgreSQL for the billing team\n"
        "• Cut build times by 40% with caching",
        "Data Analyst Intern, Beta (2023)",
    ]


def test_interpret_returns_clean_entries() -> None:
    text = (
        "Education\nB.Tech in Computer Science,\nXYZ Institute of Technology (2027)\n"
        "Courses: DataStructures,Algorithms,DBMS\n\nSkills\nPython\n" + "x " * 40
    )
    result = interpret(text)
    assert result.education == [
        "B.Tech in Computer Science, XYZ Institute of Technology (2027)\n"
        "Courses: DataStructures, Algorithms, DBMS"
    ]


def test_tidy_entries_fixes_stored_entries() -> None:
    stored = [
        "(cid:136) Built a REST API using Django and",
        "PostgreSQL for billing",
        "the rest of a sentence",
        "Data Analyst Intern",
        "   ",
        "​",
    ]
    assert tidy_entries(stored) == [
        "• Built a REST API using Django and PostgreSQL for billing the rest of a sentence",
        "Data Analyst Intern",
    ]
    assert tidy_entries(["A" * 400]) == ["A" * 300]
