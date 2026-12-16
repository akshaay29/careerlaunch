"""Unstop's public opportunity search (spec-personal-sources): a personal Source, read once
per 12 hours for every Student who turned it on (``listings.collection.collect_unstop``).

``GET unstop.com/api/public/opportunity/search-result?opportunity=jobs|internships
&per_page=N&page=P&oppstatus=open`` (robots.txt allows it; no key). Shape checked live on
2026-12-16: ``data.data[]`` holds the items and ``data.last_page`` the page count. Per item:
``id``, ``title``, ``subtype`` (``jobs`` / ``internships``), ``seo_url``, ``organisation.name``,
``locations[]`` (``city``, ``state``, ``country``), ``jobDetail`` (``type`` ``wfh`` /
``in_office`` / ``hybrid``, ``timing``, ``min_salary`` / ``max_salary``, ``pay_in``,
``paid_unpaid``, ``min_experience`` / ``max_experience``, ``locations``), ``filters[]``
(eligibility names such as "Fresher"), ``regnRequirements.end_regn_dt`` (the registration
deadline), ``approved_date`` ("2026-12-16 09:25:53 GMT+0530"), ``details`` (HTML).

Contact data is dropped before anything is read and scrubbed from the description text.
"""

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from pydantic import ValidationError

from app.adapters.job_boards import text as t
from app.adapters.privacy import clip, scrub_fields, strip_contacts
from app.ports.job_board import Posting
from app.ports.source_adapter import (
    MAX_SALARY_CHARS,
    MAX_STATED_MAX_YEARS,
    MAX_STATED_MIN_YEARS,
    UNSTOP_SOURCE,
    ListingDraft,
    ListingJobType,
)

SEARCH_URL = "https://unstop.com/api/public/opportunity/search-result"
OPPORTUNITIES: tuple[str, ...] = ("jobs", "internships")
PER_PAGE = 30
MAX_PAGES = 3
FRESHER = "fresher"
IST = timezone(timedelta(hours=5, minutes=30))
_GMT_OFFSET = re.compile(r"\s*GMT([+-]\d{2})(\d{2})$")
_LAKH = 100_000
# Raw HTML is cut to this before it becomes text (the text is cut again before scrubbing).
MAX_DETAILS_HTML_CHARS = 20_000
# ``pay_in`` values and the unit shown after a monthly-style amount. Any other unit (a
# lump sum, per project, unknown) shows no pay rather than a wrong one.
_ANNUAL = frozenset({"annually", "yearly", "annual", "per_annum", "year"})
_PER_UNIT: dict[str, str] = {
    "monthly": "/month",
    "month": "/month",
    "per_month": "/month",
    "weekly": "/week",
    "week": "/week",
    "daily": "/day",
    "day": "/day",
    "hourly": "/hour",
    "hour": "/hour",
}


def page_params(opportunity: str, page: int) -> dict[str, str]:
    return {
        "opportunity": opportunity,
        "per_page": str(PER_PAGE),
        "page": str(page),
        "oppstatus": "open",
    }


def unstop_page(payload: Any) -> tuple[list[Any], int]:
    """``(items, last_page)`` of one search answer; ``ValueError`` when it is not one."""
    data = payload.get("data") if isinstance(payload, dict) else None
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("unstop: no data list")
    last = data.get("last_page")
    return items, last if isinstance(last, int) and not isinstance(last, bool) else 1


def parse_when(value: Any) -> datetime | None:
    """ISO 8601, or Unstop's "YYYY-MM-DD HH:MM:SS GMT+0530". A time without an offset is
    India time (Unstop is an Indian site)."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = _GMT_OFFSET.sub(r"\1:\2", value.strip()).replace(" ", "T", 1)
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return t.parse_datetime(text)
    return when if when.tzinfo is not None else when.replace(tzinfo=IST)


def deadline_day(value: Any) -> date | None:
    """The registration deadline as the last day in India one can register
    (``listings.deadline``). A deadline at exactly midnight India time ("2026-12-20
    00:00:00") ends the day before: the 19th is the last day."""
    when = parse_when(value)
    if when is None:
        return None
    local = when.astimezone(IST)
    if (local.hour, local.minute, local.second, local.microsecond) == (0, 0, 0, 0):
        return local.date() - timedelta(days=1)
    return local.date()


def _amount(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return int(value)


def _lakhs(value: int) -> str:
    text = f"{value / _LAKH:.1f}".rstrip("0").rstrip(".")
    return f"{text} LPA"


def _grouped(value: int) -> str:
    """Indian digit grouping: 12,34,567."""
    digits = str(value)
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


def salary_text(detail: Any) -> str:
    """The pay as shown: "₹4,000–7,000/month", "₹3–4.2 LPA", "Unpaid", or "" when not
    disclosed."""
    if not isinstance(detail, dict):
        return ""
    if str(detail.get("paid_unpaid") or "").casefold() == "unpaid":
        return "Unpaid"
    if detail.get("not_disclosed") is True or detail.get("show_salary") in (0, False):
        return ""
    low, high = _amount(detail.get("min_salary")), _amount(detail.get("max_salary"))
    low = low if low is not None else high
    high = high if high is not None else low
    if low is None or high is None:
        return ""
    pay_in = str(detail.get("pay_in") or "").strip().casefold().replace(" ", "_")
    if pay_in in _ANNUAL:
        if low == high:
            text = f"₹{_lakhs(low)}"
        else:
            text = f"₹{_lakhs(low).removesuffix(' LPA')}–{_lakhs(high)}"
    elif pay_in in _PER_UNIT:
        span = _grouped(low) if low == high else f"{_grouped(low)}–{_grouped(high)}"
        text = f"₹{span}{_PER_UNIT[pay_in]}"
    else:
        return ""
    return text[:MAX_SALARY_CHARS]


def _years(value: Any, limit: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= limit:
        return None
    return int(value)


def _locations(item: dict[str, Any], detail: dict[str, Any]) -> list[object]:
    places: list[object] = []
    for entry in item.get("locations") or []:
        if isinstance(entry, dict):
            parts = [entry.get("city"), entry.get("state")]
            text = ", ".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
            if text:
                places.append(text)
    if not places:
        places = [p for p in detail.get("locations") or [] if isinstance(p, str)]
    return places


def _job_type(item: dict[str, Any], detail: dict[str, Any]) -> ListingJobType | None:
    if str(item.get("subtype") or "").casefold() == "internships":
        return "internship"
    if str(detail.get("timing") or "").casefold() == "full_time":
        return "full_time"
    return None


def eligible_for_freshers(item: dict[str, Any]) -> bool:
    return any(
        isinstance(f, dict) and str(f.get("name") or "").strip().casefold() == FRESHER
        for f in item.get("filters") or []
    )


def map_item(raw: Any) -> Posting | None:
    """One Unstop item as a posting (``entry_level``: open to freshers), or None."""
    if not isinstance(raw, dict):
        return None
    item = strip_contacts(raw)
    detail = item.get("jobDetail") if isinstance(item.get("jobDetail"), dict) else {}
    organisation = item.get("organisation") if isinstance(item.get("organisation"), dict) else {}
    job_id, title, url = t.job_id(item.get("id")), t.title(item.get("title")), item.get("seo_url")
    if not job_id or not title or not isinstance(url, str):
        return None
    mode = str(detail.get("type") or "").casefold()
    remote = mode in ("wfh", "remote", "work_from_home")
    locations = _locations(item, detail)
    if mode == "hybrid" and locations:
        locations = ["Hybrid", *locations]
    # No place and not remote: the location stays empty (never a made-up "India").
    regn = item.get("regnRequirements") if isinstance(item.get("regnRequirements"), dict) else {}
    low = _years(detail.get("min_experience"), MAX_STATED_MIN_YEARS)
    high = _years(detail.get("max_experience"), MAX_STATED_MAX_YEARS)
    if low is None or (high is not None and high < low):
        high = None
    details = item.get("details")
    fields = scrub_fields(
        dict(
            source=UNSTOP_SOURCE,
            source_job_id=job_id,
            url=url.strip(),
            title=title,
            company_raw=t.company(organisation.get("name")),
            location_raw=t.join_locations(locations, remote=remote),
            job_type=_job_type(item, detail),
            description=clip(
                t.html_to_text(details[:MAX_DETAILS_HTML_CHARS] if isinstance(details, str) else None)
            ),
            posted_at=t.sane_posted_at(
                parse_when(item.get("approved_date")) or parse_when(item.get("updated_at"))
            ),
            deadline=deadline_day(regn.get("end_regn_dt")) or deadline_day(item.get("end_date")),
            salary=salary_text(detail),
            experience_min_years=low,
            experience_max_years=high,
        )
    )
    if fields is None:
        return None
    try:
        draft = ListingDraft(**fields)
    except ValidationError:
        return None
    return Posting(draft=draft, remote=remote, entry_level=eligible_for_freshers(item))


def map_unstop(items: list[Any]) -> list[Posting]:
    out: list[Posting] = []
    for item in items:
        posting = map_item(item)
        if posting is not None:
            out.append(posting)
    return out
