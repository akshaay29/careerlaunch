"""tracker.service: Applications and their Status (FR-16, AD-7, AD-20, Story 4.1).

Services take the session and never commit; routers do. Every function takes ``owner_id``
from the auth context, and another Student's Application is a 404 (AD-5).

:func:`transition` is the only writer of ``applications.status``. It applies
:data:`TRANSITIONS`, writes the history row and publishes ``ApplicationClosed`` /
``ApplicationReopened`` in the caller's transaction.
"""

import base64
import binascii
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import InvalidInputError, InvalidTransitionError, NotFoundError
from app.core.events import AccountDeleting, ApplicationClosed, ApplicationReopened, publish
from app.modules.listings import service as listings_service
from app.modules.matching import service as matching_service
from app.modules.profile import service as profile_service
from app.modules.tracker import repo
from app.modules.tracker.models import Application, ApplicationStatusHistory

NOT_FOUND_DETAIL = "No such Application."
LISTING_NOT_FOUND_DETAIL = "No such Listing."
MAX_NOTES = 4000
# The earliest applied date accepted (a guard against typos such as year 0026).
MIN_APPLIED_ON = date(2000, 1, 1)
# spec-fresher-polish: a personal deadline or follow-up date at most this many days ahead.
MAX_PERSONAL_DATE_DAYS = 5 * 366

SAVED = "saved"
APPLIED = "applied"
INTERVIEW = "interview"
OFFER = "offer"
REJECTED = "rejected"
WITHDRAWN = "withdrawn"
STATUSES = (SAVED, APPLIED, INTERVIEW, OFFER, REJECTED, WITHDRAWN)
CLOSED = frozenset({REJECTED, WITHDRAWN})

# The forward moves. A closed Status (Rejected, Withdrawn) reopens only to the Status it was
# closed from (read from history); Offer is terminal.
TRANSITIONS: dict[str, tuple[str, ...]] = {
    SAVED: (APPLIED, WITHDRAWN),
    APPLIED: (INTERVIEW, REJECTED, WITHDRAWN),
    INTERVIEW: (OFFER, REJECTED, WITHDRAWN),
    OFFER: (),
}


class _Unset:
    """Marks a field left out of a partial update (``None`` means "clear it")."""


UNSET: Any = _Unset()


@dataclass(frozen=True)
class ApplicationView:
    """An Application with the Statuses it may move to next, whether its Listing is still
    there for the Student (exists, visible to them, not expired), and their local today."""

    application: Application
    allowed_next: tuple[str, ...]
    listing_available: bool
    today: date
    # The effective deadline while the Listing is available (``listings.service``), else the
    # snapshot deadline (AD-7).
    deadline: date | None
    # The Listing is the Student's own manual Listing (Story 4.3), and its private
    # description (only on single-Application responses; None in Tracker list rows).
    manual: bool = False
    description: str | None = None


async def _owned(
    session: AsyncSession, owner_id: uuid.UUID, application_id: uuid.UUID, *, lock: bool = False
) -> Application:
    application = await repo.get(session, owner_id, application_id, lock=lock)
    if application is None:
        # Another Student's id and an unknown id look the same (AD-5).
        raise NotFoundError(NOT_FOUND_DETAIL)
    return application


async def allowed_next(session: AsyncSession, application: Application) -> tuple[str, ...]:
    """The Statuses ``application`` may move to now. A closed Application may only go back
    to the Status it was closed from: the ``from_status`` of the latest history row that
    entered the closed Status."""
    if application.status in CLOSED:
        previous = await repo.status_before_closing(
            session, application.owner_id, application.id, application.status
        )
        return (previous,) if previous is not None else ()
    return TRANSITIONS.get(application.status, ())


Available = dict[uuid.UUID, listings_service.ListingFacts]


async def _available(
    session: AsyncSession,
    owner_id: uuid.UUID,
    applications: Iterable[Application],
    *,
    with_description: bool = False,
) -> Available:
    """``{listing_id: ListingFacts}`` (available or not, effective deadline, manual or not,
    and with ``with_description`` a manual Listing's description) of the Listings of
    ``applications`` visible to the owner, in one query (none when no Application references
    a Listing). A Listing is available when present with ``available`` True (not expired); the
    owner's own manual Listings are present even when expired."""
    listing_ids = {a.listing_id for a in applications if a.listing_id is not None}
    if not listing_ids:
        return {}
    return await listings_service.tracker_facts(
        session, owner_id, listing_ids, with_description=with_description
    )


def _deadline(application: Application, available: Available) -> date | None:
    """The Listing's effective deadline while it is available and has one, else the snapshot
    deadline (AD-7): a Listing that lost its deadline never hides the snapshot's."""
    if application.listing_id is not None:
        facts = available.get(application.listing_id)
        if facts is not None and facts.available and facts.deadline is not None:
            return facts.deadline
    return application.deadline


def _make_view(
    application: Application,
    allowed: tuple[str, ...],
    available: Available,
    today: date,
) -> ApplicationView:
    facts = available.get(application.listing_id) if application.listing_id else None
    return ApplicationView(
        application,
        allowed,
        facts is not None and facts.available,
        today,
        _deadline(application, available),
        manual=facts is not None and facts.manual,
        description=facts.description if facts is not None and facts.manual else None,
    )


async def _view(session: AsyncSession, application: Application) -> ApplicationView:
    available = await _available(
        session, application.owner_id, [application], with_description=True
    )
    return _make_view(
        application,
        await allowed_next(session, application),
        available,
        await _today(session, application.owner_id),
    )


async def save_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> tuple[ApplicationView, bool]:
    """Save a Listing the Student can see as an Application in Status Saved, with a snapshot
    of the Listing, a history row and a pin. Returns ``(view, created)``. A Listing already
    saved returns that Application unchanged and is not pinned again. A Listing that is not
    visible, expired or unknown raises :class:`NotFoundError` and writes nothing."""
    # FOR KEY SHARE: the Listing cannot be deleted between this check and the insert.
    if not await listings_service.lock_existing(session, [listing_id]):
        raise NotFoundError(listings_service.NOT_FOUND_DETAIL)
    item = await listings_service.get_listing(session, owner_id, listing_id)
    existing = await repo.get_by_listing(session, owner_id, listing_id)
    if existing is not None:
        return await _view(session, existing), False
    listing = item.listing
    now = clock.utcnow()
    application = await repo.insert_application(
        session,
        owner_id=owner_id,
        listing_id=listing_id,
        status=SAVED,
        title=listing.title,
        company=listing.company,
        url=listing.url,
        deadline=listing.deadline,
        now=now,
    )
    if application is None:
        # A concurrent save of the same Listing won the unique key; it holds the pin.
        existing = await repo.get_by_listing(session, owner_id, listing_id)
        if existing is None:
            raise NotFoundError(NOT_FOUND_DETAIL)
        return await _view(session, existing), False
    await repo.insert_history(
        session,
        application_id=application.id,
        owner_id=owner_id,
        from_status=None,
        to_status=SAVED,
        changed_at=now,
    )
    await listings_service.pin(session, listing_id)
    return await _view(session, application), True


async def _timezone(session: AsyncSession, owner_id: uuid.UUID) -> str:
    """The Student's Preferences time zone as a valid IANA name (default Asia/Kolkata)."""
    prefs = await profile_service.get_preferences(session, owner_id)
    return clock.zone(prefs.timezone if prefs is not None else None).key


async def _today(session: AsyncSession, owner_id: uuid.UUID) -> date:
    """Today in the Student's Preferences time zone (default Asia/Kolkata)."""
    return clock.local_day(await _timezone(session, owner_id))


async def transition(
    session: AsyncSession, owner_id: uuid.UUID, application_id: uuid.UUID, to_status: str
) -> ApplicationView:
    """Move an Application to ``to_status`` if the transition table allows it, else raise
    :class:`InvalidTransitionError` (409) naming the allowed next Statuses; the same Status is
    never allowed. The row is locked (``FOR UPDATE``) so concurrent transitions serialise.
    Writes the history row, bumps ``updated_at``, sets ``applied_on`` to today on entering
    Applied when it is empty, and publishes ``ApplicationClosed`` / ``ApplicationReopened``,
    all in the caller's transaction."""
    application = await _owned(session, owner_id, application_id, lock=True)
    current = application.status
    allowed = await allowed_next(session, application)
    if to_status not in allowed:
        raise InvalidTransitionError(current, to_status, list(allowed))

    now = clock.utcnow()
    values: dict[str, Any] = {"status": to_status, "updated_at": now}
    if to_status == APPLIED and application.applied_on is None:
        values["applied_on"] = await _today(session, owner_id)
    application = await repo.update_application(session, owner_id, application_id, **values)
    await repo.insert_history(
        session,
        application_id=application_id,
        owner_id=owner_id,
        from_status=current,
        to_status=to_status,
        changed_at=now,
    )
    if to_status in CLOSED:
        await publish(
            session,
            ApplicationClosed(
                owner_id=owner_id,
                application_id=application_id,
                listing_id=application.listing_id,
            ),
        )
    elif current in CLOSED:
        await publish(
            session,
            ApplicationReopened(
                owner_id=owner_id,
                application_id=application_id,
                listing_id=application.listing_id,
            ),
        )
    return await _view(session, application)


async def update_details(
    session: AsyncSession,
    owner_id: uuid.UUID,
    application_id: uuid.UUID,
    *,
    notes: str | None = UNSET,
    applied_on: date | None = UNSET,
    resume_id: uuid.UUID | None = UNSET,
    personal_deadline: date | None = UNSET,
    follow_up_on: date | None = UNSET,
) -> ApplicationView:
    """Partially update the notes, the applied date, the Resume version used and
    (spec-fresher-polish) the Student's own deadline and follow-up date (from 2000-01-01 to
    5 years ahead, else 422; None clears); a field left :data:`UNSET` is kept. Never changes ``status``. Notes are trimmed (empty clears
    them; over 4,000 characters is a 422). The applied date may not be after today in the
    Student's time zone (422). The Resume must be one of the Student's own (422); None clears
    it."""
    application = await _owned(session, owner_id, application_id, lock=True)
    values: dict[str, Any] = {}
    if notes is not UNSET:
        text = notes.strip() if notes is not None else ""
        if len(text) > MAX_NOTES:
            raise InvalidInputError(
                ["body", "notes"], f"Notes must be {MAX_NOTES} characters or fewer."
            )
        values["notes"] = text or None
    if applied_on is not UNSET:
        if applied_on is not None and applied_on > await _today(session, owner_id):
            raise InvalidInputError(
                ["body", "applied_on"], "The applied date cannot be in the future."
            )
        if applied_on is not None and applied_on < MIN_APPLIED_ON:
            raise InvalidInputError(
                ["body", "applied_on"], "The applied date cannot be before 1 Jan 2000."
            )
        values["applied_on"] = applied_on
    if resume_id is not UNSET:
        if resume_id is not None and not await profile_service.owns_resume(
            session, owner_id, resume_id
        ):
            raise InvalidInputError(["body", "resume_id"], "No such Resume version.")
        values["resume_id"] = resume_id
    for name, value in (("personal_deadline", personal_deadline), ("follow_up_on", follow_up_on)):
        if value is UNSET:
            continue
        if value is not None:
            latest = await _today(session, owner_id) + timedelta(days=MAX_PERSONAL_DATE_DAYS)
            if not MIN_APPLIED_ON <= value <= latest:
                raise InvalidInputError(
                    ["body", name], "The date must be from 1 Jan 2000 to 5 years from today."
                )
        values[name] = value
    if values:
        values["updated_at"] = clock.utcnow()
        try:
            async with session.begin_nested():
                application = await repo.update_application(
                    session, owner_id, application_id, **values
                )
        except IntegrityError:
            # The Resume was deleted between the ownership check and the write.
            raise InvalidInputError(["body", "resume_id"], "No such Resume version.") from None
    return await _view(session, application)


async def delete_application(
    session: AsyncSession, owner_id: uuid.UUID, application_id: uuid.UUID
) -> None:
    """Delete an Application (its history cascades) and release its pin on the Listing when
    the Listing still exists. When that Listing is the Student's own manual Listing it is
    deleted too (its scores cascade). An Application that was not already closed publishes
    ``ApplicationClosed`` first, all in the same transaction."""
    application = await _owned(session, owner_id, application_id, lock=True)
    if application.status not in CLOSED:
        await publish(
            session,
            ApplicationClosed(
                owner_id=owner_id,
                application_id=application_id,
                listing_id=application.listing_id,
            ),
        )
    deleted = await repo.delete_application(session, owner_id, application_id)
    if deleted is None:
        raise NotFoundError(NOT_FOUND_DETAIL)
    (listing_id,) = deleted
    if listing_id is not None:
        await _unpin_existing(session, [listing_id])
        # The Student's own manual Listing exists only for this Application (Story 4.3): it
        # goes too, with its scores. A pool Listing is never deleted here.
        await listings_service.delete_manual_listing(session, owner_id, listing_id)


async def delete_manual_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> None:
    """Delete the Student's own manual Listing (a job they added from another site). A manual
    Listing and its Application are one job: when the Student has an Application for it, that
    Application is deleted through :func:`delete_application` (history, ``ApplicationClosed``,
    unpin), which deletes the Listing too; otherwise only the Listing goes (its scores
    cascade). Anything that is not the caller's own manual Listing (a pool Listing, another
    Student's, an unknown id, or one deleted meanwhile) is a :class:`NotFoundError` ("No such
    Listing.") that tells nothing. Never commits.

    Concurrency: the Student's manual-add lock is held first, so an add (or re-add of the
    same link) and this delete run one after the other. A save of the Listing from another
    tab does not take that lock, so the untracked delete is one ``DELETE ... AND pin_count
    = 0``: a save that pins the Listing first makes it wait and then match nothing, and the
    Application it created is re-read and deleted through :func:`delete_application`. Lock
    order is always the Application, then the Listing; the Listing is never locked first."""
    await listings_service.lock_manual_adds(session, owner_id)
    if not await listings_service.is_own_manual_listing(session, owner_id, listing_id):
        raise NotFoundError(LISTING_NOT_FOUND_DETAIL)
    application = await repo.get_by_listing(session, owner_id, listing_id)
    if application is None:
        if await listings_service.delete_untracked_manual_listing(session, owner_id, listing_id):
            return
        # Pinned meanwhile (a save committed while this waited), or deleted meanwhile.
        if not await listings_service.is_own_manual_listing(session, owner_id, listing_id):
            raise NotFoundError(LISTING_NOT_FOUND_DETAIL)
        application = await repo.get_by_listing(session, owner_id, listing_id)
        if application is None:
            raise NotFoundError(LISTING_NOT_FOUND_DETAIL)
    try:
        await delete_application(session, owner_id, application.id)
    except NotFoundError:
        # The Application was deleted meanwhile (and the Listing with it).
        raise NotFoundError(LISTING_NOT_FOUND_DETAIL) from None


async def delete_unused_manual_listings(session: AsyncSession, owner_id: uuid.UUID) -> int:
    """Delete the Student's own manual Listings that no Application of theirs holds (a
    cleanup: deleting an Application already deletes its manual Listing); returns how many.
    The candidates are the unpinned ones (``listings`` never reads this module's table),
    checked against the Student's Applications too. Never commits."""
    candidates = await listings_service.unpinned_manual_listing_ids(session, owner_id)
    tracked = await repo.ids_for_listings(session, owner_id, candidates)
    unused = [listing_id for listing_id in candidates if listing_id not in tracked]
    return await listings_service.delete_manual_listings(session, owner_id, unused)


async def _unpin_existing(session: AsyncSession, listing_ids: list[uuid.UUID]) -> None:
    """Release one pin on each Listing that still exists (each locked first)."""
    for listing_id in await listings_service.lock_existing(session, listing_ids):
        await listings_service.unpin(session, listing_id)


async def on_account_deleting(session: AsyncSession, event: AccountDeleting) -> None:
    """The account is being deleted and its Applications go with it (cascade): release
    their Listing pins in the deleting transaction, so those Listings can be evicted again."""
    await _unpin_existing(session, await repo.listing_ids(session, event.owner_id))


async def get_application(
    session: AsyncSession, owner_id: uuid.UUID, application_id: uuid.UUID
) -> ApplicationView:
    return await _view(session, await _owned(session, owner_id, application_id))


async def history(
    session: AsyncSession, owner_id: uuid.UUID, application_id: uuid.UUID
) -> list[ApplicationStatusHistory]:
    """The Application's Status changes, newest first."""
    await _owned(session, owner_id, application_id)
    return await repo.history(session, owner_id, application_id)


async def application_for_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> uuid.UUID | None:
    """The id of the owner's Application for ``listing_id``, or None."""
    application = await repo.get_by_listing(session, owner_id, listing_id)
    return application.id if application is not None else None


# --------------------------------------------------------------------------- the Tracker (4.2)

INVALID_CURSOR = "The cursor is not valid. Start again without a cursor."
MAX_COMPANY_CHARS = 100
DEFAULT_PAGE = 20
MAX_PAGE = 50
DEFAULT_DEADLINE_DAYS = 30
MAX_DEADLINE_DAYS = 180
MAX_UPCOMING = 20
# The most open Applications read for the deadlines section (newest saved first).
MAX_DEADLINE_CANDIDATES = 500
# Statuses whose deadline still matters.
DEADLINE_STATUSES = (SAVED, APPLIED, INTERVIEW)
MAX_LISTING_IDS = 50

DateBy = Literal["saved", "applied"]


@dataclass(frozen=True)
class TrackerItem:
    """One Tracker row: the Application view plus the Student's STORED Match Score of its
    Listing (None when there is none or the Listing is no longer available)."""

    view: ApplicationView
    score: int | None


@dataclass(frozen=True)
class TrackerPage:
    items: list[TrackerItem]
    total: int
    next_cursor: str | None


@dataclass(frozen=True)
class UpcomingDeadline:
    application: Application
    deadline: date
    days_left: int
    in_pool: bool
    # spec-fresher-polish: "listing" (the job's deadline), "personal" or "follow_up".
    kind: str = "listing"


def encode_cursor(application: Application) -> str:
    raw = f"{application.created_at.isoformat()}|{application.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """The ``(created_at, id)`` keyset of an opaque cursor; 422 when it is not one."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        stamp, application_id = raw.split("|")
        at = datetime.fromisoformat(stamp)
        if at.tzinfo is None:
            raise ValueError("naive timestamp")
        return at, uuid.UUID(application_id)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise InvalidInputError(["query", "cursor"], INVALID_CURSOR) from exc


def _company_filter(company: str | None) -> str | None:
    if company is None:
        return None
    text = company.strip()
    if not 1 <= len(text) <= MAX_COMPANY_CHARS:
        raise InvalidInputError(
            ["query", "company"],
            f"The company filter must be 1 to {MAX_COMPANY_CHARS} characters.",
        )
    return text


async def _allowed_next_many(
    session: AsyncSession, owner_id: uuid.UUID, applications: list[Application]
) -> dict[uuid.UUID, tuple[str, ...]]:
    """Batch :func:`allowed_next`: at most one history query for the whole page."""
    closed = [(a.id, a.status) for a in applications if a.status in CLOSED]
    previous = await repo.statuses_before_closing(session, owner_id, closed)
    allowed: dict[uuid.UUID, tuple[str, ...]] = {}
    for a in applications:
        if a.status in CLOSED:
            before = previous.get(a.id)
            allowed[a.id] = (before,) if before is not None else ()
        else:
            allowed[a.id] = TRANSITIONS.get(a.status, ())
    return allowed


def _local_midnight(day: date, timezone: str) -> datetime:
    """The UTC instant at which ``day`` starts in ``timezone`` (an unknown zone falls back to
    the default, as everywhere else)."""
    try:
        return datetime.combine(day, time(0), clock.zone(timezone)).astimezone(UTC)
    except OverflowError:
        raise InvalidInputError(["query", "date_from"], "The date is out of range.") from None


async def list_applications(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    statuses: Iterable[str] = (),
    company: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    date_by: DateBy = "saved",
    limit: int = DEFAULT_PAGE,
    cursor: str | None = None,
) -> TrackerPage:
    """The Student's Applications matching every given filter, ``created_at DESC, id DESC``,
    with ``total`` counting all matching rows. ``company`` is a case-insensitive substring of
    the snapshot company (trimmed, 1 to 100 characters, else 422). The date range (inclusive)
    applies to the save date in the Student's time zone (``saved``) or to ``applied_on``
    (``applied``); ``date_from`` after ``date_to`` is a 422, as is an invalid cursor.

    Each row carries the effective deadline while its Listing is available (else the
    snapshot) and the STORED Match Score of an available Listing (never computed here). A
    fixed number of queries per page, never one per row: preferences, the page, the count,
    closed-Status history, Listing availability and deadlines, and stored scores."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise InvalidInputError(["query", "date_from"], "The start date is after the end date.")
    after = decode_cursor(cursor) if cursor else None
    limit = max(1, min(limit, MAX_PAGE))
    timezone = await _timezone(session, owner_id)
    saved = date_by == "saved"
    filters = repo.ListFilters(
        statuses=tuple(dict.fromkeys(statuses)),
        company=_company_filter(company),
        saved_from=_local_midnight(date_from, timezone) if saved and date_from else None,
        saved_before=(
            _local_midnight(date_to + timedelta(days=1), timezone)
            if saved and date_to and date_to < date.max
            else None
        ),
        applied_from=date_from if not saved else None,
        applied_to=date_to if not saved else None,
    )
    rows = await repo.list_page(session, owner_id, filters, limit=limit + 1, after=after)
    page = rows[:limit]
    total = await repo.count(session, owner_id, filters)
    allowed = await _allowed_next_many(session, owner_id, page)
    available = await _available(session, owner_id, page)
    in_pool_ids = [lid for lid, facts in available.items() if facts.available]
    scores = (
        await matching_service.stored_scores(session, owner_id, in_pool_ids)
        if in_pool_ids
        else {}
    )
    today = clock.local_day(timezone)
    items = []
    for a in page:
        view = _make_view(a, allowed[a.id], available, today)
        in_pool = view.listing_available
        score = scores.get(a.listing_id) if in_pool and a.listing_id is not None else None
        items.append(TrackerItem(view, score))
    next_cursor = encode_cursor(page[-1]) if len(rows) > limit else None
    return TrackerPage(items, total, next_cursor)


async def upcoming_deadlines(
    session: AsyncSession, owner_id: uuid.UUID, *, days: int = DEFAULT_DEADLINE_DAYS
) -> list[UpcomingDeadline]:
    """The Student's Saved, Applied and Interview Applications with a date from today to
    today + ``days`` (1 to 180, else 422) in their time zone, one row per date, by date then
    title (then kind), at most 20: the deadline (effective while the Listing is available,
    else the snapshot; ``listing``), and (spec-fresher-polish) the Student's own deadline
    (``personal``) and follow-up date (``follow_up``). SQL drops rows with no date in the
    window (bar those still referencing a Listing) and reads at most 500 candidates (newest
    saved first) before one effective-deadline lookup."""
    if not 1 <= days <= MAX_DEADLINE_DAYS:
        raise InvalidInputError(["query", "days"], f"Days must be 1 to {MAX_DEADLINE_DAYS}.")
    today = await _today(session, owner_id)
    last = today + timedelta(days=days)
    applications = await repo.deadline_candidates(
        session,
        owner_id,
        DEADLINE_STATUSES,
        first=today,
        last=last,
        limit=MAX_DEADLINE_CANDIDATES,
    )
    available = await _available(session, owner_id, applications)
    upcoming = []
    for a in applications:
        facts = available.get(a.listing_id) if a.listing_id is not None else None
        in_pool = facts is not None and facts.available
        dates = (
            ("listing", _deadline(a, available)),
            ("personal", a.personal_deadline),
            ("follow_up", a.follow_up_on),
        )
        for kind, day in dates:
            if day is not None and today <= day <= last:
                upcoming.append(UpcomingDeadline(a, day, (day - today).days, in_pool, kind))
    order = {"listing": 0, "personal": 1, "follow_up": 2}
    upcoming.sort(
        key=lambda u: (
            u.deadline, u.application.title.casefold(), u.application.id, order[u.kind]
        )
    )
    return upcoming[:MAX_UPCOMING]


# The "Applied this week" window: today and the 6 days before it (Student's time zone).
APPLIED_WINDOW_DAYS = 7


@dataclass(frozen=True)
class TrackerSummary:
    """Counts for the dashboard: every Status in lifecycle order (zeros included), the
    total, and the Applications applied within the last 7 days."""

    counts: list[tuple[str, int]]
    total: int
    applied_last_7_days: int


async def summary(session: AsyncSession, owner_id: uuid.UUID) -> TrackerSummary:
    """The Student's Application counts per Status and how many they applied to in the last
    7 days (today − 6 … today in their time zone, by the applied date, whatever the Status
    now). Three queries: the grouped count, preferences (time zone) and the applied count."""
    by_status = await repo.count_by_status(session, owner_id)
    today = await _today(session, owner_id)
    applied = await repo.count_applied_between(
        session, owner_id, today - timedelta(days=APPLIED_WINDOW_DAYS - 1), today
    )
    counts = [(status, by_status.get(status, 0)) for status in STATUSES]
    return TrackerSummary(counts, sum(n for _, n in counts), applied)


async def applications_for_listings(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Iterable[uuid.UUID]
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """``(listing_id, application_id)`` for each given Listing the Student has saved, in
    request order. At most 50 distinct ids (de-duplicated first), else 422."""
    ids = list(dict.fromkeys(listing_ids))
    if len(ids) > MAX_LISTING_IDS:
        raise InvalidInputError(
            ["query", "ids"], f"Ask for at most {MAX_LISTING_IDS} Listings at a time."
        )
    found = await repo.ids_for_listings(session, owner_id, ids)
    return [(lid, found[lid]) for lid in ids if lid in found]


# --------------------------------------------------------------------------- manual jobs (4.3)

MANUAL_STALE_REASON = "manual_listing"


async def add_external_job(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    url: str | None,
    title: str | None,
    company: str | None,
    location: str | None,
    job_type: Literal["internship", "full_time"] | None,
    deadline: date | None,
    description: str | None,
) -> tuple[ApplicationView, bool]:
    """A job found on another site (FR-18): a manual Listing private to the Student
    (``listings.service.create_manual_listing``, which validates and never fetches the link),
    saved as an Application in Saved (:func:`save_listing`: snapshot and pin), and the
    Student's scores marked stale on the priority queue so it gets a Match Score. Returns
    ``(view, created)``. A link the Student already added returns that Application unchanged
    (``created`` False, even when its Listing expired) and marks nothing; a link whose manual
    Listing has no Application gets a new Listing. In the caller's transaction; never
    commits."""
    fields: dict[str, Any] = {
        "url": url,
        "title": title,
        "company": company,
        "location": location,
        "job_type": job_type,
        "deadline": deadline,
        "description": description,
    }
    listing_id, reused = await listings_service.create_manual_listing(
        session, owner_id, **fields
    )
    if reused:
        # The link was added before: its Application as it is (even if the Listing expired).
        existing = await repo.get_by_listing(session, owner_id, listing_id)
        if existing is not None:
            return await _view(session, existing), False
        listing_id, _ = await listings_service.create_manual_listing(
            session, owner_id, **fields, reuse_existing=False
        )
    view, created = await save_listing(session, owner_id, listing_id)
    if created:
        await matching_service.mark_stale(
            session, owner_ids=[owner_id], reason=MANUAL_STALE_REASON, priority=True
        )
    return view, created
