"""LinkedIn through Apify actors: the ``ProviderSource`` half of collection (Story 2.3).

The run itself is started and polled through the ProviderRunner port by
``listings.service``; this module only builds each allowlisted actor's input and maps the
actor's raw dataset items to :class:`ListingDraft`. Raw items are never stored, and an item
that cannot be mapped is counted, never raised.

Actors (checked against the Apify Store pages and their input schemas, 2026-11-14):

* ``curious_coder/linkedin-jobs-scraper`` (primary, pay per result). Input: ``urls`` (public
  LinkedIn job-search URLs; one per role title and location, with ``f_JT`` for job types and
  ``f_TPR`` for the last week), ``limitPerSource``, ``scrapeCompany`` (false: fewer requests),
  ``splitByLocation`` (false), ``autoConvertToAiSearch`` (false since 2026-12-08: the classic
  guest search URL is scraped as built, so ``f_JT`` stays a URL filter and the keywords are
  never rewritten; a live probe showed no benefit from the AI search). It has no cookie or
  login input. Items: ``id``, ``link``, ``title``, ``companyName``, ``location`` (text),
  ``employmentType`` ("Internship", "Full-time", ...), ``postedAt`` ("YYYY-MM-DD"),
  ``expireAt`` (when available), ``descriptionText``, ``inputUrl`` (the search URL that
  produced the item). No workplace field.
* ``harvestapi/linkedin-job-search`` (fallback; input schema re-checked 2026-12-09).
  Input: ``searchQueries`` (the role titles), ``locations``, ``maxItems`` (per query and
  location pair), ``employmentType`` (enum ``full-time``, ``internship``, ...),
  ``postedLimit`` (``week``). Its optional ``cookie`` input is NEVER set, nor its run-wide
  ``workplaceType`` filter. Items: ``id``,
  ``linkedinUrl``, ``title``, ``company.name``, ``location.linkedinText``, ``employmentType``
  ("full_time", ...), ``workplaceType`` ("on_site", "remote", ...), ``workRemoteAllowed``,
  ``postedDate`` (ISO), ``expireAt`` (ISO), ``descriptionText``. No item says which search
  produced it.

Scope (2026-12-08): every run searches each role title in the Preferences locations (``India``
when there are none) AND worldwide-remote, at most ``MAX_SEARCHES`` searches in all (see
:func:`plan_searches`), the item budget split evenly per search.

The remote search. A live probe (2026-12-08) showed LinkedIn's guest search IGNORES the
Remote workplace filter ``f_WT=2`` (Worldwide, India, US and location "Remote" all returned
ordinary onsite jobs); the best shape was the keywords ``"<title> remote"`` in ``Worldwide``
(geoId ``92000000``), about half of whose items mention remote. So:

* curious_coder: keywords ``"<title> remote"``, location ``Worldwide``, ``geoId=92000000``,
  no ``f_WT``. Items whose ``inputUrl`` is such a remote search are KEPT only when the title,
  location or description mentions remote / work from home / wfh (whole words, any case)
  and none says "not remote" / "no remote"; the others are counted as rejected. A kept item
  whose title and location do not say remote gets " (Remote)" added to its location, so the
  feed's Remote filter finds it.
* harvestapi: NO remote search. Its schema says LinkedIn's job search cannot search
  worldwide (``92000000`` is unsupported) and its ``workplaceType`` filter would apply to
  the whole run, so the fallback searches the located places only (``remote_dropped`` is
  every title). Its items cannot be traced to a search, so an item whose own location
  text is remote-like ("Remote", "Worldwide", ...) gets the same keep-only-remote filter (its ``workplaceType`` "remote" or ``workRemoteAllowed`` also count as remote), and
  any item that is remote by ``workplaceType`` / ``workRemoteAllowed`` gets " (Remote)" on its
  location when it does not say so. Items located elsewhere are kept as they are.

``expireAt`` is LinkedIn's display expiry, NOT an application deadline, so it is not
mapped: ``deadline`` comes only from an explicit application-deadline field, which neither
actor provides today (always None). Expiry is by not-seen counts (Story 2.5).
"""

import logging
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import ValidationError

from app.ports.source_adapter import (
    MAX_COMPANY_CHARS,
    MAX_DESCRIPTION_CHARS,
    MAX_LOCATION_CHARS,
    MAX_SENIORITY_CHARS,
    MAX_TITLE_CHARS,
    JobType,
    ListingJobType,
    ListingDraft,
    SourceQuery,
)

logger = logging.getLogger("app.adapters.apify")

SOURCE = "linkedin"
CURIOUS_CODER = "curious_coder/linkedin-jobs-scraper"
HARVESTAPI = "harvestapi/linkedin-job-search"

# One run never fans out into more searches than this (role titles x (locations + remote)).
MAX_SEARCHES = 10
SEARCH_URL = "https://www.linkedin.com/jobs/search/"
JOB_URL = "https://www.linkedin.com/jobs/view/{}/"
# Searched when the Preferences name no location (any work mode: onsite, hybrid, remote).
DEFAULT_LOCATION = "India"
# The worldwide-remote search: curious_coder searches "<title> remote" in LinkedIn's
# "Worldwide" geo (``f_WT=2`` is ignored by the guest search, so it is not sent).
# harvestapi cannot search worldwide, so the fallback has no remote search.
WORLDWIDE = "Worldwide"
WORLDWIDE_GEO_ID = "92000000"
REMOTE_KEYWORD = "remote"
HARVEST_REMOTE_LOCATION = "Remote"
REMOTE_LABEL = " (Remote)"
# An item's text says it is remote / not remote (whole words, any case).
_REMOTE_MENTION_RE = re.compile(r"\b(?:remote|work[\s-]+from[\s-]+home|wfh)\b", re.IGNORECASE)
_NOT_REMOTE_RE = re.compile(r"\b(?:not|no)\s+remote\b", re.IGNORECASE)
# Words in a Preferences location that the remote search covers (case-insensitive): they
# are stripped from the location ("Remote, India" is searched as "India").
_REMOTE_LOCATION_RE = re.compile(
    r"\b(?:remote|worldwide|anywhere|work[\s-]+from[\s-]+home|wfh)\b", re.IGNORECASE
)
_EDGE_PUNCTUATION = " ,;:/|-\u2013\u2014()[]"
# LinkedIn's classic job-type filter codes.
_F_JT: dict[str, str] = {"internship": "I", "full_time": "F"}
_HARVEST_TYPES: dict[str, str] = {"internship": "internship", "full_time": "full-time"}
_JOB_ID_RE = re.compile(r"^[0-9]{1,30}$")

# Never sent, whatever the actor's schema allows: an input key (at any depth) or a query
# parameter of a generated URL containing one of these is refused.
FORBIDDEN_INPUT_WORDS: tuple[str, ...] = (
    "cookie",
    "li_at",
    "login",
    "password",
    "session",
    "jsessionid",
    "token",
)


# --------------------------------------------------------------------------- input


def clean_location(raw: str) -> str | None:
    """A Preferences location as searched: whitespace collapsed. One that names a remote
    word (``remote``, ``worldwide``, ``anywhere``, ``work from home``, ``wfh``; e.g.
    "Remote, India", "India (Remote)", "WFH Bangalore") has the word and the punctuation
    around it stripped: "India", "Bangalore". None when nothing is left (the remote search
    covers it) or the location is blank."""
    place = " ".join(raw.split())
    if _REMOTE_LOCATION_RE.search(place):
        place = _REMOTE_LOCATION_RE.sub(" ", place)
        place = re.sub(r"[(\[]\s*[)\]]", " ", place)  # brackets left empty
        place = re.sub(r"\s*([,;/|])[\s,;/|]*", r"\1 ", place)  # separators collapsed
        place = " ".join(place.split()).strip(_EDGE_PUNCTUATION)
        place = re.sub(r"^(?:in|from)\s+", "", place, flags=re.IGNORECASE)  # "Anywhere in X"
    return place or None


def _locations(query: SourceQuery) -> list[str]:
    """The located searches' places: the Preferences locations cleaned
    (:func:`clean_location`) and deduped case-insensitively, else ``India``."""
    seen: set[str] = set()
    places: list[str] = []
    for raw in query.locations:
        place = clean_location(raw)
        if place is None or place.casefold() in seen:
            continue
        seen.add(place.casefold())
        places.append(place)
    return places or [DEFAULT_LOCATION]


@dataclass(frozen=True)
class SearchPlan:
    """The searches one run makes: ``(title, location)`` pairs, location None being the
    worldwide-remote search, and what the :data:`MAX_SEARCHES` budget left out."""

    titles: tuple[str, ...]
    locations: tuple[str, ...]
    searches: tuple[tuple[str, str | None], ...]
    titles_dropped: int = 0
    locations_dropped: int = 0
    remote_dropped: int = 0

    @property
    def remote_titles(self) -> int:
        return sum(1 for _, place in self.searches if place is None)

    def counts(self) -> dict[str, int]:
        return {
            "searches": len(self.searches),
            "titles_dropped": self.titles_dropped,
            "locations_dropped": self.locations_dropped,
            "remote_dropped": self.remote_dropped,
        }


def plan_searches(query: SourceQuery) -> SearchPlan:
    """Every role title is searched at least once in a location, within
    :data:`MAX_SEARCHES`:

    1. Titles are deduped case-insensitively; past ``MAX_SEARCHES`` the rest are dropped.
    2. Each title gets every location plus the remote search when that fits
       (``titles x (locations + 1) <= MAX_SEARCHES``). Otherwise locations are dropped
       (the last ones first) down to one.
    3. If even one location plus the remote search for every title does not fit, every
       title keeps its located search and the remote search goes on as many titles as fit,
       the first ones first.
    """
    seen: set[str] = set()
    every_title: list[str] = []
    for raw in query.role_titles:
        title = " ".join(raw.split())
        if title and title.casefold() not in seen:
            seen.add(title.casefold())
            every_title.append(title)
    titles = every_title[:MAX_SEARCHES]
    every_location = _locations(query)
    if not titles:
        return SearchPlan((), tuple(every_location), ())
    count = len(titles)
    kept = max(1, min(len(every_location), MAX_SEARCHES // count - 1))
    locations = every_location[:kept]
    remote = min(count, MAX_SEARCHES - count * kept)
    searches: list[tuple[str, str | None]] = []
    for index, title in enumerate(titles):
        searches.extend((title, place) for place in locations)
        if index < remote:
            searches.append((title, None))
    return SearchPlan(
        titles=tuple(titles),
        locations=tuple(locations),
        searches=tuple(searches),
        titles_dropped=len(every_title) - count,
        locations_dropped=len(every_location) - kept,
        remote_dropped=count - remote,
    )


def _per_search(total: int, searches: int) -> int:
    """The item budget split evenly per search (Apify's ``maxItems`` caps the run total)."""
    return max(1, math.ceil(total / max(searches, 1)))


def _curious_coder_input(query: SourceQuery) -> dict[str, Any]:
    searches = plan_searches(query).searches
    job_types = ",".join(_F_JT[t] for t in query.job_types if t in _F_JT)
    urls: list[str] = []
    for title, location in searches:
        if location is None:
            params = {
                "keywords": f"{title} {REMOTE_KEYWORD}",
                "location": WORLDWIDE,
                "geoId": WORLDWIDE_GEO_ID,
            }
        else:
            params = {"keywords": title, "location": location}
        params["f_TPR"] = "r604800"  # posted in the last week
        if job_types:
            params["f_JT"] = job_types
        urls.append(f"{SEARCH_URL}?{urlencode(params)}")
    return {
        "urls": urls,
        "limitPerSource": _per_search(query.limit, len(urls)),
        "scrapeCompany": False,
        "splitByLocation": False,
        "autoConvertToAiSearch": False,
    }


def _harvest_places(plan: SearchPlan) -> list[str]:
    """harvestapi's places: the located ones only (it cannot search worldwide-remote)."""
    return list(plan.locations)


def _harvestapi_input(query: SourceQuery) -> dict[str, Any]:
    plan = plan_searches(query)
    titles = list(plan.titles)
    places = _harvest_places(plan)
    run_input: dict[str, Any] = {
        "searchQueries": titles,
        "locations": places,
        "maxItems": _per_search(query.limit, len(titles) * len(places)),
        "postedLimit": "week",
    }
    employment = [_HARVEST_TYPES[t] for t in query.job_types if t in _HARVEST_TYPES]
    if employment:
        run_input["employmentType"] = employment
    return run_input


# --------------------------------------------------------------------------- items


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _job_id(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        value = str(value)
    if isinstance(value, str) and _JOB_ID_RE.fullmatch(value.strip()):
        return value.strip()
    return None


def _when(value: Any) -> datetime | None:
    """An ISO date or datetime string, or epoch milliseconds, as an aware datetime."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        try:
            return datetime.fromtimestamp(value / 1000, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        if len(raw) == 10:
            return datetime.combine(date.fromisoformat(raw), datetime.min.time(), UTC)
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _job_type(value: Any) -> ListingJobType | None:
    if isinstance(value, list):
        value = next((v for v in value if isinstance(v, str)), None)
    if not isinstance(value, str):
        return None
    key = re.sub(r"[\s-]+", "_", value.strip().lower())
    if key == "internship":
        return "internship"
    if key in ("full_time", "fulltime"):
        return "full_time"
    if key in ("contract", "contractor", "temporary_contract"):
        return "contract"
    return None


def _draft(
    *,
    job_id: str | None,
    title: Any,
    company: Any,
    location: Any,
    job_type: Any,
    posted: Any,
    description: Any,
    seniority: Any = None,
) -> ListingDraft | None:
    if job_id is None:
        return None
    try:
        return ListingDraft(
            source=SOURCE,
            source_job_id=job_id,
            # The canonical job URL (from the numeric id): no tracking parameters.
            url=JOB_URL.format(job_id),
            title=_text(title, MAX_TITLE_CHARS),
            company_raw=_text(company, MAX_COMPANY_CHARS),
            location_raw=_text(location, MAX_LOCATION_CHARS),
            job_type=_job_type(job_type),
            description=_text(description, MAX_DESCRIPTION_CHARS),
            # LinkedIn's "Seniority level" ("Entry level", "Internship"): a fallback signal.
            seniority=_text(seniority, MAX_SENIORITY_CHARS),
            posted_at=_when(posted),
            deadline=None,  # no actor exposes an application deadline (expireAt is not one)
        )
    except ValidationError:
        return None


def _curious_coder_item(item: dict[str, Any]) -> ListingDraft | None:
    return _draft(
        job_id=_job_id(item.get("id")),
        title=item.get("title"),
        company=item.get("companyName"),
        location=item.get("location"),
        job_type=item.get("employmentType"),
        posted=item.get("postedAt") or item.get("postedAtTimestamp"),
        description=item.get("descriptionText"),
        seniority=item.get("seniorityLevel"),
    )


def _harvestapi_item(item: dict[str, Any]) -> ListingDraft | None:
    company = item.get("company")
    location = item.get("location")
    if isinstance(location, dict):
        parsed = location.get("parsed")
        location = location.get("linkedinText") or (
            parsed.get("text") if isinstance(parsed, dict) else None
        )
    return _draft(
        job_id=_job_id(item.get("id")),
        title=item.get("title"),
        company=company.get("name") if isinstance(company, dict) else item.get("companyName"),
        location=location,
        job_type=item.get("employmentType"),
        posted=item.get("postedDate"),
        description=item.get("descriptionText"),
        seniority=item.get("experienceLevel") or item.get("seniorityLevel"),
    )


# --------------------------------------------------------------------------- remote filter


def is_remote_search_url(url: Any) -> bool:
    """Whether a curious_coder ``inputUrl`` is the worldwide-remote search: keywords ending
    in " remote" with the Worldwide ``geoId``."""
    if not isinstance(url, str):
        return False
    try:
        params = dict(parse_qsl(urlsplit(url).query))
    except ValueError:
        return False
    keywords = " ".join(params.get("keywords", "").split()).casefold()
    return (
        params.get("geoId") == WORLDWIDE_GEO_ID
        and keywords.endswith(f" {REMOTE_KEYWORD}")
    )


def _says_remote(*texts: str) -> bool:
    return any(_REMOTE_MENTION_RE.search(t) for t in texts)


def _with_remote_label(draft: ListingDraft) -> ListingDraft:
    """The draft, its location marked " (Remote)" unless its title or location says so."""
    if _says_remote(draft.title, draft.location_raw):
        return draft
    location = draft.location_raw[: MAX_LOCATION_CHARS - len(REMOTE_LABEL)].rstrip()
    labelled = f"{location}{REMOTE_LABEL}" if location else HARVEST_REMOTE_LOCATION
    return draft.model_copy(update={"location_raw": labelled})


def _remote_only(draft: ListingDraft, *, remote_flag: bool = False) -> ListingDraft | None:
    """A remote-search item kept only when it is remote: ``remote_flag`` (the actor says
    so), or its title, location or description mentions remote and none says "not
    remote" / "no remote". Kept, its location is labelled (:func:`_with_remote_label`)."""
    texts = (draft.title, draft.location_raw, draft.description)
    if not remote_flag and (
        not _says_remote(*texts) or any(_NOT_REMOTE_RE.search(t) for t in texts)
    ):
        return None
    return _with_remote_label(draft)


def _curious_coder_remote(item: dict[str, Any], draft: ListingDraft) -> ListingDraft | None:
    if not is_remote_search_url(item.get("inputUrl")):
        return draft
    return _remote_only(draft)


def _harvestapi_remote(item: dict[str, Any], draft: ListingDraft) -> ListingDraft | None:
    workplace = item.get("workplaceType")
    remote_flag = (
        isinstance(workplace, str) and workplace.strip().casefold() == REMOTE_KEYWORD
    ) or item.get("workRemoteAllowed") is True
    if _REMOTE_LOCATION_RE.search(draft.location_raw):
        # Located "Remote" / "Worldwide": most likely the remote half of the run.
        return _remote_only(draft, remote_flag=remote_flag)
    return _with_remote_label(draft) if remote_flag else draft


_ACTORS: dict[
    str,
    tuple[
        Callable[[SourceQuery], dict[str, Any]],
        Callable[[dict[str, Any]], ListingDraft | None],
        Callable[[dict[str, Any], ListingDraft], ListingDraft | None],
    ],
] = {
    CURIOUS_CODER: (_curious_coder_input, _curious_coder_item, _curious_coder_remote),
    HARVESTAPI: (_harvestapi_input, _harvestapi_item, _harvestapi_remote),
}

SUPPORTED_ACTORS: tuple[str, ...] = tuple(_ACTORS)


def _mapping(actor: str):  # noqa: ANN202
    try:
        return _ACTORS[actor]
    except KeyError:
        raise ValueError(f"no LinkedIn mapping for actor {actor!r}") from None


def _forbidden(name: str) -> bool:
    lowered = name.lower()
    return any(word in lowered for word in FORBIDDEN_INPUT_WORDS)


def check_no_credentials(value: Any, path: str = "input") -> None:
    """Raise ``ValueError`` when ``value`` holds a credential-like key at any depth, or a URL
    string whose query has a credential-like parameter."""
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or _forbidden(key):
                raise ValueError(f"credential-like field {key!r} in the actor input ({path})")
            check_no_credentials(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            check_no_credentials(item, f"{path}[{index}]")
    elif isinstance(value, str) and value.lower().startswith(("http://", "https://")):
        for name, _ in parse_qsl(urlsplit(value).query, keep_blank_values=True):
            if _forbidden(name):
                raise ValueError(f"credential-like URL parameter {name!r} ({path})")


def run_input(actor: str, query: SourceQuery) -> dict[str, Any]:
    """The input for ``actor``; never contains a cookie, login or session field (checked)."""
    built = _mapping(actor)[0](query)
    check_no_credentials(built)
    return built


def search_counts(actor: str, query: SourceQuery) -> dict[str, int]:
    """What the run searches and what the ``MAX_SEARCHES`` budget left out (ops counts):
    ``searches``, ``titles_dropped``, ``locations_dropped``, ``remote_dropped`` (titles
    without the remote search)."""
    _mapping(actor)
    plan = plan_searches(query)
    counts = plan.counts()
    if actor == HARVESTAPI:
        places = _harvest_places(plan)
        counts["searches"] = len(plan.titles) * len(places)
        if HARVEST_REMOTE_LOCATION not in places:
            counts["remote_dropped"] = len(plan.titles)
    return counts


@dataclass(frozen=True)
class MappedItems:
    """A dataset mapped: the drafts, the items that could not be mapped (``unmappable``)
    and the remote-search items that are not remote (``not_remote``)."""

    drafts: list[ListingDraft]
    unmappable: int
    not_remote: int


def map_items(actor: str, items: Iterable[Any]) -> MappedItems:
    """Every item mapped (see :func:`drafts_from_items`), with the rejections split."""
    _, to_draft, remote_filter = _mapping(actor)
    drafts: dict[str, ListingDraft] = {}
    unmappable = not_remote = 0
    for item in items:
        mapped = to_draft(item) if isinstance(item, dict) else None
        if mapped is None:
            unmappable += 1
            continue
        kept = remote_filter(item, mapped)  # type: ignore[arg-type]
        if kept is None:
            not_remote += 1
        else:
            drafts.setdefault(kept.source_job_id, kept)
    return MappedItems(list(drafts.values()), unmappable, not_remote)


def drafts_from_items(
    actor: str, items: Iterable[Any]
) -> tuple[list[ListingDraft], int]:
    """``(drafts, rejected_count)``. An item that is not an object, has no LinkedIn job id or
    title, or fails ``ListingDraft`` validation is counted as rejected, and so is an item of
    the remote search that is not remote (the port has one rejected count; the split is
    logged as ``linkedin_items_mapped``). A job id seen twice in one dataset is kept once
    (not counted as rejected)."""
    mapped = map_items(actor, items)
    logger.info(
        "linkedin_items_mapped",
        extra={
            "drafts": len(mapped.drafts),
            "unmappable": mapped.unmappable,
            "not_remote": mapped.not_remote,
        },
    )
    return mapped.drafts, mapped.unmappable + mapped.not_remote


class ApifyLinkedInSource:
    """The ``ProviderSource`` for LinkedIn (``source='linkedin'``)."""

    source = SOURCE

    def run_input(self, actor: str, query: SourceQuery) -> dict[str, Any]:
        return run_input(actor, query)

    def search_counts(self, actor: str, query: SourceQuery) -> dict[str, int]:
        return search_counts(actor, query)

    def drafts_from_items(
        self, actor: str, items: list[dict[str, Any]]
    ) -> tuple[list[ListingDraft], int]:
        return drafts_from_items(actor, items)

    def __repr__(self) -> str:
        return "ApifyLinkedInSource()"
