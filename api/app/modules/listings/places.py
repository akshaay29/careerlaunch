"""Indian place names, shared by the relevance filter and the cross-source fingerprint
(spec-multi-source-collection), so both read a location the same way.

``INDIA_CITIES`` maps every spelling to one canonical city name (``bangalore`` and
``bengaluru`` are the same bucket); ``INDIA_STATES`` and ``INDIA_OTHER`` only say "India".
All names are lower-case; matching is case-insensitive and word-bounded.
"""

import re

INDIA_CITIES: dict[str, str] = {
    "bengaluru": "bengaluru",
    "bangalore": "bengaluru",
    "mumbai": "mumbai",
    "bombay": "mumbai",
    "navi mumbai": "mumbai",
    "thane": "mumbai",
    "pune": "pune",
    "hyderabad": "hyderabad",
    "secunderabad": "hyderabad",
    "chennai": "chennai",
    "madras": "chennai",
    "delhi": "delhi",
    "new delhi": "delhi",
    "ncr": "delhi",
    "delhi ncr": "delhi",
    "gurgaon": "gurugram",
    "gurugram": "gurugram",
    "noida": "noida",
    "greater noida": "noida",
    "kolkata": "kolkata",
    "calcutta": "kolkata",
    "ahmedabad": "ahmedabad",
    "gandhinagar": "gandhinagar",
    "gift city": "gandhinagar",
    "jaipur": "jaipur",
    "kochi": "kochi",
    "cochin": "kochi",
    "coimbatore": "coimbatore",
    "chandigarh": "chandigarh",
    "mohali": "chandigarh",
    "indore": "indore",
    "bhopal": "bhopal",
    "thiruvananthapuram": "thiruvananthapuram",
    "trivandrum": "thiruvananthapuram",
    "mysuru": "mysuru",
    "mysore": "mysuru",
    "mangaluru": "mangaluru",
    "mangalore": "mangaluru",
    "nagpur": "nagpur",
    "visakhapatnam": "visakhapatnam",
    "vizag": "visakhapatnam",
    "bhubaneswar": "bhubaneswar",
    "lucknow": "lucknow",
    "surat": "surat",
    "vadodara": "vadodara",
    "baroda": "vadodara",
}
INDIA_STATES: tuple[str, ...] = (
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat",
    "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala", "madhya pradesh",
    "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland", "odisha", "orissa",
    "punjab", "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh",
    "uttarakhand", "west bengal", "jammu", "kashmir", "puducherry", "pondicherry",
)
INDIA_OTHER: tuple[str, ...] = ("india", "bharat")
INDIA_PLACES: tuple[str, ...] = (*INDIA_OTHER, *INDIA_CITIES, *INDIA_STATES)


def word_pattern(words: tuple[str, ...] | list[str]) -> re.Pattern[str]:
    """Case-insensitive, word-bounded alternation, longest first ("new delhi" before
    "delhi")."""
    alternatives = sorted((re.escape(w) for w in words), key=len, reverse=True)
    return re.compile(r"(?<![\w.])(" + "|".join(alternatives) + r")(?![\w])", re.IGNORECASE)


INDIA = word_pattern(INDIA_PLACES)
_CITY = word_pattern(tuple(INDIA_CITIES))


def is_india(text: str) -> bool:
    return bool(INDIA.search(text))


def india_city(text: str) -> str | None:
    """The canonical name of the first Indian city in ``text``, or None."""
    match = _CITY.search(text)
    return INDIA_CITIES[match.group(0).casefold()] if match else None
