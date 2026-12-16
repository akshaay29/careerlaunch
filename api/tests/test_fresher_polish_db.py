"""spec-fresher-polish against Postgres: the seniority filter and its facet counts, contract
job types, city aliases in the same-Source collapse, "Not interested", the feed's keyword
search, the new-jobs count, personal deadlines, quality v2 and aged scores; migration 0026."""

import asyncio
import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from alembic import command
from httpx import AsyncClient
from sqlalchemy import literal, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core import clock
from app.modules.listings import dedupe
from app.modules.listings import repo as listings_repo
from app.modules.listings import service as listings_service
from app.modules.matching import repo as matching_repo
from app.modules.matching import router as matching_router
from app.modules.matching import service as matching_service
from app.modules.matching.scoring import OLD_POSTING_DAYS
from app.modules.matching.weights import ALGO_VERSION
from tests.conftest import AccountFactory, TokenFactory, alembic_config
from tests.listing_fixtures import DESCRIPTION_ONLY_WORD, draft
from tests.match_fixtures import MatchDb, ingest, recompute

pytestmark = pytest.mark.usefixtures("clean_jobs")

FEED = "/api/v1/feed"
HIDDEN = "/api/v1/feed/hidden"
NEW_COUNT = "/api/v1/feed/new-count"
APPLICATIONS = "/api/v1/applications"

Student = tuple[uuid.UUID, dict[str, str]]


@pytest.fixture
def student(accounts: AccountFactory, tokens: TokenFactory) -> Student:
    owner = accounts.create()
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return owner, tokens.headers(tokens.token(owner, email))


@pytest.fixture
def other_student(accounts: AccountFactory, tokens: TokenFactory) -> Student:
    owner = accounts.create()
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return owner, tokens.headers(tokens.token(owner, email))


@pytest.fixture
def db(migrated_db: str) -> Any:
    match_db = MatchDb(migrated_db)
    match_db.clear()
    yield match_db
    match_db.clear()


@pytest.fixture(autouse=True)
def no_drain(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing() -> None:
        return None

    monkeypatch.setattr(matching_router, "drain_priority", nothing)


def _put_score(
    db: MatchDb, owner: uuid.UUID, listing_id: uuid.UUID, value: int, breakdown: str = "{}"
) -> None:
    db.execute(
        "INSERT INTO app.match_scores (owner_id, listing_id, score, breakdown, algo_version, "
        "weights_version, vocab_version, computed_at) "
        "VALUES (%s, %s, %s, %s::jsonb, %s, 1, 'test', now())",
        (owner, listing_id, value, breakdown, ALGO_VERSION),
    )


def _setup(db: MatchDb, owner: uuid.UUID, threshold: int = 60) -> None:
    db.set_preferences(owner, ["Backend"])
    db.set_profile(owner, ["python"])
    db.execute("UPDATE app.preferences SET threshold = %s WHERE owner_id = %s", (threshold, owner))


def _ids(body: dict) -> list[str]:
    return [item["id"] for item in body["items"]]


async def test_ingest_marks_senior_titles_and_contract_types(
    engine: AsyncEngine, db: MatchDb
) -> None:
    await ingest(
        engine,
        [
            draft(1, title="Senior Backend Engineer"),
            draft(2, title="Team Lead Intern"),
            draft(3, title="Marketing Engineer Contractor", job_type="internship"),
            draft(4, title="Backend Engineer", company_raw="LeadSquared"),
        ],
    )
    rows = {
        key: db.execute(
            "SELECT senior_title, job_type, quality_version FROM app.listings "
            "WHERE source_job_id = %s",
            (key,),
        )[0]
        for key in ("job-1", "job-2", "job-3", "job-4")
    }
    assert rows["job-1"][0] is True
    assert rows["job-2"][0] is False
    assert rows["job-3"][1] == "contract"
    assert rows["job-4"][0] is False
    assert {row[2] for row in rows.values()} == {listings_repo.QUALITY_VERSION}


async def test_quality_v2_refines_older_rows(engine: AsyncEngine, db: MatchDb) -> None:
    await ingest(engine, [draft(1, title="Senior Data Engineer"), draft(2, title="Contractor")])
    db.execute(
        "UPDATE app.listings SET quality_version = 1, senior_title = NULL, "
        "job_type = 'internship'"
    )
    async with AsyncSession(engine) as session:
        assert await listings_repo.has_pending_quality(session)
    result = await listings_service.backfill_quality()
    assert result.updated == 2
    senior, contract = db.id_of("job-1"), db.id_of("job-2")
    assert db.execute("SELECT senior_title FROM app.listings WHERE id = %s", (senior,)) == [
        (True,)
    ]
    assert db.execute("SELECT job_type FROM app.listings WHERE id = %s", (contract,)) == [
        ("contract",)
    ]
    async with AsyncSession(engine) as session:
        assert not await listings_repo.has_pending_quality(session)


async def test_a_fresher_feed_hides_senior_titles_and_facets_agree(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(
        engine,
        [draft(1, title="Senior Backend Engineer"), draft(2, title="Backend Engineer")],
    )
    senior, junior = db.id_of("job-1"), db.id_of("job-2")
    for listing_id in (senior, junior):
        _put_score(db, owner, listing_id, 80)

    fresher = await client.get(
        FEED, params={"experience": "0", "include_facets": "true"}, headers=headers
    )
    assert fresher.status_code == 200, fresher.text
    body = fresher.json()
    assert _ids(body) == [str(junior)]
    assert body["facets"]["experience"]["fresher"] == 1
    assert body["facets"]["experience"]["up_to_1"] == 1
    assert body["facets"]["experience"]["up_to_2"] == 2
    assert body["facets"]["experience"]["any"] == 2
    anyone = await client.get(FEED, params={"experience": "any"}, headers=headers)
    assert set(_ids(anyone.json())) == {str(senior), str(junior)}


async def test_city_aliases_collapse_one_sources_copies(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    title = "Devops - CI/CD Engineer"
    await ingest(
        engine,
        [
            draft(1, source="smartrecruiters", source_job_id="sr-1", title=title,
                  company_raw="Bosch", location_raw="bangalore, India",
                  url="https://jobs.smartrecruiters.com/Bosch/1"),
            draft(2, source="smartrecruiters", source_job_id="sr-2", title=title,
                  company_raw="Bosch", location_raw="bengaluru, India",
                  url="https://jobs.smartrecruiters.com/Bosch/2"),
        ],
    )  # fmt: skip
    a, b = db.id_of("sr-1"), db.id_of("sr-2")
    for listing_id in (a, b):
        _put_score(db, owner, listing_id, 80)
    resp = await client.get(FEED, params={"include_facets": "true"}, headers=headers)
    body = resp.json()
    assert len(body["items"]) == 1
    assert body["facets"]["total"] == 1


async def test_not_interested_hides_and_undo_restores(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    accounts: AccountFactory,
    tokens: TokenFactory,
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(n) for n in (1, 2)])
    hidden, kept = db.id_of("job-1"), db.id_of("job-2")
    for listing_id in (hidden, kept):
        _put_score(db, owner, listing_id, 80)

    assert (await client.put(f"{HIDDEN}/{hidden}", headers=headers)).status_code == 204
    # Idempotent.
    assert (await client.put(f"{HIDDEN}/{hidden}", headers=headers)).status_code == 204
    body = (await client.get(FEED, params={"include_facets": "true"}, headers=headers)).json()
    assert _ids(body) == [str(kept)]
    assert body["facets"]["total"] == 1
    listed = (await client.get(HIDDEN, headers=headers)).json()["items"]
    assert [item["listing_id"] for item in listed] == [str(hidden)]
    # The shared Listing is untouched, and another Student still sees it.
    assert db.execute("SELECT expired_at FROM app.listings WHERE id = %s", (hidden,)) == [
        (None,)
    ]
    other = accounts.create()
    _, email, _ = accounts.row(other)  # type: ignore[misc]
    other_headers = tokens.headers(tokens.token(other, email))
    _setup(db, other)
    _put_score(db, other, hidden, 80)
    assert str(hidden) in _ids((await client.get(FEED, headers=other_headers)).json())

    assert (await client.delete(f"{HIDDEN}/{hidden}", headers=headers)).status_code == 204
    assert set(_ids((await client.get(FEED, headers=headers)).json())) == {
        str(hidden), str(kept)
    }
    assert (await client.get(HIDDEN, headers=headers)).json()["items"] == []
    unknown = uuid.uuid7()
    assert (await client.put(f"{HIDDEN}/{unknown}", headers=headers)).status_code == 404
    assert (await client.delete(f"{HIDDEN}/{unknown}", headers=headers)).status_code == 404


async def test_keyword_search_filters_the_feed_and_its_counts(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(
        engine,
        [
            draft(1, title="React Developer Intern"),
            draft(2, title="Backend Intern", company_raw="Reactive Labs"),
            draft(3, title="Data Analyst Intern"),
            draft(4, title="IT Support Intern", company_raw="Gamma"),
            draft(5, title="Digital Intern", company_raw="Bitwise"),
        ],
    )
    for key in ("job-1", "job-2", "job-3", "job-4", "job-5"):
        _put_score(db, owner, db.id_of(key), 80)
    resp = await client.get(
        FEED, params={"q": "react", "include_facets": "true"}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Title and company prefixes match; a word only in the description does not.
    assert set(_ids(body)) == {str(db.id_of("job-1")), str(db.id_of("job-2"))}
    assert body["facets"]["total"] == 2
    # A word only in the description (every draft's) matches nothing.
    only = await client.get(FEED, params={"q": DESCRIPTION_ONLY_WORD}, headers=headers)
    assert _ids(only.json()) == []
    # Only stop words ("IT"): whole words of the title or company, case-insensitive.
    it = await client.get(FEED, params={"q": "IT", "include_facets": "true"}, headers=headers)
    assert it.status_code == 200, it.text
    assert _ids(it.json()) == [str(db.id_of("job-4"))]
    assert it.json()["facets"]["total"] == 1
    assert _ids((await client.get(FEED, params={"q": "the"}, headers=headers)).json()) == []
    assert (await client.get(FEED, params={"q": "x"}, headers=headers)).status_code == 422


async def test_new_count_since_a_time_and_since_the_last_visit(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(n) for n in (1, 2)])
    old, new = db.id_of("job-1"), db.id_of("job-2")
    for listing_id in (old, new):
        _put_score(db, owner, listing_id, 80)
    db.execute(
        "UPDATE app.listings SET first_seen_at = now() - interval '3 days' WHERE id = %s",
        (old,),
    )
    # No visit yet: 0.
    first = (await client.get(NEW_COUNT, headers=headers)).json()
    assert first["count"] == 0 and first["since"] is None
    since = (db.now() - timedelta(days=1)).isoformat()
    resp = await client.get(NEW_COUNT, params={"since": since}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["count"] == 1
    # The last visit was 2 days ago (more than 30 minutes): that is the baseline.
    db.execute(
        "INSERT INTO app.match_state (owner_id, feed_last_visit_at, feed_new_since) "
        "VALUES (%s, now() - interval '2 days', now() - interval '5 days') "
        "ON CONFLICT (owner_id) DO UPDATE SET feed_last_visit_at = EXCLUDED.feed_last_visit_at, "
        "feed_new_since = EXCLUDED.feed_new_since",
        (owner,),
    )
    body = (await client.get(NEW_COUNT, headers=headers)).json()
    assert body["count"] == 1
    # A hidden job is not counted.
    await client.put(f"{HIDDEN}/{new}", headers=headers)
    assert (await client.get(NEW_COUNT, headers=headers)).json()["count"] == 0


async def test_personal_deadline_and_follow_up_show_in_upcoming(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    saved = await client.post(APPLICATIONS, json={"listing_id": str(listing_id)}, headers=headers)
    assert saved.status_code in (200, 201), saved.text
    application_id = saved.json()["id"]
    today = clock.local_day(None)
    patch = await client.patch(
        f"{APPLICATIONS}/{application_id}",
        json={
            "personal_deadline": (today + timedelta(days=3)).isoformat(),
            "follow_up_on": (today + timedelta(days=1)).isoformat(),
        },
        headers=headers,
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["personal_deadline"] == (today + timedelta(days=3)).isoformat()
    items = (await client.get(f"{APPLICATIONS}/deadlines", headers=headers)).json()["items"]
    assert [(i["kind"], i["days_left"]) for i in items] == [("follow_up", 1), ("personal", 3)]
    # Out of range: 422; null clears.
    bad = await client.patch(
        f"{APPLICATIONS}/{application_id}", json={"follow_up_on": "1999-12-31"}, headers=headers
    )
    assert bad.status_code == 422
    cleared = await client.patch(
        f"{APPLICATIONS}/{application_id}",
        json={"personal_deadline": None, "follow_up_on": None},
        headers=headers,
    )
    assert cleared.json()["personal_deadline"] is None
    assert (await client.get(f"{APPLICATIONS}/deadlines", headers=headers)).json()["items"] == []


async def test_scores_that_aged_past_90_days_are_found_once(
    engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, _ = student
    await ingest(engine, [draft(1), draft(2)])
    old, fresh = db.id_of("job-1"), db.id_of("job-2")
    db.execute(
        "UPDATE app.listings SET posted_at = now() - interval '200 days' WHERE id = %s", (old,)
    )
    _put_score(db, owner, old, 70, '{"adjustments": []}')
    _put_score(db, owner, fresh, 70, '{"adjustments": []}')
    async with AsyncSession(engine) as session:
        found = await matching_repo.owners_with_unaged_scores(
            session, algo_version=ALGO_VERSION, days=OLD_POSTING_DAYS
        )
    assert found == [owner]
    db.execute(
        "UPDATE app.match_scores SET breakdown = "
        """'{"adjustments": [{"name": "old_posting", "points": -10}]}'::jsonb """
        "WHERE listing_id = %s",
        (old,),
    )
    async with AsyncSession(engine) as session:
        assert (
            await matching_repo.owners_with_unaged_scores(
                session, algo_version=ALGO_VERSION, days=OLD_POSTING_DAYS
            )
            == []
        )


def test_migration_0026_columns_and_table(db: MatchDb) -> None:
    columns = {
        (table, name)
        for table, name in db.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name IN "
            "('listings', 'applications', 'listing_dismissals')"
        )
    }
    assert ("listings", "senior_title") in columns
    assert ("applications", "personal_deadline") in columns
    assert ("applications", "follow_up_on") in columns
    assert ("listing_dismissals", "owner_id") in columns
    forced = db.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE oid = 'app.listing_dismissals'::regclass"
    )
    assert forced == [(True, True)]


async def test_hiding_one_copy_hides_the_whole_posting(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student,
    other_student: Student,
) -> None:
    """Not interested covers the posting: no other copy of it (same fingerprint, another
    Source) takes the hidden card's place, in the stored feed, its counts, the new count and
    the provisional feed."""
    owner, headers = student
    _setup(db, owner)
    copy = {"title": "Backend Intern", "company_raw": "Acme Corp", "location_raw": "Bengaluru"}
    await ingest(
        engine,
        [
            draft(1, **copy),
            draft(2, source="greenhouse", source_job_id="gh-1",
                  url="https://boards.greenhouse.io/acme/jobs/1", **copy),
            draft(3, title="Platform Intern", company_raw="Beta"),
        ],
    )  # fmt: skip
    a, b, other = db.id_of("job-1"), db.id_of("gh-1"), db.id_of("job-3")
    for listing_id, value in ((a, 80), (b, 75), (other, 80)):
        _put_score(db, owner, listing_id, value)
    since = (db.now() - timedelta(days=1)).isoformat()
    before = (await client.get(FEED, headers=headers)).json()
    shown = next(i for i in _ids(before) if i in {str(a), str(b)})
    assert len(_ids(before)) == 2  # the copies collapse to one card

    assert (await client.put(f"{HIDDEN}/{shown}", headers=headers)).status_code == 204
    body = (await client.get(FEED, params={"include_facets": "true"}, headers=headers)).json()
    assert _ids(body) == [str(other)]
    assert body["facets"]["total"] == 1
    count = await client.get(NEW_COUNT, params={"since": since}, headers=headers)
    assert count.json()["count"] == 1
    # Only the copy the Student hid is listed (and can be unhidden).
    listed = (await client.get(HIDDEN, headers=headers)).json()["items"]
    assert [item["listing_id"] for item in listed] == [shown]

    # The provisional feed (no stored scores) agrees.
    provisional_owner, provisional_headers = other_student
    _setup(db, provisional_owner, threshold=0)
    params = {"show_below_threshold": "true"}
    seen = await client.get(FEED, params=params, headers=provisional_headers)
    assert seen.json()["state"] == "provisional"
    assert set(_ids(seen.json())) & {str(a), str(b)}
    await client.put(f"{HIDDEN}/{shown}", headers=provisional_headers)
    after = await client.get(FEED, params=params, headers=provisional_headers)
    assert not set(_ids(after.json())) & {str(a), str(b)}


@pytest.mark.parametrize(
    "params",
    [{"q": "react"}, {"q": "IT"}, {"experience": "0"}, {"experience": "0", "q": "backend"}],
)
async def test_the_provisional_twin_agrees_on_keywords_seniority_and_hidden_jobs(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
    params: dict[str, str],
) -> None:
    await ingest(
        engine,
        [
            draft(1, title="React Backend Intern"),
            draft(2, title="Senior Backend Engineer", company_raw="Beta"),
            draft(3, title="IT Backend Developer", company_raw="Gamma"),
            draft(4, title="Backend Developer", company_raw="Delta"),
            draft(5, title="React Developer", company_raw="Hidden Co"),
        ],
    )
    ids = [db.id_of(f"job-{n}") for n in range(1, 6)]
    ready_owner, ready_headers = student
    _setup(db, ready_owner, threshold=0)
    for listing_id in ids:
        _put_score(db, ready_owner, listing_id, 80)
    provisional_owner, provisional_headers = other_student
    _setup(db, provisional_owner, threshold=0)
    for headers in (ready_headers, provisional_headers):
        assert (await client.put(f"{HIDDEN}/{ids[4]}", headers=headers)).status_code == 204

    query = {**params, "show_below_threshold": "true", "include_facets": "true"}
    ready = (await client.get(FEED, params=query, headers=ready_headers)).json()
    provisional = (await client.get(FEED, params=query, headers=provisional_headers)).json()
    assert ready["state"] == "ready" and provisional["state"] == "provisional"
    assert set(_ids(ready)) == set(_ids(provisional)), params
    assert str(ids[4]) not in _ids(ready)
    if params.get("experience") == "0":
        assert str(ids[1]) not in _ids(ready)
    assert ready["facets"]["total"] == len(ready["items"])


async def test_a_contract_job_counts_as_full_time(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student,
    other_student: Student,
) -> None:
    """Preferences asking for full-time keep contract roles in the pool, and the feed's
    Full-time filter keeps them (ready and provisional)."""
    await ingest(
        engine,
        [
            draft(1, title="Backend Developer - Contract", job_type="full_time"),
            draft(2, title="Backend Developer", company_raw="Beta", job_type="full_time"),
            draft(3, title="Backend Intern", company_raw="Gamma"),
        ],
    )
    contract, full_time, intern = (db.id_of(f"job-{n}") for n in (1, 2, 3))
    assert db.execute("SELECT job_type FROM app.listings WHERE id = %s", (contract,)) == [
        ("contract",)
    ]
    ready_owner, ready_headers = student
    provisional_owner, provisional_headers = other_student
    for owner in (ready_owner, provisional_owner):
        _setup(db, owner, threshold=0)
        db.set_preferences(owner, ["Backend"], job_types=["full_time"])
    for listing_id in (contract, full_time, intern):
        _put_score(db, ready_owner, listing_id, 80)

    params = {"job_type": "full_time", "show_below_threshold": "true"}
    ready = (await client.get(FEED, params=params, headers=ready_headers)).json()
    provisional = (await client.get(FEED, params=params, headers=provisional_headers)).json()
    assert provisional["state"] == "provisional"
    assert set(_ids(ready)) == {str(contract), str(full_time)}
    assert set(_ids(provisional)) == {str(contract), str(full_time)}


async def test_migration_0026_round_trip_keeps_data(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    """Down to 0025 with a contract Listing, a dismissal and personal dates, then up again."""
    owner = accounts.create()
    await ingest(engine, [draft(1, title="Backend Developer - Contract"), draft(2)])
    contract, plain = db.id_of("job-1"), db.id_of("job-2")
    application = uuid.uuid7()
    db.execute(
        "INSERT INTO app.applications (id, owner_id, listing_id, status, title, "
        "personal_deadline, follow_up_on) "
        "VALUES (%s, %s, %s, 'saved', 'Saved', current_date + 3, current_date + 1)",
        (application, owner, plain),
    )
    db.execute(
        "INSERT INTO app.listing_dismissals (owner_id, listing_id) VALUES (%s, %s)",
        (owner, plain),
    )
    await engine.dispose()
    cfg = alembic_config()
    try:
        # Alembic runs its own event loop: off this one.
        await asyncio.to_thread(command.downgrade, cfg, "0025_feed_ux")
        assert db.execute(
            "SELECT job_type, quality_version FROM app.listings WHERE id = %s", (contract,)
        ) == [(None, None)]
        assert db.execute(
            "SELECT job_type IS NOT NULL, quality_version IS NOT NULL FROM app.listings "
            "WHERE id = %s",
            (plain,),
        ) == [(True, True)]
        assert db.execute("SELECT to_regclass('app.listing_dismissals')") == [(None,)]
        assert db.execute(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'app' "
            "AND table_name = 'applications' "
            "AND column_name IN ('personal_deadline', 'follow_up_on')"
        ) == [(0,)]
        assert db.execute(
            "SELECT status FROM app.applications WHERE id = %s", (application,)
        ) == [("saved",)]
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert db.execute(
        "SELECT personal_deadline, follow_up_on FROM app.applications WHERE id = %s",
        (application,),
    ) == [(None, None)]
    assert db.execute("SELECT count(*) FROM app.listing_dismissals") == [(0,)]


async def test_another_students_unhide_never_touches_my_hidden_job(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student,
    other_student: Student,
) -> None:
    """B's DELETE on a shared pool job that A hid is B's own no-op (204); A's row stays."""
    await ingest(engine, [draft(1)])
    shared = db.id_of("job-1")
    owner, headers = student
    other, other_headers = other_student
    assert (await client.put(f"{HIDDEN}/{shared}", headers=headers)).status_code == 204
    assert (await client.delete(f"{HIDDEN}/{shared}", headers=other_headers)).status_code == 204
    assert db.execute(
        "SELECT owner_id FROM app.listing_dismissals WHERE listing_id = %s", (shared,)
    ) == [(owner,)]
    listed = (await client.get(HIDDEN, headers=headers)).json()["items"]
    assert [item["listing_id"] for item in listed] == [str(shared)]
    assert (await client.get(HIDDEN, headers=other_headers)).json()["items"] == []
    assert other != owner


@pytest.mark.usefixtures("clean_jobs")
async def test_an_aged_score_is_rescored_once_and_then_left_alone(
    engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """A Listing posted 200 days ago with an algo-4 score lacking ``old_posting``: the sweep
    marks its Student once, the recompute stores the -10, and the sweep then finds nothing."""
    owner, _ = student
    _setup(db, owner)
    await ingest(engine, [draft(1, title="Backend Intern")])
    old = db.id_of("job-1")
    db.execute(
        "UPDATE app.listings SET posted_at = now() - interval '200 days' WHERE id = %s", (old,)
    )
    _put_score(db, owner, old, 70, '{"adjustments": []}')
    db.clear_outbox()
    assert await matching_service.rescore_outdated() == 1
    assert [k for k, _, _ in db.outbox()] == [f"matching.recompute:student:{owner}"]
    await recompute(owner)
    (row,) = db.score_rows(owner)
    adjustments = {a["name"]: a["points"] for a in row[2]["adjustments"]}
    assert adjustments.get("old_posting") == -10
    db.clear_outbox()
    assert await matching_service.rescore_outdated() == 0
    assert db.outbox() == []


@pytest.mark.parametrize(("days", "aged"), [(90, False), (91, True)])
async def test_the_90_day_edge(
    engine: AsyncEngine, db: MatchDb, student: Student, days: int, aged: bool
) -> None:
    owner, _ = student
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    db.execute(
        "UPDATE app.listings SET posted_at = now() - make_interval(days => %s) WHERE id = %s",
        (days, listing_id),
    )
    _put_score(db, owner, listing_id, 70, '{"adjustments": []}')
    async with AsyncSession(engine) as session:
        found = await matching_repo.owners_with_unaged_scores(
            session, algo_version=ALGO_VERSION, days=OLD_POSTING_DAYS
        )
    assert found == ([owner] if aged else [])


@pytest.mark.parametrize(
    "location",
    ["Bangalore Bangalore", "Bangalore, Bombay", "New Delhi", "Bangaloreans Hub", "Remote"],
)
async def test_city_alias_sql_twin_agrees(engine: AsyncEngine, location: str) -> None:
    async with AsyncSession(engine) as session:
        key = (
            await session.execute(
                select(dedupe._location_sql(SimpleNamespace(location=literal(location))))
            )
        ).scalar_one()
    assert key == dedupe.location_key(location)


async def test_personal_dates_bounds_and_window(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """The upper bound is today + 5 x 366 days (one more is a 422); Upcoming lists only dates
    from today to +30 days, never an overdue follow-up nor a Rejected Application's dates."""
    _, headers = student
    await ingest(engine, [draft(1), draft(2)])
    ids = []
    for key in ("job-1", "job-2"):
        saved = await client.post(
            APPLICATIONS, json={"listing_id": str(db.id_of(key))}, headers=headers
        )
        assert saved.status_code in (200, 201), saved.text
        ids.append(saved.json()["id"])
    first, second = ids
    today = clock.local_day(None)

    def day(n: int) -> str:
        return (today + timedelta(days=n)).isoformat()

    url = f"{APPLICATIONS}/{first}"
    furthest = await client.patch(url, json={"personal_deadline": day(5 * 366)}, headers=headers)
    assert furthest.status_code == 200, furthest.text
    beyond = await client.patch(url, json={"personal_deadline": day(5 * 366 + 1)}, headers=headers)
    assert beyond.status_code == 422

    async def upcoming() -> list[tuple[str, str]]:
        items = (await client.get(f"{APPLICATIONS}/deadlines", headers=headers)).json()["items"]
        return [(i["id"], i["kind"]) for i in items]

    # 31 days out and an overdue follow-up: neither listed.
    await client.patch(
        url, json={"personal_deadline": day(31), "follow_up_on": day(-1)}, headers=headers
    )
    assert await upcoming() == []
    await client.patch(url, json={"personal_deadline": day(30)}, headers=headers)
    assert await upcoming() == [(first, "personal")]
    # A Rejected Application's dates are not listed.
    await client.patch(
        f"{APPLICATIONS}/{second}",
        json={"personal_deadline": day(2), "follow_up_on": day(1)},
        headers=headers,
    )
    assert await upcoming() == [(second, "follow_up"), (second, "personal"), (first, "personal")]
    db.execute("UPDATE app.applications SET status = 'rejected' WHERE id = %s", (second,))
    assert await upcoming() == [(first, "personal")]


async def test_new_count_keeps_the_session_baseline_within_30_minutes(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """A visit 10 minutes ago is the same session: the baseline stays that session's
    ``feed_new_since``, not the last visit."""
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(n) for n in (1, 2)])
    older, newer = db.id_of("job-1"), db.id_of("job-2")
    for listing_id in (older, newer):
        _put_score(db, owner, listing_id, 80)
    # Both first seen and first scored 3 hours ago: new for the session (since 5 hours ago),
    # not since the visit 10 minutes ago.
    db.execute(
        "UPDATE app.listings SET first_seen_at = now() - interval '3 hours' "
        "WHERE id = ANY(%s)",
        ([older, newer],),
    )
    db.execute(
        "UPDATE app.match_scores SET first_scored_at = now() - interval '3 hours' "
        "WHERE owner_id = %s",
        (owner,),
    )
    db.execute(
        "INSERT INTO app.match_state (owner_id, feed_last_visit_at, feed_new_since) "
        "VALUES (%s, now() - interval '10 minutes', now() - interval '5 hours') "
        "ON CONFLICT (owner_id) DO UPDATE SET feed_last_visit_at = EXCLUDED.feed_last_visit_at, "
        "feed_new_since = EXCLUDED.feed_new_since",
        (owner,),
    )
    body = (await client.get(NEW_COUNT, headers=headers)).json()
    assert body["count"] == 2
    # Over 30 minutes since the visit: the visit is the baseline, and nothing is new.
    db.execute(
        "UPDATE app.match_state SET feed_last_visit_at = now() - interval '31 minutes' "
        "WHERE owner_id = %s",
        (owner,),
    )
    assert (await client.get(NEW_COUNT, headers=headers)).json()["count"] == 0
