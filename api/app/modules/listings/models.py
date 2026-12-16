"""listings.models: ``sources`` and ``listings`` (DDL in migration 0011_listings),
``provider_runs`` (0013_provider_runs), ``listing_blocks`` (0015_listing_maintenance),
``company_boards`` and ``source_passes`` (0022_multi_source), ``personal_sources``
(0027_personal_sources: an owner table, one row per Student and personal Source).

``sources``, ``listings`` and ``listing_blocks`` are global tables with no ``owner_id`` (AD-5).
Foreign keys are declared in the migration (AD-2: no ORM link into another module's table).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, deferred, mapped_column

from app.core.db import Base


class Source(Base):
    """A Source of Listings. ``enabled`` gates collection for it."""

    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Listing(Base):
    """One Listing, unique on ``(source, source_job_id)``. ``visibility_owner_id`` NULL
    means the shared pool. Pool Listings keep a bounded description (spec-feed-ux, amending
    AD-7; an excerpt for LinkedIn); a Student's own manual Listing (Story 4.3) keeps a
    ``private_description`` instead (and may have no ``url``)."""

    __tablename__ = "listings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    source: Mapped[str] = mapped_column(Text)
    source_job_id: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    company: Mapped[str] = mapped_column(Text, server_default="")
    location: Mapped[str] = mapped_column(Text, server_default="")
    job_type: Mapped[str | None] = mapped_column(Text)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[date | None] = mapped_column(Date)
    skills: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    vocab_version: Mapped[str] = mapped_column(Text)
    # Lexemes only; never loaded for browsing.
    search_doc: Mapped[str] = deferred(mapped_column(TSVECTOR))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    collected_by: Mapped[uuid.UUID | None] = mapped_column()
    visibility_owner_id: Mapped[uuid.UUID | None] = mapped_column()
    pin_count: Mapped[int] = mapped_column(Integer, server_default="0")
    relevance: Mapped[float] = mapped_column(Float, server_default="0")
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Manual Listings only (0020); shown to the owner only, never loaded for browsing.
    private_description: Mapped[str | None] = deferred(mapped_column(Text))
    # Cross-source duplicate key (0022, ``listings.fingerprint``); NULL = no dedupe.
    fingerprint: Mapped[str | None] = mapped_column(Text)
    # Experience asked for and graduation batches (0023, ``listings.levels``); NULL = not
    # stated (``eligible_batches`` is never empty).
    experience_min_years: Mapped[int | None] = mapped_column(SmallInteger)
    experience_max_years: Mapped[int | None] = mapped_column(SmallInteger)
    eligible_batches: Mapped[list[int] | None] = mapped_column(ARRAY(SmallInteger))
    # Where those values came from: "ingest" (full text), "lexeme" (the backfill), NULL =
    # never extracted (the backfill's to do).
    levels_source: Mapped[str | None] = mapped_column(Text)
    # spec-feed-quality (0024): the refinement rules (internship from the title, a filled-in
    # fingerprint) this row was last written with; NULL = never (the quality backfill's to do).
    quality_version: Mapped[int | None] = mapped_column(SmallInteger)
    # spec-feed-ux (0025): the bounded, cleaned plain text shown on the listing page; NULL =
    # not saved yet. ``description_trimmed``: shorter than the source's text. Read by the
    # listing detail only.
    description: Mapped[str | None] = deferred(mapped_column(Text))
    description_trimmed: Mapped[bool | None] = deferred(mapped_column(Boolean))
    # spec-fresher-polish (0026): the title carries a seniority marker
    # (``relevance.senior_marker``); NULL = not computed yet (read as not senior).
    senior_title: Mapped[bool | None] = mapped_column(Boolean)
    # spec-personal-sources (0027): the source's own pay text; NULL = not stated.
    salary: Mapped[str | None] = mapped_column(Text)
    # spec-indeed-source (0030): neutral notes on the terms (``low_pay``, ``bond``); NULL = none.
    flags: Mapped[list[str] | None] = mapped_column(ARRAY(Text))


class ProviderRun(Base):
    """One attempted provider run (AD-12), written only by ``listings.service``.
    ``owner_id`` NULL is the System seed run. Ids, caps, counts and cost only: never the
    token or a raw item."""

    __tablename__ = "provider_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    owner_id: Mapped[uuid.UUID | None] = mapped_column()
    purpose: Mapped[str] = mapped_column(Text)
    run_key: Mapped[str] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    apify_run_id: Mapped[str | None] = mapped_column(Text)
    dataset_id: Mapped[str | None] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    max_items: Mapped[int] = mapped_column(Integer)
    max_charge_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    # max_items x APIFY_PRICE_PER_ITEM_USD (0014; NULL on older rows).
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    items: Mapped[int | None] = mapped_column(Integer)
    ingested: Mapped[int | None] = mapped_column(Integer)
    rejected: Mapped[int | None] = mapped_column(Integer)
    duplicates: Mapped[int | None] = mapped_column(Integer)
    not_visible: Mapped[int | None] = mapped_column(Integer)
    # spec-refresh-incremental (0028): the run returned exactly ``max_items`` items (it may
    # have been cut off); the first posting date a Wellfound run asked for and the oldest one
    # it returned (where the next window starts after a limited run).
    hit_limit: Mapped[bool] = mapped_column(Boolean, server_default="false")
    window_from: Mapped[date | None] = mapped_column(Date)
    oldest_posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # spec-apify-key-pool (0029): the key the run was started on (NULL: removed, or none).
    key_id: Mapped[uuid.UUID | None] = mapped_column()
    # The Apify account (``provider_user_id``) that key held when the run started: credit is per
    # account, so a re-added key inherits the spend (NULL: a scoped token, or no key).
    account_ref: Mapped[str | None] = mapped_column(Text)
    error_kind: Mapped[str | None] = mapped_column(Text)
    poll_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ListingBlock(Base):
    """One takedown (Story 2.5): a Listing (``source`` + ``value`` = ``source_job_id``), a URL
    (canonical form) or a company (trimmed, case-folded) that is never ingested again."""

    __tablename__ = "listing_blocks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    kind: Mapped[str] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CompanyBoard(Base):
    """One public company career board on an ATS job-board API (0022). ``id`` orders the
    board pass (its cursor). A board failing ``BOARD_DISABLE_AFTER_FAILURES`` passes in a row
    is disabled when its Source's pass succeeds; ``last_failed_pass_id`` makes a failure count
    at most once per pass. ``last_error`` is a short, body-free error kind. ``last_ok_at`` is
    the last COMPLETE read (unseen expiry of its Listings needs one after the cutoff)."""

    __tablename__ = "company_boards"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ats: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text)
    company_name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default="0")
    last_failed_pass_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class SourcePass(Base):
    """One collection pass of one Source (0022): boards ``ok`` / ``failed`` so far;
    ``succeeded`` is set when the pass ends. Unseen expiry counts succeeded passes only."""

    __tablename__ = "source_passes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    pass_id: Mapped[uuid.UUID] = mapped_column()
    source: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ok: Mapped[int] = mapped_column(Integer, server_default="0")
    failed: Mapped[int] = mapped_column(Integer, server_default="0")
    succeeded: Mapped[bool | None] = mapped_column(Boolean)
    # The highest board id counted so far: a repeated job never counts a board twice.
    last_board_id: Mapped[int] = mapped_column(BigInteger, server_default="0")


class PersonalSource(Base):
    """A Student's choice for one personal Source (spec-personal-sources, 0027): Naukri,
    Wellfound or Unstop, collected for that Student only. No row means off."""

    __tablename__ = "personal_sources"

    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Unstop: when a shared read last served this Student (NULL: not since turned on).
    last_served_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # spec-refresh-incremental (0028): when the Student last turned the Source on.
    enabled_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
