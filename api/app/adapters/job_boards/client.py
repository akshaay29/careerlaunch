"""``HttpJobBoardClient``: the JobBoardClient port over httpx (no vendor SDK).

One client per job run (``from_settings`` is the factory app wiring installs). Workable
requests are serialized and spaced ``workable_spacing`` seconds apart, retries included (it
rate-limits hard). One :class:`BodyGate` per client keeps a large board's body alone in
memory.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.adapters.job_boards import aggregators as agg
from app.adapters.job_boards import ats, unstop
from app.adapters.job_boards.http import (
    DEFAULT_MAX_BYTES,
    LARGE_BODY_BYTES,
    BodyGate,
    fetch_json,
    make_client,
)
from app.core.config import get_settings
from app.ports.job_board import (
    AGGREGATOR_SOURCES,
    Board,
    BoardFetchError,
    BoardPage,
    Posting,
)

logger = logging.getLogger("app.adapters.job_boards")


class HttpJobBoardClient:
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        workable_spacing: float = 10.0,
        large_bytes: int = LARGE_BODY_BYTES,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._client = make_client(transport)
        self._gate = BodyGate(large_bytes)
        self._max_bytes = max_bytes
        self._workable_spacing = workable_spacing
        self._workable_lock = asyncio.Lock()
        self._workable_last = 0.0
        self._sleep = sleep

    async def _get(
        self, url: str, params: dict[str, Any] | None = None, *, min_retry_wait: float = 0.0
    ) -> Any:
        return await fetch_json(
            self._client,
            url,
            params=params,
            max_bytes=self._max_bytes,
            min_retry_wait=min_retry_wait,
            gate=self._gate,
            sleep=self._sleep,
        )

    async def list_board(self, board: Board) -> list[Posting]:
        try:
            if board.ats == "greenhouse":
                return ats.map_greenhouse(board, await self._greenhouse(board))
            if board.ats == "lever":
                return ats.map_lever(
                    board, await self._get(ats.lever_url(board), {"mode": "json"})
                )
            if board.ats == "ashby":
                return ats.map_ashby(
                    board,
                    await self._get(ats.ashby_url(board), {"includeCompensation": "false"}),
                )
            if board.ats == "smartrecruiters":
                return await self._smartrecruiters(board)
            if board.ats == "workable":
                async with self._workable_lock:
                    wait = self._workable_last + self._workable_spacing - time.monotonic()
                    if wait > 0:
                        await self._sleep(wait)
                    try:
                        payload = await self._get(
                            ats.workable_url(board),
                            {"details": "true"},
                            min_retry_wait=self._workable_spacing,
                        )
                    finally:
                        self._workable_last = time.monotonic()
                return ats.map_workable(board, payload)
        except (ValueError, TypeError, AttributeError, KeyError):
            raise BoardFetchError("bad_payload") from None
        raise BoardFetchError("bad_payload", f"unknown ats {board.ats!r}")

    async def _greenhouse(self, board: Board) -> Any:
        """The board's jobs with their ``content`` (one call instead of a detail call per
        kept posting; 0.6-11 MB on the largest boards, spec-feed-ux). A body over the byte
        cap falls back to the plain list, whose postings then take the detail path."""
        try:
            return await self._get(ats.greenhouse_url(board), {"content": "true"})
        except BoardFetchError as exc:
            if exc.kind != "too_large":
                raise
            logger.info("greenhouse_content_too_large", extra={"board": board.slug})
        return await self._get(ats.greenhouse_url(board))

    async def _smartrecruiters(self, board: Board) -> BoardPage:
        items: list[Any] = []
        complete = False
        for page in range(ats.SMARTRECRUITERS_MAX_PAGES):
            payload = await self._get(
                ats.smartrecruiters_url(board),
                {"limit": ats.SMARTRECRUITERS_PAGE, "offset": page * ats.SMARTRECRUITERS_PAGE},
            )
            content, total = ats.smartrecruiters_page(payload)
            items.extend(content)
            if not content or len(items) >= total:
                complete = True
                break
        # Stopped at the page cap: a posting beyond it may still be open (no unseen expiry).
        return BoardPage(
            ats.map_smartrecruiters(board, items),
            complete=complete,
            company_name=ats.smartrecruiters_company(items),
        )

    async def describe(self, board: Board, posting: Posting) -> Posting:
        if not posting.needs_detail:
            return posting
        job_id = posting.draft.source_job_id.split(":", 1)[-1]
        try:
            if board.ats == "greenhouse":
                description = ats.greenhouse_description(
                    await self._get(ats.greenhouse_detail_url(board, job_id))
                )
                url = None
            elif board.ats == "smartrecruiters":
                description, url = ats.smartrecruiters_detail(
                    await self._get(ats.smartrecruiters_detail_url(board, job_id))
                )
            else:
                return posting
        except BoardFetchError as exc:
            logger.info("board_detail_failed", extra={"ats": board.ats, "kind": exc.kind})
            return posting
        except Exception:  # a malformed detail never loses the posting
            logger.info("board_detail_failed", extra={"ats": board.ats, "kind": "bad_payload"})
            return posting
        updates: dict[str, Any] = {"description": description}
        if url:
            updates["url"] = url
        try:
            draft = posting.draft.model_copy(update=updates)
            # model_copy skips validation: re-validate the changed fields.
            draft = type(posting.draft).model_validate(draft.model_dump())
        except Exception:
            return posting
        return Posting(
            draft=draft, remote=posting.remote, entry_level=posting.entry_level,
            needs_detail=False,
        )

    async def list_aggregator(self, source: str) -> list[Posting]:
        if source not in AGGREGATOR_SOURCES:
            raise BoardFetchError("bad_payload", f"unknown aggregator {source!r}")
        try:
            if source == "remoteok":
                return agg.map_remoteok(await self._get(agg.REMOTEOK_URL))
            if source == "himalayas":
                return await self._himalayas()
            return await self._jobicy()
        except (ValueError, TypeError, AttributeError, KeyError):
            raise BoardFetchError("bad_payload") from None

    async def _himalayas(self) -> list[Posting]:
        seen: dict[str, Posting] = {}
        for query in agg.HIMALAYAS_QUERIES:
            for page in range(1, agg.HIMALAYAS_MAX_PAGES + 1):
                jobs = agg.himalayas_jobs(
                    await self._get(agg.HIMALAYAS_SEARCH_URL, {**query, "page": page})
                )
                for posting in agg.map_himalayas(jobs):
                    seen.setdefault(posting.draft.source_job_id, posting)
                if not jobs:
                    break
                await self._sleep(1.0)
        return list(seen.values())

    async def _jobicy(self) -> list[Posting]:
        seen: dict[str, Posting] = {}
        for query in agg.JOBICY_QUERIES:
            jobs = agg.jobicy_jobs(await self._get(agg.JOBICY_URL, query))
            for posting in agg.map_jobicy(jobs):
                seen.setdefault(posting.draft.source_job_id, posting)
            await self._sleep(1.0)
        return list(seen.values())

    async def list_unstop(self) -> list[Posting]:
        """At most ``unstop.MAX_PAGES`` pages of jobs and of internships, one second apart
        (spec-personal-sources). A page that fails after others were read ends the read:
        the pages read are kept, as a ``BoardPage`` with ``complete`` False. A failure before
        any page raises :class:`BoardFetchError`."""
        seen: dict[str, Posting] = {}
        pages = 0
        try:
            for opportunity in unstop.OPPORTUNITIES:
                for page in range(1, unstop.MAX_PAGES + 1):
                    try:
                        items, last_page = unstop.unstop_page(
                            await self._get(
                                unstop.SEARCH_URL, unstop.page_params(opportunity, page)
                            )
                        )
                    except (ValueError, TypeError, AttributeError, KeyError):
                        raise BoardFetchError("bad_payload") from None
                    pages += 1
                    for posting in unstop.map_unstop(items):
                        seen.setdefault(posting.draft.source_job_id, posting)
                    await self._sleep(1.0)
                    if not items or page >= last_page:
                        break
        except BoardFetchError:
            if pages == 0:
                raise
            return BoardPage(list(seen.values()), complete=False)
        return list(seen.values())

    async def aclose(self) -> None:
        await self._client.aclose()


def from_settings() -> HttpJobBoardClient:
    settings = get_settings()
    return HttpJobBoardClient(
        max_bytes=settings.board_max_response_bytes,
        workable_spacing=settings.workable_spacing_seconds,
    )
