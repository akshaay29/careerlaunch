"""matching.scoring: the one pure, deterministic Match Score (FR-9, AD-8, AD-9).

``score(profile, listing, weights) -> (0..100, ScoreBreakdown)`` combines

* **skills**: canonical-skill overlap, |matched| / |Listing skills| with equal per-skill
  weights, worth ``round(100 x weights.skill)`` points. A Listing without skills gives this
  component 0 points maximum and its weight moves to text, so it can still reach 100;
* **text**: the rest, half the best pg_trgm-style trigram similarity between one of the
  Student's role titles and the Listing title, half the share of the Student's query terms
  (role-title words and skill labels, minus English stop words) found among the Listing's
  ``search_doc`` lexemes (equal, or a stem of at least 4 characters that prefixes the term);
* **adjustments** (algo 2, spec-experience-and-batch-filter): minus 5 points per year the
  Listing's minimum experience is over the Student's bucket (at most 15), and minus 15 when
  its graduation batches leave out the Student's year; never below 0.

Algo 3 (spec-feed-quality):

* **skill evidence**: a short skills list (fewer than :data:`SHORT_SKILL_LIST`) says little
  about fit, so its skill ratio is shrunk toward 50 % by :data:`SKILL_PRIOR_SKILLS`
  pseudo-skills, and never raised: ``min(m / n, (m + 2) / (n + 4))``. 2 of 2 counts 67 %,
  5 of 5 counts 78 %, 1 of 4 stays 25 %; 6 or more skills count as they are. The skills
  component reports ``undamped_points`` when this cost points;
* **level fit**: plus :data:`LEVEL_FIT_BONUS` (capped at 100) for a Listing already scoring
  above 0 that fits the Student's level: its stated minimum is within the bucket, or
  (stating none) it is an internship and the bucket is at most 1 year. The bucket is the
  Preferences experience, or, with that on Any, Fresher inferred from a recent graduation
  year (``ScoringProfile.inferred_level_years``, set by the caller); the inferred bucket
  gives the bonus only, never a penalty.

Algo 4 (spec-fresher-polish), more penalties, each cut so the score never goes below 0:

* **seniority**: minus :data:`SENIORITY_PENALTY` for a title with a seniority marker
  (``listings.relevance.senior_marker``: Senior, Lead, Manager, II, L4...) when the Student's
  level is at most :data:`FRESHER_LEVEL_MAX_YEARS` (the Preferences bucket or the inferred
  Fresher);
* **unstated experience**: minus :data:`UNSTATED_EXPERIENCE_PENALTY` when the Preferences
  bucket is at most :data:`FRESHER_LEVEL_MAX_YEARS` and the Listing states no experience and
  is not an internship (an inferred bucket never penalises);
* **old posting**: minus :data:`OLD_POSTING_PENALTY` when the Listing was posted (else first
  seen) more than :data:`OLD_POSTING_DAYS` days before ``ScoringProfile.today`` (calendar days
  in India; the caller passes today).

No I/O, clock, randomness, environment or mutable global state, and no reliance on set or
dict iteration order: every collection is sorted before use. Both skill sets are mapped
through the current alias map first, whatever their ``vocab_version``. The caller loads the
Listing's lexemes (Postgres English stems); matching them here is prefix-aware.

Changing this formula bumps :data:`~app.modules.matching.weights.ALGO_VERSION`.
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core import skills as core_skills
from app.modules.listings.relevance import senior_marker
from app.modules.matching.schemas import (
    MatchSkill,
    ScoreAdjustment,
    ScoreBreakdown,
    ScoreComponent,
)
from app.modules.matching.weights import ALGO_VERSION, Weights

MAX_SCORE = 100
# Algo 2 adjustments (spec-experience-and-batch-filter): points off per year the Listing's
# minimum is over the Student's bucket, at most EXPERIENCE_PENALTY_MAX; BATCH_PENALTY when
# its batches leave out the Student's graduation year.
EXPERIENCE_PENALTY_PER_YEAR = 5
EXPERIENCE_PENALTY_MAX = 15
BATCH_PENALTY = 15
# Algo 3 (spec-feed-quality): the skill ratio counts as if the Listing listed this many more
# skills, SKILL_PRIOR_RATIO of them matched (it only ever lowers the ratio); and the bonus
# for a Listing that fits the Student's level.
SKILL_PRIOR_SKILLS = 4
SKILL_PRIOR_RATIO = 0.5
# Only a list shorter than this is shrunk (a 6+ skill list is evidence enough).
SHORT_SKILL_LIST = 6
LEVEL_FIT_BONUS = 10
# The internship branch of the level fit is for a bucket of at most this many years.
INTERNSHIP_FIT_MAX_YEARS = 1
# Algo 4 (spec-fresher-polish): a Fresher-level Student is at most this many years; a
# seniority marker in the title and an unstated experience cost these points for them; a
# posting older than OLD_POSTING_DAYS days costs OLD_POSTING_PENALTY for everyone.
FRESHER_LEVEL_MAX_YEARS = 1
SENIORITY_PENALTY = 15
UNSTATED_EXPERIENCE_PENALTY = 5
OLD_POSTING_DAYS = 90
OLD_POSTING_PENALTY = 10
# Posting ages are calendar days in India (the product's market).
AGE_ZONE = ZoneInfo("Asia/Kolkata")
INTERNSHIP = "internship"
# A lexeme matches a longer query term as its prefix only when it is at least this long.
MIN_PREFIX = 4
# Query terms are words of letters or digits at least this long.
MIN_TERM = 2

# Runs of letters or digits (Unicode-aware, no underscore): pg_trgm's word characters.
_WORD = re.compile(r"[^\W_]+")

# Postgres's ``english`` text search stop words (``english.stop``): never ``search_doc``
# lexemes, so they are not query terms either ("Head of Data" can reach full coverage).
ENGLISH_STOP_WORDS = frozenset(
    """
    i me my myself we our ours ourselves you your yours yourself yourselves he him his
    himself she her hers herself it its itself they them their theirs themselves what which
    who whom this that these those am is are was were be been being have has had having do
    does did doing a an the and but if or because as until while of at by for with about
    against between into through during before after above below to from up down in out on
    off over under again further then once here there when where why how all any both each
    few more most other some such no nor not only own same so than too very s t can will
    just don should now
    """.split()
)


@dataclass(frozen=True)
class ScoringProfile:
    """The Student's side: effective canonical skills (custom skills excluded), the Skill
    Profile's ``vocab_version`` (None without one) and the Preferences' role titles."""

    skills: frozenset[str]
    vocab_version: str | None
    role_titles: tuple[str, ...]
    # Preferences (spec-experience-and-batch-filter): the experience bucket (None = Any) and
    # the graduation year (None = not stated); the batch penalty only with the batch filter.
    experience_max_years: int | None = None
    batch_year: int | None = None
    batch_filter: bool = False
    # Algo 3: the bucket inferred from the graduation year when the experience is Any (0 for
    # a recent graduate or a student), else None. Gives the level-fit bonus only (and, algo
    # 4, the seniority penalty).
    inferred_level_years: int | None = None
    # Algo 4: today in India, for the old-posting penalty (None: no age penalty).
    today: date | None = None


@dataclass(frozen=True)
class ScoringListing:
    """The Listing's side: its title, canonical skills, their ``vocab_version`` and its
    ``search_doc`` lexemes (``tsvector_to_array``), loaded by the caller, plus the years of
    experience it asks for and the graduation batches it is open to (None / empty = not
    stated)."""

    title: str
    skills: frozenset[str]
    vocab_version: str
    lexemes: frozenset[str]
    experience_min_years: int | None = None
    eligible_batches: frozenset[int] = frozenset()
    # Algo 3: an internship fits a student's level when it states no experience.
    job_type: str | None = None
    # Algo 4: the company (its name never counts as a seniority marker) and the posting date,
    # else when it was first seen (the old-posting penalty).
    company: str = ""
    age_basis: datetime | None = None


# --------------------------------------------------------------------------- helpers


def _canonical(ids: Iterable[str]) -> frozenset[str]:
    """Re-normalise ``ids`` through the current alias map (an old alias id becomes the
    current id; an unknown id stays itself)."""
    return frozenset(core_skills.lookup(i) or i for i in sorted(ids))


def _refs(ids: Iterable[str]) -> list[MatchSkill]:
    return [MatchSkill(id=i, label=core_skills.label(i)) for i in core_skills.sorted_ids(ids)]


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def trigrams(text: str) -> frozenset[str]:
    """pg_trgm's trigram set: each lower-cased word padded with two leading spaces and one
    trailing space, cut into 3-grams."""
    grams: set[str] = set()
    for word in _words(text):
        padded = f"  {word} "
        grams.update(padded[i : i + 3] for i in range(len(padded) - 2))
    return frozenset(grams)


def similarity(a: str, b: str) -> float:
    """pg_trgm ``similarity(a, b)``: |A n B| / |A u B| of the trigram sets (0 when both are
    empty)."""
    ta, tb = trigrams(a), trigrams(b)
    union = len(ta | tb)
    return len(ta & tb) / union if union else 0.0


def title_similarity(role_titles: Iterable[str], title: str) -> float:
    """The best similarity between one of ``role_titles`` and ``title`` (0 with none)."""
    return max((similarity(role, title) for role in sorted(role_titles)), default=0.0)


def query_terms(role_titles: Iterable[str], skill_ids: Iterable[str]) -> list[str]:
    """Role-title words and skill-label words, lower-cased, at least 2 characters, not an
    English stop word, de-duplicated and sorted."""
    texts = [*sorted(role_titles), *(core_skills.label(i) for i in sorted(skill_ids))]
    return sorted(
        {
            w
            for text in texts
            for w in _words(text)
            if len(w) >= MIN_TERM and w not in ENGLISH_STOP_WORDS
        }
    )


def term_matches(term: str, lexeme: str) -> bool:
    """Equal, or the lexeme is a prefix of the term and has at least 4 characters (a
    Postgres English stem is a prefix of its word: "engin" / "engineering"). A term is never
    a prefix match for a longer lexeme ("java" does not match "javascript")."""
    return term == lexeme or (len(lexeme) >= MIN_PREFIX and term.startswith(lexeme))


def lexeme_coverage(terms: list[str], lexemes: Iterable[str]) -> float:
    """The share of ``terms`` that match one of ``lexemes`` (0 without terms)."""
    if not terms:
        return 0.0
    ordered = sorted(lexemes)
    covered = sum(1 for t in terms if any(term_matches(t, lx) for lx in ordered))
    return covered / len(terms)


def skill_evidence_ratio(matched: int, listed: int) -> float:
    """The skill ratio a Listing's list can vouch for (algo 3): for a short list (fewer than
    :data:`SHORT_SKILL_LIST` skills) ``matched / listed`` shrunk toward
    :data:`SKILL_PRIOR_RATIO` by :data:`SKILL_PRIOR_SKILLS` pseudo-skills, never raised; a
    longer list counts as it is (0 with no list)."""
    if listed <= 0:
        return 0.0
    raw = matched / listed
    if listed >= SHORT_SKILL_LIST:
        return raw
    shrunk = (matched + SKILL_PRIOR_SKILLS * SKILL_PRIOR_RATIO) / (listed + SKILL_PRIOR_SKILLS)
    return min(raw, shrunk)


def apportion(exact: list[float], total: int) -> list[int]:
    """Integer parts of ``exact`` summing to ``total`` (largest remainder; ties go to the
    earlier entry)."""
    floors = [math.floor(x) for x in exact]
    order = sorted(range(len(exact)), key=lambda i: (-(exact[i] - floors[i]), i))
    for i in order[: max(0, total - sum(floors))]:
        floors[i] += 1
    return floors


# --------------------------------------------------------------------------- the scorer


def _points(skill_exact: float, text_exact: float) -> tuple[int, int, int]:
    """The skills and text points and their total (rounded half up, at most 100)."""
    base = min(MAX_SCORE, max(0, math.floor(skill_exact + text_exact + 0.5)))
    skill_points, text_points = apportion([skill_exact, text_exact], base)
    return skill_points, text_points, base


def score(
    profile: ScoringProfile, listing: ScoringListing, weights: Weights
) -> tuple[int, ScoreBreakdown]:
    """The Match Score (0..100) of ``listing`` for ``profile`` and its breakdown, whose
    component points plus its (negative) adjustments sum to the score. Pure and
    deterministic."""
    profile_skills = _canonical(profile.skills)
    listing_skills = _canonical(listing.skills)
    matched = listing_skills & profile_skills
    missing = listing_skills - profile_skills

    skill_max = round(MAX_SCORE * weights.skill) if listing_skills else 0
    text_max = MAX_SCORE - skill_max

    raw_ratio = len(matched) / len(listing_skills) if listing_skills else 0.0
    skill_ratio = skill_evidence_ratio(len(matched), len(listing_skills))
    if profile.role_titles or profile_skills:
        title = title_similarity(profile.role_titles, listing.title)
        coverage = lexeme_coverage(
            query_terms(profile.role_titles, profile_skills), listing.lexemes
        )
        text_ratio = (title + coverage) / 2
    else:
        text_ratio = 0.0

    skill_points, text_points, base = _points(skill_ratio * skill_max, text_ratio * text_max)
    # What the raw ratio would have given (the same rounding and apportioning), shown only
    # when the short-list shrink lowered the ratio and so cost points.
    undamped = None
    if skill_ratio < raw_ratio:
        raw_points = _points(raw_ratio * skill_max, text_ratio * text_max)[0]
        undamped = raw_points if raw_points > skill_points else None
    adjustments = level_adjustments(profile, listing, base)
    total = base + sum(a.points for a in adjustments)

    breakdown = ScoreBreakdown(
        algo_version=ALGO_VERSION,
        weights_version=weights.version,
        vocab_version=core_skills.VOCAB_VERSION,
        matched_skills=_refs(matched),
        missing_skills=_refs(missing),
        components=[
            ScoreComponent(
                name="skills",
                points=skill_points,
                max_points=skill_max,
                undamped_points=undamped,
            ),
            ScoreComponent(name="text", points=text_points, max_points=text_max),
        ],
        adjustments=adjustments,
    )
    return total, breakdown


def level_years(profile: ScoringProfile) -> tuple[int | None, bool]:
    """The Student's bucket for the level fit and whether it was inferred: the Preferences
    experience, else the bucket inferred from the graduation year, else ``(None, False)``."""
    if profile.experience_max_years is not None:
        return profile.experience_max_years, False
    if profile.inferred_level_years is not None:
        return profile.inferred_level_years, True
    return None, False


def level_fit(
    profile: ScoringProfile, listing: ScoringListing, base: int
) -> ScoreAdjustment | None:
    """The level-fit bonus (algo 3): :data:`LEVEL_FIT_BONUS`, capped so the score stays at
    most 100, when the Listing's stated minimum is within the Student's bucket, or when it
    states none, is an internship and the bucket is at most
    :data:`INTERNSHIP_FIT_MAX_YEARS`. Only for a Listing that already scores above 0 (an
    irrelevant internship gets nothing). None otherwise (unstated is neutral)."""
    years, inferred = level_years(profile)
    if years is None or base <= 0:
        return None
    want = listing.experience_min_years
    internship = listing.job_type == INTERNSHIP
    if want is not None:
        fits = want <= years
    else:
        fits = internship and years <= INTERNSHIP_FIT_MAX_YEARS
    points = min(LEVEL_FIT_BONUS, MAX_SCORE - base)
    if not fits or points <= 0:
        return None
    return ScoreAdjustment(
        name="level_fit",
        points=points,
        listing_min_years=want,
        student_max_years=years,
        inferred=inferred,
        internship=internship,
    )


def age_days(listing: ScoringListing, today: date | None) -> int | None:
    """Calendar days in India from the posting date (else first seen) to ``today``; None
    without either."""
    if today is None or listing.age_basis is None:
        return None
    return (today - listing.age_basis.astimezone(AGE_ZONE).date()).days


def level_adjustments(
    profile: ScoringProfile, listing: ScoringListing, base: int
) -> list[ScoreAdjustment]:
    """The level-fit bonus (algo 3, :func:`level_fit`), then the experience penalty (algo
    2), the seniority, unstated-experience and old-posting penalties (algo 4) and the batch
    penalty (algo 2), cut so the score never goes below 0. Unknown values (no bucket, no
    graduation year, a Listing that states nothing) never penalise, and a penalty cut to
    nothing is left out. The experience penalty needs the Preferences bucket (an inferred one
    only gives the bonus). The batch penalty applies only with the Student's batch filter on;
    with it off a batch mismatch is an ``info`` line worth 0 points."""
    adjustments: list[ScoreAdjustment] = []
    left = base
    bonus = level_fit(profile, listing, base)
    if bonus is not None:
        adjustments.append(bonus)
        left += bonus.points
    want, have = listing.experience_min_years, profile.experience_max_years
    if want is not None and have is not None and want > have:
        points = min(EXPERIENCE_PENALTY_MAX, EXPERIENCE_PENALTY_PER_YEAR * (want - have), left)
        if points > 0:
            left -= points
            adjustments.append(
                ScoreAdjustment(
                    name="experience",
                    points=-points,
                    listing_min_years=want,
                    student_max_years=have,
                )
            )
    years, _ = level_years(profile)
    fresher = years is not None and years <= FRESHER_LEVEL_MAX_YEARS
    marker = senior_marker(listing.title, listing.company) if fresher else None
    if marker is not None and (points := min(SENIORITY_PENALTY, left)) > 0:
        left -= points
        adjustments.append(
            ScoreAdjustment(
                name="seniority", points=-points, title_marker=marker, student_max_years=years
            )
        )
    if (
        have is not None
        and have <= FRESHER_LEVEL_MAX_YEARS
        and want is None
        and listing.job_type != INTERNSHIP
        and (points := min(UNSTATED_EXPERIENCE_PENALTY, left)) > 0
    ):
        left -= points
        adjustments.append(
            ScoreAdjustment(name="unstated_experience", points=-points, student_max_years=have)
        )
    days = age_days(listing, profile.today)
    if (
        days is not None
        and days > OLD_POSTING_DAYS
        and (points := min(OLD_POSTING_PENALTY, left)) > 0
    ):
        left -= points
        adjustments.append(ScoreAdjustment(name="old_posting", points=-points, age_days=days))
    batches = sorted(listing.eligible_batches)
    if profile.batch_year is not None and batches and profile.batch_year not in batches:
        if not profile.batch_filter:
            adjustments.append(
                ScoreAdjustment(
                    name="batch",
                    points=0,
                    info=True,
                    eligible_batches=batches,
                    batch_year=profile.batch_year,
                )
            )
        elif (points := min(BATCH_PENALTY, left)) > 0:
            adjustments.append(
                ScoreAdjustment(
                    name="batch",
                    points=-points,
                    eligible_batches=batches,
                    batch_year=profile.batch_year,
                )
            )
    return adjustments
