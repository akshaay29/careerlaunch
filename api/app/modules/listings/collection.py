"""System collection of public company boards and remote-job aggregators into the shared pool
(spec-multi-source-collection). The JobBoardClient port does the HTTP; this module decides
what to read, filters for relevance, and ingests through ``service.ingest_drafts`` as the
System (``collected_by`` None).

* :func:`collect_boards` (the ``listings.collect_boards`` job): one slice of a board pass. It
  reads at most ``BOARD_BATCH_SIZE`` enabled boards after the ``after_id`` cursor,
  ``BOARD_CONCURRENCY`` at a time, each under ``BOARD_READ_TIMEOUT_SECONDS`` (details
  included). It starts no new chunk after its budget: ``BOARD_JOB_BUDGET_SECONDS``, cut to
  what is left of the running drain. Each chunk commits its board status, pass counts and
  ingest together. While boards remain, it re-enqueues itself as
  ``listings.collect_boards:pass:<pass_id>:<cursor>``; the last job closes the pass
  (``source_passes``) and settles auto-disable. The scheduled first job's ``pass_id`` is
  derived from the UTC date, so a retried first job joins the same pass. A repeated job
  (at-least-once delivery) re-reads the same boards and counts nothing twice.
* :func:`collect_aggregators` (``listings.collect_aggregators``, every 12 h): each enabled
  aggregator once, with its own pass row; an aggregator read less than
  ``AGGREGATOR_MIN_INTERVAL`` ago is skipped (a retried job does not hit it again).

* :func:`collect_unstop` (``listings.collect_unstop``, spec-personal-sources): ONE read of
  Unstop's public search per 12-hour slot, for every Student who turned Unstop on (plus at
  most one extra read an hour for Students who just turned it on). The kept
  postings (tech, open to freshers, not senior) are ingested PRIVATELY for each of those
  Students (``service.ingest_drafts(..., private=True)``), filtered by their Preferences job
  types, while the drain has time; the read keeps an ``unstop`` pass row (unseen expiry).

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
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.jobs import drain_time_left, enqueue
from app.core.ops import record_event
from app.modules.listings import relevance, repo
from app.modules.listings.models import CompanyBoard
from app.modules.listings.tasks import COLLECT_BOARDS
from app.ports.job_board import (
    AGGREGATOR_SOURCES,
    ATS_SOURCES,
    TRANSIENT_ERRORS,
    Board,
    BoardFetchError,
    JobBoardClient,
    Posting,
    get_job_board_client,
    is_complete,
)
from app.ports.source_adapter import UNSTOP_SOURCE, ListingDraft

logger = logging.getLogger("app.listings.collection")

SKIPPED_EVENT = "listings.collect_skipped"
BOARDS_EVENT = "listings.boards_collected"
PASS_FINISHED_EVENT = "listings.board_pass_finished"
AGGREGATORS_EVENT = "listings.aggregators_collected"
UNSTOP_EVENT = "listings.unstop_collected"

# One board read, its detail calls included, never takes longer than this.
BOARD_READ_TIMEOUT_SECONDS = 40.0
# Details stop this long before the read's timeout, so a slow detail never loses the list.
DETAIL_MARGIN_SECONDS = 5.0
# Left of the drain after the last chunk: its ingest, commit and the continuation.
DRAIN_MARGIN_SECONDS = 15.0
# An aggregator read more recently than this is skipped (the job runs every 12 h).
AGGREGATOR_MIN_INTERVAL = timedelta(hours=11, minutes=30)
# spec-personal-sources: Unstop is read at most once per 12-hour slot.
UNSTOP_MIN_INTERVAL = timedelta(hours=11, minutes=30)
# Students served by one Unstop job, and the drain time kept back for the last one.
UNSTOP_MAX_OWNERS = 1000
UNSTOP_OWNER_MARGIN_SECONDS = 20.0
# After a failed read, and between extra reads (Students who just turned Unstop on).
UNSTOP_RETRY_INTERVAL = timedelta(hours=1)
# Less drain than this left: the read is not started (nothing recorded).
UNSTOP_MIN_DRAIN_SECONDS = 60.0
_PASS_NAMESPACE = uuid.UUID("0193a6c0-0000-7000-8000-000000000022")


@dataclass
class Tally:
    """What one board or aggregator read gave, after the relevance filter."""

    fetched: int = 0
    kept: list[ListingDraft] = field(default_factory=list)
    rejected: Counter[str] = field(default_factory=Counter)
    details: int = 0
    complete: bool = True


async def filter_postings(
    client: JobBoardClient,
    board: Board | None,
    postings: list[Posting],
    *,
    detail_max: int,
    deadline: float | None = None,
) -> Tally:
    """Keep the relevant postings (see ``relevance``), with descriptions fetched for at most
    ``detail_max`` kept postings whose list had none, and none after ``deadline``
    (``time.monotonic()``). A detail that fails in any way keeps the posting as it was. The
    postings list is emptied afterwards, so the rejected ones (and their descriptions) can be
    freed at once."""
    tally = Tally(fetched=len(postings), complete=is_complete(postings))
    india_board = board is not None and board.category == "indian"
    for posting in postings:
        draft = posting.draft
        reason = relevance.rejection(
            draft.title, draft.location_raw, remote=posting.remote,
            entry_level=posting.entry_level, india_board=india_board,
        )
        if reason is not None:
            tally.rejected[reason] += 1
            continue
        if (
            posting.needs_detail
            and board is not None
            and tally.details < detail_max
            and (deadline is None or time.monotonic() < deadline)
        ):
            tally.details += 1
            try:
                posting = await client.describe(board, posting)
            except Exception:  # describe never raises by contract; an adapter bug still won't
                logger.warning("board_detail_crashed", extra={"ats": board.ats})
        tally.kept.append(posting.draft)
    postings.clear()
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


def scheduled_pass_id(now: datetime | None = None) -> uuid.UUID:
    """The pass id of the scheduled (first) board job: one per UTC day, so a retried first
    job joins the same pass instead of starting another."""
    day = (now or datetime.now(UTC)).astimezone(UTC).date().isoformat()
    return uuid.uuid5(_PASS_NAMESPACE, f"boards:{day}")


def _job_deadline(started: float, budget: float) -> float:
    """When the job starts no new chunk: its own budget, cut so the last chunk (at most one
    board timeout) and the wrap-up still end inside the running drain."""
    deadline = started + budget
    left = drain_time_left()
    if left is not None:
        deadline = min(
            deadline,
            time.monotonic() + left - BOARD_READ_TIMEOUT_SECONDS - DRAIN_MARGIN_SECONDS,
        )
    return deadline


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
    started = time.monotonic()
    try:
        async with asyncio.timeout(BOARD_READ_TIMEOUT_SECONDS):
            postings = await client.list_board(board)
            return await filter_postings(
                client,
                board,
                postings,
                detail_max=detail_max,
                deadline=started + BOARD_READ_TIMEOUT_SECONDS - DETAIL_MARGIN_SECONDS,
            )
    except TimeoutError:
        return BoardFetchError("timeout")
    except BoardFetchError as exc:
        return exc
    except Exception:  # an adapter bug must not stop the pass; count it as a bad payload
        logger.exception("board_read_crashed", extra={"ats": board.ats})
        return BoardFetchError("bad_payload")


async def _close_pass(
    session: AsyncSession, pass_id: uuid.UUID, disable_after: int
) -> repo.FinishedPass:
    finished = await repo.finish_pass(session, pass_id, disable_after=disable_after)
    if finished.rows:
        await record_event(
            session,
            PASS_FINISHED_EVENT,
            entity_type="boards",
            entity_id=pass_id,
            counts={
                "sources": len(finished.rows),
                "succeeded": sum(1 for p in finished.rows if p.succeeded),
                "boards_ok": sum(p.ok for p in finished.rows),
                "boards_failed": sum(p.failed for p in finished.rows),
                "boards_disabled": finished.disabled,
            },
        )
    if finished.disabled:
        logger.warning("boards_disabled", extra={"count": finished.disabled})
    return finished


async def _stop_continuation(pass_id: uuid.UUID | None, reason: str) -> None:
    """Collection was switched off mid-pass: close the pass so it does not hang open."""
    await _skip(reason, "boards")
    if pass_id is None:
        return
    async with get_sessionmaker()() as session:
        await _close_pass(session, pass_id, get_settings().board_disable_after_failures)
        await session.commit()


async def collect_boards(
    *, pass_id: uuid.UUID | None = None, after_id: int = 0
) -> BoardJobResult | None:
    """One board job (see the module doc). Returns None when collection is switched off."""
    settings = get_settings()
    if not settings.board_collection_enabled:
        await _stop_continuation(pass_id, "disabled")
        return None
    ats = await _enabled_sources(ATS_SOURCES)
    if not ats:
        await _stop_continuation(pass_id, "source_disabled")
        return None
    pass_id = pass_id or scheduled_pass_id()
    async with get_sessionmaker()() as session:
        rows = await repo.boards_after(
            session, after_id=after_id, limit=settings.board_batch_size, ats=ats
        )
    # Imported here: service imports tasks, and collection is imported by tasks.
    from app.modules.listings import service

    result = BoardJobResult(cursor=after_id)
    rejected: Counter[str] = Counter()
    fetched = details = kept = duplicates = created = refused = 0
    started = time.monotonic()
    deadline = _job_deadline(started, settings.board_job_budget_seconds)
    client = get_job_board_client()
    stopped_early = False
    try:
        step = settings.board_concurrency
        for start in range(0, len(rows), step):
            if time.monotonic() >= deadline:
                stopped_early = True
                break
            chunk = rows[start : start + step]
            reads = await asyncio.gather(
                *(_read_board(client, _board(r), settings.board_detail_max) for r in chunk),
                return_exceptions=True,
            )
            ids: dict[str, tuple[list[int], list[int]]] = {}
            drafts: list[ListingDraft] = []
            async with get_sessionmaker()() as session:
                for row, read in zip(chunk, reads, strict=True):
                    ok_ids, failed_ids = ids.setdefault(row.ats, ([], []))
                    if isinstance(read, BaseException) and not isinstance(read, BoardFetchError):
                        read = BoardFetchError("bad_payload")
                    if isinstance(read, BoardFetchError):
                        failed_ids.append(row.id)
                        result.failed += 1
                        await repo.board_failed(
                            session,
                            row.id,
                            pass_id=pass_id,
                            error=read.kind,
                            counts=read.kind not in TRANSIENT_ERRORS,
                        )
                        continue
                    ok_ids.append(row.id)
                    result.ok += 1
                    await repo.board_ok(session, row.id, complete=read.complete)
                    fetched += read.fetched
                    details += read.details
                    rejected.update(read.rejected)
                    drafts.extend(read.kept)
                for source, (ok_ids, failed_ids) in ids.items():
                    await repo.pass_add(
                        session,
                        pass_id=pass_id,
                        source=source,
                        ok_ids=ok_ids,
                        failed_ids=failed_ids,
                    )
                if drafts:
                    counts = await service.ingest_drafts(session, drafts, collected_by=None)
                    result.ingested += counts.listings
                    created += counts.created
                    refused += counts.rejected
                    duplicates += counts.duplicates
                    kept += len(drafts)
                await session.commit()
            del drafts, reads
            result.boards += len(chunk)
            result.cursor = chunk[-1].id
    finally:
        await client.aclose()

    more = stopped_early or len(rows) == settings.board_batch_size
    async with get_sessionmaker()() as session:
        if more:
            await enqueue(
                session,
                COLLECT_BOARDS,
                f"{COLLECT_BOARDS}:pass:{pass_id}:{result.cursor}",
                pass_id=pass_id,
                after_id=result.cursor,
            )
            result.continued = True
        else:
            finished = await _close_pass(
                session, pass_id, settings.board_disable_after_failures
            )
            result.finished_pass = True
            result.disabled = finished.disabled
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
                "kept": kept,
                "not_tech": rejected["not_tech"],
                "too_senior": rejected["too_senior"],
                "location": rejected["location"],
                "details": details,
                "duplicates": duplicates,
                "ingested": result.ingested,
                "created": created,
                "rejected": refused,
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


def aggregator_pass_id(now: datetime | None = None) -> uuid.UUID:
    """One aggregator pass per 12-hour UTC slot (a retried job joins the same pass)."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    return uuid.uuid5(_PASS_NAMESPACE, f"aggregators:{moment.date().isoformat()}:{moment.hour // 12}")


async def _collect_aggregator(
    client: JobBoardClient, source: str, pass_id: uuid.UUID
) -> AggregatorResult:
    from app.modules.listings import service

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
        # An aggregator has no board: it counts as board 1 of its pass row.
        await repo.pass_add(
            session,
            pass_id=pass_id,
            source=source,
            ok_ids=[1] if error is None else [],
            failed_ids=[1] if error is not None else [],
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
    return AggregatorResult(source, error is None, tally.fetched, len(tally.kept), counts.listings)


async def collect_aggregators() -> list[AggregatorResult] | None:
    """Each enabled aggregator once (the ``listings.collect_aggregators`` job). One failing
    aggregator never stops the others; its pass row is not succeeded. An aggregator whose
    last pass started under ``AGGREGATOR_MIN_INTERVAL`` ago is skipped. The pass is always
    closed, whatever happened."""
    settings = get_settings()
    if not settings.aggregator_collection_enabled:
        await _skip("disabled", "aggregators")
        return None
    sources = await _enabled_sources(AGGREGATOR_SOURCES)
    if not sources:
        await _skip("source_disabled", "aggregators")
        return None
    pass_id = aggregator_pass_id()
    results: list[AggregatorResult] = []
    client = get_job_board_client()
    try:
        for source in sources:
            async with get_sessionmaker()() as session:
                last = await repo.last_pass_start(session, source)
            if last is not None and datetime.now(UTC) - last < AGGREGATOR_MIN_INTERVAL:
                logger.info("aggregator_recent", extra={"source": source})
                continue
            try:
                results.append(await _collect_aggregator(client, source, pass_id))
            except Exception:  # e.g. the database refused the batch: the others still run
                logger.exception("aggregator_collect_failed", extra={"source": source})
                results.append(AggregatorResult(source, False))
    finally:
        try:
            await client.aclose()
        finally:
            async with get_sessionmaker()() as session:
                await repo.finish_pass(session, pass_id)
                await session.commit()
    return results


@dataclass(frozen=True)
class UnstopResult:
    ok: bool
    fetched: int = 0
    kept: int = 0
    owners: int = 0
    ingested: int = 0


async def _unstop_mode(session: AsyncSession, now: datetime) -> str | None:
    """What an Unstop job should do now: ``full`` (the 12-hour read for every Student who has
    it on: the last SUCCEEDED read is :data:`UNSTOP_MIN_INTERVAL` old, and any read, failed
    ones included, is :data:`UNSTOP_RETRY_INTERVAL` old), ``extra`` (a read for the Students
    who turned it on since they were last served, at most once per
    :data:`UNSTOP_RETRY_INTERVAL`), or None."""
    if not await repo.any_personal_source_owner(session, UNSTOP_SOURCE):
        return None
    last_ok = await repo.last_pass_start(session, UNSTOP_SOURCE, succeeded=True)
    last_any = await repo.last_pass_start(session, UNSTOP_SOURCE)
    if (last_ok is None or now - last_ok >= UNSTOP_MIN_INTERVAL) and (
        last_any is None or now - last_any >= UNSTOP_RETRY_INTERVAL
    ):
        return "full"
    if last_any is not None and now - last_any < UNSTOP_RETRY_INTERVAL:
        return None  # any read (a failed one too) under an hour ago
    if await repo.unstop_owners(session, unserved_only=True, limit=1):
        served = await repo.last_served(session, UNSTOP_SOURCE)
        if served is None or now - served >= UNSTOP_RETRY_INTERVAL:
            return "extra"
    return None


async def unstop_due(session: AsyncSession, now: datetime) -> bool:
    """Whether the sweep should enqueue ``listings.collect_unstop`` now."""
    return await _unstop_mode(session, now) is not None


async def _serve_owner(
    owner_id: uuid.UUID, kept: list[ListingDraft]
) -> "service.IngestCounts | None":
    """Ingest the Unstop postings ``kept`` privately for one Student, filtered by their
    Preferences job types, and mark them served; None when they have Unstop off (their toggle
    is re-checked under its row lock)."""
    from app.modules.listings import personal, service
    from app.modules.profile import service as profile_service

    async with get_sessionmaker()() as session:
        if not await repo.personal_source_enabled(session, owner_id, UNSTOP_SOURCE, lock=True):
            return None
        prefs = await profile_service.get_preferences(session, owner_id)
        job_types = list(prefs.job_types) if prefs is not None else []
        drafts = personal.private_drafts(owner_id, personal.for_job_types(kept, job_types))
        counts = await service.ingest_drafts(session, drafts, collected_by=owner_id, private=True)
        await repo.mark_served(session, owner_id, UNSTOP_SOURCE)
        await session.commit()
    return counts


async def collect_unstop(pass_id: uuid.UUID | None = None) -> UnstopResult | None:
    """The ``listings.collect_unstop`` job (see the module docstring). Skipped (recorded in
    ``listings.collect_skipped``) when the ``unstop`` Source is disabled, nothing is due
    (:func:`_unstop_mode`), or the drain has under :data:`UNSTOP_MIN_DRAIN_SECONDS` left
    (nothing is recorded, so the next sweep tries again).

    A ``full`` read keeps an ``unstop`` pass row: succeeded only when every page was read,
    so a failed or partial read never counts as the slot's read (nor for unseen expiry). The
    pages read are still ingested. An ``extra`` read serves only Students not served since
    they turned Unstop on, and keeps no pass row. Students are served least recently served
    first; those left when the drain runs short are counted (``owners_deferred``) and come
    first next time. Each Student's ingest re-checks their toggle under its row lock."""
    from app.modules.listings import personal

    if UNSTOP_SOURCE not in await _enabled_sources((UNSTOP_SOURCE,)):
        await _skip("source_disabled", UNSTOP_SOURCE)
        return None
    now = datetime.now(UTC)
    pass_id = pass_id or personal.unstop_pass_id(now)
    async with get_sessionmaker()() as session:
        mode = await _unstop_mode(session, now)
        # A retry of a job that crashed mid-read joins its pass.
        if await repo.pass_exists(session, pass_id, UNSTOP_SOURCE, unfinished=True):
            mode = "full"
    if mode is None:
        await _skip("recent", UNSTOP_SOURCE)
        return None
    left = drain_time_left()
    if left is not None and left < UNSTOP_MIN_DRAIN_SECONDS:
        await _skip("no_time", UNSTOP_SOURCE)
        return None
    started = time.monotonic()
    error: str | None = None
    client = get_job_board_client()
    try:
        postings = await client.list_unstop()
    except BoardFetchError as exc:
        error, postings = exc.kind, []
    except Exception:
        logger.exception("unstop_read_crashed")
        error, postings = "bad_payload", []
    finally:
        await client.aclose()
    complete = error is None and is_complete(postings)
    fetched = len(postings)
    open_to_freshers = [p.draft for p in postings if p.entry_level]
    kept, rejected = personal.relevant(open_to_freshers, entry_level=True)
    rejected["not_fresher"] = fetched - len(open_to_freshers)
    if mode == "full":
        async with get_sessionmaker()() as session:
            await repo.pass_add(
                session,
                pass_id=pass_id,
                source=UNSTOP_SOURCE,
                ok_ids=[1] if complete else [],
                failed_ids=[] if complete else [1],
            )
            await session.commit()
    served = ingested = deferred = 0
    if fetched:
        async with get_sessionmaker()() as session:
            owners = await repo.unstop_owners(
                session, unserved_only=mode == "extra", limit=UNSTOP_MAX_OWNERS
            )
        for index, owner_id in enumerate(owners):
            left = drain_time_left()
            if left is not None and left < UNSTOP_OWNER_MARGIN_SECONDS:
                deferred = len(owners) - index
                break
            counts = await _serve_owner(owner_id, kept)
            if counts is None:
                continue
            served += 1
            ingested += counts.listings
    async with get_sessionmaker()() as session:
        if mode == "full":
            await repo.finish_pass(session, pass_id)
        await record_event(
            session,
            UNSTOP_EVENT,
            entity_type=UNSTOP_SOURCE,
            entity_id=pass_id,
            counts={
                "ok": int(complete),
                "extra": int(mode == "extra"),
                "fetched": fetched,
                "kept": len(kept),
                "not_fresher": rejected["not_fresher"],
                "not_tech": rejected["not_tech"],
                "too_senior": rejected["too_senior"],
                "location": rejected["location"],
                "owners": served,
                "owners_deferred": deferred,
                "ingested": ingested,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            },
        )
        await session.commit()
    if not complete:
        logger.warning("unstop_failed", extra={"kind": error or "partial"})
    return UnstopResult(complete, fetched, len(kept), served, ingested)


UNSTOP_REFRESH_EVENT = "listings.unstop_refreshed"
# The error kinds of an Unstop refresh row that did not finish (the web maps them to text).
UNSTOP_READ_FAILED = "read_failed"


async def refresh_unstop_for_owner(owner_id: uuid.UUID, run_id: uuid.UUID) -> UnstopResult | None:
    """The ``listings.refresh_unstop`` job ("Refresh now", spec-refresh-incremental): one read
    of Unstop's public search for one Student, who has Unstop on. Their ``provider_runs`` row
    (purpose ``unstop``, made by ``service.start_unstop_refresh``) goes ``starting`` to
    ``running`` to ``succeeded`` / ``failed``. The postings kept are the shared read's (open
    to freshers, tech, not senior, in India or open remote), ingested privately for this
    Student with their job types and counted on the row. No pass row is kept (it is not the
    shared slot's read). A row that is no longer ``starting`` is left alone (a repeat)."""
    from app.modules.listings import service

    # The admin kill switch (``sources.enabled``) is checked again here: it may have been
    # thrown since the click.
    if UNSTOP_SOURCE not in await _enabled_sources((UNSTOP_SOURCE,)):
        async with get_sessionmaker()() as session:
            run = await repo.get_run(session, run_id)
        if run is not None and run.owner_id == owner_id and run.status == "starting":
            await service.fail_run(run_id, owner_id, "source_disabled")
        return None
    async with get_sessionmaker()() as session:
        run = await repo.get_run(session, run_id, for_update=True)
        if run is None or run.owner_id != owner_id or run.status != "starting":
            return None
        await repo.update_run(session, run_id, status="running", started_at=datetime.now(UTC))
        await session.commit()
    # From here the row is ``running``: whatever goes wrong, it must end (a retry of the job
    # would leave it alone, and it would block the next click until the reaper).
    try:
        return await _unstop_refresh_read(owner_id, run_id)
    except Exception:
        logger.exception("unstop_refresh_crashed")
        await service.fail_run(run_id, owner_id, UNSTOP_READ_FAILED)
        return UnstopResult(False)


async def _unstop_refresh_read(owner_id: uuid.UUID, run_id: uuid.UUID) -> UnstopResult:
    """The body of :func:`refresh_unstop_for_owner` once its row is ``running``."""
    from app.modules.listings import personal, service

    started = time.monotonic()
    error: str | None = None
    client = get_job_board_client()
    try:
        postings = await client.list_unstop()
    except BoardFetchError as exc:
        error, postings = exc.kind, []
    except Exception:
        logger.exception("unstop_refresh_crashed")
        error, postings = "bad_payload", []
    finally:
        await client.aclose()
    if error is not None:
        await service.fail_run(run_id, owner_id, error)
        return UnstopResult(False)
    complete = is_complete(postings)
    open_to_freshers = [p.draft for p in postings if p.entry_level]
    kept, _ = personal.relevant(open_to_freshers, entry_level=True)
    counts = await _serve_owner(owner_id, kept)
    if counts is None:  # turned off while it ran: nothing of it is kept
        await service.fail_run(run_id, owner_id, personal.SOURCE_OFF)
        return UnstopResult(False, len(postings), len(kept))
    tallies = {
        "items": len(postings),
        "ingested": counts.listings,
        "rejected": counts.rejected,
        "duplicates": counts.duplicates,
        "not_visible": counts.not_visible,
    }
    async with get_sessionmaker()() as session:
        await repo.update_run(
            session,
            run_id,
            status="succeeded",
            finished_at=datetime.now(UTC),
            # A partial read (a page failed after others were read) may have missed postings.
            hit_limit=not complete,
            **tallies,
        )
        await record_event(
            session,
            UNSTOP_REFRESH_EVENT,
            owner_id=owner_id,
            entity_type=UNSTOP_SOURCE,
            entity_id=run_id,
            counts={
                **tallies,
                "ok": int(complete),
                "kept": len(kept),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            },
        )
        await session.commit()
    return UnstopResult(complete, len(postings), len(kept), 1, counts.listings)
