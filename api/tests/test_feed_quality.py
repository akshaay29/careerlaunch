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
        # A bare "NCR" is never added (it also names Gurugram and Noida jobs) ...
        ("New Delhi", ("delhi ncr", "new delhi", "delhi")),
        # ... unless the term is "NCR" itself.
        ("NCR", ("delhi ncr", "new delhi", "delhi", "ncr")),
        ("Noida", ("greater noida", "noida")),
        ("Trivandrum", ("thiruvananthapuram", "trivandrum")),
        ("Cochin", ("cochin", "kochi")),
        ("Mysore", ("mysore", "mysuru")),
        ("Baroda", ("vadodara", "baroda")),
        ("Pondicherry", ("pondicherry", "puducherry")),
        # A satellite matches only itself.
        ("Thane", ("thane",)),
        ("Navi Mumbai", ("navi mumbai",)),
        ("Greater Noida", ("greater noida",)),
        # Accents folded; "_" is a boundary.
        ("Bengalūru", ("bangalore", "bengaluru")),
        ("bengaluru_office", ("bangalore", "bengaluru")),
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
        "delhi ncr", "new delhi", "delhi", "pune",
    )


def test_alias_regex_is_word_bounded() -> None:
    pattern = places.alias_regex(places.city_aliases("Delhi"))
    assert pattern.search("New Delhi, Delhi, India")
    assert pattern.search("Delhi  NCR")
    assert pattern.search("delhi_ncr_office")  # "_" is a boundary
    assert not pattern.search("NCR")  # never added by expansion
    assert not pattern.search("Gurugram, Haryana")
    assert not places.alias_regex(("ncr",)).search("Incredible place")  # inside a word
    assert places.alias_sql_regex(("delhi ncr", "ncr")) == (
        r"(^|[^[:alnum:]])(?:delhi[[:space:]]+ncr|ncr)($|[^[:alnum:]])"
    )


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
        ("Greater Noida", "Noida", True),
        ("Noida", "Greater Noida", False),
        ("Bengaluru_Office", "Bangalore", True),
        ("Bengalūru", "Bangalore", True),
        ("Gurugram, NCR", "Delhi", False),
        (None, "Bengaluru", False),
    ],
)
def test_location_matches(location: str | None, term: str, expected: bool) -> None:
    assert matching_service.location_matches(location, term) is expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("backend", "backend:*"),
        # A city's spellings match the title and company only (weights A, B), never the
        # description; the location is matched apart (search_plan).
        ("backend bangalore", "backend:* & (bangalore:*AB | bengaluru:*AB)"),
        # Multi-word spellings are phrases of prefixes; "new delhi" is read as one city.
        (
            "new delhi sde",
            "sde:* & ((delhi:*AB <-> ncr:*AB) | (new:*AB <-> delhi:*AB) | delhi:*AB)",
        ),
        ("thane", "thane:*AB"),
    ],
)
def test_search_tsquery_expands_city_tokens(query: str, expected: str) -> None:
    assert listings_service.search_tsquery(listings_service.search_tokens(query)) == expected


def test_search_plan_splits_words_cities_and_phrases() -> None:
    plan = listings_service.search_plan(["backend", "bengaluru"])
    assert plan.words == "backend:*"
    assert plan.cities == ((("bangalore", "bengaluru"), "(bangalore:*AB | bengaluru:*AB)"),)
    # The typed spelling first, then each other spelling: the trigram leg sees all of them.
    assert plan.phrases == ("backend bengaluru", "backend bangalore")
    other = listings_service.search_plan(["backend", "bangalore"])
    assert set(other.phrases) == set(plan.phrases) and other.cities == plan.cities
    only_city = listings_service.search_plan(["pune"])
    assert only_city.words == "" and only_city.tsquery == "pune:*AB"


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
        # Trainee and apprentice roles are usually permanent full-time jobs in India.
        ("Apprentice - Engineer", None, None),
        ("Apprentice - Engineer", "full_time", "full_time"),
        ("Graduate Trainee Engineer", None, None),
        ("Management Trainee", None, None),
        ("GET - Mechanical", None, None),
        ("MT - Sales", None, None),
        ("Trainee Software Engineer", "full_time", "full_time"),
        # Negated, on the raw title.
        ("Non-Intern Software Engineer", None, None),
        ("Ex-Intern Software Engineer", "full_time", "full_time"),
        ("Post-Internship Software Engineer", None, None),
        ("Pre-internship Training Coordinator", None, None),
        ("Software Engineer (non intern)", None, None),
        # "intern" naming a programme feature.
        ("Software Engineer - Intern Conversion", None, None),
        ("Intern converts welcome: Software Engineer", None, None),
        ("Intern Platform Engineer", "full_time", "full_time"),
        ("Software Engineer, Intern to Full Time", None, None),
        # A staff word anywhere: the role runs, hires or mentors interns.
        ("Manager, Interns", None, None),
        ("Campus Hiring - Interns", None, None),
        ("Recruiter (Interns)", "full_time", "full_time"),
        ("Senior Engineer - Mentor Interns", None, None),
        ("University Recruiting Coordinator - Internships", None, None),
        # Word-bounded; staff roles; other types kept.
        ("Internal Tools Engineer", None, None),
        ("International Sales Engineer", "full_time", "full_time"),
        ("Head of Interns", None, None),
        ("Intern Recruiter", "full_time", "full_time"),
        ("Internship Program Manager", None, None),
        ("Software Engineer", None, None),
        ("Software Engineer Intern", "part_time", "part_time"),
        ("Software Engineer Intern", "contract", "internship"),  # an intern title wins
        ("Backend Engineer", "internship", "internship"),
    ],
)
def test_infer_job_type(title: str, job_type: str | None, expected: str | None) -> None:
    assert jobtype.infer_job_type(title, job_type) == expected


def test_a_manual_listing_is_never_retyped() -> None:
    assert jobtype.infer_for_source("manual", "Software Engineer Intern", None) is None
    assert jobtype.infer_for_source("manual", "SDE Intern", "full_time") == "full_time"
    assert jobtype.infer_for_source("linkedin", "SDE Intern", "full_time") == "internship"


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
    assert ALGO_VERSION == 4


@pytest.mark.parametrize(
    ("matched", "listed", "expected"),
    # Only a list of fewer than 6 skills is shrunk.
    [(2, 2, 4 / 6), (1, 1, 3 / 5), (5, 5, 7 / 9), (4, 5, 6 / 9), (6, 6, 1.0), (8, 10, 0.8),
     (15, 24, 15 / 24), (3, 10, 0.3), (0, 2, 0.0), (1, 2, 0.5), (1, 4, 0.25), (0, 0, 0.0)],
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
    assert large_skills.points == 56 and large_skills.undamped_points is None


def test_undamped_points_only_when_the_shrink_lowered_the_ratio() -> None:
    # 1 of 4 skills: the shrunk ratio (3/8) is above the raw one (1/4), so nothing was
    # damped, whatever the text part scores.
    profile = _profile(skills=frozenset({"python"}), role_titles=("Backend Engineer",))
    listing = _listing(
        {"python", "go", "rust", "java"},
        title="Backend Engineer",
        lexemes=frozenset({"backend"}),
    )
    _, breakdown = score(profile, listing, W)
    component = _skills_component(breakdown)
    assert component.points == 18 and component.undamped_points is None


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


def test_an_unstated_listing_costs_a_fresher_5_unless_it_is_an_internship() -> None:
    # Algo 4 (spec-fresher-polish): unstated experience costs a Fresher-level Student 5.
    fresher = _profile(experience_max_years=0)
    _, unstated = score(fresher, _listing({"python"}, job_type="full_time"), W)
    assert [(a.name, a.points) for a in unstated.adjustments] == [("unstated_experience", -5)]
    _, wider = score(_profile(experience_max_years=2), _listing({"python"}), W)
    assert wider.adjustments == []
    _, intern = score(fresher, _listing({"python"}, job_type="internship"), W)
    (bonus,) = intern.adjustments
    assert bonus.name == "level_fit" and bonus.internship and bonus.listing_min_years is None
    # The internship branch is for a bucket of at most 1 year.
    internship = _listing({"python"}, job_type="internship")
    _, upto1 = score(_profile(experience_max_years=1), internship, W)
    assert [a.name for a in upto1.adjustments] == ["level_fit"]
    _, upto2 = score(_profile(experience_max_years=2), internship, W)
    assert upto2.adjustments == []
    # A stated minimum wins over the type: an internship asking for 2 years does not fit.
    _, senior_intern = score(
        fresher, _listing({"python"}, job_type="internship", experience_min_years=2), W
    )
    assert [a.name for a in senior_intern.adjustments] == ["experience"]


def test_an_irrelevant_listing_gets_no_bonus() -> None:
    # Nothing matches (base 0): an internship for a fresher still gets nothing.
    value, breakdown = score(
        _profile(experience_max_years=0), _listing({"go"}, job_type="internship"), W
    )
    assert value == 0 and breakdown.adjustments == []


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


BOSCH_BLR = "bosch|application engineering adas|bengaluru"


def _item(fp: str | None, *, source: str = "smartrecruiters", location: str = "Bangalore, India",
          seen: int = 0) -> listings_service.BrowseItem:
    listing = SimpleNamespace(
        id=uuid.uuid7(), fingerprint=fp, source=source, location=location, pin_count=0,
        first_seen_at=datetime(2026, 12, 1, tzinfo=UTC) + timedelta(days=seen),
    )
    return listings_service.BrowseItem(listing, "label")  # type: ignore[arg-type]


def _collapse(items: list, scored: dict, *, min_score: int | None = None,
              pinned: frozenset = frozenset()) -> list:  # fmt: skip
    return matching_service.collapse_duplicates(items, scored, min_score=min_score, pinned=pinned)


def test_collapse_keeps_one_copy_per_posting() -> None:
    a, b, c = (_item(BOSCH_BLR, seen=n) for n in range(3))
    pune = _item("bosch|application engineering adas|pune", location="Pune, India")
    none = _item(None)
    scored = {i.listing.id: 16 for i in (a, b, c, pune, none)}
    # Equal scores and Sources: the newest copy of the Bengaluru group, the Pune one, and
    # the one with no fingerprint.
    assert _collapse([a, b, c, pune, none], scored) == [c, pune, none]


def test_same_source_copies_need_the_same_full_location() -> None:
    blr = _item(BOSCH_BLR, location="Bangalore, Karnataka, India")
    koramangala = _item(BOSCH_BLR, location="Koramangala, Bangalore, India", seen=1)
    same = _item(BOSCH_BLR, location="bangalore,  karnataka india", seen=2)
    scored = {i.listing.id: 50 for i in (blr, koramangala, same)}
    # Same Source: only an equal folded location merges; another area of the city stays.
    assert _collapse([blr, koramangala, same], scored) == [koramangala, same]


@pytest.mark.parametrize("bucket", ["in", "remote", ""])
def test_same_source_copies_never_merge_on_a_coarse_bucket(bucket: str) -> None:
    fp = f"acme|engineer|{bucket}"
    a, b = _item(fp, location="India"), _item(fp, location="India", seen=1)
    scored = {a.listing.id: 50, b.listing.id: 50}
    assert _collapse([a, b], scored) == [a, b]
    # Across Sources the bucket rule holds.
    ats = _item(fp, source="greenhouse", location="Remote")
    scored[ats.listing.id] = 50
    assert ats in _collapse([a, ats], scored) and len(_collapse([a, ats], scored)) == 1


def test_collapse_ranks_score_before_precedence() -> None:
    # "Show below my threshold" must never swap an 80 card for a 50 one.
    linkedin = _item("x|y|z", source="linkedin", seen=5)
    ats = _item("x|y|z", source="greenhouse")
    scored = {linkedin.listing.id: 80, ats.listing.id: 50}
    assert _collapse([linkedin, ats], scored) == [linkedin]
    assert _collapse([linkedin, ats], scored, min_score=70) == [linkedin]
    # Equal scores: the Source's precedence decides.
    scored[ats.listing.id] = 80
    assert _collapse([linkedin, ats], scored) == [ats]


def test_a_copy_the_viewer_saved_is_never_hidden_and_never_hides() -> None:
    better, saved = _item("k", source="greenhouse"), _item("k", source="linkedin")
    scored = {better.listing.id: 90, saved.listing.id: 40}
    # Both show: the saved copy is not hidden, and it does not hide the other either.
    kept = _collapse([better, saved], scored, pinned=frozenset({saved.listing.id}))
    assert kept == [better, saved]
    worse = _item("k", source="linkedin", seen=1)
    scored[worse.listing.id] = 30
    kept = _collapse([saved, worse], scored, pinned=frozenset({saved.listing.id}))
    assert kept == [saved, worse]
    # Pinned by someone else (the global pin count) changes nothing.
    better.listing.pin_count = worse.listing.pin_count = 3
    assert _collapse([better, worse], scored) == [better]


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
    # spec-fresher-polish: a cut ends with "…" (one word with no space: cut inside it).
    assert tidy_entries(["A" * 400]) == ["A" * 299 + "…"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A code inside a word is the ligature that spells a known word ...
        ("Pro(cid:976)ciency in English", "Proficiency in English"),
        ("e(cid:30)cient pipelines", "efficient pipelines"),
        ("Certi(cid:12)ed", "Certified"),
        # ... or a classic TeX ligature code between letters ...
        ("Ma(cid:14)x", "Maffix"),
        # ... else the letters are kept without it, never mangled.
        ("Wor(cid:999)king", "Working"),
        ("Django(cid:12)", "Django"),
        # Between non-letters a code is dropped.
        ("Python (cid:3) Go", "Python Go"),
        ("2019(cid:5)2021", "20192021"),
    ],
)
def test_clean_text_reads_glyph_codes_as_ligatures(text: str, expected: str) -> None:
    assert clean_text(text) == expected


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        # A line ending in "+" (C++) or "A" (a grade) is not cut mid-sentence.
        (["• Tech stack: Python, C++", "• Built REST APIs"],
         ["• Tech stack: Python, C++\n• Built REST APIs"]),
        (["Grade A +", "Class XII"], ["Grade A +\nClass XII"]),
        (["Scored Grade A", "Class XII, 2021"], ["Scored Grade A\nClass XII, 2021"]),
        # A brand that starts in lower case begins a new line.
        (["Built apps for", "iOS Developer, Acme"], ["Built apps for\niOS Developer, Acme"]),
        (["Published packages", "npm and pip"], ["Published packages\nnpm and pip"]),
        (["Sold on", "eBay"], ["Sold on\neBay"]),
        # A heading after a joiner is not its continuation.
        (["Worked with", "Software Engineer, Google"], ["Worked with\nSoftware Engineer, Google"]),
        (["Led teams in", "Data Intern – Acme Corp"], ["Led teams in\nData Intern – Acme Corp"]),
        # A word broken at its hyphen is re-joined without a space.
        (["Built high-", "performance services"], ["Built high-performance services"]),
        # A real continuation still joins.
        (["Led a team of", "five engineers"], ["Led a team of five engineers"]),
        (["Built APIs using Django and", "PostgreSQL"], ["Built APIs using Django and PostgreSQL"]),
    ],
)
def test_entries_join_conservatively(lines: list[str], expected: list[str]) -> None:
    text = "Experience\n" + "\n".join(lines) + "\n"
    assert split_sections(clean_text(text))["experience"] == expected
