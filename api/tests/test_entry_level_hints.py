"""spec-personal-sources C: "early career(s)", "new college graduate" / "new grad",
"university graduate" and "leadership development program" are entry-level hints in the
relevance filter (a junior marker that lets "lead" give way) and in the experience extractor
(title, description and the source's own label). Pure: no database."""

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
        "Tech Lead - Early Careers Program",
        "Team Lead, New College Graduate Program",
        "Engineering Lead (Leadership Development Program)",
    ],
)
def test_entry_hint_lets_lead_give_way(title: str) -> None:
    assert not relevance.is_too_senior(title)
    assert relevance.senior_marker(title) is None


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
