"""Naukri and Wellfound through Apify actors on the Student's own key: the
``PersonalProviderSource`` half of personal collection (spec-personal-sources).

As for LinkedIn, ``listings.service`` starts and polls the run through the ProviderRunner
port; this module builds each actor's input from a :class:`SourceQuery` and maps the
dataset items to :class:`ListingDraft`. Every item first loses its contact fields
(:func:`app.adapters.privacy.strip_contacts`), and description text loses e-mail addresses
and phone numbers, so no contact data reaches a draft. Raw items are never stored, and an
item that cannot be mapped is counted, never raised. No input ever holds a cookie, login or
session field (the LinkedIn check runs on every input).

* Naukri, ``blackfalcondata/naukri-jobs-feed`` (pay per event: USD 0.001 a run + 0.0002 a
  job; shapes checked on live runs, 2026-12-16). Input: ``searchQueries`` (at most two role
  titles), ``location`` (one Indian place, omitted for all of India), ``experienceMin`` /
  ``experienceMax``, ``freshness`` 7, ``sortBy`` date, ``roleCategoryIds`` ["1028"]
  (software development), ``maxResults`` 100, ``fetchDetails`` false, ``descriptionFormat``
  text, ``descriptionMaxLength`` 500. Never ``compact``. With ``query.state_salt`` (spec-
  refresh-incremental) also ``incremental`` true and a ``stateKey``: the actor then emits only
  new or changed jobs, its state kept in the Apify account that runs it (the Student's own).
* Wellfound, ``blackfalcondata/wellfound-scraper`` (USD 0.005 a start, two starts a run, +
  0.00079 a job; about two minutes a run). Input: ``query`` (one role title), ``location``
  ["india"], ``experienceLevel`` entry, ``fromDate`` (``query.since``, else 14 days back),
  ``maxResults`` 30, ``descriptionFormat`` text, ``descriptionMaxLength`` 500. Its
  description is Markdown. With ``query.state_salt`` also ``incrementalMode`` true and a
  ``stateKey`` (checked live: only the postings emitted are marked seen, so a limited run is
  continued by the next one).
"""

import hashlib
import json
import logging
import math
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from app.adapters.apify.linkedin_source import check_no_credentials, clean_location
from app.adapters.job_boards import text as t
from app.adapters.privacy import clip, markdown_to_text, scrub_contacts, scrub_fields, strip_contacts
from app.ports.source_adapter import (
    MAX_SALARY_CHARS,
    MAX_STATED_MAX_YEARS,
    MAX_STATED_MIN_YEARS,
    MAX_URL_CHARS,
    NAUKRI_SOURCE,
    WELLFOUND_SOURCE,
    ListingDraft,
    ListingJobType,
    SourceQuery,
)

logger = logging.getLogger("app.adapters.apify")

NAUKRI_ACTOR = "blackfalcondata/naukri-jobs-feed"
WELLFOUND_ACTOR = "blackfalcondata/wellfound-scraper"

NAUKRI_MAX_RESULTS = 100
NAUKRI_MAX_QUERIES = 2
NAUKRI_SOFTWARE_CATEGORY = "1028"
NAUKRI_FRESHNESS_DAYS = 7
# The experience asked for when the Preferences say "Any" (a student's search stays junior).
NAUKRI_DEFAULT_MAX_EXPERIENCE = 2
# The parts of a Naukri input that define WHICH jobs the actor searches (what a state key is
# scoped to); the size and format options are not part of it.
NAUKRI_SEARCH_KEYS = (
    "searchQueries",
    "location",
    "experienceMin",
    "experienceMax",
    "freshness",
    "roleCategoryIds",
)
WELLFOUND_MAX_RESULTS = 30
WELLFOUND_SEARCH_KEYS = ("query", "location", "experienceLevel", "fromDate")
WELLFOUND_WINDOW_DAYS = 14
WELLFOUND_DEFAULT_QUERY = "software engineer"
DESCRIPTION_MAX_LENGTH = 500

CONSULTANT_LABEL = " (consultant)"
_JOB_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NOT_INDIA_PLACE = frozenset({"india", "all india", "anywhere in india", "pan india"})


# --------------------------------------------------------------------------- shared


def _titles(query: SourceQuery, limit: int) -> tuple[list[str], int]:
    seen: set[str] = set()
    titles: list[str] = []
    for raw in query.role_titles:
        title = " ".join(raw.split())
        if title and title.casefold() not in seen:
            seen.add(title.casefold())
            titles.append(title)
    return titles[:limit], max(0, len(titles) - limit)


def _place(query: SourceQuery) -> str | None:
    """The first Preferences location that names an Indian place (its first segment:
    "Bengaluru, Karnataka" is "Bengaluru"); None for all of India or remote."""
    for raw in query.locations:
        cleaned = clean_location(raw)
        if cleaned is None:
            continue
        first = cleaned.split(",")[0].strip()
        if first and first.casefold() not in _NOT_INDIA_PLACE:
            return first
    return None


def _job_id(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip()
    return text if _JOB_ID.fullmatch(text) else None


def _years(value: Any, limit: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0 or value > limit:
        return None
    return int(value)


def stated_experience(low: Any, high: Any) -> tuple[int | None, int | None]:
    """A source's experience range as a draft takes it: a minimum in 0-15, a maximum in
    0-20 and not below the minimum; a maximum without a usable minimum is dropped."""
    minimum = _years(low, MAX_STATED_MIN_YEARS)
    maximum = _years(high, MAX_STATED_MAX_YEARS)
    if minimum is None or (maximum is not None and maximum < minimum):
        return minimum, None
    return minimum, maximum


def _http_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if not url or len(url) > MAX_URL_CHARS or any(c.isspace() for c in url):
        return None
    try:
        parts = urlsplit(url)
        return url if parts.scheme in ("http", "https") and parts.hostname else None
    except ValueError:  # "https://[bad/x"
        return None


def excerpt_text(value: str) -> str:
    """Description text as a draft takes it: contact data removed, at most what the actor
    was asked for (the stored excerpt is cut again by ``listings.description``)."""
    return scrub_contacts(clip(value))[: DESCRIPTION_MAX_LENGTH * 4]


_NO_SALARY = re.compile(r"^(?:not (?:disclosed|specified|mentioned)|undisclosed|n/?a|-)\b", re.I)


def _salary(value: Any) -> str:
    """The pay text, or "" for none ("Not disclosed by recruiter", "Not specified")."""
    text = t.clean(value, MAX_SALARY_CHARS)
    return "" if not text or _NO_SALARY.match(text) else text


def _job_type(value: Any) -> ListingJobType | None:
    key = re.sub(r"[\s_-]", "", str(value or "")).casefold()
    if "intern" in key:
        return "internship"
    if key in ("fulltime", "permanent", "fulltimepermanent"):
        return "full_time"
    if key in ("contract", "contractual", "contractor"):
        return "contract"
    return None


def _draft(**fields: Any) -> ListingDraft | None:
    """A draft from ``fields`` with contact data scrubbed from every text field and the link
    (:func:`app.adapters.privacy.scrub_fields`); None when unusable."""
    scrubbed = scrub_fields(fields)
    if scrubbed is None:
        return None
    try:
        return ListingDraft(**scrubbed)
    except ValidationError:
        return None


def _checked(run_input: dict[str, Any]) -> dict[str, Any]:
    check_no_credentials(run_input)
    return run_input


def _mapped(
    items: Iterable[Any], mapper: Callable[[dict[str, Any]], ListingDraft | None]
) -> tuple[list[ListingDraft], int]:
    drafts: dict[str, ListingDraft] = {}
    rejected = 0
    for raw in items:
        try:
            item = strip_contacts(raw) if isinstance(raw, dict) else None
            draft = mapper(item) if isinstance(item, dict) else None
        except Exception:  # noqa: BLE001 - one hostile row (a 10**400 figure) is one rejected row
            draft = None
        if draft is None:
            rejected += 1
        else:
            drafts.setdefault(draft.source_job_id, draft)
    return list(drafts.values()), rejected


# --------------------------------------------------------------------------- Naukri


def naukri_input(query: SourceQuery) -> dict[str, Any]:
    titles, _ = _titles(query, NAUKRI_MAX_QUERIES)
    if not titles:
        raise ValueError("Naukri needs at least one role title")
    bucket = query.max_experience_years
    run_input: dict[str, Any] = {
        "searchQueries": titles,
        "experienceMin": 0,
        "experienceMax": max(1, bucket) if bucket is not None else NAUKRI_DEFAULT_MAX_EXPERIENCE,
        "freshness": NAUKRI_FRESHNESS_DAYS,
        "sortBy": "date",
        "roleCategoryIds": [NAUKRI_SOFTWARE_CATEGORY],
        "maxResults": min(NAUKRI_MAX_RESULTS, query.limit),
        "fetchDetails": False,
        "descriptionFormat": "text",
        "descriptionMaxLength": DESCRIPTION_MAX_LENGTH,
    }
    place = _place(query)
    if place is not None:
        run_input["location"] = place
    if query.state_salt is not None:
        run_input["incremental"] = True
        run_input["stateKey"] = naukri_state_key(query.state_salt, run_input, query.job_types)
    return _checked(run_input)


def _folded(value: Any) -> Any:
    """A search value with case and spacing removed (so "Backend  Developer" and "backend
    developer" are one search); lists keep their order."""
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    if isinstance(value, list):
        return [_folded(v) for v in value]
    return value


def _state_key(salt: str, search: dict[str, Any], job_types: Iterable[str]) -> str:
    """``cl-`` and 32 hex digits of SHA-256 over ``salt``, the folded ``search`` and the
    Student's job types. The job types are part of it because the actor cannot filter by them:
    jobs of a type the Student did not want were emitted (so marked seen) and dropped, and
    would never come back when they widen the preference; a new key reads them again."""
    payload = [salt, {k: _folded(v) for k, v in sorted(search.items())}, sorted(set(job_types))]
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return f"cl-{digest[:32]}"


def naukri_state_key(
    salt: str, run_input: dict[str, Any], job_types: Iterable[str] = ()
) -> str:
    """The Naukri actor's incremental state key (:func:`_state_key`) over the caller's
    ``salt`` (the Student, when the source was turned on, the last lost run) and the search
    itself (:data:`NAUKRI_SEARCH_KEYS`). Stable while nothing changes: only case and spacing of
    titles and place are ignored. A changed role title (or their order), place, experience cap
    or job types is a new key, so a new search starts a fresh state. Never holds an id, a title
    or a place in clear."""
    search = {key: run_input[key] for key in NAUKRI_SEARCH_KEYS if key in run_input}
    return _state_key(salt, search, job_types)


def _naukri_locations(item: dict[str, Any]) -> list[object]:
    labels = [
        entry.get("label")
        for entry in item.get("locations") or []
        if isinstance(entry, dict) and isinstance(entry.get("label"), str)
    ]
    if labels:
        return labels
    location = item.get("location")
    return [location] if isinstance(location, str) else []


def naukri_item(item: dict[str, Any]) -> ListingDraft | None:
    job_id = _job_id(item.get("jobId"))
    url = (
        _http_url(item.get("companyApplyUrl"))
        or _http_url(item.get("applyRedirectUrl"))
        or _http_url(item.get("portalUrl"))
    )
    if job_id is None or url is None:
        return None
    company = t.company(item.get("companyName"))
    if item.get("consultant") is True and company:
        company = f"{company[: 200 - len(CONSULTANT_LABEL)].rstrip()}{CONSULTANT_LABEL}"
    mode = str(item.get("wfhType") or "").casefold()
    locations = _naukri_locations(item)
    if mode == "hybrid" and not any("hybrid" in str(p).casefold() for p in locations):
        locations = ["Hybrid", *locations]
    low, high = stated_experience(item.get("minimumExperience"), item.get("maximumExperience"))
    job_type = _job_type(item.get("jobType"))
    if job_type is None and item.get("internship"):
        job_type = "internship"
    description = item.get("descriptionSnippet") or item.get("description")
    return _draft(
        source=NAUKRI_SOURCE,
        source_job_id=job_id,
        url=url,
        title=t.title(item.get("title")),
        company_raw=company,
        location_raw=t.join_locations(locations, remote=mode == "remote"),
        job_type=job_type,
        description=excerpt_text(description) if isinstance(description, str) else "",
        posted_at=t.sane_posted_at(t.parse_datetime(item.get("createdDate"))),
        salary=_salary(item.get("salary")),
        experience_min_years=low,
        experience_max_years=high,
    )


def naukri_drafts(items: Iterable[Any]) -> tuple[list[ListingDraft], int]:
    """``(drafts, rejected)``. A repost whose original (``repostOfId``) is in the same
    dataset is dropped as a duplicate (not counted as rejected)."""
    items = [i for i in items]
    ids = {str(i.get("jobId")) for i in items if isinstance(i, dict) and i.get("jobId")}
    kept = [
        i
        for i in items
        if not (
            isinstance(i, dict)
            and i.get("isRepost") is True
            and i.get("repostOfId") is not None
            and str(i.get("repostOfId")) in ids
        )
    ]
    return _mapped(kept, naukri_item)


# --------------------------------------------------------------------------- Wellfound


def _utc_today() -> datetime:
    return datetime.now(UTC)


def wellfound_input(query: SourceQuery) -> dict[str, Any]:
    titles, _ = _titles(query, 1)
    since = query.since or (_utc_today() - timedelta(days=WELLFOUND_WINDOW_DAYS)).date()
    run_input: dict[str, Any] = {
        "query": titles[0] if titles else WELLFOUND_DEFAULT_QUERY,
        "location": ["india"],
        "experienceLevel": "entry",
        "fromDate": since.isoformat(),
        "maxResults": min(WELLFOUND_MAX_RESULTS, query.limit),
        "descriptionFormat": "text",
        "descriptionMaxLength": DESCRIPTION_MAX_LENGTH,
    }
    if query.state_salt is not None:
        # The actor then emits (and charges for) only postings it has not emitted under this
        # key, so a run that stopped at its limit is continued by the next one.
        run_input["incrementalMode"] = True
        run_input["stateKey"] = wellfound_state_key(query.state_salt, run_input, query.job_types)
    return _checked(run_input)


def wellfound_state_key(
    salt: str, run_input: dict[str, Any], job_types: Iterable[str] = ()
) -> str:
    """The Wellfound actor's incremental state key (:func:`_state_key`) over the caller's
    ``salt`` and the search (:data:`WELLFOUND_SEARCH_KEYS`, including ``fromDate``: the actor
    treats a changed filter as a new universe, so the date is held still for the life of a
    key; the caller rotates the date and the key together)."""
    search = {key: run_input[key] for key in WELLFOUND_SEARCH_KEYS if key in run_input}
    return _state_key(salt, search, job_types)


def _wellfound_remote(item: dict[str, Any]) -> bool:
    kind = str(item.get("remoteKind") or "").casefold()
    return item.get("remote") is True or kind in ("remote", "remote_only", "fully_remote")


def wellfound_item(item: dict[str, Any]) -> ListingDraft | None:
    job_id = _job_id(item.get("id"))
    url = _http_url(item.get("portalUrl")) or _http_url(item.get("detailUrl"))
    if job_id is None or url is None:
        return None
    names = item.get("locationNames")
    locations: list[object] = [n for n in names if isinstance(n, str)] if isinstance(names, list) else []
    low, high = stated_experience(item.get("yearsExperienceMin"), item.get("yearsExperienceMax"))
    return _draft(
        source=WELLFOUND_SOURCE,
        source_job_id=job_id,
        url=url,
        title=t.title(item.get("title")),
        company_raw=t.company(item.get("companyName")),
        location_raw=t.join_locations(locations, remote=_wellfound_remote(item)),
        job_type=_job_type(item.get("jobType")),
        description=excerpt_text(markdown_to_text(item.get("description"))),
        posted_at=t.sane_posted_at(t.parse_datetime(item.get("postedAt"))),
        salary=_salary(item.get("compensation")),
        experience_min_years=low,
        experience_max_years=high,
    )


def wellfound_drafts(items: Iterable[Any]) -> tuple[list[ListingDraft], int]:
    return _mapped(items, wellfound_item)


# --------------------------------------------------------------------------- the sources


class _PersonalSource:
    source: str
    actor: str
    # How many role titles one run searches (the counts ops records).
    max_titles: int = 1
    _input: Callable[[SourceQuery], dict[str, Any]]
    _drafts: Callable[[Iterable[Any]], tuple[list[ListingDraft], int]]

    def _check(self, actor: str) -> None:
        if actor != self.actor:
            raise ValueError(f"no {self.source} mapping for actor {actor!r}")

    def run_input(self, actor: str, query: SourceQuery) -> dict[str, Any]:
        self._check(actor)
        return type(self)._input(query)

    def search_counts(self, actor: str, query: SourceQuery) -> dict[str, int]:
        self._check(actor)
        titles, dropped = _titles(query, self.max_titles)
        return {"searches": max(1, len(titles)), "titles_dropped": dropped}

    def drafts_from_items(
        self, actor: str, items: list[dict[str, Any]]
    ) -> tuple[list[ListingDraft], int]:
        self._check(actor)
        drafts, rejected = type(self)._drafts(items)
        logger.info(
            "personal_items_mapped",
            extra={"source": self.source, "drafts": len(drafts), "unmappable": rejected},
        )
        return drafts, rejected

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


class ApifyNaukriSource(_PersonalSource):
    source = NAUKRI_SOURCE
    actor = NAUKRI_ACTOR
    max_titles = NAUKRI_MAX_QUERIES
    _input = staticmethod(naukri_input)
    _drafts = staticmethod(naukri_drafts)


class ApifyWellfoundSource(_PersonalSource):
    source = WELLFOUND_SOURCE
    actor = WELLFOUND_ACTOR
    _input = staticmethod(wellfound_input)
    _drafts = staticmethod(wellfound_drafts)
