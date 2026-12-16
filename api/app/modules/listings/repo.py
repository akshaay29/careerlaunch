"""listings.repo: SQL for the ``sources``, ``listings``, ``provider_runs`` and
``listing_blocks`` tables only (AD-2)."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Float,
    and_,
    Text,
    bindparam,
    case,
    delete,
    exists,
    false,
    func,
    literal_column,
    or_,
    select,
    text,
    true,
    tuple_,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, undefer
from sqlalchemy.sql.elements import quoted_name
from sqlalchemy.sql.functions import Function

from app.core.clock import local_day
from app.modules.listings import dedupe, jobtype, places
from app.modules.listings.models import (
    CompanyBoard,
    Listing,
    PersonalSource,
    ProviderRun,
    Source,
    SourcePass,
)
from app.ports.source_adapter import MANUAL_SOURCE


async def get_source(session: AsyncSession, source_id: str) -> Source | None:
    return await session.get(Source, source_id, populate_existing=True)


async def upsert_source(session: AsyncSession, source_id: str, label: str) -> None:
    """Create the Source (enabled) or refresh its label; ``enabled`` is never changed."""
    stmt = (
        insert(Source)
        .values(id=source_id, label=label)
        .on_conflict_do_update(index_elements=[Source.id], set_={"label": label})
    )
    await session.execute(stmt)


# One statement: insert, or refresh on (source, source_job_id). The full description reaches
# Postgres only as the ``:description`` bind parameter of ``to_tsvector`` (AD-7): its
# lexemes are stored in ``search_doc``. Only the bounded display text (spec-feed-ux,
# ``:kept_description``, at most 2,500 characters or a LinkedIn excerpt) is stored.
#
# On conflict, only an AUTHORISED writer refreshes the content: a contributing collector, or
# the collector the row is private to. Anyone else (a non-contributing Student re-collecting
# a pool row or another Student's private row) only advances ``last_seen_at``, so their scrape
# is never shared without consent. An authorised refresh keeps known values when the new
# scrape is thinner (NULL / empty fields, no skills, no description), and a Listing seen again
# whose deadline is unknown or not past is no longer expired.
#
# Visibility only widens: a contributing collector makes a private row public (NULL) and
# becomes its ``collected_by``; a non-contributing collector never changes a row's
# visibility or collector.
_AUTH = (
    "COALESCE(CAST(:contributes AS boolean) "
    "OR l.visibility_owner_id = CAST(:collected_by AS uuid), false)"
)
_DEADLINE = "COALESCE(EXCLUDED.deadline, l.deadline)"
# spec-feed-quality: the refinement rules an ingest applies (internship from the title, the
# fingerprint); a row with an older or no version is the quality backfill's to do.
# 2 (spec-fresher-polish): contract titles, the seniority marker (``senior_title``).
QUALITY_VERSION = 2
# The experience pair (spec-experience-and-batch-filter) is replaced as a pair, from a scrape
# with a description or one whose title alone gave a value; a thinner scrape keeps it.
_LEVELS_FRESH = (
    "(CAST(:description AS text) <> '' OR EXCLUDED.experience_min_years IS NOT NULL)"
)
_UPSERT = text(
    f"""
    WITH seen AS (SELECT clock_timestamp() AS ts)
    INSERT INTO listings AS l (
        id, source, source_job_id, url, title, company, location, job_type,
        posted_at, deadline, skills, vocab_version, search_doc,
        first_seen_at, last_seen_at, collected_by, visibility_owner_id, fingerprint,
        experience_min_years, experience_max_years, eligible_batches, levels_source,
        quality_version, description, description_trimmed, senior_title, salary, flags
    )
    VALUES (
        :id, :source, :source_job_id, :url, :title, :company, :location, :job_type,
        :posted_at, :deadline, CAST(:skills AS text[]), :vocab_version,
        setweight(to_tsvector('english'::regconfig, CAST(:title AS text)), 'A')
          || setweight(to_tsvector('english'::regconfig, CAST(:company AS text)), 'B')
          || setweight(to_tsvector('english'::regconfig, CAST(:skill_labels AS text)), 'C')
          || setweight(to_tsvector('english'::regconfig, CAST(:description AS text)), 'D'),
        -- One clock reading for both columns, so a new row has first_seen_at = last_seen_at
        -- exactly (two clock_timestamp() calls could differ by a microsecond).
        (SELECT ts FROM seen), (SELECT ts FROM seen),
        CAST(:collected_by AS uuid),
        CASE WHEN CAST(:contributes AS boolean) THEN NULL ELSE CAST(:collected_by AS uuid) END,
        CAST(:fingerprint AS text),
        CAST(:experience_min_years AS smallint),
        CAST(:experience_max_years AS smallint),
        CAST(:eligible_batches AS smallint[]),
        'ingest',
        {QUALITY_VERSION},
        CAST(:kept_description AS text),
        CAST(:description_trimmed AS boolean),
        CAST(:senior_title AS boolean),
        NULLIF(CAST(:salary AS text), ''),
        CAST(:flags AS text[])
    )
    ON CONFLICT (source, source_job_id) DO UPDATE SET
        url = CASE WHEN {_AUTH} THEN EXCLUDED.url ELSE l.url END,
        title = CASE WHEN {_AUTH} THEN EXCLUDED.title ELSE l.title END,
        company = CASE WHEN {_AUTH} THEN COALESCE(NULLIF(EXCLUDED.company, ''), l.company)
                       ELSE l.company END,
        location = CASE WHEN {_AUTH} THEN COALESCE(NULLIF(EXCLUDED.location, ''), l.location)
                        ELSE l.location END,
        job_type = CASE WHEN {_AUTH} THEN COALESCE(EXCLUDED.job_type, l.job_type)
                        ELSE l.job_type END,
        posted_at = CASE WHEN {_AUTH} THEN COALESCE(EXCLUDED.posted_at, l.posted_at)
                         ELSE l.posted_at END,
        deadline = CASE WHEN {_AUTH} THEN {_DEADLINE} ELSE l.deadline END,
        skills = CASE WHEN {_AUTH} AND cardinality(EXCLUDED.skills) > 0
                      THEN EXCLUDED.skills ELSE l.skills END,
        vocab_version = CASE WHEN {_AUTH} AND cardinality(EXCLUDED.skills) > 0
                             THEN EXCLUDED.vocab_version ELSE l.vocab_version END,
        search_doc = CASE WHEN {_AUTH} THEN
                ts_filter(EXCLUDED.search_doc, '{{a}}')
                || CASE WHEN EXCLUDED.company = '' THEN ts_filter(l.search_doc, '{{b}}')
                        ELSE ts_filter(EXCLUDED.search_doc, '{{b}}') END
                || CASE WHEN cardinality(EXCLUDED.skills) = 0 THEN ts_filter(l.search_doc, '{{c}}')
                        ELSE ts_filter(EXCLUDED.search_doc, '{{c}}') END
                || CASE WHEN CAST(:description AS text) = ''
                        THEN ts_filter(l.search_doc, '{{d}}')
                        ELSE ts_filter(EXCLUDED.search_doc, '{{d}}') END
            ELSE l.search_doc END,
        expired_at = CASE WHEN {_AUTH}
                               AND ({_DEADLINE} IS NULL OR {_DEADLINE} >= CAST(:today AS date))
                          THEN NULL ELSE l.expired_at END,
        last_seen_at = EXCLUDED.last_seen_at,
        fingerprint = CASE WHEN {_AUTH} THEN EXCLUDED.fingerprint ELSE l.fingerprint END,
        experience_min_years = CASE WHEN {_AUTH} AND {_LEVELS_FRESH}
                                    THEN EXCLUDED.experience_min_years
                                    ELSE l.experience_min_years END,
        experience_max_years = CASE WHEN {_AUTH} AND {_LEVELS_FRESH}
                                    THEN EXCLUDED.experience_max_years
                                    ELSE l.experience_max_years END,
        eligible_batches = CASE WHEN {_AUTH} AND (CAST(:description AS text) <> ''
                                                  OR EXCLUDED.eligible_batches IS NOT NULL)
                                THEN EXCLUDED.eligible_batches ELSE l.eligible_batches END,
        -- Read from a full description: the backfill never touches the row again. A refresh
        -- without one leaves the marker (a never-extracted row stays the backfill's).
        levels_source = CASE WHEN {_AUTH} AND CAST(:description AS text) <> ''
                             THEN 'ingest' ELSE l.levels_source END,
        -- The job type and fingerprint were just written by this release's rules.
        quality_version = CASE WHEN {_AUTH} THEN {QUALITY_VERSION} ELSE l.quality_version END,
        -- spec-fresher-polish: read from the title just written.
        senior_title = CASE WHEN {_AUTH} THEN EXCLUDED.senior_title ELSE l.senior_title END,
        -- spec-personal-sources: a thinner scrape (no pay text) keeps the stored one.
        salary = CASE WHEN {_AUTH} THEN COALESCE(EXCLUDED.salary, l.salary) ELSE l.salary END,
        -- spec-indeed-source: the pay / bond notes of a full scrape replace the stored ones (an
        -- empty array clears them); a scrape that read none (NULL, a thin one) keeps them, as
        -- the pay text above is kept.
        flags = CASE WHEN {_AUTH} THEN COALESCE(EXCLUDED.flags, l.flags) ELSE l.flags END,
        -- spec-feed-ux: the shown text; a thinner scrape (no description) keeps the old one.
        description = CASE WHEN {_AUTH} AND CAST(:kept_description AS text) IS NOT NULL
                           THEN EXCLUDED.description ELSE l.description END,
        description_trimmed = CASE WHEN {_AUTH} AND CAST(:kept_description AS text) IS NOT NULL
                                   THEN EXCLUDED.description_trimmed
                                   ELSE l.description_trimmed END,
        collected_by = CASE
            WHEN CAST(:contributes AS boolean) AND l.visibility_owner_id IS NOT NULL
            THEN EXCLUDED.collected_by
            ELSE l.collected_by
        END,
        visibility_owner_id = CASE
            WHEN CAST(:contributes AS boolean) THEN NULL
            ELSE l.visibility_owner_id
        END
    RETURNING id, (xmax = 0) AS created, visibility_owner_id
    """
)


@dataclass(frozen=True)
class UpsertResult:
    listing_id: uuid.UUID
    created: bool
    visibility_owner_id: uuid.UUID | None
    # True: the draft was another Source's copy of this (pool) Listing; nothing was written
    # but its ``last_seen_at``.
    duplicate: bool = False


async def upsert_listing(
    session: AsyncSession,
    *,
    source: str,
    source_job_id: str,
    url: str | None,
    title: str,
    company: str,
    location: str,
    job_type: str | None,
    posted_at: datetime | None,
    deadline: date | None,
    skills: list[str],
    skill_labels: str,
    vocab_version: str,
    description: str,
    collected_by: uuid.UUID | None,
    contributes_to_pool: bool,
    fingerprint: str | None = None,
    experience_min_years: int | None = None,
    experience_max_years: int | None = None,
    eligible_batches: Sequence[int] = (),
    kept_description: str | None = None,
    description_trimmed: bool | None = None,
    senior_title: bool | None = None,
    salary: str = "",
    flags: Sequence[str] | None = None,
) -> UpsertResult:
    """Insert or refresh one Listing; returns its id, whether it was inserted, and its
    visibility after the write. ``eligible_batches`` empty is stored as NULL.
    ``kept_description`` (spec-feed-ux) is the bounded text stored for display; None keeps
    the stored one on a refresh."""
    row = (
        await session.execute(
            _UPSERT,
            {
                "id": uuid.uuid7(),
                "source": source,
                "source_job_id": source_job_id,
                "url": url,
                "title": title,
                "company": company,
                "location": location,
                "job_type": job_type,
                "posted_at": posted_at,
                "deadline": deadline,
                "skills": skills,
                "skill_labels": skill_labels,
                "vocab_version": vocab_version,
                "description": description,
                "collected_by": collected_by,
                "contributes": contributes_to_pool,
                "fingerprint": fingerprint,
                "experience_min_years": experience_min_years,
                "experience_max_years": experience_max_years,
                "eligible_batches": list(eligible_batches) or None,
                "kept_description": kept_description,
                "description_trimmed": (
                    None if kept_description is None else bool(description_trimmed)
                ),
                "senior_title": senior_title,
                "salary": salary,
                "flags": None if flags is None else list(flags),
                # A deadline is a day in India (spec-feed-ux): compare with today in IST.
                "today": local_day(None),
            },
        )
    ).one()
    return UpsertResult(row.id, bool(row.created), row.visibility_owner_id)


def _visible_to(actor_id: uuid.UUID, listing: Any = Listing):  # noqa: ANN202 (SQL expression)
    return or_(listing.visibility_owner_id.is_(None), listing.visibility_owner_id == actor_id)


def _not_shadowed(actor_id: uuid.UUID, *siblings_in: Any) -> Any:
    """Browse and search's duplicate collapse (spec-feed-quality, :mod:`dedupe`): keep the
    Listing unless it has a fingerprint, ``actor_id`` has not saved it, and another copy of
    the same posting (:func:`dedupe.same_posting_sql`) that ``actor_id`` can see, has not
    saved, is unexpired (and passes ``siblings_in``) ranks above it: the Source's precedence,
    then the newest ``first_seen_at``, then the larger id. A copy the actor saved is never
    hidden and never hides another."""
    other = aliased(Listing, name="sibling")
    better = tuple_(
        dedupe.precedence_sql(other), other.first_seen_at, other.id
    ) > tuple_(dedupe.precedence_sql(Listing), Listing.first_seen_at, Listing.id)
    sibling = select(other.id).where(
        dedupe.same_posting_sql(other, Listing),
        other.id != Listing.id,
        _visible_to(actor_id, other),
        other.expired_at.is_(None),
        better,
        ~dedupe.viewer_pinned_sql(actor_id, other),
        *(clause(other) for clause in siblings_in),
    )
    return or_(
        Listing.fingerprint.is_(None),
        dedupe.viewer_pinned_sql(actor_id, Listing),
        ~exists(sibling),
    )


async def browse_page(
    session: AsyncSession,
    actor_id: uuid.UUID,
    *,
    limit: int,
    after: tuple[datetime, uuid.UUID] | None,
) -> list[tuple[Listing, str]]:
    """Listings visible to ``actor_id`` and not expired, one per duplicate posting
    (:func:`_not_shadowed`), newest first by ``(first_seen_at, id)``; ``after`` is the
    exclusive keyset cursor. Each row comes with its Source label."""
    stmt = (
        select(Listing, Source.label)
        .join(Source, Source.id == Listing.source)
        .where(
            _visible_to(actor_id), Listing.expired_at.is_(None), _not_shadowed(actor_id)
        )
    )
    if after is not None:
        stmt = stmt.where(tuple_(Listing.first_seen_at, Listing.id) < tuple_(*after))
    stmt = (
        stmt.order_by(Listing.first_seen_at.desc(), Listing.id.desc())
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return [(listing, label) for listing, label in (await session.execute(stmt)).all()]


_trgm_schema_cache: str | None = None


async def _trgm_schema(session: AsyncSession) -> str:
    """The schema ``pg_trgm`` lives in (``extensions`` on Supabase, ``public`` on plain
    Postgres, or wherever it was already enabled). The session's ``search_path`` is ``app``,
    so its functions and operators are always schema-qualified."""
    global _trgm_schema_cache
    if _trgm_schema_cache is None:
        name = (
            await session.execute(
                text(
                    "SELECT n.nspname FROM pg_extension e "
                    "JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'pg_trgm'"
                )
            )
        ).scalar_one_or_none()
        if name is None:
            raise RuntimeError("the pg_trgm extension is not enabled (run the migrations)")
        _trgm_schema_cache = str(name)
    return _trgm_schema_cache


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def trigram_expressions(schema: str, phrase: Any, title_company: Any) -> tuple[Any, Any]:
    """``(similar, similarity)`` for ``phrase`` against ``title_company``: the ``<%`` test and
    ``word_similarity()``, both qualified with ``schema`` (always quoted)."""
    similar = phrase.op(f"OPERATOR({_quote_ident(schema)}.<%)")(title_company)
    # `quote=False`: the name is already quoted, so SQLAlchemy emits it verbatim.
    similarity = Function(
        quoted_name(f"{_quote_ident(schema)}.word_similarity", False),
        phrase,
        title_company,
        type_=Float,
    )
    return similar, similarity


@dataclass(frozen=True)
class FeedKeyword:
    """The feed's keyword search (spec-fresher-polish): a prefix ``tsquery`` over
    ``search_doc``, or, when every token is an English stop word ("IT", "the", "can"),
    ``words``: tokens that must each match the title or the company as a whole word."""

    tsquery: str | None = None
    words: tuple[str, ...] = ()


async def tsquery_has_lexemes(session: AsyncSession, tsquery: str) -> bool:
    """Whether ``to_tsquery('english', tsquery)`` keeps any term (a query of only stop words
    such as "the" or "to be" is empty and would match nothing by full text)."""
    nodes = (
        await session.execute(text("SELECT numnode(to_tsquery('english', :q))"), {"q": tsquery})
    ).scalar_one()
    return bool(nodes)


async def search_page(
    session: AsyncSession,
    actor_id: uuid.UUID,
    *,
    tsquery: str,
    phrases: list[str],
    threshold: float,
    limit: int,
    offset: int,
    words: str | None = None,
    cities: Sequence[tuple[str, str]] = (),
) -> list[tuple[Listing, str]]:
    """Listings visible to ``actor_id`` and not expired that match, best first.

    ``tsquery`` is a prefix tsquery string built only from sanitised tokens and ``phrases``
    the same tokens joined by spaces (once per city spelling); all reach Postgres as bind
    parameters. A Listing matches by full text when its ``search_doc`` matches ``words``
    (``tsquery`` by default) and, for each of ``cities`` (``(location regex, city tsquery)``,
    spec-feed-quality), its location matches the regex or its ``search_doc`` the city
    tsquery; or by the trigram word similarity of one of ``phrases`` to
    ``lower(title || ' ' || company)`` reaching ``threshold``. Full-text matches rank above
    similarity-only ones, then by ``ts_rank_cd`` of ``tsquery`` plus the best similarity,
    then newest first (so pages are stable)."""
    schema = await _trgm_schema(session)
    # The `<%` operator (which the trigram index serves) reads its threshold from this setting.
    # With Postgres' default `random_page_cost` (4, tuned for spinning disks) the planner prefers
    # a sequential scan that evaluates the trigram test on every row (over 100 ms at 30,000
    # Listings); the pool's database is on SSD, so plan with the realistic cost and let both GIN
    # indexes answer. LOCAL: both end with the transaction.
    await session.execute(
        text(
            "SELECT set_config('pg_trgm.word_similarity_threshold', :t, true), "
            "set_config('random_page_cost', '1.1', true)"
        ),
        {"t": repr(float(threshold))},
    )
    english = literal_column("'english'::regconfig")
    tsq = func.to_tsquery(english, bindparam("tsq", tsquery, type_=Text))
    title_company = literal_column("listings.title_company", type_=Text)
    word_query = tsquery if words is None else words
    conditions: list[Any] = []
    if word_query:
        conditions.append(
            Listing.search_doc.op("@@")(
                func.to_tsquery(english, bindparam("words", word_query, type_=Text))
            )
        )
    for n, (location_regex, city_query) in enumerate(cities):
        conditions.append(
            or_(
                Listing.location.op("~*")(bindparam(f"loc{n}", location_regex, type_=Text)),
                Listing.search_doc.op("@@")(
                    func.to_tsquery(english, bindparam(f"city{n}", city_query, type_=Text))
                ),
            )
        )
    full_text = and_(*conditions) if conditions else false()
    pairs = [
        trigram_expressions(schema, bindparam(f"phrase{n}", p, type_=Text), title_company)
        for n, p in enumerate(phrases)
    ]
    similar = or_(*(s for s, _ in pairs))
    similarity = pairs[0][1] if len(pairs) == 1 else func.greatest(*(w for _, w in pairs))
    # Candidates come from the two GIN indexes separately (full text, trigram), so the large
    # out-of-line ``search_doc`` values are read only for matching rows; one OR over the table
    # makes the planner scan every row and detoast every ``search_doc``.
    matched = union_all(
        select(Listing.id.label("id"), true().label("ft")).where(full_text),
        select(Listing.id.label("id"), false().label("ft")).where(similar),
    ).subquery("matched")
    cand = (
        select(matched.c.id, func.bool_or(matched.c.ft).label("ft"))
        .group_by(matched.c.id)
        .cte("cand")
    )
    rank = case((cand.c.ft, func.ts_rank_cd(Listing.search_doc, tsq)), else_=0.0)
    stmt = (
        select(Listing, Source.label)
        .join(cand, cand.c.id == Listing.id)
        .join(Source, Source.id == Listing.source)
        .where(
            _visible_to(actor_id),
            Listing.expired_at.is_(None),
            # One per duplicate posting; the copy kept must match the query too.
            _not_shadowed(actor_id, lambda other: other.id.in_(select(cand.c.id))),
        )
        .order_by(
            cand.c.ft.desc(),
            (rank + similarity).desc(),
            Listing.first_seen_at.desc(),
            Listing.id.desc(),
        )
        .limit(limit)
        .offset(offset)
        .execution_options(populate_existing=True)
    )
    return [(listing, label) for listing, label in (await session.execute(stmt)).all()]


async def get_visible(
    session: AsyncSession,
    actor_id: uuid.UUID,
    listing_id: uuid.UUID,
    *,
    with_description: bool = False,
) -> tuple[Listing, str] | None:
    """One Listing visible to ``actor_id`` and not expired, with its Source label; with
    ``with_description`` the stored display description is loaded too (spec-feed-ux)."""
    stmt = (
        select(Listing, Source.label)
        .join(Source, Source.id == Listing.source)
        .where(Listing.id == listing_id, _visible_to(actor_id), Listing.expired_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if with_description:
        stmt = stmt.options(undefer(Listing.description), undefer(Listing.description_trimmed))
    row = (await session.execute(stmt)).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def get_visible_many(
    session: AsyncSession, actor_id: uuid.UUID, listing_ids: list[uuid.UUID]
) -> list[tuple[Listing, str]]:
    """The Listings of ``listing_ids`` visible to ``actor_id`` and not expired, each with its
    Source label, in no particular order (one query)."""
    if not listing_ids:
        return []
    stmt = (
        select(Listing, Source.label)
        .join(Source, Source.id == Listing.source)
        .where(Listing.id.in_(listing_ids), _visible_to(actor_id), Listing.expired_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return [(listing, label) for listing, label in (await session.execute(stmt)).all()]


async def visible_deadlines(
    session: AsyncSession, actor_id: uuid.UUID, listing_ids: list[uuid.UUID]
) -> dict[uuid.UUID, date | None]:
    """``{listing_id: deadline}`` of the Listings of ``listing_ids`` visible to ``actor_id``
    and not expired (others are left out), in one query."""
    if not listing_ids:
        return {}
    stmt = select(Listing.id, Listing.deadline).where(
        Listing.id.in_(listing_ids), _visible_to(actor_id), Listing.expired_at.is_(None)
    )
    return {listing_id: deadline for listing_id, deadline in (await session.execute(stmt)).all()}


@dataclass(frozen=True)
class ListingFacts:
    """What the Tracker shows of a Listing visible to its owner: whether it is still
    ``available`` (not expired), its deadline, whether it is the owner's own manual Listing,
    and (when asked for) that Listing's private description."""

    deadline: date | None
    manual: bool
    description: str | None
    available: bool = True


def _manual_for(owner_id: uuid.UUID):  # noqa: ANN202 (SQL expression)
    # NULL-safe: a pool row (visibility_owner_id NULL) is never "manual for this owner".
    return (Listing.source == MANUAL_SOURCE) & func.coalesce(
        Listing.visibility_owner_id == owner_id, false()
    )


async def visible_facts(
    session: AsyncSession,
    actor_id: uuid.UUID,
    listing_ids: list[uuid.UUID],
    *,
    with_description: bool,
) -> dict[uuid.UUID, ListingFacts]:
    """``{listing_id: ListingFacts}`` of the Listings of ``listing_ids`` visible to
    ``actor_id``, in one query: those not expired, plus the actor's own manual Listings even
    when expired (``available`` False), so "Added by you" and the description survive expiry.
    Others are left out. The description is read only with ``with_description`` and only for
    the actor's own manual Listings."""
    if not listing_ids:
        return {}
    manual = _manual_for(actor_id)
    description: Any = (
        case((manual, Listing.private_description), else_=None)
        if with_description
        else literal_column("NULL", type_=Text)
    )
    stmt = select(
        Listing.id,
        Listing.deadline,
        manual.label("manual"),
        description.label("description"),
        Listing.expired_at.is_(None).label("available"),
    ).where(
        Listing.id.in_(listing_ids),
        _visible_to(actor_id),
        or_(Listing.expired_at.is_(None), manual),
    )
    return {
        row[0]: ListingFacts(row[1], bool(row[2]), row[3] if row[2] else None, bool(row[4]))
        for row in (await session.execute(stmt)).all()
    }


async def get_visible_scoring_input(
    session: AsyncSession, actor_id: uuid.UUID, listing_id: uuid.UUID
) -> tuple[Any, ...] | None:
    """``(title, skills, vocab_version, search_doc lexemes, experience_min_years,
    eligible_batches, job_type, company, age_basis)`` of one Listing visible to ``actor_id``
    and not expired; None otherwise."""
    stmt = select(*_scoring_columns()[1:]).where(
        Listing.id == listing_id, _visible_to(actor_id), Listing.expired_at.is_(None)
    )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None
    return _scoring_row((listing_id, *row))[1:]


# ``(id, title, skills, vocab_version, lexemes, experience_min_years, eligible_batches,
# job_type, company, age_basis)``; ``age_basis`` is ``posted_at``, else ``first_seen_at``
# (spec-fresher-polish).
ScoringRow = tuple[
    uuid.UUID, str, list[str], str, list[str], int | None, list[int], str | None, str,
    datetime | None,
]


def _scoring_columns() -> tuple[Any, ...]:
    return (
        Listing.id,
        Listing.title,
        Listing.skills,
        Listing.vocab_version,
        func.tsvector_to_array(Listing.search_doc),
        Listing.experience_min_years,
        Listing.eligible_batches,
        Listing.job_type,
        Listing.company,
        func.coalesce(Listing.posted_at, Listing.first_seen_at).label("age_basis"),
    )


def _scoring_row(row: Any) -> ScoringRow:
    return (
        row[0], row[1] or "", list(row[2] or []), row[3], list(row[4] or []), row[5],
        list(row[6] or []), row[7], row[8] or "", row[9],
    )  # fmt: skip


async def get_visible_scoring_inputs(
    session: AsyncSession, actor_id: uuid.UUID, listing_ids: list[uuid.UUID]
) -> list[ScoringRow]:
    """:data:`ScoringRow` of the Listings of ``listing_ids`` visible to ``actor_id`` and
    not expired, in one query (others are left out)."""
    if not listing_ids:
        return []
    stmt = select(*_scoring_columns()).where(
        Listing.id.in_(listing_ids), _visible_to(actor_id), Listing.expired_at.is_(None)
    )
    return [_scoring_row(row) for row in (await session.execute(stmt)).all()]


async def candidate_scoring_inputs(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    role_tsquery: str | None,
    role_phrases: list[str] | None,
    locations: list[str],
    job_types: list[str],
    threshold: float,
    cap: int,
) -> tuple[list[ScoringRow], bool]:
    """``(rows, over_cap)``: :data:`ScoringRow` of a
    Student's candidate set (Story 3.2), in one query, and whether more than ``cap`` pool
    Listings passed the filters (one extra pool row is read to tell, then dropped). Only
    Listings visible to ``owner_id`` and not expired.

    The ``cap`` newest (``first_seen_at``) Listings that pass every non-empty filter:

    * role: the title matches ``role_tsquery`` (a prefix tsquery restricted to the title's
      weight, built from sanitised tokens only), or ``word_similarity`` of one of
      ``role_phrases`` to the lower-cased title reaches ``threshold``. ``role_phrases`` None:
      no role filter; empty (role titles with no word in them): nothing matches.
    * location: the location contains one of ``locations``, ignoring case, or is unknown
      (empty);
    * job type: ``job_type`` is one of ``job_types`` (``full_time`` also keeps ``contract``),
      or NULL;

    plus every Listing private to the Student (``source='manual'``), never capped."""
    visible = (_visible_to(owner_id), Listing.expired_at.is_(None))
    manual = _manual_for(owner_id)

    filters: list[Any] = [*visible, ~manual]
    if role_phrases is not None and not role_phrases:
        filters.append(false())
    elif role_phrases:
        schema = await _trgm_schema(session)
        title = func.lower(Listing.title)
        role_matches: list[Any] = [
            Function(
                quoted_name(f"{_quote_ident(schema)}.word_similarity", False),
                bindparam(f"role_{i}", phrase, type_=Text),
                title,
                type_=Float,
            )
            >= bindparam("threshold", float(threshold), type_=Float)
            for i, phrase in enumerate(role_phrases)
        ]
        if role_tsquery:
            tsq = func.to_tsquery(
                literal_column("'english'::regconfig"),
                bindparam("role_tsq", role_tsquery, type_=Text),
            )
            role_matches.append(Listing.search_doc.op("@@")(tsq))
        filters.append(or_(*role_matches))
    if locations:
        place = func.lower(func.coalesce(Listing.location, ""))
        # spec-feed-quality: a Preferences location naming an Indian city also matches every
        # spelling of it, as whole words ("Bangalore" finds "Bengaluru").
        aliases = sorted(
            {a for loc in locations for a in places.city_aliases(loc)},
            key=lambda a: (-len(a), a),
        )
        spelled = (
            [Listing.location.op("~*")(bindparam("loc_aliases", places.alias_sql_regex(aliases),
                                                 type_=Text))]
            if aliases
            else []
        )
        filters.append(
            or_(
                place == "",
                *(
                    func.strpos(place, func.lower(bindparam(f"loc_{i}", loc, type_=Text))) > 0
                    for i, loc in enumerate(locations)
                ),
                *spelled,
            )
        )
    if job_types:
        filters.append(
            or_(
                Listing.job_type.is_(None),
                Listing.job_type.in_(jobtype.with_contract(job_types)),
            )
        )

    pool = (
        select(Listing.id.label("id"))
        .where(*filters)
        .order_by(Listing.first_seen_at.desc(), Listing.id.desc())
        .limit(cap + 1)  # one more than the cap: tells whether the cap cut anything
        .subquery("pool")
    )
    own = select(Listing.id.label("id"), false().label("pooled")).where(*visible, manual)
    ids = union_all(select(pool.c.id, true().label("pooled")), own).subquery("cand")
    stmt = (
        select(*_scoring_columns(), ids.c.pooled, Listing.first_seen_at)
        .join(ids, ids.c.id == Listing.id)
        .order_by(Listing.id)
    )
    result = (await session.execute(stmt)).all()
    pooled = [row for row in result if row.pooled]
    over_cap = len(pooled) > cap
    dropped: uuid.UUID | None = None
    if over_cap:
        # The extra row is the oldest pool row (the pool's own order: first seen, then id).
        dropped = min(pooled, key=lambda row: (row.first_seen_at, row.id)).id
    rows = [_scoring_row(row) for row in result if row.id != dropped]
    return rows, over_cap


async def lock_existing(
    session: AsyncSession, listing_ids: list[uuid.UUID], *, for_update: bool
) -> list[uuid.UUID]:
    """Lock the rows of ``listing_ids`` that still exist, in id order, until the transaction
    ends; returns their ids. ``for_update`` takes ``FOR NO KEY UPDATE`` (row writers such as
    relevance), else ``FOR KEY SHARE`` (keeps them from being deleted while rows referencing
    them are written)."""
    if not listing_ids:
        return []
    stmt = select(Listing.id).where(Listing.id.in_(listing_ids)).order_by(Listing.id)
    stmt = stmt.with_for_update(key_share=True) if for_update else stmt.with_for_update(
        read=True, key_share=True
    )
    return list((await session.execute(stmt)).scalars())


async def has_pool_listing(session: AsyncSession, listing_ids: list[uuid.UUID]) -> bool:
    """Whether one of ``listing_ids`` is in the shared pool (not private to a Student)."""
    if not listing_ids:
        return False
    stmt = select(
        select(Listing.id)
        .where(Listing.id.in_(listing_ids), Listing.visibility_owner_id.is_(None))
        .exists()
    )
    return bool((await session.execute(stmt)).scalar())


# --------------------------------------------------------------------------- provider runs


async def lock_run_key(session: AsyncSession, run_key: str) -> None:
    """Serialise every writer of ``run_key`` until the transaction ends."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": run_key}
    )


async def get_run_by_key(session: AsyncSession, run_key: str) -> ProviderRun | None:
    stmt = (
        select(ProviderRun)
        .where(ProviderRun.run_key == run_key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_run(
    session: AsyncSession, run_id: uuid.UUID, *, for_update: bool = False
) -> ProviderRun | None:
    stmt = select(ProviderRun).where(ProviderRun.id == run_id)
    if for_update:
        stmt = stmt.with_for_update()
    stmt = stmt.execution_options(populate_existing=True)
    return (await session.execute(stmt)).scalar_one_or_none()


async def insert_run(session: AsyncSession, **values: Any) -> ProviderRun:
    run = ProviderRun(id=uuid.uuid7(), **values)
    session.add(run)
    await session.flush()
    await session.refresh(run)
    return run


async def update_run(session: AsyncSession, run_id: uuid.UUID, **values: Any) -> None:
    await session.execute(update(ProviderRun).where(ProviderRun.id == run_id).values(**values))


async def stale_runs(
    session: AsyncSession,
    status: str,
    before: datetime,
    limit: int,
    *,
    purpose: str | None = None,
) -> list[tuple[uuid.UUID, uuid.UUID | None, str | None]]:
    """``(id, owner_id, apify_run_id)`` of rows in ``status`` (of one ``purpose``, if given)
    created (``starting``) or started (``running``) before ``before``, oldest first."""
    column = ProviderRun.started_at if status == "running" else ProviderRun.created_at
    stmt = (
        select(ProviderRun.id, ProviderRun.owner_id, ProviderRun.apify_run_id)
        .where(ProviderRun.status == status, column < before)
        .order_by(column)
        .limit(limit)
    )
    if purpose is not None:
        stmt = stmt.where(ProviderRun.purpose == purpose)
    return [(r.id, r.owner_id, r.apify_run_id) for r in (await session.execute(stmt)).all()]


async def ingesting_runs(
    session: AsyncSession, started_before: datetime, limit: int
) -> list[tuple[uuid.UUID, uuid.UUID | None, str | None]]:
    """``(id, owner_id, apify_run_id)`` of ``running`` rows being ingested (a dataset id
    stored) that started before ``started_before``, oldest first."""
    stmt = (
        select(ProviderRun.id, ProviderRun.owner_id, ProviderRun.apify_run_id)
        .where(
            ProviderRun.status == "running",
            ProviderRun.dataset_id.is_not(None),
            ProviderRun.started_at < started_before,
        )
        .order_by(ProviderRun.started_at)
        .limit(limit)
    )
    return [(r.id, r.owner_id, r.apify_run_id) for r in (await session.execute(stmt)).all()]


# spec-refresh-incremental: a source "Refresh now" did not start is stored as a ``refused`` row
# under the click's keys, so the status can show it. It is not a run: it never counts toward a
# cooldown or the spend, and Settings and the usage list leave it out.
_MANUAL_SKIP = (ProviderRun.status == "refused") & ProviderRun.run_key.like("refresh:%")


def _of_purpose(purpose: str | None) -> Any:
    """A WHERE clause for one provider-run purpose (None: every purpose)."""
    return true() if purpose is None else ProviderRun.purpose == purpose


async def key_run_in_flight(
    session: AsyncSession, key_id: uuid.UUID, starting_since: datetime
) -> bool:
    """Whether a run is in flight on the key: ``running``, or ``starting`` and created at or
    after ``starting_since`` (an older ``starting`` row crashed mid-start)."""
    stmt = (
        select(ProviderRun.id)
        .where(
            ProviderRun.key_id == key_id,
            or_(
                ProviderRun.status == "running",
                (ProviderRun.status == "starting") & (ProviderRun.created_at >= starting_since),
            ),
        )
        .limit(1)
    )
    return (await session.execute(stmt)).first() is not None


async def last_succeeded_key(
    session: AsyncSession, owner_id: uuid.UUID, purpose: str, since: datetime | None
) -> tuple[uuid.UUID | None, str | None] | None:
    """``(key_id, account_ref)`` of the owner's newest SUCCEEDED run of ``purpose`` created at
    or after ``since``, or None without one: the key a source goes back to (spec-apify-key-pool)."""
    run = await last_succeeded_run(session, owner_id, purpose, since)
    return None if run is None else (run.key_id, run.account_ref)


async def active_run(
    session: AsyncSession,
    owner_id: uuid.UUID,
    starting_since: datetime,
    purpose: str | None = None,
) -> ProviderRun | None:
    """The owner's newest run in flight: ``running``, or ``starting`` and created at or after
    ``starting_since`` (an older ``starting`` row crashed mid-start); of one ``purpose``
    when given (spec-personal-sources: each Source has its own run in flight)."""
    stmt = (
        select(ProviderRun)
        .where(
            ProviderRun.owner_id == owner_id,
            _of_purpose(purpose),
            or_(
                ProviderRun.status == "running",
                (ProviderRun.status == "starting") & (ProviderRun.created_at >= starting_since),
            ),
        )
        .order_by(ProviderRun.created_at.desc(), ProviderRun.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


# A run that may have reached Apify (so it counts toward the refresh cooldown): in flight,
# succeeded, or failed with an Apify run id (or a start that could not be confirmed).
_MAY_HAVE_RUN = or_(
    ProviderRun.status.in_(("starting", "running", "succeeded")),
    (ProviderRun.status == "failed")
    & (ProviderRun.apify_run_id.is_not(None) | (ProviderRun.error_kind == "start_unknown")),
)


async def last_run_start(
    session: AsyncSession, owner_id: uuid.UUID, since: datetime, purpose: str | None = None
) -> datetime | None:
    """The newest ``created_at`` at or after ``since`` of the owner's runs that may have
    reached Apify (refused rows and failures before any Apify run never count); of one
    ``purpose`` when given."""
    stmt = select(func.max(ProviderRun.created_at)).where(
        ProviderRun.owner_id == owner_id,
        ProviderRun.created_at >= since,
        _MAY_HAVE_RUN,
        _of_purpose(purpose),
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def latest_shown_run(
    session: AsyncSession,
    owner_id: uuid.UUID,
    hidden_refusals: tuple[str, ...],
    purpose: str | None = None,
) -> ProviderRun | None:
    """The owner's newest run (of one ``purpose`` when given), leaving out rows refused for
    one of ``hidden_refusals``."""
    stmt = (
        select(ProviderRun)
        .where(
            ProviderRun.owner_id == owner_id,
            _of_purpose(purpose),
            ~(
                (ProviderRun.status == "refused")
                & func.coalesce(ProviderRun.error_kind, "").in_(hidden_refusals)
            ),
        )
        .order_by(ProviderRun.created_at.desc(), ProviderRun.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def lock_spend(session: AsyncSession, scope: str) -> None:
    """Serialise the cap check and the insert of runs in ``scope`` (``owner:<id>`` or
    ``platform``) until the transaction ends."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"spend:{scope}"}
    )


@dataclass(frozen=True)
class MonthSpend:
    """Month-to-date spend in USD: ``spent`` is the cost recorded so far (finished runs and
    the cost so far of runs in flight); ``committed`` adds what runs in flight may still
    charge (their ``max_charge_usd`` minus their cost so far)."""

    spent: Decimal
    committed: Decimal


_COST = func.coalesce(ProviderRun.cost_usd, 0)
_IN_FLIGHT = ("starting", "running")
# A failed run that reached Apify but never recorded a cost (start_unknown, timeout, reaped)
# may have spent up to its cap: count it at the cap. A start_unknown run may have started with
# its id never known, so it counts at the cap even without one.
_SPENT = case(
    (
        (ProviderRun.status == "failed")
        & ProviderRun.cost_usd.is_(None)
        & (
            ProviderRun.apify_run_id.is_not(None)
            | (ProviderRun.error_kind == "start_unknown")
        ),
        ProviderRun.max_charge_usd,
    ),
    else_=_COST,
)


async def month_spend(
    session: AsyncSession, since: datetime, owner_id: uuid.UUID | None = None
) -> MonthSpend:
    """Spend of runs created since ``since``, plus every run still in flight whenever it was
    created: one owner's, or (``owner_id`` None) every Student's (System seed runs excluded).
    Refused rows never spent anything; a failed run with an Apify run id and no recorded cost
    counts at its ``max_charge_usd``."""
    remaining = case(
        (
            ProviderRun.status.in_(_IN_FLIGHT),
            func.greatest(ProviderRun.max_charge_usd - _COST, 0),
        ),
        else_=0,
    )
    stmt = select(
        func.coalesce(func.sum(_SPENT), 0), func.coalesce(func.sum(remaining), 0)
    ).where(
        or_(
            (ProviderRun.created_at >= since) & (ProviderRun.status != "refused"),
            ProviderRun.status.in_(_IN_FLIGHT),
        )
    )
    if owner_id is None:
        stmt = stmt.where(ProviderRun.owner_id.is_not(None))
    else:
        stmt = stmt.where(ProviderRun.owner_id == owner_id)
    row = (await session.execute(stmt)).one()
    spent, rest = Decimal(str(row[0])), Decimal(str(row[1]))
    return MonthSpend(spent, spent + rest)


async def month_spend_by_key(
    session: AsyncSession, since: datetime, owner_id: uuid.UUID
) -> dict[tuple[uuid.UUID | None, str | None], MonthSpend]:
    """:func:`month_spend` of one owner split by ``(key_id, account_ref)``: the key each run was
    started on and the Apify account that key held then (spec-apify-key-pool). Credit is per
    Apify ACCOUNT, so :func:`app.modules.listings.keypool.load_pool` attributes a run to the key
    whose ``provider_user_id`` is its ``account_ref`` (a removed and re-added key inherits its
    account's spend), or by ``key_id`` when the run has no ``account_ref`` (a scoped token). The
    rest is no key's."""
    remaining = case(
        (
            ProviderRun.status.in_(_IN_FLIGHT),
            func.greatest(ProviderRun.max_charge_usd - _COST, 0),
        ),
        else_=0,
    )
    stmt = (
        select(
            ProviderRun.key_id,
            ProviderRun.account_ref,
            func.coalesce(func.sum(_SPENT), 0),
            func.coalesce(func.sum(remaining), 0),
        )
        .where(
            ProviderRun.owner_id == owner_id,
            or_(
                (ProviderRun.created_at >= since) & (ProviderRun.status != "refused"),
                ProviderRun.status.in_(_IN_FLIGHT),
            ),
        )
        .group_by(ProviderRun.key_id, ProviderRun.account_ref)
    )
    out: dict[tuple[uuid.UUID | None, str | None], MonthSpend] = {}
    for key_id, ref, spent, rest in (await session.execute(stmt)).all():
        spent_d, rest_d = Decimal(str(spent)), Decimal(str(rest))
        out[(key_id, ref)] = MonthSpend(spent_d, spent_d + rest_d)
    return out


async def latest_runs(
    session: AsyncSession, owner_id: uuid.UUID, limit: int
) -> list[ProviderRun]:
    """The owner's newest runs first (a source "Refresh now" skipped is not a run)."""
    stmt = (
        select(ProviderRun)
        .where(ProviderRun.owner_id == owner_id, ~_MANUAL_SKIP)
        .order_by(ProviderRun.created_at.desc(), ProviderRun.id.desc())
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return list((await session.execute(stmt)).scalars().all())


# --------------------------------------------------------------------------- maintenance (2.5)
#
# Each batch statement locks its candidate rows with ``FOR UPDATE SKIP LOCKED`` (a row another
# transaction holds, e.g. a ``pin``, is skipped, never waited for) and the DELETEs re-check
# ``pin_count = 0``. Callers loop until a batch changes nothing.

_EXPIRE_BATCH = text(
    """
    WITH threshold AS (
        -- The Nth most recent succeeded linkedin run: a Listing last seen before it has
        -- missed at least N runs. NULL while fewer than N runs have ever succeeded.
        SELECT (SELECT r.finished_at FROM provider_runs r
                WHERE r.status = 'succeeded' AND r.purpose = 'jobs'
                  AND r.finished_at IS NOT NULL
                ORDER BY r.finished_at DESC OFFSET :runs_before LIMIT 1) AS cutoff
    ), pass_cutoff AS (
        -- Board and aggregator Sources: the start of their Mth most recent SUCCEEDED pass
        -- (a failed pass never counts), with that Source family's unseen window.
        SELECT s.id AS source,
               CASE WHEN s.id = ANY(CAST(:ats_sources AS text[]))
                    THEN :board_days ELSE :days END AS days,
               (SELECT p.started_at FROM source_passes p
                WHERE p.source = s.id AND p.succeeded
                ORDER BY p.started_at DESC
                OFFSET CASE WHEN s.id = ANY(CAST(:ats_sources AS text[]))
                            THEN :board_passes_before ELSE :runs_before END
                LIMIT 1) AS cutoff
        FROM sources s
        WHERE s.id = ANY(CAST(:pass_sources AS text[]))
    ), due AS MATERIALIZED (
        SELECT l.id FROM listings l, threshold
        WHERE l.expired_at IS NULL
          AND l.pin_count = 0
          AND (l.deadline < CAST(:today AS date)
               OR (l.source = 'linkedin'
                   AND l.last_seen_at < now() - make_interval(days => :days)
                   AND threshold.cutoff IS NOT NULL
                   -- The Nth most recent run must itself be recent: after a burst of runs
                   -- and then silence nothing expires (an idle pool never empties itself).
                   AND threshold.cutoff >= now() - make_interval(days => :days)
                   AND l.last_seen_at < threshold.cutoff)
               OR EXISTS (
                   SELECT 1 FROM pass_cutoff c
                   WHERE c.source = l.source
                     AND c.cutoff IS NOT NULL
                     AND c.cutoff >= now() - make_interval(days => c.days)
                     AND l.last_seen_at < c.cutoff
                     AND l.last_seen_at < now() - make_interval(days => c.days)
                     -- A board Listing also needs ITS board read completely after the
                     -- cutoff: a board that keeps failing (or is page-capped) while the rest
                     -- of its Source succeeds never expires its Listings as unseen.
                     AND (NOT (l.source = ANY(CAST(:ats_sources AS text[])))
                          OR EXISTS (
                              SELECT 1 FROM company_boards b
                              WHERE b.ats = l.source
                                AND b.slug = split_part(l.source_job_id, ':', 1)
                                AND b.last_ok_at > c.cutoff)))
               -- spec-personal-sources: a personal Source's Listing whose Student no longer
               -- has that Source on (saved, turned off, then unsaved).
               OR (l.source = ANY(CAST(:personal_sources AS text[]))
                   AND l.visibility_owner_id IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1 FROM personal_sources ps
                       WHERE ps.owner_id = l.visibility_owner_id
                         AND ps.source = l.source AND ps.enabled))
               -- A personal Source read in full each time (Unstop): unseen for a long time.
               OR (l.source = ANY(CAST(:personal_sources AS text[]))
                   AND NOT (l.source = ANY(CAST(:incremental_sources AS text[])))
                   AND l.visibility_owner_id IS NOT NULL
                   AND l.last_seen_at < now() - make_interval(days => :personal_max_days))
               -- spec-refresh-incremental: Naukri / Wellfound runs return only the jobs that
               -- are new since the last run, so a Listing they do not return is not gone.
               -- By age instead: posted long ago, or (no posting date) not seen for a long
               -- time. Never because a run failed to return it.
               OR (l.source = ANY(CAST(:incremental_sources AS text[]))
                   AND l.visibility_owner_id IS NOT NULL
                   AND (l.posted_at < now() - make_interval(days => :incremental_posted_days)
                        OR (l.posted_at IS NULL
                            AND l.last_seen_at
                                < now() - make_interval(days => :personal_max_days)))))
        ORDER BY l.id
        LIMIT :batch
        FOR UPDATE OF l SKIP LOCKED
    )
    UPDATE listings SET expired_at = now()
    FROM due WHERE listings.id = due.id
    RETURNING (listings.deadline < CAST(:today AS date)) AS by_deadline
    """
)

# The candidates are a MATERIALIZED CTE: ``DELETE ... WHERE id IN (SELECT ... LIMIT n FOR
# UPDATE SKIP LOCKED)`` may re-run its subquery per row and delete more than ``n``.
_PURGE_BATCH = text(
    """
    WITH due AS MATERIALIZED (
        SELECT id FROM listings
        WHERE expired_at < now() - make_interval(days => :grace) AND pin_count = 0
        ORDER BY expired_at, id
        LIMIT :batch
        FOR UPDATE SKIP LOCKED
    )
    DELETE FROM listings USING due
    WHERE listings.id = due.id AND listings.pin_count = 0
    RETURNING listings.id
    """
)

# A Student's own Naukri / Wellfound rows are never evicted: those sources' incremental state
# counts the jobs as seen, so an evicted one would never be returned again. Indeed's are kept
# too: its next window starts after the last run, so an evicted job would not come back either.
# Age expiry (45 days) bounds them.
_EVICT_BATCH = text(
    """
    WITH due AS MATERIALIZED (
        SELECT id FROM listings
        WHERE expired_at IS NULL AND pin_count = 0
          AND NOT (visibility_owner_id IS NOT NULL AND source IN ('naukri', 'wellfound', 'indeed'))
        ORDER BY relevance, last_seen_at, id
        LIMIT :batch
        FOR UPDATE SKIP LOCKED
    )
    DELETE FROM listings USING due
    WHERE listings.id = due.id AND listings.pin_count = 0
    RETURNING listings.id
    """
)


async def expire_batch(
    session: AsyncSession,
    *,
    unseen_days: int,
    unseen_runs: int,
    batch: int,
    board_unseen_days: int = 4,
    board_unseen_passes: int = 2,
    ats_sources: Sequence[str] = (),
    pass_sources: Sequence[str] = (),
    incremental_sources: Sequence[str] = (),
    personal_sources: Sequence[str] = (),
    personal_max_days: int = 30,
    incremental_posted_days: int = 45,
) -> tuple[int, int]:
    """Mark up to ``batch`` due Listings expired; returns ``(by_deadline, by_unseen)``.
    ``pass_sources`` are the Sources whose unseen rule counts ``source_passes`` (boards and
    aggregators); ``ats_sources`` among them use the board window and pass count.
    Any ``personal_sources`` Listing (spec-personal-sources) expires when its Student has that
    Source off. Otherwise a personal Source read in full on every run (Unstop) expires after
    ``personal_max_days`` unseen, while the ``incremental_sources`` (Naukri, Wellfound:
    spec-refresh-incremental, whose runs return only new jobs, so "not returned" says nothing)
    expire by age instead: posted more than ``incremental_posted_days`` ago, or with no
    posting date, unseen for ``personal_max_days``."""
    rows = (
        await session.execute(
            _EXPIRE_BATCH,
            {
                "runs_before": unseen_runs - 1,
                "days": unseen_days,
                "batch": batch,
                "board_days": board_unseen_days,
                "board_passes_before": board_unseen_passes - 1,
                "ats_sources": list(ats_sources),
                "pass_sources": list(pass_sources),
                "incremental_sources": list(incremental_sources),
                "personal_sources": list(personal_sources),
                "personal_max_days": personal_max_days,
                "incremental_posted_days": incremental_posted_days,
                # A deadline is a day in India: it passes at IST midnight, not UTC's.
                "today": local_day(None),
            },
        )
    ).all()
    by_deadline = sum(1 for r in rows if r.by_deadline)
    return by_deadline, len(rows) - by_deadline


async def purge_batch(session: AsyncSession, *, grace_days: int, batch: int) -> int:
    """Delete up to ``batch`` unpinned Listings expired longer than ``grace_days`` ago."""
    result = await session.execute(_PURGE_BATCH, {"grace": grace_days, "batch": batch})
    return len(result.all())


async def count_active(session: AsyncSession) -> int:
    """Listings that are not expired."""
    stmt = select(func.count()).select_from(Listing).where(Listing.expired_at.is_(None))
    return int((await session.execute(stmt)).scalar_one())


async def evict_batch(session: AsyncSession, *, batch: int) -> int:
    """Delete up to ``batch`` active, unpinned Listings: lowest relevance, then oldest
    ``last_seen_at``. A Student's own Naukri / Wellfound / Indeed rows are left alone (see
    ``_EVICT_BATCH``)."""
    result = await session.execute(_EVICT_BATCH, {"batch": batch})
    return len(result.all())


async def database_size_bytes(session: AsyncSession) -> int:
    row = await session.execute(text("SELECT pg_database_size(current_database())"))
    return int(row.scalar_one())


async def lock_listing(session: AsyncSession, listing_id: uuid.UUID) -> Listing | None:
    """The Listing, row-locked until the transaction ends (None when it does not exist)."""
    # FOR NO KEY UPDATE: only non-key columns change, so this never waits on (or deadlocks
    # with) a ``FOR KEY SHARE`` held by a score writer (matching.recompute).
    stmt = (
        select(Listing)
        .where(Listing.id == listing_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def set_pin_count(session: AsyncSession, listing_id: uuid.UUID, count: int) -> None:
    """Set ``pin_count``; a pinned Listing is also no longer expired."""
    values: dict[str, Any] = {"pin_count": count}
    if count > 0:
        values["expired_at"] = None
    await session.execute(update(Listing).where(Listing.id == listing_id).values(**values))


async def set_relevance(session: AsyncSession, listing_id: uuid.UUID, relevance: float) -> None:
    await session.execute(
        update(Listing).where(Listing.id == listing_id).values(relevance=relevance)
    )


# --------------------------------------------------------------------------- takedown (2.5)


async def lock_blocks(
    session: AsyncSession, *, exclusive: bool, timeout_ms: int | None = None
) -> None:
    """Order takedowns against ingestion until the transaction ends: ``block``/``unblock``
    take it exclusively, every ingest shares it. An ingest that started before a block
    committed is therefore finished (and its row visible to the block's delete) first, and
    one that starts after sees the block."""
    fn = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    if timeout_ms is None:
        await session.execute(text(f"SELECT {fn}(hashtextextended('listing_blocks', 0))"))
        return
    # Wait at most ``timeout_ms`` (for this transaction), then put the old setting back.
    previous = (await session.execute(text("SELECT current_setting('lock_timeout')"))).scalar_one()
    await session.execute(
        text("SELECT set_config('lock_timeout', :v, true)"), {"v": f"{int(timeout_ms)}ms"}
    )
    await session.execute(text(f"SELECT {fn}(hashtextextended('listing_blocks', 0))"))
    await session.execute(text("SELECT set_config('lock_timeout', :v, true)"), {"v": previous})


async def is_blocked(
    session: AsyncSession, *, source: str, source_job_id: str, url: str | None, company: str
) -> bool:
    """Whether a block matches the draft: by Listing, by canonical URL or by company (all
    already normalised by the caller; ``url`` None, a manual draft without one, matches no
    URL block)."""
    row = await session.execute(
        text(
            """
            SELECT EXISTS (
                SELECT 1 FROM listing_blocks
                WHERE (kind = 'listing' AND source = :source AND value = :job_id)
                   OR (kind = 'url' AND value = :url)
                   OR (kind = 'company' AND value = :company)
            )
            """
        ),
        {"source": source, "job_id": source_job_id, "url": url, "company": company},
    )
    return bool(row.scalar_one())


async def insert_block(session: AsyncSession, kind: str, source: str | None, value: str) -> bool:
    """Record a block; False when the same one already exists."""
    row = await session.execute(
        text(
            """
            INSERT INTO listing_blocks (id, kind, source, value)
            VALUES (:id, :kind, :source, :value)
            ON CONFLICT ON CONSTRAINT listing_blocks_kind_source_value_key DO NOTHING
            RETURNING id
            """
        ),
        {"id": uuid.uuid7(), "kind": kind, "source": source, "value": value},
    )
    return row.first() is not None


async def delete_block(session: AsyncSession, kind: str, source: str | None, value: str) -> bool:
    """Remove a block; False when there was none."""
    row = await session.execute(
        text(
            """
            DELETE FROM listing_blocks
            WHERE kind = :kind AND source IS NOT DISTINCT FROM :source AND value = :value
            RETURNING id
            """
        ),
        {"kind": kind, "source": source, "value": value},
    )
    return row.first() is not None


async def listing_ids_by_source_job(
    session: AsyncSession, source: str, source_job_id: str
) -> list[uuid.UUID]:
    stmt = select(Listing.id).where(
        Listing.source == source, Listing.source_job_id == source_job_id
    )
    return list((await session.execute(stmt)).scalars().all())


async def listing_ids_and_urls(session: AsyncSession) -> list[tuple[uuid.UUID, str]]:
    """``(id, url)`` of every Listing with a URL that a URL takedown may delete: never a
    Student's private manual Listing (Story 4.3)."""
    stmt = select(Listing.id, Listing.url).where(
        Listing.url.is_not(None), Listing.source != MANUAL_SOURCE
    )
    return [(r.id, r.url) for r in (await session.execute(stmt)).all()]


async def listing_ids_and_companies(session: AsyncSession) -> list[tuple[uuid.UUID, str]]:
    # Never a Student's private manual Listing (Story 4.3).
    stmt = select(Listing.id, Listing.company).where(
        Listing.company != "", Listing.source != MANUAL_SOURCE
    )
    return [(r.id, r.company) for r in (await session.execute(stmt)).all()]


async def delete_listings(session: AsyncSession, ids: list[uuid.UUID]) -> int:
    """Delete these Listings (pinned ones too: a takedown wins); returns how many existed."""
    if not ids:
        return 0
    result = await session.execute(
        text("DELETE FROM listings WHERE id = ANY(CAST(:ids AS uuid[])) RETURNING id"),
        {"ids": ids},
    )
    return len(result.all())


# --------------------------------------------------------------------------- manual Listings (4.3)


async def lock_manual_adds(session: AsyncSession, owner_id: uuid.UUID) -> None:
    """Serialise one Student's manual adds until the transaction ends (so two adds of the
    same URL at once cannot both create a Listing)."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"manual_listing:{owner_id}"},
    )


async def count_tracked_manual(session: AsyncSession, owner_id: uuid.UUID) -> int:
    """How many of the owner's manual Listings (expired or not) have an Application. Only
    the owner's own Application can pin a manual Listing (``tracker`` pins on save, unpins on
    delete), so a pinned one is a tracked one; an orphan (``pin_count`` 0) never counts.
    Read through the pin so ``listings`` never reads ``tracker``'s table (AD-2)."""
    stmt = (
        select(func.count())
        .select_from(Listing)
        .where(_manual_for(owner_id), Listing.pin_count > 0)
    )
    return int((await session.execute(stmt)).scalar_one())


async def manual_urls(session: AsyncSession, owner_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
    """``(id, url)`` of the owner's own manual Listings that have a URL: tracked (pinned)
    ones first, then oldest first, so a link already tracked is found before an orphan."""
    stmt = (
        select(Listing.id, Listing.url)
        .where(_manual_for(owner_id), Listing.url.is_not(None))
        .order_by((Listing.pin_count > 0).desc(), Listing.first_seen_at, Listing.id)
    )
    return [(r.id, r.url) for r in (await session.execute(stmt)).all()]


async def set_private_description(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID, description: str | None
) -> None:
    """Store the description of the owner's own manual Listing (a bind parameter only)."""
    await session.execute(
        update(Listing)
        .where(Listing.id == listing_id, _manual_for(owner_id))
        .values(private_description=description)
    )


async def delete_manual(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> bool:
    """Delete the Listing when it is the owner's own manual Listing; False otherwise (a pool
    Listing or another Student's is never deleted here)."""
    result = await session.execute(
        text(
            "DELETE FROM listings WHERE id = :id AND source = :manual "
            "AND visibility_owner_id = :owner RETURNING id"
        ),
        {"id": listing_id, "manual": MANUAL_SOURCE, "owner": owner_id},
    )
    return result.first() is not None


async def is_own_manual(session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID) -> bool:
    """Whether ``listing_id`` is the owner's own manual Listing (expired or not). A plain
    read: it takes no row lock."""
    stmt = select(Listing.id).where(Listing.id == listing_id, _manual_for(owner_id))
    return (await session.execute(stmt)).first() is not None


async def manual_page(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    include_expired: bool,
    limit: int,
    after: tuple[datetime, uuid.UUID] | None,
) -> list[Listing]:
    """The owner's own manual Listings (expired ones too with ``include_expired``), newest
    first by ``(first_seen_at, id)``; ``after`` is the exclusive keyset cursor."""
    stmt = select(Listing).where(_manual_for(owner_id))
    if not include_expired:
        stmt = stmt.where(Listing.expired_at.is_(None))
    if after is not None:
        stmt = stmt.where(tuple_(Listing.first_seen_at, Listing.id) < tuple_(*after))
    stmt = (
        stmt.order_by(Listing.first_seen_at.desc(), Listing.id.desc())
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return list((await session.execute(stmt)).scalars())


async def delete_manual_unpinned(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> bool:
    """Delete the owner's own manual Listing only while nothing pins it (``pin_count`` 0);
    False when it is pinned, gone, or not theirs. One statement: a concurrent save that pins
    it first makes this wait and then re-check ``pin_count`` on the committed row, so a
    Listing an Application holds is never deleted here. Takes no lock when nothing matches."""
    result = await session.execute(
        text(
            "DELETE FROM listings WHERE id = :id AND source = :manual "
            "AND visibility_owner_id = :owner AND pin_count = 0 RETURNING id"
        ),
        {"id": listing_id, "manual": MANUAL_SOURCE, "owner": owner_id},
    )
    return result.first() is not None


async def unpinned_manual_ids(session: AsyncSession, owner_id: uuid.UUID) -> list[uuid.UUID]:
    """The owner's own manual Listings (expired or not) that nothing pins (``pin_count`` 0:
    no Application holds them), locked ``FOR UPDATE`` in id order."""
    stmt = (
        select(Listing.id)
        .where(_manual_for(owner_id), Listing.pin_count == 0)
        .order_by(Listing.id)
        .with_for_update()
    )
    return list((await session.execute(stmt)).scalars())


async def delete_manual_many(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Sequence[uuid.UUID]
) -> int:
    """Delete those of ``listing_ids`` that are the owner's own manual Listings; returns how
    many were deleted (a pool Listing or another Student's is never deleted here)."""
    if not listing_ids:
        return 0
    result = await session.execute(
        delete(Listing)
        .where(Listing.id.in_(list(listing_ids)), _manual_for(owner_id))
        .returning(Listing.id)
    )
    return len(result.all())


# --------------------------------------------------------------------------- multi-source


async def source_labels(session: AsyncSession) -> list[Source]:
    return list((await session.execute(select(Source).order_by(Source.id))).scalars())


_POOL_DUPLICATES = text(
    """
    SELECT id, source, pin_count FROM listings
    WHERE fingerprint = :fingerprint AND source <> :source
      AND expired_at IS NULL AND visibility_owner_id IS NULL
    ORDER BY first_seen_at, id
    LIMIT 20
    """
)


@dataclass(frozen=True)
class PoolCopy:
    listing_id: uuid.UUID
    source: str
    pin_count: int


async def pool_copies(session: AsyncSession, *, fingerprint: str, source: str) -> list[PoolCopy]:
    """Active shared-pool Listings of OTHER Sources with this fingerprint."""
    rows = await session.execute(_POOL_DUPLICATES, {"fingerprint": fingerprint, "source": source})
    return [PoolCopy(r.id, r.source, r.pin_count) for r in rows]


@dataclass(frozen=True)
class OwnRow:
    listing_id: uuid.UUID
    pin_count: int
    visibility_owner_id: uuid.UUID | None


async def own_row(session: AsyncSession, *, source: str, source_job_id: str) -> OwnRow | None:
    """The active Listing a draft would upsert into (its own ``(source, source_job_id)``)."""
    row = (
        await session.execute(
            select(Listing.id, Listing.pin_count, Listing.visibility_owner_id).where(
                Listing.source == source,
                Listing.source_job_id == source_job_id,
                Listing.expired_at.is_(None),
            )
        )
    ).first()
    return OwnRow(row.id, row.pin_count, row.visibility_owner_id) if row else None


async def supersede(session: AsyncSession, listing_ids: list[uuid.UUID]) -> int:
    """Expire these Listings (another Source's copy wins), never a pinned one."""
    if not listing_ids:
        return 0
    result = await session.execute(
        update(Listing)
        .where(
            Listing.id.in_(listing_ids),
            Listing.pin_count == 0,
            Listing.expired_at.is_(None),
        )
        .values(expired_at=func.now())
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def boards_after(
    session: AsyncSession, *, after_id: int, limit: int, ats: Sequence[str]
) -> list[CompanyBoard]:
    """Enabled boards on enabled ATS Sources with ``id > after_id``, in id order."""
    if not ats:
        return []
    stmt = (
        select(CompanyBoard)
        .where(
            CompanyBoard.id > after_id,
            CompanyBoard.enabled.is_(True),
            CompanyBoard.ats.in_(list(ats)),
        )
        .order_by(CompanyBoard.id)
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars())


async def board_ok(session: AsyncSession, board_id: int, *, complete: bool = True) -> None:
    """A board was read. Only a complete read moves ``last_ok_at`` (a page-capped read must
    not let its unseen Listings expire)."""
    values: dict[str, Any] = {"consecutive_failures": 0, "last_error": None}
    if complete:
        values["last_ok_at"] = func.now()
    await session.execute(
        update(CompanyBoard).where(CompanyBoard.id == board_id).values(**values)
    )


async def board_failed(
    session: AsyncSession, board_id: int, *, pass_id: uuid.UUID, error: str, counts: bool
) -> None:
    """Record a failed read. When ``counts`` (not a transient kind), it adds one failure,
    at most once per pass however often the job is repeated. Never disables: that is
    :func:`finish_pass`, once the Source's pass is known to have succeeded."""
    values: dict[str, Any] = {"last_error": error[:200]}
    if counts:
        values["consecutive_failures"] = CompanyBoard.consecutive_failures + case(
            (CompanyBoard.last_failed_pass_id.is_distinct_from(pass_id), 1), else_=0
        )
        values["last_failed_pass_id"] = pass_id
    await session.execute(
        update(CompanyBoard).where(CompanyBoard.id == board_id).values(**values)
    )


# Counts only board ids above the row's ``last_board_id``: a repeated job (at-least-once
# delivery) re-reads boards it already counted and adds nothing.
_PASS_ADD = text(
    """
    INSERT INTO source_passes AS p (id, pass_id, source, ok, failed, last_board_id)
    VALUES (:id, :pass_id, :source,
            cardinality(CAST(:ok_ids AS bigint[])),
            cardinality(CAST(:failed_ids AS bigint[])),
            (SELECT coalesce(max(i), 0)
             FROM unnest(CAST(:ok_ids AS bigint[]) || CAST(:failed_ids AS bigint[])) AS i))
    ON CONFLICT ON CONSTRAINT source_passes_pass_source_key DO UPDATE
    SET ok = p.ok + (SELECT count(*) FROM unnest(CAST(:ok_ids AS bigint[])) AS i
                     WHERE i > p.last_board_id),
        failed = p.failed + (SELECT count(*) FROM unnest(CAST(:failed_ids AS bigint[])) AS i
                             WHERE i > p.last_board_id),
        last_board_id = greatest(p.last_board_id, EXCLUDED.last_board_id)
    WHERE p.finished_at IS NULL
    """
)


async def pass_add(
    session: AsyncSession,
    *,
    pass_id: uuid.UUID,
    source: str,
    ok_ids: Sequence[int] = (),
    failed_ids: Sequence[int] = (),
) -> None:
    """Count boards read ok / failed in the open pass row of ``source`` (created on first
    use). Board ids must rise from call to call (the cursor order); an aggregator, which has
    no board, counts as board 1."""
    await session.execute(
        _PASS_ADD,
        {
            "id": uuid.uuid7(),
            "pass_id": pass_id,
            "source": source,
            "ok_ids": list(ok_ids),
            "failed_ids": list(failed_ids),
        },
    )


async def pass_exists(
    session: AsyncSession, pass_id: uuid.UUID, source: str, *, unfinished: bool = False
) -> bool:
    """Whether ``source`` already has a row in pass ``pass_id`` (a repeated job); with
    ``unfinished``, only a row whose pass has not finished (a retry of a crashed job)."""
    stmt = select(SourcePass.id).where(
        SourcePass.pass_id == pass_id, SourcePass.source == source
    )
    if unfinished:
        stmt = stmt.where(SourcePass.finished_at.is_(None))
    return (await session.execute(stmt.limit(1))).first() is not None


async def last_pass_start(
    session: AsyncSession, source: str, *, succeeded: bool = False
) -> datetime | None:
    """When the most recent pass of ``source`` started (any outcome; with ``succeeded``,
    only a pass that succeeded), or None."""
    stmt = select(func.max(SourcePass.started_at)).where(SourcePass.source == source)
    if succeeded:
        stmt = stmt.where(SourcePass.succeeded.is_(True))
    return (await session.execute(stmt)).scalar()


@dataclass(frozen=True)
class FinishedPass:
    rows: list[SourcePass]
    disabled: int


async def finish_pass(
    session: AsyncSession, pass_id: uuid.UUID, *, disable_after: int | None = None
) -> FinishedPass:
    """Close every open row of the pass: succeeded when at least one board was read and
    failures are not the majority.

    With ``disable_after``, the boards that failed in this pass are then settled: on a
    succeeded Source, a board at ``disable_after`` failures in a row is disabled (``enabled =
    enabled AND ...``, so an admin's disable is never undone); on a failed Source (an outage,
    not the boards), this pass's failure is taken back. Only rows closed by this call are
    settled, so a repeated finish changes nothing."""
    rows = list(
        (
            await session.execute(
                update(SourcePass)
                .where(SourcePass.pass_id == pass_id, SourcePass.finished_at.is_(None))
                .values(
                    finished_at=func.now(),
                    succeeded=and_(SourcePass.ok >= 1, SourcePass.failed <= SourcePass.ok),
                )
                .returning(SourcePass)
            )
        ).scalars()
    )
    disabled = 0
    if disable_after is not None:
        good = [r.source for r in rows if r.succeeded]
        bad = [r.source for r in rows if not r.succeeded]
        if good:
            disabled = len(
                (
                    await session.execute(
                        update(CompanyBoard)
                        .where(
                            CompanyBoard.ats.in_(good),
                            CompanyBoard.last_failed_pass_id == pass_id,
                            CompanyBoard.enabled.is_(True),
                            CompanyBoard.consecutive_failures >= disable_after,
                        )
                        .values(enabled=False)
                        .returning(CompanyBoard.id)
                    )
                ).all()
            )
        if bad:
            await session.execute(
                update(CompanyBoard)
                .where(
                    CompanyBoard.ats.in_(bad),
                    CompanyBoard.last_failed_pass_id == pass_id,
                    CompanyBoard.consecutive_failures > 0,
                )
                .values(consecutive_failures=CompanyBoard.consecutive_failures - 1)
            )
    return FinishedPass(rows, disabled)


async def purge_passes(session: AsyncSession, *, older_than_days: int) -> int:
    result = await session.execute(
        delete(SourcePass).where(
            SourcePass.started_at < func.now() - func.make_interval(0, 0, 0, older_than_days)
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def upsert_board(
    session: AsyncSession, *, ats: str, slug: str, company_name: str, category: str
) -> int:
    """Add a company board, or re-enable one with its failure count reset (the admin
    script). Returns its id."""
    stmt = (
        insert(CompanyBoard)
        .values(ats=ats, slug=slug, company_name=company_name, category=category)
        .on_conflict_do_update(
            constraint="company_boards_ats_slug_key",
            set_={
                "company_name": company_name,
                "category": category,
                "enabled": True,
                "consecutive_failures": 0,
                "last_error": None,
            },
        )
        .returning(CompanyBoard.id)
    )
    return int((await session.execute(stmt)).scalar_one())


# --------------------------------------------------------------------------- levels backfill


@dataclass(frozen=True)
class LevelsRow:
    """One Listing for the experience / batch backfill (spec-experience-and-batch-filter):
    its title, job type, ``last_seen_at`` (an ingest in between wins), current values, the
    owner's own description (manual Listings only) and the ``(position, lexeme)`` pairs of
    its ``search_doc`` description part (weight D)."""

    id: uuid.UUID
    title: str
    job_type: str | None
    last_seen_at: datetime
    visibility_owner_id: uuid.UUID | None
    experience_min_years: int | None
    experience_max_years: int | None
    eligible_batches: tuple[int, ...]
    private_description: str | None
    lexemes: list[tuple[int, str]]


_LEVELS_ROWS = text(
    """
    SELECT l.id, l.title, l.job_type, l.last_seen_at, l.visibility_owner_id,
           l.experience_min_years, l.experience_max_years, l.eligible_batches,
           l.private_description,
           COALESCE((
               SELECT jsonb_agg(jsonb_build_array(p.pos, u.lexeme) ORDER BY p.pos)
               FROM unnest(l.search_doc) AS u(lexeme, positions, weights),
                    unnest(u.positions, u.weights) AS p(pos, w)
               WHERE p.w = 'D'
           ), '[]'::jsonb) AS lexemes
    FROM listings l
    WHERE l.levels_source IS NULL AND l.id > CAST(:after AS uuid)
    ORDER BY l.id
    LIMIT :limit
    """
)


async def levels_rows(
    session: AsyncSession, *, after: uuid.UUID | None, limit: int
) -> list[LevelsRow]:
    """The next ``limit`` never-extracted Listings (``levels_source`` NULL) by id after
    ``after`` (expired ones too: a Listing seen again comes back with its values)."""
    rows = (
        await session.execute(
            _LEVELS_ROWS,
            {"after": after or uuid.UUID(int=0), "limit": limit},
        )
    ).all()
    return [
        LevelsRow(
            id=row.id,
            title=row.title or "",
            job_type=row.job_type,
            last_seen_at=row.last_seen_at,
            visibility_owner_id=row.visibility_owner_id,
            experience_min_years=row.experience_min_years,
            experience_max_years=row.experience_max_years,
            eligible_batches=tuple(row.eligible_batches or ()),
            private_description=row.private_description,
            lexemes=[(int(pos), str(lexeme)) for pos, lexeme in row.lexemes],
        )
        for row in rows
    ]


_SET_LEVELS = text(
    """
    UPDATE listings
    SET experience_min_years = CAST(:experience_min_years AS smallint),
        experience_max_years = CAST(:experience_max_years AS smallint),
        eligible_batches = CAST(:eligible_batches AS smallint[]),
        levels_source = 'lexeme'
    WHERE id = :id AND levels_source IS NULL
    RETURNING id
    """
)


async def set_levels(
    session: AsyncSession, values: Sequence[dict[str, Any]]
) -> set[uuid.UUID]:
    """Write each ``{id, experience_min_years, experience_max_years, eligible_batches}`` and
    mark the row ``lexeme``; a row an ingest has extracted since it was read
    (``levels_source`` set) is left alone. Returns the ids written."""
    written: set[uuid.UUID] = set()
    for value in values:
        row = (await session.execute(_SET_LEVELS, dict(value))).first()
        if row is not None:
            written.add(row.id)
    return written


_PENDING_LEVELS = text("SELECT EXISTS (SELECT 1 FROM listings WHERE levels_source IS NULL)")


async def has_pending_levels(session: AsyncSession) -> bool:
    """Whether any Listing has never been extracted (the sweep's question)."""
    return bool((await session.execute(_PENDING_LEVELS)).scalar_one())


# --------------------------------------------------------------------------- quality backfill


@dataclass(frozen=True)
class QualityRow:
    """One Listing for the quality backfill (spec-feed-quality): what the job type, the
    fingerprint and (spec-fresher-polish) the seniority marker are computed from, and their
    current values."""

    id: uuid.UUID
    source: str
    title: str
    company: str
    location: str
    job_type: str | None
    fingerprint: str | None
    visibility_owner_id: uuid.UUID | None


async def quality_rows(
    session: AsyncSession, *, after: uuid.UUID | None, limit: int
) -> list[QualityRow]:
    """The next ``limit`` Listings not refined by today's rules (``quality_version`` NULL or
    older than :data:`QUALITY_VERSION`) by id after ``after`` (expired ones too: one seen
    again comes back refined)."""
    stmt = (
        select(
            Listing.id, Listing.source, Listing.title, Listing.company, Listing.location,
            Listing.job_type, Listing.fingerprint, Listing.visibility_owner_id,
        )
        .where(_quality_pending(), Listing.id > (after or uuid.UUID(int=0)))
        .order_by(Listing.id)
        .limit(limit)
    )  # fmt: skip
    return [
        QualityRow(
            id=r.id, source=r.source, title=r.title or "", company=r.company or "",
            location=r.location or "", job_type=r.job_type, fingerprint=r.fingerprint,
            visibility_owner_id=r.visibility_owner_id,
        )
        for r in (await session.execute(stmt)).all()
    ]  # fmt: skip


def _quality_pending() -> Any:
    """A row today's refinement rules have not written (the partial index's predicate,
    migration 0026)."""
    return or_(Listing.quality_version.is_(None), Listing.quality_version < QUALITY_VERSION)


# One UPDATE ... FROM per batch: the values arrive as parallel arrays (unnest is the
# bind-parameter form of a VALUES list).
_SET_QUALITY = text(
    f"""
    UPDATE listings AS l
    SET job_type = v.job_type,
        fingerprint = COALESCE(v.fingerprint, l.fingerprint),
        senior_title = v.senior_title,
        quality_version = {QUALITY_VERSION}
    FROM unnest(CAST(:ids AS uuid[]), CAST(:job_types AS text[]),
                CAST(:fingerprints AS text[]), CAST(:senior_titles AS boolean[]))
         AS v(id, job_type, fingerprint, senior_title)
    WHERE l.id = v.id
      AND (l.quality_version IS NULL OR l.quality_version < {QUALITY_VERSION})
    RETURNING l.id
    """
)


async def set_quality(session: AsyncSession, values: Sequence[dict[str, Any]]) -> set[uuid.UUID]:
    """Write each ``{id, job_type, fingerprint, senior_title}`` in one statement (a None
    fingerprint keeps the stored one) and mark the rows refined; a row an ingest has refined
    since it was read is left alone. Returns the ids written."""
    if not values:
        return set()
    rows = await session.execute(
        _SET_QUALITY,
        {
            "ids": [v["id"] for v in values],
            "job_types": [v["job_type"] for v in values],
            "fingerprints": [v["fingerprint"] for v in values],
            "senior_titles": [v.get("senior_title") for v in values],
        },
    )
    return set(rows.scalars())


_PENDING_QUALITY = text(
    "SELECT EXISTS (SELECT 1 FROM listings "
    f"WHERE quality_version IS NULL OR quality_version < {QUALITY_VERSION})"
)


async def has_pending_quality(session: AsyncSession) -> bool:
    """Whether any Listing is not refined by today's rules (the quality sweep's question)."""
    return bool((await session.execute(_PENDING_QUALITY)).scalar_one())


# --------------------------------------------------------------------------- personal sources


async def personal_sources(session: AsyncSession, owner_id: uuid.UUID) -> dict[str, bool]:
    """The owner's toggles (spec-personal-sources): Source id -> enabled (no row = off)."""
    rows = await session.execute(
        select(PersonalSource.source, PersonalSource.enabled).where(
            PersonalSource.owner_id == owner_id
        )
    )
    return {r.source: bool(r.enabled) for r in rows}


async def personal_source_enabled(
    session: AsyncSession, owner_id: uuid.UUID, source: str, *, lock: bool = False
) -> bool:
    """Whether the owner has ``source`` on. ``lock``: hold the toggle row (``FOR SHARE``)
    until the transaction ends, so a toggle-off waits for an ingest that saw it on, and an
    ingest after a committed toggle-off sees it off."""
    stmt = select(PersonalSource.enabled).where(
        PersonalSource.owner_id == owner_id, PersonalSource.source == source
    )
    if lock:
        stmt = stmt.with_for_update(read=True)
    return bool((await session.execute(stmt)).scalar_one_or_none())


async def set_personal_source(
    session: AsyncSession, owner_id: uuid.UUID, source: str, enabled: bool
) -> None:
    """Turn ``source`` on or off. Turning it on (from off) clears ``last_served_at``, so
    Unstop serves the Student at its next extra read, and sets ``enabled_since`` (a new run
    reads the whole window again: the Listings were expired while it was off). Turning it on
    when it is on already changes neither."""
    stmt = insert(PersonalSource).values(
        owner_id=owner_id,
        source=source,
        enabled=enabled,
        enabled_since=func.now() if enabled else None,
    )
    turned_on = and_(stmt.excluded.enabled, PersonalSource.enabled.is_(False))
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[PersonalSource.owner_id, PersonalSource.source],
            set_={
                "enabled": stmt.excluded.enabled,
                "updated_at": func.now(),
                "last_served_at": case((turned_on, None), else_=PersonalSource.last_served_at),
                "enabled_since": case(
                    (turned_on, func.now()),
                    (
                        and_(stmt.excluded.enabled, PersonalSource.enabled_since.is_(None)),
                        func.now(),
                    ),
                    else_=PersonalSource.enabled_since,
                ),
            },
        )
    )


async def personal_enabled_since(
    session: AsyncSession, owner_id: uuid.UUID, source: str
) -> datetime | None:
    """When the owner last turned ``source`` on (None: never, or no row)."""
    return (
        await session.execute(
            select(PersonalSource.enabled_since).where(
                PersonalSource.owner_id == owner_id, PersonalSource.source == source
            )
        )
    ).scalar_one_or_none()


async def any_personal_source_owner(session: AsyncSession, source: str) -> bool:
    stmt = select(PersonalSource.owner_id).where(
        PersonalSource.source == source, PersonalSource.enabled.is_(True)
    )
    return (await session.execute(stmt.limit(1))).first() is not None


_DUE_OWNERS = text(
    """
    SELECT ps.owner_id FROM personal_sources ps
    WHERE ps.source = :source AND ps.enabled
      -- Done in this slot: any run under the slot's key, except a gate refusal (another
      -- run in flight, the cooldown), which the next sweep of the slot tries again.
      AND NOT EXISTS (
          SELECT 1 FROM provider_runs r
          WHERE r.run_key = :source || ':' || ps.owner_id::text || ':' || :slot
            AND NOT (r.status = 'refused'
                     AND r.error_kind = ANY(CAST(:retry_kinds AS text[]))))
      -- Resting: the actor refused this Student's cost cap as below its minimum.
      AND NOT EXISTS (
          SELECT 1 FROM provider_runs r
          WHERE r.owner_id = ps.owner_id AND r.purpose = :source
            AND r.status = 'failed' AND r.error_kind = :rest_kind
            AND r.created_at >= :rest_since)
    ORDER BY ps.updated_at, ps.owner_id
    LIMIT :limit
    """
)


async def due_personal_owners(
    session: AsyncSession,
    source: str,
    *,
    slot: str,
    retry_kinds: Sequence[str],
    rest_kind: str,
    rest_since: datetime,
    limit: int,
) -> list[uuid.UUID]:
    """Students with ``source`` on and no run yet in ``slot`` (the sweep): owners already
    done never take a place in the page, so every Student is reached."""
    rows = await session.execute(
        _DUE_OWNERS,
        {
            "source": source,
            "slot": slot,
            "retry_kinds": list(retry_kinds),
            "rest_kind": rest_kind,
            "rest_since": rest_since,
            "limit": limit,
        },
    )
    return [r.owner_id for r in rows]


async def unstop_owners(
    session: AsyncSession, *, unserved_only: bool, limit: int
) -> list[uuid.UUID]:
    """Students with Unstop on, least recently served first (never served first)."""
    stmt = select(PersonalSource.owner_id).where(
        PersonalSource.source == "unstop", PersonalSource.enabled.is_(True)
    )
    if unserved_only:
        stmt = stmt.where(PersonalSource.last_served_at.is_(None))
    stmt = stmt.order_by(
        PersonalSource.last_served_at.asc().nulls_first(),
        PersonalSource.updated_at,
        PersonalSource.owner_id,
    ).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def mark_served(session: AsyncSession, owner_id: uuid.UUID, source: str) -> None:
    await session.execute(
        update(PersonalSource)
        .where(PersonalSource.owner_id == owner_id, PersonalSource.source == source)
        .values(last_served_at=func.now())
    )


async def last_served(session: AsyncSession, source: str) -> datetime | None:
    """When any Student was last served by ``source`` (Unstop's extra reads)."""
    return (
        await session.execute(
            select(func.max(PersonalSource.last_served_at)).where(
                PersonalSource.source == source
            )
        )
    ).scalar()


async def served_at(session: AsyncSession, owner_id: uuid.UUID, source: str) -> datetime | None:
    return (
        await session.execute(
            select(PersonalSource.last_served_at).where(
                PersonalSource.owner_id == owner_id,
                PersonalSource.source == source,
                PersonalSource.enabled.is_(True),
            )
        )
    ).scalar_one_or_none()


async def latest_purpose_run(
    session: AsyncSession, owner_id: uuid.UUID, purpose: str
) -> ProviderRun | None:
    stmt = (
        select(ProviderRun)
        .where(
            ProviderRun.owner_id == owner_id, ProviderRun.purpose == purpose, ~_MANUAL_SKIP
        )
        .order_by(ProviderRun.created_at.desc(), ProviderRun.id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def last_succeeded_run(
    session: AsyncSession,
    owner_id: uuid.UUID,
    purpose: str,
    since: datetime | None,
    *,
    complete_only: bool = False,
) -> ProviderRun | None:
    """The owner's newest SUCCEEDED run of ``purpose`` created at or after ``since`` (any
    time when None): where the next incremental window starts. ``complete_only`` skips runs that
    hit their limit (they may have left jobs behind)."""
    stmt = (
        select(ProviderRun)
        .where(
            ProviderRun.owner_id == owner_id,
            ProviderRun.purpose == purpose,
            ProviderRun.status == "succeeded",
        )
        .order_by(ProviderRun.created_at.desc(), ProviderRun.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    if since is not None:
        stmt = stmt.where(ProviderRun.created_at >= since)
    if complete_only:
        stmt = stmt.where(ProviderRun.hit_limit.is_(False))
    return (await session.execute(stmt)).scalar_one_or_none()


async def last_lost_run_id(
    session: AsyncSession, owner_id: uuid.UUID, purpose: str
) -> uuid.UUID | None:
    """The newest run of ``purpose`` that may have reached Apify, and so may have marked jobs
    as seen in an incremental state, yet did not succeed (failed with an Apify run id, or a
    start that could not be confirmed): its jobs may never have been ingested."""
    stmt = (
        select(ProviderRun.id)
        .where(
            ProviderRun.owner_id == owner_id,
            ProviderRun.purpose == purpose,
            ProviderRun.status == "failed",
            ProviderRun.apify_run_id.is_not(None) | (ProviderRun.error_kind == "start_unknown"),
        )
        .order_by(ProviderRun.created_at.desc(), ProviderRun.id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def latest_manual_run(session: AsyncSession, owner_id: uuid.UUID) -> ProviderRun | None:
    """The owner's newest "Refresh now" run row of any source (skipped ones included)."""
    stmt = (
        select(ProviderRun)
        .where(ProviderRun.owner_id == owner_id, ProviderRun.run_key.like("refresh:%"))
        .order_by(ProviderRun.created_at.desc(), ProviderRun.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def batch_runs(
    session: AsyncSession, owner_id: uuid.UUID, batch_key: str
) -> list[ProviderRun]:
    """The run rows of one "Refresh now" click: ``batch_key`` (``refresh:<owner>:<id>``) and
    ``batch_key:<source>``, oldest first."""
    escaped = batch_key.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    stmt = (
        select(ProviderRun)
        .where(
            ProviderRun.owner_id == owner_id,
            or_(
                ProviderRun.run_key == batch_key,
                ProviderRun.run_key.like(f"{escaped}:%", escape="!"),
            ),
        )
        .order_by(ProviderRun.created_at, ProviderRun.id)
        .execution_options(populate_existing=True)
    )
    return list((await session.execute(stmt)).scalars().all())


async def expire_private_of_source(
    session: AsyncSession, owner_id: uuid.UUID, source: str
) -> int:
    """Expire the owner's private, unpinned, active Listings of ``source`` (a personal Source
    turned off). Returns how many."""
    result = await session.execute(
        update(Listing)
        .where(
            Listing.source == source,
            Listing.visibility_owner_id == owner_id,
            Listing.pin_count == 0,
            Listing.expired_at.is_(None),
        )
        .values(expired_at=func.now())
        .returning(Listing.id)
    )
    return len(result.all())
