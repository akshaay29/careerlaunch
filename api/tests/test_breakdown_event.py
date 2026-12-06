"""SM-4, Story 3.4: ``POST /api/v1/listings/{id}/match/viewed``, the count-only event of
opening "Why this score": at most one per Student, Listing and UTC day."""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.modules.matching import service as matching_service
from tests.conftest import AccountFactory, TokenFactory
from tests.listing_fixtures import draft
from tests.match_fixtures import MatchDb, ingest

pytestmark = pytest.mark.usefixtures("clean_jobs")

LISTINGS = "/api/v1/listings"
PROBLEM = "application/problem+json"
KIND = "matching.breakdown_opened"

Student = tuple[uuid.UUID, dict[str, str]]


def _student(accounts: AccountFactory, tokens: TokenFactory) -> Student:
    owner = accounts.create()
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return owner, tokens.headers(tokens.token(owner, email))


@pytest.fixture
def student(accounts: AccountFactory, tokens: TokenFactory) -> Student:
    return _student(accounts, tokens)


@pytest.fixture
def other_student(accounts: AccountFactory, tokens: TokenFactory) -> Student:
    return _student(accounts, tokens)


@pytest.fixture
def db(migrated_db: str) -> Iterator[MatchDb]:
    match_db = MatchDb(migrated_db)
    match_db.clear()
    yield match_db
    match_db.clear()


def _events(db: MatchDb, owner: uuid.UUID) -> list[tuple]:
    return db.execute(
        "SELECT owner_id, entity_type, entity_id, counts FROM app.ops_events "
        "WHERE kind = %s AND owner_id = %s",
        (KIND, owner),
    )


async def test_opening_records_one_count_only_event(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    resp = await client.post(f"{LISTINGS}/{listing_id}/match/viewed", headers=headers)
    assert resp.status_code == 204, resp.text
    assert resp.content == b""
    # owner_id, a count and an opaque per-day key only: no Listing id, score or skill.
    today = datetime.now(UTC).date()
    key = matching_service.breakdown_view_key(owner, listing_id, today)
    assert _events(db, owner) == [(owner, "breakdown_view", key, {"opened": 1})]
    assert key != listing_id


async def test_repeats_the_same_day_write_nothing(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """Five opens of the same Listing in one day: one event, every answer 204."""
    owner, headers = student
    await ingest(engine, [draft(1), draft(2)])
    first, second = db.id_of("job-1"), db.id_of("job-2")
    for _ in range(5):
        resp = await client.post(f"{LISTINGS}/{first}/match/viewed", headers=headers)
        assert resp.status_code == 204 and resp.content == b""
    assert len(_events(db, owner)) == 1
    # Another Listing the same day is its own event.
    assert (await client.post(f"{LISTINGS}/{second}/match/viewed", headers=headers)).status_code == 204
    assert len(_events(db, owner)) == 2


async def test_another_student_or_another_day_counts_again(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
) -> None:
    owner, headers = student
    other, other_headers = other_student
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    assert (await client.post(f"{LISTINGS}/{listing_id}/match/viewed", headers=headers)).status_code == 204
    assert (
        await client.post(f"{LISTINGS}/{listing_id}/match/viewed", headers=other_headers)
    ).status_code == 204
    assert len(_events(db, owner)) == 1 and len(_events(db, other)) == 1

    sessions = async_sessionmaker(engine, expire_on_commit=False)
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    for expected, recorded in ((True, 2), (False, 2)):
        async with sessions() as session:
            assert (
                await matching_service.record_breakdown_opened(
                    session, owner, listing_id, now=tomorrow
                )
                is expected
            )
            await session.commit()
        assert len(_events(db, owner)) == recorded


async def test_concurrent_opens_record_one_event(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, _ = student
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)

    async def open_once() -> bool:
        async with sessions() as session:
            recorded = await matching_service.record_breakdown_opened(
                session, owner, listing_id, now=now
            )
            await asyncio.sleep(0.05)  # hold the lock a little, so the others really wait
            await session.commit()
            return recorded

    results = await asyncio.gather(*(open_once() for _ in range(4)))
    assert sorted(results) == [False, False, False, True]
    assert len(_events(db, owner)) == 1


async def test_invisible_listing_is_404_and_records_nothing(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
) -> None:
    owner, headers = student
    other, _ = other_student
    await ingest(engine, [draft(1)], collected_by=other)  # private to the other Student
    await ingest(engine, [draft(2)])
    private, expired = db.id_of("job-1"), db.id_of("job-2")
    db.execute("UPDATE app.listings SET expired_at = now() WHERE id = %s", (expired,))
    for listing_id in (private, expired, uuid.UUID(int=404)):
        resp = await client.post(f"{LISTINGS}/{listing_id}/match/viewed", headers=headers)
        assert resp.status_code == 404
        assert resp.headers["content-type"].startswith(PROBLEM)
    assert _events(db, owner) == []


async def test_signed_out_is_401(client: AsyncClient) -> None:
    resp = await client.post(f"{LISTINGS}/{uuid.UUID(int=1)}/match/viewed")
    assert resp.status_code == 401
    assert resp.headers["content-type"].startswith(PROBLEM)


async def test_openapi_documents_the_event(client: AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()
    op = schema["paths"]["/api/v1/listings/{listing_id}/match/viewed"]["post"]
    assert op["operationId"] == "recordBreakdownViewed"
    assert op["tags"] == ["matching"]
    assert {"204", "401", "404"} <= set(op["responses"])


async def test_a_naive_now_is_refused(engine: AsyncEngine, db: MatchDb, student: Student) -> None:
    owner, _ = student
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        with pytest.raises(ValueError, match="timezone-aware"):
            await matching_service.record_breakdown_opened(
                session, owner, listing_id, now=datetime(2026, 12, 1, 12, 0)
            )
    assert _events(db, owner) == []
