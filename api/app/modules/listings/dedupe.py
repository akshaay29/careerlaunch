"""One card per duplicate posting (spec-feed-quality): the read-time collapse's rules, shared
by browse and search (``listings.repo``), the feed (``matching.repo``) and the provisional
feed's Python twin (``matching.service.collapse_duplicates``).

Two Listings are **the same posting** when their fingerprints (``company|title|bucket``,
:mod:`fingerprint`) are equal and

* they come from **different Sources** (the cross-source rule: the city bucket is enough);
* or, from the **same Source** (one requisition posted twice under different ids, as Bosch on
  SmartRecruiters and Onit on Lever do), their full locations are also equal once folded
  (:func:`location_key`), and the bucket is a city: never ``in`` (India, no city),
  ``remote`` or empty. Different states, or a satellite town and its city, never merge.

A copy the viewer has saved (pinned by THIS viewer: a row of their own in ``applications``)
is never hidden and never hides another copy, so both show. Among the rest the better copy
is kept: the higher score (the feed), then the Source's precedence, then the newest
``first_seen_at``, then the larger id.

``applications`` is the Tracker's table; it is read here as a bare table name (no import of
the tracker module, which sits above listings and matching, AD-20). RLS limits it to the
viewer's own rows anyway.
"""

import re
import uuid
from typing import Any

from sqlalchemy import and_, case, column, exists, func, literal, or_, select, table

from app.modules.listings import fingerprint as fingerprints

# Buckets too coarse for a same-Source merge: a company may post one title in several cities.
COARSE_BUCKETS = frozenset({"in", "remote", ""})

_applications = table("applications", column("owner_id"), column("listing_id"))
_NON_WORD = re.compile(r"[^0-9a-z]+")


# spec-fresher-polish: pure alternative spellings of one city, rewritten to the canonical name
# in the same-Source key ("bangalore, India" and "bengaluru, India" are one place). Satellite
# towns, Secunderabad and NCR are separate places and are never rewritten. Applied in this
# order, whole words only, by both twins.
CITY_ALIASES: tuple[tuple[str, str], ...] = (
    ("bangalore", "bengaluru"),
    ("bombay", "mumbai"),
    ("madras", "chennai"),
    ("calcutta", "kolkata"),
    ("gurgaon", "gurugram"),
    ("cochin", "kochi"),
    ("trivandrum", "thiruvananthapuram"),
    ("mysore", "mysuru"),
    ("mangalore", "mangaluru"),
    ("vizag", "visakhapatnam"),
    ("baroda", "vadodara"),
    ("pondicherry", "puducherry"),
    ("new delhi", "delhi"),
)
# Whole words of the folded key (ASCII letters and digits): lookarounds, so two aliases in a
# row ("bangalore bangalore") both change; the SQL twin uses \m...\M.
_ALIAS_PATTERNS = tuple(
    (re.compile(rf"(?<![a-z0-9]){alias}(?![a-z0-9])"), canonical)
    for alias, canonical in CITY_ALIASES
)


def location_key(location: str) -> str:
    """A location folded for the same-Source rule: lower-cased, every run of characters
    other than ASCII letters and digits one space, trimmed, and each city alias of
    :data:`CITY_ALIASES` rewritten to its canonical name. ASCII on purpose: its SQL twin
    (:func:`_location_sql`) then gives the same key whatever the database's collation."""
    key = _NON_WORD.sub(" ", (location or "").lower()).strip()
    for pattern, replacement in _ALIAS_PATTERNS:
        key = pattern.sub(replacement, key)
    return key


def bucket_of(fingerprint: str | None) -> str:
    """The location bucket of a fingerprint (its third part; "" without one)."""
    if not fingerprint:
        return ""
    parts = fingerprint.split("|")
    return parts[2] if len(parts) >= 3 else ""


def same_posting(
    a_source: str, a_fingerprint: str | None, a_location: str,
    b_source: str, b_fingerprint: str | None, b_location: str,
) -> bool:  # fmt: skip
    """The Python rule: whether two Listings are the same posting (module docstring)."""
    if a_fingerprint is None or a_fingerprint != b_fingerprint:
        return False
    if a_source != b_source:
        return True
    return (
        bucket_of(a_fingerprint) not in COARSE_BUCKETS
        and location_key(a_location) == location_key(b_location)
    )


def _location_sql(listing: Any) -> Any:
    # The SQL twin of location_key: the same fold, then the same alias rewrites in order
    # (Postgres' "g" flag replaces non-overlapping matches left to right, as re.sub does).
    key = func.btrim(func.regexp_replace(func.lower(listing.location), "[^0-9a-z]+", " ", "g"))
    for alias, canonical in CITY_ALIASES:
        key = func.regexp_replace(key, rf"\m{alias}\M", canonical, "g")
    return key


def same_posting_sql(other: Any, listing: Any) -> Any:
    """The SQL rule: ``other`` is the same posting as ``listing`` (module docstring)."""
    bucket = func.split_part(listing.fingerprint, literal("|"), 3)
    return and_(
        other.fingerprint == listing.fingerprint,
        or_(
            other.source != listing.source,
            and_(
                bucket.not_in(sorted(COARSE_BUCKETS)),
                _location_sql(other) == _location_sql(listing),
            ),
        ),
    )


def precedence_sql(listing: Any) -> Any:
    """The Source's dedupe precedence (``fingerprint.SOURCE_PRECEDENCE``; 0 for ``manual``)."""
    return case(
        *(
            (listing.source == source, rank)
            for source, rank in sorted(fingerprints.SOURCE_PRECEDENCE.items())
        ),
        else_=0,
    )


def viewer_pinned_sql(viewer_id: uuid.UUID, listing: Any) -> Any:
    """Whether ``viewer_id`` has saved ``listing`` (an ``applications`` row of their own)."""
    return exists(
        select(literal(1))
        .select_from(_applications)
        .where(
            _applications.c.owner_id == viewer_id,
            _applications.c.listing_id == listing.id,
        )
    )


def viewer_pinned_ids_query(viewer_id: uuid.UUID, listing_ids: list[uuid.UUID]) -> Any:
    """The ids among ``listing_ids`` that ``viewer_id`` has saved."""
    return select(_applications.c.listing_id).where(
        _applications.c.owner_id == viewer_id,
        _applications.c.listing_id.in_(listing_ids),
    )


__all__ = [
    "CITY_ALIASES",
    "COARSE_BUCKETS",
    "bucket_of",
    "location_key",
    "precedence_sql",
    "same_posting",
    "same_posting_sql",
    "viewer_pinned_ids_query",
    "viewer_pinned_sql",
]
