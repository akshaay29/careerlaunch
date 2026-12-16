"""Personal sources (spec-personal-sources): Naukri, Wellfound, Indeed and Unstop, turned on by a
Student for their own job search. Every Listing they bring is private to that Student.

* :data:`SPECS`: each Source's cadence, run size, per-run cost cap and prices (the Settings
  estimate).
* The toggles (``app.personal_sources``): :func:`list_for_owner`, :func:`set_enabled`. A paid
  Source needs the Student's Apify key and ``provider_runs`` consent to be turned on; turning
  any Source off expires its unpinned Listings of that Student.
* :func:`sweep` (the hourly ``listings.personal_sources_sweep``): enqueues
  ``listings.collect_naukri`` / ``listings.collect_wellfound`` / ``listings.collect_indeed`` for
  every Student whose Source is due (one run per 12-hour slot / per day, never again within 7 days of an actor refusing
  the cost cap as below its minimum), and ``listings.collect_unstop`` when Unstop is due.
* :func:`collect_for_owner`: one Naukri / Wellfound run for a Student through
  ``service.start_provider_run`` (the same caps, gate, poll and ingest as LinkedIn).
* :func:`search_window` (spec-refresh-incremental): what a Naukri / Wellfound run asks for, so
  that it pays only for postings new since the Student's last successful run: a per-Student
  incremental state for Naukri, a ``fromDate`` for Wellfound. Their Listings expire by age
  (:data:`INCREMENTAL_POSTED_DAYS`), never because an incremental run did not return them.
* :func:`private_drafts` and :func:`relevant`: what every personal draft goes through before
  ``service.ingest_drafts(..., private=True)``: the relevance filter, then the Student's
  own ``source_job_id`` prefix (``<owner hex>:<job id>``), so one Student's row is never
  another's.
"""

import logging
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import get_sessionmaker
from app.core.errors import ConflictError
from app.core.jobs import enqueue, job_pending
from app.core.ops import record_event
from app.modules.accounts import service as accounts_service
from app.modules.accounts.consent_text import ConsentPurpose
from app.modules.listings import jobtype, relevance, repo
from app.modules.listings.models import ProviderRun
from app.modules.listings.tasks import (
    COLLECT_INDEED,
    COLLECT_NAUKRI,
    COLLECT_UNSTOP,
    COLLECT_WELLFOUND,
)
from app.ports.source_adapter import (
    APIFY_PERSONAL_SOURCES,
    INDEED_SOURCE,
    MAX_SOURCE_JOB_ID_CHARS,
    NAUKRI_SOURCE,
    PERSONAL_SOURCES,
    UNSTOP_SOURCE,
    WELLFOUND_SOURCE,
    ListingDraft,
)

logger = logging.getLogger("app.listings.personal")

SWEEP_EVENT = "listings.personal_sources_sweep"
TOGGLED_EVENT = "listings.personal_source_toggled"
SKIPPED_EVENT = "listings.collect_skipped"
# A run refused because its cost cap is below the actor's own minimum, and how long the
# Source then rests for that Student.
CHARGE_BELOW_MINIMUM = "charge_below_minimum"
BELOW_MINIMUM_BACKOFF = timedelta(days=7)
# A personal run whose Source the Student turned off.
SOURCE_OFF = "source_off"
# Refusals of the run gate that do not use up a slot: the next sweep of the slot tries again.
GATE_REFUSALS: tuple[str, ...] = ("in_progress", "cooldown")
# Students handled per Source per sweep (the sweep runs hourly).
SWEEP_BATCH = 500
DAYS_PER_MONTH = 30
# spec-refresh-incremental. A Naukri / Wellfound Listing expires when it was posted more than
# this many days ago; with no posting date, when unseen for UNSEEN_DAYS (also the cap for
# Unstop). An incremental run returns only new postings, so "not returned" is no signal.
INCREMENTAL_POSTED_DAYS = 45
UNSEEN_DAYS = 30
# Wellfound's window: a new one starts this far back (the v1.0.14 fixed window).
WELLFOUND_WINDOW = timedelta(days=14)
# A window (and its state key) is kept up to this long, a day inside INCREMENTAL_POSTED_DAYS
# so nothing it admits has already expired by age.
WELLFOUND_ANCHOR_MAX = timedelta(days=INCREMENTAL_POSTED_DAYS - 1)
WELLFOUND_DEFAULT_TITLE = "software engineer"


@dataclass(frozen=True)
class PersonalSpec:
    """One personal Source: who pays, how often it runs, how big a run is, the run's own
    Apify cost cap (``max_charge_usd``, never above the Student's per-run cap) and its prices
    (USD per run start, per job)."""

    source: str
    label: str
    paid: bool
    cadence: timedelta
    max_items: int
    max_charge_usd: Decimal
    start_usd: Decimal
    item_usd: Decimal
    task: str
    # "Refresh now": no two manual or scheduled runs of this Source for one Student closer than
    # this (shorter than ``cooldown``: an incremental run only pays for what is new).
    manual_cooldown: timedelta = timedelta(hours=2)

    @property
    def incremental(self) -> bool:
        """Whether its runs return only what is new since the last one."""
        return self.source in APIFY_PERSONAL_SOURCES

    @property
    def estimated_run_usd(self) -> Decimal:
        return self.estimate_for(self.max_items)

    def estimate_for(self, items: int) -> Decimal:
        """The estimate of a run asking for ``items`` jobs."""
        return (self.start_usd + self.item_usd * items).quantize(Decimal("0.0001"))

    def affordable_items(self, wanted: int, cap_usd: Decimal) -> int:
        """``wanted`` jobs (a larger run than usual), cut to what the cost cap pays for, never
        below the usual size."""
        fits = int((cap_usd - self.start_usd) / self.item_usd)
        return max(self.max_items, min(wanted, fits))

    @property
    def runs_per_month(self) -> int:
        return int(timedelta(days=DAYS_PER_MONTH) / self.cadence)

    @property
    def estimated_monthly_usd(self) -> Decimal:
        return (self.estimated_run_usd * self.runs_per_month).quantize(Decimal("0.01"))

    @property
    def cooldown(self) -> timedelta:
        """No two runs of this Source for one Student closer than this (a run late in one
        slot never doubles up with the next slot's)."""
        return self.cadence - timedelta(minutes=30)


SPECS: dict[str, PersonalSpec] = {
    NAUKRI_SOURCE: PersonalSpec(
        source=NAUKRI_SOURCE,
        label="Naukri",
        paid=True,
        cadence=timedelta(hours=12),
        max_items=100,
        max_charge_usd=Decimal("0.05"),
        start_usd=Decimal("0.001"),
        item_usd=Decimal("0.0002"),
        task=COLLECT_NAUKRI,
    ),
    WELLFOUND_SOURCE: PersonalSpec(
        source=WELLFOUND_SOURCE,
        label="Wellfound",
        paid=True,
        cadence=timedelta(hours=24),
        max_items=30,
        max_charge_usd=Decimal("0.06"),
        # Two actor starts a run at USD 0.005 each.
        start_usd=Decimal("0.010"),
        item_usd=Decimal("0.00079"),
        task=COLLECT_WELLFOUND,
    ),
    INDEED_SOURCE: PersonalSpec(
        source=INDEED_SOURCE,
        label="Indeed",
        paid=True,
        cadence=timedelta(hours=24),
        max_items=100,
        max_charge_usd=Decimal("0.05"),
        # One actor start a run at USD 0.001, USD 0.0001 a result.
        start_usd=Decimal("0.001"),
        item_usd=Decimal("0.0001"),
        task=COLLECT_INDEED,
    ),
    UNSTOP_SOURCE: PersonalSpec(
        source=UNSTOP_SOURCE,
        label="Unstop",
        paid=False,
        cadence=timedelta(hours=12),
        max_items=180,
        max_charge_usd=Decimal("0"),
        start_usd=Decimal("0"),
        item_usd=Decimal("0"),
        task=COLLECT_UNSTOP,
        manual_cooldown=timedelta(hours=1),
    ),
}


def spec(source: str) -> PersonalSpec:
    try:
        return SPECS[source]
    except KeyError:
        raise ValueError(f"{source!r} is not a personal source") from None


def slot(source: str, now: datetime) -> str:
    """The cadence slot ``now`` falls in: ``YYYY-MM-DD-H`` (12-hour slots, H 0 or 1) or
    ``YYYY-MM-DD`` (daily)."""
    day = now.date().isoformat()
    return day if spec(source).cadence >= timedelta(hours=24) else f"{day}-{now.hour // 12}"


def run_key(source: str, owner_id: uuid.UUID, now: datetime) -> str:
    """The provider-run key of a Student's run of ``source`` in ``now``'s slot."""
    return f"{source}:{owner_id}:{slot(source, now)}"


def job_key(source: str, owner_id: uuid.UUID, now: datetime) -> str:
    return f"{spec(source).task}:student:{owner_id}:{slot(source, now)}"


def unstop_pass_id(now: datetime) -> uuid.UUID:
    """One Unstop job per hour at most (a full read, an extra read for Students who just
    turned it on, or a retry after a failed read)."""
    return uuid.uuid5(_NAMESPACE, f"unstop:{now:%Y-%m-%dT%H}")


_NAMESPACE = uuid.UUID("0193a6c0-0000-7000-8000-000000000027")


# --------------------------------------------------------------------------- drafts


def owner_job_id(owner_id: uuid.UUID, job_id: str) -> str:
    """The Student's own ``source_job_id`` for a posting: ``<owner hex>:<job id>``."""
    return f"{owner_id.hex}:{job_id}"


def private_drafts(owner_id: uuid.UUID, drafts: Iterable[ListingDraft]) -> list[ListingDraft]:
    """``drafts`` re-keyed for one Student (:func:`owner_job_id`). A draft whose key would be
    too long is dropped."""
    out: list[ListingDraft] = []
    for draft in drafts:
        if draft.source not in PERSONAL_SOURCES:
            raise ValueError(f"{draft.source!r} is not a personal source")
        key = owner_job_id(owner_id, draft.source_job_id)
        if len(key) > MAX_SOURCE_JOB_ID_CHARS:
            continue
        try:
            out.append(ListingDraft.model_validate({**draft.model_dump(), "source_job_id": key}))
        except ValidationError:
            continue
    return out


def relevant(
    drafts: Iterable[ListingDraft], *, entry_level: bool = False
) -> tuple[list[ListingDraft], Counter[str]]:
    """The drafts the relevance filter keeps (tech, not senior, India or open remote; a
    blank location counts as India: these are Indian sources), and the rejections by
    reason."""
    kept: list[ListingDraft] = []
    rejected: Counter[str] = Counter()
    for draft in drafts:
        reason = relevance.rejection(
            draft.title,
            draft.location_raw,
            remote="remote" in draft.location_raw.casefold(),
            entry_level=entry_level,
            india_board=True,
        )
        if reason is None:
            kept.append(draft)
        else:
            rejected[reason] += 1
    return kept, rejected


def for_job_types(drafts: Iterable[ListingDraft], job_types: Iterable[str]) -> list[ListingDraft]:
    """The drafts a Student's Preferences job types admit, by the type the Listing will
    store (:func:`jobtype.infer_job_type`: an "Intern" title is an internship whatever the
    source said). No preference, or an untyped draft: all; ``full_time`` also takes
    ``contract``."""
    wanted = set(jobtype.with_contract(job_types))
    if not wanted:
        return list(drafts)
    kept = []
    for draft in drafts:
        kind = jobtype.infer_job_type(draft.title, draft.job_type)
        if kind is None or kind in wanted:
            kept.append(draft)
    return kept


# --------------------------------------------------------------------------- search window


def first_title(role_titles: Iterable[str]) -> str:
    """The role title a Wellfound run searches (the first non-blank one, case-folded; the
    adapter's default without any): a changed title is a different search."""
    for raw in role_titles:
        title = " ".join(raw.split())
        if title:
            return title.casefold()
    return WELLFOUND_DEFAULT_TITLE


@dataclass(frozen=True)
class LastRun:
    """What the next Wellfound window needs of the Student's last succeeded run: the role
    title it searched and the ``fromDate`` it used (None for a run from before 0028)."""

    title: str
    window_from: date | None = None


def wellfound_since(today: date, last: LastRun | None, title: str) -> date:
    """The ``fromDate`` of a Wellfound run, which also scopes its incremental state key
    (:func:`app.adapters.apify.personal_sources.wellfound_state_key`), so it is held still
    while the state lives: the date the last succeeded run used, when it searched the same
    role title and that date is not older than :data:`WELLFOUND_ANCHOR_MAX` (never later than
    ``today``). Otherwise (no earlier run, a run from before this was stored, another title,
    an anchor too old to be worth keeping) a new window of :data:`WELLFOUND_WINDOW` before
    ``today``, with a new state key. The state, not the date, says what is new: a run that
    stops at its limit is continued from the same date and key by the next one, and nothing
    posted between two runs is missed. Results are not sorted by date, so a limit cut-off
    cannot be reached by moving the date."""
    fresh = today - WELLFOUND_WINDOW
    if last is None or last.title != title or last.window_from is None:
        return fresh
    anchor = min(last.window_from, today)
    return anchor if anchor >= today - WELLFOUND_ANCHOR_MAX else fresh


def state_salt(
    owner_id: uuid.UUID,
    enabled_since: datetime | None,
    lost_run_id: uuid.UUID | None,
    account: str | None = None,
) -> str:
    """What a Naukri state key is salted with, besides the search itself: the Student, when
    they last turned the Source on (their rows were expired while it was off), the last run
    that may have marked jobs seen without us storing them and, for a Student with several
    Apify keys, the ``account`` the run goes on (spec-apify-key-pool: the state lives in that
    Apify account, so a switch is a deliberate new state; None for the first key, whose salt
    stays what it was before key pools). Any of these changing starts a fresh state, so nothing
    is ever lost to a state that is ahead of the Student's rows."""
    since = enabled_since.isoformat() if enabled_since is not None else ""
    salt = f"{owner_id}|{since}|{lost_run_id or ''}"
    return salt if account is None else f"{salt}|{account}"


# spec-indeed-source: Indeed's own date filter has no memory (no incremental state), so a run asks
# for the posting window since the last succeeded run. A new search, or none before, reads this
# many days back.
INDEED_FIRST_DAYS = 7
INDEED_OVERLAP = timedelta(hours=1)
# The size of Indeed's first read (and of the run after one that hit its limit): about $0.03.
INDEED_WIDE_ITEMS = 300


def indeed_signature(params: dict[str, object] | None) -> tuple[object, ...]:
    """What makes two Indeed searches the same one: the role titles (the first three, case- and
    space-folded, in order), the places, the experience bucket and the job types. A run for a
    different search cannot say what the last one covered."""
    params = params or {}

    def folded(key: str, limit: int | None = None) -> tuple[str, ...]:
        raw = params.get(key) or []
        if not isinstance(raw, list):
            return ()
        values = [" ".join(str(v).split()).casefold() for v in raw]
        return tuple(values[:limit] if limit else values)

    experience = params.get("max_experience_years") or []
    return (
        folded("role_titles", 3),
        folded("locations"),
        tuple(str(v) for v in experience) if isinstance(experience, list) else (),
        tuple(sorted(set(folded("job_types")))),
    )


def indeed_since(now: datetime, last_started: datetime | None, same_search: bool) -> date:
    """The first posting date an Indeed run asks for (the adapter turns it into the smallest
    ``datePosted`` window of 1, 3, 7 or 14 days that reaches it): back to the start of the
    Student's last succeeded run plus one hour of overlap, rounded UP to whole days; a week
    when there is no earlier run (since the source was turned on) or the search changed. Never
    older than 14 days (the actor's widest window)."""
    if last_started is None or not same_search:
        return now.date() - timedelta(days=INDEED_FIRST_DAYS)
    elapsed = now - last_started + INDEED_OVERLAP
    days = max(1, -(-int(elapsed.total_seconds()) // 86400))
    return now.date() - timedelta(days=min(days, 14))


@dataclass(frozen=True)
class KeyAccount:
    """The Apify account a run goes on: the key's ``key_id``, its ``ref`` (``provider_user_id``,
    None for a scoped token) and the state-salt ``tag`` (None for the first key)."""

    key_id: uuid.UUID
    ref: str | None
    tag: str | None

    def ran(self, run: ProviderRun) -> bool:
        """Whether ``run`` was on this account (by Apify account, else by key)."""
        if self.ref is not None:
            return run.account_ref == self.ref
        return run.account_ref is None and run.key_id == self.key_id


@dataclass(frozen=True)
class SearchWindow:
    """What a run adds to its :class:`SourceQuery`: ``state_salt`` (the actor's incremental
    state, Naukri and Wellfound), ``since`` (Wellfound's first posting date, Indeed's) and
    ``limit`` (a run larger than the Source's usual one: Indeed's first read, or the one after a
    run that hit its limit)."""

    state_salt: str | None = None
    since: date | None = None
    limit: int | None = None


async def search_window(
    session: AsyncSession,
    owner_id: uuid.UUID,
    source: str,
    role_titles: Iterable[str],
    now: datetime,
    scope: dict[str, list[str]] | None = None,
    key: KeyAccount | None = None,
) -> SearchWindow:
    """The window of the Student's next ``source`` run (see the module docstring). ``scope`` is
    the run's params (Indeed compares it with the last run's search). ``key`` is the Apify key
    the run goes on (spec-apify-key-pool): its account salts the state, and a Wellfound window
    is held still only while the last succeeded run was on the same account."""
    if source not in APIFY_PERSONAL_SOURCES:
        raise ValueError(f"{source!r} has no search window")
    enabled_since = await repo.personal_enabled_since(session, owner_id, source)
    if source == INDEED_SOURCE:
        # No actor state: the window is measured from the last SUCCEEDED run that did NOT hit
        # its limit (a failed one changes nothing, and one cut off at its limit never saw the
        # older jobs), so nothing between two good runs is skipped. The window cap is the
        # actor's 14 days, however long ago that run was.
        latest = await repo.last_succeeded_run(session, owner_id, source, enabled_since)
        anchor = (
            await repo.last_succeeded_run(
                session, owner_id, source, enabled_since, complete_only=True
            )
            if latest is not None and latest.hit_limit
            else latest
        )
        same = anchor is not None and indeed_signature(anchor.params) == indeed_signature(
            scope if scope is not None else {"role_titles": list(role_titles)}
        )
        # A first read, a changed search or a run after one that was cut off looks at a wider
        # slice: the larger size (the cost cap still bounds it).
        wide = anchor is None or not same or (latest is not None and latest.hit_limit)
        return SearchWindow(
            since=indeed_since(now, anchor.created_at if anchor is not None else None, same),
            limit=INDEED_WIDE_ITEMS if wide else None,
        )
    lost = await repo.last_lost_run_id(session, owner_id, source)
    salt = state_salt(owner_id, enabled_since, lost, key.tag if key is not None else None)
    if source == NAUKRI_SOURCE:
        return SearchWindow(state_salt=salt)
    run = await repo.last_succeeded_run(session, owner_id, source, enabled_since)
    last = (
        None
        if run is None or (key is not None and not key.ran(run))
        else LastRun(
            title=first_title((run.params or {}).get("role_titles") or []),
            window_from=run.window_from,
        )
    )
    return SearchWindow(
        state_salt=salt, since=wellfound_since(now.date(), last, first_title(role_titles))
    )


# --------------------------------------------------------------------------- toggles


@dataclass(frozen=True)
class SourceView:
    """One personal Source as Settings shows it."""

    spec: PersonalSpec
    enabled: bool
    last_run_at: datetime | None
    last_status: str | None
    last_error: str | None
    # spec-refresh-incremental: the last run came back with exactly its limit, so there may
    # be more jobs than it returned.
    hit_limit: bool = False


TURN_ON_REFUSALS: dict[str, str] = {
    "no_key": "Connect your Apify account in Settings first: this source runs on your key.",
    "no_consent": "Turn on consent for provider runs first: this source runs on your key.",
}


def _view(source: str, enabled: bool, run: ProviderRun | None, served: datetime | None) -> SourceView:
    if source == UNSTOP_SOURCE:
        # When a read last served THIS Student (not another pass's time). A "Refresh now" read
        # that was partial (a page failed) says so until a later read serves them.
        partial = (
            run is not None
            and run.status == "succeeded"
            and bool(run.hit_limit)
            and run.finished_at is not None
            and (served is None or served <= run.finished_at)
        )
        return SourceView(
            SPECS[source], enabled, served if enabled else None, None, None, partial and enabled
        )
    return SourceView(
        SPECS[source],
        enabled,
        run.created_at if run is not None else None,
        run.status if run is not None else None,
        run.error_kind if run is not None else None,
        bool(run.hit_limit) if run is not None and run.status == "succeeded" else False,
    )


async def list_for_owner(session: AsyncSession, owner_id: uuid.UUID) -> list[SourceView]:
    toggles = await repo.personal_sources(session, owner_id)
    served = await repo.served_at(session, owner_id, UNSTOP_SOURCE)
    views = []
    for source in PERSONAL_SOURCES:
        run = await repo.latest_purpose_run(session, owner_id, source)
        views.append(_view(source, toggles.get(source, False), run, served))
    return views


async def set_enabled(
    session: AsyncSession, owner_id: uuid.UUID, source: str, enabled: bool
) -> SourceView:
    """Turn one personal Source on or off for the owner (the caller commits). A paid Source
    is turned on only with a connected Apify key and ``provider_runs`` consent
    (``ConflictError`` with ``reason`` ``no_key`` / ``no_consent``, nothing written). Off
    expires the owner's unpinned Listings of that Source (saved ones stay)."""
    current = spec(source)
    if enabled and current.paid:
        meta = await accounts_service.get_credential_meta(session, owner_id)
        reason = None
        if not meta.has_key:
            reason = "no_key"
        elif not await accounts_service.has_consent(
            session, owner_id, ConsentPurpose.PROVIDER_RUNS
        ):
            reason = "no_consent"
        if reason is not None:
            raise ConflictError(TURN_ON_REFUSALS[reason], extra={"reason": reason})
    await repo.set_personal_source(session, owner_id, source, enabled)
    expired = 0 if enabled else await repo.expire_private_of_source(session, owner_id, source)
    await record_event(
        session,
        TOGGLED_EVENT,
        owner_id=owner_id,
        entity_type=source,
        counts={"enabled" if enabled else "disabled": 1, **({"expired": expired} if expired else {})},
    )
    run = (
        await repo.latest_purpose_run(session, owner_id, source)
        if source in APIFY_PERSONAL_SOURCES
        else None
    )
    return _view(source, enabled, run, await repo.served_at(session, owner_id, UNSTOP_SOURCE))


# --------------------------------------------------------------------------- scheduling


async def sweep(now: datetime | None = None) -> dict[str, int]:
    """The hourly ``listings.personal_sources_sweep``. For each Apify personal Source
    (enabled in ``sources``): every Student who turned it on and has no run in the current
    slot gets one collection job, keyed by the slot. "No run" is decided in SQL before the
    page limit (:func:`repo.due_personal_owners`), so Students already done never crowd out
    the rest; a gate refusal (``in_progress``, ``cooldown``) does not use up the slot, and a
    ``charge_below_minimum`` failure rests that Student's Source for
    :data:`BELOW_MINIMUM_BACKOFF`. Unstop's job is enqueued when its shared read is due or a
    Student turned it on since (:func:`collection.unstop_due`). Returns the counts recorded
    in ``listings.personal_sources_sweep``."""
    from app.modules.listings import collection

    now = now or utcnow()
    counts: Counter[str] = Counter()
    async with get_sessionmaker()() as session:
        enabled_sources = {s.id for s in await repo.source_labels(session) if s.enabled}
        for source in APIFY_PERSONAL_SOURCES:
            if source not in enabled_sources:
                continue
            owners = await repo.due_personal_owners(
                session,
                source,
                slot=slot(source, now),
                retry_kinds=GATE_REFUSALS,
                rest_kind=CHARGE_BELOW_MINIMUM,
                rest_since=now - BELOW_MINIMUM_BACKOFF,
                limit=SWEEP_BATCH,
            )
            for owner in owners:
                key = job_key(source, owner, now)
                if await job_pending(session, key):
                    continue
                await enqueue(session, spec(source).task, key, owner_id=owner)
                counts[source] += 1
        if UNSTOP_SOURCE in enabled_sources and await collection.unstop_due(session, now):
            pass_id = unstop_pass_id(now)
            key = f"{COLLECT_UNSTOP}:pass:{pass_id}"
            if not await job_pending(session, key):
                await enqueue(session, COLLECT_UNSTOP, key, pass_id=pass_id)
                counts[UNSTOP_SOURCE] += 1
        if counts:
            await record_event(session, SWEEP_EVENT, counts=dict(counts))
        await session.commit()
    return dict(counts)


async def collect_for_owner(owner_id: uuid.UUID, source: str) -> object | None:
    """One Naukri / Wellfound run for the owner (``listings.collect_naukri`` /
    ``listings.collect_wellfound``), scoped to their Preferences: role titles, locations,
    job types and the experience bucket. Turned off: records ``listings.collect_skipped``
    and returns None. No role titles: the run is stored ``refused`` / ``no_preferences``
    under the slot's key (the sweep counts the slot done; Settings shows why)."""
    from app.modules.listings import service
    from app.modules.profile import service as profile_service

    if source not in APIFY_PERSONAL_SOURCES:
        raise ValueError(f"{source!r} is not an Apify personal source")
    async with get_sessionmaker()() as session:
        on = await repo.personal_source_enabled(session, owner_id, source)
        prefs = await profile_service.get_preferences(session, owner_id)
        if not on:
            await record_event(
                session,
                SKIPPED_EVENT,
                owner_id=owner_id,
                entity_type=source,
                counts={SOURCE_OFF: 1},
            )
            await session.commit()
            return None
        params = {
            "role_titles": list(prefs.role_titles) if prefs is not None else [],
            "locations": list(prefs.locations) if prefs is not None else [],
            "job_types": list(prefs.job_types) if prefs is not None else [],
            "max_experience_years": prefs.experience_max_years if prefs is not None else None,
        }
    return await service.start_provider_run(
        owner_id, source, params, run_key=run_key(source, owner_id, utcnow())
    )
