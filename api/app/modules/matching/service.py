"""matching.service: loads the scoring inputs and calls the pure scorer (AD-9).

* Story 3.1: :func:`match_listing` scores one Listing on request and stores nothing. Story
  3.4: it returns the Student's stored score and breakdown when one exists for a Listing they
  can still see; :func:`match_scores` is the batch (search results, no breakdowns) and
  :func:`record_breakdown_opened` the count-only "Why this score" event.
* Story 3.3: :func:`feed` is the Student's ranked feed: stored scores (``ready``), or, before
  any exist, the top candidates scored on request and never stored (``provisional``), or
  ``setup_needed``.
* Story 3.2: stored scores for each Student's candidate set. :func:`mark_stale` is the ONLY
  recompute trigger (called by the event subscribers registered in ``matching.events``): it
  marks Students stale and enqueues one ``matching.recompute`` job per Student.
  :func:`recompute_for_owner` is that job: it re-scores the candidate set with the one
  scorer, prunes scores that dropped out and feeds ``listings.service.set_relevance``.

Services take the caller's session and never commit. :func:`recompute_for_owner` is a task
body: it opens and commits its own short transactions.
"""

import base64
import binascii
import dataclasses
import logging
import time
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import InvalidInputError, NotFoundError
from app.core.events import (
    ListingsIngested,
    PreferencesChanged,
    ResumeActivated,
    SkillProfileChanged,
)
from app.core.jobs import DEFAULT_QUEUE, PRIORITY_QUEUE, enqueue, job_pending
from app.core.ops import record_event, record_event_once
from app.modules.listings import dedupe, jobtype, places
from app.modules.listings import fingerprint as fingerprints
from app.modules.listings import service as listings_service
from app.modules.matching import repo
from app.modules.matching.schemas import MatchSource, ScoreBreakdown
from app.modules.matching.scoring import (
    OLD_POSTING_DAYS,
    ScoringListing,
    ScoringProfile,
    score,
)
from app.modules.matching.tasks import RECOMPUTE
from app.modules.matching.weights import ALGO_VERSION, current_weights
from app.modules.profile import service as profile_service
from app.modules.profile.models import Preferences, SkillProfile
from app.modules.profile.schemas import has_control_chars

logger = logging.getLogger("app.matching")

STALE_EVENT = "matching.marked_stale"
RECOMPUTE_EVENT = "matching.recompute"
SUPERSEDED_EVENT = "matching.recompute_superseded"


BREAKDOWN_OPENED_EVENT = "matching.breakdown_opened"
# The breakdown event's de-duplication key: ``entity_type`` and the namespace of its opaque
# ``entity_id`` (a UUIDv5 of the Student, the Listing and the UTC day; never the Listing id).
BREAKDOWN_VIEW_ENTITY = "breakdown_view"
_BREAKDOWN_VIEW_NAMESPACE = uuid.UUID("6f6d2a1e-4c1b-5d3e-9a7f-2b8c0d4e5f61")
# The most distinct Listing ids one ``getMatchScores`` call may ask for, and the most raw
# ``ids`` values (duplicates included) the router accepts before de-duplicating.
MAX_BATCH_IDS = 50
MAX_BATCH_RAW_IDS = 200


@dataclass(frozen=True)
class MatchResult:
    listing_id: uuid.UUID
    score: int
    breakdown: ScoreBreakdown
    source: MatchSource = "on_request"


@dataclass(frozen=True)
class ScoreItem:
    listing_id: uuid.UUID
    score: int
    source: MatchSource


# Algo 3 (spec-feed-quality): with experience "Any", a Student who graduates this year or
# later, or graduated last year, counts as a Fresher for the level-fit bonus.
FRESHER_INFERRED_YEARS = 0
RECENT_GRADUATE_YEARS = 1
# The graduation-year inference dates "today" in India (the product's market), so the year
# rolls over at midnight IST, not UTC.
INFERENCE_ZONE = ZoneInfo("Asia/Kolkata")


def inference_today() -> date:
    """Today in :data:`INFERENCE_ZONE`."""
    return utcnow().astimezone(INFERENCE_ZONE).date()


def inferred_level_years(preferences: Preferences | None, today: date) -> int | None:
    """The bucket inferred from the graduation year (``FRESHER_INFERRED_YEARS``) when the
    experience is Any and the year is at least last year; else None."""
    if preferences is None or preferences.experience_max_years is not None:
        return None
    year = preferences.batch_year
    if year is None or year < today.year - RECENT_GRADUATE_YEARS:
        return None
    return FRESHER_INFERRED_YEARS


def build_profile(
    skill_profile: SkillProfile | None,
    preferences: Preferences | None,
    *,
    today: date | None = None,
) -> ScoringProfile:
    """The :class:`ScoringProfile` of a loaded Skill Profile and Preferences (either may be
    None): the one profile builder of the endpoint and the recompute job. ``today`` (UTC by
    default: :func:`inference_today`, Asia/Kolkata) dates the graduation-year inference
    (:func:`inferred_level_years`)."""
    # Array elements may be NULL; drop them (and empty strings) so the scorer never sees one.
    skills = {s for s in profile_service.effective_skills(skill_profile) if s}
    roles = preferences.role_titles if preferences is not None else []
    day = today if today is not None else inference_today()
    return ScoringProfile(
        skills=frozenset(skills),
        vocab_version=skill_profile.vocab_version if skill_profile is not None else None,
        role_titles=tuple(r for r in roles or [] if r and r.strip()),
        experience_max_years=(
            preferences.experience_max_years if preferences is not None else None
        ),
        batch_year=preferences.batch_year if preferences is not None else None,
        batch_filter=bool(getattr(preferences, "batch_filter", False)),
        inferred_level_years=inferred_level_years(preferences, day),
        today=day,
    )


async def scoring_profile(session: AsyncSession, owner_id: uuid.UUID) -> ScoringProfile:
    """The Student's effective skills (custom skills never scored), the Skill Profile's
    ``vocab_version`` and the Preferences' role titles. Either may be missing."""
    skill_profile = await profile_service.get_skill_profile(session, owner_id)
    preferences = await profile_service.get_preferences(session, owner_id)
    return build_profile(skill_profile, preferences)


def _scoring_listing(listing: listings_service.ScoringInput) -> ScoringListing:
    return ScoringListing(
        title=listing.title,
        skills=frozenset(s for s in listing.skills if s),
        vocab_version=listing.vocab_version,
        lexemes=frozenset(lx for lx in listing.lexemes if lx),
        experience_min_years=listing.experience_min_years,
        eligible_batches=frozenset(listing.eligible_batches),
        job_type=listing.job_type,
        company=listing.company,
        age_basis=listing.age_basis,
    )


def _stored_breakdown(value: int, raw: object) -> ScoreBreakdown | None:
    """The stored breakdown, or None when it is not a valid one whose points (components
    plus adjustments) sum to the stored score (the Listing is then scored on request
    instead)."""
    try:
        breakdown = ScoreBreakdown.model_validate(raw)
    except ValidationError:
        return None
    if breakdown.total != value:
        return None
    return breakdown


async def match_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> MatchResult:
    """The Match Score of one Listing visible to ``owner_id`` and not expired
    (``NotFoundError`` otherwise): the stored score and breakdown when the Student has one
    (``stored``), else scored now with the one scorer (``on_request``). Read-only: nothing is
    ever stored here."""
    stored = await repo.shown_scores(session, owner_id, [listing_id])
    if listing_id in stored:
        value, raw = stored[listing_id]
        breakdown = _stored_breakdown(value, raw)
        if breakdown is not None:
            return MatchResult(listing_id, value, breakdown, "stored")
    listing = await listings_service.get_scoring_input(session, owner_id, listing_id)
    profile = await scoring_profile(session, owner_id)
    value, breakdown = score(profile, _scoring_listing(listing), current_weights())
    return MatchResult(listing_id, value, breakdown, "on_request")


async def match_scores(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Iterable[uuid.UUID]
) -> list[ScoreItem]:
    """The Match Scores of the given Listings (de-duplicated, at most
    :data:`MAX_BATCH_IDS`, else :class:`InvalidInputError`) that are visible to ``owner_id``
    and not expired, in request order; the others are silently left out. Stored scores come
    from one query (a stored row whose breakdown is invalid or does not sum to its score is
    scored now instead, as in :func:`match_listing`); the rest are scored now in one batch
    (one scoring-input query, one profile load) and never stored. Read-only."""
    ids = list(dict.fromkeys(listing_ids))
    if len(ids) > MAX_BATCH_IDS:
        raise InvalidInputError(
            ["query", "ids"], f"Ask for at most {MAX_BATCH_IDS} Listings at a time."
        )
    if not ids:
        return []
    stored = await repo.shown_scores(session, owner_id, ids)
    found: dict[uuid.UUID, tuple[int, MatchSource]] = {
        listing_id: (value, "stored")
        for listing_id, (value, raw) in stored.items()
        if _stored_breakdown(value, raw) is not None
    }
    rest = [listing_id for listing_id in ids if listing_id not in found]
    inputs = await listings_service.scoring_inputs(session, owner_id, rest) if rest else {}
    if inputs:
        profile = await scoring_profile(session, owner_id)
        weights = current_weights()
        for listing_id, listing in inputs.items():
            value, _ = score(profile, _scoring_listing(listing), weights)
            found[listing_id] = (value, "on_request")
    return [ScoreItem(lid, *found[lid]) for lid in ids if lid in found]


async def stored_scores(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """``{listing_id: score}`` of the owner's STORED Match Scores for the given Listings that
    are visible to them and not expired, in one query. Listings without a stored score are
    left out; nothing is ever scored here (the Tracker shows only what matching stored)."""
    ids = sorted(set(listing_ids))
    if not ids:
        return {}
    stored = await repo.shown_scores(session, owner_id, ids)
    return {listing_id: value for listing_id, (value, _) in stored.items()}


def breakdown_view_key(owner_id: uuid.UUID, listing_id: uuid.UUID, day: date) -> uuid.UUID:
    """The opaque de-duplication key of one Student opening one Listing's breakdown on one
    UTC day (a UUIDv5; the Listing id itself is never stored in the event)."""
    return uuid.uuid5(_BREAKDOWN_VIEW_NAMESPACE, f"{owner_id}:{listing_id}:{day.isoformat()}")


async def record_breakdown_opened(
    session: AsyncSession,
    owner_id: uuid.UUID,
    listing_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> bool:
    """Record that the Student opened "Why this score" for a Listing they can see
    (``NotFoundError`` otherwise, recording nothing): at most one ``matching.breakdown_opened``
    ops event per Student, Listing and UTC day, with the Student's ``owner_id``,
    ``{"opened": 1}`` and an opaque per-day key (:func:`breakdown_view_key`), and no Listing
    id, score or skill. A repeat the same day writes nothing. Returns whether an event was
    recorded. A naive ``now`` is a ValueError. Never commits."""
    if now is not None and now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    await listings_service.get_listing(session, owner_id, listing_id)
    day = (now or utcnow()).astimezone(UTC).date()
    return await record_event_once(
        session,
        BREAKDOWN_OPENED_EVENT,
        owner_id=owner_id,
        entity_type=BREAKDOWN_VIEW_ENTITY,
        entity_id=breakdown_view_key(owner_id, listing_id, day),
        counts={"opened": 1},
    )


# --------------------------------------------------------------------------- stale (Story 3.2)


def recompute_key(owner_id: uuid.UUID, *, priority: bool = False) -> str:
    """``matching.recompute:student:<id>`` on ``default``; priority jobs add ``:priority``,
    because the queueing lock spans queues and a pending default job must never swallow a
    Student's own edit (Spec Change Log)."""
    key = f"{RECOMPUTE}:student:{owner_id}"
    return f"{key}:priority" if priority else key


async def _enqueue_recompute(
    session: AsyncSession, owner_id: uuid.UUID, *, priority: bool
) -> None:
    await enqueue(
        session,
        RECOMPUTE,
        recompute_key(owner_id, priority=priority),
        queue=PRIORITY_QUEUE if priority else DEFAULT_QUEUE,
        owner_id=owner_id,
        priority=int(priority),
    )


async def mark_stale(
    session: AsyncSession,
    *,
    owner_ids: Iterable[uuid.UUID],
    reason: str,
    priority: bool,
) -> int:
    """THE recompute trigger. Sets ``match_state.scores_stale_since`` for every owner (one
    bulk upsert) and enqueues one ``matching.recompute`` per owner: on the ``priority`` queue
    keyed ``matching.recompute:student:<id>:priority`` when ``priority`` (the Student's own
    change; the router drains it after the response), else on ``default`` keyed
    ``matching.recompute:student:<id>``.
    The queueing lock drops a duplicate while one is pending. ``reason`` (a short machine
    name) is the count key of the ``matching.marked_stale`` ops event. On the caller's
    session; never commits. Returns the number of owners marked."""
    owners = sorted(set(owner_ids))
    if not owners:
        return 0
    await repo.mark_stale(session, owners)
    for owner_id in owners:
        await _enqueue_recompute(session, owner_id, priority=priority)
    await record_event(
        session,
        STALE_EVENT,
        owner_id=owners[0] if len(owners) == 1 else None,
        counts={reason: len(owners)},
    )
    return len(owners)


# ---- event subscribers (registered by matching.events)


async def on_resume_activated(session: AsyncSession, event: ResumeActivated) -> None:
    await mark_stale(
        session, owner_ids=[event.owner_id], reason="resume_activated", priority=True
    )


async def on_skill_profile_changed(session: AsyncSession, event: SkillProfileChanged) -> None:
    await mark_stale(
        session, owner_ids=[event.owner_id], reason="skill_profile_changed", priority=True
    )


async def on_preferences_changed(session: AsyncSession, event: PreferencesChanged) -> None:
    await mark_stale(
        session, owner_ids=[event.owner_id], reason="preferences_changed", priority=True
    )


async def on_listings_ingested(session: AsyncSession, event: ListingsIngested) -> None:
    """One ingestion call (one event): when one of its Listings is in the shared pool, every
    Student with a ``match_state`` row, a Preferences filter (role titles, locations or job
    types) or an effective skill (and the collector) is marked stale on the ``default`` queue. When every Listing is private to its
    collector, only the collector is. One bulk upsert and one job per Student, never a job
    per Listing."""
    if not event.listing_ids:
        return
    owners: set[uuid.UUID] = set()
    if event.collected_by is not None:
        owners.add(event.collected_by)
    if await listings_service.has_pool_listing(session, event.listing_ids):
        owners.update(await repo.state_owner_ids(session))
        owners.update(await profile_service.owner_ids_with_matching_setup(session))
    await mark_stale(session, owner_ids=owners, reason="listings_ingested", priority=False)


RESCORE_REASON = "algo_upgrade"


async def rescore_outdated() -> int:
    """The hourly ``matching.rescore_sweep`` job (migration 0024, spec-feed-quality). Marks
    stale on the ``default`` queue (reason ``algo_upgrade``), so they are re-scored once
    from the new code:

    * every Student with a stored score of an older algorithm than :data:`ALGO_VERSION`
      (one ``EXISTS`` probe when there is none);
    * every Student whose stored scores carry the inferred-Fresher bonus that no longer
      holds (the graduation year fell out of range at the IST year rollover);
    * (spec-fresher-polish) every Student with a stored score above 0 of a Listing now
      posted more than 90 days ago whose breakdown has no old-posting penalty yet.

    While the quality backfill still has Listings to refine it does nothing: their job types
    may still change, and scoring now would score everyone twice. A Student whose job is
    still pending is folded by its queueing lock. Returns owners marked."""
    async with get_sessionmaker()() as session:
        if await listings_service.quality_pending(session):
            return 0
        owners = set(await repo.owners_with_older_scores(session, ALGO_VERSION))
        recent_year = inference_today().year - RECENT_GRADUATE_YEARS
        owners.update(await repo.owners_with_lapsed_inference(session, recent_year))
        # spec-fresher-polish: scores that aged past the old-posting rule since stored.
        owners.update(
            await repo.owners_with_unaged_scores(
                session, algo_version=ALGO_VERSION, days=OLD_POSTING_DAYS
            )
        )
        marked = await mark_stale(
            session, owner_ids=sorted(owners), reason=RESCORE_REASON, priority=False
        )
        await session.commit()
    return marked


# --------------------------------------------------------------------------- recompute (3.2)


def has_scoring_setup(
    skill_profile: SkillProfile | None, preferences: Preferences | None
) -> bool:
    """Whether the Student has set any Preferences filter (role titles, locations or job
    types) or has any scorable skill. Without either they get no candidates."""
    if preferences is not None and (
        preferences.role_titles or preferences.locations or preferences.job_types
    ):
        return True
    return any(profile_service.effective_skills(skill_profile))


@dataclass(frozen=True)
class RecomputeResult:
    candidates: int
    deleted: int
    requeued: bool
    # A newer run had already written this Student's scores: nothing was written.
    superseded: bool = False


async def recompute_for_owner(
    owner_id: uuid.UUID, *, priority: bool = False
) -> RecomputeResult:
    """The ``matching.recompute`` job for one Student. Idempotent.

    1. One short read transaction: the start time (database clock), the profile (the same
       builder as the endpoint), the candidate set (``listings.service.candidate_set``, one
       query) and the stored scores.
    2. Every candidate is scored in Python with :func:`~.scoring.score` and the current
       weights, with no transaction open.
    3. One write transaction, under the Student's ``match_state`` row lock (no row means the
       account is gone: nothing is written; a ``last_computed_at`` after this run's start
       means a newer run already wrote: nothing is written and
       ``matching.recompute_superseded`` is recorded). Candidates deleted since the read are
       dropped (the survivors are held ``FOR KEY SHARE``). Then upsert the scores and replace
       their missing-skill rows, delete the Student's scores for Listings no longer in the set,
       set each changed or removed Listing's relevance to its max score over every Student
       (0 when none is left), record ``last_computed_at`` (the start) and
       ``last_candidates``, and a counts-only ``matching.recompute`` ops event.
    4. After the commit, when ``scores_stale_since`` is newer than the start (a change landed
       while this ran), it enqueues itself again on the same queue.
    """
    clock = time.monotonic()
    maker = get_sessionmaker()
    async with maker() as session:
        started = await repo.db_clock(session)
        skill_profile = await profile_service.get_skill_profile(session, owner_id)
        preferences = await profile_service.get_preferences(session, owner_id)
        profile = build_profile(skill_profile, preferences)
        candidates: list[listings_service.CandidateInput] = []
        if has_scoring_setup(skill_profile, preferences):
            candidates = await listings_service.candidate_set(
                session,
                owner_id,
                role_titles=list(preferences.role_titles) if preferences else [],
                locations=list(preferences.locations) if preferences else [],
                job_types=list(preferences.job_types) if preferences else [],
                cap=get_settings().match_candidate_cap,
            )
        previous = await repo.owner_scores(session, owner_id)
        await session.rollback()

    weights = current_weights()
    rows: list[repo.ScoreRow] = []
    for candidate in candidates:
        value, breakdown = score(profile, _scoring_listing(candidate.scoring), weights)
        rows.append(
            repo.ScoreRow(
                listing_id=candidate.listing_id,
                score=value,
                breakdown=breakdown.model_dump(mode="json"),
                algo_version=breakdown.algo_version,
                weights_version=breakdown.weights_version,
                vocab_version=breakdown.vocab_version,
                missing_skills=tuple(s.id for s in breakdown.missing_skills),
            )
        )

    async with maker() as session:
        state = await repo.lock_state(session, owner_id)
        if state is None:
            await session.rollback()
            return RecomputeResult(0, 0, False)
        if state.last_computed_at is not None and state.last_computed_at > started:
            # An older run must never overwrite fresher scores.
            await record_event(
                session, SUPERSEDED_EVENT, owner_id=owner_id, counts={"superseded": 1}
            )
            await session.commit()
            return RecomputeResult(0, 0, False, superseded=True)
        # A candidate deleted since the read (purge, eviction, takedown) would fail the
        # foreign key: keep only the Listings that still exist, held until the commit.
        alive = set(await listings_service.lock_existing(session, [r.listing_id for r in rows]))
        rows = [r for r in rows if r.listing_id in alive]
        computed_at = await repo.db_clock(session)
        await repo.upsert_scores(session, owner_id, rows, computed_at)
        removed = await repo.delete_scores_except(
            session, owner_id, [r.listing_id for r in rows]
        )
        changed = {r.listing_id for r in rows if previous.get(r.listing_id) != r.score}
        changed.update(removed)
        await _refresh_relevance(session, sorted(changed))
        await repo.set_computed(session, owner_id, computed_at=started, candidates=len(rows))
        await record_event(
            session,
            RECOMPUTE_EVENT,
            owner_id=owner_id,
            counts={
                "candidates": len(rows),
                "upserted": len(rows),
                "deleted": len(removed),
                "ms": int((time.monotonic() - clock) * 1000),
            },
        )
        await session.commit()

    requeued = False
    async with maker() as session:
        state = await repo.get_state(session, owner_id)
        if state is not None and state.scores_stale_since is not None and (
            state.scores_stale_since > started
        ):
            await _enqueue_recompute(session, owner_id, priority=priority)
            await session.commit()
            requeued = True
    if requeued:
        logger.info("matching_recompute_requeued", extra={"owner_id": str(owner_id)})
    return RecomputeResult(len(rows), len(removed), requeued)


async def _refresh_relevance(session: AsyncSession, listing_ids: list[uuid.UUID]) -> None:
    """Set each Listing's relevance to its max stored score over every Student (one aggregate
    query; 0 when no score is left). The Listing rows are locked first, in id order, so a
    concurrent recompute cannot write a stale max in between."""
    if not listing_ids:
        return
    await listings_service.lock_existing(session, listing_ids, for_update=True)
    best = await repo.max_scores(session, listing_ids)
    for listing_id in listing_ids:
        try:
            await listings_service.set_relevance(session, listing_id, best.get(listing_id, 0))
        except NotFoundError:
            continue  # deleted meanwhile (purge, eviction, takedown): nothing to rank


# --------------------------------------------------------------------------- feed (Story 3.3)

DEFAULT_THRESHOLD = 60
FEED_FIRST_OPEN = "feed_first_open"
# A pending priority mark younger than this is trusted; an older one (its job may have failed)
# is made again.
FEED_REMARK_AFTER = timedelta(minutes=15)

FeedState = Literal["ready", "provisional", "setup_needed"]


@dataclass(frozen=True)
class FeedEntry:
    item: listings_service.BrowseItem
    score: int
    below_threshold: bool
    # spec-feed-ux: when the score row was first stored (None: provisional, or before 0025).
    first_scored_at: datetime | None = None


@dataclass(frozen=True)
class FeedPage:
    state: FeedState
    threshold: int
    items: list[FeedEntry]
    next_cursor: str | None
    # With the toggle off: how many Listings the feed could show (matching the filters) score
    # below the threshold (0 with the toggle on, and on a cursor page: first page only).
    hidden_below_threshold_count: int = 0
    # The count is a lower bound: the provisional feed scored only its first
    # ``FEED_ON_REQUEST_CAP`` pool candidates and more passed the filters, so more Listings
    # may be below the threshold. False when the count is 0, and for ``ready`` (exact).
    hidden_below_threshold_capped: bool = False
    # A priority recompute was queued on the caller's session: the router commits it and
    # starts the after-response priority drain.
    queued: bool = False
    # The level filters applied (Preferences with the request's overrides).
    level_filter: "LevelFilter | None" = None
    # spec-feed-ux: the "new since your last visit" baseline (None before any visit), the
    # facet counts (first page, when asked), approximate in the provisional state (from the
    # newest candidates scored now; the stored scores will differ).
    new_since: datetime | None = None
    facets: "FeedFacets | None" = None
    facets_approximate: bool = False

    @property
    def hidden_below_threshold(self) -> bool:
        return self.hidden_below_threshold_count > 0


FeedFilters = repo.FeedFilters
FeedSort = repo.FeedSort
NO_FILTERS = repo.NO_FILTERS

# spec-experience-and-batch-filter: the feed's ``experience`` override ("any" = no filter).
ExperienceChoice = Literal["any", "0", "1", "2", "3"]


@dataclass(frozen=True)
class LevelOverrides:
    """Per-request overrides of the Preferences' level filters; None = use Preferences."""

    experience: ExperienceChoice | None = None
    hide_unstated_experience: bool | None = None
    batch_filter: bool | None = None


NO_OVERRIDES = LevelOverrides()


@dataclass(frozen=True)
class LevelFilter:
    """The level filters a feed request applied: the experience bucket (None = Any), the
    hide-unstated toggle, the batch toggle and the graduation year it uses (the batch filter
    is a no-op without one)."""

    experience_max_years: int | None
    hide_unstated_experience: bool
    batch_filter: bool
    batch_year: int | None


def level_filter(preferences: Preferences | None, overrides: LevelOverrides) -> LevelFilter:
    """The Preferences' level filters with the request's overrides on top."""
    if overrides.experience is None:
        experience = preferences.experience_max_years if preferences is not None else None
    else:
        experience = None if overrides.experience == "any" else int(overrides.experience)
    hide = overrides.hide_unstated_experience
    if hide is None:
        hide = bool(preferences.hide_unstated_experience) if preferences is not None else False
    batch = overrides.batch_filter
    if batch is None:
        batch = bool(preferences.batch_filter) if preferences is not None else False
    year = preferences.batch_year if preferences is not None else None
    return LevelFilter(experience, hide, batch, year)


def with_level(filters: FeedFilters, level: LevelFilter) -> FeedFilters:
    """``filters`` with the level filters applied."""
    return dataclasses.replace(
        filters,
        max_experience_years=level.experience_max_years,
        hide_unstated_experience=level.hide_unstated_experience,
        batch_year=level.batch_year if level.batch_filter else None,
    )

INVALID_LOCATION = "must not be blank or contain control characters"
INVALID_SOURCE = "is not a known Source"


async def feed_sources(session: AsyncSession, values: list[str] | None) -> tuple[str, ...]:
    """The feed's repeatable ``source`` filter, de-duplicated in order. A value that is not
    a Source id is :class:`InvalidInputError` (422)."""
    if not values:
        return ()
    known = {s.id for s in await listings_service.list_sources(session)}
    unknown = [v for v in values if v not in known]
    if unknown:
        raise InvalidInputError(["query", "source"], INVALID_SOURCE)
    return tuple(dict.fromkeys(values))


def feed_location(value: str | None) -> str | None:
    """The feed's ``location`` filter: whitespace stripped; None when not given. Blank (only
    whitespace) or with a control character (as in Preferences text) is
    :class:`InvalidInputError` (422)."""
    if value is None:
        return None
    location = value.strip()
    if not location or has_control_chars(location):
        raise InvalidInputError(["query", "location"], INVALID_LOCATION)
    return location
# The first part of a ``newest`` cursor (a ``score`` cursor starts with the score).
_NEWEST_TAG = "new"


def encode_feed_cursor(key: repo.FeedKey) -> str:
    """An opaque cursor; a ``newest`` key (``score`` None) is tagged so that a cursor of one
    sort is rejected by the other."""
    posted = key.posted_at.isoformat() if key.posted_at is not None else ""
    head = _NEWEST_TAG if key.score is None else str(key.score)
    raw = f"{head}|{posted}|{key.first_seen_at.isoformat()}|{key.listing_id}"
    if key.new_since is not None:
        raw = f"{raw}|{key.new_since.isoformat()}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _aware(stamp: str) -> datetime:
    at = datetime.fromisoformat(stamp)
    if at.tzinfo is None:
        raise ValueError("naive timestamp")
    return at


def decode_feed_cursor(cursor: str, sort: FeedSort = "score") -> repo.FeedKey:
    """The keyset of an opaque feed cursor of ``sort``; :class:`InvalidInputError` (422)
    otherwise (also for a cursor of the other sort)."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        parts = raw.split("|")
        # A fifth part: the first page's "new since" baseline (spec-feed-ux).
        if len(parts) not in (4, 5):
            raise ValueError("parts")
        head, posted, first_seen, listing_id = parts[:4]
        new_since = _aware(parts[4]) if len(parts) == 5 else None
        value: int | None
        if sort == "newest":
            if head != _NEWEST_TAG:
                raise ValueError("sort")
            value = None
        else:
            if not head.isdigit():
                raise ValueError("score")
            value = int(head)
            if not 0 <= value <= 100:
                raise ValueError("score range")
        return repo.FeedKey(
            score=value,
            posted_at=_aware(posted) if posted else None,
            first_seen_at=_aware(first_seen),
            listing_id=uuid.UUID(listing_id),
            new_since=new_since,
        )
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise InvalidInputError(["query", "cursor"], listings_service.INVALID_CURSOR) from exc


# Sorts before every real timestamp, so ``posted_at`` NULL comes last under ``reverse=True``.
_NO_POST = datetime.min.replace(tzinfo=UTC)


def _feed_sort_key(entry: FeedEntry, sort: FeedSort = "score") -> tuple:
    """``score DESC, posted_at DESC NULLS LAST, first_seen_at DESC, id DESC`` (with
    ``reverse=True``), the same order as the stored feed; ``newest`` drops the score."""
    listing = entry.item.listing
    tail = (
        listing.posted_at if listing.posted_at is not None else _NO_POST,
        listing.first_seen_at,
        listing.id,
    )
    return tail if sort == "newest" else (entry.score, *tail)


def _contains(haystack: str | None, needle: str) -> bool:
    # ``lower()``, not ``casefold()``: it mirrors the ready feed's SQL ``ILIKE`` (which does
    # not fold e.g. "ß" to "ss" either).
    return needle.lower() in (haystack or "").lower()


def location_matches(location: str | None, term: str) -> bool:
    """The Python twin of ``repo.location_clause``: a substring, or a whole-word spelling of
    a city ``term`` names (spec-feed-quality)."""
    if _contains(location, term):
        return True
    aliases = places.city_aliases(term)
    if not aliases:
        return False
    return places.alias_regex(aliases).search(places.fold(location or "")) is not None


def _level_matches(item: listings_service.BrowseItem, filters: FeedFilters) -> bool:
    """The Python twin of the SQL experience and batch filters."""
    listing = item.listing
    if repo.hides_senior(filters.max_experience_years) and listing.senior_title is True:
        return False
    low = listing.experience_min_years
    if low is None and filters.hide_unstated_experience:
        return False
    if low is not None and filters.max_experience_years is not None and (
        low > filters.max_experience_years
    ):
        return False
    batches = listing.eligible_batches
    return filters.batch_year is None or not batches or filters.batch_year in batches


FirstScored = Mapping[uuid.UUID, datetime | None]


def new_at(item: listings_service.BrowseItem, first_scored: FirstScored | None = None) -> datetime:
    """The Python twin of ``repo.new_at_sql``: ``GREATEST(first_seen_at, first_scored_at)``
    (the provisional feed has no score rows: ``first_seen_at``)."""
    seen = item.listing.first_seen_at
    scored_at = first_scored.get(item.listing.id) if first_scored else None
    return max(seen, scored_at) if scored_at is not None else seen


def matches_filters(
    item: listings_service.BrowseItem,
    filters: FeedFilters,
    first_scored: FirstScored | None = None,
) -> bool:
    """The Python twin of the ready feed's SQL filters (``repo.FeedFilters``), for the
    provisional feed's scored set and the facet counts. ``first_scored``: the score rows'
    ``first_scored_at`` by Listing id (the "new since" filter)."""
    listing = item.listing
    if filters.job_types and listing.job_type not in jobtype.with_contract(filters.job_types):
        return False
    if filters.location and not location_matches(listing.location, filters.location):
        return False
    if filters.sources and listing.source not in filters.sources:
        return False
    if not _level_matches(item, filters):
        return False
    if filters.new_since is not None and not new_at(item, first_scored) > filters.new_since:
        return False
    if filters.keyword:
        if filters.keyword_ids is None:
            raise ValueError("keyword_ids must be loaded for the Python twin")
        if listing.id not in filters.keyword_ids:
            return False
    return not filters.remote or any(
        _contains(text, word)
        for word in repo.REMOTE_WORDS
        for text in (listing.location, listing.title)
    )


def _copy_rank(item: listings_service.BrowseItem, value: int) -> tuple:
    """The duplicate collapse's order (the twin of ``repo._not_shadowed``): the score, the
    Source's precedence, the newest ``first_seen_at``, the larger id."""
    listing = item.listing
    return (
        value,
        fingerprints.precedence(listing.source) or 0,
        listing.first_seen_at,
        listing.id,
    )


def _same_posting(a: listings_service.BrowseItem, b: listings_service.BrowseItem) -> bool:
    x, y = a.listing, b.listing
    return dedupe.same_posting(
        x.source, x.fingerprint, x.location, y.source, y.fingerprint, y.location
    )


def collapse_duplicates(
    items: list[listings_service.BrowseItem],
    scored: dict[uuid.UUID, int],
    *,
    min_score: int | None,
    pinned: frozenset[uuid.UUID] | set[uuid.UUID] = frozenset(),
) -> list[listings_service.BrowseItem]:
    """The Python twin of ``repo._not_shadowed`` over ``items`` (already filtered): an item
    is dropped when it has a fingerprint, is not in ``pinned`` (the viewer's saved
    Listings), and another copy of the same posting (``dedupe.same_posting``), not pinned
    and scoring at least ``min_score``, ranks above it (:func:`_copy_rank`). Order is
    kept."""
    groups: dict[str, list[listings_service.BrowseItem]] = {}
    for item in items:
        if item.listing.fingerprint is not None:
            groups.setdefault(item.listing.fingerprint, []).append(item)
    kept: list[listings_service.BrowseItem] = []
    for item in items:
        listing = item.listing
        if listing.fingerprint is None or listing.id in pinned:
            kept.append(item)
            continue
        mine = _copy_rank(item, scored[listing.id])
        shadowed = any(
            other is not item
            and other.listing.id not in pinned
            and (min_score is None or scored[other.listing.id] >= min_score)
            and _same_posting(other, item)
            and _copy_rank(other, scored[other.listing.id]) > mine
            for other in groups[listing.fingerprint]
        )
        if not shadowed:
            kept.append(item)
    return kept


# --------------------------------------------------------------------------- facets (feed UX)
# spec-feed-ux: how many cards each filter control would give, counted with the Python twins
# of the feed's SQL (``matches_filters``, ``collapse_duplicates``) over the Student's whole
# visible scored set, so a count always equals what the feed would show for that choice.

# A visit this long after the previous one starts a new "new since" session.
FEED_VISIT_GAP = timedelta(minutes=30)
FACET_SOURCE_KINDS = ("ats", "aggregator", "linkedin")
FACET_JOB_TYPES = ("internship", "full_time")
FACET_EXPERIENCE: tuple[ExperienceChoice, ...] = ("any", "0", "1", "2", "3")


@dataclass(frozen=True)
class FeedFacets:
    """Card counts per control value, each with every OTHER active filter, the threshold
    rule and the duplicate collapse unchanged. ``total``: the cards of the current filters.
    ``batch`` / ``new``: with that toggle on (None without a graduation year / visit).
    ``batch_named``: current cards (batch toggle off) that name a graduation batch: the only
    ones the batch toggle can act on. ``stated``: with "hide unstated" on."""

    total: int
    source_kinds: dict[str, int]
    job_types: dict[str, int]
    experience: dict[str, int]
    remote: int
    stated: int
    batch: int | None
    batch_named: int
    new: int | None


def count_cards(
    items: list[listings_service.BrowseItem],
    scored: dict[uuid.UUID, int],
    filters: FeedFilters,
    *,
    min_score: int | None,
    pinned: frozenset[uuid.UUID] | set[uuid.UUID] = frozenset(),
    first_scored: FirstScored | None = None,
) -> int:
    """How many cards the feed shows for ``filters`` over ``items`` (the twin of
    ``repo.feed_page`` without paging)."""
    matching = [
        item
        for item in items
        if matches_filters(item, filters, first_scored)
        and (min_score is None or scored[item.listing.id] >= min_score)
    ]
    return len(collapse_duplicates(matching, scored, min_score=min_score, pinned=pinned))


def feed_facets(
    items: list[listings_service.BrowseItem],
    scored: dict[uuid.UUID, int],
    filters: FeedFilters,
    *,
    min_score: int | None,
    pinned: frozenset[uuid.UUID] | set[uuid.UUID] = frozenset(),
    sources_by_kind: dict[str, tuple[str, ...]],
    batch_year: int | None,
    new_since: datetime | None,
    first_scored: FirstScored | None = None,
) -> FeedFacets:
    """The facet counts of ``filters`` (the applied ones, level filters included) over
    ``items``, every item scored in ``scored``. ``batch_year`` is the Student's graduation
    year (the batch toggle's value), ``new_since`` the visit baseline and ``first_scored``
    the score rows' ``first_scored_at`` (None for the provisional feed).

    Multi-select groups (Source kinds, job types) count what a click gives: an OFF value
    counts the current selection plus that value (no selection: that value alone, which
    is what turning it on gives); an ON value counts its own cards within the selection.
    Single-choice controls (experience bucket, toggles) count that choice."""

    def count(**changes: object) -> int:
        return count_cards(
            items,
            scored,
            dataclasses.replace(filters, **changes),  # type: ignore[arg-type]
            min_score=min_score,
            pinned=pinned,
            first_scored=first_scored,
        )

    def kind_count(kind: str) -> int:
        ids = sources_by_kind.get(kind, ())
        if not ids:
            return 0  # a kind with no Source id (not seeded) can match nothing
        if set(ids) <= set(filters.sources):
            return count(sources=ids)
        return count(sources=tuple(dict.fromkeys((*filters.sources, *ids))))

    def type_count(value: str) -> int:
        if value in filters.job_types:
            return count(job_types=(value,))
        return count(job_types=tuple(dict.fromkeys((*filters.job_types, value))))

    named = sum(
        1
        for item in items
        if item.listing.eligible_batches
        and matches_filters(item, dataclasses.replace(filters, batch_year=None), first_scored)
        and (min_score is None or scored[item.listing.id] >= min_score)
    )
    return FeedFacets(
        total=count(),
        source_kinds={kind: kind_count(kind) for kind in FACET_SOURCE_KINDS},
        job_types={value: type_count(value) for value in FACET_JOB_TYPES},
        experience={
            value: count(max_experience_years=None if value == "any" else int(value))
            for value in FACET_EXPERIENCE
        },
        remote=count(remote=True),
        stated=count(hide_unstated_experience=True),
        batch=count(batch_year=batch_year) if batch_year is not None else None,
        batch_named=named,
        new=count(new_since=new_since) if new_since is not None else None,
    )


# How long a visit write waits for the Student's ``match_state`` row (a recompute holds it)
# before it is skipped.
FEED_VISIT_LOCK_TIMEOUT_MS = 200


async def record_feed_visit(session: AsyncSession, owner_id: uuid.UUID) -> datetime | None:
    """Record a feed page load (spec-feed-ux) and return its "new since" baseline. The
    caller commits at once, before reading the feed, so the ``match_state`` row lock is
    never held across the feed's reads.

    Skipped (None) while the Student has no stored score the feed can show: a provisional
    feed does not move the baseline, so the first ready visit starts it and Listings scored
    after it count as new. Also skipped when a recompute holds the row for longer than
    :data:`FEED_VISIT_LOCK_TIMEOUT_MS`."""
    if not await repo.has_scores(session, owner_id):
        return None
    return await repo.record_feed_visit(
        session, owner_id, gap=FEED_VISIT_GAP, lock_timeout_ms=FEED_VISIT_LOCK_TIMEOUT_MS
    )


async def _with_keyword_ids(
    session: AsyncSession, filters: FeedFilters, listing_ids: list[uuid.UUID]
) -> FeedFilters:
    """``filters`` with the ids of ``listing_ids`` matching its keyword loaded for the
    Python twin (unchanged without a keyword)."""
    if not filters.keyword:
        return filters
    ids = await repo.keyword_matches(session, listing_ids, filters.keyword)
    return dataclasses.replace(filters, keyword_ids=ids)


async def _sources_by_kind(session: AsyncSession) -> dict[str, tuple[str, ...]]:
    kinds: dict[str, list[str]] = {}
    for source in await listings_service.list_sources(session):
        kinds.setdefault(source.kind, []).append(source.id)
    return {kind: tuple(ids) for kind, ids in kinds.items()}


async def _needs_priority_mark(session: AsyncSession, owner_id: uuid.UUID) -> bool:
    """Whether the provisional feed should mark the Student stale on the ``priority`` queue.

    No when (a) a recompute already ran after the last mark (``last_computed_at`` not older
    than ``scores_stale_since``) and stored nothing, so marking again would only repeat it; or
    (b) the last mark is younger than :data:`FEED_REMARK_AFTER` and the Student's priority
    recompute is still waiting (in the outbox or Procrastinate ``todo``). Otherwise yes: no
    mark yet, only a default-queue job pending, or an old mark whose job may have failed. A
    duplicate priority job is folded by its queueing lock."""
    state = await repo.get_state(session, owner_id)
    if state is None:
        return True
    stale, computed = state.scores_stale_since, state.last_computed_at
    if computed is not None and (stale is None or computed >= stale):
        return False
    if stale is None or stale <= await repo.db_clock(session) - FEED_REMARK_AFTER:
        return True
    return not await job_pending(session, recompute_key(owner_id, priority=True))


async def feed(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    limit: int,
    cursor: str | None,
    show_below_threshold: bool,
    filters: FeedFilters = NO_FILTERS,
    sort: FeedSort = "score",
    levels: LevelOverrides = NO_OVERRIDES,
    new_only: bool = False,
    include_facets: bool = False,
    visit: datetime | None = None,
) -> FeedPage:
    """The Student's ranked feed (Story 3.3). Never commits.

    spec-feed-ux: the "new since" baseline is the cursor's (a later page keeps the first
    page's), else ``visit`` (what :func:`record_feed_visit` returned for this page load),
    else the stored one. A card is new when ``GREATEST(first_seen_at, first_scored_at)`` is
    after it; ``new_only`` keeps only those (none before any visit). ``include_facets``
    (first page only) adds ``facets``.

    The experience and batch filters (spec-experience-and-batch-filter) come from the
    Student's Preferences with ``levels`` on top (:func:`level_filter`), are added to
    ``filters`` and returned as ``level_filter``.

    * ``setup_needed``: no Preferences filter and no scorable skill (:func:`has_scoring_setup`);
      ``match_scores`` is not queried.
    * ``ready``: the Student has a stored score for a Listing they can see, or a cursor was
      given (a cursor never falls back to the provisional page: an exhausted one gives an
      empty page). One page of :func:`repo.feed_page` (visible, unexpired Listings only,
      matching ``filters``; ``score >= threshold`` unless ``show_below_threshold``), in
      ``sort`` order, with a keyset cursor of that sort.
    * ``provisional``: setup but no such stored score yet. Up to ``FEED_ON_REQUEST_CAP``
      candidates (``listings.service.candidate_set``, newest first) are scored now with the
      one scorer, filtered by ``filters`` and the threshold rule, sorted in ``sort`` order and
      cut to ``limit``; nothing is stored and ``next_cursor`` is null. When
      :func:`_needs_priority_mark`, it marks the Student stale on the ``priority`` queue
      (``feed_first_open``) and sets ``queued``.
    * ``hidden_below_threshold_count``: with the toggle off, how many visible, unexpired
      Listings matching ``filters`` score below the threshold (stored: one count query over
      every stored score, never bounded by ``limit``; provisional: from the scored set); 0
      with the toggle on. Counted on the first page only: a cursor page returns 0 (the client
      keeps the first page's count). ``hidden_below_threshold_capped``: the provisional
      count is a lower bound: more than ``FEED_ON_REQUEST_CAP`` pool Listings passed the
      candidate filters, so some were not scored (read with one extra row; the Student's
      manual Listings, added on top of the cap, never count), and the count is above 0 (a
      0 count is shown as no notice, so "0+" is never reported).
    """
    after = decode_feed_cursor(cursor, sort) if cursor else None
    skill_profile = await profile_service.get_skill_profile(session, owner_id)
    preferences = await profile_service.get_preferences(session, owner_id)
    threshold = (
        int(preferences.threshold)
        if preferences is not None and preferences.threshold is not None
        else DEFAULT_THRESHOLD
    )
    level = level_filter(preferences, levels)
    filters = with_level(filters, level)
    if not has_scoring_setup(skill_profile, preferences):
        return FeedPage("setup_needed", threshold, [], None, level_filter=level)

    new_since: datetime | None
    if after is not None and after.new_since is not None:
        new_since = after.new_since
    elif visit is not None:
        new_since = visit
    else:
        new_since = await repo.feed_new_since(session, owner_id)
    if new_only:
        # Before any visit nothing is new.
        filters = dataclasses.replace(filters, new_since=new_since or utcnow())
    # The baseline a later page keeps (the effective one under "new only").
    page_baseline = filters.new_since if new_only else new_since
    want_facets = include_facets and after is None
    batch_year = preferences.batch_year if preferences is not None else None

    min_score = None if show_below_threshold else threshold
    rows = await repo.feed_page(
        session,
        owner_id,
        min_score=min_score,
        limit=limit + 1,
        after=after,
        filters=filters,
        sort=sort,
    )
    if rows or after is not None or await repo.has_scores(session, owner_id):
        page = rows[:limit]
        entries = [
            FeedEntry(
                listings_service.BrowseItem(listing, label), value, value < threshold, first
            )
            for listing, label, value, first in page
        ]
        next_cursor = None
        if len(rows) > limit:
            last, _, last_score, _ = page[-1]
            next_cursor = encode_feed_cursor(
                repo.FeedKey(
                    last_score if sort == "score" else None,
                    last.posted_at,
                    last.first_seen_at,
                    last.id,
                    new_since=page_baseline,
                )
            )
        hidden = (
            0
            if show_below_threshold or after is not None
            else await repo.count_below(session, owner_id, below=threshold, filters=filters)
        )
        facets = None
        if want_facets:
            stored = await repo.scored_listings(session, owner_id)
            items = [
                listings_service.BrowseItem(listing, label) for listing, label, _, _ in stored
            ]
            facets = feed_facets(
                items,
                {listing.id: value for listing, _, value, _ in stored},
                await _with_keyword_ids(session, filters, [i.listing.id for i in items]),
                min_score=min_score,
                pinned=await repo.viewer_pinned_ids(
                    session, owner_id, [listing.id for listing, _, _, _ in stored]
                ),
                sources_by_kind=await _sources_by_kind(session),
                batch_year=batch_year,
                new_since=new_since,
                first_scored={listing.id: first for listing, _, _, first in stored},
            )
        return FeedPage(
            "ready",
            threshold,
            entries,
            next_cursor,
            hidden_below_threshold_count=hidden,
            level_filter=level,
            new_since=new_since,
            facets=facets,
        )

    # Provisional: no stored score yet. Score the newest candidates now; store nothing.
    profile = build_profile(skill_profile, preferences)
    on_request_cap = get_settings().feed_on_request_cap
    candidates, over_cap = await listings_service.capped_candidate_set(
        session,
        owner_id,
        role_titles=list(preferences.role_titles) if preferences else [],
        locations=list(preferences.locations) if preferences else [],
        job_types=list(preferences.job_types) if preferences else [],
        cap=on_request_cap,
    )
    weights = current_weights()
    scored = {
        c.listing_id: score(profile, _scoring_listing(c.scoring), weights)[0] for c in candidates
    }
    visible = await listings_service.visible_items(session, owner_id, scored)
    # spec-fresher-polish: never a Listing the Student marked "Not interested".
    hidden_ids = await repo.hidden_postings(session, owner_id, [i.listing.id for i in visible])
    visible = [item for item in visible if item.listing.id not in hidden_ids]
    filters = await _with_keyword_ids(session, filters, [i.listing.id for i in visible])
    matching = [item for item in visible if matches_filters(item, filters)]
    # One card per duplicate posting (spec-feed-quality), as the stored feed does.
    pinned = await repo.viewer_pinned_ids(
        session,
        owner_id,
        [item.listing.id for item in (visible if want_facets else matching)],
    )
    min_score = None if show_below_threshold else threshold
    shown = collapse_duplicates(
        [i for i in matching if min_score is None or scored[i.listing.id] >= min_score],
        scored,
        min_score=min_score,
        pinned=pinned,
    )
    hidden = (
        0
        if show_below_threshold
        else sum(
            1
            for item in collapse_duplicates(matching, scored, min_score=None, pinned=pinned)
            if scored[item.listing.id] < threshold
        )
    )
    entries = sorted(
        (
            FeedEntry(item, scored[item.listing.id], scored[item.listing.id] < threshold)
            for item in shown
        ),
        key=lambda entry: _feed_sort_key(entry, sort),
        reverse=True,
    )[:limit]

    queued = False
    if await _needs_priority_mark(session, owner_id):
        await mark_stale(session, owner_ids=[owner_id], reason=FEED_FIRST_OPEN, priority=True)
        queued = True
    return FeedPage(
        "provisional",
        threshold,
        entries,
        None,
        hidden_below_threshold_count=hidden,
        # A lower bound only when the cap left pool Listings unscored (manual Listings come on
        # top of the cap and never count) and there is a count to qualify.
        hidden_below_threshold_capped=over_cap and hidden > 0,
        queued=queued,
        level_filter=level,
        new_since=new_since,
        facets=(
            feed_facets(
                visible,
                scored,
                filters,
                min_score=min_score,
                pinned=pinned,
                sources_by_kind=await _sources_by_kind(session),
                batch_year=batch_year,
                new_since=new_since,
            )
            if want_facets
            else None
        ),
        facets_approximate=want_facets,
    )


# --------------------------------------------------------------------------- spec-fresher-polish

# "Hidden jobs" in Settings lists at most this many (newest first).
MAX_HIDDEN_LISTED = 200


async def hide_listing(session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID) -> None:
    """Mark a Listing the Student can see "Not interested" (idempotent). The shared Listing
    is never changed. An unknown, expired or someone else's private Listing is a
    :class:`NotFoundError`. Never commits."""
    await listings_service.get_listing(session, owner_id, listing_id)
    await repo.dismiss(session, owner_id, listing_id)


async def unhide_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> None:
    """Show a hidden Listing again (idempotent for a Listing the Student can see, or one they
    hid that has since expired). Anything else is a :class:`NotFoundError`, so another
    Student's private Listing tells nothing. Never commits."""
    if not await repo.dismissed_ids(session, owner_id, [listing_id]):
        await listings_service.get_listing(session, owner_id, listing_id)
        return
    await repo.undismiss(session, owner_id, listing_id)


@dataclass(frozen=True)
class HiddenListing:
    listing_id: uuid.UUID
    title: str
    company: str
    hidden_at: datetime


async def hidden_listings(session: AsyncSession, owner_id: uuid.UUID) -> list[HiddenListing]:
    """The Student's hidden Listings, newest first, at most :data:`MAX_HIDDEN_LISTED`."""
    rows = await repo.dismissed_listings(session, owner_id, limit=MAX_HIDDEN_LISTED)
    return [HiddenListing(*row) for row in rows]


@dataclass(frozen=True)
class NewCount:
    """How many cards of the Student's feed (at the threshold, the Preferences' level
    filters, hidden jobs left out) are new since ``since``; ``scoring``: their scores are
    being recomputed (a count read now may still grow)."""

    count: int
    since: datetime | None
    scoring: bool


async def new_count(
    session: AsyncSession, owner_id: uuid.UUID, *, since: datetime | None = None
) -> NewCount:
    """The dashboard's "N new jobs" (spec-fresher-polish). Without ``since``: since the
    baseline the next feed visit will use (the last visit when it was more than 30 minutes
    ago, else the current session's baseline), so ``/feed?new=1`` shows the same cards; 0
    before any visit. With ``since`` (a refresh run's start): the cards new since then. New
    means ``GREATEST(first_seen_at, first_scored_at)`` after it, as the feed's badges."""
    skill_profile = await profile_service.get_skill_profile(session, owner_id)
    preferences = await profile_service.get_preferences(session, owner_id)
    if not has_scoring_setup(skill_profile, preferences):
        return NewCount(0, None, False)
    state = await repo.get_state(session, owner_id)
    scoring = state is not None and state.scores_stale_since is not None and (
        state.last_computed_at is None or state.last_computed_at < state.scores_stale_since
    )
    if since is None:
        last, baseline, now = await repo.feed_last_visit(session, owner_id)
        if last is None:
            return NewCount(0, None, scoring)
        since = last if now - last > FEED_VISIT_GAP else (baseline or last)
    threshold = (
        int(preferences.threshold)
        if preferences is not None and preferences.threshold is not None
        else DEFAULT_THRESHOLD
    )
    filters = dataclasses.replace(
        with_level(NO_FILTERS, level_filter(preferences, NO_OVERRIDES)), new_since=since
    )
    count = await repo.count_shown(session, owner_id, min_score=threshold, filters=filters)
    return NewCount(count, since, scoring)
