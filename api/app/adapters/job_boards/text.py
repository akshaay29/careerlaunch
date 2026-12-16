"""Text helpers for the job-board adapters: HTML to plain text, caps, dates."""

import html
import re
from datetime import UTC, datetime, timedelta

from app.ports.source_adapter import (
    MAX_COMPANY_CHARS,
    MAX_LOCATION_CHARS,
    MAX_SOURCE_JOB_ID_CHARS,
    MAX_TITLE_CHARS,
)

# Descriptions feed skills and search lexemes only; this much is plenty.
MAX_DESCRIPTION_CHARS = 20_000

_TAGS = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</?(p|div|br|li|ul|ol|h[1-6]|tr|section)\b[^>]*>", re.I)
_ITEM = re.compile(r"<li\b[^>]*>", re.I)
_SCRIPT = re.compile(r"<(script|style)\b.*?</\1>", re.I | re.S)
_SPACE = re.compile(r"[ \t\r\f\v]+")
_LINES = re.compile(r"\n\s*\n+")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def html_to_text(value: object, *, unescape_first: bool = False) -> str:
    """Plain text of an HTML fragment (``unescape_first`` for entity-escaped HTML, as in
    Greenhouse ``content``), capped at :data:`MAX_DESCRIPTION_CHARS`."""
    if not isinstance(value, str) or not value:
        return ""
    text = html.unescape(value) if unescape_first else value
    text = _SCRIPT.sub(" ", text)
    # spec-feed-ux: a list item keeps its bullet, so the stored description shows lists.
    text = _ITEM.sub("\n• ", text)
    text = _BLOCK.sub("\n", text)
    text = html.unescape(_TAGS.sub(" ", text))
    text = _CONTROL.sub(" ", text)
    text = _SPACE.sub(" ", text)
    text = _LINES.sub("\n\n", text).strip()
    return text[:MAX_DESCRIPTION_CHARS]


def clean(value: object, limit: int) -> str:
    """One line of text: unescaped, control characters and runs of space collapsed, capped."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = _CONTROL.sub(" ", text).replace("\n", " ")
    return " ".join(text.split())[:limit].strip()


def title(value: object) -> str:
    return clean(value, MAX_TITLE_CHARS)


def company(value: object) -> str:
    return clean(value, MAX_COMPANY_CHARS)


def job_id(value: object) -> str:
    return clean(value, MAX_SOURCE_JOB_ID_CHARS)


def join_locations(parts: list[object], *, remote: bool = False) -> str:
    """Distinct non-empty locations joined with ``; ``, with ``Remote`` first when the source
    flags the posting remote and the text does not say so already; capped."""
    seen: dict[str, None] = {}
    for part in parts:
        text = clean(part, MAX_LOCATION_CHARS)
        if text and text.casefold() not in (s.casefold() for s in seen):
            seen[text] = None
    joined = "; ".join(seen)
    if remote and "remote" not in joined.casefold():
        joined = f"Remote; {joined}" if joined else "Remote"
    if len(joined) > MAX_LOCATION_CHARS:
        joined = joined[: MAX_LOCATION_CHARS - 1].rsplit(";", 1)[0].strip() or joined[
            :MAX_LOCATION_CHARS
        ]
    return joined


def parse_datetime(value: object) -> datetime | None:
    """ISO-8601 text, epoch seconds or epoch milliseconds; None when unusable."""
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
            number = float(value)
            if number > 1e11:  # milliseconds
                number /= 1000
            return datetime.fromtimestamp(number, tz=UTC)
        if isinstance(value, str):
            text = value.strip().replace("Z", "+00:00")
            parsed = datetime.fromisoformat(text)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None
    return None


MIN_POSTED_YEAR = 2000
POSTED_SKEW = timedelta(days=1)


def sane_posted_at(value: datetime | None, *, now: datetime | None = None) -> datetime | None:
    """A posting date a Listing can trust: not before 2000 (a digit-only string such as
    "20261216" reads as epoch seconds, 1970) and not more than a day ahead of ``now``; else
    None (no posting date)."""
    if value is None:
        return None
    if value.year < MIN_POSTED_YEAR or value > (now or datetime.now(UTC)) + POSTED_SKEW:
        return None
    return value
