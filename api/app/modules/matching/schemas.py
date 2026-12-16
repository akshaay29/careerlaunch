"""matching.schemas: the Match Score breakdown (AD-9) and API DTOs."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.modules.listings.schemas import ListingOut


class MatchSkill(BaseModel):
    """A canonical skill in a breakdown."""

    id: str
    label: str


class ScoreComponent(BaseModel):
    """One part of the score: ``points`` out of ``max_points``. ``skills`` is the canonical
    skill overlap; ``text`` is the similarity of the Student's target roles and skills to the
    Listing's title and text. A Listing without skills gives ``skills`` a ``max_points`` of 0."""

    name: Literal["skills", "text"]
    points: int = Field(ge=0, le=100)
    max_points: int = Field(ge=0, le=100)
    # spec-feed-quality (algo 3), ``skills`` only: the points the plain matched / listed
    # ratio would give, when the Listing's short skills list made them count for less
    # (``points`` is what counts). Null when the shrink cost nothing.
    undamped_points: int | None = Field(default=None, ge=0, le=100)


class ScoreAdjustment(BaseModel):
    """A bonus or penalty on top of the components' points.

    * ``level_fit`` (algo 3, ``points`` above 0): the Listing fits my level: it asks for
      ``listing_min_years`` years, within my bucket ``student_max_years``, or (asking for none)
      it is an ``internship``. ``inferred``: my experience is Any, so the bucket (Fresher) was
      inferred from my recent graduation year. 10 points, capped at a score of 100.
    * ``experience``: the Listing asks for ``listing_min_years`` years, more than my
      experience bucket ``student_max_years`` (5 points per year over, at most 15).
    * ``batch``: the Listing is open to ``eligible_batches`` only, which leave out my
      graduation year ``batch_year`` (15 points with my batch filter on; with it off an
      ``info`` line worth 0 points).
    * ``seniority`` (algo 4): the title says ``title_marker`` ("Senior", "Lead", "II"...) and
      my level ``student_max_years`` is Fresher or up to 1 year (15 points).
    * ``unstated_experience`` (algo 4): my experience is Fresher or up to 1 year
      (``student_max_years``) and the Listing states none and is not an internship (5 points).
    * ``old_posting`` (algo 4): posted (or first seen) ``age_days`` days ago, more than 90
      (10 points): it may be closed.

    A penalty (``points`` 0 or negative) never takes the score below 0, so it may be smaller
    than the rule says; one cut to nothing is left out. Only ``info`` lines have 0 points."""

    name: Literal[
        "level_fit", "experience", "batch", "seniority", "unstated_experience", "old_posting"
    ]
    points: int = Field(ge=-100, le=100)
    info: bool = False
    listing_min_years: int | None = None
    student_max_years: int | None = None
    eligible_batches: list[int] = []
    batch_year: int | None = None
    inferred: bool = False
    internship: bool = False
    title_marker: str | None = None
    age_days: int | None = None

    @model_validator(mode="after")
    def _only_level_fit_adds(self) -> "ScoreAdjustment":
        if self.points > 0 and self.name != "level_fit":
            raise ValueError("only a level_fit adjustment adds points")
        return self


class ScoreBreakdown(BaseModel):
    """Why a Listing scored what it did. The components' ``points`` plus the
    ``adjustments``' points (a ``level_fit`` bonus, negative penalties) sum to the score. Skills are sorted by label:
    ``matched_skills`` are the Listing's skills the Student has, ``missing_skills`` the ones
    they do not."""

    algo_version: int
    weights_version: int
    vocab_version: str
    matched_skills: list[MatchSkill]
    missing_skills: list[MatchSkill]
    components: list[ScoreComponent]
    # spec-experience-and-batch-filter (algo 2); empty on an algo-1 breakdown.
    adjustments: list[ScoreAdjustment] = []

    @property
    def total(self) -> int:
        """The score these points add up to."""
        return sum(c.points for c in self.components) + sum(a.points for a in self.adjustments)


MatchSource = Literal["stored", "on_request"]


class ListingMatch(BaseModel):
    """The Match Score (0-100) of one Listing for the signed-in Student, with its breakdown.
    ``source``: ``stored`` is the Student's stored score; ``on_request`` was computed just now
    with the same scorer and is not stored."""

    listing_id: uuid.UUID
    score: int = Field(ge=0, le=100)
    breakdown: ScoreBreakdown
    source: MatchSource


class MatchScoreItem(BaseModel):
    """The Match Score (0-100) of one Listing, without its breakdown (``source`` as on
    ``ListingMatch``)."""

    listing_id: uuid.UUID
    score: int = Field(ge=0, le=100)
    source: MatchSource


class MatchScores(BaseModel):
    """Match Scores of the requested Listings that the Student can see and that have not
    expired, in request order. Unknown, expired or hidden Listings are left out."""

    items: list[MatchScoreItem]


class FeedItem(ListingOut):
    """One Listing of the ranked feed with its Match Score (0-100). ``below_threshold``: the
    score is under the Student's threshold (only shown with ``show_below_threshold``). Every
    text field is scraped, untrusted text: render it as plain text."""

    score: int = Field(ge=0, le=100)
    below_threshold: bool
    # spec-feed-ux: when this Listing was first scored for me (null in the provisional
    # state or for an older score). The card is new when the later of ``first_seen_at``
    # and this is after the feed's ``new_since``.
    first_scored_at: datetime | None = None


class FeedLevelFilter(BaseModel):
    """The experience and batch filters this feed applied: my Preferences, with the
    request's ``experience``, ``hide_unstated_experience`` and ``batch_filter`` on top.
    ``experience_max_years``: the bucket (0 = Fresher, up to 3; null = Any).
    ``batch_year``: my graduation year from Preferences; ``batch_filter`` does nothing
    without one."""

    experience_max_years: int | None = Field(ge=0, le=3)
    hide_unstated_experience: bool
    batch_filter: bool
    batch_year: int | None


class FeedSourceKindCounts(BaseModel):
    ats: int = Field(ge=0)
    aggregator: int = Field(ge=0)
    linkedin: int = Field(ge=0)


class FeedJobTypeCounts(BaseModel):
    internship: int = Field(ge=0)
    full_time: int = Field(ge=0)


class FeedExperienceCounts(BaseModel):
    any: int = Field(ge=0)
    fresher: int = Field(ge=0, description="experience=0")
    up_to_1: int = Field(ge=0, description="experience=1")
    up_to_2: int = Field(ge=0, description="experience=2")
    up_to_3: int = Field(ge=0, description="experience=3")


class FeedFacets(BaseModel):
    """How many cards each filter control would give (spec-feed-ux). Every count keeps all
    the OTHER active filters, the threshold rule (or ``show_below_threshold``) and the
    duplicate collapse exactly as the cards do, and changes only that one control:

    * ``source_kinds`` and ``job_types`` (multi-select, what a click gives): for a value
      that is off, my current selection plus that value (with no selection, that value
      alone); for a value that is on, its own cards within the selection. Kinds: ``ats``
      = company career sites, ``aggregator`` = remote job boards, ``linkedin``;
    * ``experience``: that experience bucket;
    * ``remote``, ``stated`` (hide Listings that state no experience), ``batch`` (only my
      batch; null without a graduation year), ``new`` (only Listings new since my last
      visit; null before my first visit): with that toggle on;
    * ``batch_named``: current cards (batch toggle off) that name a graduation batch (the
      batch toggle can only hide those; 0 = it changes nothing);
    * ``total``: the cards of the current filters.

    A control with a count of 0 can match nothing for me right now."""

    total: int = Field(ge=0)
    source_kinds: FeedSourceKindCounts
    job_types: FeedJobTypeCounts
    experience: FeedExperienceCounts
    remote: int = Field(ge=0)
    stated: int = Field(ge=0)
    batch: int | None = Field(ge=0)
    batch_named: int = Field(ge=0)
    new: int | None = Field(ge=0)


class Feed(BaseModel):
    """My Listings ranked by Match Score, best first (ties: newest ``posted_at``, then newest
    ``first_seen_at``).

    ``state``:

    * ``ready``: from my stored scores. Pass ``next_cursor`` as ``cursor`` for the next page
      (null = done).
    * ``provisional``: no stored scores yet; my top candidates were scored just now (one page,
      ``next_cursor`` null), from the newest Listings. Stored scores are being prepared.
    * ``setup_needed``: no skills and no job Preferences yet, so nothing can be ranked
      (``items`` is empty).

    ``threshold``: my Preferences threshold (60 by default). Listings below it are left out
    unless ``show_below_threshold``. ``hidden_below_threshold_count``: with the toggle off,
    how many Listings I could see here (matching the filters) score below the threshold; 0
    with the toggle on. It is counted on the first page only: a page fetched with a
    ``cursor`` returns 0 (keep the first page's count). It is never bounded by ``limit``.
    ``hidden_below_threshold``: that count is above 0. ``hidden_below_threshold_capped``:
    the count is a lower bound ("at least"): a ``provisional`` feed scores only my newest
    candidates on request and there were more (false when the count is 0); always false for
    ``ready``.

    With ``sort=newest`` the items are newest first instead (``posted_at``, then
    ``first_seen_at``)."""

    state: Literal["ready", "provisional", "setup_needed"]
    threshold: int = Field(ge=0, le=100)
    hidden_below_threshold: bool
    hidden_below_threshold_count: int = Field(ge=0)
    hidden_below_threshold_capped: bool
    items: list[FeedItem]
    next_cursor: str | None
    level_filter: FeedLevelFilter
    # spec-feed-ux. ``new_since``: a card is new when the later of its ``first_seen_at`` and
    # ``first_scored_at`` is after this (null before my first recorded visit: nothing is
    # new). ``facets``: with ``include_facets`` on the first page only, else null.
    # ``facets_approximate``: the counts come from the provisional scoring (hints only).
    new_since: datetime | None = None
    facets: FeedFacets | None = None
    facets_approximate: bool = False


class FeedNewCount(BaseModel):
    """How many jobs of my feed are new (spec-fresher-polish): cards at my threshold, with
    my Preferences' level filters, not hidden, first collected or first scored for me after
    ``since`` (null: no feed visit yet, ``count`` 0). ``scoring``: my scores are being
    recomputed, so the count may still grow."""

    count: int = Field(ge=0)
    since: datetime | None
    scoring: bool


class HiddenJob(BaseModel):
    """A job I marked "Not interested". ``title`` and ``company`` are scraped text: render
    them as plain text."""

    listing_id: uuid.UUID
    title: str
    company: str
    hidden_at: datetime


class HiddenJobs(BaseModel):
    """My hidden jobs, most recently hidden first (at most 200)."""

    items: list[HiddenJob]
