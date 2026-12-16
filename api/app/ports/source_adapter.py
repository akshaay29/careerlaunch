"""SourceAdapter port (AD-3, FR-7): where Listings come from.

A Source (LinkedIn via Apify in Story 2.3, Manual in Epic 4, ...) maps its raw output to
:class:`ListingDraft` and yields drafts; raw provider output is never stored. Every draft goes
through ``listings.service.ingest_draft``, which keeps only the minimal Listing fields and a
bounded display text of the description (AD-7 as amended by spec-feed-ux).

Callers pass a ``SourceAdapter`` in. A :class:`ProviderSource` (the Apify LinkedIn mapping) is
installed process-wide by app wiring (``install_provider_source``). In-memory fake:
``tests/fakes/source_adapter.py``.
"""

import re
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# Limits shared with the ``listings`` CHECK constraints (migration 0011_listings).
MAX_TITLE_CHARS = 300
MAX_COMPANY_CHARS = 200
MAX_LOCATION_CHARS = 200
MAX_SOURCE_JOB_ID_CHARS = 200
MAX_DESCRIPTION_CHARS = 100_000
MAX_SENIORITY_CHARS = 100
MAX_URL_CHARS = 2048
# spec-personal-sources: a source's own pay text ("3-8 Lacs PA", "₹5,000/month"), and the
# experience range a source states (the extractor's limits, ``listings.levels``).
MAX_SALARY_CHARS = 120
MAX_STATED_MIN_YEARS = 15
MAX_STATED_MAX_YEARS = 20

SOURCE_ID_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
# The Source of jobs a Student adds from another site (Story 4.3): the only one whose drafts
# may come without a URL.
MANUAL_SOURCE = "manual"
# spec-personal-sources: Sources a Student turns on for their own job search. Their Listings
# are always private to that Student (``visibility_owner_id``), never in the shared pool.
NAUKRI_SOURCE = "naukri"
WELLFOUND_SOURCE = "wellfound"
INDEED_SOURCE = "indeed"
UNSTOP_SOURCE = "unstop"
PERSONAL_SOURCES: tuple[str, ...] = (NAUKRI_SOURCE, WELLFOUND_SOURCE, INDEED_SOURCE, UNSTOP_SOURCE)
# The ones collected through the Student's own Apify account (the provider-run purpose is
# the Source id).
APIFY_PERSONAL_SOURCES: tuple[str, ...] = (NAUKRI_SOURCE, WELLFOUND_SOURCE, INDEED_SOURCE)

JobType = Literal["internship", "full_time"]
# spec-indeed-source: neutral facts about a posting's terms that a card shows beside the pay:
# the stated pay is under INR 10,000 a month, or the text mentions a service bond.
ListingFlag = Literal["low_pay", "bond"]
# The Sources whose drafts carry flags (a full scrape of one replaces the stored flags).
FLAG_SOURCES: tuple[str, ...] = (INDEED_SOURCE,)
# The company of a posting that names none (Indeed): it has no cross-source fingerprint, so
# two anonymous employers' postings are never read as one.
NO_COMPANY_LABEL = "Company not shown"
LISTING_FLAGS: tuple[str, ...] = ("low_pay", "bond")
# What a stored Listing may be (spec-fresher-polish adds ``contract``; a Student's own job and
# the Preferences still choose between the first two).
ListingJobType = Literal["internship", "full_time", "contract"]

# Same rule as the web's ``safeExternalUrl``: no control characters, whitespace or backslash.
_URL_UNSAFE = re.compile(r"[\x00-\x1f\x7f\s\\]")


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("text must not contain NUL characters")
    return value


def _http_url(value: str) -> str:
    """Only absolute ``http(s)`` URLs with a host; no whitespace, backslash or control
    characters."""
    if _URL_UNSAFE.search(value):
        raise ValueError("url must not contain whitespace, backslashes or control characters")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise ValueError("url is not a valid URL") from exc
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("url must be an absolute http(s) URL")
    return value


def _text(max_length: int, min_length: int = 0) -> type[str]:
    return Annotated[  # type: ignore[return-value]
        str,
        StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length),
        AfterValidator(_no_nul),
    ]


Title = _text(MAX_TITLE_CHARS, 1)
Company = _text(MAX_COMPANY_CHARS)
Location = _text(MAX_LOCATION_CHARS)
SourceJobId = _text(MAX_SOURCE_JOB_ID_CHARS, 1)
Description = _text(MAX_DESCRIPTION_CHARS)
Seniority = _text(MAX_SENIORITY_CHARS)
Salary = _text(MAX_SALARY_CHARS)
SourceId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=SOURCE_ID_PATTERN)]
HttpUrl = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_URL_CHARS),
    AfterValidator(_http_url),
]


class ListingDraft(BaseModel):
    """One Listing as a Source sees it, before ingestion. Text is stripped and length-capped;
    an over-length field or a non-http(s) URL is a ``ValidationError`` (nothing is written).
    Every Source sends a ``url``; only a ``manual`` draft (a job a Student added, Story 4.3)
    may leave it out.

    ``description`` is used only during ingestion (skills and search lexemes) and is never
    stored or logged. ``repr`` hides it so a stray log line cannot leak it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: SourceId
    source_job_id: SourceJobId
    url: HttpUrl | None = None
    title: Title
    company_raw: Company = ""
    location_raw: Location = ""
    job_type: ListingJobType | None = None
    description: Description = Field(default="", repr=False)
    posted_at: datetime | None = None
    deadline: date | None = None
    # The source's own level label ("Entry level", "Internship", "Mid-Senior level"): a
    # fallback signal for the experience extractor only, never stored.
    seniority: Seniority = ""
    # spec-personal-sources: the source's own pay text (shown, never parsed) and the
    # experience range it states, which wins over the text extractor's reading.
    salary: Salary = ""
    experience_min_years: int | None = Field(default=None, ge=0, le=MAX_STATED_MIN_YEARS)
    experience_max_years: int | None = Field(default=None, ge=0, le=MAX_STATED_MAX_YEARS)
    # spec-indeed-source: ``low_pay`` / ``bond``, set by the Indeed mapping only.
    flags: tuple[ListingFlag, ...] = ()

    @field_validator("posted_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        """A naive ``posted_at`` is taken as UTC."""
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value

    @model_validator(mode="after")
    def _url_required(self) -> "ListingDraft":
        if self.url is None and self.source != MANUAL_SOURCE:
            raise ValueError("url is required (only a manual draft may leave it out)")
        low, high = self.experience_min_years, self.experience_max_years
        if high is not None and (low is None or high < low):
            raise ValueError("a stated experience maximum needs a minimum at most as large")
        return self


class SourceQuery(BaseModel):
    """What to collect: scoped to a Student's Preferences (Story 2.3) or a seed run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role_titles: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    job_types: tuple[JobType, ...] = ()
    limit: int = Field(default=100, ge=1, le=1000)
    # spec-personal-sources: the Preferences experience bucket (0-3 years; None = Any).
    max_experience_years: int | None = Field(default=None, ge=0, le=10)
    # spec-refresh-incremental: only what is new since the Student's last successful run.
    # ``state_salt`` (Naukri) switches the actor to its incremental mode; the adapter hashes
    # it with the search itself into the actor's state key, so a changed search, a turned-off
    # and on source, or a run lost on our side starts a fresh state. ``since`` (Wellfound) is
    # the first posting date to ask for; None = the adapter's default window.
    state_salt: str | None = Field(default=None, min_length=1, max_length=200)
    since: date | None = None


@runtime_checkable
class SourceAdapter(Protocol):
    """A Source of Listings. ``source`` is the ``sources.id`` it collects for."""

    source: str

    def collect(self, query: SourceQuery) -> AsyncIterator[ListingDraft]:
        """Yield the drafts matching ``query`` (at most ``query.limit``)."""
        ...


@runtime_checkable
class ProviderSource(Protocol):
    """A Source collected through provider runs (LinkedIn via Apify actors, Story 2.3).

    The run is started and polled by ``listings.service`` through the ProviderRunner port;
    this half builds each allowlisted actor's input from a :class:`SourceQuery` and maps the
    actor's raw items to drafts. Raw items are never stored.
    """

    source: str

    def run_input(self, actor: str, query: SourceQuery) -> dict[str, Any]:
        """The actor input for ``query`` (never a cookie, login or session field). Raises
        ``ValueError`` for an actor it cannot drive."""
        ...

    def search_counts(self, actor: str, query: SourceQuery) -> dict[str, int]:
        """Ops counts for the run's started event: how many searches the input makes and
        what the search budget left out (e.g. ``titles_dropped``). Never raises for an
        actor :meth:`run_input` accepted."""
        ...

    def drafts_from_items(
        self, actor: str, items: list[dict[str, Any]]
    ) -> tuple[list[ListingDraft], int]:
        """``(drafts, rejected_count)``: an unusable item is counted, never raised."""
        ...


@runtime_checkable
class PersonalProviderSource(ProviderSource, Protocol):
    """A personal Source collected through the Student's own Apify account
    (spec-personal-sources): one fixed ``actor``. Its ``drafts_from_items`` drops contact
    fields before reading an item."""

    actor: str


_provider_source: ProviderSource | None = None
_personal_sources: dict[str, PersonalProviderSource] = {}


def install_provider_source(source: ProviderSource) -> None:
    """Make ``source`` the process-wide ProviderSource (app wiring, scripts)."""
    global _provider_source
    _provider_source = source


def get_provider_source() -> ProviderSource:
    if _provider_source is None:
        raise RuntimeError(
            "No ProviderSource is installed (app wiring calls install_provider_source)"
        )
    return _provider_source


def install_personal_source(source: PersonalProviderSource) -> None:
    """Make ``source`` the process-wide mapping for its personal Source (app wiring)."""
    if source.source not in APIFY_PERSONAL_SOURCES:
        raise ValueError(f"{source.source!r} is not an Apify personal source")
    _personal_sources[source.source] = source


def get_personal_source(source_id: str) -> PersonalProviderSource:
    try:
        return _personal_sources[source_id]
    except KeyError:
        raise RuntimeError(
            f"No personal source {source_id!r} is installed (app wiring calls "
            "install_personal_source)"
        ) from None
