"""Mappings from each ATS's public job-board API to :class:`Posting` (shapes verified with
real calls on 2026-12-14; fixtures in ``tests/fixtures/job_boards``). An item that cannot be
mapped (no id, title or http URL) is skipped and counted, never raised. Raw items are never
kept.

* greenhouse -- ``GET boards-api.greenhouse.io/v1/boards/{slug}/jobs`` (no content; details
  ``/jobs/{id}`` give the entity-escaped HTML ``content``).
* lever -- ``GET api.lever.co/v0/postings/{slug}?mode=json`` (an array; ``descriptionPlain``).
* ashby -- ``GET api.ashbyhq.com/posting-api/job-board/{slug}`` (``jobs``; ``isListed``).
* smartrecruiters -- ``GET api.smartrecruiters.com/v1/companies/{slug}/postings`` (pages of
  100, no description; detail ``/postings/{id}`` has ``jobAd.sections``).
* workable -- ``GET apply.workable.com/api/v1/widget/accounts/{slug}?details=true``.
"""

import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from app.adapters.job_boards import text as t
from app.ports.job_board import Board, Posting
from app.ports.source_adapter import MAX_SENIORITY_CHARS, JobType, ListingDraft

GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards"
LEVER_API = "https://api.lever.co/v0/postings"
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board"
SMARTRECRUITERS_API = "https://api.smartrecruiters.com/v1/companies"
WORKABLE_API = "https://apply.workable.com/api/v1/widget/accounts"
SMARTRECRUITERS_PAGE = 100
SMARTRECRUITERS_MAX_PAGES = 10


def slug_path(slug: str) -> str:
    return quote(slug, safe="")


_INTERN_TITLE = re.compile(r"\b(intern|internship|interns)\b", re.IGNORECASE)


def employment_job_type(value: object, title: str = "") -> JobType | None:
    """``internship`` when the employment type or the title says intern; ``full_time`` for a
    full-time / permanent type; otherwise None."""
    text = re.sub(r"[\s_-]", "", str(value or "")).casefold()
    if "intern" in text or _INTERN_TITLE.search(title):
        return "internship"
    if text in ("fulltime", "permanent", "full", "regular"):
        return "full_time"
    return None


def make_posting(
    *,
    source: str,
    job_id: object,
    url: object,
    title: object,
    company: str,
    locations: list[object],
    remote: bool,
    job_type: JobType | None,
    posted_at: object,
    description: str = "",
    entry_level: bool = False,
    needs_detail: bool = False,
    seniority: object = "",
) -> Posting | None:
    """A :class:`Posting`, or None when the item cannot be a valid draft."""
    clean_id = t.job_id(job_id)
    clean_title = t.title(title)
    if not clean_id or not clean_title or not isinstance(url, str):
        return None
    try:
        draft = ListingDraft(
            source=source,
            source_job_id=clean_id,
            url=url.strip(),
            title=clean_title,
            company_raw=t.company(company),
            location_raw=t.join_locations(locations, remote=remote),
            job_type=job_type,
            description=description,
            posted_at=t.parse_datetime(posted_at),
            # The board's own level label: a fallback signal for the experience extractor.
            seniority=t.clean(seniority, MAX_SENIORITY_CHARS),
        )
    except ValidationError:
        return None
    return Posting(draft=draft, remote=remote, entry_level=entry_level, needs_detail=needs_detail)


def _mapped(items: list[Any], mapper: Callable[[Any], Posting | None]) -> list[Posting]:
    out: list[Posting] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        posting = mapper(item)
        if posting is not None:
            out.append(posting)
    return out


# --------------------------------------------------------------------------- greenhouse


def greenhouse_url(board: Board) -> str:
    return f"{GREENHOUSE_API}/{slug_path(board.slug)}/jobs"


def greenhouse_detail_url(board: Board, job_id: str) -> str:
    return f"{GREENHOUSE_API}/{slug_path(board.slug)}/jobs/{quote(job_id, safe='')}"


def map_greenhouse(board: Board, payload: Any) -> list[Posting]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("greenhouse: no jobs list")

    def one(job: dict[str, Any]) -> Posting | None:
        title = str(job.get("title") or "")
        location = (job.get("location") or {}).get("name") if isinstance(
            job.get("location"), dict
        ) else None
        offices = [o.get("location") or o.get("name") for o in job.get("offices") or []
                   if isinstance(o, dict)]
        text = " ".join(str(x) for x in [location, *offices] if x).casefold()
        description = (
            t.html_to_text(job.get("content"), unescape_first=True) if job.get("content") else ""
        )
        return make_posting(
            source="greenhouse",
            job_id=f"{board.slug}:{job.get('id')}" if job.get("id") is not None else None,
            url=job.get("absolute_url"),
            title=title,
            company=board.company_name,
            locations=[location, *offices],
            remote="remote" in text,
            job_type=employment_job_type(None, title),
            posted_at=job.get("first_published") or job.get("updated_at"),
            description=description,
            needs_detail=not description,
        )

    return _mapped(jobs, one)


def greenhouse_description(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    return t.html_to_text(payload.get("content"), unescape_first=True)


# --------------------------------------------------------------------------- lever


def lever_url(board: Board) -> str:
    return f"{LEVER_API}/{slug_path(board.slug)}"


def map_lever(board: Board, payload: Any) -> list[Posting]:
    if not isinstance(payload, list):
        raise ValueError("lever: not a list")

    def one(job: dict[str, Any]) -> Posting | None:
        categories = job.get("categories") if isinstance(job.get("categories"), dict) else {}
        title = str(job.get("text") or "")
        all_locations = categories.get("allLocations") or []
        remote = str(job.get("workplaceType") or "").casefold() == "remote"
        description = t.html_to_text(job.get("descriptionPlain") or job.get("description"))
        # Each list keeps its heading ("Requirements") so the stored description can find it.
        extra = "\n\n".join(
            "\n".join(
                part
                for part in (t.clean(item.get("text"), 200), t.html_to_text(item.get("content")))
                if part
            )
            for item in job.get("lists") or []
            if isinstance(item, dict)
        )
        return make_posting(
            source="lever",
            job_id=f"{board.slug}:{job.get('id')}" if job.get("id") else None,
            url=job.get("hostedUrl"),
            title=title,
            company=board.company_name,
            locations=[categories.get("location"),
                       *(all_locations if isinstance(all_locations, list) else [])],
            remote=remote,
            job_type=employment_job_type(categories.get("commitment"), title),
            posted_at=job.get("createdAt"),
            description=f"{description}\n\n{extra}".strip()[: t.MAX_DESCRIPTION_CHARS],
        )

    return _mapped(payload, one)


# --------------------------------------------------------------------------- ashby


def ashby_url(board: Board) -> str:
    return f"{ASHBY_API}/{slug_path(board.slug)}"


def map_ashby(board: Board, payload: Any) -> list[Posting]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("ashby: no jobs list")

    def one(job: dict[str, Any]) -> Posting | None:
        if job.get("isListed") is False:
            return None
        title = str(job.get("title") or "")
        secondary = [
            s.get("location") if isinstance(s, dict) else s
            for s in job.get("secondaryLocations") or []
        ]
        address = job.get("address") if isinstance(job.get("address"), dict) else {}
        postal = address.get("postalAddress") if isinstance(address.get("postalAddress"), dict) \
            else {}
        country = postal.get("addressCountry")
        location = job.get("location")
        locations: list[object] = [location, *secondary]
        if country and str(country).casefold() not in str(location or "").casefold():
            locations.append(country)
        remote = bool(job.get("isRemote")) or str(job.get("workplaceType") or "").casefold() \
            == "remote"
        employment = job.get("employmentType")
        return make_posting(
            source="ashby",
            job_id=f"{board.slug}:{job.get('id')}" if job.get("id") else None,
            url=job.get("jobUrl"),
            title=title,
            company=board.company_name,
            locations=locations,
            remote=remote,
            job_type=employment_job_type(employment, title),
            posted_at=job.get("publishedAt"),
            description=t.html_to_text(job.get("descriptionPlain") or job.get("descriptionHtml")),
            entry_level=str(employment or "").casefold() == "intern",
        )

    return _mapped(jobs, one)


# --------------------------------------------------------------------------- smartrecruiters

_SR_ENTRY = ("internship", "entry_level", "entry level", "associate")


def smartrecruiters_url(board: Board) -> str:
    return f"{SMARTRECRUITERS_API}/{slug_path(board.slug)}/postings"


def smartrecruiters_detail_url(board: Board, posting_id: str) -> str:
    return f"{smartrecruiters_url(board)}/{quote(posting_id, safe='')}"


def smartrecruiters_page(payload: Any) -> tuple[list[Any], int]:
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), list):
        raise ValueError("smartrecruiters: no content list")
    total = payload.get("totalFound")
    return payload["content"], int(total) if isinstance(total, int) else 0


def map_smartrecruiters(board: Board, items: list[Any]) -> list[Posting]:
    def one(job: dict[str, Any]) -> Posting | None:
        title = str(job.get("name") or "")
        location = job.get("location") if isinstance(job.get("location"), dict) else {}
        full = location.get("fullLocation") or ", ".join(
            str(x) for x in (location.get("city"), location.get("country")) if x
        )
        country = str(location.get("country") or "").casefold()
        # ``fullLocation`` reads "Bengaluru, , India"; tidy the empty region out.
        full = ", ".join(p.strip() for p in str(full).split(",") if p.strip())
        if country == "in" and "india" not in full.casefold():
            full = f"{full}, India" if full else "India"
        remote = bool(location.get("remote"))
        experience = job.get("experienceLevel") if isinstance(job.get("experienceLevel"), dict) \
            else {}
        experience_id = str(experience.get("id") or experience.get("label") or "").casefold()
        employment = job.get("typeOfEmployment") if isinstance(job.get("typeOfEmployment"), dict) \
            else {}
        job_id = job.get("id")
        return make_posting(
            source="smartrecruiters",
            job_id=f"{board.slug}:{job_id}" if job_id else None,
            url=f"https://jobs.smartrecruiters.com/{slug_path(board.slug)}/{job_id}",
            title=title,
            company=board.company_name,
            locations=[full],
            remote=remote,
            job_type="internship" if "intern" in experience_id
            else employment_job_type(employment.get("id") or employment.get("label"), title),
            posted_at=job.get("releasedDate"),
            entry_level=any(marker in experience_id for marker in _SR_ENTRY),
            needs_detail=True,
            seniority=experience.get("label") or experience.get("id") or "",
        )

    return _mapped(items, one)


def smartrecruiters_company(items: list[Any]) -> str | None:
    """The company name SmartRecruiters reports for a board (its first posting's)."""
    for job in items:
        company = job.get("company") if isinstance(job, dict) else None
        name = company.get("name") if isinstance(company, dict) else None
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def smartrecruiters_detail(payload: Any) -> tuple[str, str | None]:
    """``(description, posting_url)`` of a posting detail."""
    if not isinstance(payload, dict):
        return "", None
    job_ad = payload.get("jobAd") if isinstance(payload.get("jobAd"), dict) else {}
    sections = job_ad.get("sections") if isinstance(job_ad.get("sections"), dict) else {}
    # Each section keeps its title ("Qualifications") for the stored description.
    parts = [
        "\n".join(
            p for p in (t.clean(section.get("title"), 200), t.html_to_text(section.get("text")))
            if p
        )
        for key in ("jobDescription", "qualifications", "additionalInformation")
        if isinstance(section := sections.get(key), dict)
    ]
    url = payload.get("postingUrl")
    return "\n\n".join(p for p in parts if p)[: t.MAX_DESCRIPTION_CHARS], (
        url if isinstance(url, str) and url.startswith("https://") else None
    )


# --------------------------------------------------------------------------- workable


def workable_url(board: Board) -> str:
    return f"{WORKABLE_API}/{slug_path(board.slug)}"


def map_workable(board: Board, payload: Any) -> list[Posting]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("workable: no jobs list")

    def one(job: dict[str, Any]) -> Posting | None:
        title = str(job.get("title") or "")
        locations: list[object] = []
        for place in job.get("locations") or []:
            if isinstance(place, dict):
                locations.append(
                    ", ".join(str(x) for x in (place.get("city"), place.get("country")) if x)
                )
        if not locations:
            locations.append(
                ", ".join(str(x) for x in (job.get("city"), job.get("country")) if x)
            )
        return make_posting(
            source="workable",
            job_id=f"{board.slug}:{job.get('shortcode')}" if job.get("shortcode") else None,
            url=job.get("url") or job.get("shortlink"),
            title=title,
            company=board.company_name,
            locations=locations,
            remote=bool(job.get("telecommuting")),
            job_type=employment_job_type(job.get("employment_type"), title),
            posted_at=job.get("published_on") or job.get("created_at"),
            description=t.html_to_text(job.get("description")),
        )

    return _mapped(jobs, one)
