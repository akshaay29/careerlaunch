"""Contact-data guards for the personal sources (spec-personal-sources).

Naukri, Wellfound and Unstop items can carry recruiter or company contact data. None of it
is ever stored: :func:`strip_contacts` drops the contact fields from a raw item, at any depth,
before an adapter reads anything else, and :func:`scrub_contacts` removes e-mail addresses
and phone numbers from description text before it becomes an excerpt or search lexemes.
"""

import re
from typing import Any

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
    }
)
# Any key starting with this (recruiterName, recruiter_email, recruiterProfile, ...).
CONTACT_PREFIXES: tuple[str, ...] = ("recruiter",)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# An Indian mobile number (optionally +91 / 0 first) or any number written with a leading +.
_INDIAN_MOBILE = re.compile(r"(?<![\w+])(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_INTERNATIONAL = re.compile(r"(?<![\w+])\+\d{1,3}[\s.-]?\(?\d{1,4}\)?(?:[\s.-]?\d{2,4}){2,4}(?!\d)")
_LEFT_EMPTY = re.compile(r"[ \t]{2,}")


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


def scrub_contacts(text: str) -> str:
    """``text`` without e-mail addresses or phone numbers."""
    if not text:
        return text
    text = _EMAIL.sub(" ", text)
    text = _INTERNATIONAL.sub(" ", text)
    text = _INDIAN_MOBILE.sub(" ", text)
    return _LEFT_EMPTY.sub(" ", text).strip()


def has_contact(text: str) -> bool:
    """Whether ``text`` still holds an e-mail address or a phone number (tests, checks)."""
    return bool(_EMAIL.search(text) or _INTERNATIONAL.search(text) or _INDIAN_MOBILE.search(text))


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
    text = value.replace("\r\n", "\n")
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
