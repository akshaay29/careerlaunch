"""The relevance filter matrix and the cross-source fingerprint (spec-multi-source-collection).
Pure functions: no database."""

import pytest

from app.modules.listings import fingerprint as fp
from app.modules.listings import relevance

# --------------------------------------------------------------------------- relevance

KEPT = [
    ("Software Engineer Intern", "Bengaluru, India", False),
    ("SDE I", "Bangalore, India", False),
    ("Associate Software Development Engineer (SDE) Intern", "Bangalore", False),
    ("Backend Developer", "Remote (Worldwide)", True),
    ("ML Engineer I, India", "Hyderabad", False),
    ("Frontend Engineer - New Grad 2026", "Remote; Pune", True),
    ("Data Scientist", "Gurugram, Haryana", False),
    ("Full Stack Developer (Remote)", "Remote", True),
    ("Junior DevOps Engineer", "Remote (APAC)", True),
    ("Software Engineer", "Remote (APAC, EMEA, LATAM, Canada, USA)", True),
    ("Salesforce Developer", "Noida", False),
    ("QA Automation Engineer", "Chennai", False),
    ("Graduate Engineer Trainee", "Mumbai, Maharashtra", False),
    ("Software Lead Intern", "Pune", False),  # a junior marker wins over "lead"
    ("Applied AI Application Engineer", "Remote (Anywhere)", True),
    ("Software Engineer, Financial Systems", "Bengaluru", False),  # a strong role word wins
    ("Backend Engineer - Sales Platform", "Remote (Worldwide)", True),
    ("Web 3.0 Developer", "Pune", False),  # a version number is not a level
    ("Software Engineer Intern (PT)", "Remote", True),  # (PT) is part-time
    ("Software Engineer", "Bombay", False),
    ("Software Engineer", "Madras", False),
    ("Software Engineer", "Calcutta", False),
    ("Software Engineer", "Secunderabad", False),
    ("Software Engineer", "Bhopal", False),
    ("Software Engineer", "Mangaluru", False),
    ("Software Engineer", "GIFT City, Gujarat", False),
    ("Software Engineer", "Karnataka", False),
    ("Software Engineer", "Tamil Nadu", False),
    ("Engineering Manager Intern", "Pune", False),  # intern wins over manager
    ("Platform Tech Lead Intern", "Remote (Worldwide)", True),
    ("Software Engineer", "Remote - Anywhere", True),
    ("Software Engineer", "Remote (IST)", True),
]

REJECTED = [
    ("Senior Backend Engineer", "Bengaluru", False, "too_senior"),
    ("Staff Engineer I", "Bangalore", False, "too_senior"),
    ("Sr. Software Engineer", "Remote", True, "too_senior"),
    ("Software Engineer II", "Pune", False, "too_senior"),
    ("SDE 3", "Hyderabad", False, "too_senior"),
    ("Engineering Manager", "Bengaluru", False, "too_senior"),
    ("Principal Data Engineer", "Remote", True, "too_senior"),
    ("Head of Platform", "Remote", True, "too_senior"),
    ("Account Executive", "Bengaluru", False, "not_tech"),
    ("Sales Engineer", "Remote", True, "not_tech"),
    ("Technical Support Engineer", "Remote (Bengaluru)", True, "not_tech"),
    ("Product Designer", "Remote", True, "not_tech"),
    ("Data Entry Operator", "Mumbai", False, "not_tech"),
    ("AI Video Editor", "Remote (India)", True, "not_tech"),
    ("Mechanical Engineer", "Pune", False, "not_tech"),
    ("Financial Analyst", "Remote (Worldwide)", True, "not_tech"),
    ("Software Engineer", "San Francisco, CA", False, "location"),
    ("Software Engineer - Remote (US)", "Remote", True, "location"),
    ("Backend Engineer", "Remote (US Only)", True, "location"),
    ("Machine Learning Engineer", "Remote (Europe)", True, "location"),
    ("Open-Source ML Engineer - EMEA Remote", "Remote; Paris, France", True, "location"),
    ("Software Engineer", "Indianapolis, IN", False, "location"),
    ("Software Engineer", "Berlin", False, "location"),
    ("Software Engineer", "Remote - United States", True, "location"),
    ("Software Engineer", "Remote - Anywhere in the US", True, "location"),
    ("Software Engineer", "Remote; Raleigh, NC", True, "location"),
    ("Software Engineer", "Remote - California", True, "location"),
    ("Software Engineer", "Remote (Worldwide); Texas", True, "location"),
    ("Software Engineer", "Remote, Lisbon", True, "location"),
    ("Junior Engineering Manager", "Pune", False, "too_senior"),  # manager: only intern wins
    ("Associate Engineering Manager", "Remote", True, "too_senior"),
    ("Engineer I Manager", "Pune", False, "too_senior"),  # bare "I" is not junior
    ("Security Guard", "Bengaluru", False, "not_tech"),
    ("Finance Data Analyst", "Pune", False, "not_tech"),
    ("Sales Development Representative", "Remote", True, "not_tech"),
    ("Software Engineer - AI Trainer", "Remote (Worldwide)", True, "not_tech"),
]


@pytest.mark.parametrize(("title", "location", "remote"), KEPT)
def test_kept(title: str, location: str, remote: bool) -> None:
    assert relevance.rejection(title, location, remote=remote) is None


@pytest.mark.parametrize(("title", "location", "remote", "reason"), REJECTED)
def test_rejected(title: str, location: str, remote: bool, reason: str) -> None:
    assert relevance.rejection(title, location, remote=remote) == reason


def test_entry_level_metadata_overrides_soft_senior_words() -> None:
    # "Lead" alone is soft: source entry-level metadata keeps it; "Senior" never.
    assert relevance.rejection("Lead Generation Engineer", "Pune", entry_level=True) is None
    assert relevance.rejection("Lead Generation Engineer", "Pune") == "too_senior"
    assert relevance.rejection("Senior Engineer", "Pune", entry_level=True) == "too_senior"


def test_blank_location_on_an_indian_board_counts_as_india() -> None:
    assert relevance.rejection("Software Engineer", "", india_board=True) is None
    assert relevance.rejection("Software Engineer", "") == "location"
    # Only a blank location: a named foreign city still fails.
    assert relevance.rejection("Software Engineer", "Berlin", india_board=True) == "location"


def test_soft_lead_needs_a_junior_marker_or_metadata() -> None:
    assert relevance.rejection("Junior Team Lead Engineer", "Pune") is None
    assert relevance.rejection("Team Lead Engineer", "Pune") == "too_senior"


def test_internship_months_are_not_a_level() -> None:
    assert relevance.rejection("Software Engineer Intern (3 months)", "Pune") is None


# --------------------------------------------------------------------------- fingerprint


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Stripe, Inc.", "stripe"),
        ("Razorpay Software Pvt. Ltd.", "Razorpay Software"),
        ("Zeta GmbH", "ZETA"),
        ("Café Labs LLC", "cafe labs"),
    ],
)
def test_company_normalization_merges_legal_forms(a: str, b: str) -> None:
    assert fp.normalize_company(a) == fp.normalize_company(b)


def test_company_keeps_meaningful_words() -> None:
    assert fp.normalize_company("Acme Technologies") != fp.normalize_company("Acme")
    assert fp.normalize_company("Co") == "co"  # a name that IS a suffix is kept


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Software Engineer (Remote)", "software engineer"),
        ("Software Engineer - Bengaluru", "Software Engineer"),
        ("Backend Developer, Pune", "Backend Developer"),
        ("SDE-1", "sde 1"),
        ("Software Engineer (Bombay)", "Software Engineer"),
        ("Software Engineer - Karnataka", "Software Engineer"),
    ],
)
def test_title_normalization(a: str, b: str) -> None:
    assert fp.normalize_title(a) == fp.normalize_title(b)


def test_titles_are_never_synonym_folded() -> None:
    # Conservative: different words are different jobs (no false merges).
    assert fp.normalize_title("SDE I") != fp.normalize_title("Software Development Engineer 1")
    assert fp.normalize_title("Backend Engineer") != fp.normalize_title("Backend Engineer II")
    assert fp.normalize_title("Data Engineer (Spark)") != fp.normalize_title("Data Engineer")


@pytest.mark.parametrize(
    ("location", "bucket"),
    [
        ("Remote (Worldwide)", "remote"),
        ("Remote; Bengaluru; India", "remote"),
        ("Bengaluru, Karnataka, India", "bengaluru"),
        ("Bangalore", "bengaluru"),
        ("Bombay, India", "mumbai"),
        ("Gurgaon, Haryana", "gurugram"),
        ("India", "in"),
        ("Karnataka, India", "in"),
        ("San Francisco, CA", "san francisco"),
        ("", ""),
    ],
)
def test_location_bucket(location: str, bucket: str) -> None:
    assert fp.location_bucket(location) == bucket


def test_fingerprint_matches_across_sources_and_needs_company_and_title() -> None:
    linkedin = fp.fingerprint("Stripe", "Software Engineer, Intern", "Bengaluru, Karnataka, India")
    ats = fp.fingerprint("Stripe, Inc.", "Software Engineer, Intern", "Bengaluru")
    assert linkedin == ats and linkedin is not None
    assert fp.fingerprint("Stripe", "Software Engineer, Intern", "Remote") != linkedin
    # India buckets by city: Bengaluru and Pune are different jobs; Bangalore is Bengaluru.
    assert fp.fingerprint("Stripe", "Software Engineer, Intern", "Pune") != linkedin
    assert fp.fingerprint("Stripe", "Software Engineer, Intern", "Bangalore, IN") == linkedin
    assert fp.fingerprint("", "Engineer", "Pune") is None
    assert fp.fingerprint("Acme", "  ", "Pune") is None
    assert len(fp.fingerprint("A" * 300, "B" * 300, "C") or "") <= fp.MAX_FINGERPRINT_CHARS


def test_precedence_order() -> None:
    assert fp.precedence("greenhouse") > fp.precedence("himalayas") > fp.precedence("linkedin")
    assert fp.precedence("manual") is None
