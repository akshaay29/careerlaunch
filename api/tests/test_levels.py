"""The experience and batch extractor (spec-experience-and-batch-filter): a table of real
phrasings from Indian and US postings, including the false positives it must ignore."""

import time

import pytest

from app.modules.listings.levels import (
    Levels,
    batches,
    experience,
    extract,
    extract_from_lexemes,
    lexeme_text,
    seniority_is_entry,
)

N = None

# (title, description, (min, max))
EXPERIENCE_CASES: list[tuple[str, str, tuple[int | None, int | None]]] = [
    # --- ranges
    ("Software Engineer", "Requires 0-2 years of experience in Python.", (0, 2)),
    ("Software Engineer", "0 to 2 yrs experience", (0, 2)),
    ("Software Engineer", "1-3 yrs of experience in backend development", (1, 3)),
    ("Software Engineer", "1–3 years of relevant experience", (1, 3)),
    ("Software Engineer", "Experience: 2-4 years", (2, 4)),
    ("Software Engineer", "Experience Required: 0 - 1 Years", (0, 1)),
    ("Software Engineer", "Work Experience: 1 to 3 Yrs", (1, 3)),
    ("Software Engineer", "Exp: 0-1 yr", (0, 1)),
    ("Software Engineer", "Experience Level: 3-5 YOE", (3, 5)),
    ("Software Engineer", "You bring 2—4 years of hands-on experience with Go.", (2, 4)),
    ("Java Developer (2-5 Yrs)", "", (2, 5)),
    ("Software Engineer", "We need someone with 1.5-3 years of experience", (1, 3)),
    ("Software Engineer", "6-12 months of experience in React", (0, 1)),
    # --- open-ended
    ("Backend Developer", "2+ years of experience with Java", (2, N)),
    ("Backend Developer", "2 + yrs of exp in Node.js", (2, N)),
    ("Backend Developer", "3 years or more of professional experience", (3, N)),
    ("Backend Developer", "4 years and above experience in IT", (4, N)),
    ("SDE", "At least 3 years of experience building APIs.", (3, N)),
    ("SDE", "Atleast 2 years experience in Android development", (2, N)),
    ("SDE", "Minimum 1 year of experience.", (1, N)),
    ("SDE", "Minimum of 2 years of software development experience", (2, N)),
    ("SDE", "min. 2 yrs exp", (2, N)),
    ("SDE", "More than 2 years of experience in Python", (2, N)),
    ("SDE", "3 years of professional experience", (3, N)),
    ("SDE", "Two years of industry experience", (2, N)),
    ("SDE", "One year of experience with SQL", (1, N)),
    ("SDE", "2+ years in software development", (2, N)),
    ("SDE", "3 years as a backend engineer", (3, N)),
    ("SDE", "A 3-year experience in web development is needed", (3, N)),
    ("SDE", "Experience of 2 years in a similar role", (2, N)),
    ("SDE", "BS in CS and 2+ years of work experience", (2, N)),
    ("SDE", "2+ YOE", (2, N)),
    # --- up to / zero numerics
    ("SDE", "Up to 2 years of experience", (0, 2)),
    ("SDE", "Upto 1 year experience", (0, 1)),
    ("SDE", "Less than 2 years of experience", (0, 2)),
    ("SDE", "0 years of experience required", (0, N)),
    ("SDE", "6 months of experience", (0, N)),
    # --- zero markers (strong)
    ("Software Engineer", "Freshers welcome!", (0, N)),
    ("Software Engineer", "Freshers can apply.", (0, N)),
    ("Software Engineer", "Both freshers and experienced candidates may apply.", (0, N)),
    # A strong marker lowers a stated minimum of at most 1 to 0 and keeps its maximum.
    ("Software Engineer", "1-3 years of experience. Freshers with strong projects can apply.",
     (0, 3)),
    ("Software Engineer", "Freshers can apply. 1-3 years of experience.", (0, 3)),
    # ...but never overrides a larger stated minimum.
    ("Software Engineer", "We hire freshers too, but this role needs 5 years of experience.",
     (5, N)),
    ("Internship Program Manager", "8+ years of experience running programs.", (8, N)),
    ("Internship Program Manager", "", (N, N)),
    ("Intern Recruiter", "", (N, N)),
    ("Head of Internships", "", (N, N)),
    ("Software Engineer", "0-2 years of experience. Freshers are welcome.", (0, 2)),
    ("Fresher - Java Developer", "", (0, N)),
    ("Software Engineering Intern", "", (0, N)),
    ("Software Engineering Intern", "2+ years of experience with React.", (2, N)),
    ("Software Engineering Intern", "1 year of experience with React.", (0, N)),
    ("Data Science Internship", "Duration: 6 months", (0, N)),
    ("Graduate Engineer Trainee", "", (0, N)),
    ("Apprentice - Cloud", "", (0, N)),
    ("Software Engineer", "No experience required.", (0, N)),
    ("Software Engineer", "No prior experience is needed; we will train you.", (0, N)),
    ("Software Engineer", "Experience: Not required", (0, N)),
    ("Software Engineer", "Experience - Nil", (0, N)),
    # --- zero markers (weak)
    ("New Grad Software Engineer", "", (0, N)),
    ("Software Engineer, New Grad 2026", "", (0, N)),
    ("Software Engineer - Early Career", "", (0, N)),
    ("Graduate Software Engineer", "", (0, N)),
    ("Entry Level Software Developer", "", (0, N)),
    ("Software Engineer", "We are looking for recent graduates.", (0, N)),
    ("Software Engineer", "This is an entry level role.", (0, N)),
    ("Software Engineer", "This entry-level position is ideal for new grads.", (0, N)),
    ("Software Engineer", "Campus hiring drive for 2025 graduates", (0, N)),
    ("Software Engineer", "Open to university graduates", (0, N)),
    # A number beats a weak marker.
    ("Entry Level Software Engineer", "1-2 years of experience", (1, 2)),
    ("Software Engineer", "Entry level role. Minimum 1 year of experience.", (1, N)),
    # --- several ranges
    ("SDE", "5+ years of experience, including 2+ years with Kubernetes.", (5, N)),
    ("SDE", "3+ years of experience required. 5 years of experience preferred.", (3, N)),
    ("SDE", "2+ years of experience with Python. 3+ years of experience with AWS.", (2, N)),
    ("SDE", "1+ years of experience with React; 2+ years of experience in JavaScript", (1, N)),
    ("SDE", "Bonus: 1+ years of experience with Rust. 3+ years of experience in Go.", (3, N)),
    ("SDE", "Experience with Kafka (2 years) is a plus.", (2, N)),
    # --- false positives: nothing about the role's experience
    ("SDE", "Founded 10 years ago, we are a fintech.", (N, N)),
    ("SDE", "This is a 2-year contract.", (N, N)),
    ("SDE", "A 2 year service agreement (bond) applies.", (N, N)),
    ("SDE", "5 years of growth and counting.", (N, N)),
    ("SDE", "We have 12 years of experience serving banks.", (N, N)),
    ("SDE", "With over 25 years of experience in payments, Acme is a leader.", (N, N)),
    ("SDE", "Celebrating 10 years of innovation!", (N, N)),
    ("SDE", "Our 3-year roadmap is ambitious.", (N, N)),
    ("SDE", "Requires a 4-year degree in Computer Science.", (N, N)),
    ("SDE", "We use Python 3.12 and Java 21.", (N, N)),
    ("SDE", "Open to 3rd year and final year students.", (N, N)),
    ("SDE", "Join a team that has been around for 15 years.", (N, N)),
    ("SDE", "The program lasts 2 years.", (N, N)),
    ("SDE", "Candidates must be at least 18 years old.", (N, N)),
    ("SDE", "Our customers have trusted us for 8 years.", (N, N)),
    ("SDE", "Since 2010, we have grown for 14 years of profitability.", (N, N)),
    ("SDE", "Est. 1998. Over 20 years in business.", (N, N)),
    ("SDE", "Paid leave after 2 years of service.", (N, N)),
    ("SDE", "We value experience. Our mission: 10 years to change payments.", (N, N)),
    ("Software Engineer", "", (N, N)),
    ("Software Engineer", "Build APIs with Python and Postgres.", (N, N)),
    # --- negated and other-people markers
    ("SDE", "Not for freshers. 2-5 years experience.", (2, 5)),
    ("SDE", "Freshers need not apply.", (N, N)),
    ("SDE", "This is not an entry-level role.", (N, N)),
    ("SDE", "Mentor new grads and entry-level engineers. 4+ years of experience.", (4, N)),
    ("SDE", "You will lead a team of freshers.", (N, N)),
    ("SDE", "Help onboard new grads.", (N, N)),
    ("SDE", "Experience with Python 3 years ago", (N, N)),
]


@pytest.mark.parametrize(("title", "description", "expected"), EXPERIENCE_CASES)
def test_experience(
    title: str, description: str, expected: tuple[int | None, int | None]
) -> None:
    assert experience(title, description) == expected


# (title, description, batches)
BATCH_CASES: list[tuple[str, str, tuple[int, ...]]] = [
    ("SDE", "2025 batch only", (2025,)),
    ("SDE", "Open to 2024/2025/2026 batch", (2024, 2025, 2026)),
    ("SDE", "Eligible: 2024, 2025 and 2026 batches", (2024, 2025, 2026)),
    ("SDE", "2025 & 2026 batch students", (2025, 2026)),
    ("SDE", "Eligible: 2025-26 batch", (2025, 2026)),
    ("SDE", "2024-2026 batch", (2024, 2025, 2026)),
    ("SDE", "batch of 2026", (2026,)),
    ("SDE", "Batch: 2025", (2025,)),
    ("SDE", "Class of 2026", (2026,)),
    ("SDE", "graduating in 2026", (2026,)),
    ("SDE", "Graduation year: 2025", (2025,)),
    ("SDE", "Year of passing: 2024, 2025", (2024, 2025)),
    ("SDE", "YOP 2025", (2025,)),
    ("SDE", "2025 passouts can apply", (2025,)),
    ("SDE", "2025 pass-outs only", (2025,)),
    ("SDE", "Passing out in 2026", (2026,)),
    ("SDE", "2026 graduates", (2026,)),
    ("SDE", "B.Tech 2025", (2025,)),
    ("SDE", "BE/B.Tech 2025 & 2026", (2025, 2026)),
    ("SDE", "MCA 2024 batch", (2024,)),
    ("SDE", "B.E. (2025)", (2025,)),
    ("SDE", "expected graduation between December 2025 and June 2026", (2025, 2026)),
    ("SDE", "Expected graduation date: May 2027", (2027,)),
    ("Software Engineer, 2026 New Grad", "", ()),
    ("SDE (2025 Batch)", "", (2025,)),
    # --- never a batch
    ("SDE", "Founded in 2015, we build payments.", ()),
    ("Summer 2026 Software Engineering Internship", "", ()),
    ("SDE", "Since 2019 we have grown 10x.", ()),
    ("SDE", "© 2025 Acme Inc.", ()),
    ("SDE", "FY2025 revenue grew 40%.", ()),
    ("SDE", "We use Python 3.12.", ()),
    ("SDE", "We will be 2025 ready", ()),
    ("SDE", "In 2024 we raised a Series B.", ()),
    ("SDE", "The 2025 roadmap includes AI.", ()),
    ("SDE", "Class of 1999", ()),
]


@pytest.mark.parametrize(("title", "description", "expected"), BATCH_CASES)
def test_batches(title: str, description: str, expected: tuple[int, ...]) -> None:
    assert batches(title, description) == expected


def test_extract_combines_both() -> None:
    assert extract(
        "Graduate Engineer Trainee", "2025 batch only. 0-1 years of experience."
    ) == Levels(0, 1, (2025,))


def test_internship_job_type_is_zero() -> None:
    assert experience("Software Engineer", "", job_type="internship") == (0, None)
    assert experience("Software Engineer", "", job_type="full_time") == (None, None)


@pytest.mark.parametrize(
    ("label", "entry"),
    [
        ("Entry level", True),
        ("Internship", True),
        ("entry_level", True),
        ("Mid-level, Entry-level", True),
        ("Mid-Senior level", False),
        ("Associate", False),
        ("Director", False),
        ("", False),
    ],
)
def test_seniority_label(label: str, entry: bool) -> None:
    assert seniority_is_entry(label) is entry


def test_seniority_label_is_a_fallback_only() -> None:
    assert experience("Software Engineer", "", seniority="Entry level") == (0, None)
    # A stated number wins over the label.
    assert experience(
        "Software Engineer", "2+ years of experience", seniority="Entry level"
    ) == (2, None)


def test_implausible_numbers_are_ignored() -> None:
    assert experience("SDE", "16+ years of experience") == (None, None)
    assert experience("SDE", "5-25 years of experience") == (None, None)
    assert experience("SDE", "3-1 years of experience") == (None, None)


def test_lexeme_text_rebuilds_a_word_stream() -> None:
    # to_tsvector('english', 'Requires 0-2 years of experience, 0 to 2 yrs, at least 3 years.
    # 2025/2026 batch, class of 2026')
    pairs = [
        (1, "requir"), (2, "0"), (3, "-2"), (4, "year"), (6, "experi"), (7, "0"), (9, "2"),
        (10, "yrs"), (13, "least"), (14, "3"), (15, "year"), (16, "2025/2026"), (17, "batch"),
        (18, "class"), (20, "2026"),
    ]  # fmt: skip
    text = lexeme_text(pairs)
    assert text == (
        "required 0-2 years experience 0 to 2 yrs at least 3 years 2025/2026 batch class 2026"
    )
    # Lexeme mode: the largest stated minimum, and no batches.
    assert extract_from_lexemes("Software Engineer", text) == Levels(3, None, ())


def test_lexeme_text_years_gap_reads_and() -> None:
    assert lexeme_text([(1, "2025"), (3, "2026"), (4, "batch")]) == "2025 and 2026 batch"


def test_lexeme_text_adjacent_rising_numbers_read_as_a_range() -> None:
    # "3–4 years of experience": the en dash leaves "3" and "4" side by side (prod sample).
    text = lexeme_text([(1, "3"), (2, "4"), (3, "year"), (4, "experi")])
    assert text == "3 to 4 years experience"
    assert extract_from_lexemes("Machine Learning Engineer", text) == Levels(3, 4, ())
    # Falling or equal neighbours are left alone.
    assert lexeme_text([(1, "4"), (2, "3")]) == "4 3"


def test_lexeme_text_spells_out_month_stems() -> None:
    text = lexeme_text([(1, "graduat"), (2, "decemb"), (3, "2027")])
    assert text == "graduating december 2027"
    # Batches come only from full text at ingest.
    assert extract_from_lexemes("Software Engineering Intern", text) == Levels(0, None, ())


def test_lexeme_text_month_after_a_year_reads_as_a_range() -> None:
    # "graduation date December 2027 - June 2029" (prod sample).
    text = lexeme_text(
        [(1, "graduat"), (2, "date"), (3, "decemb"), (4, "2027"), (5, "june"), (6, "2029")]
    )
    assert text == "graduating date december 2027 to june 2029"
    assert batches("SDE", text) == (2027, 2028, 2029)
    assert extract_from_lexemes("Software Engineering Intern", text).eligible_batches == ()


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        # Prod sample: the overall requirement wins over a smaller skill-specific one.
        (
            "Experience required: 6 to 10 years overall experience in AI/ML engineering. "
            "Minimum 2 years hands-on experience developing agentic AI systems.",
            (6, 10),
        ),
        ("Total experience of 3-5 years. At least 1 year of experience with React.", (3, 5)),
        # Without an overall marker the smallest plain requirement still wins.
        ("3+ years of experience in Python; 2+ years of experience with AWS.", (2, None)),
    ],
)
def test_overall_requirement_wins(description: str, expected: tuple[int, int | None]) -> None:
    assert experience("Engineer", description) == expected


def test_extract_from_lexemes_ignores_description_markers() -> None:
    # "Freshers need not apply" loses "need not" (stop words): lexeme mode reads no markers.
    text = lexeme_text([(1, "fresher"), (2, "welcom"), (4, "graduat"), (6, "2026")])
    assert extract_from_lexemes("Software Engineer", text) == Levels(None, None, ())
    assert extract_from_lexemes("Software Engineer", lexeme_text([(1, "fresher")])) == Levels()
    # The title and the job type are real text and still count.
    assert extract_from_lexemes("Data Intern", text) == Levels(0, None, ())
    assert extract_from_lexemes("Analyst", text, job_type="internship") == Levels(0, None, ())


def test_extract_from_lexemes_keeps_the_largest_minimum() -> None:
    # "0-2 years ... 5 years preferred": "preferred" leaks across phrases without punctuation.
    text = lexeme_text(
        [(1, "0"), (2, "-2"), (3, "year"), (4, "experi"), (6, "5"), (7, "year"),
         (8, "experi"), (9, "prefer"), (11, "includ"), (12, "1"), (13, "year"), (14, "experi")]
    )  # fmt: skip
    assert "including" in text
    assert extract_from_lexemes("Engineer", text) == Levels(5, None, ())


# --------------------------------------------------------------------------- review fixes

GLUED_AND_MIXED: list[tuple[str, tuple[int | None, int | None]]] = [
    ("1yr of experience", (1, N)),
    ("0-1yrs experience", (0, 1)),
    ("2-5yrs of experience in Java", (2, 5)),
    ("3yrs experience in Python", (3, N)),
    ("2years of experience", (2, N)),
    ("2-3Years of experience", (2, 3)),
    ("6months of experience", (0, N)),
    ("Backend role (3-5yrs) experience", (3, 5)),
    ("2 years 6 months of experience", (2, N)),
    ("2y6m experience", (2, N)),
    ("6 months - 2 years of experience", (0, 2)),
    ("6 months to 2 years of experience", (0, 2)),
    ("6 months of internship experience. 3-5 years of experience in Go.", (3, 5)),
    ("6+ months of experience", (0, N)),
    ("6 plus years experience in systems engineering", (6, N)),  # prod sample
    ("5+ years in total, 2 years of experience in Python", (5, N)),
    ("Qualification: B.Tech (4 years) with experience in Java", (N, N)),
    ("Java 8 years experience", (N, N)),
]


@pytest.mark.parametrize(("description", "expected"), GLUED_AND_MIXED)
def test_glued_units_and_mixed_phrases(
    description: str, expected: tuple[int | None, int | None]
) -> None:
    assert experience("Engineer", description) == expected


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("MBA 2024 - 5 years of experience", ()),
        ("2020 batch onwards", ()),
        ("2020 onwards batch", ()),
        ("2024 or later graduates", ()),
        ("Graduates of 2024 and above", ()),
        ("Batch 2022 or earlier", ()),
        ("Graduating by 2026", ()),
        ("Graduating before 2026", ()),
        ("Passouts from 2020", ()),
        ("2015-2030 batch", ()),  # wider than MAX_BATCHES: unknown, not its endpoints
        ("Our CTO graduated in 2016 from IIT", ()),
        ("Batches from 2024 to 2026", (2024, 2025, 2026)),
        ("2023, 2024 and 2025 batches", (2023, 2024, 2025)),
    ],
)
def test_batch_review_cases(description: str, expected: tuple[int, ...]) -> None:
    assert batches("SDE", description) == expected


def test_whitespace_is_normalised() -> None:
    assert experience("SDE", "at least\t\t3   years  of experience") == (3, N)
    assert batches("SDE", "batch   of\t2026") == (2026,)


@pytest.mark.parametrize(
    "text",
    [
        "batch" + " " * 4000 + "x",
        "batch" + " " * 1000,
        "at least" + " " * 4000 + "3",
        "3" + " " * 4000 + "years",
        "graduation" + " \t " * 2000 + "of",
    ],
)
def test_no_catastrophic_backtracking(text: str) -> None:
    started = time.perf_counter()
    extract("SDE", text)
    assert time.perf_counter() - started < 0.2


def test_a_long_single_sentence_is_linear() -> None:
    # 100k characters, one sentence (no punctuation), many numbers and cue words.
    chunk = "we want 2 years experience with python and 2025 batch graduates plus freshers "
    text = (chunk * (100_000 // len(chunk) + 1))[:100_000]
    started = time.perf_counter()
    extract("Software Engineer", text)
    assert time.perf_counter() - started < 0.2


@pytest.mark.parametrize(
    "text",
    ["2025/" * 20_000 + "batch", "B.Tech/" * 15_000 + "2025", "1-2-3-4-" * 12_000 + "years"],
)
def test_long_year_and_degree_lists_stay_linear(text: str) -> None:
    # Each start position of a huge list once rescanned the whole list (90 s).
    started = time.perf_counter()
    extract("SDE", text)
    assert time.perf_counter() - started < 1.5
