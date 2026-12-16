"""spec-feed-ux, pure parts: the bounded description, the adapters' bullets and headings,
feed facets and the "new since" filter twin. No database."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.adapters.job_boards import text as board_text
from app.modules.listings import description as d
from app.modules.listings import service as listings_service
from app.modules.matching import service as matching_service

# --------------------------------------------------------------------------- 1. description

REQUIREMENTS = "Requirements:\n• Python and SQL\n• 0-1 years of experience\n• B.Tech 2026 or 2027"


def _long_posting(filler_paragraphs: int = 40) -> str:
    intro = "Acme builds payment rails for India. We are hiring a backend engineer."
    filler = "\n\n".join(
        f"Paragraph {i} about our culture, perks and history in some detail." * 2
        for i in range(filler_paragraphs)
    )
    return f"{intro}\n\n{filler}\n\n{REQUIREMENTS}\n\nBenefits\nFree lunch and a laptop."


def test_short_text_is_kept_whole() -> None:
    stored = d.bound_description("greenhouse", "Build APIs.\n\n\n\nShip  features.")
    assert stored == d.StoredDescription("Build APIs.\n\nShip features.", False)
    assert d.kind_of("greenhouse", stored.trimmed) == "full"


def test_empty_and_manual_store_nothing() -> None:
    assert d.bound_description("greenhouse", "") is None
    assert d.bound_description("greenhouse", "  \n​ ") is None
    assert d.bound_description("greenhouse", None) is None
    assert d.bound_description("manual", "My own notes") is None


def test_long_text_keeps_lead_and_requirements() -> None:
    stored = d.bound_description("ashby", _long_posting())
    assert stored is not None and stored.trimmed
    assert len(stored.text) <= d.DESCRIPTION_MAX_CHARS
    assert stored.text.startswith("Acme builds payment rails for India.")
    assert "• 0-1 years of experience" in stored.text
    assert "B.Tech 2026 or 2027" in stored.text
    # The next section (Benefits) is not part of the requirements.
    assert "Free lunch" not in stored.text
    assert "Paragraph 3 " not in stored.text
    assert d.kind_of("ashby", stored.trimmed) == "trimmed"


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
    assert stored.text.startswith("Requirements:")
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
        assert d.requirement_sections(f"{heading}\n• Python") == f"{heading}\n• Python", heading
    for other in ("About us", "Benefits", "Our requirements process is simple. Apply now."):
        assert d.requirement_sections(f"{other}\n• Python") == "", other


def test_section_ends_at_next_heading_but_not_at_a_plain_line() -> None:
    text = (
        "Requirements\n• Python\nStrong communication skills\n• SQL\n\n"
        "Perks:\n• Lunch"
    )
    assert d.requirement_sections(text) == (
        "Requirements\n• Python\nStrong communication skills\n• SQL"
    )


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
        first_seen_at=BASE + timedelta(days=seen), fingerprint=fp, pin_count=0,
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

    # Under a job-type filter, the other facets narrow but job types do not.
    only_interns = matching_service.FeedFilters(job_types=("internship",))
    narrowed = _facets(items, scored, only_interns)
    assert narrowed.total == 1
    assert narrowed.job_types == {"internship": 1, "full_time": 1}
    assert narrowed.source_kinds == {"ats": 1, "aggregator": 0, "linkedin": 0}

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
