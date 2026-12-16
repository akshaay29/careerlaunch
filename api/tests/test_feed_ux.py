"""spec-feed-ux, pure parts: the bounded description, the adapters' bullets and headings,
feed facets and the "new since" filter twin. No database."""

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from app.adapters.job_boards import ats
from app.adapters.job_boards import text as board_text
from app.modules.listings import description as d
from app.modules.listings import service as listings_service
from app.modules.matching import service as matching_service
from app.ports.job_board import Board

# --------------------------------------------------------------------------- 1. description

REQUIREMENT_ITEMS = (
    "B.Tech in CS, 2026 or 2027 batch",
    "Strong Python and SQL fundamentals",
    "0-1 years of experience building web services",
    "Familiarity with Git and Linux",
    "Good written communication in English",
)
INTRO = "Acme builds payment rails for India and serves millions of merchants every day. "


def _greenhouse_html(responsibilities: int = 35) -> str:
    """The shape of a real Greenhouse ``content``: intro, a long responsibilities list, the
    requirements, benefits and an EEO statement."""
    items = "".join(
        f"<li>Own service number {i} end to end, from design to production rollout.</li>"
        for i in range(responsibilities)
    )
    requirements = "".join(f"<li>{x}</li>" for x in REQUIREMENT_ITEMS)
    return (
        f"<p>{INTRO * 4}</p>"
        f"<h3><strong>What you'll do</strong></h3><ul>{items}</ul>"
        f"<h3>Requirements</h3><ul>{requirements}</ul>"
        f"<h3>Benefits</h3><p>{'Health insurance, a laptop and learning budget. ' * 5}</p>"
        f"<p><strong>Equal opportunity</strong></p>"
        f"<p>{'Acme is an equal opportunity employer. ' * 6}</p>"
    )


def _greenhouse_text(responsibilities: int = 35) -> str:
    return board_text.html_to_text(_greenhouse_html(responsibilities))


def _long_posting(filler_paragraphs: int = 40) -> str:
    filler = "\n\n".join(
        f"Paragraph {i} about our culture, perks and history in some detail." * 2
        for i in range(filler_paragraphs)
    )
    requirements = "\n".join(f"• {x}" for x in REQUIREMENT_ITEMS)
    return f"{INTRO}\n\n{filler}\n\nRequirements:\n{requirements}\n\nBenefits\nFree lunch."


def test_short_text_is_kept_whole() -> None:
    stored = d.bound_description("greenhouse", "Build APIs.\n\n\n\nShip  features.")
    assert stored == d.StoredDescription("Build APIs.\n\nShip features.", False)
    assert d.kind_of("greenhouse", stored.trimmed) == "full"


def test_empty_and_manual_store_nothing() -> None:
    assert d.bound_description("greenhouse", "") is None
    assert d.bound_description("greenhouse", "  \n​ ") is None
    assert d.bound_description("greenhouse", None) is None
    assert d.bound_description("manual", "My own notes") is None


def test_long_text_keeps_requirements_then_fills_in_order() -> None:
    stored = d.bound_description("ashby", _long_posting())
    assert stored is not None and stored.trimmed
    assert len(stored.text) <= d.DESCRIPTION_MAX_CHARS
    assert len(stored.text) > d.DESCRIPTION_MAX_CHARS - 300  # the budget is used
    assert stored.text.startswith("Acme builds payment rails for India")
    for item in REQUIREMENT_ITEMS:
        assert f"• {item}" in stored.text
    assert "Paragraph 3 " in stored.text  # filled in original order
    # Original order: the requirements come after the text before them.
    assert stored.text.index("Paragraph 3 ") < stored.text.index("Requirements:")
    assert d.kind_of("ashby", stored.trimmed) == "trimmed"


def test_greenhouse_shaped_html_keeps_most_of_the_budget() -> None:
    """Reviewer repro: a 2,753-char Greenhouse posting was stored as 191 chars."""
    text = _greenhouse_text()
    assert len(text) > d.DESCRIPTION_MAX_CHARS
    stored = d.bound_description("greenhouse", text)
    assert stored is not None and stored.trimmed
    assert d.DESCRIPTION_MAX_CHARS - 300 < len(stored.text) <= d.DESCRIPTION_MAX_CHARS
    assert stored.text.startswith("Acme builds payment rails")
    assert "What you'll do\n• Own service number 0 " in stored.text
    assert "Requirements\n• B.Tech in CS" in stored.text
    assert "• Good written communication in English" in stored.text
    # The cut responsibilities come before the requirements, in the original order.
    assert stored.text.index("What you'll do") < stored.text.index("Requirements")


def test_greenhouse_shaped_html_that_fits_is_kept_whole() -> None:
    text = _greenhouse_text(responsibilities=5)
    stored = d.bound_description("greenhouse", text)
    assert stored is not None and not stored.trimmed
    sections = d.sections(stored.text)
    assert [s.heading for s in sections] == [
        None, "What you'll do", "Requirements", "Benefits", "Equal opportunity"
    ]
    assert d.requirement_sections(stored.text).startswith("Requirements\n• B.Tech")


def test_plain_line_skills_after_requirements_are_kept() -> None:
    """Reviewer repro: plain lines after "Requirements" were read as headings, leaving
    just "Requirements"."""
    skills = "\n".join(
        f"Hands-on skill number {i} with Python, SQL, Docker and cloud services"
        for i in range(8)
    )
    text = f"{INTRO * 40}\n\nRequirements\n\n{skills}\n\nBenefits\n\nLunch."
    stored = d.bound_description("lever", text)
    assert stored is not None and stored.trimmed
    assert f"Requirements\n{skills}" in stored.text
    assert stored.text.strip() != "Requirements"
    assert len(stored.text) > d.DESCRIPTION_MAX_CHARS - 300


def test_label_value_first_paragraph_is_not_a_heading() -> None:
    """Reviewer repro: "Skills: Python, Java" was taken for a heading and only 25 chars
    were kept."""
    text = "Skills: Python, Java\n\n" + "\n\n".join(
        f"Paragraph {i}: we build developer tools and ship fast with a small team." for i in
        range(60)
    )
    assert not d.is_heading("Skills: Python, Java")
    assert not d.is_heading("Location: Bengaluru")
    stored = d.bound_description("greenhouse", text)
    assert stored is not None
    assert stored.text.startswith("Skills: Python, Java\n\nParagraph 0")
    assert len(stored.text) > d.DESCRIPTION_MAX_CHARS - 300


def test_a_short_requirements_section_gets_no_priority() -> None:
    text = f"{INTRO * 40}\n\nRequirements\n• Python"
    stored = d.bound_description("greenhouse", text)
    assert stored is not None and stored.trimmed
    assert stored.text.startswith("Acme builds")
    assert d.requirement_sections(d.normalise(text)) == ""


def test_never_only_a_heading() -> None:
    assert d.bound_description("greenhouse", "Requirements\n\nBenefits:") is None
    long_heading_text = "Requirements\n" + "word " * 700
    stored = d.bound_description("greenhouse", long_heading_text)
    assert stored is not None and "word" in stored.text


def test_long_text_without_heading_is_cut_at_a_boundary() -> None:
    text = "\n".join(f"Line {i} of the job description." for i in range(400))
    stored = d.bound_description("lever", text)
    assert stored is not None and stored.trimmed
    assert len(stored.text) <= d.DESCRIPTION_MAX_CHARS
    assert stored.text.endswith(d.ELLIPSIS)
    assert stored.text.rstrip(d.ELLIPSIS).endswith("description.")


def test_linkedin_keeps_a_short_excerpt_of_the_requirements() -> None:
    stored = d.bound_description("linkedin", _long_posting())
    assert stored is not None and stored.trimmed
    assert len(stored.text) <= d.EXCERPT_MAX_CHARS
    assert stored.text.startswith("Requirements:\n• B.Tech in CS")
    # Requirements too long for the excerpt: the start of the text instead.
    many = "\n".join(f"• Requirement number {i} with enough words to count" for i in range(30))
    long_requirements = f"{INTRO * 3}\n\nRequirements\n{many}"
    start = d.bound_description("linkedin", long_requirements)
    assert start is not None and start.trimmed
    assert start.text.startswith("Acme builds") and len(start.text) <= d.EXCERPT_MAX_CHARS
    # An unknown (unclassified) source gets the excerpt too.
    assert d.kind_of("some_new_source", False) == "excerpt"
    assert len(d.bound_description("some_new_source", _long_posting()).text) <= 500
    assert d.kind_of("linkedin", stored.trimmed) == "excerpt"
    short = d.bound_description("linkedin", "Freshers welcome. Python.")
    assert short == d.StoredDescription("Freshers welcome. Python.", False)
    # Still labelled an excerpt: the policy, not the length, decides.
    assert d.kind_of("linkedin", short.trimmed) == "excerpt"


def test_bullets_are_normalised() -> None:
    text = "Skills you need\n- Python\n* SQL\n· Git\n1. Linux\n•\nDocker"
    assert d.normalise(text) == "Skills you need\n• Python\n• SQL\n• Git\n• Linux\n• Docker"


def test_requirement_headings() -> None:
    for heading in (
        "Requirements",
        "Qualifications:",
        "What you'll need",
        "What you’ll bring",
        "What we're looking for",
        "Who you are",
        "Minimum qualifications",
        "Preferred Qualifications",
        "Eligibility criteria",
        "Must-haves",
        "Skills required:",
        "About you",
        "Desired profile",
    ):
        assert d.is_requirement_heading(heading), heading
        assert d.requirement_sections(f"{heading}\n{BODY}") == f"{heading}\n{BODY}", heading
    for other in ("About us", "Benefits", "Our requirements process is simple. Apply now."):
        assert d.requirement_sections(f"{other}\n{BODY}") == "", other


BODY = "\n".join(f"• Python, SQL and Git skill line {i} for the role" for i in range(5))


def test_section_ends_at_next_heading_but_not_at_a_plain_line() -> None:
    text = (
        f"Requirements\n\n{BODY}\nStrong communication skills\nExperience with AWS\n\n"
        "• SQL\n\nPerks:\n\n• Lunch"
    )
    assert d.requirement_sections(text) == (
        f"Requirements\n{BODY}\nStrong communication skills\nExperience with AWS\n\n• SQL"
    )


def test_text_cleaning() -> None:
    # Zero-width space, word joiner, BOM and soft hyphen go; ZWJ / ZWNJ stay.
    assert d.normalise("a​b⁠c﻿d­e") == "abcde"
    assert d.normalise("क्‍ष ‌") == "क्‍ष ‌".strip()
    # A second bullet or number marker after the first.
    assert d.normalise("• - Python\n• 1. SQL\n- • Git") == "• Python\n• SQL\n• Git"
    # Markdown emphasis and heading hashes.
    assert d.normalise("## **Requirements**\n• **Python** 3") == "Requirements\n• Python 3"


def test_cut() -> None:
    assert d.cut("short", 10) == "short"
    out = d.cut("One sentence here. Another sentence follows and goes on.", 30)
    assert out == "One sentence here." + d.ELLIPSIS
    assert len(d.cut("x" * 50, 20)) == 20


def test_html_list_items_keep_bullets() -> None:
    html = "<p>About</p><ul><li>Python</li><li>SQL</li></ul><script>alert(1)</script>"
    text = board_text.html_to_text(html)
    assert "alert" not in text
    assert "<" not in text
    assert d.normalise(text) == "About\n\n• Python\n• SQL"


def _requirements_html() -> str:
    return "<ul>" + "".join(f"<li>{x}</li>" for x in REQUIREMENT_ITEMS) + "</ul>"


def test_lever_requirements_list_survives_and_is_found() -> None:
    board = Board(ats="lever", slug="acme", company_name="Acme", category="startup")
    postings = ats.map_lever(board, [{
        "id": "1", "text": "Backend Engineer", "hostedUrl": "https://jobs.lever.co/acme/1",
        "categories": {"location": "Bengaluru", "commitment": "Full-time"},
        "descriptionPlain": INTRO * 3,
        "lists": [{"text": "Requirements", "content": _requirements_html()}],
    }])
    text = postings[0].draft.description
    assert "Requirements\n• B.Tech in CS" in d.normalise(text)
    found = d.requirement_sections(d.normalise(text))
    assert found.startswith("Requirements\n• B.Tech in CS")
    assert "• Good written communication in English" in found


def test_smartrecruiters_qualifications_survive_and_are_found() -> None:
    description, _ = ats.smartrecruiters_detail({"jobAd": {"sections": {
        "jobDescription": {"title": "Job Description", "text": f"<p>{INTRO * 3}</p>"},
        "qualifications": {"title": "Qualifications", "text": _requirements_html()},
        "additionalInformation": {"title": "Additional Information", "text": "<p>EEO.</p>"},
    }}})
    clean = d.normalise(description)
    assert "Qualifications\n• B.Tech in CS" in clean
    found = d.requirement_sections(clean)
    assert found.startswith("Qualifications\n• B.Tech in CS")
    assert "EEO" not in found


def test_every_seeded_source_is_classified() -> None:
    """A Source is full text (allowlist), no description (manual) or the excerpt; the
    excerpt is the default, so a new Source is never shown in full by accident."""
    seeded = {"linkedin", "manual", *(sid for sid, _ in _migration("0022_multi_source")
                                     .NEW_SOURCES)}
    excerpt = {"linkedin"}
    for source in seeded:
        assert (
            (source in d.FULL_TEXT_SOURCES)
            + (source in d.NO_DESCRIPTION_SOURCES)
            + (source in excerpt)
        ) == 1, source
    assert d.FULL_TEXT_SOURCES <= seeded
    assert d.kind_of("linkedin", True) == "excerpt"
    assert d.kind_of("greenhouse", False) == "full"


def _migration(name: str):  # noqa: ANN202 (a module)
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- 2. facets

KINDS = {"ats": ("greenhouse", "lever"), "aggregator": ("remoteok",), "linkedin": ("linkedin",)}
BASE = datetime(2026, 12, 1, tzinfo=UTC)


def _listing(*, source: str = "greenhouse", job_type: str | None = "full_time",
             low: int | None = None, batches: list[int] | None = None, seen: int = 0,
             location: str = "Bengaluru", title: str = "Backend Engineer",
             fp: str | None = None) -> listings_service.BrowseItem:  # fmt: skip
    listing = SimpleNamespace(
        id=uuid.uuid7(), source=source, job_type=job_type, location=location, title=title,
        experience_min_years=low, experience_max_years=None, eligible_batches=batches,
        first_seen_at=BASE + timedelta(days=seen), fingerprint=fp, pin_count=0, senior_title=None,
    )
    return listings_service.BrowseItem(listing, "label")  # type: ignore[arg-type]


def _facets(items: list, scored: dict, filters=matching_service.NO_FILTERS, *,
            min_score: int | None = 50, batch_year: int | None = 2027,
            new_since: datetime | None = None) -> matching_service.FeedFacets:  # fmt: skip
    return matching_service.feed_facets(
        items, scored, filters, min_score=min_score, sources_by_kind=KINDS,
        batch_year=batch_year, new_since=new_since,
    )


def test_facets_count_each_value_under_the_other_filters() -> None:
    intern = _listing(job_type="internship", low=0, seen=5)
    full = _listing(low=3, source="linkedin")
    unstated = _listing(job_type=None, source="lever", title="Remote SDE")
    low_score = _listing(job_type="internship", low=0)
    items = [intern, full, unstated, low_score]
    scored = {intern.listing.id: 80, full.listing.id: 70, unstated.listing.id: 65,
              low_score.listing.id: 10}  # fmt: skip
    facets = _facets(items, scored)
    assert facets.total == 3
    assert facets.source_kinds == {"ats": 2, "aggregator": 0, "linkedin": 1}
    assert facets.job_types == {"internship": 1, "full_time": 1}
    # Fresher keeps 0-year and unstated Listings.
    assert facets.experience == {"any": 3, "0": 2, "1": 2, "2": 2, "3": 3}
    assert facets.remote == 1 and facets.stated == 2
    assert facets.batch == 3 and facets.batch_named == 0
    assert facets.new is None

    # Under a job-type filter the other facets narrow. Job types are multi-select: the ON
    # value counts its own cards, the OFF one what turning it on adds (internship + full
    # time: 2 cards).
    only_interns = matching_service.FeedFilters(job_types=("internship",))
    narrowed = _facets(items, scored, only_interns)
    assert narrowed.total == 1
    assert narrowed.job_types == {"internship": 1, "full_time": 2}
    assert narrowed.source_kinds == {"ats": 1, "aggregator": 0, "linkedin": 0}
    # Source kinds alike: with LinkedIn on, "ats" counts LinkedIn + ATS.
    only_linkedin = matching_service.FeedFilters(sources=("linkedin",))
    by_source = _facets(items, scored, only_linkedin)
    assert by_source.total == 1
    assert by_source.source_kinds == {"ats": 3, "aggregator": 1, "linkedin": 1}

    # Show below my threshold: the low score counts too.
    assert _facets(items, scored, min_score=None).job_types["internship"] == 2


def test_facets_batch_and_new() -> None:
    other_batch = _listing(batches=[2025], seen=1)
    mine = _listing(batches=[2027], seen=9)
    plain = _listing(seen=2)
    items = [other_batch, mine, plain]
    scored = {i.listing.id: 90 for i in items}
    facets = _facets(items, scored, new_since=BASE + timedelta(days=5))
    assert facets.batch_named == 2 and facets.batch == 2
    assert facets.new == 1
    assert _facets(items, scored, batch_year=None).batch is None


def test_facets_respect_the_duplicate_collapse() -> None:
    a = _listing(fp="acme|sde|bengaluru", seen=1)
    b = _listing(fp="acme|sde|bengaluru", seen=2)
    scored = {a.listing.id: 80, b.listing.id: 80}
    assert _facets([a, b], scored).total == 1
    assert matching_service.count_cards([a, b], scored, matching_service.NO_FILTERS,
                                        min_score=None, pinned={a.listing.id}) == 2


def test_new_since_twin() -> None:
    item = _listing(seen=3)
    later = matching_service.FeedFilters(new_since=BASE + timedelta(days=3))
    earlier = matching_service.FeedFilters(new_since=BASE + timedelta(days=2))
    assert not matching_service.matches_filters(item, later)
    assert matching_service.matches_filters(item, earlier)
    # First scored after the baseline: new, though the pool saw it earlier (GREATEST).
    first_scored = {item.listing.id: BASE + timedelta(days=4)}
    assert matching_service.matches_filters(item, later, first_scored)
    assert matching_service.new_at(item, first_scored) == BASE + timedelta(days=4)
    assert matching_service.new_at(item, {item.listing.id: None}) == BASE + timedelta(days=3)


def test_cursor_keeps_the_new_since_baseline() -> None:
    key = matching_service.repo.FeedKey(
        80, None, BASE, uuid.uuid7(), new_since=BASE - timedelta(days=1)
    )
    cursor = matching_service.encode_feed_cursor(key)
    assert matching_service.decode_feed_cursor(cursor) == key
    plain = matching_service.repo.FeedKey(80, None, BASE, uuid.uuid7())
    assert matching_service.decode_feed_cursor(
        matching_service.encode_feed_cursor(plain)
    ) == plain
