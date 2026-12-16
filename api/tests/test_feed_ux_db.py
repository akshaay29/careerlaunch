"""spec-feed-ux against Postgres: the stored description and the listing detail; the feed's
"new since your last visit" baseline, ``new_only`` and facet counts; migration 0025."""

import uuid
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.clock import utcnow
from app.core.config import to_libpq_url
from app.modules.listings import description as descriptions
from app.modules.listings import service as listings_service
from app.modules.matching import repo as matching_repo
from app.modules.matching import router as matching_router
from app.modules.matching.weights import ALGO_VERSION
from tests.conftest import AccountFactory, TokenFactory
from tests.listing_fixtures import SEEDED_SOURCES, draft
from tests.match_fixtures import MatchDb, ingest

pytestmark = pytest.mark.usefixtures("clean_jobs")

FEED = "/api/v1/feed"
LISTINGS = "/api/v1/listings"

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


def _put_score(db: MatchDb, owner: uuid.UUID, listing_id: uuid.UUID, value: int) -> None:
    db.execute(
        "INSERT INTO app.match_scores (owner_id, listing_id, score, breakdown, algo_version, "
        "weights_version, vocab_version, computed_at) "
        "VALUES (%s, %s, %s, '{}'::jsonb, %s, 1, 'test', now())",
        (owner, listing_id, value, ALGO_VERSION),
    )


def _setup(db: MatchDb, owner: uuid.UUID, threshold: int = 60) -> None:
    db.set_preferences(owner, ["Backend"])
    db.set_profile(owner, ["python"])
    db.execute("UPDATE app.preferences SET threshold = %s WHERE owner_id = %s", (threshold, owner))


def _ids(body: dict) -> list[str]:
    return [item["id"] for item in body["items"]]


def _stored(db: MatchDb, listing_id: uuid.UUID) -> tuple:
    return db.execute(
        "SELECT description, description_trimmed FROM app.listings WHERE id = %s",
        (listing_id,),
    )[0]


REQUIREMENTS = "Requirements:\n" + "\n".join(
    f"• {x}" for x in (
        "Python and SQL fundamentals with real projects",
        "0-1 years of experience building web services",
        "Familiarity with Git, Linux and Docker",
        "B.Tech in CS, 2026 or 2027 batch",
    )
)


async def test_ingest_stores_a_bounded_description_and_detail_shows_it(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    _, headers = student
    long_text = "About Acme.\n\n" + ("Culture paragraph. " * 300) + "\n\n" + REQUIREMENTS
    await ingest(
        engine,
        [
            draft(1, source="greenhouse", source_job_id="gh-1",
                  url="https://boards.greenhouse.io/acme/jobs/1", description="Short text."),
            draft(2, source="ashby", source_job_id="ab-2",
                  url="https://jobs.ashbyhq.com/acme/2", description=long_text),
            draft(3, description=long_text),  # LinkedIn: an excerpt
            draft(4, source="lever", source_job_id="lv-4",
                  url="https://jobs.lever.co/acme/4", description=""),
        ],
    )
    short, cut, excerpt, empty = (db.id_of(k) for k in ("gh-1", "ab-2", "job-3", "lv-4"))
    assert _stored(db, short) == ("Short text.", False)
    text, trimmed = _stored(db, cut)
    assert trimmed and len(text) <= descriptions.DESCRIPTION_MAX_CHARS
    assert text.startswith("About Acme.") and "• 0-1 years" in text
    assert len(text) > descriptions.DESCRIPTION_MAX_CHARS - 300
    text, trimmed = _stored(db, excerpt)
    assert trimmed and len(text) <= descriptions.EXCERPT_MAX_CHARS
    assert text.startswith("Requirements:")
    assert _stored(db, empty) == (None, None)

    expected = {
        short: ("Short text.", "full"),
        cut: (None, "trimmed"),
        excerpt: (None, "excerpt"),
        empty: (None, None),
    }
    for listing_id, (want_text, want_kind) in expected.items():
        resp = await client.get(f"{LISTINGS}/{listing_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["description_kind"] == want_kind
        if want_text is not None:
            assert body["description"] == want_text
    # Browse never carries the description.
    browse = (await client.get(LISTINGS, headers=headers)).json()
    assert all("description" not in item for item in browse["items"])


async def test_a_thinner_refresh_keeps_the_description(
    engine: AsyncEngine, db: MatchDb
) -> None:
    await ingest(engine, [draft(1, description="First text.")])
    listing_id = db.id_of("job-1")
    await ingest(engine, [draft(1, description="")])
    assert _stored(db, listing_id) == ("First text.", False)
    await ingest(engine, [draft(1, description="Second text.")])
    assert _stored(db, listing_id) == ("Second text.", False)


async def test_a_non_contributing_collector_never_rewrites_the_description(
    engine: AsyncEngine, db: MatchDb, accounts: AccountFactory
) -> None:
    await ingest(engine, [draft(1, description="Pool text.")])
    listing_id = db.id_of("job-1")
    student = accounts.create()
    async with AsyncSession(engine) as session:
        await listings_service.ingest_draft(
            session, draft(1, description="A Student's own text."),
            collected_by=student, contributes_to_pool=False,
        )
        await session.commit()
    assert _stored(db, listing_id) == ("Pool text.", False)


async def test_the_description_length_check_holds(engine: AsyncEngine, db: MatchDb) -> None:
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    set_text = "UPDATE app.listings SET description = repeat('a', %s) WHERE id = %s"
    db.execute(set_text, (2500, listing_id))
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(set_text, (2501, listing_id))


async def test_feed_visit_baseline_new_only_and_facets(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(n) for n in (1, 2)])
    old, new = db.id_of("job-1"), db.id_of("job-2")
    for listing_id in (old, new):
        _put_score(db, owner, listing_id, 80)

    # First visit: the baseline is now, nothing is new.
    first = (await client.get(FEED, params={"record_visit": "true"}, headers=headers)).json()
    assert first["new_since"] is not None
    none_new = await client.get(FEED, params={"new_only": "true"}, headers=headers)
    assert _ids(none_new.json()) == []

    # The visit was yesterday; one Listing was first seen after it.
    db.execute(
        "UPDATE app.match_state SET feed_last_visit_at = now() - interval '1 day', "
        "feed_new_since = now() - interval '2 days' WHERE owner_id = %s",
        (owner,),
    )
    db.execute(
        "UPDATE app.listings SET first_seen_at = now() - interval '3 days' WHERE id = %s",
        (old,),
    )
    db.execute(
        "UPDATE app.listings SET first_seen_at = now() - interval '1 hour' WHERE id = %s",
        (new,),
    )
    second = await client.get(
        FEED, params={"record_visit": "true", "include_facets": "true"}, headers=headers
    )
    body = second.json()
    baseline = body["new_since"]
    assert body["facets"]["new"] == 1
    assert body["facets"]["total"] == 2
    assert body["facets"]["source_kinds"] == {"ats": 0, "aggregator": 0, "linkedin": 2}
    assert body["facets"]["job_types"] == {"internship": 2, "full_time": 0}
    assert body["facets"]["batch_named"] == 0

    # Same session: a reload keeps the baseline and the "new" card.
    again = await client.get(
        FEED, params={"record_visit": "true", "new_only": "true"}, headers=headers
    )
    assert again.json()["new_since"] == baseline
    assert _ids(again.json()) == [str(new)]
    # Facets only when asked.
    assert (await client.get(FEED, headers=headers)).json()["facets"] is None


async def test_visit_gap_starts_a_new_session(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(1)])
    _put_score(db, owner, db.id_of("job-1"), 80)
    await client.get(FEED, params={"record_visit": "true"}, headers=headers)
    db.execute(
        "UPDATE app.match_state SET feed_last_visit_at = now() - interval '2 hours' "
        "WHERE owner_id = %s",
        (owner,),
    )
    last = db.execute(
        "SELECT feed_last_visit_at FROM app.match_state WHERE owner_id = %s", (owner,)
    )[0][0]
    await client.get(FEED, params={"record_visit": "true"}, headers=headers)
    new_since, last_visit = db.execute(
        "SELECT feed_new_since, feed_last_visit_at FROM app.match_state WHERE owner_id = %s",
        (owner,),
    )[0]
    assert new_since == last
    assert last_visit - new_since > timedelta(hours=1)


def _set_visit(db: MatchDb, owner: uuid.UUID) -> None:
    """The last visit was a day ago (baseline two days ago)."""
    db.execute(
        "INSERT INTO app.match_state (owner_id, feed_last_visit_at, feed_new_since) "
        "VALUES (%s, now() - interval '1 day', now() - interval '2 days') "
        "ON CONFLICT (owner_id) DO UPDATE SET feed_last_visit_at = EXCLUDED.feed_last_visit_at, "
        "feed_new_since = EXCLUDED.feed_new_since",
        (owner,),
    )


async def test_a_listing_first_scored_after_the_visit_is_new(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(n) for n in (1, 2, 3)])
    seen, scored_late, old = (db.id_of(f"job-{n}") for n in (1, 2, 3))
    for listing_id in (seen, scored_late, old):
        _put_score(db, owner, listing_id, 80)
    db.execute(
        "UPDATE app.listings SET first_seen_at = now() - interval '5 days' WHERE id = ANY(%s)",
        ([seen, scored_late, old],),
    )
    _set_visit(db, owner)
    # Pool-old, but first scored for this Student an hour ago (after the baseline).
    db.execute(
        "UPDATE app.match_scores SET first_scored_at = now() - interval '1 hour' "
        "WHERE owner_id = %s AND listing_id = %s",
        (owner, scored_late),
    )
    db.execute(
        "UPDATE app.match_scores SET first_scored_at = now() - interval '4 days' "
        "WHERE owner_id = %s AND listing_id = %s",
        (owner, old),
    )
    body = (
        await client.get(
            FEED,
            params={"record_visit": "true", "new_only": "true", "include_facets": "true"},
            headers=headers,
        )
    ).json()
    assert _ids(body) == [str(scored_late)]
    assert body["facets"]["new"] == 1
    item = body["items"][0]
    assert item["first_scored_at"] is not None


async def test_upsert_sets_first_scored_at_once(
    engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, _ = student
    await ingest(engine, [draft(1)])
    listing_id = db.id_of("job-1")
    row = matching_repo.ScoreRow(listing_id, 70, {}, ALGO_VERSION, 1, "test", ())
    first, later = utcnow() - timedelta(days=2), utcnow()
    for at in (first, later):
        async with AsyncSession(engine) as session:
            await matching_repo.upsert_scores(session, owner, [row], at)
            await session.commit()
    first_scored, computed = db.execute(
        "SELECT first_scored_at, computed_at FROM app.match_scores WHERE owner_id = %s",
        (owner,),
    )[0]
    assert first_scored == first and computed == later


async def test_load_more_keeps_the_first_pages_baseline(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(n) for n in range(1, 5)])
    for n in range(1, 5):
        _put_score(db, owner, db.id_of(f"job-{n}"), 90 - n)
    _set_visit(db, owner)
    first = (
        await client.get(FEED, params={"record_visit": "true", "limit": 2}, headers=headers)
    ).json()
    baseline = first["new_since"]
    # Another tab starts a new session meanwhile: the stored baseline moves.
    db.execute(
        "UPDATE app.match_state SET feed_new_since = now() WHERE owner_id = %s", (owner,)
    )
    more = (
        await client.get(
            FEED, params={"cursor": first["next_cursor"], "limit": 2}, headers=headers
        )
    ).json()
    assert more["new_since"] == baseline
    assert len(more["items"]) == 2


async def test_a_provisional_feed_records_no_visit(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner, threshold=0)
    await ingest(engine, [draft(1)])
    db.set_skills(db.id_of("job-1"), ["python"])
    body = (
        await client.get(
            FEED, params={"record_visit": "true", "include_facets": "true"}, headers=headers
        )
    ).json()
    assert body["state"] == "provisional"
    assert body["new_since"] is None
    assert body["facets_approximate"] is True
    assert body["facets"]["total"] == len(body["items"]) == 1
    visits = db.execute(
        "SELECT feed_last_visit_at FROM app.match_state WHERE owner_id = %s", (owner,)
    )
    assert visits in ([], [(None,)])


async def test_a_locked_match_state_skips_the_visit(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student, migrated_db: str
) -> None:
    owner, headers = student
    _setup(db, owner)
    await ingest(engine, [draft(1)])
    _put_score(db, owner, db.id_of("job-1"), 80)
    db.execute(
        "INSERT INTO app.match_state (owner_id) VALUES (%s) ON CONFLICT (owner_id) DO NOTHING",
        (owner,),
    )
    with psycopg.connect(to_libpq_url(migrated_db)) as holder:
        # A recompute holding the row.
        holder.execute(
            "SELECT 1 FROM app.match_state WHERE owner_id = %s FOR UPDATE", (owner,)
        )
        resp = await client.get(FEED, params={"record_visit": "true"}, headers=headers)
        holder.rollback()
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "ready" and resp.json()["new_since"] is None


FACET_LISTINGS = (
    # (n, source, job type, min years, score, title)
    (1, "greenhouse", "internship", 0, 90, "Backend Intern"),
    (2, "lever", "full_time", 2, 85, "Remote Backend Engineer"),
    (3, "remoteok", "full_time", None, 75, "Platform Engineer"),
    (4, "linkedin", "internship", 1, 70, "Data Intern"),
    (5, "linkedin", None, None, 65, "SDE Trainee"),
    (6, "himalayas", "internship", 3, 40, "Frontend Intern"),  # below the threshold
    # A duplicate pair: the same posting on Greenhouse and LinkedIn (another title at ingest,
    # where an equal fingerprint would retire the LinkedIn copy; the fingerprint is set after).
    (7, "greenhouse", "full_time", 0, 80, "Software Engineer I"),
    (8, "linkedin", "full_time", 0, 78, "Software Engineer One"),
)


async def _facet_feed(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, owner: uuid.UUID
) -> None:
    _setup(db, owner)
    drafts = [
        draft(n, source=source, source_job_id=f"facet-{n}", title=title, job_type=job_type,
              url=f"https://x.test/{source}/{n}", company_raw="Acme Corp",
              location_raw="Remote" if "Remote" in title else "Bengaluru")
        for n, source, job_type, _, _, title in FACET_LISTINGS
    ]  # fmt: skip
    await ingest(engine, drafts)
    for n, _, _, years, value, _ in FACET_LISTINGS:
        listing_id = db.id_of(f"facet-{n}")
        db.execute(
            "UPDATE app.listings SET experience_min_years = %s WHERE id = %s",
            (years, listing_id),
        )
        _put_score(db, owner, listing_id, value)
    db.execute(
        "UPDATE app.listings SET fingerprint = (SELECT fingerprint FROM app.listings "
        "WHERE source_job_id = 'facet-7') WHERE source_job_id = 'facet-8'"
    )


def _kind_sources() -> dict[str, list[str]]:
    kinds: dict[str, list[str]] = {}
    for source in SEEDED_SOURCES:
        kinds.setdefault(listings_service.source_kind(source), []).append(source)
    return kinds


@pytest.mark.parametrize("below", [False, True])
async def test_each_facet_equals_the_feed_with_that_filter(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student, below: bool
) -> None:
    owner, headers = student
    await _facet_feed(client, engine, db, owner)
    fp = db.execute(
        "SELECT fingerprint FROM app.listings WHERE source_job_id IN ('facet-7', 'facet-8')"
    )
    assert fp[0][0] is not None and fp[0][0] == fp[1][0]
    # The feed's page limit (50) is above the 8 Listings: one page is every card.
    base: dict[str, Any] = {"limit": 50, "show_below_threshold": str(below).lower()}

    async def facets_of(**params: Any) -> dict[str, Any]:
        resp = await client.get(
            FEED, params={**base, "include_facets": "true", **params}, headers=headers
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["facets"]

    async def cards(**params: Any) -> int:
        resp = await client.get(FEED, params={**base, **params}, headers=headers)
        assert resp.status_code == 200, resp.text
        return len(resp.json()["items"])

    facets = await facets_of()
    assert facets["total"] == await cards()
    kinds = _kind_sources()
    for kind, count in facets["source_kinds"].items():
        assert count == await cards(source=kinds[kind]), kind
    for value, count in facets["job_types"].items():
        assert count == await cards(job_type=value), value
    buckets = {"any": "any", "fresher": "0", "up_to_1": "1", "up_to_2": "2", "up_to_3": "3"}
    for name, value in buckets.items():
        assert facets["experience"][name] == await cards(experience=value), name
    assert facets["remote"] == await cards(remote="true")
    assert facets["stated"] == await cards(hide_unstated_experience="true")

    # Under a selection, an OFF chip counts the selection plus that value.
    selected = await facets_of(job_type="internship", source=kinds["linkedin"])
    assert selected["job_types"]["full_time"] == await cards(
        job_type=["internship", "full_time"], source=kinds["linkedin"]
    )
    assert selected["job_types"]["internship"] == await cards(
        job_type="internship", source=kinds["linkedin"]
    )
    assert selected["source_kinds"]["ats"] == await cards(
        job_type="internship", source=kinds["linkedin"] + kinds["ats"]
    )


async def test_no_visit_is_recorded_without_a_setup(
    client: AsyncClient, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    body = (await client.get(FEED, params={"record_visit": "true"}, headers=headers)).json()
    assert body["state"] == "setup_needed" and body["new_since"] is None
    assert db.execute("SELECT 1 FROM app.match_state WHERE owner_id = %s", (owner,)) == []
