"""JobBoardClient port (spec-multi-source-collection): public company career boards (ATS
job-board APIs) and remote-job aggregators, collected by the System into the shared pool.

Implemented by ``app.adapters.job_boards`` (httpx, no vendor SDK) and by an in-memory fake in
``tests/fakes/job_board.py``. Installed process-wide by app wiring with
:func:`install_job_board_client`; ``listings`` reaches it only through this port.

Adapters map each posting to a :class:`Posting`: a :class:`ListingDraft` (descriptions only
in memory, never stored) plus the facts the relevance filter needs that a draft does not
carry. Raw payloads never leave the adapter.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from app.ports.source_adapter import ListingDraft

# The ATS Sources a company board can be on (``company_boards.ats``, ``sources.id``).
ATS_SOURCES: tuple[str, ...] = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable")
# Aggregator Sources (one public API each).
AGGREGATOR_SOURCES: tuple[str, ...] = ("remoteok", "himalayas", "jobicy")

FetchErrorKind = Literal[
    "http_404", "http_4xx", "http_5xx", "rate_limited", "timeout", "network", "too_large",
    "bad_payload", "redirect",
]
# Transient kinds: a board failing this way is not counted toward auto-disable.
TRANSIENT_ERRORS: frozenset[str] = frozenset({"rate_limited", "timeout"})


class BoardFetchError(Exception):
    """A board or aggregator could not be read. ``kind`` is a short, body-free code that is
    safe to store (``company_boards.last_error``) and to log."""

    def __init__(self, kind: FetchErrorKind, message: str = "") -> None:
        super().__init__(message or kind)
        self.kind: FetchErrorKind = kind


@dataclass(frozen=True)
class Board:
    """One company board: ``ats`` is its Source id, ``slug`` the board token as the API
    needs it (case preserved: Lever slugs are case-sensitive). ``category`` is the registry
    category (``indian``, ``big``, ``startup``, ``remote_first``): on an ``indian`` board a
    posting with a blank location counts as in India."""

    ats: str
    slug: str
    company_name: str
    category: str = ""


@dataclass(frozen=True)
class Posting:
    """One posting as collected. ``remote``: the source flags it remote (``draft.location_raw``
    then mentions "Remote" too). ``entry_level``: the source's own metadata says intern /
    entry level (e.g. SmartRecruiters ``experienceLevel``, Ashby ``employmentType`` Intern).
    ``needs_detail``: the list had no description; :meth:`JobBoardClient.describe` fills it."""

    draft: ListingDraft
    remote: bool = False
    entry_level: bool = False
    needs_detail: bool = False


class BoardPage(list[Posting]):
    """What :meth:`JobBoardClient.list_board` returns: the postings, plus ``complete`` (False
    when the adapter stopped at a page cap, so a posting missing from it may still be open)
    and ``company_name`` (the company name the board itself reports, when it has one)."""

    def __init__(
        self,
        postings: list[Posting] | None = None,
        *,
        complete: bool = True,
        company_name: str | None = None,
    ) -> None:
        super().__init__(postings or [])
        self.complete = complete
        self.company_name = company_name


def is_complete(postings: list[Posting]) -> bool:
    """Whether a board read holds every open posting (a plain list always does)."""
    return bool(getattr(postings, "complete", True))


@runtime_checkable
class JobBoardClient(Protocol):
    async def list_board(self, board: Board) -> list[Posting]:
        """Every open posting of ``board`` (a :class:`BoardPage` when it can be partial).
        Raises :class:`BoardFetchError`."""
        ...

    async def describe(self, board: Board, posting: Posting) -> Posting:
        """``posting`` with its description, when the list had none (``needs_detail``).
        Never raises: on any error the posting is returned unchanged."""
        ...

    async def list_aggregator(self, source: str) -> list[Posting]:
        """The student-relevant postings of one aggregator (``AGGREGATOR_SOURCES``), from its
        filtered queries. Raises :class:`BoardFetchError`."""
        ...

    async def list_unstop(self) -> list[Posting]:
        """Open Unstop jobs and internships (spec-personal-sources): a few pages of the
        public search API, every posting mapped (``entry_level`` when its eligibility
        includes Fresher). Contact data never leaves the adapter. Raises
        :class:`BoardFetchError`."""
        ...

    async def aclose(self) -> None:
        """Release connections."""
        ...


_installed: JobBoardClient | None = None
_factory: Callable[[], JobBoardClient] | None = None


def install_job_board_client(
    client: JobBoardClient | None = None, *, factory: Callable[[], JobBoardClient] | None = None
) -> None:
    """Make ``client`` (or a client built by ``factory`` on each use) the process-wide one.
    The jobs build a fresh client per run with the factory, so connections never outlive a
    job."""
    global _installed, _factory
    _installed = client
    _factory = factory


def get_job_board_client() -> JobBoardClient:
    if _installed is not None:
        return _installed
    if _factory is not None:
        return _factory()
    raise RuntimeError(
        "No JobBoardClient is installed (app wiring calls install_job_board_client)"
    )
