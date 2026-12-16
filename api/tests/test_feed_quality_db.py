"""spec-feed-quality against Postgres: city aliases in the feed, the candidate set and search;
duplicate postings collapsed in the feed, its counts, browse and search; internship inferred
at ingest and by the quality backfill; the rescore sweep; migration 0024; clean resume text
on read."""

import json
import uuid
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from alembic import command
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import to_libpq_url
from app.modules.listings import repo as listings_repo
from app.modules.listings import service as listings_service
from app.modules.matching import router as matching_router
from app.modules.matching import service as matching_service
from app.modules.matching.weights import ALGO_VERSION
from tests.conftest import AccountFactory, TokenFactory, alembic_config
from tests.listing_fixtures import draft
from tests.match_fixtures import MatchDb, ingest, recompute

pytestmark = pytest.mark.usefixtures("clean_jobs")

FEED = "/api/v1/feed"
LISTINGS = "/api/v1/listings"
SEARCH = "/api/v1/listings/search"
PROFILE = "/api/v1/skill-profile"

Student = tuple[uuid.UUID, dict[str, str]]


@pytest.fixture
def student(accounts: AccountFactory, tokens: TokenFactory) -> Student:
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


def _put_score(db: MatchDb, owner: uuid.UUID, listing_id: uuid.UUID, value: int,
               algo: int = ALGO_VERSION) -> None:
    db.execute(
        "INSERT INTO app.match_scores (owner_id, listing_id, score, breakdown, algo_version, "
        "weights_version, vocab_version, computed_at) "
        "VALUES (%s, %s, %s, '{}'::jsonb, %s, 1, 'test', now())",
        (owner, listing_id, value, algo),
    )


def _setup(db: MatchDb, owner: uuid.UUID, threshold: int = 60) -> None:
    db.set_preferences(owner, ["Backend"])
    db.set_profile(owner, ["python"])
    db.execute("UPDATE app.preferences SET threshold = %s WHERE owner_id = %s", (threshold, owner))


async def _add(engine: AsyncEngine, db: MatchDb, n: int, **overrides: Any) -> uuid.UUID:
    await ingest(engine, [draft(n, **overrides)])
    return db.id_of(overrides.get("source_job_id", f"job-{n}"))


def _ids(body: dict) -> list[str]:
    return [item["id"] for item in body["items"]]


# --------------------------------------------------------------------------- 1. aliases


async def test_feed_location_finds_every_spelling(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    a = await _add(engine, db, 1, title="Backend A", location_raw="bangalore, India")
    b = await _add(engine, db, 2, title="Backend B", location_raw="Bengaluru, Karnataka")
    c = await _add(engine, db, 3, title="Backend C", location_raw="Pune")
    for listing_id in (a, b, c):
        _put_score(db, owner, listing_id, 80)

    results = {}
    for term in ("Bengaluru", "Bangalore", "bengaluru, india"):
        resp = await client.get(FEED, params={"location": term}, headers=headers)
        assert resp.status_code == 200, resp.text
        results[term] = sorted(_ids(resp.json()))
    assert results["Bengaluru"] == results["Bangalore"] == sorted([str(a), str(b)])
    assert results["bengaluru, india"] == sorted([str(a), str(b)])
    # A partial word is still a plain substring.
    body = (await client.get(FEED, params={"location": "Beng"}, headers=headers)).json()
    assert _ids(body) == [str(b)]


async def test_preferences_location_alias_reaches_the_candidate_set(
    engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, _ = student
    db.set_preferences(owner, ["Backend"], locations=["Bangalore"])
    db.set_profile(owner, ["python"])
    blr = await _add(engine, db, 1, title="Backend Engineer", location_raw="Bengaluru")
    old = await _add(engine, db, 2, title="Backend Developer", location_raw="Bangalore")
    pune = await _add(engine, db, 3, title="Backend Engineer II", location_raw="Pune")
    await recompute(owner)
    assert set(db.scores(owner)) == {blr, old}
    assert pune not in db.scores(owner)


async def test_search_finds_either_spelling(
    engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, _ = student
    one = await _add(engine, db, 1, title="Backend Engineer Bengaluru")
    two = await _add(engine, db, 2, title="Backend Engineer Bangalore", company_raw="Beta")
    pune = await _add(
        engine, db, 3, title="Backend Engineer Pune", company_raw="Gamma",
        location_raw="Pune, India",
    )
    async with AsyncSession(engine) as session:
        found = {}
        for q in ("backend bangalore", "backend bengaluru"):
            page = await listings_service.search(session, owner, query=q, limit=20, offset=0)
            found[q] = [item.listing.id for item in page.items]
    for ids in found.values():
        # Both spellings match both by full text; the Pune Listing is at most a trigram
        # near miss ("backend" alone), ranked after every full-text match.
        assert set(ids[:2]) == {one, two}
        assert set(ids) <= {one, two, pune}


# --------------------------------------------------------------------------- 4. duplicates


async def _bosch(engine: AsyncEngine, db: MatchDb, n: int, location: str = "bangalore, India",
                 title: str = "Application Engineering ADAS") -> uuid.UUID:
    return await _add(
        engine, db, n, source="smartrecruiters", source_job_id=f"BoschGroup:{n}",
        url=f"https://jobs.smartrecruiters.com/BoschGroup/{n}", title=title,
        company_raw="Bosch", location_raw=location, job_type="full_time",
    )


async def test_feed_shows_one_card_per_duplicate_posting(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner, threshold=60)
    copies = [await _bosch(engine, db, n) for n in (1, 2, 3)]
    pune = await _bosch(engine, db, 4, location="Pune, India")
    other = await _bosch(engine, db, 5, title="Developer : C++/ADAS")
    for listing_id in (*copies, pune, other):
        _put_score(db, owner, listing_id, 75)
    assert len({db.listing(i)["fingerprint"] for i in copies}) == 1

    body = (await client.get(FEED, headers=headers)).json()
    ids = _ids(body)
    assert len(ids) == 3
    shown = [i for i in copies if str(i) in ids]
    # The newest copy (all else equal) stands for the group; other cities stay separate.
    assert shown == [max(copies, key=lambda i: (db.listing(i)["first_seen_at"], i))]
    assert str(pune) in ids and str(other) in ids
    # The dashboard's top matches are the feed's first page.
    top = (await client.get(FEED, params={"limit": 2}, headers=headers)).json()
    assert len(set(_ids(top))) == 2


async def test_duplicates_below_the_threshold_count_once(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner, threshold=70)
    low = [await _bosch(engine, db, n) for n in (1, 2, 3)]
    for listing_id in low:
        _put_score(db, owner, listing_id, 16)
    shown_high = await _bosch(engine, db, 4, title="Developer : C++/ADAS")
    shown_low = await _bosch(engine, db, 5, title="Developer : C++/ADAS")
    _put_score(db, owner, shown_high, 79)
    _put_score(db, owner, shown_low, 50)

    body = (await client.get(FEED, headers=headers)).json()
    assert _ids(body) == [str(shown_high)]
    # The 3 ADAS copies count once; the C++ copy below is shown above the threshold already.
    assert body["hidden_below_threshold_count"] == 1
    below = (
        await client.get(FEED, params={"show_below_threshold": "true"}, headers=headers)
    ).json()
    assert len(_ids(below)) == 2


def _save(db: MatchDb, owner: uuid.UUID, listing_id: uuid.UUID) -> None:
    """The viewer saves a Listing to their Tracker (an ``applications`` row)."""
    db.execute(
        "INSERT INTO app.applications (id, owner_id, listing_id, status, title) "
        "VALUES (%s, %s, %s, 'saved', 'Saved')",
        (uuid.uuid7(), owner, listing_id),
    )


async def test_a_copy_the_viewer_saved_is_never_hidden_and_never_hides(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student,
    accounts: AccountFactory,
) -> None:
    owner, headers = student
    _setup(db, owner)
    older, newer = await _bosch(engine, db, 1), await _bosch(engine, db, 2)
    for listing_id in (older, newer):
        _put_score(db, owner, listing_id, 80)
    # Saved by someone else (the global pin count): one card, the newer copy.
    db.execute("UPDATE app.listings SET pin_count = 1 WHERE id = %s", (older,))
    other = accounts.create()
    _save(db, other, older)
    body = (await client.get(FEED, headers=headers)).json()
    assert _ids(body) == [str(newer)]
    # Saved by this viewer: it shows, and it does not hide the other copy either.
    _save(db, owner, older)
    body = (await client.get(FEED, headers=headers)).json()
    assert sorted(_ids(body)) == sorted([str(older), str(newer)])
    browse = (await client.get(LISTINGS, headers=headers)).json()
    assert sorted(_ids(browse)) == sorted([str(older), str(newer)])


async def test_show_below_never_swaps_a_card_above_the_threshold(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner, threshold=70)
    # Another title at ingest (an equal fingerprint would retire the LinkedIn copy there),
    # then the same posting as far as the read-time collapse can tell.
    linkedin = await _add(
        engine, db, 1, title="ADAS Engineer LI", company_raw="Bosch",
        location_raw="Pune, India", job_type="full_time",
    )
    ats = await _bosch(engine, db, 2, location="Pune, India", title="ADAS Engineer")
    db.execute("UPDATE app.listings SET fingerprint = %s WHERE id = %s",
               (db.listing(ats)["fingerprint"], linkedin))
    _put_score(db, owner, linkedin, 80)
    _put_score(db, owner, ats, 50)
    shown = (await client.get(FEED, headers=headers)).json()
    below = (
        await client.get(FEED, params={"show_below_threshold": "true"}, headers=headers)
    ).json()
    # Score ranks before the Source: the 80 card stays with the toggle on or off.
    assert _ids(shown) == _ids(below) == [str(linkedin)]
    assert shown["hidden_below_threshold_count"] == 0


async def test_same_source_copies_in_different_areas_stay_apart(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    city = await _bosch(engine, db, 1, location="Bangalore, Karnataka, India")
    area = await _bosch(engine, db, 2, location="Koramangala, Bangalore, India")
    for listing_id in (city, area):
        _put_score(db, owner, listing_id, 80)
    assert db.listing(city)["fingerprint"] == db.listing(area)["fingerprint"]
    body = (await client.get(FEED, headers=headers)).json()
    assert sorted(_ids(body)) == sorted([str(city), str(area)])


async def test_the_provisional_feed_collapses_and_counts_once(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner, threshold=0)
    copies = [
        await _bosch(engine, db, n, title="Backend Engineer ADAS") for n in (1, 2, 3)
    ]
    single = await _add(engine, db, 9, title="Backend Engineer", company_raw="Other")
    body = (await client.get(FEED, headers=headers)).json()
    assert body["state"] == "provisional"
    ids = _ids(body)
    assert len([i for i in copies if str(i) in ids]) == 1 and str(single) in ids
    assert len(ids) == 2
    # Everything below the threshold: the three copies count once.
    db.execute("UPDATE app.preferences SET threshold = 100 WHERE owner_id = %s", (owner,))
    hidden = (await client.get(FEED, headers=headers)).json()
    assert hidden["state"] == "provisional" and _ids(hidden) == []
    assert hidden["hidden_below_threshold_count"] == 2


async def test_a_filter_never_hides_the_only_matching_copy(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    newer_ft = await _bosch(engine, db, 2)
    intern = await _bosch(engine, db, 1)
    db.execute("UPDATE app.listings SET job_type = 'internship' WHERE id = %s", (intern,))
    db.execute(
        "UPDATE app.listings SET first_seen_at = first_seen_at + interval '1 day' WHERE id = %s",
        (newer_ft,),
    )
    for listing_id in (intern, newer_ft):
        _put_score(db, owner, listing_id, 80)
    body = (
        await client.get(FEED, params={"job_type": "internship"}, headers=headers)
    ).json()
    assert _ids(body) == [str(intern)]


async def test_browse_and_search_collapse_duplicates(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    copies = [await _bosch(engine, db, n) for n in (1, 2, 3)]
    pune = await _bosch(engine, db, 4, location="Pune, India")
    newest = max(copies, key=lambda i: (db.listing(i)["first_seen_at"], i))

    browse = (await client.get(LISTINGS, headers=headers)).json()
    assert sorted(_ids(browse)) == sorted([str(newest), str(pune)])
    search = (await client.get(SEARCH, params={"q": "adas"}, headers=headers)).json()
    assert sorted(_ids(search)) == sorted([str(newest), str(pune)])


# --------------------------------------------------------------------------- 3. internship


async def test_ingest_infers_internship_from_the_title(engine: AsyncEngine, db: MatchDb) -> None:
    typed = await _add(engine, db, 1, title="Software Engineer Intern", job_type="full_time")
    untyped = await _add(engine, db, 2, title="Software Engineer Intern", job_type=None,
                         company_raw="Other")
    plain = await _add(engine, db, 3, title="Internal Tools Engineer", job_type="full_time")
    rows = {i: db.listing(i) for i in (typed, untyped, plain)}
    assert [rows[i]["job_type"] for i in (typed, untyped, plain)] == [
        "internship", "internship", "full_time",
    ]
    assert {rows[i]["quality_version"] for i in rows} == {listings_repo.QUALITY_VERSION}


def _unrefine(db: MatchDb, *ids: uuid.UUID, job_type: str | None = "full_time") -> None:
    """As a Listing stored before 0024: no fingerprint, the source's own job type."""
    db.execute(
        "UPDATE app.listings SET quality_version = NULL, fingerprint = NULL, job_type = %s "
        "WHERE id = ANY(%s)",
        (job_type, list(ids)),
    )


async def test_quality_backfill_retypes_and_fingerprints(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    student = accounts.create()
    db.execute("INSERT INTO app.match_state (owner_id) VALUES (%s)", (student,))
    intern = await _add(engine, db, 1, title="Software Engineer Intern")
    plain = await _add(engine, db, 2, title="Software Engineer", company_raw="Beta")
    _unrefine(db, intern, plain)
    db.clear_outbox()

    result = await listings_service.backfill_quality()
    assert (result.seen, result.updated, result.retyped, result.fingerprinted) == (2, 2, 1, 2)
    assert db.listing(intern)["job_type"] == "internship"
    assert db.listing(plain)["job_type"] == "full_time"
    assert db.listing(intern)["fingerprint"] == "acme|software engineer intern|bengaluru"
    assert {db.listing(i)["quality_version"] for i in (intern, plain)} == {
        listings_repo.QUALITY_VERSION
    }
    # Only the retyped row is published, so its Students are re-scored once.
    assert [k for k, _, _ in db.outbox()] == [f"matching.recompute:student:{student}"]
    again = await listings_service.backfill_quality()
    assert again.seen == 0
    counts = db.execute(
        "SELECT counts FROM app.ops_events WHERE kind = 'listings.quality_backfilled' "
        "ORDER BY created_at"
    )
    assert [c[0]["retyped"] for c in counts] == [1, 0]


async def test_quality_backfill_recomputes_fingerprints_and_skips_manual(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    owner = accounts.create()
    pool = await _add(engine, db, 1, title="Backend Engineer", location_raw="Pondicherry")
    # Stored before Puducherry was a city bucket: its first segment then.
    db.execute(
        "UPDATE app.listings SET quality_version = NULL, "
        "fingerprint = 'acme|backend engineer|pondicherry' WHERE id = %s",
        (pool,),
    )
    async with AsyncSession(engine) as session:
        manual, _ = await listings_service.create_manual_listing(
            session, owner, url=None, title="Software Engineer Intern", company="Acme",
            location=None, job_type=None, deadline=None, description=None,
        )
        await session.commit()
    # A Student's own Listing is never retyped, at ingest or by the backfill.
    assert db.listing(manual)["job_type"] is None
    _unrefine(db, manual, job_type=None)
    result = await listings_service.backfill_quality()
    assert db.listing(pool)["fingerprint"] == "acme|backend engineer|puducherry"
    assert result.fingerprinted == 1
    assert db.listing(manual)["fingerprint"] is None  # manual Listings never dedupe
    assert db.listing(manual)["job_type"] is None


async def test_quality_backfill_continues_with_a_cursor(engine: AsyncEngine, db: MatchDb) -> None:
    ids = sorted([
        await _add(engine, db, n, title=f"SDE Intern {n}", company_raw=f"C{n}") for n in range(5)
    ])
    _unrefine(db, *ids)
    result = await listings_service.backfill_quality(batch=2, budget=0)
    assert result.seen == 2 and result.continued and result.cursor == ids[1]
    rows = db.execute(
        "SELECT key, args FROM app.job_outbox WHERE task = 'listings.backfill_quality'"
    )
    assert rows == [(f"listings.backfill_quality:after:{ids[1]}", {"after_id": str(ids[1])})]
    rest = await listings_service.backfill_quality(after=ids[1], batch=2, budget=600)
    assert rest.seen == 3 and not rest.continued
    assert {db.listing(i)["job_type"] for i in ids} == {"internship"}


async def test_set_quality_skips_a_row_ingested_since_the_read(
    engine: AsyncEngine, db: MatchDb
) -> None:
    listing_id = await _add(engine, db, 1, title="SDE Intern")
    _unrefine(db, listing_id)
    async with AsyncSession(engine) as session:
        (row,) = await listings_repo.quality_rows(session, after=None, limit=10)
    await _add(engine, db, 1, title="SDE Intern")  # an ingest refines it in between
    async with AsyncSession(engine) as session:
        written = await listings_repo.set_quality(
            session, [{"id": row.id, "job_type": "full_time", "fingerprint": "x"}]
        )
        await session.commit()
    assert written == set()
    assert db.listing(listing_id)["job_type"] == "internship"


async def test_quality_sweep_enqueues_only_while_rows_are_pending(
    engine: AsyncEngine, db: MatchDb
) -> None:
    listing_id = await _add(engine, db, 1, title="SDE")

    def chains() -> list[str]:
        return [k for (k,) in db.execute(
            "SELECT key FROM app.job_outbox WHERE task = 'listings.backfill_quality'"
        )]

    assert await listings_service.sweep_quality() is False
    _unrefine(db, listing_id)
    assert await listings_service.sweep_quality() is True
    (key,) = chains()
    assert key.startswith("listings.backfill_quality:system:0:")
    assert await listings_service.sweep_quality() is False  # one already waiting
    db.clear_outbox()
    await listings_service.quality_backfill_failed(after_id=listing_id)
    assert db.execute(
        "SELECT entity_id FROM app.ops_events WHERE kind = 'listings.quality_backfill_failed'"
    ) == [(listing_id,)]
    assert await listings_service.sweep_quality() is True  # the failed chain is picked up
    db.clear_outbox()
    await listings_service.backfill_quality()
    assert await listings_service.sweep_quality() is False


# --------------------------------------------------------------------------- 2. rescore


async def test_rescore_sweep_marks_students_with_older_scores(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    old, current = accounts.create(), accounts.create()
    listing_id = await _add(engine, db, 1, title="Backend Engineer")
    _put_score(db, old, listing_id, 50, algo=ALGO_VERSION - 1)
    _put_score(db, current, listing_id, 50)
    db.clear_outbox()
    assert await matching_service.rescore_outdated() == 1
    assert [k for k, _, _ in db.outbox()] == [f"matching.recompute:student:{old}"]
    assert db.ops("matching.marked_stale")[-1][1] == {"algo_upgrade": 1}
    # The recompute writes algo 3; the sweep then has nothing to do.
    db.set_preferences(old, ["Backend"])
    db.set_profile(old, ["python"])
    await recompute(old)
    assert {row[3] for row in db.score_rows(old)} == {ALGO_VERSION}
    db.clear_outbox()
    assert await matching_service.rescore_outdated() == 0
    assert db.outbox() == []


async def test_rescore_sweep_waits_for_the_quality_backfill(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    old = accounts.create()
    listing_id = await _add(engine, db, 1, title="Backend Engineer")
    _put_score(db, old, listing_id, 50, algo=ALGO_VERSION - 1)
    db.execute("UPDATE app.listings SET quality_version = NULL WHERE id = %s", (listing_id,))
    db.clear_outbox()
    # Job types may still change: scoring now would score everyone twice.
    assert await matching_service.rescore_outdated() == 0
    assert db.outbox() == []
    await listings_service.backfill_quality()
    db.clear_outbox()
    assert await matching_service.rescore_outdated() == 1


async def test_rescore_sweep_marks_students_whose_inferred_fresher_lapsed(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    lapsed, current = accounts.create(), accounts.create()
    listing_id = await _add(engine, db, 1, title="Backend Engineer")
    year = matching_service.inference_today().year
    inferred = json.dumps({"adjustments": [
        {"name": "level_fit", "points": 10, "inferred": True, "student_max_years": 0},
    ]})
    for owner, batch in ((lapsed, year - 2), (current, year - 1)):
        db.set_preferences(owner, ["Backend"])
        db.execute("UPDATE app.preferences SET batch_year = %s WHERE owner_id = %s",
                   (batch, owner))
        db.execute(
            "INSERT INTO app.match_scores (owner_id, listing_id, score, breakdown, "
            "algo_version, weights_version, vocab_version, computed_at) "
            "VALUES (%s, %s, 60, CAST(%s AS jsonb), %s, 1, 'test', now())",
            (owner, listing_id, inferred, ALGO_VERSION),
        )
    db.clear_outbox()
    # Graduated two years ago: the bonus no longer holds. Last year's graduate keeps it.
    assert await matching_service.rescore_outdated() == 1
    assert [k for k, _, _ in db.outbox()] == [f"matching.recompute:student:{lapsed}"]


async def test_recompute_stores_the_level_fit(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    owner = accounts.create()
    db.set_preferences(owner, ["Backend"])
    db.set_profile(owner, ["python"])
    db.execute(
        "UPDATE app.preferences SET experience_max_years = 0 WHERE owner_id = %s", (owner,)
    )
    intern = await _add(engine, db, 1, title="Backend Intern", job_type="internship")
    await recompute(owner)
    (row,) = db.score_rows(owner)
    breakdown = row[2]
    assert row[0] == intern
    assert [a["name"] for a in breakdown["adjustments"]] == ["level_fit"]
    assert breakdown["adjustments"][0]["points"] == 10


# --------------------------------------------------------------------------- migration


def test_migration_0024_schedules_both_sweeps_and_queues_nothing(clean_jobs: str) -> None:
    cfg = alembic_config()
    try:
        command.downgrade(cfg, "0023_experience_batch")
    finally:
        command.upgrade(cfg, "head")
    with psycopg.connect(to_libpq_url(clean_jobs)) as conn:
        outbox = conn.execute(
            "SELECT count(*) FROM app.job_outbox WHERE task IN "
            "('listings.backfill_quality', 'listings.quality_sweep', 'matching.rescore_sweep')"
        ).fetchone()
        schedules = conn.execute(
            "SELECT kind, owner_id, paused, \"interval\", "
            "next_run_at BETWEEN now() + interval '119 minutes' "
            "AND now() + interval '121 minutes' FROM app.schedules "
            "WHERE kind IN ('listings.quality_sweep', 'matching.rescore_sweep') ORDER BY kind"
        ).fetchall()
    assert outbox == (0,)
    assert schedules == [
        ("listings.quality_sweep", None, False, timedelta(hours=1), True),
        ("matching.rescore_sweep", None, False, timedelta(hours=1), True),
    ]


def test_quality_version_check(db: MatchDb) -> None:
    db.execute(
        "INSERT INTO app.listings (id, source, source_job_id, url, title, vocab_version, "
        "search_doc, first_seen_at, last_seen_at) VALUES (gen_random_uuid(), 'linkedin', "
        "'q-1', 'https://x.test/1', 'T', 'v', ''::tsvector, now(), now())"
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute("UPDATE app.listings SET quality_version = 0 WHERE source_job_id = 'q-1'")
    db.execute("UPDATE app.listings SET quality_version = 1 WHERE source_job_id = 'q-1'")


def test_the_new_tasks_are_registered() -> None:
    from app.modules.listings import tasks as listings_tasks
    from app.modules.matching import tasks as matching_tasks

    assert listings_tasks.QUALITY_SWEEP == "listings.quality_sweep"
    assert listings_tasks.BACKFILL_QUALITY == "listings.backfill_quality"
    assert listings_tasks._quality_exhausted is not None
    assert matching_tasks.RESCORE_SWEEP == "matching.rescore_sweep"


# --------------------------------------------------------------------------- 5. resume text


async def test_stored_resume_entries_are_cleaned_on_read(
    client: AsyncClient, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    db.execute(
        "INSERT INTO app.skill_profiles (owner_id, status, education, experience) "
        "VALUES (%s, 'ready', %s, %s)",
        (
            owner,
            json.dumps(["B.Tech,CSE (cid:136)", "2023-2027"]),
            json.dumps(["(cid:136) Built a REST API using Django and", "PostgreSQL for billing"]),
        ),
    )
    body = (await client.get(PROFILE, headers=headers)).json()
    assert body["education"] == ["B.Tech, CSE", "2023-2027"]
    assert body["experience"] == ["• Built a REST API using Django and PostgreSQL for billing"]
