"""listings.schemas: API DTOs."""

import re
import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal, Self

from pydantic import BaseModel

from app.core import skills
from app.modules.listings import description as descriptions
from app.ports.source_adapter import ListingJobType

if TYPE_CHECKING:
    from app.modules.listings.models import Listing


HIMALAYAS_JOB_PAGE = "https://himalayas.app/companies/"
# A Himalayas job id is its page path under /companies/ ("acme/jobs/software-engineer").
_HIMALAYAS_PATH = re.compile(r"[A-Za-z0-9._~%-]+(?:/[A-Za-z0-9._~%-]+){1,4}")
# Aggregators whose ``url`` already is the job's page on the aggregator.
_URL_IS_AGGREGATOR_PAGE = frozenset({"remoteok", "jobicy"})


def attribution_url(source: str, source_job_id: str, url: str | None) -> str | None:
    """The job's own page on the aggregator it came from (their terms ask for a visible,
    followed link back); None for every other Source. Himalayas' ``url`` is the company's
    application link, so its page is rebuilt from the job id."""
    if source == "himalayas":
        if _HIMALAYAS_PATH.fullmatch(source_job_id) and ".." not in source_job_id:
            return HIMALAYAS_JOB_PAGE + source_job_id
        return None
    if source in _URL_IS_AGGREGATOR_PAGE:
        return url
    return None


class ListingSkill(BaseModel):
    """A canonical skill extracted from the Listing."""

    id: str
    label: str


class ListingOut(BaseModel):
    """One Listing. Every text field is scraped, untrusted text: render it as plain text.
    ``url`` is the source page ("Apply"); show ``source_label`` ("via LinkedIn") and the
    not-affiliated notice with it. A job you added yourself has ``source`` ``manual`` ("Added
    by you") and may have no ``url`` (then there is no Apply link)."""

    id: uuid.UUID
    title: str
    company: str
    location: str
    job_type: ListingJobType | None
    posted_at: datetime | None
    deadline: date | None
    url: str | None
    # The job's page on the aggregator it came from ("via Himalayas" links here, followed);
    # null for LinkedIn, company boards and manual jobs. May differ from ``url`` (Apply).
    attribution_url: str | None = None
    source: str
    source_label: str
    skills: list[ListingSkill]
    first_seen_at: datetime
    # The years of experience the posting asks for, read from its text when collected:
    # ``experience_min_years`` null = not stated ("Experience not stated"); 0 = freshers
    # welcome. ``experience_max_years`` null = open-ended ("2+ yrs"). ``eligible_batches``:
    # the graduation years it is open to, oldest first; empty = it does not say.
    experience_min_years: int | None = None
    experience_max_years: int | None = None
    eligible_batches: list[int] = []
    # spec-personal-sources: the source's own pay text, as written ("3-8 Lacs PA",
    # "₹4,000–7,000/month"); null = not stated. Only personal sources state it today.
    salary: str | None = None
    # spec-indeed-source: neutral notes shown beside the pay: ``low_pay`` (the stated pay is
    # under INR 10,000 a month) and ``bond`` (the text mentions a service bond). Empty = none.
    flags: list[Literal["low_pay", "bond"]] = []

    @classmethod
    def from_listing(cls, listing: "Listing", source_label: str, **extra: Any) -> Self:
        """The DTO of a loaded Listing and its Source label; ``extra`` fills a subclass's own
        fields (the feed's ``score``)."""
        return cls(
            id=listing.id,
            title=listing.title,
            company=listing.company,
            location=listing.location,
            job_type=listing.job_type,  # type: ignore[arg-type]
            posted_at=listing.posted_at,
            deadline=listing.deadline,
            url=listing.url,
            attribution_url=attribution_url(listing.source, listing.source_job_id, listing.url),
            source=listing.source,
            source_label=source_label,
            skills=[ListingSkill(id=s, label=skills.label(s)) for s in listing.skills],
            first_seen_at=listing.first_seen_at,
            experience_min_years=listing.experience_min_years,
            experience_max_years=listing.experience_max_years,
            eligible_batches=sorted(b for b in listing.eligible_batches or [] if b is not None),
            salary=listing.salary,
            flags=listing.flags or [],  # type: ignore[arg-type]
            **extra,
        )


class ListingDetail(ListingOut):
    """One Listing for its own page (spec-feed-ux): ``ListingOut`` plus the stored
    description, untrusted plain text (render as text: paragraphs split on blank lines,
    ``• `` lines are list items). ``description`` null = not saved yet (collected before
    v1.0.12 or the source gave none): link to the source instead. ``description_kind``:
    ``full`` (the source's whole text), ``trimmed`` (cut to fit, the requirements kept
    first), ``excerpt`` (a short excerpt only, e.g. LinkedIn, whose terms do not allow
    copying the whole text); null with no description."""

    description: str | None = None
    description_kind: Literal["full", "trimmed", "excerpt"] | None = None

    @classmethod
    def from_detail(cls, listing: "Listing", source_label: str) -> Self:
        text = listing.description
        return cls.from_listing(
            listing,
            source_label,
            description=text,
            description_kind=(
                descriptions.kind_of(listing.source, listing.description_trimmed)
                if text
                else None
            ),
        )


class SourceOut(BaseModel):
    """One Source of Listings. ``kind``: ``ats`` (a company's own career board, through its
    job-board API), ``aggregator`` (a remote-job board: show "via <label>" with a followed
    link to the Listing's ``url``, as its terms require), ``linkedin`` or ``manual``.
    ``home_url``: the Source's site, for attribution (None for ``manual``)."""

    id: str
    label: str
    kind: Literal["ats", "aggregator", "linkedin", "manual"]
    enabled: bool
    home_url: str | None


class SourceList(BaseModel):
    items: list[SourceOut]


class ListingList(BaseModel):
    """Newest first. Pass ``next_cursor`` as ``cursor`` to get the next page (null = done)."""

    items: list[ListingOut]
    next_cursor: str | None


class ManualListingOut(BaseModel):
    """A job you added from another site (a manual Listing only you can see). ``expired``:
    it is past its deadline or was retired (it stays yours until deleted). ``tracked``: an
    Application of yours holds it (deleting the job deletes that Application too)."""

    id: uuid.UUID
    source: Literal["manual"]
    title: str
    company: str
    url: str | None
    first_seen_at: datetime
    expired: bool
    tracked: bool


class ManualListingList(BaseModel):
    """Newest first. Pass ``next_cursor`` as ``cursor`` to get the next page (null = done)."""

    items: list[ManualListingOut]
    next_cursor: str | None


class ListingSearchResults(BaseModel):
    """Best match first. Pass ``next_offset`` as ``offset`` to get the next page (null = no
    more; search shows the best matches, so offsets stop at 200)."""

    items: list[ListingOut]
    next_offset: int | None


class ProviderUsageStatus(BaseModel):
    """Whether collection runs for the Student now. ``reason`` (when paused):
    ``key_invalid``, ``credit_exhausted``, ``not_permitted`` or ``account_blocked``;
    ``exhausted_until``: when exhausted credit stops blocking (the billing-cycle end)."""

    status: Literal["active", "paused"]
    reason: str | None
    exhausted_until: datetime | None


class ProviderUsageCaps(BaseModel):
    per_run_usd: float
    monthly_usd: float
    is_default: bool


class ProviderUsageMonth(BaseModel):
    """This UTC calendar month: ``spent_usd`` recorded so far; ``committed_usd`` adds what
    runs in progress may still charge (counted against ``monthly_cap_usd``)."""

    spent_usd: float
    committed_usd: float
    # The sum of the enabled keys' monthly caps (the default cap with no key).
    monthly_cap_usd: float
    # The pooled budget: the sum of what the usable keys have left this month.
    budget_left_usd: float = 0.0


class ProviderUsageKey(BaseModel):
    """One of my keys' spend this UTC month (spec-apify-key-pool). Never the token."""

    id: uuid.UUID
    label: str
    slot: int
    enabled: bool
    status: Literal["ok", "invalid", "exhausted", "not_permitted", "blocked", "needs_reentry"]
    usable: bool
    monthly_cap_usd: float
    spent_usd: float
    committed_usd: float
    remaining_usd: float


class ProviderUsageRun(BaseModel):
    """One collection run. ``status``: ``starting``, ``running``, ``succeeded``, ``failed``
    or ``refused``; ``error_kind`` says why it failed or was refused."""

    created_at: datetime
    # Which Source the run collected (spec-personal-sources): ``linkedin``, ``naukri``,
    # ``wellfound``, ``indeed`` or ``unstop``.
    source: str = "linkedin"
    status: Literal["starting", "running", "succeeded", "failed", "refused"]
    error_kind: str | None
    estimated_cost_usd: float | None
    cost_usd: float | None
    items: int | None
    ingested: int | None
    # The key the run was started on; null for a removed key (its cost stays in the totals)
    # and for an Unstop read.
    key_id: uuid.UUID | None = None
    key_label: str | None = None


class ProviderUsage(BaseModel):
    """My collection status, caps, this month's spend (pooled, and per key in ``keys``) and my
    latest 30 runs, newest first."""

    status: ProviderUsageStatus
    caps: ProviderUsageCaps
    month: ProviderUsageMonth
    keys: list[ProviderUsageKey] = []
    runs: list[ProviderUsageRun]


RefreshState = Literal["none", "queued", "running", "ingesting", "succeeded", "failed", "refused"]


RefreshSourceState = Literal[
    "waiting", "queued", "running", "ingesting", "succeeded", "failed", "skipped"
]
RefreshSourceId = Literal["linkedin", "naukri", "wellfound", "indeed", "unstop"]


class RefreshSourceStatus(BaseModel):
    """One source of the latest refresh. ``state``: ``waiting`` (not started yet), ``queued``,
    ``running``, ``ingesting``, ``succeeded`` (``found`` items, ``added`` Listings), ``failed``
    or ``skipped`` (``reason`` says why: ``cooldown``, ``in_progress``, ``monthly_cap``,
    ``no_key``...; ``ran_at`` / ``next_allowed_at`` say when it last ran and may again)."""

    source: RefreshSourceId
    label: str
    state: RefreshSourceState
    found: int | None
    added: int | None
    reason: str | None
    ran_at: datetime | None
    next_allowed_at: datetime | None
    # The key the source ran on (null for Unstop, a skipped source or a removed key).
    key_label: str | None = None


class RefreshPlanSource(BaseModel):
    """What a refresh would do with one source now. ``usd`` is what it adds to the cost:
    LinkedIn's estimate, or for Naukri, Wellfound and Indeed (``up_to``) the most a run can cost (the
    run's own cap; usually far less, because only new jobs are paid for). ``will_run`` false
    says why in ``reason`` (``cooldown``, ``in_progress``, ``monthly_cap``, ...)."""

    source: RefreshSourceId
    label: str
    usd: float
    up_to: bool
    will_run: bool
    reason: str | None
    ran_at: datetime | None
    next_allowed_at: datetime | None
    # The key it would run on (null when it would not run, and for Unstop).
    key_id: uuid.UUID | None = None
    key_label: str | None = None


class RefreshPlan(BaseModel):
    """What one click would do now: each source in the order it starts, the cost of the ones
    that would run (``total_usd``) and what is left of the month's spend cap. Sources I have
    turned off are not in it."""

    sources: list[RefreshPlanSource]
    total_usd: float
    # Pooled: the sum of what my usable keys have left this month.
    budget_left_usd: float
    usable_keys: int = 0


class RefreshStatus(BaseModel):
    """My latest refresh (all its sources as one) and whether "Refresh now" may start. The
    fields below describe it as a whole: ``state``, the first ``run_id``, when it ``started_at``
    and ``finished_at``, the sums ``found`` and ``added``; ``sources`` has one line per source.

    ``state``: ``none`` (no run yet), ``queued`` (starting), ``running`` (Apify is
    searching), ``ingesting`` (adding its Listings), ``succeeded``, ``failed`` or
    ``refused``. ``trigger`` is ``manual`` ("Refresh now") or ``scheduled`` (the daily run).
    ``found`` is the number of items the sources returned, ``added`` the Listings ingested
    (added or refreshed) that I can see. ``reason`` is the run's failure or refusal code. ``blocking_reason`` (when
    ``can_refresh`` is false) is ``in_progress``, a refusal code (``no_preferences``,
    ``no_consent``, ``paused``, ``exhausted``, ``disabled``, ``source_disabled``, ``no_key``,
    ``no_actor``, ``run_cap``, ``monthly_cap``, ``platform_cap``) or ``cooldown``;
    ``next_allowed_at`` is when the cooldown ends (null when none is running)."""

    state: RefreshState
    trigger: Literal["manual", "scheduled"] | None
    run_id: uuid.UUID | None
    started_at: datetime | None
    finished_at: datetime | None
    found: int | None
    added: int | None
    reason: str | None
    can_refresh: bool
    blocking_reason: str | None
    next_allowed_at: datetime | None
    sources: list[RefreshSourceStatus]
    plan: RefreshPlan


PersonalSourceId = Literal["naukri", "wellfound", "indeed", "unstop"]


class PersonalSourceOut(BaseModel):
    """One personal Source (spec-personal-sources) as I set it. ``paid``: it runs on my own
    Apify key and costs money (``estimated_run_usd`` a run, at most about
    ``estimated_monthly_usd`` a month at ``cadence_hours``); Unstop is free. Its jobs are
    private to me. ``last_status`` / ``last_error``: my latest run of it (``refused`` or
    ``failed`` with the reason, e.g. ``monthly_cap``, ``charge_below_minimum``); for Unstop
    ``last_run_at`` is the last shared read. ``incremental``: its runs pay only for jobs new
    since the last one (so ``estimated_run_usd`` is the most a run can cost, usually far less);
    ``hit_limit``: the last run returned exactly its limit (Naukri, Wellfound: the next run
    continues with the rest; Indeed has no memory to continue from, so some jobs may be missing)
    or, for Unstop, the last "Refresh now" read was partial (a page
    failed): there may be more jobs."""

    source: PersonalSourceId
    label: str
    enabled: bool
    paid: bool
    cadence_hours: int
    max_results: int
    estimated_run_usd: float
    estimated_monthly_usd: float
    last_run_at: datetime | None
    last_status: str | None
    last_error: str | None
    incremental: bool
    hit_limit: bool


class PersonalSourceList(BaseModel):
    sources: list[PersonalSourceOut]


class PersonalSourceUpdate(BaseModel):
    """Turn a personal Source on or off."""

    model_config = {"extra": "forbid"}

    enabled: bool
