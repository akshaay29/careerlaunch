"""spec-feed-ux, pure parts: the bounded description, the adapters' bullets and headings,
feed facets and the "new since" filter twin. No database."""

from app.adapters.job_boards import text as board_text
from app.modules.listings import description as d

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
