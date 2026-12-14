"""System collection of public company boards and remote-job aggregators into the shared pool
(spec-multi-source-collection). The JobBoardClient port does the HTTP; this module decides
what to read, filters for relevance, and ingests through ``service.ingest_drafts`` as the
System (``collected_by`` None).

* :func:`collect_boards` (the ``listings.collect_boards`` job): one slice of a board pass. It
  reads at most ``BOARD_BATCH_SIZE`` enabled boards after the ``after_id`` cursor,
  ``BOARD_CONCURRENCY`` at a time, and starts no new slice of boards after
  ``BOARD_JOB_BUDGET_SECONDS``. Board status is committed per slice. The kept drafts are
  ingested in one call, so one ``ListingsIngested`` per job. While boards remain, it
  re-enqueues itself as ``listings.collect_boards:pass:<pass_id>:<cursor>``; the last job
  closes the pass (``source_passes``). A repeat (at-least-once delivery) re-reads the same
  boards, and the upsert makes that a no-op.
* :func:`collect_aggregators` (``listings.collect_aggregators``, every 12 h): each enabled
  aggregator once, with its own pass row.

Ops counts: ``listings.boards_collected`` per board job, ``listings.board_pass_finished`` per
pass, and ``listings.aggregators_collected`` per aggregator. They hold boards ok/failed/
disabled, postings fetched and kept, rejections by reason (``not_tech``, ``too_senior``,
``location``), details fetched, duplicates, Listings ingested and created, and elapsed ms.
They hold counts only, never text.
"""

import asyncio
import logging
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.jobs import enqueue
from app.core.ops import record_event
from app.modules.listings import relevance, repo
from app.modules.listings.models import CompanyBoard
from app.modules.listings.tasks import COLLECT_BOARDS
from app.ports.job_board import (
    AGGREGATOR_SOURCES,
    ATS_SOURCES,
    Board,
    BoardFetchError,
    JobBoardClient,
    Posting,
    get_job_board_client,
)
from app.ports.source_adapter import ListingDraft

logger = logging.getLogger("app.listings.collection")

SKIPPED_EVENT = "listings.collect_skipped"
BOARDS_EVENT = "listings.boards_collected"
PASS_FINISHED_EVENT = "listings.board_pass_finished"
AGGREGATORS_EVENT = "listings.aggregators_collected"


@dataclass
class Tally:
    """What one board or aggregator read gave, after the relevance filter."""

    fetched: int = 0
    kept: list[ListingDraft] = field(default_factory=list)
    rejected: Counter[str] = field(default_factory=Counter)
    details: int = 0


async def filter_postings(
    client: JobBoardClient, board: Board | None, postings: list[Posting], *, detail_max: int
) -> Tally:
    """Keep the relevant postings (see ``relevance``), with descriptions fetched for at most
    ``detail_max`` kept postings whose list had none."""
    tally = Tally(fetched=len(postings))
    for posting in postings:
        draft = posting.draft
        reason = relevance.rejection(
            draft.title, draft.location_raw, remote=posting.remote,
            entry_level=posting.entry_level,
            india_board=board is not None and board.category == "indian",
        )
        if reason is not None:
            tally.rejected[reason] += 1
            continue
        if posting.needs_detail and board is not None and tally.details < detail_max:
            tally.details += 1
            posting = await client.describe(board, posting)
        tally.kept.append(posting.draft)
    return tally


async def _enabled_sources(candidates: tuple[str, ...]) -> list[str]:
    async with get_sessionmaker()() as session:
        sources = await repo.source_labels(session)
    return [s.id for s in sources if s.enabled and s.id in candidates]


async def _skip(reason: str, entity_type: str) -> None:
    async with get_sessionmaker()() as session:
        await record_event(session, SKIPPED_EVENT, entity_type=entity_type, counts={reason: 1})
        await session.commit()


def _board(row: CompanyBoard) -> Board:
    return Board(
        ats=row.ats, slug=row.slug, company_name=row.company_name, category=row.category
    )


@dataclass
class BoardJobResult:
    boards: int = 0
    ok: int = 0
    failed: int = 0
    disabled: int = 0
    cursor: int = 0
    continued: bool = False
    finished_pass: bool = False
    ingested: int = 0


async def _read_board(
    client: JobBoardClient, board: Board, detail_max: int
) -> Tally | BoardFetchError:
    try:
        postings = await client.list_board(board)
    except BoardFetchError as exc:
        return exc
    except Exception:  # an adapter bug must not stop the pass; count it as a bad payload
        logger.exception("board_read_crashed", extra={"ats": board.ats})
        return BoardFetchError("bad_payload")
    return await filter_postings(client, board, postings, detail_max=detail_max)


async def collect_boards(
    *, pass_id: uuid.UUID | None = None, after_id: int = 0
) -> BoardJobResult | None:
    """One board job (see the module doc). Returns None when collection is switched off."""
    settings = get_settings()
    if not settings.board_collection_enabled:
        await _skip("disabled", "boards")
        return None
    ats = await _enabled_sources(ATS_SOURCES)
    if not ats:
        await _skip("source_disabled", "boards")
        return None
    pass_id = pass_id or uuid.uuid7()
    async with get_sessionmaker()() as session:
        rows = await repo.boards_after(
            session, after_id=after_id, limit=settings.board_batch_size, ats=ats
        )
    result = BoardJobResult(cursor=after_id)
    rejected: Counter[str] = Counter()
    fetched = details = 0
    kept: list[ListingDraft] = []
    started = time.monotonic()
    client = get_job_board_client()
    stopped_early = False
    try:
        step = settings.board_concurrency
        for start in range(0, len(rows), step):
            if time.monotonic() - started >= settings.board_job_budget_seconds:
                stopped_early = True
                break
            chunk = rows[start : start + step]
            reads = await asyncio.gather(
                *(_read_board(client, _board(r), settings.board_detail_max) for r in chunk)
            )
            per_source: dict[str, list[int]] = {}
            async with get_sessionmaker()() as session:
                for row, read in zip(chunk, reads, strict=True):
                    counts = per_source.setdefault(row.ats, [0, 0])
                    if isinstance(read, BoardFetchError):
                        counts[1] += 1
                        result.failed += 1
                        if await repo.board_failed(
                            session,
                            row.id,
                            error=read.kind,
                            disable_after=settings.board_disable_after_failures,
                        ):
                            result.disabled += 1
                            logger.warning(
                                "board_disabled", extra={"ats": row.ats, "board_id": row.id}
                            )
                        continue
                    counts[0] += 1
                    result.ok += 1
                    await repo.board_ok(session, row.id)
                    fetched += read.fetched
                    details += read.details
                    rejected.update(read.rejected)
                    kept.extend(read.kept)
                for source, (ok, failed) in per_source.items():
                    await repo.pass_add(
                        session, pass_id=pass_id, source=source, ok=ok, failed=failed
                    )
                await session.commit()
            result.boards += len(chunk)
            result.cursor = chunk[-1].id
    finally:
        await client.aclose()

    # Imported here: service imports tasks, and collection is imported by tasks.
    from app.modules.listings import service

    more = stopped_early or len(rows) == settings.board_batch_size
    async with get_sessionmaker()() as session:
        counts = await service.ingest_drafts(session, kept, collected_by=None)
        result.ingested = counts.listings
        if more and result.boards > 0:
            await enqueue(
                session,
                COLLECT_BOARDS,
                f"{COLLECT_BOARDS}:pass:{pass_id}:{result.cursor}",
                pass_id=pass_id,
                after_id=result.cursor,
            )
            result.continued = True
        else:
            closed = await repo.finish_pass(session, pass_id)
            result.finished_pass = True
            await record_event(
                session,
                PASS_FINISHED_EVENT,
                entity_type="boards",
                entity_id=pass_id,
                counts={
                    "sources": len(closed),
                    "succeeded": sum(1 for p in closed if p.succeeded),
                    "boards_ok": sum(p.ok for p in closed),
                    "boards_failed": sum(p.failed for p in closed),
                },
            )
        await record_event(
            session,
            BOARDS_EVENT,
            entity_type="boards",
            entity_id=pass_id,
            counts={
                "boards": result.boards,
                "boards_ok": result.ok,
                "boards_failed": result.failed,
                "boards_disabled": result.disabled,
                "fetched": fetched,
                "kept": len(kept),
                "not_tech": rejected["not_tech"],
                "too_senior": rejected["too_senior"],
                "location": rejected["location"],
                "details": details,
                "duplicates": counts.duplicates,
                "ingested": counts.listings,
                "created": counts.created,
                "rejected": counts.rejected,
                "cursor": result.cursor,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            },
        )
        await session.commit()
    return result


@dataclass
class AggregatorResult:
    source: str
    ok: bool
    fetched: int = 0
    kept: int = 0
    ingested: int = 0


async def collect_aggregators() -> list[AggregatorResult] | None:
    """Each enabled aggregator once (the ``listings.collect_aggregators`` job). One failing
    aggregator never stops the others; its pass row is not succeeded."""
    settings = get_settings()
    if not settings.aggregator_collection_enabled:
        await _skip("disabled", "aggregators")
        return None
    sources = await _enabled_sources(AGGREGATOR_SOURCES)
    if not sources:
        await _skip("source_disabled", "aggregators")
        return None
    from app.modules.listings import service

    pass_id = uuid.uuid7()
    results: list[AggregatorResult] = []
    client = get_job_board_client()
    try:
        for source in sources:
            started = time.monotonic()
            error: str | None = None
            try:
                tally = await filter_postings(
                    client, None, await client.list_aggregator(source), detail_max=0
                )
            except BoardFetchError as exc:
                error, tally = exc.kind, Tally()
            except Exception:
                logger.exception("aggregator_read_crashed", extra={"source": source})
                error, tally = "bad_payload", Tally()
            if error is not None:
                logger.warning("aggregator_failed", extra={"source": source, "kind": error})
            async with get_sessionmaker()() as session:
                await repo.pass_add(
                    session,
                    pass_id=pass_id,
                    source=source,
                    ok=int(error is None),
                    failed=int(error is not None),
                )
                counts = await service.ingest_drafts(session, tally.kept, collected_by=None)
                await record_event(
                    session,
                    AGGREGATORS_EVENT,
                    entity_type=source,
                    entity_id=pass_id,
                    counts={
                        "ok": int(error is None),
                        "fetched": tally.fetched,
                        "kept": len(tally.kept),
                        "not_tech": tally.rejected["not_tech"],
                        "too_senior": tally.rejected["too_senior"],
                        "location": tally.rejected["location"],
                        "duplicates": counts.duplicates,
                        "ingested": counts.listings,
                        "created": counts.created,
                        "rejected": counts.rejected,
                        "elapsed_ms": int((time.monotonic() - started) * 1000),
                    },
                )
                await session.commit()
            results.append(
                AggregatorResult(
                    source, error is None, tally.fetched, len(tally.kept), counts.listings
                )
            )
    finally:
        await client.aclose()
    async with get_sessionmaker()() as session:
        await repo.finish_pass(session, pass_id)
        await session.commit()
    return results
