"""matching.models: ``match_scores``, ``match_score_missing_skills`` and ``match_state``
(DDL in migration 0017_match_scores), and ``listing_dismissals`` (0026_fresher_polish).

Foreign keys are declared in the migration (AD-2: no ORM link into another module's table).
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, SmallInteger, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class MatchScore(Base):
    """A stored Match Score of one candidate Listing for one Student (Story 3.2)."""

    __tablename__ = "match_scores"

    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    listing_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    score: Mapped[int] = mapped_column(SmallInteger)
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSONB)
    algo_version: Mapped[int] = mapped_column(Integer)
    weights_version: Mapped[int] = mapped_column(Integer)
    vocab_version: Mapped[str] = mapped_column(Text)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # spec-feed-ux (0025): when this row was first stored (kept on update); NULL for rows
    # stored before 0025. "New since your last visit" reads GREATEST(first_seen_at, this).
    first_scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MatchScoreMissingSkill(Base):
    """One missing skill of a stored score's breakdown."""

    __tablename__ = "match_score_missing_skills"

    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    listing_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(Text, primary_key=True)


class MatchState(Base):
    """A Student's score freshness: when they went stale and when the last recompute (which
    started at ``last_computed_at``) found ``last_candidates`` candidates."""

    __tablename__ = "match_state"

    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    scores_stale_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_computed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_candidates: Mapped[int | None] = mapped_column(Integer)
    # spec-feed-ux (0025): the last feed visit, and the "new since your last visit" baseline
    # of the current visit (the previous visit's last activity).
    feed_last_visit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    feed_new_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ListingDismissal(Base):
    """A Listing a Student marked "Not interested" (spec-fresher-polish): hidden from their
    feed, facets, counts and top matches. The shared Listing is never touched; the row
    cascades with the account and the Listing."""

    __tablename__ = "listing_dismissals"

    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    listing_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
