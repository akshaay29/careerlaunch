"""matching.repo: SQL for ``match_scores``, ``match_score_missing_skills`` and
``match_state`` (AD-2), plus the ranked feed (Story 3.3): the ONE allowed cross-module read
(AD-9), which joins ``match_scores`` to ``listings`` and ``sources`` directly."""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import (
    and_,
    delete,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    tuple_,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.modules.listings import dedupe, jobtype, places
from app.modules.listings.repo import FeedKeyword
from app.modules.listings.models import Listing, Source
from app.modules.matching.models import (
    ListingDismissal,
    MatchScore,
    MatchScoreMissingSkill,
    MatchState,
)
from app.modules.matching.scoring import FRESHER_LEVEL_MAX_YEARS

# ``clock_timestamp()``, not ``now()``: a mark made late in a long transaction must still be
# newer than the start of a recompute that began before it.
_MARK_STALE = text(
    """
    INSERT INTO match_state (owner_id, scores_stale_since)
    SELECT o, clock_timestamp() FROM unnest(CAST(:owner_ids AS uuid[])) AS o
    ON CONFLICT (owner_id) DO UPDATE SET scores_stale_since = EXCLUDED.scores_stale_since
    """
)


async def mark_stale(session: AsyncSession, owner_ids: Sequence[uuid.UUID]) -> None:
    """Upsert ``scores_stale_since`` for every owner in one statement."""
    await session.execute(_MARK_STALE, {"owner_ids": list(owner_ids)})


async def state_owner_ids(session: AsyncSession) -> list[uuid.UUID]:
    """Every owner with a ``match_state`` row."""
    result = await session.execute(select(MatchState.owner_id).order_by(MatchState.owner_id))
    return list(result.scalars())


async def owners_with_older_scores(session: AsyncSession, algo_version: int) -> list[uuid.UUID]:
    """Every owner with a stored score of an algorithm older than ``algo_version``. An
    ``EXISTS`` probe answers first, so the hourly sweep is one index-only check once every
    score is current."""
    older = MatchScore.algo_version < algo_version
    if not (await session.execute(select(exists().where(older)))).scalar():
        return []
    stmt = select(MatchScore.owner_id).where(older).distinct().order_by(MatchScore.owner_id)
    return list((await session.execute(stmt)).scalars())


# Students whose stored scores carry the inferred-Fresher level-fit bonus although the
# inference no longer holds (their graduation year is now more than a year ago, or the
# experience or year changed without a recompute): the year rollover's re-score. The
# Preferences table is read by name (profile sits below matching; no import needed).
_FLIPPED_INFERENCE = text(
    """
    SELECT p.owner_id FROM preferences p
    WHERE (p.experience_max_years IS NOT NULL OR p.batch_year IS NULL
           OR p.batch_year < :recent_year)
      AND EXISTS (
        SELECT 1 FROM match_scores s
        WHERE s.owner_id = p.owner_id
          AND s.breakdown -> 'adjustments' @> '[{"name": "level_fit", "inferred": true}]'
      )
    ORDER BY p.owner_id
    """
)


async def owners_with_lapsed_inference(
    session: AsyncSession, recent_year: int
) -> list[uuid.UUID]:
    """Owners with a stored inferred-Fresher bonus whose graduation year is now before
    ``recent_year`` (or who no longer qualify at all)."""
    rows = await session.execute(_FLIPPED_INFERENCE, {"recent_year": recent_year})
    return list(rows.scalars())


async def db_clock(session: AsyncSession) -> datetime:
    return (await session.execute(text("SELECT clock_timestamp()"))).scalar_one()


async def lock_state(session: AsyncSession, owner_id: uuid.UUID) -> MatchState | None:
    """The owner's ``match_state`` row, locked until the transaction ends (None: no row, e.g.
    the account was deleted)."""
    stmt = (
        select(MatchState)
        .where(MatchState.owner_id == owner_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_state(session: AsyncSession, owner_id: uuid.UUID) -> MatchState | None:
    stmt = (
        select(MatchState)
        .where(MatchState.owner_id == owner_id)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def set_computed(
    session: AsyncSession, owner_id: uuid.UUID, *, computed_at: datetime, candidates: int
) -> None:
    await session.execute(
        MatchState.__table__.update()
        .where(MatchState.owner_id == owner_id)
        .values(last_computed_at=computed_at, last_candidates=candidates)
    )


async def owner_scores(session: AsyncSession, owner_id: uuid.UUID) -> dict[uuid.UUID, int]:
    """``{listing_id: score}`` of the owner's stored scores."""
    result = await session.execute(
        select(MatchScore.listing_id, MatchScore.score).where(MatchScore.owner_id == owner_id)
    )
    return {listing_id: score for listing_id, score in result.all()}


@dataclass(frozen=True)
class ScoreRow:
    listing_id: uuid.UUID
    score: int
    breakdown: dict[str, Any]
    algo_version: int
    weights_version: int
    vocab_version: str
    missing_skills: tuple[str, ...]


# Batches keep each statement's bind parameters well under the driver's limit.
_BATCH = 500


def _chunks[T](items: Sequence[T], size: int = _BATCH) -> Iterable[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def upsert_scores(
    session: AsyncSession, owner_id: uuid.UUID, rows: Sequence[ScoreRow], computed_at: datetime
) -> None:
    """Upsert ``rows`` and replace their missing-skill rows."""
    if not rows:
        return
    for chunk in _chunks(rows):
        stmt = insert(MatchScore).values(
            [
                {
                    "owner_id": owner_id,
                    "listing_id": r.listing_id,
                    "score": r.score,
                    "breakdown": r.breakdown,
                    "algo_version": r.algo_version,
                    "weights_version": r.weights_version,
                    "vocab_version": r.vocab_version,
                    "computed_at": computed_at,
                    # Set on insert only: the update below leaves it as it was.
                    "first_scored_at": computed_at,
                }
                for r in chunk
            ]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[MatchScore.owner_id, MatchScore.listing_id],
            set_={
                "score": stmt.excluded.score,
                "breakdown": stmt.excluded.breakdown,
                "algo_version": stmt.excluded.algo_version,
                "weights_version": stmt.excluded.weights_version,
                "vocab_version": stmt.excluded.vocab_version,
                "computed_at": stmt.excluded.computed_at,
            },
        )
        await session.execute(stmt)
        await session.execute(
            delete(MatchScoreMissingSkill).where(
                MatchScoreMissingSkill.owner_id == owner_id,
                MatchScoreMissingSkill.listing_id.in_([r.listing_id for r in chunk]),
            )
        )
    missing = [
        {"owner_id": owner_id, "listing_id": r.listing_id, "skill_id": skill_id}
        for r in rows
        for skill_id in r.missing_skills
    ]
    for chunk in _chunks(missing):
        await session.execute(insert(MatchScoreMissingSkill).values(list(chunk)))


async def delete_scores_except(
    session: AsyncSession, owner_id: uuid.UUID, keep: Sequence[uuid.UUID]
) -> list[uuid.UUID]:
    """Delete the owner's scores for Listings not in ``keep`` (their missing-skill rows
    cascade); returns the Listing ids removed."""
    stmt = delete(MatchScore).where(MatchScore.owner_id == owner_id)
    if keep:
        stmt = stmt.where(MatchScore.listing_id.not_in(list(keep)))
    stmt = stmt.returning(MatchScore.listing_id)
    return list((await session.execute(stmt)).scalars())


async def max_scores(
    session: AsyncSession, listing_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """``{listing_id: max score over every Student}`` for the given Listings that still have
    a stored score (one aggregate query)."""
    if not listing_ids:
        return {}
    result = await session.execute(
        select(MatchScore.listing_id, func.max(MatchScore.score))
        .where(MatchScore.listing_id.in_(list(listing_ids)))
        .group_by(MatchScore.listing_id)
    )
    return {listing_id: int(score) for listing_id, score in result.all()}



# --------------------------------------------------------------------------- feed (Story 3.3)

# ``posted_at DESC NULLS LAST`` as a plain descending key: -infinity sorts after every real
# timestamp, so the keyset is one row comparison over four descending values.
_NO_POST = text("'-infinity'::timestamptz")


def _posted_key():  # noqa: ANN202 (SQL expression)
    return func.coalesce(Listing.posted_at, _NO_POST)


def _shown(owner_id: uuid.UUID, listing: Any = Listing) -> tuple[Any, ...]:
    """The feed's read-time guard: the Listing is visible to the owner and not expired."""
    return (
        or_(listing.visibility_owner_id.is_(None), listing.visibility_owner_id == owner_id),
        listing.expired_at.is_(None),
    )


def _dismissed(owner_id: uuid.UUID, listing: Any = Listing) -> Any:
    """spec-fresher-polish: the owner marked the Listing, or another copy of the same posting
    (``dedupe.same_posting_sql``), "Not interested": hiding one copy hides the posting."""
    hidden = aliased(Listing, name="hidden_copy")
    return exists(
        select(literal(1))
        .select_from(ListingDismissal)
        .join(hidden, hidden.id == ListingDismissal.listing_id)
        .where(
            ListingDismissal.owner_id == owner_id,
            or_(
                hidden.id == listing.id,
                and_(listing.fingerprint.is_not(None), dedupe.same_posting_sql(hidden, listing)),
            ),
        )
    )


def _not_dismissed(owner_id: uuid.UUID, listing: Any = Listing) -> Any:
    """Neither the Listing nor a copy of its posting is hidden by the owner (:func:`_dismissed`)."""
    return ~_dismissed(owner_id, listing)


def _listed(owner_id: uuid.UUID, listing: Any = Listing) -> tuple[Any, ...]:
    """What the feed lists: :func:`_shown` and not dismissed by the owner."""
    return (*_shown(owner_id, listing), _not_dismissed(owner_id, listing))


@dataclass(frozen=True)
class FeedKey:
    """The keyset of one feed row: ``posted_at`` None sorts last. ``score`` is None for the
    ``newest`` sort, whose keyset has no score."""

    score: int | None
    posted_at: datetime | None
    first_seen_at: datetime
    listing_id: uuid.UUID
    # spec-feed-ux: the first page's "new since" baseline, so a later page keeps it.
    new_since: datetime | None = None


FeedSort = Literal["score", "newest"]

# The "remote" heuristic (no workplace field yet): these words in the location or title, case
# ignored. Both the SQL filter and its Python twin (``service.matches_filters``) use them.
REMOTE_WORDS = ("remote", "work from home", "work-from-home", "wfh")


@dataclass(frozen=True)
class FeedFilters:
    """Optional feed filters. ``job_types``: any of them (a NULL job type matches only when
    empty; ``full_time`` also keeps ``contract``, :func:`jobtype.with_contract`). ``location``: a case-insensitive substring of the location. ``remote``: the
    location or title mentions one of :data:`REMOTE_WORDS` (a heuristic). ``sources``: any of
    these Source ids (spec-multi-source-collection).

    spec-experience-and-batch-filter: ``max_experience_years`` N keeps Listings whose
    ``experience_min_years`` is at most N, and those that state none unless
    ``hide_unstated_experience`` (which alone keeps only Listings that state one).
    ``batch_year`` keeps Listings whose ``eligible_batches`` include it or are NULL.

    spec-fresher-polish: ``max_experience_years`` of at most :data:`FRESHER_LEVEL_MAX_YEARS`
    also hides Listings whose title carries a seniority marker (``senior_title``).
    ``keyword``: a prefix tsquery over the title, company and skills (``search_doc``
    weights A, B, C); its Python twin reads ``keyword_ids``, the ids that match it."""

    job_types: tuple[str, ...] = ()
    location: str | None = None
    remote: bool = False
    sources: tuple[str, ...] = ()
    max_experience_years: int | None = None
    hide_unstated_experience: bool = False
    batch_year: int | None = None
    # spec-feed-ux: only Listings first seen after this ("New only").
    new_since: datetime | None = None
    # spec-fresher-polish: the feed's keyword search, and (for the Python twin) the ids of
    # the scored Listings it matches (None: not computed).
    keyword: FeedKeyword | None = None
    keyword_ids: frozenset[uuid.UUID] | None = None


NO_FILTERS = FeedFilters()


def hides_senior(max_experience_years: int | None) -> bool:
    """Whether an experience bucket hides senior titles (Fresher or up to 1 year)."""
    return max_experience_years is not None and max_experience_years <= FRESHER_LEVEL_MAX_YEARS


def keyword_sql(keyword: FeedKeyword, listing: Any = Listing) -> Any:
    """``search_doc`` matches the keyword tsquery (built from sanitised tokens only); a
    stop-word-only keyword matches each token as a whole word (``\\m...\\M``, case-insensitive)
    in the title or company. Tokens are letters and digits, so they are safe in a regex."""
    if keyword.tsquery is not None:
        return listing.search_doc.op("@@")(
            func.to_tsquery(literal_column("'english'::regconfig"), literal(keyword.tsquery))
        )
    patterns = [literal(rf"\m{word}\M") for word in keyword.words]
    return and_(
        *(or_(listing.title.op("~*")(p), listing.company.op("~*")(p)) for p in patterns)
    )


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _contains(column: Any, value: str) -> Any:
    return column.ilike(f"%{_like_escape(value)}%", escape="\\")


def location_clause(column: Any, term: str) -> Any:
    """The location filter: a case-insensitive substring of ``term``, or (spec-feed-quality)
    a whole-word spelling of a city the term names (``places.city_aliases``: "Bengaluru" also
    matches "Bangalore"). The Python twin is ``service.location_matches``."""
    aliases = places.city_aliases(term)
    if not aliases:
        return _contains(column, term)
    return or_(_contains(column, term), column.op("~*")(places.alias_sql_regex(aliases)))


def new_at_sql(listing: Any = Listing, score: Any = MatchScore) -> Any:
    """When a card became new to its owner: ``GREATEST(first_seen_at, first_scored_at)``
    (a score row stored before 0025 has none: ``first_seen_at``). The Python twin is
    ``service.new_at``."""
    return func.greatest(listing.first_seen_at, score.first_scored_at)


def _filtered(
    filters: FeedFilters, listing: Any = Listing, score: Any = MatchScore
) -> list[Any]:
    clauses: list[Any] = []
    if filters.job_types:
        clauses.append(listing.job_type.in_(jobtype.with_contract(filters.job_types)))
    if filters.location:
        clauses.append(location_clause(listing.location, filters.location))
    if filters.sources:
        clauses.append(listing.source.in_(list(filters.sources)))
    if filters.remote:
        clauses.append(
            or_(
                *(
                    _contains(column, word)
                    for word in REMOTE_WORDS
                    for column in (listing.location, listing.title)
                )
            )
        )
    stated = listing.experience_min_years.is_not(None)
    if hides_senior(filters.max_experience_years):
        clauses.append(listing.senior_title.is_not(True))
    if filters.keyword:
        clauses.append(keyword_sql(filters.keyword, listing))
    if filters.max_experience_years is not None:
        within = listing.experience_min_years <= filters.max_experience_years
        clauses.append(
            within if filters.hide_unstated_experience else or_(~stated, within)
        )
    elif filters.hide_unstated_experience:
        clauses.append(stated)
    if filters.batch_year is not None:
        clauses.append(
            or_(
                listing.eligible_batches.is_(None),
                listing.eligible_batches.any(filters.batch_year),
            )
        )
    if filters.new_since is not None:
        clauses.append(new_at_sql(listing, score) > filters.new_since)
    return clauses


# --------------------------------------------------------------------------- duplicates
# spec-feed-quality: a requisition posted several times (same company, normalised title and
# city: the same ``fingerprint``) shows as one card. Collapsed at read time, so nothing is
# deleted or expired and every copy stays alive on its own board.


def _not_shadowed(owner_id: uuid.UUID, filters: FeedFilters, *, min_score: int | None) -> Any:
    """The feed's duplicate collapse (spec-feed-quality, ``listings.dedupe``): keep the
    Listing unless it has a fingerprint, the owner has not saved it, and another copy of the
    same posting (``dedupe.same_posting_sql``) that the owner has a stored score for, can
    see, has not saved, matches ``filters`` (and scores at least ``min_score``) ranks above
    it: the higher score first, then the Source's precedence, the newest ``first_seen_at``
    and the larger id. Score first: "Show below my threshold" never swaps a copy above the
    threshold for one below it. A copy the owner saved is never hidden and never hides
    another."""
    other = aliased(Listing, name="sibling")
    other_score = aliased(MatchScore, name="sibling_score")
    better = tuple_(
        other_score.score, dedupe.precedence_sql(other), other.first_seen_at, other.id
    ) > tuple_(
        MatchScore.score, dedupe.precedence_sql(Listing), Listing.first_seen_at, Listing.id
    )
    sibling = (
        select(other.id)
        .select_from(other_score)
        .join(other, other.id == other_score.listing_id)
        .where(
            other_score.owner_id == owner_id,
            dedupe.same_posting_sql(other, Listing),
            other.id != Listing.id,
            *_listed(owner_id, other),
            *_filtered(filters, other, other_score),
            better,
            ~dedupe.viewer_pinned_sql(owner_id, other),
        )
    )
    if min_score is not None:
        sibling = sibling.where(other_score.score >= min_score)
    return or_(
        Listing.fingerprint.is_(None),
        dedupe.viewer_pinned_sql(owner_id, Listing),
        ~exists(sibling),
    )


async def viewer_pinned_ids(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: list[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``listing_ids`` the owner has saved (the provisional collapse's twin of
    ``dedupe.viewer_pinned_sql``)."""
    if not listing_ids:
        return set()
    rows = await session.execute(dedupe.viewer_pinned_ids_query(owner_id, listing_ids))
    return set(rows.scalars())


async def feed_page(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    min_score: int | None,
    limit: int,
    after: FeedKey | None,
    filters: FeedFilters = NO_FILTERS,
    sort: FeedSort = "score",
) -> list[tuple[Listing, str, int, datetime | None]]:
    """One page of the owner's stored scores (with ``first_scored_at``) joined to their
    Listings and Sources, in one
    query (uses the ``(owner_id, score DESC)`` index): only Listings visible to the owner and
    not expired (a stale score row of an expired, taken-down or now-private Listing never
    shows), matching ``filters``, ``score >= min_score`` unless None, one card per duplicate
    posting (:func:`_not_shadowed`). Ordered ``score DESC, posted_at DESC NULLS LAST,
    first_seen_at DESC, id DESC`` (``sort="score"``) or without the score
    (``sort="newest"``); ``after`` is the exclusive keyset cursor of the same sort."""
    posted = _posted_key()
    stmt = (
        select(Listing, Source.label, MatchScore.score, MatchScore.first_scored_at)
        .select_from(MatchScore)
        .join(Listing, Listing.id == MatchScore.listing_id)
        .join(Source, Source.id == Listing.source)
        .where(
            MatchScore.owner_id == owner_id,
            *_listed(owner_id),
            *_filtered(filters),
            _not_shadowed(owner_id, filters, min_score=min_score),
        )
    )
    if min_score is not None:
        stmt = stmt.where(MatchScore.score >= min_score)
    if after is not None:
        after_posted = (
            literal(after.posted_at, type_=Listing.posted_at.type)
            if after.posted_at is not None
            else _NO_POST
        )
        tail = (
            after_posted,
            literal(after.first_seen_at, type_=Listing.first_seen_at.type),
            literal(after.listing_id, type_=Listing.id.type),
        )
        if sort == "score":
            stmt = stmt.where(
                tuple_(MatchScore.score, posted, Listing.first_seen_at, Listing.id)
                < tuple_(literal(after.score), *tail)
            )
        else:
            stmt = stmt.where(tuple_(posted, Listing.first_seen_at, Listing.id) < tuple_(*tail))
    order = (posted.desc(), Listing.first_seen_at.desc(), Listing.id.desc())
    if sort == "score":
        order = (MatchScore.score.desc(), *order)
    stmt = stmt.order_by(*order).limit(limit).execution_options(populate_existing=True)
    rows = (await session.execute(stmt)).all()
    return [(listing, label, int(score), first) for listing, label, score, first in rows]


async def has_scores(session: AsyncSession, owner_id: uuid.UUID) -> bool:
    """Whether the owner has a stored score for a Listing the feed can show (visible to them,
    not expired; the same predicates as :func:`feed_page`)."""
    stmt = (
        select(MatchScore.listing_id)
        .join(Listing, Listing.id == MatchScore.listing_id)
        .where(MatchScore.owner_id == owner_id, *_shown(owner_id))
    )
    return bool((await session.execute(select(exists(stmt)))).scalar())


async def count_below(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    below: int,
    filters: FeedFilters = NO_FILTERS,
) -> int:
    """How many of the owner's stored scores the feed could show (the same predicates and
    ``filters`` as :func:`feed_page`) are under ``below``, in one query (uses the
    ``(owner_id, score DESC)`` index). A duplicate posting counts once, and not at all when
    one of its copies is shown above the threshold."""
    stmt = (
        select(func.count())
        .select_from(MatchScore)
        .join(Listing, Listing.id == MatchScore.listing_id)
        .where(
            MatchScore.owner_id == owner_id,
            MatchScore.score < below,
            *_listed(owner_id),
            *_filtered(filters),
            # Score ranks first, so a copy shown above the threshold also hides this one.
            _not_shadowed(owner_id, filters, min_score=None),
        )
    )
    return int((await session.execute(stmt)).scalar_one())


async def scored_listings(
    session: AsyncSession, owner_id: uuid.UUID
) -> list[tuple[Listing, str, int, datetime | None]]:
    """Every stored score of the owner that the feed could show (visible, unexpired: the
    same guard as :func:`feed_page`), with its Listing, Source label and
    ``first_scored_at``, in one query: the facet counts' set (spec-feed-ux). Bounded by the
    candidate cap (500) plus the owner's manual Listings; the deferred columns
    (``search_doc``, descriptions) are not loaded."""
    stmt = (
        select(Listing, Source.label, MatchScore.score, MatchScore.first_scored_at)
        .select_from(MatchScore)
        .join(Listing, Listing.id == MatchScore.listing_id)
        .join(Source, Source.id == Listing.source)
        .where(MatchScore.owner_id == owner_id, *_listed(owner_id))
        .execution_options(populate_existing=True)
    )
    rows = (await session.execute(stmt)).all()
    return [(listing, label, int(value), first) for listing, label, value, first in rows]


# --------------------------------------------------------------------------- feed visits
# spec-feed-ux: "new since your last visit". A visit more than ``gap`` after the last one
# starts a new session: its baseline becomes the previous visit's last activity. Within a
# session the baseline stays, so "New" badges survive reloads. The first visit ever sets the
# baseline to now (nothing is new). ``now()``: one reading per statement.
_RECORD_VISIT = text(
    """
    INSERT INTO match_state (owner_id, feed_last_visit_at, feed_new_since)
    VALUES (:owner_id, now(), now())
    ON CONFLICT (owner_id) DO UPDATE SET
        feed_new_since = CASE
            WHEN match_state.feed_last_visit_at IS NULL THEN EXCLUDED.feed_new_since
            WHEN EXCLUDED.feed_last_visit_at - match_state.feed_last_visit_at
                 > CAST(:gap AS interval)
            THEN match_state.feed_last_visit_at
            ELSE COALESCE(match_state.feed_new_since, match_state.feed_last_visit_at)
        END,
        feed_last_visit_at = EXCLUDED.feed_last_visit_at
    RETURNING feed_new_since
    """
)


_LOCK_NOT_AVAILABLE = "55P03"


async def record_feed_visit(
    session: AsyncSession, owner_id: uuid.UUID, *, gap: timedelta, lock_timeout_ms: int
) -> datetime | None:
    """Record a feed visit now; returns the "new since" baseline of this visit, or None when
    the owner's ``match_state`` row stayed locked (a recompute) for ``lock_timeout_ms``: the
    visit is skipped, never waited for. Runs in a savepoint; the caller commits at once, so
    the row lock is never held across the feed's reads."""
    previous = (await session.execute(text("SELECT current_setting('lock_timeout')"))).scalar_one()
    try:
        async with session.begin_nested():
            await session.execute(
                text("SELECT set_config('lock_timeout', :v, true)"),
                {"v": f"{int(lock_timeout_ms)}ms"},
            )
            row = await session.execute(_RECORD_VISIT, {"owner_id": owner_id, "gap": gap})
            baseline = row.scalar_one()
    except DBAPIError as exc:
        # The savepoint rollback also undid the set_config.
        if getattr(exc.orig, "sqlstate", None) != _LOCK_NOT_AVAILABLE:
            raise
        return None
    await session.execute(text("SELECT set_config('lock_timeout', :v, true)"), {"v": previous})
    return baseline


async def feed_new_since(session: AsyncSession, owner_id: uuid.UUID) -> datetime | None:
    """The owner's current "new since" baseline; None before the first recorded visit."""
    stmt = select(MatchState.feed_new_since).where(MatchState.owner_id == owner_id)
    return (await session.execute(stmt)).scalar_one_or_none()


# --------------------------------------------------------------------------- breakdowns (3.4)


async def shown_scores(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, dict[str, Any]]]:
    """``{listing_id: (score, breakdown)}`` of the owner's stored scores for the given
    Listings that are visible to them and not expired (the feed's read-time guard), in one
    query. A stale row of an expired or hidden Listing is left out."""
    if not listing_ids:
        return {}
    stmt = (
        select(MatchScore.listing_id, MatchScore.score, MatchScore.breakdown)
        .join(Listing, Listing.id == MatchScore.listing_id)
        .where(
            MatchScore.owner_id == owner_id,
            MatchScore.listing_id.in_(list(listing_ids)),
            *_shown(owner_id),
        )
    )
    return {
        listing_id: (int(value), breakdown)
        for listing_id, value, breakdown in (await session.execute(stmt)).all()
    }


# --------------------------------------------------------------------------- spec-fresher-polish


async def keyword_matches(
    session: AsyncSession, listing_ids: Sequence[uuid.UUID], keyword: FeedKeyword
) -> frozenset[uuid.UUID]:
    """The ids among ``listing_ids`` whose ``search_doc`` matches the keyword tsquery (the
    Python twin's input for ``FeedFilters.keyword``), in one query."""
    if not listing_ids:
        return frozenset()
    stmt = select(Listing.id).where(
        Listing.id.in_(list(listing_ids)), keyword_sql(keyword)
    )
    return frozenset((await session.execute(stmt)).scalars())


async def dismiss(session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID) -> None:
    """Mark a Listing "Not interested" for the owner (idempotent: an existing row keeps its
    time)."""
    stmt = (
        insert(ListingDismissal)
        .values(owner_id=owner_id, listing_id=listing_id)
        .on_conflict_do_nothing(index_elements=["owner_id", "listing_id"])
    )
    await session.execute(stmt)


async def undismiss(session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID) -> None:
    await session.execute(
        delete(ListingDismissal).where(
            ListingDismissal.owner_id == owner_id, ListingDismissal.listing_id == listing_id
        )
    )


async def dismissed_ids(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``listing_ids`` the owner has marked "Not interested"."""
    if not listing_ids:
        return set()
    stmt = select(ListingDismissal.listing_id).where(
        ListingDismissal.owner_id == owner_id,
        ListingDismissal.listing_id.in_(list(listing_ids)),
    )
    return set((await session.execute(stmt)).scalars())


async def hidden_postings(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    """The ids among ``listing_ids`` the owner hid, or whose posting they hid through another
    copy (the provisional feed's twin of :func:`_not_dismissed`)."""
    if not listing_ids:
        return set()
    stmt = select(Listing.id).where(
        Listing.id.in_(list(listing_ids)), _dismissed(owner_id, Listing)
    )
    return set((await session.execute(stmt)).scalars())


async def dismissed_listings(
    session: AsyncSession, owner_id: uuid.UUID, *, limit: int
) -> list[tuple[uuid.UUID, str, str, datetime]]:
    """``(listing_id, title, company, hidden_at)`` of the owner's hidden Listings, newest
    first (expired ones too: they can still be unhidden)."""
    stmt = (
        select(Listing.id, Listing.title, Listing.company, ListingDismissal.created_at)
        .join(ListingDismissal, ListingDismissal.listing_id == Listing.id)
        .where(ListingDismissal.owner_id == owner_id)
        .order_by(ListingDismissal.created_at.desc(), Listing.id.desc())
        .limit(limit)
    )
    return [
        (listing_id, title or "", company or "", at)
        for listing_id, title, company, at in (await session.execute(stmt)).all()
    ]


async def count_shown(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    min_score: int | None,
    filters: FeedFilters = NO_FILTERS,
) -> int:
    """How many cards :func:`feed_page` would list for ``filters`` (all pages): the same
    guard, filters, threshold and duplicate collapse, in one count query."""
    stmt = (
        select(func.count())
        .select_from(MatchScore)
        .join(Listing, Listing.id == MatchScore.listing_id)
        .where(
            MatchScore.owner_id == owner_id,
            *_listed(owner_id),
            *_filtered(filters),
            _not_shadowed(owner_id, filters, min_score=min_score),
        )
    )
    if min_score is not None:
        stmt = stmt.where(MatchScore.score >= min_score)
    return int((await session.execute(stmt)).scalar_one())


async def feed_last_visit(
    session: AsyncSession, owner_id: uuid.UUID
) -> tuple[datetime | None, datetime | None, datetime]:
    """``(feed_last_visit_at, feed_new_since, now)`` of the owner (None before any visit)."""
    row = (
        await session.execute(
            select(MatchState.feed_last_visit_at, MatchState.feed_new_since).where(
                MatchState.owner_id == owner_id
            )
        )
    ).one_or_none()
    now = (await session.execute(text("SELECT now()"))).scalar_one()
    if row is None:
        return None, None, now
    return row[0], row[1], now


# Students with a stored, above-zero score of a Listing posted (else first seen) more than
# ``days`` calendar days ago in India, whose breakdown has no old-posting penalty yet: their
# scores aged past the rule since they were computed (spec-fresher-polish).
_UNAGED = text(
    """
    SELECT DISTINCT s.owner_id FROM match_scores s
    JOIN listings l ON l.id = s.listing_id
    WHERE s.score > 0
      AND s.algo_version >= :algo
      AND l.expired_at IS NULL
      AND (now() AT TIME ZONE 'Asia/Kolkata')::date
          - (COALESCE(l.posted_at, l.first_seen_at) AT TIME ZONE 'Asia/Kolkata')::date > :days
      AND NOT COALESCE(s.breakdown -> 'adjustments' @> '[{"name": "old_posting"}]', false)
    ORDER BY s.owner_id
    """
)


async def owners_with_unaged_scores(
    session: AsyncSession, *, algo_version: int, days: int
) -> list[uuid.UUID]:
    """Owners with a stored score (of ``algo_version`` or later) that should now carry the
    old-posting penalty and does not."""
    rows = await session.execute(_UNAGED, {"algo": algo_version, "days": days})
    return list(rows.scalars())
