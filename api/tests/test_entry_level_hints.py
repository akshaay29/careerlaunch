"""spec-personal-sources C: "early career(s)", "new college graduate" / "new grad",
"university graduate" and "leadership development program" are entry-level hints in the
experience extractor (title, description and the source's own label). They never let "Lead"
give way in the relevance filter, and a bare "LDP" is not a hint. Pure: no database."""

import pytest

from app.modules.listings import relevance
from app.modules.listings.levels import experience, seniority_is_entry

TITLES = [
    "Software Engineer, Backend (Early Careers)",
    "Software Engineer - Early Career",
    "New College Graduate - Software Engineer",
    "Software Engineer, New Grad",
    "University Graduate - Data Engineer",
    "Technology Leadership Development Program - Software",
    "Leadership Development Programme (LDP) - Engineering",
]


@pytest.mark.parametrize("title", TITLES)
def test_entry_titles_read_as_entry_level(title: str) -> None:
    assert experience(title) == (0, None)


@pytest.mark.parametrize("title", TITLES)
def test_entry_titles_pass_relevance_in_india(title: str) -> None:
    assert relevance.rejection(title, "Bengaluru, India") is None


@pytest.mark.parametrize(
    "title",
    [
        "Early Careers Program Lead",
        "Early Career Program Lead",
        "Lead Engineer, LDP Protocol",
        "Engineering Lead (Leadership Development Program)",
    ],
)
def test_entry_hints_never_override_lead(title: str) -> None:
    assert relevance.is_too_senior(title)


@pytest.mark.parametrize("title", ["Software Engineer (LDP)", "LDP Protocol Engineer"])
def test_bare_ldp_is_not_a_hint(title: str) -> None:
    assert experience(title) == (None, None)


@pytest.mark.parametrize(
    "description",
    [
        "This role is part of our early careers hiring.",
        "Open to new college graduates with a CS degree.",
        "University graduates welcome to apply.",
        "Join our Leadership Development Program for engineers.",
    ],
)
def test_entry_hints_in_description(description: str) -> None:
    assert experience("Software Engineer", description) == (0, None)


def test_numbers_still_win_over_a_weak_hint() -> None:
    assert experience("Software Engineer", "Early careers: 2-4 years of experience.") == (2, 4)


@pytest.mark.parametrize(
    ("label", "entry"),
    [
        ("Early Career", True),
        ("Early-Careers", True),
        ("Leadership Development", True),
        ("Mid-Senior level", False),
    ],
)
def test_source_labels(label: str, entry: bool) -> None:
    assert seniority_is_entry(label) is entry


def test_senior_words_still_win() -> None:
    assert relevance.is_too_senior("Senior Software Engineer - Early Careers Mentor")
    assert relevance.senior_marker("Staff Engineer, University Graduate Hiring") == "Staff"
