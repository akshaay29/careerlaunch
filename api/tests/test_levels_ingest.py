"""spec-experience-and-batch-filter: the levels are computed on ingest for every source, a
re-collect refreshes them, and the one-off backfill fills Listings stored before them."""

import uuid
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from alembic import command
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.apify.linkedin_source import CURIOUS_CODER, HARVESTAPI, map_items
from app.adapters.job_boards import aggregators, ats
from app.core.config import to_libpq_url
from app.modules.listings import repo, service
from app.ports.job_board import Board
from tests.conftest import AccountFactory, alembic_config
from tests.listing_fixtures import ListingDb, draft, listing_db  # noqa: F401 (fixture)
from tests.provider_run_fixtures import curious_item, harvest_item

pytestmark = pytest.mark.usefixtures("clean_jobs")


async def _ingest(engine: AsyncEngine, d: Any, *, collected_by: uuid.UUID | None = None,
                  contributes: bool = True) -> uuid.UUID:
    async with AsyncSession(engine) as session:
        result = await service.ingest_draft(
            session, d, collected_by=collected_by, contributes_to_pool=contributes
        )
        await session.commit()
    assert result is not None
    return result[0]


def _levels(db: ListingDb, listing_id: uuid.UUID) -> tuple[Any, Any, Any]:
    row = db.listing(listing_id)
    assert row is not None
    return row["experience_min_years"], row["experience_max_years"], row["eligible_batches"]


# --------------------------------------------------------------------------- ingest


async def test_ingest_stores_levels_from_the_description(
    engine: AsyncEngine, listing_db: ListingDb
) -> None:
    d = draft(
        1,
        title="Software Engineer",
        job_type="full_time",
        description="We need 1-3 years of experience in Python. Open to 2024/2025 batch.",
    )
    listing_id = await _ingest(engine, d)
    assert _levels(listing_db, listing_id) == (1, 3, [2024, 2025])


async def test_ingest_unstated_is_null(engine: AsyncEngine, listing_db: ListingDb) -> None:
    d = draft(2, title="Software Engineer", job_type="full_time", description="Build APIs.")
    assert _levels(listing_db, await _ingest(engine, d)) == (None, None, None)


async def test_intern_title_is_zero(engine: AsyncEngine, listing_db: ListingDb) -> None:
    # The fixture's default title is "Backend Intern 1".
    assert _levels(listing_db, await _ingest(engine, draft(3)))[:2] == (0, None)


async def test_seniority_label_is_a_fallback(engine: AsyncEngine, listing_db: ListingDb) -> None:
    d = draft(
        4, title="Software Engineer", job_type="full_time", description="Build APIs.",
        seniority="Entry level",
    )
    assert _levels(listing_db, await _ingest(engine, d))[:2] == (0, None)


async def test_recollect_refreshes_levels(engine: AsyncEngine, listing_db: ListingDb) -> None:
    base = {"title": "Software Engineer", "job_type": "full_time"}
    listing_id = await _ingest(
        engine, draft(5, **base, description="2-4 years of experience. 2025 batch.")
    )
    assert _levels(listing_db, listing_id) == (2, 4, [2025])
    # Seen again with a new description: replaced (here: nothing stated any more).
    await _ingest(engine, draft(5, **base, description="Build APIs."))
    assert _levels(listing_db, listing_id) == (None, None, None)


async def test_thin_recollect_keeps_levels(engine: AsyncEngine, listing_db: ListingDb) -> None:
    base = {"title": "Software Engineer", "job_type": "full_time"}
    listing_id = await _ingest(
        engine, draft(6, **base, description="2-4 years of experience. 2025 batch.")
    )
    # No description this time (e.g. a board detail that failed): the pair is kept.
    await _ingest(engine, draft(6, **base, description=""))
    assert _levels(listing_db, listing_id) == (2, 4, [2025])
    # A title that states a level on its own still replaces the pair.
    await _ingest(engine, draft(6, title="Software Engineer Intern", description=""))
    assert _levels(listing_db, listing_id) == (0, None, [2025])


async def test_unauthorised_recollect_leaves_levels(
    engine: AsyncEngine, accounts: AccountFactory, listing_db: ListingDb
) -> None:
    base = {"title": "Software Engineer", "job_type": "full_time"}
    listing_id = await _ingest(engine, draft(7, **base, description="3+ years of experience."))
    student = accounts.create()
    await _ingest(
        engine,
        draft(7, **base, description="Freshers welcome. 2026 batch."),
        collected_by=student,
        contributes=False,
    )
    assert _levels(listing_db, listing_id) == (3, None, None)


async def test_listing_out_has_levels(engine: AsyncEngine, listing_db: ListingDb) -> None:
    d = draft(8, title="Software Engineer", job_type="full_time",
              description="0-2 years of experience. 2026 batch.")
    listing_id = await _ingest(engine, d)
    async with AsyncSession(engine) as session:
        item = await service.get_listing(session, uuid.uuid4(), listing_id)
    from app.modules.listings.schemas import ListingOut

    out = ListingOut.from_listing(item.listing, item.source_label)
    assert (out.experience_min_years, out.experience_max_years, out.eligible_batches) == (
        0, 2, [2026],
    )


# --------------------------------------------------------------------------- adapters


def test_linkedin_curious_coder_passes_seniority() -> None:
    items = [curious_item(1, seniorityLevel="Entry level", title="Software Engineer",
                          descriptionText="Build APIs.")]
    mapped = map_items(CURIOUS_CODER, items)
    assert mapped.drafts[0].seniority == "Entry level"


def test_linkedin_harvestapi_passes_experience_level() -> None:
    mapped = map_items(HARVESTAPI, [harvest_item(1, experienceLevel="Internship")])
    assert mapped.drafts[0].seniority == "Internship"


def test_linkedin_bad_seniority_is_ignored() -> None:
    mapped = map_items(CURIOUS_CODER, [curious_item(2, seniorityLevel={"x": 1})])
    assert mapped.drafts[0].seniority == ""
    long = map_items(CURIOUS_CODER, [curious_item(3, seniorityLevel="x" * 500)])
    assert len(long.drafts[0].seniority) == 100


def test_board_labels_pass_seniority() -> None:
    himalayas = aggregators.map_himalayas(
        [{"guid": "https://himalayas.app/companies/acme/jobs/se", "title": "Software Engineer",
          "applicationLink": "https://acme.example/jobs/1", "companyName": "Acme",
          "seniority": ["Mid-level", "Entry-level"]}]
    )
    assert himalayas[0].draft.seniority == "mid-level, entry-level"
    jobicy = aggregators.map_jobicy(
        [{"id": 1, "jobTitle": "Software Engineer", "url": "https://jobicy.com/jobs/1",
          "companyName": "Acme", "jobLevel": "Entry"}]
    )
    assert jobicy[0].draft.seniority == "entry"
    board = Board(ats="smartrecruiters", slug="acme", company_name="Acme", category="startup")
    sr = ats.map_smartrecruiters(
        board,
        [{"id": "9", "name": "Software Engineer", "location": {"country": "in"},
          "experienceLevel": {"id": "entry_level", "label": "Entry Level"}}],
    )
    assert sr[0].draft.seniority == "Entry Level"


# --------------------------------------------------------------------------- backfill


def _unextract(db: ListingDb, *ids: uuid.UUID) -> None:
    """As a Listing stored before 0023: no values, never extracted."""
    where = "WHERE id = ANY(%s)" if ids else ""
    db.execute(
        "UPDATE app.listings SET experience_min_years = NULL, experience_max_years = NULL, "
        f"eligible_batches = NULL, levels_source = NULL {where}",
        (list(ids),) if ids else None,
    )


def _source(db: ListingDb, listing_id: uuid.UUID) -> str | None:
    return db.execute("SELECT levels_source FROM app.listings WHERE id = %s", (listing_id,))[0][0]


def _recompute_keys(db: ListingDb) -> list[str]:
    return [
        k for (k,) in db.execute(
            "SELECT key FROM app.job_outbox WHERE task = 'matching.recompute' ORDER BY key"
        )
    ]


async def test_ingest_marks_the_row_ingest(engine: AsyncEngine, listing_db: ListingDb) -> None:
    listing_id = await _ingest(engine, draft(10, title="SDE", job_type=None, description="x"))
    assert _source(listing_db, listing_id) == "ingest"


async def test_backfill_reads_the_search_lexemes(
    engine: AsyncEngine, listing_db: ListingDb
) -> None:
    base = {"title": "Software Engineer", "job_type": "full_time"}
    a = await _ingest(engine, draft(11, **base, description=(
        "Requires 0-2 years of experience. Open to 2025/2026 batch."
    )))
    b = await _ingest(engine, draft(12, **base, description="At least 3 years of experience."))
    c = await _ingest(engine, draft(13, **base, description="Build APIs."))
    d = await _ingest(engine, draft(14, **base, description="Freshers need not apply."))
    _unextract(listing_db)

    result = await service.backfill_levels()
    assert result.seen == 4 and result.updated == 4 and not result.continued
    # Lexeme mode: numbers only, no batches, no description markers ("need not" is gone).
    assert _levels(listing_db, a) == (0, 2, None)
    assert _levels(listing_db, b) == (3, None, None)
    assert _levels(listing_db, c) == (None, None, None)
    assert _levels(listing_db, d) == (None, None, None)
    assert {_source(listing_db, i) for i in (a, b, c, d)} == {"lexeme"}
    # A repeat finds nothing to do.
    again = await service.backfill_levels()
    assert again.seen == 0 and again.updated == 0
    events = listing_db.execute(
        "SELECT counts FROM app.ops_events WHERE kind = 'listings.levels_backfilled' "
        "ORDER BY created_at"
    )
    assert [e[0]["updated"] for e in events] == [4, 0]


async def test_backfill_never_touches_an_ingested_row(
    engine: AsyncEngine, listing_db: ListingDb
) -> None:
    base = {"title": "Software Engineer", "job_type": "full_time"}
    done = await _ingest(engine, draft(15, **base, description="2025 batch. 1-2 years of experience."))
    todo = await _ingest(engine, draft(16, **base, description="4+ years of experience."))
    _unextract(listing_db, todo)
    result = await service.backfill_levels()
    assert result.seen == 1
    assert _levels(listing_db, done) == (1, 2, [2025])
    assert _source(listing_db, done) == "ingest"
    assert _levels(listing_db, todo) == (4, None, None)


async def test_backfill_publishes_so_every_student_is_rescored(
    engine: AsyncEngine, accounts: AccountFactory, listing_db: ListingDb
) -> None:
    student = accounts.create()
    listing_db.execute(
        "INSERT INTO app.match_state (owner_id) VALUES (%s) ON CONFLICT DO NOTHING", (student,)
    )
    await _ingest(engine, draft(17, title="SDE", job_type=None, description="2+ years experience"))
    listing_db.execute("DELETE FROM app.job_outbox")
    _unextract(listing_db)
    await service.backfill_levels()
    assert _recompute_keys(listing_db) == [f"matching.recompute:student:{student}"]


async def test_backfill_uses_a_manual_listings_own_description(
    engine: AsyncEngine, accounts: AccountFactory, listing_db: ListingDb
) -> None:
    student = accounts.create()
    async with AsyncSession(engine) as session:
        listing_id, _ = await service.create_manual_listing(
            session, student, url=None, title="Software Engineer", company="Acme",
            location=None, job_type=None, deadline=None,
            description="1-2 years of experience. B.Tech 2025.",
        )
        await session.commit()
    assert _levels(listing_db, listing_id) == (1, 2, [2025])
    _unextract(listing_db)
    listing_db.execute("DELETE FROM app.job_outbox")
    await service.backfill_levels()
    # Its full text (not lexemes), so batches too; and the owner is marked stale.
    assert _levels(listing_db, listing_id) == (1, 2, [2025])
    assert _recompute_keys(listing_db) == [f"matching.recompute:student:{student}"]


async def test_backfill_continues_with_a_cursor(
    engine: AsyncEngine, listing_db: ListingDb
) -> None:
    base = {"title": "Software Engineer", "job_type": "full_time",
            "description": "2+ years of experience."}
    ids = sorted([await _ingest(engine, draft(20 + n, **base)) for n in range(5)])
    _unextract(listing_db)
    result = await service.backfill_levels(batch=2, budget=0)
    assert result.seen == 2 and result.continued and result.cursor == ids[1]
    rows = listing_db.execute(
        "SELECT task, key, args FROM app.job_outbox WHERE task = 'listings.backfill_levels'"
    )
    assert rows == [
        ("listings.backfill_levels", f"listings.backfill_levels:after:{ids[1]}",
         {"after_id": str(ids[1])}),
    ]
    rest = await service.backfill_levels(after=ids[1], batch=2, budget=600)
    assert rest.seen == 3 and not rest.continued
    assert all(_levels(listing_db, i)[0] == 2 for i in ids)


async def test_set_levels_skips_a_row_ingested_since_the_read(
    engine: AsyncEngine, listing_db: ListingDb
) -> None:
    listing_id = await _ingest(engine, draft(30, title="Software Engineer", job_type=None,
                                             description="2+ years of experience."))
    _unextract(listing_db)
    async with AsyncSession(engine) as session:
        (row,) = await repo.levels_rows(session, after=None, limit=10)
    # An ingest extracts it in between.
    await _ingest(engine, draft(30, title="Software Engineer", job_type=None,
                                description="2+ years of experience."))
    async with AsyncSession(engine) as session:
        written = await repo.set_levels(session, [{
            "id": row.id, "experience_min_years": 9,
            "experience_max_years": None, "eligible_batches": None,
        }])
        await session.commit()
    assert written == set()
    assert _levels(listing_db, listing_id)[0] == 2
    assert _source(listing_db, listing_id) == "ingest"


async def test_sweep_enqueues_only_while_rows_are_pending(
    engine: AsyncEngine, listing_db: ListingDb
) -> None:
    listing_id = await _ingest(engine, draft(31, title="SDE", job_type=None, description="x"))

    def backfills() -> list[str]:
        return [k for (k,) in listing_db.execute(
            "SELECT key FROM app.job_outbox WHERE task = 'listings.backfill_levels'"
        )]

    assert await service.sweep_levels() is False  # nothing to do
    _unextract(listing_db, listing_id)
    assert await service.sweep_levels() is True
    (key,) = backfills()
    assert key.startswith("listings.backfill_levels:system:0:")
    # One already waiting: no second.
    assert await service.sweep_levels() is False
    assert len(backfills()) == 1
    listing_db.execute("DELETE FROM app.job_outbox")
    await service.backfill_levels()
    assert await service.sweep_levels() is False


async def test_a_failed_chain_is_recorded_and_swept_again(
    engine: AsyncEngine, listing_db: ListingDb
) -> None:
    listing_id = await _ingest(engine, draft(32, title="SDE", job_type=None, description="x"))
    _unextract(listing_db, listing_id)
    await service.levels_backfill_failed(after_id=listing_id)
    events = listing_db.execute(
        "SELECT entity_id FROM app.ops_events WHERE kind = 'listings.levels_backfill_failed'"
    )
    assert events == [(listing_id,)]
    # The unmarked row is still to do, so the next sweep starts the chain again.
    assert await service.sweep_levels() is True


def test_the_final_failure_hook_is_registered() -> None:
    from app.modules.listings import tasks

    assert tasks._backfill_exhausted is not None
    assert tasks.LEVELS_SWEEP == "listings.levels_sweep"


def test_migration_schedules_the_sweep_and_queues_nothing(clean_jobs: str) -> None:
    cfg = alembic_config()
    try:
        command.downgrade(cfg, "0022_multi_source")
    finally:
        command.upgrade(cfg, "head")
    with psycopg.connect(to_libpq_url(clean_jobs)) as conn:
        outbox = conn.execute(
            "SELECT count(*) FROM app.job_outbox WHERE task LIKE 'listings.%%levels%%'"
        ).fetchone()
        schedule = conn.execute(
            "SELECT owner_id, paused, \"interval\", next_run_at > now() + interval '59 minutes' "
            "FROM app.schedules WHERE kind = 'listings.levels_sweep'"
        ).fetchall()
    assert outbox == (0,)
    # Not due before the old release is gone (its scheduler would pause an unknown kind).
    assert schedule == [(None, False, timedelta(hours=1), True)]


def test_check_constraints(listing_db: ListingDb) -> None:
    listing_db.execute(
        "INSERT INTO app.listings (id, source, source_job_id, url, title, vocab_version, "
        "search_doc, first_seen_at, last_seen_at) VALUES (gen_random_uuid(), 'linkedin', "
        "'c-1', 'https://x.test/1', 'T', 'v', ''::tsvector, now(), now())"
    )
    bad = (
        "experience_min_years = -1",
        "experience_max_years = 2",  # a max without a min
        "experience_min_years = 3, experience_max_years = 2",
        "eligible_batches = '{}'",
        "eligible_batches = '{1999}'",
        "eligible_batches = '{2020,NULL}'",
        "eligible_batches = '{2026,2025}'",  # not sorted
        "eligible_batches = '{2025,2025}'",  # not distinct
        "eligible_batches = '{2020,2021,2022,2023,2024,2025,2026,2027,2028,2030,2029}'",
        "levels_source = 'guess'",
    )
    for assignment in bad:
        with pytest.raises(psycopg.errors.CheckViolation):
            listing_db.execute(f"UPDATE app.listings SET {assignment} WHERE source_job_id = 'c-1'")
    listing_db.execute(
        "UPDATE app.listings SET experience_min_years = 0, experience_max_years = 2, "
        "eligible_batches = '{2025,2026}' WHERE source_job_id = 'c-1'"
    )
