"""listings.service: the single ingest pipeline (AD-3, AD-7) and browsing (FR-6, FR-7).

Takes the session; never commits (routers and tasks commit).

* :func:`ingest_draft` is the ONE way a Listing is written: upsert on
  ``(source, source_job_id)``, skills via ``core.skills``, ``search_doc`` built in SQL from
  bind parameters, the description discarded, visibility from ``pool_contribution`` consent.
* :func:`ingest_drafts` stores a batch through it (one savepoint per draft) and publishes one
  ``ListingsIngested`` per call; :func:`collect_and_ingest` runs one adapter through it.
* :func:`start_provider_run` is the ONLY caller of ``ProviderRunner.start_run`` (AD-12) and
  checks the spend caps before any spend; :func:`poll_provider_run` collects the run's
  results through :func:`ingest_drafts`. Apify refusing a Student run pauses the Student
  (``accounts.service.pause_provider``). :func:`provider_usage` is the Student's usage view.
* Browsing returns only Listings visible to the actor (pool, or private to them) that are
  not expired.
* Story 2.6: :func:`search` is keyword search over the same visible, non-expired pool
  (full-text plus trigram similarity); the query is reduced to plain word tokens first.
* Story 2.5: the daily jobs (:func:`expire_listings`, :func:`purge_listings`,
  :func:`evict_listings`, :func:`check_quota`), the hooks later epics use (:func:`pin`,
  :func:`unpin`, :func:`set_relevance`) and the owner's takedown (:func:`block`,
  :func:`unblock`; a blocked draft is never ingested).
"""

import base64
import binascii
import logging
import math
import re
import time
import unicodedata
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from pydantic import SecretStr, ValidationError
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import events as core_events
from app.core import skills as core_skills
from app.core.clock import local_day, next_local_time, utcnow
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import (
    ConflictError,
    CredentialsUnavailableError,
    InvalidInputError,
    NotFoundError,
    ProviderKeyUnreadableError,
    RefreshCooldownError,
    RefreshRefusedError,
)
from app.core.events import ListingsIngested, ProviderKeyChanged, ProviderKeyRemoving
from app.core.jobs import drain_time_left, enqueue, job_active, upsert_owner_schedule
from app.core.ops import record_audit, record_event
from app.modules.accounts import service as accounts_service
from app.modules.accounts.consent_text import ConsentPurpose
from app.modules.listings import description as descriptions
from app.modules.listings import fingerprint as fingerprints
from app.modules.listings import jobtype, keypool, levels, personal, places, repo
from app.modules.listings import relevance as relevance_rules
from app.modules.listings.models import Listing, ProviderRun
from app.modules.listings.tasks import (
    BACKFILL_LEVELS,
    BACKFILL_QUALITY,
    COLLECT,
    POLL_PROVIDER_RUN,
    REFRESH_UNSTOP,
)
from app.modules.profile import service as profile_service
from app.ports.job_board import AGGREGATOR_SOURCES, ATS_SOURCES
from app.ports.provider_runner import (
    TERMINAL_FAILURES,
    ProviderChargeBelowMinimum,
    ProviderKeyInvalid,
    ProviderRejected,
    ProviderResponseTooLarge,
    ProviderRunner,
    ProviderStartUnknown,
    ProviderUnavailable,
    get_provider_runner,
)
from app.ports.source_adapter import (
    APIFY_PERSONAL_SOURCES,
    FLAG_SOURCES,
    MANUAL_SOURCE,
    MAX_COMPANY_CHARS,
    MAX_LOCATION_CHARS,
    MAX_TITLE_CHARS,
    MAX_URL_CHARS,
    INDEED_SOURCE,
    NAUKRI_SOURCE,
    PERSONAL_SOURCES,
    SOURCE_ID_PATTERN,
    UNSTOP_SOURCE,
    WELLFOUND_SOURCE,
    JobType,
    ListingDraft,
    ProviderSource,
    SourceAdapter,
    SourceQuery,
    get_personal_source,
    get_provider_source,
)

logger = logging.getLogger("app.listings")

NOT_FOUND_DETAIL = "No such Listing."
INVALID_CURSOR = "The cursor is not valid. Start again without a cursor."
INGESTED_EVENT = "listings.ingested"
SKIPPED_EVENT = "listings.collect_skipped"


class ListingIngestError(Exception):
    """Storing a draft failed in the database. The message names only the driver error
    class: the original error (which can carry the bind parameters, description included)
    is dropped so it can never reach a log."""


class ListingBlockedError(Exception):
    """The draft matches a takedown (``listing_blocks``): it is never stored. Internal to the
    ingest functions, which turn it into a skipped (rejected) draft."""


DEFAULT_PORTS = {"http": 80, "https": 443}


def canonical_url(url: str, *, keep_query: bool = False) -> str:
    """The form a URL takedown matches on: lower-cased scheme and host, the port unless it is
    the scheme's default, no userinfo, query or fragment, and no trailing slash on the path.
    With ``keep_query`` (manual de-duplication, Story 4.3) the query string is kept as written.
    ``ValueError`` when the URL cannot be parsed."""
    parts = urlsplit(url.strip())
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    scheme = parts.scheme.lower()
    try:
        number = parts.port
    except ValueError:  # an out-of-range port: keep what was written
        number = None
    # The scheme's default port is the same URL without it.
    port = f":{number}" if number and number != DEFAULT_PORTS.get(scheme) else ""
    query = f"?{parts.query}" if keep_query and parts.query else ""
    return f"{scheme}://{host}{port}{parts.path.rstrip('/')}{query}"


def normalize_company(company: str) -> str:
    """The form a company takedown matches on: trimmed and case-folded."""
    return company.strip().casefold()


def _visible_to_collector(result: repo.UpsertResult, collected_by: uuid.UUID | None) -> bool:
    return result.visibility_owner_id is None or result.visibility_owner_id == collected_by


async def _draft_blocked(session: AsyncSession, draft: ListingDraft) -> bool:
    """Whether a takedown matches ``draft`` (by Listing, canonical URL or company)."""
    # Shared with every ingest, exclusive for block/unblock: a takedown committed before this
    # point is seen by the check, one still running finishes after the caller's write.
    await repo.lock_blocks(session, exclusive=False)
    return await repo.is_blocked(
        session,
        source=draft.source,
        source_job_id=draft.source_job_id,
        url=canonical_url(draft.url) if draft.url is not None else None,
        company=normalize_company(draft.company_raw),
    )


async def _pool_copies(
    session: AsyncSession, draft: ListingDraft
) -> tuple[str | None, list[repo.PoolCopy]]:
    """The draft's cross-source fingerprint and the active pool Listings of other Sources
    that share it. A Source without a precedence (``manual``) never dedupes."""
    if fingerprints.precedence(draft.source) is None:
        return None, []
    key = fingerprints.fingerprint(draft.company_raw, draft.title, draft.location_raw)
    if key is None:
        return None, []
    return key, await repo.pool_copies(session, fingerprint=key, source=draft.source)


async def _upsert(
    session: AsyncSession,
    draft: ListingDraft,
    *,
    collected_by: uuid.UUID | None,
    contributes_to_pool: bool,
) -> repo.UpsertResult:
    if collected_by is None and not contributes_to_pool:
        raise ValueError("a System collection (collected_by None) always contributes to the pool")
    skill_ids = core_skills.sorted_ids(
        core_skills.normalize(f"{draft.title}\n{draft.description}")
    )
    # spec-feed-quality: an intern title is an internship when the source said none or
    # full-time (never for a Student's own manual Listing).
    job_type = jobtype.infer_for_source(draft.source, draft.title, draft.job_type)
    found = levels.extract(
        draft.title, draft.description, seniority=draft.seniority, job_type=job_type
    )
    if draft.experience_min_years is not None:
        # spec-personal-sources: the range the source states wins over the text's reading.
        found = levels.Levels(
            draft.experience_min_years, draft.experience_max_years, found.eligible_batches
        )
    # spec-feed-ux: the bounded display text (a LinkedIn excerpt; none for manual Listings).
    kept = descriptions.bound_description(draft.source, draft.description)
    try:
        if await _draft_blocked(session, draft):
            raise ListingBlockedError
        key, copies = await _pool_copies(session, draft)
        rank = fingerprints.precedence(draft.source) or 0
        winner = next(
            (c for c in copies if (fingerprints.precedence(c.source) or 0) >= rank), None
        )
        if winner is not None:
            # Another Source's copy wins (ATS > aggregator > LinkedIn). The winner is never
            # touched (only its own Source keeps it alive). This draft's own row, e.g. a
            # LinkedIn row stored before fingerprints existed, leaves the pool, unless it is
            # pinned: then it is upserted as usual so its ``last_seen_at`` keeps moving.
            own = await repo.own_row(
                session, source=draft.source, source_job_id=draft.source_job_id
            )
            if own is None or own.pin_count == 0:
                if own is not None and own.visibility_owner_id is None:
                    await repo.supersede(session, [own.listing_id])
                return repo.UpsertResult(winner.listing_id, False, None, duplicate=True)
        result = await repo.upsert_listing(
            session,
            source=draft.source,
            source_job_id=draft.source_job_id,
            url=draft.url,
            title=draft.title,
            company=draft.company_raw,
            location=draft.location_raw,
            job_type=job_type,
            posted_at=draft.posted_at,
            deadline=draft.deadline,
            skills=skill_ids,
            skill_labels=" ".join(core_skills.label(s) for s in skill_ids),
            vocab_version=core_skills.VOCAB_VERSION,
            description=draft.description,
            collected_by=collected_by,
            contributes_to_pool=contributes_to_pool,
            fingerprint=key,
            experience_min_years=found.experience_min_years,
            experience_max_years=found.experience_max_years,
            eligible_batches=found.eligible_batches,
            kept_description=kept.text if kept is not None else None,
            description_trimmed=kept.trimmed if kept is not None else None,
            senior_title=(
                relevance_rules.senior_marker(draft.title, draft.company_raw) is not None
            ),
            salary=draft.salary,
            # A full scrape of a flag source writes its notes (an empty tuple clears them); a
            # thin one keeps the stored notes, as it keeps the stored pay text.
            flags=(
                draft.flags
                if draft.source in FLAG_SOURCES and draft.description
                else (draft.flags or None)
            ),
        )
        lower = [
            c.listing_id for c in copies if (fingerprints.precedence(c.source) or 0) < rank
        ]
        if lower and result.visibility_owner_id is None:
            # This copy outranks the others: they leave the feed (a pinned one stays).
            await repo.supersede(session, lower)
        return result
    except DBAPIError as exc:
        # ``from None``: the DBAPIError's text includes the bind parameters.
        raise ListingIngestError(
            f"storing a Listing draft failed ({type(exc.orig).__name__})"
        ) from None


async def ingest_draft(
    session: AsyncSession,
    draft: ListingDraft,
    *,
    collected_by: uuid.UUID | None,
    contributes_to_pool: bool,
    publish: bool = True,
) -> tuple[uuid.UUID, bool] | None:
    """Store ``draft`` as a Listing in one upsert; returns ``(listing_id, created)``, or None
    when the draft matches a takedown (``block``): it is not stored and that is not an error.

    ``collected_by`` is the collecting Student (None = System, e.g. the seed).
    ``contributes_to_pool`` is the caller's ``pool_contribution`` consent result: True puts a
    new row in the shared pool, False keeps it private to ``collected_by``. On conflict only
    an authorised writer (contributing, or the collector the row is private to) refreshes the
    content; anyone else only advances ``last_seen_at``. Visibility only widens.

    With ``publish`` (the default) publishes ``ListingsIngested((id,), collected_by)``
    when the row is visible to the collector. ``collect_and_ingest`` stores its drafts
    without per-draft events and publishes one batched event instead.

    The full description is passed to Postgres only as a bind parameter and is never stored
    or logged; only its bounded display text is stored (spec-feed-ux,
    :mod:`app.modules.listings.description`).
    """
    try:
        result = await _upsert(
            session, draft, collected_by=collected_by, contributes_to_pool=contributes_to_pool
        )
    except ListingBlockedError:
        return None
    if publish and _visible_to_collector(result, collected_by):
        await core_events.publish(
            session,
            ListingsIngested(listing_ids=(result.listing_id,), collected_by=collected_by),
        )
    return result.listing_id, result.created


@dataclass(frozen=True)
class IngestCounts:
    """What one ingest call stored: ``listings`` visible to the collector (inserted or
    refreshed), how many of them were ``created``, drafts the database ``rejected``, and
    drafts stored but ``not_visible`` to the collector (another Student's private row)."""

    listings: int
    created: int
    rejected: int
    not_visible: int = 0
    # Drafts that were another Source's copy of a pool Listing (cross-source dedupe).
    duplicates: int = 0


async def ingest_drafts(
    session: AsyncSession,
    drafts: Iterable[ListingDraft],
    *,
    collected_by: uuid.UUID | None,
    private: bool = False,
) -> IngestCounts:
    """Ingest a batch of drafts in the caller's transaction (used by ``collect_and_ingest``
    and by the provider-run poll).

    The collector's ``pool_contribution`` consent is read once (the System always
    contributes). Each draft is stored in its own savepoint: a draft the database refuses is
    skipped and counted as ``rejected``, and so is a draft that matches a takedown (``block``;
    it is not an error and is not logged as one). Rows not visible to the collector (another
    Student's private Listing) are left out of the count and the event. When there was at
    least one draft, one ``listings.ingested`` ops event (counts only) is written and, when anything
    visible was ingested, one ``ListingsIngested``.

    ``private`` (spec-personal-sources) stores every draft private to ``collected_by``
    whatever their ``pool_contribution`` consent: a personal Source never feeds the pool.
    """
    if private and collected_by is None:
        raise ValueError("a private ingest needs the Student it is private to")
    contributes = (
        False
        if private
        else True
        if collected_by is None
        else await accounts_service.has_consent(
            session, collected_by, ConsentPurpose.POOL_CONTRIBUTION
        )
    )
    ids: dict[uuid.UUID, None] = {}
    created = rejected = seen = not_visible = duplicates = 0
    for draft in drafts:
        seen += 1
        try:
            async with session.begin_nested():
                result = await _upsert(
                    session, draft, collected_by=collected_by, contributes_to_pool=contributes
                )
        except ListingBlockedError:
            rejected += 1
        except ListingIngestError as exc:
            rejected += 1
            # Ids and the driver error class only; never draft text.
            logger.warning(
                "listing_draft_rejected",
                extra={
                    "source": draft.source,
                    "source_job_id": draft.source_job_id,
                    "error": str(exc),
                },
            )
        else:
            duplicates += result.duplicate
            if _visible_to_collector(result, collected_by):
                ids[result.listing_id] = None
                created += result.created
            else:
                not_visible += 1
    if seen:
        await record_event(
            session,
            INGESTED_EVENT,
            owner_id=collected_by,
            counts={
                "listings": len(ids),
                "created": created,
                "rejected": rejected,
                **({"duplicates": duplicates} if duplicates else {}),
            },
        )
    if ids:
        await core_events.publish(
            session, ListingsIngested(listing_ids=tuple(ids), collected_by=collected_by)
        )
    return IngestCounts(
        listings=len(ids),
        created=created,
        rejected=rejected,
        not_visible=not_visible,
        duplicates=duplicates,
    )


async def collect_and_ingest(
    session: AsyncSession,
    adapter: SourceAdapter,
    query: SourceQuery,
    *,
    collected_by: uuid.UUID | None,
) -> int:
    """Collect at most ``query.limit`` drafts from ``adapter`` and ingest them with
    :func:`ingest_drafts`; returns the number of Listings ingested that are visible to the
    collector.

    A disabled or unknown Source records ``listings.collect_skipped`` and returns 0 without
    calling the adapter. A draft for another Source is a ``ValueError`` (nothing is stored).
    """
    source = await repo.get_source(session, adapter.source)
    if source is None or not source.enabled:
        await record_event(
            session,
            SKIPPED_EVENT,
            owner_id=collected_by,
            counts={"unknown_source" if source is None else "disabled": 1},
        )
        return 0
    drafts: list[ListingDraft] = []
    async for draft in adapter.collect(query):
        if draft.source != adapter.source:
            raise ValueError("an adapter yielded a draft for another source")
        drafts.append(draft)
        if len(drafts) >= query.limit:
            break  # never pull more than the limit from the Source
    counts = await ingest_drafts(session, drafts, collected_by=collected_by)
    return counts.listings


# --------------------------------------------------------------------------- browsing


def encode_cursor(listing: Listing) -> str:
    raw = f"{listing.first_seen_at.isoformat()}|{listing.id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """The ``(first_seen_at, id)`` keyset of an opaque cursor; 422 when it is not one."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        stamp, listing_id = raw.split("|")
        at = datetime.fromisoformat(stamp)
        if at.tzinfo is None:
            raise ValueError("naive timestamp")
        return at, uuid.UUID(listing_id)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise InvalidInputError(["query", "cursor"], INVALID_CURSOR) from exc


@dataclass(frozen=True)
class BrowseItem:
    listing: Listing
    source_label: str


@dataclass(frozen=True)
class BrowsePage:
    items: list[BrowseItem]
    next_cursor: str | None


async def browse(
    session: AsyncSession, actor_id: uuid.UUID, *, limit: int, cursor: str | None
) -> BrowsePage:
    """Listings visible to ``actor_id`` (pool or private to them), not expired, newest first.
    ``next_cursor`` is set when more may follow."""
    after = decode_cursor(cursor) if cursor else None
    rows = await repo.browse_page(session, actor_id, limit=limit + 1, after=after)
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1][0]) if len(rows) > limit else None
    return BrowsePage([BrowseItem(listing, label) for listing, label in page], next_cursor)


# --------------------------------------------------------------------------- search (Story 2.6)

SEARCH_MAX_QUERY_CHARS = 100
SEARCH_MIN_QUERY_CHARS = 2
SEARCH_MAX_TOKENS = 8
SEARCH_MAX_TOKEN_CHARS = 40
SEARCH_MAX_OFFSET = 200
SEARCH_MAX_LIMIT = 50
INVALID_QUERY = (
    f"Enter at least {SEARCH_MIN_QUERY_CHARS} letters or digits to search for "
    f"(at most {SEARCH_MAX_QUERY_CHARS} characters)."
)


def search_tokens(query: str) -> list[str]:
    """The word tokens of a search query: Unicode-normalised (NFKC), lower-cased, split on
    anything that is not a letter or a digit; at most 8 tokens of at most 40 characters.
    ``web/src/lib/listings.ts`` mirrors this."""
    text = unicodedata.normalize("NFKC", query).lower()
    words = "".join(c if c.isalnum() else " " for c in text).split()
    return [w[:SEARCH_MAX_TOKEN_CHARS] for w in words[:SEARCH_MAX_TOKENS]]


# At most this many spelling variants of the phrase go to the trigram leg.
SEARCH_MAX_PHRASES = 8


@dataclass(frozen=True)
class SearchPlan:
    """What a query searches for (spec-feed-quality).

    * ``words``: the prefix tsquery of the tokens that are not a city (``a:* & b:*``; ""
      when every token is a city);
    * ``cities``: per city the query names, its spellings (``places.city_aliases``) and
      their tsquery restricted to the title and company (weights A and B, never the
      description): a city matches when one spelling is in the title or company, or in the
      location (which ``search_doc`` does not hold);
    * ``tsquery``: everything ANDed, for ranking and the stop-word check;
    * ``phrases``: the phrase once per spelling combination (at most
      :data:`SEARCH_MAX_PHRASES`), so the trigram leg treats every spelling alike.

    Only alphanumeric tokens and place names reach the strings: no tsquery syntax of the
    user's."""

    words: str
    cities: tuple[tuple[tuple[str, ...], str], ...]
    tsquery: str
    phrases: tuple[str, ...]


def _spelled(alias: str, weights: str = "") -> str:
    if " " in alias:
        return "(" + " <-> ".join(f"{w}:*{weights}" for w in alias.split()) + ")"
    return f"{alias}:*{weights}"


def search_plan(tokens: list[str]) -> SearchPlan:
    """The :class:`SearchPlan` of :func:`search_tokens`. A token (or two adjacent tokens,
    "new delhi") naming an Indian city is a city; every other token a word."""
    words: list[str] = []
    cities: list[tuple[tuple[str, ...], str]] = []
    # The phrase as segments: a word, or a city's spellings.
    segments: list[tuple[str, ...]] = []
    i = 0
    while i < len(tokens):
        pair = " ".join(tokens[i : i + 2]) if i + 1 < len(tokens) else None
        name, step = (pair, 2) if pair is not None and pair in places.INDIA_CITIES else (
            tokens[i], 1
        )
        aliases = places.city_aliases(name) if name in places.INDIA_CITIES else ()
        if aliases:
            group = " | ".join(_spelled(a, "AB") for a in aliases)
            cities.append((aliases, group if len(aliases) == 1 else f"({group})"))
            # The typed spelling first, so the first phrase is the query as typed.
            segments.append((name, *(a for a in aliases if a != name)))
        else:
            words.append(f"{tokens[i]}:*")
            segments.append((tokens[i],))
            step = 1
        i += step
    phrases: list[str] = [""]
    for options in segments:
        phrases = [f"{p} {o}".strip() for p in phrases for o in options][:SEARCH_MAX_PHRASES]
    word_query = " & ".join(words)
    tsquery = " & ".join([*words, *(q for _, q in cities)])
    return SearchPlan(word_query, tuple(cities), tsquery, tuple(phrases))


def search_tsquery(tokens: list[str]) -> str:
    """The full prefix tsquery of :func:`search_tokens` (:attr:`SearchPlan.tsquery`)."""
    return search_plan(tokens).tsquery


FeedKeyword = repo.FeedKeyword


async def keyword_tsquery(session: AsyncSession, query: str) -> FeedKeyword:
    """spec-fresher-polish: the feed's keyword search as a prefix tsquery over the title,
    company and skills (``search_doc`` weights A, B, C; never the description): every token
    of :func:`search_tokens` must match (``python:*ABC & react:*ABC``). A query of only stop
    words matches its tokens as whole words in the title or company instead. Only sanitised
    tokens (letters and digits) are used. :class:`InvalidInputError` (field ``q``) for a
    query over 100 characters or with fewer than 2 letters or digits."""
    field = ["query", "q"]
    if len(query) > SEARCH_MAX_QUERY_CHARS:
        raise InvalidInputError(field, INVALID_QUERY)
    tokens = search_tokens(query)
    if len(" ".join(tokens)) < SEARCH_MIN_QUERY_CHARS:
        raise InvalidInputError(field, INVALID_QUERY)
    tsquery = " & ".join(f"{token}:*ABC" for token in tokens)
    if not await repo.tsquery_has_lexemes(session, tsquery):
        return repo.FeedKeyword(words=tuple(dict.fromkeys(tokens)))
    return repo.FeedKeyword(tsquery=tsquery)


@dataclass(frozen=True)
class SearchPage:
    items: list[BrowseItem]
    next_offset: int | None


async def search(
    session: AsyncSession, actor_id: uuid.UUID, *, query: str, limit: int, offset: int
) -> SearchPage:
    """Listings visible to ``actor_id``, not expired, that match ``query``, best match first.
    All tokens must match (as word prefixes); a near-miss spelling still matches through
    trigram similarity on the title and company. ``next_offset`` is set when more matches
    follow and are within the offset cap. Raises :class:`InvalidInputError` for a query with
    no usable token (including only stop words), one over 100 characters, a limit outside
    1 to 50, or an offset past the cap. The query text is not logged or stored (its length is)."""
    field = ["query", "q"]
    if len(query) > SEARCH_MAX_QUERY_CHARS:
        raise InvalidInputError(field, INVALID_QUERY)
    tokens = search_tokens(query)
    phrase = " ".join(tokens)
    if len(phrase) < SEARCH_MIN_QUERY_CHARS:
        raise InvalidInputError(field, INVALID_QUERY)
    if not 1 <= limit <= SEARCH_MAX_LIMIT:
        raise InvalidInputError(["query", "limit"], f"limit must be 1 to {SEARCH_MAX_LIMIT}.")
    if not 0 <= offset <= SEARCH_MAX_OFFSET:
        raise InvalidInputError(["query", "offset"], f"offset must be 0 to {SEARCH_MAX_OFFSET}.")
    # Only alphanumeric tokens (and place names) reach the strings: no tsquery syntax.
    plan = search_plan(tokens)
    # A query of only stop words ("the", "to be") has no term to search for.
    if not await repo.tsquery_has_lexemes(session, plan.tsquery):
        raise InvalidInputError(field, INVALID_QUERY)
    logger.info("listings.search chars=%d tokens=%d", len(query), len(tokens))
    # A words part of only stop words ("the bangalore") would match nothing: drop it.
    words = plan.words
    if words and not await repo.tsquery_has_lexemes(session, words):
        words = ""
    rows = await repo.search_page(
        session,
        actor_id,
        tsquery=plan.tsquery,
        words=words,
        cities=[
            (places.alias_sql_regex(aliases), city_query) for aliases, city_query in plan.cities
        ],
        phrases=list(plan.phrases),
        threshold=get_settings().search_trigram_threshold,
        limit=limit + 1,
        offset=offset,
    )
    page = rows[:limit]
    following = offset + limit
    next_offset = following if len(rows) > limit and following <= SEARCH_MAX_OFFSET else None
    return SearchPage([BrowseItem(listing, label) for listing, label in page], next_offset)


SourceKind = str  # "ats" | "aggregator" | "linkedin" | "manual"
# Attribution: each Source's own site (spec-multi-source-collection).
SOURCE_HOME_URLS: dict[str, str] = {
    "linkedin": "https://www.linkedin.com/jobs/",
    "greenhouse": "https://www.greenhouse.com/",
    "lever": "https://www.lever.co/",
    "ashby": "https://www.ashbyhq.com/",
    "smartrecruiters": "https://www.smartrecruiters.com/",
    "workable": "https://www.workable.com/",
    "remoteok": "https://remoteok.com/",
    "himalayas": "https://himalayas.app/",
    "jobicy": "https://jobicy.com/",
}


@dataclass(frozen=True)
class SourceInfo:
    id: str
    label: str
    kind: SourceKind
    enabled: bool
    home_url: str | None


def source_kind(source_id: str) -> SourceKind:
    if source_id in ATS_SOURCES:
        return "ats"
    if source_id in AGGREGATOR_SOURCES:
        return "aggregator"
    return "manual" if source_id == MANUAL_SOURCE else "linkedin"


async def list_sources(session: AsyncSession) -> list[SourceInfo]:
    """Every Source, by id, with its kind and attribution URL."""
    return [
        SourceInfo(s.id, s.label, source_kind(s.id), s.enabled, SOURCE_HOME_URLS.get(s.id))
        for s in await repo.source_labels(session)
    ]


async def ensure_source(session: AsyncSession, source_id: str, label: str) -> None:
    """Create the Source (enabled) or refresh its label (used by the local seed)."""
    await repo.upsert_source(session, source_id, label)


async def source_state(session: AsyncSession, source_id: str) -> str:
    """``"enabled"``, ``"disabled"`` or ``"missing"``."""
    source = await repo.get_source(session, source_id)
    if source is None:
        return "missing"
    return "enabled" if source.enabled else "disabled"


async def get_listing(
    session: AsyncSession,
    actor_id: uuid.UUID,
    listing_id: uuid.UUID,
    *,
    with_description: bool = False,
) -> BrowseItem:
    """One visible, unexpired Listing. Another Student's private Listing, an expired one and
    an unknown id all raise :class:`NotFoundError` (AD-5). ``with_description`` also loads
    its stored display description (spec-feed-ux)."""
    row = await repo.get_visible(
        session, actor_id, listing_id, with_description=with_description
    )
    if row is None:
        raise NotFoundError(NOT_FOUND_DETAIL)
    return BrowseItem(row[0], row[1])


async def visible_items(
    session: AsyncSession, actor_id: uuid.UUID, listing_ids: Iterable[uuid.UUID]
) -> list[BrowseItem]:
    """The given Listings that are visible to ``actor_id`` and not expired (others are
    silently left out), with their Source labels, in no particular order. One query."""
    rows = await repo.get_visible_many(session, actor_id, sorted(set(listing_ids)))
    return [BrowseItem(listing, label) for listing, label in rows]


async def effective_deadlines(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, date | None]:
    """``{listing_id: deadline}`` of the effective deadline of each given Listing that is
    visible to ``owner_id`` and not expired, in one query. A Listing that is not (unknown,
    expired, or another Student's private Listing) is absent from the dict, so the keys are
    also the Listings still available to the owner.

    Phase 1 has no overrides: the effective deadline is the Listing's own ``deadline``. Phase
    2 (AD-7) makes it the owner's override, else the extracted deadline, else the source
    deadline."""
    return await repo.visible_deadlines(session, owner_id, sorted(set(listing_ids)))


async def effective_deadline(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> date | None:
    """The effective deadline of one Listing visible to ``owner_id`` (see
    :func:`effective_deadlines`); None when it has none or is not visible to the owner."""
    return (await effective_deadlines(session, owner_id, [listing_id])).get(listing_id)


# What :func:`tracker_facts` returns per Listing (deadline, manual, description, available).
ListingFacts = repo.ListingFacts


async def tracker_facts(
    session: AsyncSession,
    owner_id: uuid.UUID,
    listing_ids: Iterable[uuid.UUID],
    *,
    with_description: bool = False,
) -> dict[uuid.UUID, ListingFacts]:
    """``{listing_id: ListingFacts}`` for the Tracker, in one query: each given Listing
    visible to ``owner_id`` and not expired (``available``), plus the owner's own manual
    Listings even when expired (``available`` False); others are absent. Each with its
    effective deadline (as :func:`effective_deadlines`), whether it is the owner's own manual
    Listing (Story 4.3) and, with ``with_description``, that manual Listing's private
    description. Never another Student's description."""
    return await repo.visible_facts(
        session, owner_id, sorted(set(listing_ids)), with_description=with_description
    )


@dataclass(frozen=True)
class ScoringInput:
    """What the Match Score needs from one Listing (Story 3.1): never the description, which
    pool Listings do not keep. ``lexemes`` are the ``search_doc`` lexemes (English stems)."""

    title: str
    skills: tuple[str, ...]
    vocab_version: str
    lexemes: tuple[str, ...]
    # spec-experience-and-batch-filter: None / empty = not stated.
    experience_min_years: int | None = None
    eligible_batches: tuple[int, ...] = ()
    # spec-feed-quality: an internship states its level (the Match Score's level fit).
    job_type: str | None = None
    # spec-fresher-polish: the company (never a seniority marker) and the posting date, else
    # when the Listing was first seen (the old-posting penalty).
    company: str = ""
    age_basis: datetime | None = None


async def get_scoring_input(
    session: AsyncSession, actor_id: uuid.UUID, listing_id: uuid.UUID
) -> ScoringInput:
    """The scoring input of one visible, unexpired Listing, with the same visibility as
    :func:`get_listing`: anything else raises :class:`NotFoundError` (AD-5)."""
    row = await repo.get_visible_scoring_input(session, actor_id, listing_id)
    if row is None:
        raise NotFoundError(NOT_FOUND_DETAIL)
    return _scoring_input(*row)


def _scoring_input(
    title: str | None,
    skills: Iterable[str | None],
    vocab_version: str,
    lexemes: Iterable[str | None],
    experience_min_years: int | None = None,
    eligible_batches: Iterable[int | None] = (),
    job_type: str | None = None,
    company: str | None = "",
    age_basis: datetime | None = None,
) -> ScoringInput:
    # Array elements may be NULL; drop them (and empty strings) so the scorer never sees one.
    return ScoringInput(
        title or "",
        tuple(sorted({s for s in skills if s})),
        vocab_version,
        tuple(sorted({lx for lx in lexemes if lx})),
        experience_min_years,
        tuple(sorted({b for b in eligible_batches if b is not None})),
        job_type,
        company or "",
        age_basis,
    )


async def scoring_inputs(
    session: AsyncSession, actor_id: uuid.UUID, listing_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, ScoringInput]:
    """``{listing_id: ScoringInput}`` of the given Listings visible to ``actor_id`` and not
    expired (Story 3.4), in one query; others (unknown, expired, private to someone else) are
    silently left out. The same visibility as :func:`get_scoring_input`."""
    rows = await repo.get_visible_scoring_inputs(session, actor_id, sorted(set(listing_ids)))
    return {row[0]: _scoring_input(*row[1:]) for row in rows}


@dataclass(frozen=True)
class CandidateInput:
    """One Listing of a Student's candidate set with its scoring input (Story 3.2)."""

    listing_id: uuid.UUID
    scoring: ScoringInput


def role_tsquery(role_titles: Iterable[str]) -> str | None:
    """A prefix tsquery matching a Listing title that has every word of at least one role
    title: ``(backend:*A & developer:*A) | (data:*A & analyst:*A)``. Built from
    :func:`search_tokens` only, so it carries no tsquery syntax. None without any token."""
    groups = []
    for role in role_titles:
        tokens = search_tokens(role)
        if tokens:
            groups.append("(" + " & ".join(f"{t}:*A" for t in tokens) + ")")
    return " | ".join(groups) or None


async def candidate_set(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    role_titles: Iterable[str],
    locations: Iterable[str],
    job_types: Iterable[str],
    cap: int,
) -> list[CandidateInput]:
    """A Student's Match Score candidate set (Story 3.2) with each Listing's scoring input, in
    one query: Listings visible to ``owner_id`` and not expired whose title matches a role
    title (prefix full text over the title, or trigram word similarity of at least
    ``SEARCH_TRIGRAM_THRESHOLD``), whose location contains one of ``locations`` (ignoring
    case) or is unknown, and whose job type is one of ``job_types`` or unknown. An empty list
    is no filter on that field; role titles with no word in them match no pool Listing. At
    most ``cap`` of them, newest first, plus every manual Listing private to the Student.
    Sorted by Listing id."""
    candidates, _ = await capped_candidate_set(
        session,
        owner_id,
        role_titles=role_titles,
        locations=locations,
        job_types=job_types,
        cap=cap,
    )
    return candidates


async def capped_candidate_set(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    role_titles: Iterable[str],
    locations: Iterable[str],
    job_types: Iterable[str],
    cap: int,
) -> tuple[list[CandidateInput], bool]:
    """:func:`candidate_set` and whether ``cap`` left pool Listings out (more than ``cap``
    pool Listings passed the filters; the Student's manual Listings never count toward it)."""
    roles = [r for r in role_titles if r and r.strip()]
    phrases = [p for p in (" ".join(search_tokens(r)) for r in roles) if p]
    rows, over_cap = await repo.candidate_scoring_inputs(
        session,
        owner_id,
        role_tsquery=role_tsquery(roles),
        role_phrases=phrases if roles else None,
        locations=[loc.strip() for loc in locations if loc and loc.strip()],
        job_types=[t for t in job_types if t],
        threshold=get_settings().search_trigram_threshold,
        cap=cap,
    )
    candidates = [CandidateInput(row[0], _scoring_input(*row[1:])) for row in rows]
    return candidates, over_cap


async def lock_existing(
    session: AsyncSession, listing_ids: Iterable[uuid.UUID], *, for_update: bool = False
) -> list[uuid.UUID]:
    """Lock the given Listings that still exist (in id order, until the transaction ends) and
    return their ids. Default ``FOR KEY SHARE``: they cannot be deleted while rows that
    reference them are written. ``for_update``: ``FOR NO KEY UPDATE``, as before writing
    their relevance."""
    return await repo.lock_existing(session, sorted(set(listing_ids)), for_update=for_update)


async def has_pool_listing(session: AsyncSession, listing_ids: Iterable[uuid.UUID]) -> bool:
    """Whether one of ``listing_ids`` is in the shared pool (not private to its collector)."""
    return await repo.has_pool_listing(session, list(listing_ids))


# --------------------------------------------------------------------------- provider runs (AD-12)
#
# ``start_provider_run``, ``poll_provider_run`` and ``reap_stale_runs`` open their own short
# transactions (and commit them) because a network call must never happen inside one: each
# step commits before Apify is called, and the result is written in a new transaction.

PURPOSE_JOBS = "jobs"
# spec-personal-sources: a Naukri / Wellfound run's purpose is its Source id.
PURPOSES = (PURPOSE_JOBS, *APIFY_PERSONAL_SOURCES)
LINKEDIN = "linkedin"

RUN_STARTED_EVENT = "listings.provider_run_started"
RUN_REFUSED_EVENT = "listings.provider_run_refused"
RUN_FAILED_EVENT = "listings.provider_run_failed"
RUN_SUCCEEDED_EVENT = "listings.provider_run_succeeded"
RUN_ORPHANED_EVENT = "listings.provider_run_orphaned"
RUN_ENTITY = "provider_run"

POLL_FIRST_DELAY = timedelta(seconds=60)
POLL_MAX_DELAY = timedelta(minutes=10)
RUN_TIMEOUT = timedelta(hours=3)
# A ``starting`` row younger than this is another start in flight (a no-op for a caller);
# an older one crashed mid-start.
STARTING_CRASHED_AFTER = timedelta(minutes=10)
# The hourly reaper fails ``starting`` rows older than this, and ``running`` rows started
# longer ago than RUN_TIMEOUT + RUNNING_GRACE (their poll gave up).
REAP_STARTING_AFTER = timedelta(minutes=15)
REAP_RUNNING_GRACE = timedelta(hours=1)
# A ``running`` row with a dataset id (being ingested), started longer ago than this and with
# no poll job queued or running for it: its ingest died (``provider_runs`` has no
# ``updated_at`` column, and no column may be added, so the poll job's absence is the signal).
REAP_INGESTING_AFTER = timedelta(minutes=30)
REAP_BATCH = 200
# An Unstop refresh row (a short read of one site, no Apify run) still ``running`` after this
# is dead: its job crashed or its worker was lost.
REAP_UNSTOP_AFTER = timedelta(minutes=15)
UNSTOP_STALLED = "read_stalled"
START_ERROR = "start_error"
POLL_EXHAUSTED = "poll_exhausted"

_ACTIVE = ("starting", "running")

# "Refresh now" (manual runs): at most one per REFRESH_COOLDOWN, counted from the last run of
# the Student (manual or scheduled) that may have reached Apify. Manual runs are polled faster.
REFRESH_COOLDOWN = timedelta(hours=6)
REFRESH_KEY_PREFIX = "refresh"
REFRESH_POLL_FIRST_DELAY = timedelta(seconds=20)
REFRESH_POLL_MAX_DELAY = timedelta(minutes=2)
IN_PROGRESS = "in_progress"
COOLDOWN = "cooldown"
# Refusals of a scheduled run that only defer to another run (hidden from the refresh status).
GATE_REFUSALS = (IN_PROGRESS, COOLDOWN)


@dataclass(frozen=True)
class RunOutcome:
    """Where a provider run stands after a call: its row id, ``status`` and ``error_kind``;
    for a refused Student run, when the cooldown ends (``next_allowed_at``, if running)."""

    run_id: uuid.UUID
    status: str
    error_kind: str | None = None
    next_allowed_at: datetime | None = None


def _outcome(run_id: uuid.UUID, run: ProviderRun | None) -> RunOutcome:
    if run is None:
        return RunOutcome(run_id, "missing")
    return RunOutcome(run_id, run.status, run.error_kind)


def poll_delay(attempts: int, *, manual: bool = False) -> timedelta:
    """The wait before the next poll after ``attempts`` polls: 2 min, 4 min, 8 min, then 10
    min (the first poll runs 60 s after the start). A manual ("Refresh now") run: 40 s, 80 s,
    then 2 min (its first poll runs 20 s after the start)."""
    first, cap = (
        (REFRESH_POLL_FIRST_DELAY, REFRESH_POLL_MAX_DELAY)
        if manual
        else (POLL_FIRST_DELAY, POLL_MAX_DELAY)
    )
    seconds = first.total_seconds() * 2 ** min(max(attempts, 0), 10)
    return min(timedelta(seconds=seconds), cap)


def refresh_key(owner_id: uuid.UUID) -> str:
    """A fresh run key for one "Refresh now" press: ``refresh:<owner>:<uuid7>``."""
    return f"{REFRESH_KEY_PREFIX}:{owner_id}:{uuid.uuid7()}"


def is_manual(run_key: str) -> bool:
    """Whether a run key is a "Refresh now" run's (else a scheduled or seed run)."""
    return run_key.startswith(f"{REFRESH_KEY_PREFIX}:")


def _clean_params(params: dict[str, Any]) -> dict[str, list[str]]:
    """Only the collection scope is kept (role titles, locations, job types)."""

    def strings(key: str) -> list[str]:
        values = params.get(key) or []
        if isinstance(values, str):
            values = [values]
        return [v.strip() for v in values if isinstance(v, str) and v.strip()]

    experience = params.get("max_experience_years")
    cleaned = {
        "role_titles": strings("role_titles"),
        "locations": strings("locations"),
        "job_types": [t for t in strings("job_types") if t in ("internship", "full_time")],
    }
    # spec-personal-sources: the experience bucket (0-10 years), for the personal actors.
    if isinstance(experience, int) and not isinstance(experience, bool) and 0 <= experience <= 10:
        cleaned["max_experience_years"] = [str(experience)]
    return cleaned


def _query(
    params: dict[str, list[str]], limit: int, window: personal.SearchWindow | None = None
) -> SourceQuery:
    experience = params.get("max_experience_years") or []
    window = window or personal.SearchWindow()
    return SourceQuery(
        role_titles=tuple(params["role_titles"]),
        locations=tuple(params["locations"]),
        job_types=tuple(params["job_types"]),  # type: ignore[arg-type]
        limit=limit,
        max_experience_years=int(experience[0]) if experience else None,
        state_salt=window.state_salt,
        since=window.since,
    )


def _mapping(purpose: str) -> ProviderSource:
    """The ProviderSource that builds a run's input and maps its items: LinkedIn's for a
    ``jobs`` run, the personal Source's otherwise."""
    return get_provider_source() if purpose == PURPOSE_JOBS else get_personal_source(purpose)


def _source_of(purpose: str) -> str:
    return LINKEDIN if purpose == PURPOSE_JOBS else purpose


def month_start(now: datetime) -> datetime:
    """The first instant of ``now``'s UTC calendar month."""
    now = now.astimezone(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_month_start(now: datetime) -> datetime:
    """The first instant of the UTC calendar month after ``now``'s."""
    start = month_start(now)
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)


def estimate_usd(max_items: int) -> Decimal:
    """A run's estimated cost: ``max_items x APIFY_PRICE_PER_ITEM_USD``, to 4 decimals."""
    price = Decimal(str(get_settings().apify_price_per_item_usd))
    return (price * max_items).quantize(Decimal("0.0001"))


async def _refusal(
    session: AsyncSession,
    owner_id: uuid.UUID | None,
    actor: str | None,
    scope: dict[str, list[str]],
    *,
    estimate: Decimal,
    charge: Decimal,
    caps: accounts_service.SpendCapsView | None,
    lock_platform: bool = True,
    purpose: str = PURPOSE_JOBS,
    reserved: Mapping[uuid.UUID, Decimal] | None = None,
) -> str | None:
    """Why a run may not start now, or None (:func:`_check_start` without the key)."""
    reason, _ = await _check_start(
        session,
        owner_id,
        actor,
        scope,
        estimate=estimate,
        charge=charge,
        caps=caps,
        lock_platform=lock_platform,
        purpose=purpose,
        reserved=reserved,
    )
    return reason


async def _check_start(
    session: AsyncSession,
    owner_id: uuid.UUID | None,
    actor: str | None,
    scope: dict[str, list[str]],
    *,
    estimate: Decimal,
    charge: Decimal,
    caps: accounts_service.SpendCapsView | None,
    lock_platform: bool = True,
    purpose: str = PURPOSE_JOBS,
    reserved: Mapping[uuid.UUID, Decimal] | None = None,
) -> tuple[str | None, keypool.PoolKey | None]:
    """``(reason, key)``: why a run may not start now (or None) and, for a Student run that
    may, the key it would run on. A personal run (``purpose`` a personal Source,
    spec-personal-sources) checks that Source and is refused ``source_off`` while the
    Student has it turned off. Checked in order: role titles to search for,
    ``provider_runs`` consent, ``provider_status`` (paused, credit exhausted: the roll-up written
    when no key was usable; it counts only while no key is usable now), the platform kill
    switch, the Source, the keys (``no_key``, ``no_usable_key``), the actor allowlist, then the
    caps (Story 2.4, spec-apify-key-pool): ``run_cap`` (the ``estimate`` is above the per-run
    cap), ``monthly_cap`` (no usable key has the budget left to cover this run's ``charge``:
    the monthly cap is per key, and the first usable key, in slot order, that fits is picked)
    and ``platform_cap`` (this month's committed spend over every Student plus ``charge`` is
    above ``PLATFORM_MONTHLY_CAP_USD``). ``reserved`` is what earlier sources of the same
    plan would take, per key (a read-only status check). The caller holds the owner's spend
    lock. The System seed run (no owner) skips the Student checks and the caps.
    ``lock_platform`` False (a read-only status check) skips the platform lock."""
    if not scope["role_titles"]:
        return "no_preferences", None
    pool: keypool.Pool | None = None
    now = utcnow()
    if owner_id is not None:
        if not await accounts_service.has_consent(
            session, owner_id, ConsentPurpose.PROVIDER_RUNS
        ):
            return "no_consent", None
        pool = await keypool.load_pool(
            session, owner_id, now, month_start=month_start(now), caps=caps
        )
        status = await accounts_service.get_provider_status(session, owner_id)
        blocked = status.blocks_runs(now)
        # The roll-up is written only when no key is usable; a usable key settles it, whatever
        # a race left behind.
        if blocked is not None and not pool.has_usable():
            return blocked, None
    if not get_settings().provider_runs_enabled:
        return "disabled", None
    source = await repo.get_source(session, _source_of(purpose))
    if source is None or not source.enabled:
        return "source_disabled", None
    if owner_id is not None:
        assert pool is not None
        if not pool.keys:
            return "no_key", None
        if not pool.has_usable():
            return "no_usable_key", None
        if purpose != PURPOSE_JOBS and not await repo.personal_source_enabled(
            session, owner_id, purpose
        ):
            return personal.SOURCE_OFF, None
    if actor is None:
        return "no_actor", None
    if owner_id is None or caps is None or pool is None:
        return None, None
    if estimate > caps.per_run_usd:
        return "run_cap", None
    reserved = reserved or {}
    prefer = None
    if purpose != PURPOSE_JOBS:
        prefer = await _sticky_key(session, owner_id, purpose, pool)
    key = pool.pick(charge, reserved=reserved, prefer=prefer)
    if key is None:
        return pool.refusal(), None
    platform_cap = get_settings().platform_monthly_cap_usd
    if platform_cap is not None:
        # Serialises every Student's start while a platform cap is set (lock order: run
        # key, owner, platform).
        if lock_platform:
            await repo.lock_spend(session, "platform")
        everyone = await repo.month_spend(session, month_start(now))
        if everyone.committed + charge + sum(reserved.values(), Decimal("0")) > Decimal(
            str(platform_cap)
        ):
            return "platform_cap", None
    return None, key


async def _sticky_key(
    session: AsyncSession, owner_id: uuid.UUID, purpose: str, pool: keypool.Pool
) -> uuid.UUID | None:
    """The key a personal source goes back to (spec-apify-key-pool): the one its last succeeded
    run used (since the Student turned it on), while that key is still theirs. A Naukri or
    Wellfound run's incremental state lives in the Apify ACCOUNT, so a source that keeps its
    key keeps its state; :meth:`keypool.Pool.pick` falls through to slot order when the key is
    not usable or its budget does not fit."""
    enabled_since = await repo.personal_enabled_since(session, owner_id, purpose)
    last = await repo.last_succeeded_key(session, owner_id, purpose, enabled_since)
    if last is None:
        return None
    key_id, ref = last
    if ref is not None:
        return next((k.id for k in pool.keys if k.key.provider_user_id == ref), None)
    return key_id if pool.get(key_id) is not None else None


def refresh_cooldown(purpose: str, *, manual: bool = False) -> timedelta:
    """The least time between two runs of ``purpose`` for one Student."""
    if purpose == PURPOSE_JOBS:
        return REFRESH_COOLDOWN
    spec = personal.spec(purpose)
    return spec.manual_cooldown if manual else spec.cooldown


@dataclass(frozen=True)
class Gate:
    """Whether a Student run may start now: ``reason`` (None: it may), the ``run_id`` in
    flight (``in_progress``) and when the cooldown ends (``next_allowed_at``, set whenever a
    cooldown is running, whatever the reason)."""

    reason: str | None
    run_id: uuid.UUID | None = None
    next_allowed_at: datetime | None = None
    # The key a run that may start would use (a Student's Apify run only).
    key: keypool.PoolKey | None = None


async def _gate(
    session: AsyncSession,
    owner_id: uuid.UUID,
    actor: str | None,
    scope: dict[str, list[str]],
    *,
    estimate: Decimal,
    charge: Decimal,
    caps: accounts_service.SpendCapsView,
    lock_platform: bool = True,
    purpose: str = PURPOSE_JOBS,
    manual: bool = False,
    reserved: Mapping[uuid.UUID, Decimal] | None = None,
) -> Gate:
    """Every Student run's checks, in order: a run already in flight (``in_progress``), then
    :func:`_refusal`, then the cooldown (``cooldown``: a run that may have reached Apify was
    created within :data:`REFRESH_COOLDOWN`). The caller holds the owner's spend lock (a
    read-only status check may not). The run in flight and the cooldown are the
    ``purpose``'s own (spec-personal-sources: a Naukri run never holds back LinkedIn); a
    personal Source's cooldown is its cadence less 30 minutes, or for a ``manual`` run
    ("Refresh now", spec-refresh-incremental) its shorter ``manual_cooldown``."""
    now = utcnow()
    cooldown = refresh_cooldown(purpose, manual=manual)
    last = await repo.last_run_start(session, owner_id, now - cooldown, purpose)
    next_allowed = last + cooldown if last is not None else None
    active = await repo.active_run(session, owner_id, now - STARTING_CRASHED_AFTER, purpose)
    if active is not None:
        return Gate(IN_PROGRESS, active.id, next_allowed)
    refusal, key = await _check_start(
        session,
        owner_id,
        actor,
        scope,
        estimate=estimate,
        charge=charge,
        caps=caps,
        lock_platform=lock_platform,
        purpose=purpose,
        reserved=reserved,
    )
    if refusal is not None:
        return Gate(refusal, None, next_allowed)
    if next_allowed is not None:
        return Gate(COOLDOWN, None, next_allowed, key)
    return Gate(None, None, None, key)


REFRESH_REFUSALS: dict[str, str] = {
    IN_PROGRESS: "A collection is already running.",
    "no_preferences": "Add role titles in your Preferences first.",
    "no_consent": "Turn on consent for provider runs first.",
    "paused": "Collection is paused for your account.",
    "exhausted": "Your Apify credit is used up for this billing cycle.",
    "disabled": "Collection is switched off for everyone right now.",
    "source_disabled": "That source is switched off right now.",
    "no_key": "Connect your Apify account first.",
    "no_usable_key": "None of your Apify keys can run right now. Check them in Settings.",
    "no_actor": "No collection actor is configured.",
    personal.SOURCE_OFF: "That source is turned off.",
    "run_cap": "A run's estimate is above your per-run cap.",
    "monthly_cap": "No Apify key has enough of its monthly budget left for this run.",
    "platform_cap": "The platform's monthly limit is reached.",
}


def _refresh_error(gate: Gate) -> Exception:
    """The error a refused "Refresh now" raises (nothing is written)."""
    reason = gate.reason or "refused"
    if reason == COOLDOWN and gate.next_allowed_at is not None:
        retry = max(1, math.ceil((gate.next_allowed_at - utcnow()).total_seconds()))
        return RefreshCooldownError(retry, gate.next_allowed_at.isoformat())
    return RefreshRefusedError(
        reason,
        REFRESH_REFUSALS.get(reason, "A collection can't start right now."),
        run_id=str(gate.run_id) if gate.run_id is not None else None,
    )


async def _abort(token: SecretStr | None, apify_run_id: str | None) -> None:
    """Best-effort abort so a run we gave up on stops billing; never raises."""
    if token is None or apify_run_id is None:
        return
    try:
        await get_provider_runner().abort_run(token, apify_run_id)
    except Exception as exc:
        logger.warning("provider_run_abort_failed", extra={"exc_type": type(exc).__name__})


async def _run_token(owner_id: uuid.UUID | None, run_id: uuid.UUID) -> SecretStr | None:
    """The token of the key a run was started on, for a best-effort abort, or None when it
    cannot be read (a removed key, an unreadable one)."""
    if owner_id is None:
        return None
    try:
        async with get_sessionmaker()() as session:
            run = await repo.get_run(session, run_id)
            if run is None:
                return None
            return await accounts_service.decrypt_key(session, owner_id, run.key_id)
    except Exception as exc:
        logger.warning("provider_token_unreadable", extra={"exc_type": type(exc).__name__})
        return None


@dataclass(frozen=True)
class Pause:
    """A pause to write with a failed run: the ``provider_status`` reason and, for exhausted
    credit, when it ends."""

    reason: accounts_service.PauseReason
    exhausted_until: datetime | None = None


_REJECTION_REASONS: dict[str, accounts_service.PauseReason] = {
    "credit": "credit_exhausted",
    "permission": "not_permitted",
    "blocked": "account_blocked",
}


async def _pause_for(
    owner_id: uuid.UUID | None, error: Exception, token: SecretStr | None
) -> Pause | None:
    """The pause an Apify refusal of a Student run calls for (None for the seed run). For
    exhausted credit the end of the account's billing cycle is read from Apify (no
    transaction may be open); unknown or not in the future, it is the next UTC month."""
    if owner_id is None:
        return None
    if isinstance(error, ProviderKeyInvalid):
        return Pause("key_invalid")
    if not isinstance(error, ProviderRejected) or error.kind == "limit":
        return None  # a busy account (memory, concurrent runs) is not a broken key
    reason = _REJECTION_REASONS.get(error.kind, "account_blocked")
    if reason != "credit_exhausted":
        return Pause(reason)
    until = await _cycle_end(get_provider_runner(), token)
    now = utcnow()
    if until is None or until <= now:
        until = next_month_start(now)
    return Pause(reason, until)


async def _cycle_end(runner: ProviderRunner, token: SecretStr | None) -> datetime | None:
    if token is None:
        return None
    try:
        return await runner.billing_cycle_end(token)
    except Exception as exc:  # the port never raises; a bug must not stop the pause
        logger.warning("provider_cycle_end_failed", extra={"exc_type": type(exc).__name__})
        return None


async def _fail_run(
    run_id: uuid.UUID,
    owner_id: uuid.UUID | None,
    error_kind: str,
    *,
    cost_usd: float | None = None,
    only: tuple[str, ...] = _ACTIVE,
    pause: Pause | None = None,
) -> RunOutcome:
    """Mark a row in one of the ``only`` states ``failed`` (in its own transaction) and record
    ``listings.provider_run_failed``. A known ``cost_usd`` is stored; otherwise the last one
    recorded is kept. Never starts a replacement run. A ``pause`` (Student runs only) is
    written in the same transaction, even when the row had already moved on (Apify's answer
    holds either way), unless the owner's key was saved after the run was created. Lock order
    (spend, account, credential, run): the key failure is recorded before the run row is
    locked, so it can never meet a key removal the other way round."""
    async with get_sessionmaker()() as session:
        run = await repo.get_run(session, run_id)
        paused = False
        if (
            run is not None
            and pause is not None
            and run.owner_id is not None
            and run.key_id is not None
        ):
            # The failure is the KEY's (spec-apify-key-pool). A rejection of an old key must
            # not mark one the Student has since replaced; the owner is paused only when it
            # leaves no usable key. A run with no key (an old instance's) marks nothing.
            paused = await accounts_service.record_key_failure(
                session,
                run.owner_id,
                run.key_id,
                pause.reason,
                pause.exhausted_until,
                since=run.created_at,
                now=utcnow(),
            )
        run = await repo.get_run(session, run_id, for_update=True)
        if run is None or run.status not in only:
            if paused:
                await session.commit()
            return _outcome(run_id, run)
        values: dict[str, Any] = {
            "status": "failed",
            "error_kind": error_kind,
            "finished_at": utcnow(),
        }
        if cost_usd is not None:
            values["cost_usd"] = Decimal(str(cost_usd))
        await repo.update_run(session, run_id, **values)
        await record_event(
            session,
            RUN_FAILED_EVENT,
            owner_id=owner_id,
            entity_type=RUN_ENTITY,
            entity_id=run_id,
            counts={error_kind: 1},
        )
        await session.commit()
    logger.info("provider_run_failed", extra={"run_id": str(run_id), "error_kind": error_kind})
    return RunOutcome(run_id, "failed", error_kind)


@dataclass(frozen=True)
class Fallback:
    """The key a start moved to after one failed, and (a personal source) its window there."""

    key: keypool.PoolKey
    window: personal.SearchWindow | None = None


async def _next_key(
    run_id: uuid.UUID,
    owner_id: uuid.UUID,
    failed: uuid.UUID,
    pause: Pause | None,
    charge: Decimal,
    tried: list[uuid.UUID],
    *,
    purpose: str = PURPOSE_JOBS,
    scope: dict[str, list[str]] | None = None,
) -> Fallback | None:
    """The fallback of one start (spec-apify-key-pool): Apify refused ``failed`` (``pause``: why;
    None for a key that could not be read, was removed, or only said "busy"). In one
    transaction under the owner's spend lock, record that on the key, then pick the next usable
    key, in slot order, whose budget covers ``charge`` and that this start has not tried, and
    move the run's ``key_id`` and ``account_ref`` to it. A personal source's search window is
    worked out again for that key's account (another account has its own incremental state).
    None when no key is left, or the row is no longer ``starting`` (nothing is started on).
    Each start tries each key at most once, so a fallback chain has at most five calls and no
    retry loop. A key deleted meanwhile (the move hits the foreign key) is skipped like a
    failed one."""
    while True:
        async with get_sessionmaker()() as session:
            await repo.lock_spend(session, f"owner:{owner_id}")
            run = await repo.get_run(session, run_id)
            if run is None:
                return None
            now = utcnow()
            if pause is not None:
                # Apify's answer holds whatever the row did meanwhile (as _fail_run does).
                await accounts_service.record_key_failure(
                    session,
                    owner_id,
                    failed,
                    pause.reason,
                    pause.exhausted_until,
                    since=run.created_at,
                    now=now,
                )
            run = await repo.get_run(session, run_id, for_update=True)
            if run is None or run.status != "starting":
                await session.commit()
                return None
            if failed not in tried:
                tried.append(failed)
            pool = await keypool.load_pool(session, owner_id, now, month_start=month_start(now))
            prefer = (
                await _sticky_key(session, owner_id, purpose, pool)
                if purpose != PURPOSE_JOBS
                else None
            )
            following = pool.pick(charge, exclude=tried, prefer=prefer)
            window: personal.SearchWindow | None = None
            if following is not None:
                values: dict[str, Any] = {
                    "key_id": following.id,
                    "account_ref": following.key.provider_user_id,
                }
                if purpose != PURPOSE_JOBS and personal.spec(purpose).incremental:
                    window = await personal.search_window(
                        session,
                        owner_id,
                        purpose,
                        (scope or {}).get("role_titles", []),
                        now,
                        scope,
                        following.account,
                    )
                    values["window_from"] = window.since
                try:
                    await repo.update_run(session, run_id, **values)
                except IntegrityError:
                    # The key was removed after the pool was read: not a choice any more.
                    await session.rollback()
                    tried.append(following.id)
                    continue
            await session.commit()
        break
    logger.info(
        "provider_key_fallback",
        extra={"run_id": str(run_id), "moved": following is not None},
    )
    return Fallback(following, window) if following is not None else None


async def start_provider_run(
    owner_id: uuid.UUID | None,
    purpose: str,
    params: dict[str, Any],
    *,
    run_key: str,
    token: SecretStr | None = None,
    max_items: int | None = None,
    max_charge_usd: float | None = None,
    manual: bool = False,
) -> RunOutcome:
    """THE Apify spend path (AD-12): the only caller of ``ProviderRunner.start_run``.

    ``owner_id`` is the Student whose Provider Key pays, or None for the System seed run,
    which passes the owner's ``token`` (no other caller passes one) and may set
    ``max_charge_usd``. A Student run's ``max_charge_usd`` is the Student's per-run cap and
    its estimate ``max_items x APIFY_PRICE_PER_ITEM_USD``; both are stored on the row.
    ``run_key`` is unique:

    1. In a short transaction (serialised per ``run_key``): a row that already has an Apify
       run id, or that failed or succeeded, is a no-op. A ``starting`` row without a run id
       is another start in flight (a no-op) while younger than
       :data:`STARTING_CRASHED_AFTER`; an older one crashed after the call may have started a
       run, becomes ``failed``/``start_unknown`` and is never restarted. Otherwise the scope
       (role titles), consent, ``provider_status``, the kill switch, the Source, the key,
       the actor allowlist and (under the owner's spend lock) the caps are checked; for a
       Student run, first whether another of their runs is in flight (``in_progress``) and
       last the "Refresh now" cooldown (``cooldown``, see :func:`_gate`). A failure stores
       the row as ``refused`` with its ``error_kind`` (a later call for the same key checks
       again), except for a ``manual`` run ("Refresh now"), which writes nothing and raises
       ``RefreshRefusedError`` / ``RefreshCooldownError``; success stores it as
       ``starting``. Then commit.
    2. With no transaction open, the key is decrypted and the first allowlisted actor is
       started with its mapped input and the caps (``COLLECT_MAX_ITEMS``,
       ``COLLECT_MAX_CHARGE_USD``).
    3. In a new transaction, under the row lock, the run id is stored (``running``) only if
       the row is still ``starting`` without a run id, and for a Student run the first
       ``listings.poll_provider_run`` is enqueued 60 s out (20 s for a ``manual`` run). Otherwise (the row was failed
       meanwhile) the started run is an orphan: it is aborted (best effort) and
       ``listings.provider_run_orphaned`` is recorded. A start error marks the row
       ``failed`` with its ``error_kind`` instead (never retried: the next scheduled run
       collects again); an invalid key or an Apify refusal also pauses the Student. A
       start that may have reached Apify with an unusable answer (``ProviderStartUnknown``,
       an oversized answer, or an unexpected error during the call) is ``start_unknown``:
       it counts toward the cooldown and at its cap in the month's spend. ``unavailable``
       is kept for definite refusals before any run existed.
    """
    if purpose not in PURPOSES:
        raise ValueError(f"unknown provider-run purpose {purpose!r}")
    if (owner_id is None) != (token is not None):
        raise ValueError("only the System seed run (no owner) passes its own token")
    if owner_id is not None and max_charge_usd is not None:
        raise ValueError("a Student run is charged at most the Student's per-run cap")
    if manual and (owner_id is None or not is_manual(run_key)):
        raise ValueError("a manual run is a Student's, with a refresh run key")
    settings = get_settings()
    personal_spec = personal.spec(purpose) if purpose != PURPOSE_JOBS else None
    if personal_spec is not None:
        # spec-personal-sources: a Student's run of their own Source (scheduled, or "Refresh
        # now"), on their key, with the Source's actor, run size, estimate and cost cap.
        if owner_id is None or max_items is not None:
            raise ValueError("a personal-source run is a Student's own run")
        try:
            actor: str | None = get_personal_source(purpose).actor
        except RuntimeError:
            actor = None
        limit = personal_spec.max_items
        estimate = personal_spec.estimated_run_usd
    else:
        actors = settings.apify_actors
        actor = actors[0] if actors else None
        limit = max_items if max_items is not None else settings.collect_max_items
        estimate = estimate_usd(limit)
    if not 1 <= limit <= 1000:
        raise ValueError("max_items must be 1..1000")
    if max_charge_usd is not None and not 0 < max_charge_usd <= 50:
        raise ValueError("max_charge_usd must be > 0 and <= 50")
    scope = _clean_params(params)

    window = personal.SearchWindow()

    # 1. Commit the row before any network call.
    async with get_sessionmaker()() as session:
        await repo.lock_run_key(session, run_key)
        existing = await repo.get_run_by_key(session, run_key)
        if existing is not None and existing.status != "refused":
            if existing.status == "starting" and existing.apify_run_id is None:
                if utcnow() - existing.created_at < STARTING_CRASHED_AFTER:
                    return _outcome(existing.id, existing)  # another start is in flight
                existing_id = existing.id
                await session.rollback()
                return await _fail_run(
                    existing_id, owner_id, "start_unknown", only=("starting",)
                )
            return _outcome(existing.id, existing)
        if owner_id is None:
            seed_charge = (
                max_charge_usd if max_charge_usd is not None else settings.collect_max_charge_usd
            )
            charge_usd = Decimal(str(seed_charge))
            refusal = await _refusal(
                session, None, actor, scope, estimate=estimate, charge=charge_usd, caps=None
            )
            next_allowed: datetime | None = None
            pick = None
        else:
            # Every start of this owner's runs is serialised here, so two runs can never
            # together pass the monthly cap, and only one is ever in flight.
            await repo.lock_spend(session, f"owner:{owner_id}")
            caps = await accounts_service.get_spend_caps(session, owner_id)
            charge_usd = caps.per_run_usd
            if personal_spec is not None:
                # The Source's own cap, never above the Student's per-run cap.
                charge_usd = min(charge_usd, personal_spec.max_charge_usd)
            if personal_spec is not None and personal_spec.incremental:
                # spec-refresh-incremental: only what is new since the last successful run.
                # (Before the gate: a window may ask for a larger run, whose estimate is the
                # one the caps are checked against.)
                window = await personal.search_window(
                    session, owner_id, purpose, scope["role_titles"], utcnow(), scope
                )
                if window.limit is not None:
                    limit = personal_spec.affordable_items(window.limit, charge_usd)
                    estimate = personal_spec.estimate_for(limit)
            gate = await _gate(
                session,
                owner_id,
                actor,
                scope,
                estimate=estimate,
                charge=charge_usd,
                caps=caps,
                purpose=purpose,
                manual=manual,
            )
            if manual and gate.reason is not None:
                raise _refresh_error(gate)  # the transaction rolls back: nothing written
            refusal = gate.reason
            next_allowed = gate.next_allowed_at
            pick = gate.key if refusal is None else None
        window = personal.SearchWindow()
        if personal_spec is not None and personal_spec.incremental and not refusal:
            # spec-refresh-incremental: only what is new since the last successful run.
            window = await personal.search_window(
                session,
                owner_id,
                purpose,
                scope["role_titles"],
                utcnow(),
                scope,
                pick.account if pick is not None else None,
            )
        values: dict[str, Any] = {
            "status": "refused" if refusal else "starting",
            "error_kind": refusal,
            "actor": actor,
            "params": scope,
            "max_items": limit,
            "max_charge_usd": charge_usd,
            "estimated_cost_usd": estimate,
            "window_from": window.since,
            # The key the run goes on (spec-apify-key-pool); a fallback may move it.
            "key_id": pick.id if pick is not None else None,
            "account_ref": pick.key.provider_user_id if pick is not None else None,
            "finished_at": utcnow() if refusal else None,
        }
        if existing is None:
            run = await repo.insert_run(
                session, owner_id=owner_id, purpose=purpose, run_key=run_key, **values
            )
            run_id = run.id
        else:
            run_id = existing.id
            # A fresh ``created_at``: the in-flight window counts from this start.
            await repo.update_run(session, run_id, created_at=utcnow(), **values)
        if refusal:
            await record_event(
                session,
                RUN_REFUSED_EVENT,
                owner_id=owner_id,
                entity_type=RUN_ENTITY,
                entity_id=run_id,
                counts={refusal: 1},
            )
        await session.commit()
    if refusal:
        return RunOutcome(run_id, "refused", refusal, next_allowed)
    if actor is None:  # _refusal returns "no_actor" first; kept explicit for type checkers
        raise RuntimeError("no allowlisted actor")
    charge = float(charge_usd)
    key_id = pick.id if pick is not None else None
    seed_token = token

    # 2. No transaction open from here until the result is written. A key Apify refuses
    # (invalid, out of credit...) is marked and the NEXT usable key that fits takes the same
    # start (one row, one cooldown): each key is tried at most once.
    tried: list[uuid.UUID] = []
    calling = False  # True once the start request may have been sent
    while True:
        token = seed_token
        calling = False
        try:
            if token is None:
                if owner_id is None:
                    raise RuntimeError("a Student run needs its owner")
                try:
                    async with get_sessionmaker()() as session:
                        token = await accounts_service.decrypt_key(session, owner_id, key_id)
                except ProviderKeyUnreadableError:
                    moved = await _next_key(
                        run_id, owner_id, key_id, None, charge_usd, tried,
                        purpose=purpose, scope=scope,
                    )
                    if moved is not None:
                        key_id, window = moved.key.id, moved.window or window
                        continue
                    return await _fail_run(run_id, owner_id, "key_unreadable")
                except CredentialsUnavailableError:
                    return await _fail_run(run_id, owner_id, "credentials_unavailable")
                if token is None and key_id is None:
                    return await _fail_run(run_id, owner_id, "no_key")
                if token is None:
                    # The key is gone (removed between the gate and now): the next one takes it.
                    moved = await _next_key(
                        run_id, owner_id, key_id, None, charge_usd, tried,
                        purpose=purpose, scope=scope,
                    )
                    if moved is not None:
                        key_id, window = moved.key.id, moved.window or window
                        continue
                    return await _fail_run(run_id, owner_id, "no_key")
            source = _mapping(purpose)
            try:
                run_input = source.run_input(actor, _query(scope, limit, window))
            except ValueError:
                return await _fail_run(run_id, owner_id, "bad_input")
            # What the run searches and what the search budget left out (ops counts only).
            plan_counts = source.search_counts(actor, _query(scope, limit, window))
            calling = True
            apify_run_id = await get_provider_runner().start_run(
                token, actor, run_input, max_items=limit, max_charge_usd=charge
            )
        except (ProviderKeyInvalid, ProviderRejected) as exc:
            pause = await _pause_for(owner_id, exc, token)
            busy = isinstance(exc, ProviderRejected) and exc.kind == "limit"
            kind = (
                "unavailable"
                if busy
                else "key_invalid"
                if isinstance(exc, ProviderKeyInvalid)
                else "rejected"
            )
            if owner_id is None or key_id is None:
                return await _fail_run(run_id, owner_id, kind, pause=pause)
            # A busy account (memory or concurrent-run limit) marks nothing; its own memory
            # is no reason another key cannot take the run.
            moved = await _next_key(
                run_id, owner_id, key_id, pause, charge_usd, tried, purpose=purpose, scope=scope
            )
            if moved is not None:
                key_id, window = moved.key.id, moved.window or window
                continue
            # The key's failure is already recorded by _next_key.
            return await _fail_run(run_id, owner_id, kind)
        except ProviderChargeBelowMinimum:
            # spec-personal-sources: the actor's own minimum is above this run's cap; no run
            # started. Never retried: the sweep rests the Source for this Student for a week.
            return await _fail_run(run_id, owner_id, personal.CHARGE_BELOW_MINIMUM)
        except (ProviderStartUnknown, ProviderResponseTooLarge):
            # The start may have reached Apify but its answer is unusable (e.g. a read timeout
            # after sending, a 5xx, a 2xx without a run id): the run may be live and billing,
            # its id unknown. start_unknown counts toward the cooldown and at its cap in spend.
            return await _fail_run(run_id, owner_id, "start_unknown")
        except ProviderUnavailable:
            # Only a definite refusal before any run: the connection never opened, or Apify's
            # own 4xx/429 error answer.
            return await _fail_run(run_id, owner_id, "unavailable")
        except ValueError:
            return await _fail_run(run_id, owner_id, "bad_input")
        except Exception as exc:
            # The class name only: an exception message could carry request details. Raised
            # during the start call, nobody knows whether a run started: start_unknown.
            logger.warning("provider_run_start_error", extra={"exc_type": type(exc).__name__})
            return await _fail_run(
                run_id, owner_id, "start_unknown" if calling else "start_error"
            )
        break

    # 3. Store the run id and schedule the first poll, unless the row moved on meanwhile.
    async with get_sessionmaker()() as session:
        locked = await repo.get_run(session, run_id, for_update=True)
        if locked is None or locked.status != "starting" or locked.apify_run_id is not None:
            await record_event(
                session,
                RUN_ORPHANED_EVENT,
                owner_id=owner_id if locked is not None else None,
                entity_type=RUN_ENTITY,
                entity_id=run_id if locked is not None else None,
            )
            await session.commit()
            orphaned = True
        else:
            orphaned = False
            await repo.update_run(
                session, run_id, status="running", apify_run_id=apify_run_id, started_at=utcnow()
            )
            if owner_id is not None:
                await enqueue(
                    session,
                    POLL_PROVIDER_RUN,
                    f"{POLL_PROVIDER_RUN}:{RUN_ENTITY}:{run_id}",
                    run_at=utcnow() + (REFRESH_POLL_FIRST_DELAY if manual else POLL_FIRST_DELAY),
                    provider_run_id=run_id,
                )
            await record_event(
                session,
                RUN_STARTED_EVENT,
                owner_id=owner_id,
                entity_type=RUN_ENTITY,
                entity_id=run_id,
                counts=plan_counts,
            )
            await session.commit()
    if orphaned:
        logger.warning("provider_run_orphaned", extra={"run_id": str(run_id)})
        await _abort(token, apify_run_id)
        async with get_sessionmaker()() as session:
            return _outcome(run_id, await repo.get_run(session, run_id))
    return RunOutcome(run_id, "running")


# ``error_kind`` of a run whose provider answer was over the size cap (never retried).
OVERSIZED = "oversized"


async def poll_provider_run(
    run_id: uuid.UUID, *, token: SecretStr | None = None, reschedule: bool = True
) -> RunOutcome:
    """One poll of a ``running`` provider run (the ``listings.poll_provider_run`` job; the
    seed script calls it with the seed ``token`` and ``reschedule=False``). Anything not
    ``running`` is a no-op. Apify is called with no transaction open.

    * READY / RUNNING: ``poll_attempts`` + 1, the cost so far is kept and, with
      ``reschedule``, the next poll is enqueued (key scoped by attempt) after
      :func:`poll_delay`. Past :data:`RUN_TIMEOUT` since the start the run is aborted (best
      effort) and ``failed``/``timeout`` instead.
    * SUCCEEDED: the dataset id is stored first (the run is being ingested), then at most
      ``max_items`` items are fetched and mapped, then in one transaction
      :func:`ingest_drafts` stores them and the cost, counts and ``succeeded`` are recorded
      with a ``listings.provider_run_succeeded`` ops event (counts only). Counts satisfy
      ``items == ingested + rejected + duplicates + not_visible``.
    * FAILED / ABORTED / TIMED-OUT: ``failed`` with that status as ``error_kind`` and the
      cost; never re-run.
    * ``ProviderUnavailable`` propagates (the job retries); a rejected or invalid key, a
      missing or unreadable key, or no master key fails the run (keeping the last known cost).
      An invalid key or a rejection also pauses the Student (seed runs never pause).
    * An answer over the size cap (``ProviderResponseTooLarge``, e.g. a huge dataset) fails
      the run as ``oversized`` (keeping the known cost) instead of retrying: asking again
      gets the same answer. Too large a run state also aborts the run (best effort).
    """
    async with get_sessionmaker()() as session:
        run = await repo.get_run(session, run_id)
        if run is None or run.status != "running":
            return _outcome(run_id, run)
        owner_id, actor, apify_run_id = run.owner_id, run.actor, run.apify_run_id
        max_items, started_at = run.max_items, run.started_at
        key_id = run.key_id
        manual = is_manual(run.run_key)
        purpose = run.purpose
        run_job_types = list((run.params or {}).get("job_types") or [])
        if token is None:
            if owner_id is None:
                raise ValueError("the System seed run is polled by its script with its token")
            failure: str | None = None
            try:
                if key_id is None:
                    # A run an older instance started during a deploy overlap has no key: it
                    # ran on what was then the Student's only key, the primary. Stamp it so
                    # its spend counts against that key.
                    keys = await accounts_service.list_keys(session, owner_id, utcnow())
                    if keys:
                        key_id = keys[0].id
                        await repo.update_run(
                            session,
                            run_id,
                            key_id=key_id,
                            account_ref=keys[0].provider_user_id,
                        )
                        await session.commit()
                token = await accounts_service.decrypt_key(session, owner_id, key_id)
            except ProviderKeyUnreadableError:
                failure = "key_unreadable"
            except CredentialsUnavailableError:
                failure = "credentials_unavailable"
            except IntegrityError:  # the primary key was removed while we stamped the run
                failure = "no_key"
            else:
                failure = "no_key" if token is None else None
            if failure is not None:
                await session.rollback()
                return await _fail_run(run_id, owner_id, failure)
    if token is None or actor is None or apify_run_id is None:
        raise RuntimeError("a running provider run has an actor, a run id and a token")

    runner = get_provider_runner()
    try:
        state = await runner.get_run(token, apify_run_id)
    except ProviderKeyInvalid as exc:
        pause = await _pause_for(owner_id, exc, token)
        return await _fail_run(run_id, owner_id, "key_invalid", pause=pause)
    except ProviderRejected as exc:
        if exc.kind == "limit":
            raise ProviderUnavailable("Apify is busy (a memory or concurrency limit)") from None
        pause = await _pause_for(owner_id, exc, token)
        return await _fail_run(run_id, owner_id, "rejected", pause=pause)
    except ProviderResponseTooLarge:
        await _abort(token, apify_run_id)
        return await _fail_run(run_id, owner_id, OVERSIZED)

    if state.status in ("READY", "RUNNING"):
        now = utcnow()
        if started_at is not None and now - started_at >= RUN_TIMEOUT:
            await _abort(token, apify_run_id)
            return await _fail_run(run_id, owner_id, "timeout", cost_usd=state.usage_usd)
        async with get_sessionmaker()() as session:
            locked = await repo.get_run(session, run_id, for_update=True)
            if locked is None or locked.status != "running":
                return _outcome(run_id, locked)
            attempts = locked.poll_attempts + 1
            values: dict[str, Any] = {"poll_attempts": attempts}
            if state.usage_usd is not None:
                values["cost_usd"] = Decimal(str(state.usage_usd))  # last known cost
            await repo.update_run(session, run_id, **values)
            if reschedule:
                await enqueue(
                    session,
                    POLL_PROVIDER_RUN,
                    f"{POLL_PROVIDER_RUN}:{RUN_ENTITY}:{run_id}:{attempts}",
                    run_at=now + poll_delay(attempts, manual=manual),
                    provider_run_id=run_id,
                )
            await session.commit()
        return RunOutcome(run_id, "running")

    if state.status in TERMINAL_FAILURES:
        kind = state.status.lower().replace("-", "_")
        return await _fail_run(run_id, owner_id, kind, cost_usd=state.usage_usd)

    # SUCCEEDED
    if state.dataset_id is None:
        return await _fail_run(run_id, owner_id, "no_dataset", cost_usd=state.usage_usd)
    # The dataset id on a still ``running`` row marks it as being ingested (the refresh
    # status shows ``ingesting``); committed before the items are fetched.
    async with get_sessionmaker()() as session:
        locked = await repo.get_run(session, run_id, for_update=True)
        if locked is None or locked.status != "running":
            return _outcome(run_id, locked)
        if locked.dataset_id != state.dataset_id:
            await repo.update_run(session, run_id, dataset_id=state.dataset_id)
            await session.commit()
    try:
        items = await runner.fetch_items(token, state.dataset_id, limit=max_items)
    except ProviderKeyInvalid as exc:
        pause = await _pause_for(owner_id, exc, token)
        return await _fail_run(
            run_id, owner_id, "key_invalid", cost_usd=state.usage_usd, pause=pause
        )
    except ProviderRejected as exc:
        if exc.kind == "limit":
            raise ProviderUnavailable("Apify is busy (a memory or concurrency limit)") from None
        pause = await _pause_for(owner_id, exc, token)
        return await _fail_run(
            run_id, owner_id, "rejected", cost_usd=state.usage_usd, pause=pause
        )
    except ProviderResponseTooLarge:
        return await _fail_run(run_id, owner_id, OVERSIZED, cost_usd=state.usage_usd)
    items = items[:max_items]
    item_count = len(items)
    drafts, bad_items = _mapping(purpose).drafts_from_items(actor, items)
    del items  # raw provider output is never stored
    duplicates = item_count - len(drafts) - bad_items
    private = purpose != PURPOSE_JOBS
    # spec-refresh-incremental: exactly max_items back means the run may have been cut off
    # (Settings says so: for Naukri and Wellfound the next run continues with the rest, the
    # actor's state having marked only what it returned; the oldest posting date it returned
    # is kept for information).
    hit_limit = private and max_items > 0 and item_count >= max_items
    posted = [d.posted_at for d in drafts if d.posted_at is not None]
    oldest_posted = min(posted) if private and posted else None
    reasons: dict[str, int] = {}
    if private:
        # spec-personal-sources: the relevance filter, then the Student's own keys; whatever
        # they drop counts as rejected.
        if owner_id is None:
            raise RuntimeError("a personal-source run always has its Student")
        kept, rejections = personal.relevant(drafts)
        reasons = dict(rejections)
        if purpose == INDEED_SOURCE:
            # Indeed's actor has no job-type input: a Student who asked only for full-time
            # jobs is not served internships (and the other way round).
            typed = personal.for_job_types(kept, run_job_types)
            if len(typed) < len(kept):
                reasons["job_type"] = len(kept) - len(typed)
            kept = typed
        keyed = personal.private_drafts(owner_id, kept)
        bad_items += len(drafts) - len(keyed)
        drafts = keyed

    async with get_sessionmaker()() as session:
        locked = await repo.get_run(session, run_id, for_update=True)
        if locked is None or locked.status != "running":
            return _outcome(run_id, locked)
        # Held until commit: a toggle-off waits for this ingest, or this ingest sees it off.
        if private and not await repo.personal_source_enabled(
            session, owner_id, purpose, lock=True
        ):
            # Turned off while the run was out: nothing of it is kept.
            reasons[personal.SOURCE_OFF] = len(drafts)
            bad_items += len(drafts)
            drafts = []
        counts = await ingest_drafts(session, drafts, collected_by=owner_id, private=private)
        tallies = {
            "items": item_count,
            "ingested": counts.listings,
            "rejected": bad_items + counts.rejected,
            "duplicates": duplicates,
            "not_visible": counts.not_visible,
        }
        await repo.update_run(
            session,
            run_id,
            status="succeeded",
            dataset_id=state.dataset_id,
            cost_usd=Decimal(str(state.usage_usd)) if state.usage_usd is not None else None,
            finished_at=utcnow(),
            hit_limit=hit_limit,
            oldest_posted_at=oldest_posted,
            **tallies,
        )
        await record_event(
            session,
            RUN_SUCCEEDED_EVENT,
            owner_id=owner_id,
            entity_type=RUN_ENTITY,
            entity_id=run_id,
            counts={**tallies, **reasons},
        )
        await session.commit()
    return RunOutcome(run_id, "succeeded")


async def fail_exhausted_poll(run_id: uuid.UUID) -> RunOutcome:
    """The poll job's last retry failed (``POLL_RETRY`` used up): nobody will poll the run
    again, so it is aborted (best effort) and failed as ``poll_exhausted`` now instead of
    staying ``running`` (blocking "Refresh now") until the reaper. It keeps its Apify run
    id, so it still counts toward the cooldown and at its cap in the month's spend. A row no
    longer ``running`` is left alone."""
    async with get_sessionmaker()() as session:
        run = await repo.get_run(session, run_id)
        if run is None or run.status != "running":
            return _outcome(run_id, run)
        owner_id, apify_run_id = run.owner_id, run.apify_run_id
    await _abort(await _run_token(owner_id, run_id), apify_run_id)
    return await _fail_run(run_id, owner_id, POLL_EXHAUSTED, only=("running",))


async def reap_stale_runs() -> int:
    """The hourly ``listings.reap_stale_runs`` job: runs nobody will finish are failed so
    they never stay stuck. ``starting`` rows older than :data:`REAP_STARTING_AFTER` become
    ``failed``/``start_unknown``; ``running`` rows started more than ``RUN_TIMEOUT +
    REAP_RUNNING_GRACE`` ago (their poll gave up), or being ingested (a dataset id stored),
    started more than :data:`REAP_INGESTING_AFTER` ago and with no poll job queued or
    running for them (the ingest died), are aborted (best effort) and become
    ``failed``/``poll_exhausted``. An Unstop refresh row ``running`` for more than
    :data:`REAP_UNSTOP_AFTER` becomes ``failed``/``read_stalled``. Returns the number of
    rows failed."""
    now = utcnow()
    async with get_sessionmaker()() as session:
        starting = await repo.stale_runs(
            session, "starting", now - REAP_STARTING_AFTER, REAP_BATCH
        )
        running = await repo.stale_runs(
            session, "running", now - RUN_TIMEOUT - REAP_RUNNING_GRACE, REAP_BATCH
        )
        unstop = await repo.stale_runs(
            session, "running", now - REAP_UNSTOP_AFTER, REAP_BATCH, purpose=UNSTOP_SOURCE
        )
        ingesting = [
            row
            for row in await repo.ingesting_runs(session, now - REAP_INGESTING_AFTER, REAP_BATCH)
            if not await job_active(session, f"{POLL_PROVIDER_RUN}:{RUN_ENTITY}:{row[0]}")
        ]
    reaped = 0
    for run_id, owner_id, _ in starting:
        outcome = await _fail_run(run_id, owner_id, "start_unknown", only=("starting",))
        reaped += outcome.error_kind == "start_unknown"
    for run_id, owner_id, _ in unstop:
        outcome = await _fail_run(run_id, owner_id, UNSTOP_STALLED, only=("running",))
        reaped += outcome.error_kind == UNSTOP_STALLED
    stuck = {row[0]: row for row in [*running, *ingesting] if row[0] not in {u[0] for u in unstop}}
    for run_id, owner_id, apify_run_id in stuck.values():
        await _abort(await _run_token(owner_id, run_id), apify_run_id)
        outcome = await _fail_run(run_id, owner_id, POLL_EXHAUSTED, only=("running",))
        reaped += outcome.error_kind == POLL_EXHAUSTED
    return reaped


async def get_provider_run(session: AsyncSession, run_id: uuid.UUID) -> ProviderRun | None:
    """One provider run row (ids, caps, counts and cost only)."""
    return await repo.get_run(session, run_id)


# --------------------------------------------------------------------------- usage (Story 2.4)

USAGE_RUNS = 30


@dataclass(frozen=True)
class ProviderUsage:
    """What the Student sees about their collection spend: their status as it stands now,
    their caps, this UTC month's spend, and their latest runs (the rows carry ids and params
    the router never returns)."""

    status: accounts_service.ProviderStatusView
    caps: accounts_service.SpendCapsView
    month: repo.MonthSpend
    runs: list[ProviderRun]
    # The keys with their own cap and spend, and the pooled budget (spec-apify-key-pool).
    pool: keypool.Pool


async def provider_usage(session: AsyncSession, owner_id: uuid.UUID) -> ProviderUsage:
    now = utcnow()
    status = await accounts_service.get_provider_status(session, owner_id)
    caps = await accounts_service.get_spend_caps(session, owner_id)
    pool = await keypool.load_pool(session, owner_id, now, month_start=month_start(now), caps=caps)
    # The status the Student sees: the roll-up counts only while no key is usable.
    shown = status.effective(now)
    if pool.has_usable():
        shown = accounts_service.ACTIVE_PROVIDER_STATUS
    return ProviderUsage(
        status=shown,
        caps=caps,
        month=await repo.month_spend(session, month_start(now), owner_id),
        runs=await repo.latest_runs(session, owner_id, USAGE_RUNS),
        pool=pool,
    )


# --------------------------------------------------------------------------- maintenance (2.5)

MAINTENANCE_BATCH = 500
# ``source_passes`` rows older than this are deleted by the purge job.
PASS_RETENTION_DAYS = 90
EXPIRED_EVENT = "listings.expired"
PURGED_EVENT = "listings.purged"
EVICTED_EVENT = "listings.evicted"
QUOTA_ALERT_EVENT = "listings.quota_alert"
BLOCKED_EVENT = "listings.blocked"
UNBLOCKED_EVENT = "listings.unblocked"
BLOCK_ACTION = "listings.block"
UNBLOCK_ACTION = "listings.unblock"
MIB = 1024 * 1024

BLOCK_KINDS = ("listing", "url", "company")
MAX_BLOCK_VALUE_CHARS = 2048  # the listing_blocks.value CHECK
# How long block/unblock wait for ingests in flight before giving up (they hold up every
# ingest queued behind them while they wait).
BLOCK_LOCK_TIMEOUT_MS = 30_000
MAX_RELEVANCE = 100.0


async def _batches(step: Any) -> int:
    """Run ``step(session) -> int`` in its own committed transaction until it changes
    nothing; returns the total."""
    total = 0
    while True:
        async with get_sessionmaker()() as session:
            changed = await step(session)
            await session.commit()
        if changed == 0:
            return total
        total += changed


async def _record(kind: str, counts: dict[str, int]) -> None:
    async with get_sessionmaker()() as session:
        await record_event(session, kind, counts=counts)
        await session.commit()


async def expire_listings(*, batch: int = MAINTENANCE_BATCH) -> int:
    """The daily ``listings.expire`` job. Marks active Listings expired when their deadline
    is before today, or when ``linkedin`` ones were last seen more than ``LISTING_UNSEEN_DAYS``
    days ago and at least ``LISTING_UNSEEN_RUNS`` provider runs have succeeded since (without
    enough runs an idle pool never empties itself). Board Listings (ATS Sources) expire the
    same way after ``BOARD_UNSEEN_DAYS`` and ``BOARD_UNSEEN_PASSES`` succeeded passes of
    their Source, aggregator Listings after ``LISTING_UNSEEN_DAYS`` and
    ``LISTING_UNSEEN_RUNS`` succeeded passes; a failed pass never counts. Naukri and Wellfound
    Listings (incremental runs) expire by age, never for not being returned. Idempotent; counts only in the
    ``listings.expired`` event. Returns the number expired."""
    settings = get_settings()
    by_deadline = by_unseen = 0

    async def step(session: AsyncSession) -> int:
        nonlocal by_deadline, by_unseen
        deadline, unseen = await repo.expire_batch(
            session,
            unseen_days=settings.listing_unseen_days,
            unseen_runs=settings.listing_unseen_runs,
            batch=batch,
            board_unseen_days=settings.board_unseen_days,
            board_unseen_passes=settings.board_unseen_passes,
            ats_sources=ATS_SOURCES,
            # spec-personal-sources: the shared Unstop fetch keeps pass rows like an
            # aggregator.
            pass_sources=(*ATS_SOURCES, *AGGREGATOR_SOURCES, UNSTOP_SOURCE),
            # spec-refresh-incremental: they return only new jobs, so they expire by age.
            incremental_sources=APIFY_PERSONAL_SOURCES,
            personal_sources=PERSONAL_SOURCES,
            personal_max_days=personal.UNSEEN_DAYS,
            incremental_posted_days=personal.INCREMENTAL_POSTED_DAYS,
        )
        by_deadline += deadline
        by_unseen += unseen
        return deadline + unseen

    await _batches(step)
    await _record(EXPIRED_EVENT, {"deadline": by_deadline, "unseen": by_unseen})
    return by_deadline + by_unseen


async def purge_listings(*, batch: int = MAINTENANCE_BATCH) -> int:
    """The daily ``listings.purge`` job: deletes Listings expired longer than
    ``LISTING_PURGE_GRACE_DAYS`` ago, never a pinned one. Returns the number deleted."""
    grace = get_settings().listing_purge_grace_days

    async def step(session: AsyncSession) -> int:
        return await repo.purge_batch(session, grace_days=grace, batch=batch)

    purged = await _batches(step)
    async with get_sessionmaker()() as session:
        passes = await repo.purge_passes(session, older_than_days=PASS_RETENTION_DAYS)
        await session.commit()
    await _record(PURGED_EVENT, {"purged": purged, **({"passes": passes} if passes else {})})
    return purged


async def evict_listings(*, batch: int = MAINTENANCE_BATCH) -> int:
    """The daily ``listings.evict`` job: when active Listings exceed ``LISTING_POOL_CAP``,
    deletes the excess (lowest relevance, then oldest ``last_seen_at``), never a pinned
    Listing, even when the cap cannot be reached. Returns the number deleted."""
    cap = get_settings().listing_pool_cap
    async with get_sessionmaker()() as session:
        active = await repo.count_active(session)
    excess = active - cap
    removed = 0
    while removed < excess:
        async with get_sessionmaker()() as session:
            changed = await repo.evict_batch(session, batch=min(batch, excess - removed))
            await session.commit()
        if changed == 0:
            break  # only pinned or locked rows are left
        removed += changed
    await _record(EVICTED_EVENT, {"removed": removed, "active": active, "cap": cap})
    return removed


# --------------------------------------------------------------------------- levels backfill

LEVELS_BACKFILL_BATCH = 200
# The job starts no new batch after this long (or 30 s before the running drain ends).
LEVELS_BACKFILL_BUDGET_SECONDS = 60.0
LEVELS_BACKFILL_EVENT = "listings.levels_backfilled"


@dataclass
class LevelsBackfillResult:
    seen: int = 0
    updated: int = 0
    cursor: uuid.UUID | None = None
    continued: bool = False


def _row_levels(row: repo.LevelsRow) -> levels.Levels:
    """A manual Listing's own description when it has one, else its ``search_doc``
    lexemes (pool Listings never kept a description)."""
    if row.private_description:
        return levels.extract(row.title, row.private_description, job_type=row.job_type)
    return levels.extract_from_lexemes(
        row.title, levels.lexeme_text(row.lexemes), job_type=row.job_type
    )


async def backfill_levels(
    *,
    after: uuid.UUID | None = None,
    batch: int = LEVELS_BACKFILL_BATCH,
    budget: float = LEVELS_BACKFILL_BUDGET_SECONDS,
) -> LevelsBackfillResult:
    """The ``listings.backfill_levels`` job (enqueued by :func:`sweep_levels`): fills
    ``experience_min_years``, ``experience_max_years`` and ``eligible_batches`` of every
    Listing never extracted (``levels_source`` NULL), ``batch`` rows per committed
    transaction in id order, and marks each one ``lexeme`` (values or not), so neither a
    retry nor a re-run ever touches a row again, nor one an ingest has extracted meanwhile.
    Each batch publishes one ``ListingsIngested`` (System) for the pool rows it marked and
    one per owner for private manual ones, so every Student is re-scored once with the new
    values and the new Match Score algorithm. After ``budget`` seconds (or near the end of
    the running drain) it re-enqueues itself with the id cursor. Counts only in the
    ``listings.levels_backfilled`` event."""
    started = time.monotonic()
    deadline = started + budget
    left = drain_time_left()
    if left is not None:
        deadline = min(deadline, started + left - 30.0)
    result = LevelsBackfillResult(cursor=after)
    maker = get_sessionmaker()
    more = False
    while True:
        async with maker() as session:
            rows = await repo.levels_rows(session, after=result.cursor, limit=batch)
            values: list[dict[str, Any]] = []
            for row in rows:
                found = _row_levels(row)
                values.append(
                    {
                        "id": row.id,
                        "experience_min_years": found.experience_min_years,
                        "experience_max_years": found.experience_max_years,
                        "eligible_batches": list(found.eligible_batches) or None,
                    }
                )
            written = await repo.set_levels(session, values)
            pool = tuple(r.id for r in rows if r.id in written and r.visibility_owner_id is None)
            private: dict[uuid.UUID, list[uuid.UUID]] = {}
            for r in rows:
                if r.id in written and r.visibility_owner_id is not None:
                    private.setdefault(r.visibility_owner_id, []).append(r.id)
            if pool:
                await core_events.publish(
                    session, ListingsIngested(listing_ids=pool, collected_by=None)
                )
            for owner_id, ids in private.items():
                await core_events.publish(
                    session, ListingsIngested(listing_ids=tuple(ids), collected_by=owner_id)
                )
            await session.commit()
        result.seen += len(rows)
        result.updated += len(written)
        if rows:
            result.cursor = rows[-1].id
        if len(rows) < batch:
            break
        if time.monotonic() >= deadline:
            more = True
            break
    async with maker() as session:
        if more and result.cursor is not None:
            await enqueue(
                session,
                BACKFILL_LEVELS,
                f"{BACKFILL_LEVELS}:after:{result.cursor}",
                after_id=result.cursor,
            )
            result.continued = True
        await record_event(
            session,
            LEVELS_BACKFILL_EVENT,
            counts={
                "seen": result.seen,
                "updated": result.updated,
                "continued": int(result.continued),
                "ms": int((time.monotonic() - started) * 1000),
            },
        )
        await session.commit()
    return result


LEVELS_SWEEP_EVENT = "listings.levels_sweep"
LEVELS_BACKFILL_FAILED_EVENT = "listings.levels_backfill_failed"


async def sweep_levels() -> bool:
    """The hourly ``listings.levels_sweep`` job (a ``schedules`` row from migration 0023,
    first due two hours after it, so only this release ever runs it): while a Listing has
    never been extracted and no backfill is waiting or running, enqueue the
    ``listings.backfill_levels`` chain (keyed by the hour). A chain that died after its
    retries is picked up again here: unfinished rows are exactly those still unmarked.
    Returns whether it enqueued."""
    async with get_sessionmaker()() as session:
        if not await repo.has_pending_levels(session):
            return False
        if await job_active(session, f"{BACKFILL_LEVELS}:"):
            return False
        scope = utcnow().strftime("%Y%m%dT%H")
        await enqueue(session, BACKFILL_LEVELS, f"{BACKFILL_LEVELS}:system:0:{scope}")
        await record_event(session, LEVELS_SWEEP_EVENT, counts={"enqueued": 1})
        await session.commit()
    return True


async def levels_backfill_failed(*, after_id: uuid.UUID | None = None) -> None:
    """The backfill chain's last retry failed: record ``listings.levels_backfill_failed``
    (its cursor as the entity). The next :func:`sweep_levels` starts it again."""
    async with get_sessionmaker()() as session:
        await record_event(
            session,
            LEVELS_BACKFILL_FAILED_EVENT,
            entity_type="listing",
            entity_id=after_id,
            counts={"failed": 1},
        )
        await session.commit()


# --------------------------------------------------------------------------- quality backfill

QUALITY_BACKFILL_BATCH = 200
QUALITY_BACKFILL_BUDGET_SECONDS = 60.0
QUALITY_BACKFILL_EVENT = "listings.quality_backfilled"
QUALITY_SWEEP_EVENT = "listings.quality_sweep"
QUALITY_BACKFILL_FAILED_EVENT = "listings.quality_backfill_failed"


@dataclass
class QualityBackfillResult:
    seen: int = 0
    updated: int = 0
    # Rows whose job type changed (internship inferred) and rows given a fingerprint.
    retyped: int = 0
    fingerprinted: int = 0
    cursor: uuid.UUID | None = None
    continued: bool = False


def _row_quality(row: repo.QualityRow) -> dict[str, Any]:
    """The refined job type (a manual Listing keeps its own) and, for a deduping Source, the
    fingerprint recomputed with today's rules (a missing one filled in, and one whose
    location bucket moved, as Puducherry's did, corrected). None keeps the stored value."""
    key = None
    if fingerprints.precedence(row.source) is not None:
        key = fingerprints.fingerprint(row.company, row.title, row.location)
    return {
        "id": row.id,
        "job_type": jobtype.infer_for_source(row.source, row.title, row.job_type),
        "fingerprint": key,
        "senior_title": relevance_rules.senior_marker(row.title, row.company) is not None,
    }


async def backfill_quality(
    *,
    after: uuid.UUID | None = None,
    batch: int = QUALITY_BACKFILL_BATCH,
    budget: float = QUALITY_BACKFILL_BUDGET_SECONDS,
) -> QualityBackfillResult:
    """The ``listings.backfill_quality`` job (enqueued by :func:`sweep_quality`,
    spec-feed-quality): every Listing never refined (``quality_version`` NULL) gets the job
    type inferred from its title (:func:`jobtype.infer_for_source`) and, when its Source
    dedupes, its fingerprint recomputed (:func:`_row_quality`); it is then marked, so neither a retry nor a re-run
    touches it again, nor one an ingest has refined meanwhile. ``batch`` rows per committed
    transaction in id order. Each batch publishes one ``ListingsIngested`` (System) for the
    pool rows whose job type changed, and one per owner for private ones (a job-type
    Preference may change who has them as candidates). After ``budget`` seconds (or near the
    end of the running drain) it re-enqueues itself with the id cursor. Counts only in the
    ``listings.quality_backfilled`` event."""
    started = time.monotonic()
    deadline = started + budget
    left = drain_time_left()
    if left is not None:
        deadline = min(deadline, started + left - 30.0)
    result = QualityBackfillResult(cursor=after)
    maker = get_sessionmaker()
    more = False
    while True:
        async with maker() as session:
            rows = await repo.quality_rows(session, after=result.cursor, limit=batch)
            values = [_row_quality(row) for row in rows]
            written = await repo.set_quality(session, values)
            retyped = [
                row for row, value in zip(rows, values, strict=True)
                if row.id in written and value["job_type"] != row.job_type
            ]  # fmt: skip
            result.fingerprinted += sum(
                1
                for row, v in zip(rows, values, strict=True)
                if v["id"] in written
                and v["fingerprint"] is not None
                and v["fingerprint"] != row.fingerprint
            )
            pool = tuple(r.id for r in retyped if r.visibility_owner_id is None)
            private: dict[uuid.UUID, list[uuid.UUID]] = {}
            for r in retyped:
                if r.visibility_owner_id is not None:
                    private.setdefault(r.visibility_owner_id, []).append(r.id)
            if pool:
                await core_events.publish(
                    session, ListingsIngested(listing_ids=pool, collected_by=None)
                )
            for owner_id, ids in private.items():
                await core_events.publish(
                    session, ListingsIngested(listing_ids=tuple(ids), collected_by=owner_id)
                )
            await session.commit()
        result.seen += len(rows)
        result.updated += len(written)
        result.retyped += len(retyped)
        if rows:
            result.cursor = rows[-1].id
        if len(rows) < batch:
            break
        if time.monotonic() >= deadline:
            more = True
            break
    async with maker() as session:
        if more and result.cursor is not None:
            await enqueue(
                session,
                BACKFILL_QUALITY,
                f"{BACKFILL_QUALITY}:after:{result.cursor}",
                after_id=result.cursor,
            )
            result.continued = True
        await record_event(
            session,
            QUALITY_BACKFILL_EVENT,
            counts={
                "seen": result.seen,
                "updated": result.updated,
                "retyped": result.retyped,
                "fingerprinted": result.fingerprinted,
                "continued": int(result.continued),
                "ms": int((time.monotonic() - started) * 1000),
            },
        )
        await session.commit()
    return result


async def quality_pending(session: AsyncSession) -> bool:
    """Whether any Listing still waits for the quality backfill (matching's re-score sweep
    waits for it, so Students are not scored twice)."""
    return await repo.has_pending_quality(session)


async def sweep_quality() -> bool:
    """The hourly ``listings.quality_sweep`` job (a ``schedules`` row from migration 0024,
    first due two hours after it, so only this release runs it): while a Listing has never
    been refined and no backfill is waiting or running, enqueue the
    ``listings.backfill_quality`` chain (keyed by the hour). A chain that died is picked up
    again here. Returns whether it enqueued."""
    async with get_sessionmaker()() as session:
        if not await repo.has_pending_quality(session):
            return False
        if await job_active(session, f"{BACKFILL_QUALITY}:"):
            return False
        scope = utcnow().strftime("%Y%m%dT%H")
        await enqueue(session, BACKFILL_QUALITY, f"{BACKFILL_QUALITY}:system:0:{scope}")
        await record_event(session, QUALITY_SWEEP_EVENT, counts={"enqueued": 1})
        await session.commit()
    return True


async def quality_backfill_failed(*, after_id: uuid.UUID | None = None) -> None:
    """The quality chain's last retry failed: record ``listings.quality_backfill_failed``
    (its cursor as the entity). The next :func:`sweep_quality` starts it again."""
    async with get_sessionmaker()() as session:
        await record_event(
            session,
            QUALITY_BACKFILL_FAILED_EVENT,
            entity_type="listing",
            entity_id=after_id,
            counts={"failed": 1},
        )
        await session.commit()


async def check_quota() -> bool:
    """The daily ``listings.quota_check`` job: at or above ``DB_QUOTA_ALERT_PERCENT`` percent
    of ``DB_QUOTA_BYTES`` records ``listings.quota_alert`` (counts: ``used_mb``, ``quota_mb``,
    ``percent``) and logs a warning. Returns whether it alerted."""
    settings = get_settings()
    async with get_sessionmaker()() as session:
        used = await repo.database_size_bytes(session)
    quota = settings.db_quota_bytes
    if used * 100 < settings.db_quota_alert_percent * quota:
        return False
    counts = {"used_mb": used // MIB, "quota_mb": quota // MIB, "percent": used * 100 // quota}
    logger.warning("listing_quota_alert", extra=counts)
    await _record(QUOTA_ALERT_EVENT, counts)
    return True


# ---- hooks for later epics (they take the session and never commit)


async def _locked(session: AsyncSession, listing_id: uuid.UUID) -> Listing:
    listing = await repo.lock_listing(session, listing_id)
    if listing is None:
        raise NotFoundError(NOT_FOUND_DETAIL)
    return listing


async def pin(session: AsyncSession, listing_id: uuid.UUID) -> int:
    """Protect a Listing from purge and eviction (a tracker holds it). Also clears
    ``expired_at``, so it stays visible. Returns the new ``pin_count``; an unknown id raises
    :class:`NotFoundError`."""
    listing = await _locked(session, listing_id)
    count = listing.pin_count + 1
    await repo.set_pin_count(session, listing_id, count)
    return count


async def unpin(session: AsyncSession, listing_id: uuid.UUID) -> int:
    """Release one pin (never below 0); returns the new ``pin_count``."""
    listing = await _locked(session, listing_id)
    count = max(listing.pin_count - 1, 0)
    await repo.set_pin_count(session, listing_id, count)
    return count


async def set_relevance(session: AsyncSession, listing_id: uuid.UUID, relevance: float) -> None:
    """Rank a Listing for eviction (higher survives longer). ``relevance`` must be finite and
    within 0..100 (``ValueError``)."""
    if isinstance(relevance, bool) or not isinstance(relevance, int | float):
        raise ValueError("relevance must be a number")
    try:
        valid = math.isfinite(relevance) and 0 <= relevance <= MAX_RELEVANCE
    except OverflowError:  # an int too large for a float
        valid = False
    if not valid:
        raise ValueError("relevance must be finite and within 0..100")
    await _locked(session, listing_id)
    await repo.set_relevance(session, listing_id, float(relevance))


# ---- takedown


def _block_target(kind: str, value: str) -> tuple[str | None, str]:
    """``(source, normalised value)`` of a takedown; ``ValueError`` for bad input.
    ``listing`` takes ``SOURCE:SOURCE_JOB_ID``."""
    if kind not in BLOCK_KINDS:
        raise ValueError(f"kind must be one of {', '.join(BLOCK_KINDS)}")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("value must not be empty")
    if kind == "listing":
        source, _, job_id = value.partition(":")
        source, job_id = source.strip(), job_id.strip()
        if not re.fullmatch(SOURCE_ID_PATTERN, source) or not job_id:
            raise ValueError("a listing takedown looks like SOURCE:SOURCE_JOB_ID")
        if len(job_id) > MAX_BLOCK_VALUE_CHARS:
            raise ValueError(f"the listing is longer than {MAX_BLOCK_VALUE_CHARS} characters")
        return source, job_id
    if kind == "url":
        parts = urlsplit(value.strip())
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            raise ValueError("a url takedown needs an absolute http(s) URL")
        normalised = canonical_url(value)
    else:
        normalised = normalize_company(value)
    if len(normalised) > MAX_BLOCK_VALUE_CHARS:
        raise ValueError(f"the {kind} is longer than {MAX_BLOCK_VALUE_CHARS} characters")
    return None, normalised


def _same_url(stored: str, canonical: str) -> bool:
    """Whether a stored URL has this canonical form; one that cannot be parsed never does."""
    try:
        return canonical_url(stored) == canonical
    except ValueError:
        return False


async def _blocked_listing_ids(
    session: AsyncSession, kind: str, source: str | None, value: str
) -> list[uuid.UUID]:
    """The Listings a takedown deletes now. A URL or company takedown never sweeps a
    Student's private manual Listing (Story 4.3: never distributed); the block still refuses
    new manual adds."""
    if kind == "listing":
        assert source is not None
        return await repo.listing_ids_by_source_job(session, source, value)
    if kind == "url":
        return [
            i
            for i, url in await repo.listing_ids_and_urls(session)
            if _same_url(url, value)
        ]
    return [
        i
        for i, company in await repo.listing_ids_and_companies(session)
        if normalize_company(company) == value
    ]


class TakedownBusyError(ValueError):
    """A takedown could not get its lock in time: an ingest is in flight. Nothing was
    changed; the session must be rolled back. Retry."""


async def _lock_for_takedown(session: AsyncSession) -> None:
    try:
        await repo.lock_blocks(session, exclusive=True, timeout_ms=BLOCK_LOCK_TIMEOUT_MS)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":  # lock_not_available
            raise TakedownBusyError("an ingest is in flight; nothing changed, retry") from None
        raise


async def block(
    session: AsyncSession, kind: str, value: str, *, actor_id: uuid.UUID | None = None
) -> int:
    """Take down a Listing (``SOURCE:ID``), a URL or a company: records the block (so a
    matching draft is never ingested again), deletes every matching Listing now (pinned ones
    too: a takedown wins) and writes an ``admin_audit`` row (``listings.block``; ``actor_id``
    None is the CLI) and a counts-only ``listings.blocked`` event. Blocking twice is safe.
    Returns the number of Listings deleted. Does not commit."""
    source, normalised = _block_target(kind, value)
    await _lock_for_takedown(session)
    created = await repo.insert_block(session, kind, source, normalised)
    removed = await repo.delete_listings(
        session, await _blocked_listing_ids(session, kind, source, normalised)
    )
    await record_audit(session, BLOCK_ACTION, actor_id=actor_id, target_account_id=None)
    await record_event(session, BLOCKED_EVENT, counts={"removed": removed, "created": int(created)})
    return removed


async def unblock(
    session: AsyncSession, kind: str, value: str, *, actor_id: uuid.UUID | None = None
) -> bool:
    """Lift a takedown (later ingests succeed again; deleted Listings are not restored).
    Writes an ``admin_audit`` row (``listings.unblock``) when there was one; an unknown
    block is a no-op returning False. Does not commit."""
    source, normalised = _block_target(kind, value)
    await _lock_for_takedown(session)
    if not await repo.delete_block(session, kind, source, normalised):
        return False
    await record_audit(session, UNBLOCK_ACTION, actor_id=actor_id, target_account_id=None)
    await record_event(session, UNBLOCKED_EVENT, counts={"unblocked": 1})
    return True


# --------------------------------------------------------------------------- scheduling


def collect_key(owner_id: uuid.UUID, day: date) -> str:
    """The ``listings.collect`` job key for ``owner_id`` on the Student's local ``day``."""
    return f"{COLLECT}:student:{owner_id}:{day.isoformat()}"


# How long a daily run refused ``in_progress`` waits before it checks again.
DAILY_IN_PROGRESS_RETRY = timedelta(minutes=30)


async def collect_for_owner(owner_id: uuid.UUID, day: date | None = None) -> RunOutcome | None:
    """The ``listings.collect`` job: one run scoped to the owner's Preferences, at most one
    per local day (``run_key`` ``collect:<owner>:<local_date>``, the day in the Student's
    time zone, or ``day`` for a deferred run). Without role titles it records
    ``listings.collect_skipped`` (``no_preferences``) and returns None.

    While another run is in flight, or within :data:`REFRESH_COOLDOWN` of the last one (e.g.
    a "Refresh now"), the day's run is ``refused`` (``in_progress`` / ``cooldown``) and the
    job is deferred, with the same ``day``, to when the gate opens: the cooldown's end, or
    :data:`DAILY_IN_PROGRESS_RETRY` while a run is in flight. Each check reuses the day's one
    row (same run key), so a deferral never adds rows; the job key is the day's
    ``collect_key``, so a duplicate deferral is dropped while one is pending."""
    async with get_sessionmaker()() as session:
        prefs = await profile_service.get_preferences(session, owner_id)
        if prefs is None or not prefs.role_titles:
            await record_event(
                session, SKIPPED_EVENT, owner_id=owner_id, counts={"no_preferences": 1}
            )
            await session.commit()
            return None
        params = {
            "role_titles": list(prefs.role_titles),
            "locations": list(prefs.locations),
            "job_types": list(prefs.job_types),
        }
        if day is None:
            day = local_day(prefs.timezone)
    outcome = await start_provider_run(
        owner_id, PURPOSE_JOBS, params, run_key=f"collect:{owner_id}:{day.isoformat()}"
    )
    if outcome.status == "refused" and outcome.error_kind in GATE_REFUSALS:
        now = utcnow()
        if outcome.error_kind == COOLDOWN and outcome.next_allowed_at is not None:
            run_at = max(outcome.next_allowed_at, now)
        else:
            run_at = now + DAILY_IN_PROGRESS_RETRY
        async with get_sessionmaker()() as session:
            await enqueue(
                session,
                COLLECT,
                collect_key(owner_id, day),
                run_at=run_at,
                owner_id=owner_id,
                day=day.toordinal(),
            )
            await session.commit()
    return outcome


def _batch_key(run_key: str) -> str:
    """``refresh:<owner>:<id>`` of a "Refresh now" click, from any of its runs' keys."""
    return ":".join(run_key.split(":")[:3])


def _source_key(batch_key: str, purpose: str) -> str:
    """A click's run key for one source: LinkedIn's is the batch key itself."""
    return batch_key if purpose == PURPOSE_JOBS else f"{batch_key}:{purpose}"


def _refusal_reason(error: Exception) -> str:
    return getattr(error, "reason", None) or COOLDOWN


async def _refresh_scope(
    session: AsyncSession, owner_id: uuid.UUID
) -> tuple[dict[str, Any], dict[str, bool]]:
    """The owner's Preferences as run params, and their personal-source toggles."""
    prefs = await profile_service.get_preferences(session, owner_id)
    params = {
        "role_titles": list(prefs.role_titles) if prefs is not None else [],
        "locations": list(prefs.locations) if prefs is not None else [],
        "job_types": list(prefs.job_types) if prefs is not None else [],
        "max_experience_years": prefs.experience_max_years if prefs is not None else None,
    }
    return params, await repo.personal_sources(session, owner_id)


def refresh_sources(toggles: dict[str, bool]) -> list[str]:
    """What one "Refresh now" click covers, in the order it is started (and funded when the
    month's budget cannot cover all of it): LinkedIn, then each Apify source the Student has
    on (Naukri, Wellfound), then Unstop. A source the Student has off is never in it."""
    return [
        PURPOSE_JOBS,
        *(s for s in APIFY_PERSONAL_SOURCES if toggles.get(s)),
        *([UNSTOP_SOURCE] if toggles.get(UNSTOP_SOURCE) else []),
    ]


async def refresh_for_owner(owner_id: uuid.UUID) -> RunOutcome:
    """"Refresh now": one click starts, NOW, a run for LinkedIn (scoped to the Preferences,
    through :func:`start_provider_run`: the same checks, caps, poll, ingest and scoring as the
    daily run) and one for each personal source the Student has on: Naukri and Wellfound
    through the same path on their own key (each with its own cooldown, in-flight check, cost
    cap and incremental window), and Unstop through a job that reads its public search for
    them (free). Every source is started under the owner's spend lock, in that order, so what
    does not fit the monthly cap is skipped, never run over it.

    A source that cannot start (cooldown, a run in flight, the cap, a missing key...) is
    skipped without failing the click: when at least one source started, each skipped one is
    stored as a ``refused`` row under the click's keys (:func:`_record_skips`), so the status
    shows why. When nothing can start the click is refused exactly as the LinkedIn-only click
    always was: ``RefreshRefusedError`` (409: in flight, or a refusal such as ``no_key``) or
    ``RefreshCooldownError`` (429), LinkedIn's reason first, nothing written. Returns the first
    run that started."""
    async with get_sessionmaker()() as session:
        params, toggles = await _refresh_scope(session, owner_id)
    # A new key per click. Two tabs pressing at once can therefore split one batch across two
    # keys (LinkedIn's gate refuses the second, and a source it starts under the second key shows
    # as that click's): cosmetic only, as the status reads the latest key. Reusing the batch in
    # flight would make a second click an idempotent no-op returning 202 instead of the
    # refusal the button always gave.
    batch = refresh_key(owner_id)
    started: list[RunOutcome] = []
    skipped: list[tuple[str, Exception]] = []
    for purpose in refresh_sources(toggles):
        try:
            if purpose == UNSTOP_SOURCE:
                outcome = await start_unstop_refresh(owner_id, _source_key(batch, purpose))
            else:
                run_params = (
                    {k: v for k, v in params.items() if k != "max_experience_years"}
                    if purpose == PURPOSE_JOBS
                    else params
                )
                outcome = await start_provider_run(
                    owner_id,
                    purpose,
                    run_params,
                    run_key=_source_key(batch, purpose),
                    manual=True,
                )
        except (RefreshRefusedError, RefreshCooldownError) as exc:
            skipped.append((purpose, exc))
        except Exception as exc:
            # An unexpected failure of one source never undoes the ones already started (a
            # 500 here would hide a LinkedIn run that is already paying): it is logged and
            # shown as that source's failure, and the rest go on. With nothing started yet it
            # is the old error (below).
            logger.exception(
                "refresh_source_crashed", extra={"source": purpose, "exc_type": type(exc).__name__}
            )
            skipped.append((purpose, _Crashed(exc)))
        else:
            started.append(outcome)
    if not started:
        # LinkedIn's reason first; nothing was written. A cooldown (429) says when the
        # EARLIEST source may run again, not LinkedIn's much longer wait.
        first = skipped[0][1]
        if isinstance(first, RefreshCooldownError):
            first = min(
                (e for _, e in skipped if isinstance(e, RefreshCooldownError)),
                key=lambda e: e.retry_after,
            )
        raise first.original if isinstance(first, _Crashed) else first
    if skipped:
        await _record_skips(owner_id, batch, params, skipped)
    return started[0]


class _Crashed(Exception):
    """A source whose start raised something unexpected (``original``), kept with the skips
    so it is stored as a ``failed`` row, not a refusal."""

    def __init__(self, original: Exception) -> None:
        super().__init__(type(original).__name__)
        self.original = original


async def _record_skips(
    owner_id: uuid.UUID,
    batch: str,
    params: dict[str, Any],
    skipped: list[tuple[str, Exception]],
) -> None:
    """Store each source a click skipped as a ``refused`` row under the click's keys (never a
    run: it counts toward no cooldown and no spend, and Settings leaves it out). A source whose
    start crashed is stored as a ``failed`` row (``start_error``, no Apify run: it counts toward
    nothing either)."""
    settings = get_settings()
    scope = _clean_params(params)
    async with get_sessionmaker()() as session:
        for purpose, error in skipped:
            if purpose == PURPOSE_JOBS:
                limit = settings.collect_max_items
                charge = Decimal(str(settings.collect_max_charge_usd))
                estimate = estimate_usd(limit)
            else:
                spec = personal.spec(purpose)
                limit, charge, estimate = (
                    spec.max_items,
                    spec.max_charge_usd,
                    spec.estimated_run_usd,
                )
            key = _source_key(batch, purpose)
            crashed = isinstance(error, _Crashed)
            if crashed and await repo.get_run_by_key(session, key) is not None:
                continue  # its row was made before the failure: the reaper ends it
            reason = START_ERROR if crashed else _refusal_reason(error)
            run = await repo.insert_run(
                session,
                owner_id=owner_id,
                purpose=purpose,
                run_key=key,
                status="failed" if crashed else "refused",
                error_kind=reason,
                params=scope,
                max_items=limit,
                # The check wants a positive cap; the free Unstop read has none (0028).
                max_charge_usd=charge,
                estimated_cost_usd=estimate,
                finished_at=utcnow(),
            )
            await record_event(
                session,
                RUN_REFUSED_EVENT,
                owner_id=owner_id,
                entity_type=RUN_ENTITY,
                entity_id=run.id,
                counts={reason: 1},
            )
        await session.commit()


async def fail_run(run_id: uuid.UUID, owner_id: uuid.UUID, error_kind: str) -> RunOutcome:
    """Fail an in-flight run row (the Unstop refresh job's way out)."""
    return await _fail_run(run_id, owner_id, error_kind)


async def _unstop_gate(
    session: AsyncSession, owner_id: uuid.UUID, *, now: datetime
) -> Gate:
    """Whether the Student's own Unstop read may start: Unstop on, none in flight, and the
    Student not served (by a run of this kind or the shared read) within its cooldown."""
    cooldown = refresh_cooldown(UNSTOP_SOURCE, manual=True)
    active = await repo.active_run(session, owner_id, now - STARTING_CRASHED_AFTER, UNSTOP_SOURCE)
    last = await repo.last_run_start(session, owner_id, now - cooldown, UNSTOP_SOURCE)
    served = await repo.served_at(session, owner_id, UNSTOP_SOURCE)
    if served is not None and served < now - cooldown:
        served = None
    recent = max((t for t in (last, served) if t is not None), default=None)
    next_allowed = recent + cooldown if recent is not None else None
    if active is not None:
        return Gate(IN_PROGRESS, active.id, next_allowed)
    if not await repo.personal_source_enabled(session, owner_id, UNSTOP_SOURCE):
        return Gate(personal.SOURCE_OFF)
    # The admin kill switch (``sources.enabled``), as for every other source.
    source = await repo.get_source(session, UNSTOP_SOURCE)
    if source is None or not source.enabled:
        return Gate("source_disabled", None, next_allowed)
    if next_allowed is not None:
        return Gate(COOLDOWN, None, next_allowed)
    return Gate(None)


async def start_unstop_refresh(owner_id: uuid.UUID, run_key: str) -> RunOutcome:
    """The Unstop part of "Refresh now": a ``starting`` row (purpose ``unstop``, no Apify run,
    no charge) and a ``listings.refresh_unstop`` job to read the site for this Student.
    Raises ``RefreshRefusedError`` / ``RefreshCooldownError`` (nothing written) like a run."""
    async with get_sessionmaker()() as session:
        await repo.lock_run_key(session, run_key)
        await repo.lock_spend(session, f"owner:{owner_id}")
        existing = await repo.get_run_by_key(session, run_key)
        if existing is not None:
            return _outcome(existing.id, existing)
        gate = await _unstop_gate(session, owner_id, now=utcnow())
        if gate.reason is not None:
            raise _refresh_error(gate)
        spec = personal.spec(UNSTOP_SOURCE)
        run = await repo.insert_run(
            session,
            owner_id=owner_id,
            purpose=UNSTOP_SOURCE,
            run_key=run_key,
            status="starting",
            params={},
            max_items=spec.max_items,
            max_charge_usd=Decimal("0"),
            estimated_cost_usd=Decimal("0"),
        )
        await enqueue(
            session,
            REFRESH_UNSTOP,
            f"{REFRESH_UNSTOP}:{RUN_ENTITY}:{run.id}",
            owner_id=owner_id,
            provider_run_id=run.id,
        )
        await record_event(
            session,
            RUN_STARTED_EVENT,
            owner_id=owner_id,
            entity_type=RUN_ENTITY,
            entity_id=run.id,
        )
        await session.commit()
    return RunOutcome(run.id, "starting")


RefreshState = str  # none | queued | running | ingesting | succeeded | failed | refused


def _crashed_start(run: ProviderRun, now: datetime) -> bool:
    """A ``starting`` row older than :data:`STARTING_CRASHED_AFTER`: its start crashed (the
    reaper or the next call with its key fails it as ``start_unknown``)."""
    return run.status == "starting" and now - run.created_at >= STARTING_CRASHED_AFTER


def refresh_state(run: ProviderRun | None, now: datetime | None = None) -> RefreshState:
    """A run as the refresh status shows it: ``starting`` is ``queued`` (``failed`` once
    older than :data:`STARTING_CRASHED_AFTER`: not in flight any more); ``running`` with a
    dataset id is ``ingesting`` (see :func:`poll_provider_run`)."""
    if run is None:
        return "none"
    if run.status == "starting":
        return "failed" if _crashed_start(run, now or utcnow()) else "queued"
    if run.status == "running":
        return "ingesting" if run.dataset_id is not None else "running"
    return run.status


def refresh_reason(run: ProviderRun | None, now: datetime | None = None) -> str | None:
    """The status ``reason``: the row's ``error_kind``, or ``start_unknown`` for a crashed
    start not yet failed by the reaper."""
    if run is None:
        return None
    if _crashed_start(run, now or utcnow()):
        return "start_unknown"
    return run.error_kind


IN_FLIGHT_STATES = ("queued", "running", "ingesting")


def aggregate_state(states: list[RefreshState]) -> RefreshState:
    """One state for a click's runs: any run in flight is the click's (``running`` before
    ``ingesting`` before ``queued``); otherwise ``succeeded`` if any source did (the lines say
    which did not), else ``failed`` if any failed, else the first (all refused). One run is
    its own state, as before."""
    if len(states) <= 1:
        return states[0] if states else "none"
    live = [s for s in states if s in IN_FLIGHT_STATES]
    if live:
        return next(s for s in ("running", "ingesting", "queued") if s in live)
    for wanted in ("succeeded", "failed"):
        if wanted in states:
            return wanted
    return states[0]


@dataclass(frozen=True)
class SourceLine:
    """One source of the latest click as the status shows it: ``state`` is one of
    :data:`IN_FLIGHT_STATES`, ``succeeded``, ``failed``, ``skipped`` (``reason`` says why) or
    ``waiting`` (not started yet). ``ran_at`` is when a skipped source last ran."""

    source: str
    label: str
    state: str
    found: int | None = None
    added: int | None = None
    reason: str | None = None
    ran_at: datetime | None = None
    next_allowed_at: datetime | None = None
    # The key the source ran on (None for Unstop, a skipped source or a removed key).
    key_label: str | None = None


@dataclass(frozen=True)
class PlanLine:
    """What a click would do with one source: ``usd`` is what it adds (LinkedIn's estimate; a
    personal Apify source's worst case, ``up_to``), ``will_run`` whether it would start now and,
    if not, ``reason`` (``cooldown``, ``in_progress``, ``monthly_cap``...) with when it last ran
    and when it may run again."""

    source: str
    label: str
    usd: Decimal
    up_to: bool
    will_run: bool
    reason: str | None = None
    ran_at: datetime | None = None
    next_allowed_at: datetime | None = None
    # The key it would run on (spec-apify-key-pool); None when it would not run, and Unstop.
    key_id: uuid.UUID | None = None
    key_label: str | None = None


@dataclass(frozen=True)
class RefreshStatus:
    """The latest click (or, with no click, the latest LinkedIn run) and whether "Refresh now"
    may start. ``run`` is its first run (LinkedIn's when it ran) and ``runs`` all of them;
    ``blocking_reason`` is None when any source may start, else LinkedIn's reason (``in_progress``,
    a provider-run refusal code or ``cooldown``). ``plan`` says what a click would do now,
    ``total_usd`` what it would add, ``budget_left_usd`` what the month's cap leaves."""

    run: ProviderRun | None
    runs: list[ProviderRun]
    blocking_reason: str | None
    next_allowed_at: datetime | None
    plan: list[PlanLine]
    total_usd: Decimal
    budget_left_usd: Decimal
    lines: list[SourceLine]
    usable_keys: int = 0


@dataclass(frozen=True)
class RefreshSummary:
    """The headline of a status: the click's runs as one (see :func:`aggregate_state`)."""

    state: RefreshState
    trigger: str | None
    run_id: uuid.UUID | None
    started_at: datetime | None
    finished_at: datetime | None
    found: int | None
    added: int | None
    reason: str | None


def summarise(runs: list[ProviderRun], now: datetime | None = None) -> RefreshSummary:
    """One run is described exactly as before; several (a click covering more than one source)
    are one headline: the aggregate state, the click's start, the last end (none while any is
    in flight), the sums of what was found and added, and, for a failed click, the first
    failure's reason."""
    now = now or utcnow()
    if not runs:
        return RefreshSummary("none", None, None, None, None, None, None, None)
    states = [refresh_state(r, now) for r in runs]
    state = aggregate_state(states)
    real = [r for r in runs if r.status != "refused"] or runs
    manual = any(is_manual(r.run_key) for r in runs)
    live = state in IN_FLIGHT_STATES

    def total(values: list[int | None]) -> int | None:
        known = [v for v in values if v is not None]
        return sum(known) if known else None

    reason = None
    if len(runs) == 1:
        reason = refresh_reason(runs[0], now)
    elif state in ("failed", "refused"):
        reason = next(
            (
                refresh_reason(r, now)
                for r, st in zip(runs, states, strict=True)
                if st == state
            ),
            None,
        )
    finished = [r.finished_at for r in real if r.finished_at is not None]
    return RefreshSummary(
        state=state,
        trigger="manual" if manual else "scheduled",
        run_id=real[0].id,
        started_at=min(r.created_at for r in real),
        finished_at=None if live or not finished else max(finished),
        found=total([r.items for r in real]),
        added=total([r.ingested for r in real]),
        reason=reason,
    )


def _label(purpose: str) -> str:
    return "LinkedIn" if purpose == PURPOSE_JOBS else personal.spec(purpose).label


async def _refresh_group(session: AsyncSession, owner_id: uuid.UUID) -> list[ProviderRun]:
    """The runs the status describes: the latest click's (its skipped sources included) while
    it is the newest thing or still in flight, otherwise the latest LinkedIn run alone
    (refusals that only deferred to another run left out)."""
    latest = await repo.latest_shown_run(session, owner_id, GATE_REFUSALS, PURPOSE_JOBS)
    manual = await repo.latest_manual_run(session, owner_id)
    if manual is not None:
        batch = await repo.batch_runs(session, owner_id, _batch_key(manual.run_key))
        now = utcnow()
        live = any(refresh_state(r, now) in IN_FLIGHT_STATES for r in batch)
        if latest is None or manual.created_at >= latest.created_at or live:
            return batch
    return [latest] if latest is not None else []


_RANK = {
    PURPOSE_JOBS: 0,
    NAUKRI_SOURCE: 1,
    WELLFOUND_SOURCE: 2,
    INDEED_SOURCE: 3,
    UNSTOP_SOURCE: 4,
}


async def _waiting_sources(
    session: AsyncSession,
    owner_id: uuid.UUID,
    runs: list[ProviderRun],
    toggles: dict[str, bool],
    now: datetime,
) -> list[str]:
    """The sources a click in flight has not started yet, read from the click itself: only
    those AFTER the last source it has a row for (the click goes in order), that the Student
    has on and had turned on before the click began (a toggle flipped since is not part of it)."""
    if not runs or not any(refresh_state(r, now) in IN_FLIGHT_STATES for r in runs):
        return [r.purpose for r in runs]
    began = min(r.created_at for r in runs)
    last = max(_RANK.get(r.purpose, 0) for r in runs)
    waiting = []
    for purpose in refresh_sources(toggles):
        if _RANK[purpose] <= last:
            continue
        since = await repo.personal_enabled_since(session, owner_id, purpose)
        if since is None or since <= began:
            waiting.append(purpose)
    return [*(r.purpose for r in runs), *waiting]


def _order(runs: list[ProviderRun]) -> list[ProviderRun]:
    return sorted(runs, key=lambda r: (_RANK.get(r.purpose, 9), r.created_at))


def _lines(
    runs: list[ProviderRun],
    included: list[str],
    now: datetime,
    labels: Mapping[uuid.UUID, str] | None = None,
) -> list[SourceLine]:
    lines: list[SourceLine] = []
    by_purpose = {r.purpose: r for r in runs}
    live = any(refresh_state(r, now) in IN_FLIGHT_STATES for r in runs)
    for purpose in (*included, *(p for p in by_purpose if p not in included)):
        run = by_purpose.get(purpose)
        if run is None:
            # Not started (yet): only meaningful while the click is still going.
            if live:
                lines.append(SourceLine(_source_of(purpose), _label(purpose), "waiting"))
            continue
        state = refresh_state(run, now)
        refused = state == "refused"
        lines.append(
            SourceLine(
                source=_source_of(purpose),
                label=_label(purpose),
                state="skipped" if refused else state,
                found=run.items,
                added=run.ingested,
                reason=refresh_reason(run, now) if state in ("failed", "refused") else None,
                key_label=(labels or {}).get(run.key_id) if run.key_id is not None else None,
            )
        )
    return lines


async def _refresh_plan(
    session: AsyncSession,
    owner_id: uuid.UUID,
    params: dict[str, Any],
    toggles: dict[str, bool],
    caps: accounts_service.SpendCapsView,
    now: datetime,
) -> list[PlanLine]:
    """What a click would do now, source by source, read-only: the same checks as the start
    (:func:`_gate`, :func:`_unstop_gate`), with what the sources before it would reserve
    already counted against the monthly cap (so a source that would not fit says
    ``monthly_cap``)."""
    settings = get_settings()
    actors = settings.apify_actors
    plan: list[PlanLine] = []
    # What the sources before this one would take, per key: each source is checked against
    # the key it would really pick, so the monthly budget is per key (spec-apify-key-pool).
    reserved: dict[uuid.UUID, Decimal] = {}
    for purpose in refresh_sources(toggles):
        label = _label(purpose)
        if purpose == UNSTOP_SOURCE:
            gate = await _unstop_gate(session, owner_id, now=now)
            usd, up_to = Decimal("0"), False
        else:
            jobs = purpose == PURPOSE_JOBS
            if jobs:
                actor = actors[0] if actors else None
                estimate = usd = estimate_usd(settings.collect_max_items)
                charge = caps.per_run_usd
                scope = _clean_params(
                    {k: v for k, v in params.items() if k != "max_experience_years"}
                )
            else:
                spec = personal.spec(purpose)
                try:
                    actor = get_personal_source(purpose).actor
                except RuntimeError:
                    actor = None
                estimate = spec.estimated_run_usd
                charge = min(caps.per_run_usd, spec.max_charge_usd)
                usd = charge
                scope = _clean_params(params)
            gate = await _gate(
                session,
                owner_id,
                actor,
                scope,
                estimate=estimate,
                charge=charge,
                caps=caps,
                lock_platform=False,
                purpose=purpose,
                manual=True,
                reserved=reserved,
            )
            up_to = not jobs
            if gate.reason is None and gate.key is not None:
                reserved[gate.key.id] = reserved.get(gate.key.id, Decimal("0")) + charge
        will_run = gate.reason is None
        ran_at = (
            gate.next_allowed_at - refresh_cooldown(purpose, manual=True)
            if gate.next_allowed_at is not None
            else None
        )
        plan.append(
            PlanLine(
                source=_source_of(purpose),
                label=label,
                usd=usd,
                up_to=up_to,
                will_run=will_run,
                reason=gate.reason,
                ran_at=ran_at,
                next_allowed_at=gate.next_allowed_at,
                key_id=gate.key.id if will_run and gate.key is not None else None,
                key_label=gate.key.key.label if will_run and gate.key is not None else None,
            )
        )
    return plan


def _earliest_unlock(plan: list[PlanLine]) -> datetime | None:
    """When "Refresh now" may next start something: with a source that can run now, LinkedIn's
    own cooldown end (as before); with none, the earliest end of any source's cooldown
    (LinkedIn's own when none is cooling)."""
    if any(p.will_run for p in plan):
        return plan[0].next_allowed_at
    return min(
        (p.next_allowed_at for p in plan if p.reason == COOLDOWN and p.next_allowed_at is not None),
        default=plan[0].next_allowed_at,
    )


async def refresh_status(session: AsyncSession, owner_id: uuid.UUID) -> RefreshStatus:
    """Read-only: the same checks as :func:`refresh_for_owner` without starting anything (or
    taking the platform lock, so a ``platform_cap`` can be missed until the POST)."""
    now = utcnow()
    params, toggles = await _refresh_scope(session, owner_id)
    caps = await accounts_service.get_spend_caps(session, owner_id)
    plan = await _refresh_plan(session, owner_id, params, toggles, caps, now)
    pool = await keypool.load_pool(session, owner_id, now, month_start=month_start(now), caps=caps)
    runs = _order(await _refresh_group(session, owner_id))
    first = next((r for r in runs if r.status != "refused"), runs[0] if runs else None)
    # May the click start? When any source can; else LinkedIn's reason (the click's refusal).
    blocking = None if any(p.will_run for p in plan) else plan[0].reason
    labels = {k.id: k.key.label for k in pool.keys}
    lines = _lines(
        runs, await _waiting_sources(session, owner_id, runs, toggles, now), now, labels
    )
    # A skipped source says when it last ran and when it may again (as the plan reads it now).
    waiting = {p.source: p for p in plan if p.reason in (COOLDOWN, IN_PROGRESS)}
    lines = [
        replace(line, ran_at=waiting[line.source].ran_at, next_allowed_at=waiting[line.source].next_allowed_at)
        if line.state == "skipped" and line.source in waiting
        else line
        for line in lines
    ]
    return RefreshStatus(
        run=first,
        runs=runs,
        blocking_reason=blocking,
        next_allowed_at=_earliest_unlock(plan),
        plan=plan,
        total_usd=sum((p.usd for p in plan if p.will_run), Decimal("0")),
        budget_left_usd=pool.budget_left,
        lines=lines,
        usable_keys=len(pool.usable),
    )


KEY_IN_USE_MESSAGE = (
    "A collection is running on this key. Remove it once the run has finished."
)


async def on_provider_key_removing(session: AsyncSession, event: ProviderKeyRemoving) -> None:
    """``ProviderKeyRemoving`` subscriber (spec-apify-key-pool): a key may not be removed while
    a run is starting or running on it (the run would lose its token and its cost would be
    counted against no key). Taken under the owner's spend lock, which every start and fallback
    holds too, so a run cannot begin on the key between this check and the removal."""
    await repo.lock_spend(session, f"owner:{event.owner_id}")
    if await repo.key_run_in_flight(session, event.key_id, utcnow() - STARTING_CRASHED_AFTER):
        raise ConflictError(KEY_IN_USE_MESSAGE, extra={"reason": "key_in_use"})


async def on_provider_key_changed(session: AsyncSession, event: ProviderKeyChanged) -> None:
    """``ProviderKeyChanged`` subscriber: a saved key creates the owner's daily
    ``listings.collect`` schedule, or resumes a paused one, with the next run at
    ``COLLECT_LOCAL_HOUR``:00 in the Student's time zone (an active schedule keeps its next
    run), and enqueues today's first collection, in the saving transaction. Resuming is
    safe: every start re-checks consent and ``provider_status``. A deleted key is handled
    by ``accounts`` (schedules paused)."""
    if event.removed:
        return
    settings = get_settings()
    prefs = await profile_service.get_preferences(session, event.owner_id)
    tz = prefs.timezone if prefs is not None else None
    await upsert_owner_schedule(
        session,
        COLLECT,
        event.owner_id,
        interval=timedelta(hours=settings.collect_interval_hours),
        next_run_at=next_local_time(tz, settings.collect_local_hour),
    )
    await enqueue(
        session, COLLECT, collect_key(event.owner_id, local_day(tz)), owner_id=event.owner_id
    )


# --------------------------------------------------------------------------- manual Listings (4.3)

MAX_MANUAL_DESCRIPTION_CHARS = 4000
# The earliest deadline accepted (a guard against typos such as year 0026).
MIN_MANUAL_DEADLINE = date(2000, 1, 1)
MANUAL_BLOCKED = "This job can't be added."
TITLE_REQUIRED = "Enter a title or a link to the job."
INVALID_LINK = "Enter a full link starting with http:// or https://."
MANUAL_LIMIT = "You've reached the limit of {limit} added jobs. Delete some to add more."
DERIVED_TITLE_PREFIX = "Job at "

# ListingDraft field -> request body field.
_MANUAL_FIELDS = {
    "url": "url",
    "title": "title",
    "company_raw": "company",
    "location_raw": "location",
    "job_type": "job_type",
    "deadline": "deadline",
    "description": "description",
}


def raw_host(url: str) -> str:
    """The host of an http(s) link exactly as written, lower-cased: the authority after
    ``scheme://`` up to ``/``, ``?`` or ``#``, without userinfo or ``:port`` (an IPv6 host keeps
    its brackets). No IDNA or other normalisation, so it reads as the Student typed it.
    ``web/src/lib/manual-listing.ts`` (``linkHost``) mirrors this."""
    rest = url.strip().split("://", 1)[-1]
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0].rpartition("@")[2]
    if authority.startswith("[") and "]" in authority:
        host = authority[: authority.index("]") + 1]
    else:
        host = authority.split(":", 1)[0]
    return host.lower()


def derived_title(url: str) -> str:
    """The title of a job added by link only: ``Job at <host>`` (:func:`raw_host`)."""
    return f"{DERIVED_TITLE_PREFIX}{raw_host(url)}"


def _field_error(field: str, msg: str) -> InvalidInputError:
    return InvalidInputError(["body", field], msg)


def _clean(value: str | None) -> str:
    return value.strip() if value is not None else ""


def _manual_draft(
    *,
    url: str | None,
    title: str | None,
    company: str | None,
    location: str | None,
    job_type: JobType | None,
    deadline: date | None,
    description: str | None,
) -> ListingDraft:
    """The validated ``manual`` draft of a job a Student adds (a 422 naming the field
    otherwise). Its ``source_job_id`` is a new UUID7: one Listing per add."""
    link = _clean(url) or None
    if link is not None and len(link) > MAX_URL_CHARS:
        raise _field_error("url", f"The link must be {MAX_URL_CHARS} characters or fewer.")
    name = _clean(title)
    if len(name) > MAX_TITLE_CHARS:
        raise _field_error("title", f"The title must be {MAX_TITLE_CHARS} characters or fewer.")
    if len(_clean(company)) > MAX_COMPANY_CHARS:
        raise _field_error(
            "company", f"The company must be {MAX_COMPANY_CHARS} characters or fewer."
        )
    if len(_clean(location)) > MAX_LOCATION_CHARS:
        raise _field_error(
            "location", f"The location must be {MAX_LOCATION_CHARS} characters or fewer."
        )
    if deadline is not None and deadline < MIN_MANUAL_DEADLINE:
        raise _field_error("deadline", "The deadline cannot be before 1 Jan 2000.")
    # Code points (Python ``len``), as the web counter counts them.
    text = _clean(description)
    if len(text) > MAX_MANUAL_DESCRIPTION_CHARS:
        raise _field_error(
            "description",
            f"The description must be {MAX_MANUAL_DESCRIPTION_CHARS} characters or fewer.",
        )
    if not name and link is None:
        raise _field_error("title", TITLE_REQUIRED)
    try:
        if not name:
            assert link is not None
            # Check the link first, so a bad one is reported on ``url``, not on the title.
            ListingDraft(source=MANUAL_SOURCE, source_job_id="check", url=link, title="check")
            name = derived_title(link)[:MAX_TITLE_CHARS]
        return ListingDraft(
            source=MANUAL_SOURCE,
            source_job_id=str(uuid.uuid7()),
            url=link,
            title=name,
            company_raw=_clean(company),
            location_raw=_clean(location),
            job_type=job_type,
            deadline=deadline,
            description=text,
        )
    except ValidationError as exc:
        # Never the input itself: it may be the description.
        error = exc.errors(include_input=False, include_url=False, include_context=False)[0]
        loc = error.get("loc") or ()
        field = _MANUAL_FIELDS.get(str(loc[0]) if loc else "", "url")
        if field == "url":
            raise _field_error("url", INVALID_LINK) from None
        raise _field_error(field, str(error.get("msg") or "This value is not valid.")) from None


async def _existing_manual(
    session: AsyncSession, owner_id: uuid.UUID, url: str
) -> uuid.UUID | None:
    """The owner's own manual Listing (expired or not) with the same de-duplication key: the
    canonical URL with its query string kept (``?gh_jid=1`` and ``?gh_jid=2`` are two jobs),
    or None."""
    try:
        wanted = canonical_url(url, keep_query=True)
    except ValueError:
        return None
    for listing_id, stored in await repo.manual_urls(session, owner_id):
        try:
            if canonical_url(stored, keep_query=True) == wanted:
                return listing_id
        except ValueError:
            continue
    return None


async def create_manual_listing(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    url: str | None,
    title: str | None,
    company: str | None,
    location: str | None,
    job_type: JobType | None,
    deadline: date | None,
    description: str | None,
    reuse_existing: bool = True,
) -> tuple[uuid.UUID, bool]:
    """A job the Student found on another site, stored as a manual Listing private to them
    (FR-18, AD-7). Returns ``(listing_id, reused)``.

    Needs a title or a link (without a title it is ``Job at <host>``): title 1 to 300
    characters, description at most 4,000 characters (code points), deadline not before
    2000-01-01, link an absolute http(s) URL; anything else is a 422 naming the field. A
    draft matching a takedown is a 422 ("This job can't be added") and nothing is written.
    With ``reuse_existing``, when the Student already has a manual Listing (expired or not)
    with the same canonical URL and query string, that one is returned (``reused`` True) and
    nothing changes; the caller passes False to add a new one anyway (its old Listing has no
    Application).

    A Student tracks at most ``MANUAL_LISTINGS_MAX`` manual Listings (those with an
    Application; orphans don't count): one more is a 422 ("You've reached the limit of ...
    added jobs"). Re-adding a link already added is never blocked.

    Otherwise the draft goes through :func:`ingest_draft` like any other (skills and
    ``search_doc`` from the title and description, the takedown check, ``ListingsIngested``)
    but never into the pool (``contributes_to_pool=False``: visible to the owner only), and
    the description is kept in ``private_description`` for the owner alone. The link is
    stored, never fetched; the description is never logged. Never commits."""
    draft = _manual_draft(
        url=url,
        title=title,
        company=company,
        location=location,
        job_type=job_type,
        deadline=deadline,
        description=description,
    )
    await repo.lock_manual_adds(session, owner_id)
    blocked = _field_error("url" if draft.url is not None else "company", MANUAL_BLOCKED)
    # Also before reusing one: a link (or company) taken down since is refused.
    if await _draft_blocked(session, draft):
        raise blocked
    if reuse_existing and draft.url is not None:
        existing = await _existing_manual(session, owner_id, draft.url)
        if existing is not None:
            return existing, True
    # The cap counts only manual Listings that have an Application (orphans never count)
    # and never blocks re-adding a link already added: neither the reuse above nor its
    # replacement of an orphan (``reuse_existing`` False) is checked.
    limit = get_settings().manual_listings_max
    if reuse_existing and await repo.count_tracked_manual(session, owner_id) >= limit:
        raise InvalidInputError(["body"], MANUAL_LIMIT.format(limit=limit))
    stored = await ingest_draft(session, draft, collected_by=owner_id, contributes_to_pool=False)
    if stored is None:
        raise blocked
    listing_id, _ = stored
    if draft.description:
        await repo.set_private_description(session, owner_id, listing_id, draft.description)
    return listing_id, False


async def delete_manual_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> bool:
    """Delete ``listing_id`` when it is the owner's own manual Listing (its stored scores
    cascade); a pool Listing or anyone else's is left alone (False). The Tracker calls it
    when the Application holding the manual Listing is deleted. Never commits."""
    return await repo.delete_manual(session, owner_id, listing_id)


async def is_own_manual_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> bool:
    """Whether ``listing_id`` is the owner's own manual Listing (expired or not). A plain
    read (no row lock). Never commits."""
    return await repo.is_own_manual(session, owner_id, listing_id)


MANUAL_PAGE_MAX = 100


@dataclass(frozen=True)
class ManualPage:
    items: list[Listing]
    next_cursor: str | None


async def list_manual_listings(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    include_expired: bool,
    limit: int,
    cursor: str | None,
) -> ManualPage:
    """The owner's own manual Listings (jobs they added from another site), newest first,
    expired ones too with ``include_expired``. Never another Student's or a pool Listing.
    ``next_cursor`` is set when more may follow (422 for an invalid cursor)."""
    after = decode_cursor(cursor) if cursor else None
    rows = await repo.manual_page(
        session, owner_id, include_expired=include_expired, limit=limit + 1, after=after
    )
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1]) if len(rows) > limit else None
    return ManualPage(page, next_cursor)


async def lock_manual_adds(session: AsyncSession, owner_id: uuid.UUID) -> None:
    """Serialise this Student's manual adds and deletes until the transaction ends."""
    await repo.lock_manual_adds(session, owner_id)


async def delete_untracked_manual_listing(
    session: AsyncSession, owner_id: uuid.UUID, listing_id: uuid.UUID
) -> bool:
    """Delete the owner's own manual Listing only while no Application pins it (its scores
    cascade); False when it is pinned, gone or not theirs. Never commits."""
    return await repo.delete_manual_unpinned(session, owner_id, listing_id)


async def unpinned_manual_listing_ids(
    session: AsyncSession, owner_id: uuid.UUID
) -> list[uuid.UUID]:
    """The owner's own manual Listings that no Application pins, locked ``FOR UPDATE``. Taken
    under the owner's manual-add lock, so an add in flight finishes (and pins its Listing)
    first. Never commits."""
    await repo.lock_manual_adds(session, owner_id)
    return await repo.unpinned_manual_ids(session, owner_id)


async def delete_manual_listings(
    session: AsyncSession, owner_id: uuid.UUID, listing_ids: list[uuid.UUID]
) -> int:
    """Delete those of ``listing_ids`` that are the owner's own manual Listings (their stored
    scores cascade); returns how many. Never commits."""
    return await repo.delete_manual_many(session, owner_id, listing_ids)
