"""Contact-data guards for the personal sources (spec-personal-sources).

Naukri, Wellfound, Indeed and Unstop items can carry recruiter or company contact data. None of it
is ever stored: :func:`strip_contacts` drops the contact fields from a raw item, at any depth,
before an adapter reads anything else, and :func:`scrub_contacts` removes e-mail addresses
and phone numbers from description text before it becomes an excerpt or search lexemes.
"""

import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

# Field names (case-insensitive) that hold contact data in the actors' output.
CONTACT_FIELDS: frozenset[str] = frozenset(
    {
        # Naukri (blackfalcondata/naukri-jobs-feed)
        "contactemail",
        "contactphone",
        "contactname",
        "extractedemails",
        "extractedphones",
        # Wellfound (blackfalcondata/wellfound-scraper)
        "companyemails",
        # Unstop: an organisation's official e-mail domains
        "official_email_domains",
        # Indeed (valig/indeed-jobs-scraper): a named person at the employer
        "ceoname",
    }
)
# Any key starting with this (recruiterName, recruiter_email, recruiterProfile, ...).
CONTACT_PREFIXES: tuple[str, ...] = ("recruiter",)

# Text longer than this is cut BEFORE any pattern runs (an excerpt is 500 characters; the
# cut bounds the work on a hostile item).
MAX_SCRUB_CHARS = 5000

_AT = r"(?:\s{0,3}@\s{0,3}|\uff20|\s{0,3}[\[({]\s{0,2}at\s{0,2}[\])}]\s{0,3})"
_DOT = r"(?:\.|\s{0,3}[\[({]\s{0,2}dot\s{0,2}[\])}]\s{0,3})"
# An e-mail address, also written "name [at] host [dot] com", "name (at) host", "name @ host"
# or with a fullwidth at sign. The local part is bounded (RFC 5321: 64).
_EMAIL = re.compile(
    rf"[\w.+-]{{1,64}}{_AT}[\w-]{{1,63}}(?:{_DOT}[\w-]{{1,63}}){{1,6}}", re.IGNORECASE
)
# A phone number: 9 to 13 digits, grouped any way with spaces, dots, dashes or brackets
# (mobiles "98765 43210", "987 654 3210"; landlines "080-12345678", "(080) 2345 6789";
# toll-free "1800 123 4567"; "(415) 555-0132"), optionally after "+" or "00" ("+91",
# "0091").
_PHONE = re.compile(
    r"(?<![\w+])(?:(?:\+|\b00)\s?)?\(?\d(?:[\s().-]{0,3}\d){8,12}(?!\d)"
)
# An Indian mobile number (optionally +91 / 0 first) or any number written with a leading +.
_INDIAN_MOBILE = re.compile(r"(?<![\w+])(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_INTERNATIONAL = re.compile(r"(?<![\w+])\+\d{1,3}[\s.-]?\(?\d{1,4}\)?(?:[\s.-]?\d{2,4}){2,4}(?!\d)")
_PATTERNS = (_EMAIL, _INTERNATIONAL, _PHONE, _INDIAN_MOBILE)
_LEFT_EMPTY = re.compile(r"[ \t]{2,}")
# Query parameters that carry contact data in an apply link.
_CONTACT_PARAM = re.compile(r"e-?mail|phone|mobile|contact|whatsapp|tel", re.IGNORECASE)


def is_contact_field(key: object) -> bool:
    if not isinstance(key, str):
        return False
    folded = key.casefold()
    return folded in CONTACT_FIELDS or folded.startswith(CONTACT_PREFIXES)


def strip_contacts(value: Any) -> Any:
    """``value`` with every contact field removed, at any depth (a new object; the input is
    not changed)."""
    if isinstance(value, dict):
        return {k: strip_contacts(v) for k, v in value.items() if not is_contact_field(k)}
    if isinstance(value, list):
        return [strip_contacts(v) for v in value]
    return value


def clip(text: str, limit: int = MAX_SCRUB_CHARS) -> str:
    """``text`` cut to ``limit`` characters (before any pattern or Markdown work)."""
    return text[:limit] if len(text) > limit else text


def scrub_contacts(text: str) -> str:
    """``text`` (cut to :data:`MAX_SCRUB_CHARS`) without e-mail addresses or phone numbers."""
    if not text:
        return text
    text = clip(text)
    for pattern in _PATTERNS:
        text = pattern.sub(" ", text)
    return _LEFT_EMPTY.sub(" ", text).strip()


def scrub_line(value: str) -> str:
    """A one-line field (title, company, location, pay) without contact data, its leftover
    separators trimmed."""
    text = scrub_contacts(value)
    text = re.sub(r"\s*([,|/:;-])(\s*[,|/:;-])+", r"\1", text)
    return text.strip(" ,|/:;-\t")


LINE_FIELDS: tuple[str, ...] = ("title", "company_raw", "location_raw", "salary")


def scrub_fields(fields: dict[str, Any]) -> dict[str, Any] | None:
    """A draft's fields without contact data: the one-line fields scrubbed (:func:`scrub_line`),
    the description scrubbed, the link cleaned (:func:`clean_url`). None when the title is
    empty afterwards (the item is dropped)."""
    out = dict(fields)
    for name in LINE_FIELDS:
        if isinstance(out.get(name), str):
            out[name] = scrub_line(out[name])
    if isinstance(out.get("description"), str):
        out["description"] = scrub_contacts(out["description"])
    if isinstance(out.get("url"), str):
        out["url"] = clean_url(out["url"])
    if not out.get("title"):
        return None
    return out


def has_contact(text: str) -> bool:
    """Whether ``text`` still holds an e-mail address or a phone number (tests, checks)."""
    return any(pattern.search(text) for pattern in _PATTERNS)


def clean_url(url: str) -> str:
    """``url`` without query parameters that name or hold contact data (``email=``,
    ``phone=``, ``mobile=``, ``contact=``, or any value with an address or number)."""
    parts = urlsplit(url)
    if not parts.query:
        return url
    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not _CONTACT_PARAM.search(key) and not has_contact(unquote(value))
    ]
    return urlunsplit(parts._replace(query=urlencode(kept)))


_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_HEADER = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_MD_EMPHASIS = re.compile(r"(\*\*|__)(.+?)\1", re.S)
_MD_ITALIC = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)\*(?![\w*])")
_MD_BULLET = re.compile(r"^\s*[-*+]\s+", re.M)
_MD_CODE = re.compile(r"`([^`]*)`")
_MD_RULE = re.compile(r"^\s*(?:[-*_]\s*){3,}$", re.M)
_SPACES = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def markdown_to_text(value: object) -> str:
    """Plain text of a Markdown fragment: links and emphasis unwrapped, headers and images
    dropped, list items as "• " lines."""
    if not isinstance(value, str) or not value:
        return ""
    text = clip(value).replace("\r\n", "\n")
    text = _MD_IMAGE.sub(" ", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _MD_RULE.sub("", text)
    text = _MD_HEADER.sub("", text)
    text = _MD_EMPHASIS.sub(r"\2", text)
    text = _MD_ITALIC.sub(r"\1", text)
    text = _MD_CODE.sub(r"\1", text)
    text = _MD_BULLET.sub("• ", text)
    text = _SPACES.sub(" ", text)
    return _BLANK_LINES.sub("\n\n", text).strip()
