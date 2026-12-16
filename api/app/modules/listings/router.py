"""listings router (mounted under ``/api/v1``; a valid token is required by ``app.main``).

Browsing the shared Listing pool (FR-6, FR-7): a page of Listings visible to the Student
(the pool plus their own private Listings), not expired, newest first; and one Listing by id
(404 for anything not visible). Also the Student's collection usage (Story 2.4), and "Refresh
now": ``POST /listings/refresh`` starts a collection run on the Student's own key now (the
service commits its own short transactions), ``GET /listings/refresh`` is its status.
``PUT /personal-sources/{source}`` (spec-personal-sources) commits the Student's toggle.
Nothing else here commits.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, current_actor
from app.core.clock import utcnow
from app.core.db import get_session
from app.modules.listings import personal, service
from app.modules.listings.schemas import (
    ListingDetail,
    ListingList,
    ListingOut,
    ListingSearchResults,
    ManualListingList,
    ManualListingOut,
    PersonalSourceId,
    PersonalSourceList,
    PersonalSourceOut,
    PersonalSourceUpdate,
    ProviderUsage,
    ProviderUsageCaps,
    ProviderUsageKey,
    ProviderUsageMonth,
    ProviderUsageRun,
    ProviderUsageStatus,
    RefreshPlan,
    RefreshPlanSource,
    RefreshSourceStatus,
    RefreshStatus,
    SourceList,
    SourceOut,
)

router = APIRouter(tags=["listings"])

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentActor = Annotated[Actor, Depends(current_actor)]

_PROBLEM = {"content": {"application/problem+json": {}}}


def _out(item: service.BrowseItem) -> ListingOut:
    return ListingOut.from_listing(item.listing, item.source_label)


@router.get(
    "/listings",
    response_model=ListingList,
    operation_id="listListings",
    responses={422: {"description": "The cursor or limit is invalid", **_PROBLEM}},
)
async def list_listings(
    actor: CurrentActor,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> ListingList:
    """Listings you can see (the shared pool and your own private ones), newest first."""
    page = await service.browse(session, actor.id, limit=limit, cursor=cursor)
    return ListingList(items=[_out(i) for i in page.items], next_cursor=page.next_cursor)


@router.get("/listings/sources", response_model=SourceList, operation_id="listSources")
async def list_sources(session: Session) -> SourceList:
    """Every Source of Listings (LinkedIn, company career boards on public ATS APIs,
    remote-job aggregators, Manual), with its kind and site, for the feed's Source filter and
    attribution."""
    return SourceList(
        items=[
            SourceOut(
                id=s.id, label=s.label, kind=s.kind,  # type: ignore[arg-type]
                enabled=s.enabled, home_url=s.home_url,
            )
            for s in await service.list_sources(session)
        ]
    )


async def _refresh_status(session: AsyncSession, owner_id: uuid.UUID) -> RefreshStatus:
    view = await service.refresh_status(session, owner_id)
    now = utcnow()
    head = service.summarise(view.runs, now)
    return RefreshStatus(
        state=head.state,  # type: ignore[arg-type]
        trigger=head.trigger,  # type: ignore[arg-type]
        run_id=head.run_id,
        started_at=head.started_at,
        finished_at=head.finished_at,
        found=head.found,
        added=head.added,
        reason=head.reason,
        can_refresh=view.blocking_reason is None,
        blocking_reason=view.blocking_reason,
        next_allowed_at=view.next_allowed_at,
        sources=[
            RefreshSourceStatus(
                source=line.source,  # type: ignore[arg-type]
                label=line.label,
                state=line.state,  # type: ignore[arg-type]
                found=line.found,
                added=line.added,
                reason=line.reason,
                ran_at=line.ran_at,
                next_allowed_at=line.next_allowed_at,
                key_label=line.key_label,
            )
            for line in view.lines
        ],
        plan=RefreshPlan(
            sources=[
                RefreshPlanSource(
                    source=p.source,  # type: ignore[arg-type]
                    label=p.label,
                    usd=float(p.usd),
                    up_to=p.up_to,
                    will_run=p.will_run,
                    reason=p.reason,
                    ran_at=p.ran_at,
                    next_allowed_at=p.next_allowed_at,
                    key_id=p.key_id,
                    key_label=p.key_label,
                )
                for p in view.plan
            ],
            total_usd=float(view.total_usd),
            budget_left_usd=float(view.budget_left_usd),
            usable_keys=view.usable_keys,
        ),
    )


# Declared before `/listings/{listing_id}` so "refresh" is not read as an id.
@router.get("/listings/refresh", response_model=RefreshStatus, operation_id="getRefreshStatus")
async def get_refresh_status(actor: CurrentActor, session: Session) -> RefreshStatus:
    """My latest refresh (manual, covering every source I have on, or the scheduled LinkedIn
    run), one line per source, what a new "Refresh now" would cost and do (``plan``), and
    whether it may start (``can_refresh``; if not, ``blocking_reason`` says why). Poll it while
    a run is in flight."""
    return await _refresh_status(session, actor.id)


@router.post(
    "/listings/refresh",
    response_model=RefreshStatus,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="refreshListings",
    responses={
        409: {
            "description": "Nothing could start (problem type refresh-refused): `reason` is "
            "`in_progress` (with the `run_id` in flight) or a refusal code such as "
            "`no_key`, `no_consent`, `no_preferences`, `paused` or `monthly_cap` (LinkedIn's "
            "reason first)",
            **_PROBLEM,
        },
        429: {
            "description": "Nothing could start, LinkedIn within 6 hours of its last run "
            "(problem type refresh-cooldown): "
            "`retry_after` seconds, `next_allowed_at` and a Retry-After header",
            **_PROBLEM,
        },
    },
)
async def refresh_listings(actor: CurrentActor, session: Session) -> RefreshStatus:
    """Refresh now: start a collection of LinkedIn, and of each of Naukri, Wellfound, Indeed
    and Unstop that I have turned on, on my own Apify key, within my spend caps, scoped to my Preferences.
    Each source keeps its own cooldown (LinkedIn 6 hours, Naukri, Wellfound and Indeed 2, Unstop 1) and
    runs one at a time; one that cannot start is skipped, with the reason in ``sources``. What
    does not fit the monthly cap is skipped, never run over it. Answers with the status; poll
    ``GET /listings/refresh`` for progress."""
    # Release the request session's connection (the actor lookup's read-only transaction)
    # before the service's own short transactions and its Apify call; the status read below
    # begins a new one.
    await session.rollback()
    await service.refresh_for_owner(actor.id)
    return await _refresh_status(session, actor.id)


# Declared before `/listings/{listing_id}` so "search" is not read as an id.
@router.get(
    "/listings/search",
    response_model=ListingSearchResults,
    operation_id="searchListings",
    responses={422: {"description": "The query, limit or offset is invalid", **_PROBLEM}},
)
async def search_listings(
    actor: CurrentActor,
    session: Session,
    q: Annotated[str, Query(max_length=service.SEARCH_MAX_QUERY_CHARS)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=service.SEARCH_MAX_OFFSET)] = 0,
) -> ListingSearchResults:
    """Keyword search over the Listings you can see (the shared pool and your own private
    ones), not expired, best match first. All words must match (as prefixes); close
    misspellings still match. ``q`` needs 2 to 100 characters with letters or digits."""
    page = await service.search(session, actor.id, query=q, limit=limit, offset=offset)
    return ListingSearchResults(items=[_out(i) for i in page.items], next_offset=page.next_offset)


# A literal path: declared before ``/listings/{listing_id}`` (routes match in order).
@router.get(
    "/listings/manual",
    response_model=ManualListingList,
    operation_id="listManualListings",
    responses={422: {"description": "The cursor or limit is invalid", **_PROBLEM}},
)
async def list_manual_listings(
    actor: CurrentActor,
    session: Session,
    include_expired: bool = False,
    limit: Annotated[int, Query(ge=1, le=service.MANUAL_PAGE_MAX)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> ManualListingList:
    """The jobs I added from another site (my manual Listings), newest first; expired ones
    too with ``include_expired``. Only my own: never a shared Listing or another Student's."""
    page = await service.list_manual_listings(
        session, actor.id, include_expired=include_expired, limit=limit, cursor=cursor
    )
    return ManualListingList(
        items=[
            ManualListingOut(
                id=listing.id,
                source="manual",
                title=listing.title,
                company=listing.company,
                url=listing.url,
                first_seen_at=listing.first_seen_at,
                expired=listing.expired_at is not None,
                tracked=listing.pin_count > 0,
            )
            for listing in page.items
        ],
        next_cursor=page.next_cursor,
    )


@router.get(
    "/listings/{listing_id}",
    response_model=ListingDetail,
    operation_id="getListing",
    responses={404: {"description": "No such Listing for this Student", **_PROBLEM}},
)
async def get_listing(
    listing_id: uuid.UUID, actor: CurrentActor, session: Session
) -> ListingDetail:
    """One Listing you can see, with its stored description (``description`` null = not
    saved yet; open the source)."""
    item = await service.get_listing(session, actor.id, listing_id, with_description=True)
    return ListingDetail.from_detail(item.listing, item.source_label)


def _usd(value: object) -> float | None:
    return None if value is None else float(value)  # type: ignore[arg-type]


@router.get("/provider-usage", response_model=ProviderUsage, operation_id="getProviderUsage")
async def get_provider_usage(actor: CurrentActor, session: Session) -> ProviderUsage:
    """My collection status, spend caps, this month's spend and latest runs. Never run ids,
    search parameters or tokens."""
    usage = await service.provider_usage(session, actor.id)
    return ProviderUsage(
        status=ProviderUsageStatus(
            status=usage.status.status,
            reason=usage.status.reason,
            exhausted_until=usage.status.exhausted_until,
        ),
        caps=ProviderUsageCaps(
            per_run_usd=float(usage.caps.per_run_usd),
            monthly_usd=float(usage.caps.monthly_usd),
            is_default=usage.caps.is_default,
        ),
        month=ProviderUsageMonth(
            spent_usd=float(usage.month.spent),
            committed_usd=float(usage.month.committed),
            monthly_cap_usd=float(usage.pool.monthly_cap_total),
            budget_left_usd=float(usage.pool.budget_left),
        ),
        keys=[
            ProviderUsageKey(
                id=k.id,
                label=k.key.label,
                slot=k.key.slot,
                enabled=k.key.enabled,
                status=k.key.status,  # type: ignore[arg-type]
                usable=k.usable,
                monthly_cap_usd=float(k.cap),
                spent_usd=float(k.spent),
                committed_usd=float(k.committed),
                remaining_usd=float(k.remaining),
            )
            for k in usage.pool.keys
        ],
        runs=[
            ProviderUsageRun(
                created_at=run.created_at,
                source="linkedin" if run.purpose == service.PURPOSE_JOBS else run.purpose,
                status=run.status,  # type: ignore[arg-type]
                error_kind=run.error_kind,
                estimated_cost_usd=_usd(run.estimated_cost_usd),
                cost_usd=_usd(run.cost_usd),
                items=run.items,
                ingested=run.ingested,
                key_id=run.key_id if usage.pool.get(run.key_id) is not None else None,
                key_label=(
                    key.key.label if (key := usage.pool.get(run.key_id)) is not None else None
                ),
            )
            for run in usage.runs
        ],
    )


# --------------------------------------------------------------------------- personal sources


def _personal_out(view: personal.SourceView) -> PersonalSourceOut:
    spec = view.spec
    return PersonalSourceOut(
        source=spec.source,  # type: ignore[arg-type]
        label=spec.label,
        enabled=view.enabled,
        paid=spec.paid,
        cadence_hours=int(spec.cadence.total_seconds() // 3600),
        max_results=spec.max_items,
        estimated_run_usd=float(spec.estimated_run_usd),
        estimated_monthly_usd=float(spec.estimated_monthly_usd),
        last_run_at=view.last_run_at,
        last_status=view.last_status,
        last_error=view.last_error,
        incremental=spec.incremental,
        hit_limit=view.hit_limit,
    )


@router.get(
    "/personal-sources", response_model=PersonalSourceList, operation_id="listPersonalSources"
)
async def list_personal_sources(actor: CurrentActor, session: Session) -> PersonalSourceList:
    """My personal job sources (Naukri, Wellfound, Indeed, Unstop): each off until I turn it on, its
    jobs private to me."""
    views = await personal.list_for_owner(session, actor.id)
    return PersonalSourceList(sources=[_personal_out(v) for v in views])


@router.put(
    "/personal-sources/{source}",
    response_model=PersonalSourceOut,
    operation_id="setPersonalSource",
    responses={status.HTTP_409_CONFLICT: _PROBLEM},
)
async def set_personal_source(
    source: PersonalSourceId,
    body: PersonalSourceUpdate,
    actor: CurrentActor,
    session: Session,
) -> PersonalSourceOut:
    """Turn one personal source on or off. Naukri, Wellfound and Indeed run on my own Apify key: 409
    (``reason`` ``no_key`` or ``no_consent``) without a connected key or provider-run
    consent. Off: its jobs leave my feed (saved ones stay)."""
    view = await personal.set_enabled(session, actor.id, source, body.enabled)
    await session.commit()
    return _personal_out(view)
