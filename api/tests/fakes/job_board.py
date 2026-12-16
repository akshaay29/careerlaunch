"""In-memory JobBoardClient (spec-multi-source-collection): canned postings or errors per board
and per aggregator, an optional delay per board; records every call."""

import asyncio
from typing import Any

from app.ports.job_board import Board, BoardPage, Posting
from app.ports.source_adapter import ListingDraft


def posting(
    source: str,
    job_id: str,
    title: str = "Software Engineer Intern",
    *,
    company: str = "Acme",
    location: str = "Bengaluru, India",
    remote: bool = False,
    entry_level: bool = False,
    needs_detail: bool = False,
    job_type: Any = None,
) -> Posting:
    return Posting(
        draft=ListingDraft(
            source=source,
            source_job_id=job_id,
            url=f"https://jobs.example.test/{source}/{job_id}",
            title=title,
            company_raw=company,
            location_raw=location,
            job_type=job_type,
            description="" if needs_detail else "Python and SQL.",
        ),
        remote=remote,
        entry_level=entry_level,
        needs_detail=needs_detail,
    )


class FakeJobBoardClient:
    def __init__(
        self,
        boards: dict[tuple[str, str], list[Posting] | Exception] | None = None,
        aggregators: dict[str, list[Posting] | Exception] | None = None,
        delays: dict[tuple[str, str], float] | None = None,
        unstop: list[Posting] | Exception | None = None,
    ) -> None:
        self.unstop = unstop if unstop is not None else []
        self.unstop_calls = 0
        self.boards = boards or {}
        self.delays = delays or {}
        self.aggregators = aggregators or {}
        self.board_calls: list[tuple[str, str]] = []
        self.aggregator_calls: list[str] = []
        self.described: list[str] = []
        self.closed = 0

    async def list_board(self, board: Board) -> list[Posting]:
        self.board_calls.append((board.ats, board.slug))
        delay = self.delays.get((board.ats, board.slug))
        if delay:
            await asyncio.sleep(delay)
        answer = self.boards.get((board.ats, board.slug), [])
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, BoardPage):
            return BoardPage(list(answer), complete=answer.complete)
        return list(answer)

    async def describe(self, board: Board, posting: Posting) -> Posting:
        if not posting.needs_detail:
            return posting
        self.described.append(posting.draft.source_job_id)
        draft = posting.draft.model_copy(update={"description": "Described: Python, Docker."})
        return Posting(draft, posting.remote, posting.entry_level, needs_detail=False)

    async def list_unstop(self) -> list[Posting]:
        self.unstop_calls += 1
        if isinstance(self.unstop, Exception):
            raise self.unstop
        if isinstance(self.unstop, BoardPage):
            return BoardPage(list(self.unstop), complete=self.unstop.complete)
        return list(self.unstop)

    async def list_aggregator(self, source: str) -> list[Posting]:
        self.aggregator_calls.append(source)
        answer = self.aggregators.get(source, [])
        if isinstance(answer, Exception):
            raise answer
        return list(answer)

    async def aclose(self) -> None:
        self.closed += 1
