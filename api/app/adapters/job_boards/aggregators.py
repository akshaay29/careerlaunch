"""Mappings for the remote-job aggregators (shapes verified 2026-12-14). Every posting is
remote; ``location_raw`` reads ``Remote (<where>)`` so the feed's remote heuristic and the
relevance filter see the restriction. Terms (spec-multi-source-collection):

* remoteok -- ``GET remoteok.com/api``: link back (followed) to the Remote OK URL and name
  Remote OK as the source. The first array element is the legal notice, not a job.
* himalayas -- ``GET himalayas.app/jobs/api/search``: Apply uses ``applicationLink`` unchanged,
  a visible link to Himalayas, no re-syndication, remove expired jobs.
* jobicy -- ``GET jobicy.com/api/jobs``: credit Jobicy with a direct link; Apply goes to the
  URL in the feed.
"""

from typing import Any
from urllib.parse import urlsplit

from app.adapters.job_boards import text as t
from app.adapters.job_boards.ats import employment_job_type, make_posting
from app.ports.job_board import Posting

REMOTEOK_URL = "https://remoteok.com/api"
HIMALAYAS_SEARCH_URL = "https://himalayas.app/jobs/api/search"
JOBICY_URL = "https://jobicy.com/api/jobs"

# Each run: these queries, at most this many pages each (20 jobs a page).
HIMALAYAS_QUERIES: tuple[dict[str, str], ...] = (
    {"country": "India", "sort": "recent"},
    {"worldwide": "true", "seniority": "Entry-level", "sort": "recent"},
)
HIMALAYAS_MAX_PAGES = 5
JOBICY_QUERIES: tuple[dict[str, str], ...] = (
    {"count": "100", "geo": "india,apac,anywhere", "industry": "engineering"},
    {"count": "100", "geo": "india,apac,anywhere", "industry": "data-science"},
)


def _listish(value: object) -> list[str]:
    """A list field that may arrive as a list or as a Python-repr string ("['a', 'b']")."""
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        stripped = value.strip().strip("[]")
        return [p.strip().strip("'\"").strip() for p in stripped.split(",") if p.strip("'\" ")]
    return []


def remote_location(where: list[str] | str) -> str:
    parts = _listish(where) if isinstance(where, list) else [where.strip()] if where else []
    text = ", ".join(p for p in parts if p)
    return f"Remote ({text})" if text else "Remote (Worldwide)"


# --------------------------------------------------------------------------- remoteok


def map_remoteok(payload: Any) -> list[Posting]:
    if not isinstance(payload, list):
        raise ValueError("remoteok: not a list")
    out: list[Posting] = []
    for item in payload:
        if not isinstance(item, dict) or "id" not in item or "position" not in item:
            continue  # the legal-notice element
        title = str(item.get("position") or "")
        location = str(item.get("location") or "").strip()
        posting = make_posting(
            source="remoteok",
            job_id=item.get("id"),
            url=item.get("url") or item.get("apply_url"),
            title=title,
            company=str(item.get("company") or ""),
            locations=[remote_location(location)],
            remote=True,
            job_type=employment_job_type(None, title),
            posted_at=item.get("date") or item.get("epoch"),
            description=t.html_to_text(item.get("description")),
        )
        if posting is not None:
            out.append(posting)
    return out


# --------------------------------------------------------------------------- himalayas


def himalayas_jobs(payload: Any) -> list[Any]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("himalayas: no jobs list")
    return jobs


def _guid_id(guid: object) -> str:
    """``https://himalayas.app/companies/acme/jobs/role`` -> ``acme/jobs/role``."""
    if not isinstance(guid, str):
        return ""
    path = urlsplit(guid).path.strip("/")
    return path.removeprefix("companies/") or guid


def map_himalayas(jobs: list[Any]) -> list[Posting]:
    out: list[Posting] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        title = str(job.get("title") or "")
        restrictions = _listish(job.get("locationRestrictions"))
        seniority = [s.casefold() for s in _listish(job.get("seniority"))]
        employment = job.get("employmentType")
        posting = make_posting(
            source="himalayas",
            job_id=_guid_id(job.get("guid")) or None,
            url=job.get("applicationLink") or job.get("guid"),
            title=title,
            company=str(job.get("companyName") or ""),
            locations=[remote_location(restrictions)],
            remote=True,
            job_type=employment_job_type(employment, title),
            posted_at=job.get("pubDate"),
            description=t.html_to_text(job.get("description")),
            entry_level=any("entry" in s for s in seniority)
            or str(employment or "").casefold() == "intern",
            seniority=", ".join(seniority),
        )
        if posting is not None:
            out.append(posting)
    return out


# --------------------------------------------------------------------------- jobicy


def jobicy_jobs(payload: Any) -> list[Any]:
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        raise ValueError("jobicy: no jobs list")
    return jobs


def map_jobicy(jobs: list[Any]) -> list[Posting]:
    out: list[Posting] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        title = str(job.get("jobTitle") or "")
        level = str(job.get("jobLevel") or "").casefold()
        job_types = " ".join(_listish(job.get("jobType")))
        posting = make_posting(
            source="jobicy",
            job_id=job.get("id"),
            url=job.get("url"),
            title=title,
            company=str(job.get("companyName") or ""),
            locations=[remote_location(str(job.get("jobGeo") or ""))],
            remote=True,
            job_type=employment_job_type(job_types, title),
            posted_at=job.get("pubDate"),
            description=t.html_to_text(job.get("jobDescription")),
            entry_level="entry" in level or "junior" in level,
            seniority=level,
        )
        if posting is not None:
            out.append(posting)
    return out
