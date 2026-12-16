"""Indeed India through an Apify actor on the Student's own key (spec-indeed-source).

``valig/indeed-jobs-scraper`` (pay per event: USD 0.001 an actor start + 0.0001 a result;
about 4 seconds a run; shapes checked on live runs, 2026-12-16/17). Its input schema (build
0.0.18) is ``country``, ``title``, ``location``, ``limit`` and ``datePosted`` (``""``, 1, 3,
7 or 14 days): no incremental state, no job-type or experience filter. So "only new jobs" is a
``datePosted`` window sized from the Student's last succeeded run (``query.since``), and the
service flags a run that returned exactly its limit (``hit_limit``).

Like every personal source this module only builds the input and maps the items; the run is
started and polled by ``listings.service``. Every item loses its contact fields
(:func:`app.adapters.privacy.strip_contacts`) before anything is read, every text field is
scrubbed of e-mail addresses and phone numbers, and raw items are never stored.

Indeed-specific mapping:

* **One boolean query.** The actor takes a single ``title``, so the Student's role titles
  become at most three terms joined with ``OR`` (:func:`indeed_title`): ``fresher "<role>"``
  variants and an ``"<role> intern"`` term for a fresher, the plain quoted roles for a Student
  with 2-3 years.
* **Company** ``employer.name``; null gives "Company not shown".
* **Place.** ``location.city`` is empty in practice: the place is read from the description's
  "Location:" line when it names an Indian place, else from the admin3 / admin1 codes
  (``HYD`` and ``TS`` give "Hyderabad, Telangana"), else "India".
* **Experience** is no field: "Experience: 0-1 Years" in the description, else the title, else
  the "Fresher" job-type label.
* **Pay** ``baseSalary`` as stated (a month, a year, a day), a ``low_pay`` flag under INR
  10,000 a month and a ``bond`` flag for a service-bond mention (:func:`pay_flags`).
"""

import re
import math
from collections.abc import Iterable
from datetime import date
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from app.adapters.apify.personal_sources import (
    _checked,
    _draft,
    _http_url,
    _job_id,
    _mapped,
    _PersonalSource,
    _place,
    _titles,
    _utc_today,
    excerpt_text,
    stated_experience,
)
from app.adapters.job_boards import text as t
from app.adapters.privacy import has_contact, markdown_to_text
from app.ports.source_adapter import (
    INDEED_SOURCE,
    NO_COMPANY_LABEL,
    ListingDraft,
    ListingFlag,
    ListingJobType,
    SourceQuery,
)

INDEED_ACTOR = "valig/indeed-jobs-scraper"
# A normal run asks for 100; the first read of a search, and a run after one that reached its
# limit, ask for 300 (about USD 0.03, under the run's USD 0.05 cap).
INDEED_MAX_RESULTS = 300
INDEED_NORMAL_RESULTS = 100
INDEED_MAX_TERMS = 3
INDEED_DEFAULT_DAYS = 7
# The windows the actor's ``datePosted`` offers, in days.
INDEED_DATE_BUCKETS: tuple[int, ...] = (1, 3, 7, 14)
NO_COMPANY = NO_COMPANY_LABEL
LOW_PAY_MONTHLY_INR = 10_000
_MAX_TERM_CHARS = 60

# --------------------------------------------------------------------------- the input

_QUERY_NOISE = re.compile(r"[\"():\\]")
_ENTRY_WORDS = re.compile(
    r"\b(?:intern(?:ship)?|trainee|fresher|freshers|graduate|junior|entry[\s-]level)\b",
    re.IGNORECASE,
)


def _cut(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters at a word boundary."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    return head if text[limit] == " " else (head.rsplit(" ", 1)[0] or head)


def _query_titles(query: SourceQuery) -> list[str]:
    """The role titles safe to put in a boolean query: quotes, brackets and colons (Indeed's
    ``company:`` / ``title:`` operators) removed, spaces collapsed, each cut to
    :data:`_MAX_TERM_CHARS` at a word boundary, distinct. Every term is searched inside quotes,
    where AND / OR / NOT are plain words ("Research and Development Engineer" stays whole), so
    a title can never change the query's shape."""
    cleaned = []
    for title in _titles(query, 10)[0]:
        text = _cut(" ".join(_QUERY_NOISE.sub(" ", title).split()), _MAX_TERM_CHARS).strip()
        if text:
            cleaned.append(text)
    seen: set[str] = set()
    return [x for x in cleaned if not (x.casefold() in seen or seen.add(x.casefold()))]


def indeed_title(query: SourceQuery) -> str:
    """The run's ``title``: at most :data:`INDEED_MAX_TERMS` terms joined with ``OR``. For a
    fresher (experience bucket Any, 0 or 1): ``fresher "<role>"`` for the first two roles, then
    ``"<role> intern"`` for the first role that does not already say intern / trainee / fresher
    (a role that does is searched as it is). For 2-3 years: the plain quoted roles. Raises
    ``ValueError`` with no usable role title."""
    titles = _query_titles(query)
    if not titles:
        raise ValueError("Indeed needs at least one role title")
    bucket = query.max_experience_years
    if bucket is not None and bucket >= 2:
        return " OR ".join(f'"{x}"' for x in titles[:INDEED_MAX_TERMS])
    terms = [
        f'"{x}"' if _ENTRY_WORDS.search(x) else f'fresher "{x}"' for x in titles[:2]
    ]
    intern = next((x for x in titles if not _ENTRY_WORDS.search(x)), None)
    if intern is not None and len(terms) < INDEED_MAX_TERMS:
        terms.append(f'"{intern} intern"')
    return " OR ".join(terms[:INDEED_MAX_TERMS])


def date_posted(since: date | None, today: date | None = None) -> str:
    """The actor's ``datePosted``: the smallest window (1, 3, 7 or 14 days) that reaches back to
    ``since`` (a day count of at least 1; never above 14); 7 without a ``since``."""
    if since is None:
        return str(INDEED_DEFAULT_DAYS)
    days = max(1, ((today or _utc_today().date()) - since).days)
    return str(next((b for b in INDEED_DATE_BUCKETS if b >= days), INDEED_DATE_BUCKETS[-1]))


def indeed_input(query: SourceQuery) -> dict[str, Any]:
    run_input: dict[str, Any] = {
        "country": "in",
        "title": indeed_title(query),
        "location": _place(query) or "",
        "limit": min(INDEED_MAX_RESULTS, query.limit),
        "datePosted": date_posted(query.since),
    }
    return _checked(run_input)


# --------------------------------------------------------------------------- places

# ``location.admin1Code`` (Indian state / territory) and ``location.admin3Code`` (a city or
# district code, IATA-like: HYD, BLR, BOM...) as the actor returns them. Only codes seen on live
# runs and the large metros are listed: an unknown admin3 falls back to its state.
STATES: dict[str, str] = {
    "AN": "Andaman and Nicobar Islands", "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh",
    "AS": "Assam", "BR": "Bihar", "CH": "Chandigarh", "CT": "Chhattisgarh",
    "CG": "Chhattisgarh", "DD": "Daman and Diu", "DL": "Delhi", "DN": "Dadra and Nagar Haveli",
    "GA": "Goa", "GJ": "Gujarat", "HP": "Himachal Pradesh", "HR": "Haryana",
    "JH": "Jharkhand", "JK": "Jammu and Kashmir", "KA": "Karnataka", "KL": "Kerala",
    "LA": "Ladakh", "LD": "Lakshadweep", "MH": "Maharashtra", "ML": "Meghalaya",
    "MN": "Manipur", "MP": "Madhya Pradesh", "MZ": "Mizoram", "NL": "Nagaland",
    "OD": "Odisha", "OR": "Odisha", "PB": "Punjab", "PY": "Puducherry", "RJ": "Rajasthan",
    "SK": "Sikkim", "TG": "Telangana", "TN": "Tamil Nadu", "TR": "Tripura", "TS": "Telangana",
    "UK": "Uttarakhand", "UP": "Uttar Pradesh", "UT": "Uttarakhand", "WB": "West Bengal",
}
CITIES: dict[str, str] = {
    "BOM": "Mumbai", "THN": "Thane", "BLR": "Bengaluru", "HYD": "Hyderabad", "MAA": "Chennai",
    "PNQ": "Pune", "DEL": "Delhi", "CCU": "Kolkata", "AMD": "Ahmedabad", "JAI": "Jaipur",
    "COK": "Kochi", "CJB": "Coimbatore", "IDR": "Indore", "BHO": "Bhopal",
    "TRV": "Thiruvananthapuram", "NAG": "Nagpur", "VTZ": "Visakhapatnam", "LKO": "Lucknow",
    "IXC": "Chandigarh", "MYQ": "Mysuru", "IXE": "Mangaluru", "BBI": "Bhubaneswar",
    "STV": "Surat", "BDQ": "Vadodara", "FRB": "Faridabad", "IXM": "Madurai", "PAT": "Patna",
    "GAU": "Guwahati",
}
_PLACE_WORDS = frozenset(
    {w.casefold() for w in (*STATES.values(), *CITIES.values())}
    | {
        "india", "gurugram", "gurgaon", "noida", "bangalore", "bombay", "navi mumbai",
        "new delhi", "mohali", "kolkata", "trivandrum", "mysore", "mangalore", "visakhapatnam",
        "vizag", "ghaziabad", "greater noida", "chandigarh",
    }
)
_LOCATION_LINE = re.compile(r"^[^\w\n]*location\s*:\s*([^\n]{1,120})$", re.IGNORECASE | re.MULTILINE)
_PARENS = re.compile(r"\s*[(\[][^)\]]*[)\]]")


_SEGMENT_SPLIT = re.compile(r"[,.;|/\\]")


def text_place(body: str) -> str | None:
    """The place on the description's "Location:" line: only the comma / full-stop separated
    segments that are exactly an Indian city, state or India ("Ahmedabad, Gujarat, India";
    "Pune, Maharashtra (On-site)" gives "Pune, Maharashtra"). Labels, sentences and anything
    else on the line ("In person", "USA, with India team support", "As per company requirement
    in India", a phone number or address) are dropped, so what is left is only place words."""
    for match in _LOCATION_LINE.finditer(body):
        line = _PARENS.sub("", match.group(1)).replace("*", " ").replace("\u2022", " ")
        found: list[str] = []
        for raw in _SEGMENT_SPLIT.split(line):
            segment = " ".join(raw.split()).strip(" -")
            if segment.casefold() in _PLACE_WORDS and segment.casefold() not in (
                f.casefold() for f in found
            ):
                found.append(segment)
        if found and [f.casefold() for f in found] != ["india"]:
            return ", ".join(found)  # "India" alone is no better than the city field
    return None


def code_place(location: Any) -> str | None:
    """A readable place from ``location``'s admin codes: "Hyderabad, Telangana" for HYD and TS,
    just the state for an unknown city code, None without either."""
    if not isinstance(location, dict):
        return None
    city = CITIES.get(str(location.get("admin3Code") or "").upper())
    state = STATES.get(str(location.get("admin1Code") or "").upper())
    if city and state:
        return f"{city}, {state}" if city.casefold() != state.casefold() else city
    return city or (f"{state}, India" if state else None)


def _is_remote(item: dict[str, Any], body: str) -> bool:
    location = item.get("location")
    city = str(location.get("city") or "") if isinstance(location, dict) else ""
    if city.strip().casefold() == "remote":
        return True
    attributes = item.get("attributes")
    if isinstance(attributes, dict) and any(
        isinstance(v, str) and v.strip().casefold() in ("remote", "fully remote")
        for v in attributes.values()
    ):
        return True
    return bool(re.search(r"^[^\w\n]*location\s*:\s*\W*remote\b", body, re.I | re.M))


def _is_hybrid(item: dict[str, Any]) -> bool:
    attributes = item.get("attributes")
    return isinstance(attributes, dict) and any(
        isinstance(v, str) and v.strip().casefold() == "hybrid" for v in attributes.values()
    )


def location_of(item: dict[str, Any], body: str) -> str:
    """The Listing's place: the description's own, else the city field (when it is not just
    "Remote"), else the codes', else "India"; "Remote" first for a remote job, "Hybrid" for a hybrid
    one."""
    location = item.get("location")
    city = ""
    if isinstance(location, dict) and isinstance(location.get("city"), str):
        city = location["city"].strip()
        if city.casefold() == "remote":
            city = ""
    remote = _is_remote(item, body)
    place = text_place(body) or city or code_place(location) or ""
    parts: list[object] = ["Hybrid"] if _is_hybrid(item) and not remote else []
    parts.append(place or ("" if remote else "India"))
    return t.join_locations(parts, remote=remote)


# --------------------------------------------------------------------------- the rest

_PLAIN_STARS = re.compile(r"\*+")
_RANGE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*(\+?\s*(?:years?|yrs?|y|months?|mos?)\b)?",
    re.IGNORECASE,
)
_SINGLE = re.compile(r"(\d+(?:\.\d+)?)\s*\+?\s*(years?|yrs?|y|months?|mos?)\b", re.IGNORECASE)
_EXPERIENCE_LINE = re.compile(
    r"^[^\w\n]*experience(?:\s+required)?\s*:\s*([^\n]{1,100})$", re.IGNORECASE | re.MULTILINE
)
_TITLE_RANGE = re.compile(
    r"\b(\d+)\s*(?:-|–|—|to)\s*(\d+)\s*(?:years?|yrs?)\b", re.IGNORECASE
)


def plain(value: object) -> str:
    """Description text as plain lines: Markdown unwrapped, stray asterisks (Indeed's own
    emphasis marks) dropped, contact data removed (:func:`excerpt_text`'s rules)."""
    text = value.get("text") if isinstance(value, dict) else value
    return _PLAIN_STARS.sub("", markdown_to_text(text)).strip()


def _years(low: float, high: float | None, *, months: bool) -> tuple[int, int | None]:
    if months:
        return int(low // 12), (None if high is None else -(-int(high) // 12))
    return int(low), None if high is None else int(-(-high // 1))


def _line_experience(value: str) -> tuple[int | None, int | None]:
    """One "Experience:" value as ``(min, max)``; ``(None, None)`` when nothing in it is a valid
    reading ("Fresher (2024-2025 batch)" has a range of years that are not experience, but it
    does say Fresher)."""
    found = _RANGE.search(value)
    if found:
        unit = (found.group(3) or "").casefold()
        months = unit.startswith(("month", "mo"))
        low, high = _years(float(found.group(1)), float(found.group(2)), months=months)
        read = stated_experience(low, high)
        if read[0] is not None:
            return read
    single = _SINGLE.search(value)
    if single:
        months = single.group(2).casefold().startswith(("month", "mo"))
        low, _ = _years(float(single.group(1)), None, months=months)
        # "6 months" is 0 to 1 years; "2 years" is 2 and up.
        read = stated_experience(low, 1 if months else None)
        if read[0] is not None:
            return read
    if re.search(r"\bfreshers?\b", value, re.IGNORECASE):
        return stated_experience(0, 1)
    return None, None


def parse_experience(body: str, title: str, labels: Iterable[str]) -> tuple[int | None, int | None]:
    """The years of experience asked for, as ``(min, max)``: the first valid reading of the
    description's "Experience:" lines ("0-1 Years", "Fresher (0 to 1 Year)", "6 months", "2
    years"; a line that has none is skipped, not the end), else a range in the title ("... - 0 to
    2 Years"), else the "Fresher" job-type label (0 to 1), else not stated."""
    for match in _EXPERIENCE_LINE.finditer(body):
        read = _line_experience(match.group(1))
        if read[0] is not None:
            return read
    in_title = _TITLE_RANGE.search(title)
    if in_title:
        read = stated_experience(int(in_title.group(1)), int(in_title.group(2)))
        if read[0] is not None:
            return read
    if any("fresher" in label for label in labels):
        return stated_experience(0, 1)
    return None, None


def job_type_of(labels: list[str]) -> ListingJobType | None:
    """The job type from the ``jobTypes`` LABELS (the codes mean nothing): internship only,
    full time / permanent only, or contract only. A posting that offers more than one (Full-time
    and Internship) says none, so the title decides and a Student's job-type preference does not
    drop it."""
    intern = any("intern" in label for label in labels)
    full = any(label in ("full-time", "full time", "permanent") for label in labels)
    contract = any("contract" in label or "temporary" in label for label in labels)
    if intern and not full and not contract:
        return "internship"
    if full and not intern and not contract:
        return "full_time"
    if contract and not intern and not full:
        return "contract"
    return None


def _labels(item: dict[str, Any]) -> list[str]:
    kinds = item.get("jobTypes")
    if not isinstance(kinds, dict):
        return []
    return [v.strip().casefold() for v in kinds.values() if isinstance(v, str) and v.strip()]


_UNITS: dict[str, tuple[str, float]] = {
    "MONTH": ("a month", 1.0),
    "YEAR": ("a year", 1 / 12),
    "DAY": ("a day", 26.0),
    "HOUR": ("an hour", 208.0),
    "WEEK": ("a week", 52 / 12),
}
_LAKH = 100_000
_CRORE = 10_000_000


def _grouped(number: int) -> str:
    """Indian digit grouping: 1,25,000."""
    text = str(number)
    if len(text) <= 3:
        return text
    head, tail = text[:-3], text[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


def _round(value: float) -> int:
    """Half up (9999.5 is 10,000), unlike ``round``'s half to even."""
    return math.floor(value + 0.5)


def _big(value: float) -> tuple[str, str]:
    """``(number, unit)`` of a yearly amount from one lakh up: 2.4 lakh, 1.5 crore."""
    unit, divisor = ("crore", _CRORE) if value >= _CRORE else ("lakh", _LAKH)
    return f"{value / divisor:.2f}".rstrip("0").rstrip("."), unit


MAX_PAY_FIGURE = 1e12


def _numbers(base: dict[str, Any]) -> tuple[float | None, float | None]:
    def number(value: Any) -> float | None:
        # A figure past 1e12 is not a pay (and ``float(10**400)`` would overflow).
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not value > 0 or value > MAX_PAY_FIGURE:
            return None
        return float(value) if math.isfinite(value) else None

    low, high = number(base.get("min")), number(base.get("max"))
    if low is not None and high is not None and high < low:
        low, high = high, low
    return low, high


def _plain_amount(value: float) -> str:
    return f"\u20b9{_grouped(_round(value))}"


def _yearly_text(value: float) -> str:
    number, unit = _big(value)
    return f"\u20b9{number} {unit}"


def pay_text(base: Any) -> str:
    """The pay as stated: "₹18,000 - ₹25,000 a month", "₹2.4 - 2.7 lakh a year", "₹1 - 1.5 crore
    a year", "from ₹10,000 a month". "" when there is no figure, the currency is not INR or the
    unit is unknown (no number is ever guessed)."""
    if not isinstance(base, dict) or str(base.get("currencyCode") or "").upper() != "INR":
        return ""
    unit = _UNITS.get(str(base.get("unitOfWork") or "").upper())
    low, high = _numbers(base)
    if unit is None or (low is None and high is None):
        return ""
    label = unit[0]
    yearly = label == "a year"
    if low is not None and high is not None and low != high:
        if yearly and low >= _LAKH:
            (low_n, low_u), (high_n, high_u) = _big(low), _big(high)
            if low_u == high_u:
                return f"\u20b9{low_n} - {high_n} {high_u} {label}"
            return f"\u20b9{low_n} {low_u} - \u20b9{high_n} {high_u} {label}"
        return f"{_plain_amount(low)} - {_plain_amount(high)} {label}"
    single = high if low is None else low
    text = _yearly_text(single or 0) if yearly and (single or 0) >= _LAKH else _plain_amount(single or 0)
    if low is not None and high is not None:
        return f"{text} {label}"
    return f"{'from' if low is not None else 'up to'} {text} {label}"


def monthly_top(base: Any) -> int | None:
    """The top of the stated pay (the minimum when only that is stated) per month, rounded the
    way the pay is shown; None when it cannot be said."""
    if not isinstance(base, dict) or str(base.get("currencyCode") or "").upper() != "INR":
        return None
    unit = _UNITS.get(str(base.get("unitOfWork") or "").upper())
    low, high = _numbers(base)
    top = high if high is not None else low
    return None if unit is None or top is None else _round(top * unit[1])


_BOND = re.compile(
    r"\b(?:service|employment|training|compulsory|mandatory)\s+bond\b"
    r"|\bbond\s+period\b"
    r"|\bbond\s*(?:of|for|:|-)?\s*\d+(?:\.\d+)?\s*(?:years?|yrs?|months?)\b"
    r"|\bbond\s*(?:of|:)\s*(?:rs\.?|inr|\u20b9)\s*\d"
    r"|\b\d+(?:\.\d+)?\s*[- ]?\s*(?:years?|yrs?|months?)\s*(?:service\s*)?bond\b"
    r"|\bservice\s+agreement\s+(?:of|for)\s+\d"
    r"|\block[- ]?in\s+period\b"
    r"|\bsign(?:ing)?\s+(?:a|the)\s+(?:\w+\s+){0,2}bond\b",
    re.IGNORECASE,
)
# "no service bond", "without any bond", "there is no lock-in period": a negation shortly before.
_NEGATED = re.compile(r"\b(?:no|not|without|nil|zero|never)\b[^.\n;]{0,30}$", re.IGNORECASE)


def has_bond(body: str) -> bool:
    """Whether the description states a service bond: the word with a duration, an amount or a
    lock-in ("Bond Period: 1 Year", "2 year service bond", "bond of Rs 50,000", "sign a bond",
    "service agreement for 3 years"), unless negated nearby ("no bond", "without a service
    bond"). Bonds in finance ("bond duration models") and plain "employment agreement" are not
    one."""
    return any(
        not _NEGATED.search(body[max(0, m.start() - 40) : m.start()]) for m in _BOND.finditer(body)
    )


def pay_flags(base: Any, body: str) -> tuple[ListingFlag, ...]:
    """``low_pay`` when the top of the stated pay is under INR 10,000 a month (as shown, so 9,999.5
    shown as "₹10,000" is not low), and ``bond`` when the description states a service bond.
    Neutral facts, never advice."""
    flags: list[ListingFlag] = []
    monthly = monthly_top(base)
    if monthly is not None and monthly < LOW_PAY_MONTHLY_INR:
        flags.append("low_pay")
    if has_bond(body):
        flags.append("bond")
    return tuple(flags)


def _is_indeed(url: str) -> bool:
    host = (urlsplit(url).hostname or "").casefold()
    return host == "indeed.com" or host.endswith(".indeed.com")


def _careers_url(url: str) -> str | None:
    """A careers-page link without userinfo or fragment; None when the path, query or what is
    left carries contact data (an email or phone in the address) or it does not parse."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return None
    if not host:
        return None
    clean = urlunsplit((parts.scheme, f"{host}{port}", parts.path, parts.query, ""))
    if has_contact(unquote(parts.path)) or has_contact(unquote(parts.query)):
        return None
    return clean


def indeed_url(item: dict[str, Any]) -> str | None:
    """The link out: the company's own careers page when ``jobUrl`` points off Indeed (about 1 in
    5 rows) and its address carries no contact data, else the https ``viewjob`` page
    (``jobUrl`` itself is an http redirect)."""
    job_url = _http_url(item.get("jobUrl"))
    if job_url is not None and not _is_indeed(job_url):
        careers = _careers_url(job_url)
        if careers is not None:
            return careers
    view = _http_url(item.get("url"))
    if view is not None:
        return view
    if job_url is not None and _is_indeed(job_url):
        return "https://" + job_url.split("://", 1)[1]
    return None


def indeed_item(item: dict[str, Any]) -> ListingDraft | None:
    job_id = _job_id(item.get("key"))
    url = indeed_url(item)
    if job_id is None or url is None or item.get("expired") is True:
        return None
    employer = item.get("employer")
    company = t.company(employer.get("name")) if isinstance(employer, dict) else ""
    title = t.title(item.get("title"))
    body = plain(item.get("description"))
    labels = _labels(item)
    low, high = parse_experience(body, title, labels)
    base = item.get("baseSalary")
    return _draft(
        source=INDEED_SOURCE,
        source_job_id=job_id,
        url=url,
        title=title,
        company_raw=company or NO_COMPANY,
        location_raw=location_of(item, body),
        job_type=job_type_of(labels),
        description=excerpt_text(body),
        posted_at=t.sane_posted_at(t.parse_datetime(item.get("datePublished"))),
        salary=pay_text(base),
        experience_min_years=low,
        experience_max_years=high,
        flags=pay_flags(base, body),
    )


def _posting_key(item: Any) -> tuple[str, str, str] | None:
    """Who posts what where, loosely: lower-cased title, employer name and location codes
    (None for an item that is not a mapping or has no title or employer)."""
    if not isinstance(item, dict):
        return None
    employer, where = item.get("employer"), item.get("location")
    title = t.title(item.get("title")).casefold()
    company = (t.company(employer.get("name")) if isinstance(employer, dict) else "").casefold()
    if not title or not company:
        return None
    place = (
        ""
        if not isinstance(where, dict)
        else f"{where.get('admin1Code')}/{where.get('admin3Code')}/{where.get('city')}".casefold()
    )
    return title, company, place


def indeed_drafts(items: Iterable[Any]) -> tuple[list[ListingDraft], int]:
    """``(drafts, rejected)``: an expired or unmappable item is rejected, a repeated key kept
    once. A repost (``isRepost``) whose original (the same title, employer and place, not a
    repost) is in the same dataset is dropped; the actor gives no link from a repost to its
    original, so a repost on its own is kept (the feed's own duplicate merge still folds it
    into the original when both are stored)."""
    rows = list(items)
    originals = {
        key
        for row in rows
        if isinstance(row, dict) and row.get("isRepost") is not True
        if (key := _posting_key(row)) is not None
    }

    def mapper(item: dict[str, Any]) -> ListingDraft | None:
        if item.get("isRepost") is True and _posting_key(item) in originals:
            return None
        return indeed_item(item)

    return _mapped(rows, mapper)


class ApifyIndeedSource(_PersonalSource):
    source = INDEED_SOURCE
    actor = INDEED_ACTOR
    max_titles = INDEED_MAX_TERMS
    _input = staticmethod(indeed_input)
    _drafts = staticmethod(indeed_drafts)


__all__ = ["INDEED_ACTOR", "ApifyIndeedSource", "indeed_input"]
