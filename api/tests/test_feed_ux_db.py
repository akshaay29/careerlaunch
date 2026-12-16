"""spec-feed-ux against Postgres: the stored description and the listing detail; the feed's
"new since your last visit" baseline, ``new_only`` and facet counts; migration 0025."""

import uuid
from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.listings import description as descriptions
from app.modules.matching import router as matching_router
from app.modules.matching.weights import ALGO_VERSION
from tests.conftest import AccountFactory, TokenFactory
from tests.listing_fixtures import draft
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


REQUIREMENTS = "Requirements:\n• Python\n• 0-1 years"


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


async def test_no_visit_is_recorded_without_a_setup(
    client: AsyncClient, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    body = (await client.get(FEED, params={"record_visit": "true"}, headers=headers)).json()
    assert body["state"] == "setup_needed" and body["new_since"] is None
    assert db.execute("SELECT 1 FROM app.match_state WHERE owner_id = %s", (owner,)) == []
