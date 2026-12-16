"""FR-10, NFR-4, UJ-1: ``GET /api/v1/feed``, my ranked feed (Story 3.3)."""

import base64
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.modules.matching import router as matching_router
from tests.conftest import AccountFactory, TokenFactory
from tests.listing_fixtures import draft
from tests.maintenance_fixtures import MaintenanceDb
from tests.match_fixtures import MatchDb, ingest, mark, recompute

pytestmark = pytest.mark.usefixtures("clean_jobs")

FEED = "/api/v1/feed"
NO_LEVEL_FILTER = {
    "experience_max_years": None,
    "hide_unstated_experience": False,
    "batch_filter": False,
    "batch_year": None,
}
PROBLEM = "application/problem+json"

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


@pytest.fixture
def drains(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the after-response drain with a counter (the default for these tests)."""
    calls: list[int] = []

    async def counted() -> None:
        calls.append(1)

    monkeypatch.setattr(matching_router, "drain_priority", counted)
    return calls


def _setup(db: MatchDb, owner: uuid.UUID, *, threshold: int | None = None) -> None:
    db.set_preferences(owner, ["Backend"])
    db.set_profile(owner, ["python"])
    if threshold is not None:
        db.execute(
            "UPDATE app.preferences SET threshold = %s WHERE owner_id = %s", (threshold, owner)
        )


def _put_score(db: MatchDb, owner: uuid.UUID, listing_id: uuid.UUID, value: int) -> None:
    db.execute(
        "INSERT INTO app.match_scores (owner_id, listing_id, score, breakdown, algo_version, "
        "weights_version, vocab_version, computed_at) "
        "VALUES (%s, %s, %s, '{}'::jsonb, 1, 1, 'test', now())",
        (owner, listing_id, value),
    )


async def _listings(
    engine: AsyncEngine,
    db: MatchDb,
    count: int,
    *,
    start: int = 1,
    posted: Sequence[datetime | None] | None = None,
) -> list[uuid.UUID]:
    drafts = [
        draft(n, posted_at=posted[i] if posted is not None else None)
        for i, n in enumerate(range(start, start + count))
    ]
    await ingest(engine, drafts)
    return [db.id_of(f"job-{n}") for n in range(start, start + count)]


def _ids(body: dict) -> list[str]:
    return [item["id"] for item in body["items"]]


def _score_map(body: dict) -> dict[str, int]:
    return {item["id"]: item["score"] for item in body["items"]}


# --------------------------------------------------------------------------- ready


@pytest.mark.usefixtures("drains")
async def test_ready_feed_is_ranked_best_first(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    now = datetime.now(UTC)
    a, b, c, d = await _listings(
        engine, db, 4, posted=[now, now - timedelta(days=1), now - timedelta(days=5), now]
    )
    _setup(db, owner)
    for listing_id, value in ((a, 60), (b, 75), (c, 75), (d, 90)):
        _put_score(db, owner, listing_id, value)

    resp = await client.get(FEED, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "ready"
    assert body["threshold"] == 60
    assert body["next_cursor"] is None
    assert _ids(body) == [str(d), str(b), str(c), str(a)]
    assert [i["score"] for i in body["items"]] == [90, 75, 75, 60]
    assert body["hidden_below_threshold"] is False
    first = body["items"][0]
    # ListingOut fields plus score and below_threshold; never the breakdown (3.4).
    assert first["source_label"] and first["url"] and first["title"]
    assert first["below_threshold"] is False
    assert "breakdown" not in first


@pytest.mark.usefixtures("drains")
async def test_ties_put_null_posted_at_last_then_first_seen_then_id(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    now = datetime.now(UTC)
    posted, unposted_old, unposted_new, twin_a, twin_b = await _listings(
        engine, db, 5, posted=[now - timedelta(days=30), None, None, None, None]
    )
    seen = now - timedelta(hours=1)
    db.execute(
        "UPDATE app.listings SET first_seen_at = %s WHERE id = %s",
        (seen - timedelta(minutes=10), unposted_old),
    )
    db.execute("UPDATE app.listings SET first_seen_at = %s WHERE id = %s", (seen, unposted_new))
    for twin in (twin_a, twin_b):
        db.execute(
            "UPDATE app.listings SET first_seen_at = %s WHERE id = %s",
            (seen - timedelta(minutes=20), twin),
        )
    _setup(db, owner)
    for listing_id in (posted, unposted_old, unposted_new, twin_a, twin_b):
        _put_score(db, owner, listing_id, 70)

    body = (await client.get(FEED, headers=headers)).json()
    twins = sorted([twin_a, twin_b], reverse=True)
    assert _ids(body) == [str(i) for i in (posted, unposted_new, unposted_old, *twins)]


@pytest.mark.usefixtures("drains")
async def test_threshold_hides_lower_scores_and_the_toggle_shows_them(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    high, low = await _listings(engine, db, 2)
    _setup(db, owner)
    _put_score(db, owner, high, 80)
    _put_score(db, owner, low, 59)

    body = (await client.get(FEED, headers=headers)).json()
    assert body["state"] == "ready"
    assert _ids(body) == [str(high)]
    assert body["hidden_below_threshold"] is True

    body = (await client.get(FEED, params={"show_below_threshold": "true"}, headers=headers)).json()
    assert _ids(body) == [str(high), str(low)]
    assert body["hidden_below_threshold"] is False
    assert [i["below_threshold"] for i in body["items"]] == [False, True]


@pytest.mark.usefixtures("drains")
async def test_custom_threshold(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    a, b, c = await _listings(engine, db, 3)
    _setup(db, owner, threshold=75)
    for listing_id, value in ((a, 90), (b, 75), (c, 74)):
        _put_score(db, owner, listing_id, value)

    body = (await client.get(FEED, headers=headers)).json()
    assert body["threshold"] == 75
    assert _ids(body) == [str(a), str(b)]
    body = (await client.get(FEED, params={"show_below_threshold": True}, headers=headers)).json()
    assert [i["below_threshold"] for i in body["items"]] == [False, False, True]


@pytest.mark.usefixtures("drains")
async def test_everything_below_threshold_is_an_empty_ready_feed(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    (only,) = await _listings(engine, db, 1)
    _setup(db, owner)
    _put_score(db, owner, only, 10)
    body = (await client.get(FEED, headers=headers)).json()
    assert body == {
        "state": "ready",
        "threshold": 60,
        "hidden_below_threshold": True,
        "hidden_below_threshold_count": 1,
        "hidden_below_threshold_capped": False,
        "items": [],
        "next_cursor": None,
        "level_filter": NO_LEVEL_FILTER,
        # spec-feed-ux: no visit recorded, no counts asked for.
        "new_since": None,
        "facets": None,
        "facets_approximate": False,
    }


@pytest.mark.usefixtures("drains")
async def test_paging_follows_a_stable_keyset(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    now = datetime.now(UTC)
    posted = [None if n % 3 == 0 else now - timedelta(hours=n % 7) for n in range(45)]
    ids = await _listings(engine, db, 45, posted=posted)
    _setup(db, owner)
    for n, listing_id in enumerate(ids):
        _put_score(db, owner, listing_id, 60 + n % 5)  # many ties

    full = (await client.get(FEED, params={"limit": 50}, headers=headers)).json()
    assert len(full["items"]) == 45 and full["next_cursor"] is None

    pages: list[list[str]] = []
    cursor = None
    while True:
        params: dict[str, object] = {"limit": 20}
        if cursor:
            params["cursor"] = cursor
        body = (await client.get(FEED, params=params, headers=headers)).json()
        pages.append(_ids(body))
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert [len(p) for p in pages] == [20, 20, 5]
    assert [i for p in pages for i in p] == _ids(full)


def _cursor(raw: str) -> str:
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "cursor",
    [
        "not-a-cursor",
        "@@@",
        _cursor("x|2026-01-01T00:00:00+00:00|2026-01-01T00:00:00+00:00|" + str(uuid.UUID(int=1))),
        _cursor("101||2026-01-01T00:00:00+00:00|" + str(uuid.UUID(int=1))),
        _cursor("-1||2026-01-01T00:00:00+00:00|" + str(uuid.UUID(int=1))),
        _cursor("70||2026-01-01T00:00:00|" + str(uuid.UUID(int=1))),
        _cursor("70||2026-01-01T00:00:00+00:00|nope"),
        _cursor("70|2026-01-01T00:00:00+00:00"),
    ],
)
@pytest.mark.usefixtures("drains")
async def test_invalid_cursor_is_422(
    client: AsyncClient, db: MatchDb, student: Student, cursor: str
) -> None:
    owner, headers = student
    _setup(db, owner)
    resp = await client.get(FEED, params={"cursor": cursor}, headers=headers)
    assert resp.status_code == 422, resp.text
    assert resp.headers["content-type"].startswith(PROBLEM)


@pytest.mark.parametrize("limit", [0, 51])
@pytest.mark.usefixtures("drains")
async def test_limit_out_of_range_is_422(
    client: AsyncClient, student: Student, limit: int
) -> None:
    _, headers = student
    resp = await client.get(FEED, params={"limit": limit}, headers=headers)
    assert resp.status_code == 422
    assert resp.headers["content-type"].startswith(PROBLEM)


@pytest.mark.usefixtures("drains")
async def test_expired_taken_down_and_now_private_listings_never_show(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
) -> None:
    owner, headers = student
    other, _ = other_student
    keep, expired, private_other, own_private, gone = await _listings(engine, db, 5)
    _setup(db, owner)
    for listing_id in (keep, expired, private_other, own_private, gone):
        _put_score(db, owner, listing_id, 80)
    db.execute("UPDATE app.listings SET expired_at = now() WHERE id = %s", (expired,))
    db.execute(
        "UPDATE app.listings SET visibility_owner_id = %s WHERE id = %s", (other, private_other)
    )
    db.execute(
        "UPDATE app.listings SET visibility_owner_id = %s WHERE id = %s", (owner, own_private)
    )
    db.execute("DELETE FROM app.listings WHERE id = %s", (gone,))
    # The stale score rows are still there (except the deleted Listing's, which cascaded).
    assert set(db.scores(owner)) == {keep, expired, private_other, own_private}

    body = (await client.get(FEED, headers=headers)).json()
    assert body["state"] == "ready"
    assert set(_ids(body)) == {str(keep), str(own_private)}


@pytest.mark.usefixtures("drains")
async def test_another_students_scores_are_never_visible(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
) -> None:
    owner, headers = student
    other, other_headers = other_student
    mine, theirs = await _listings(engine, db, 2)
    _setup(db, owner)
    _setup(db, other)
    _put_score(db, owner, mine, 70)
    _put_score(db, other, theirs, 95)
    _put_score(db, other, mine, 99)

    body = (await client.get(FEED, headers=headers)).json()
    assert body["items"] == [body["items"][0]] and _ids(body) == [str(mine)]
    assert body["items"][0]["score"] == 70
    other_body = (await client.get(FEED, headers=other_headers)).json()
    assert _score_map(other_body) == {str(mine): 99, str(theirs): 95}


async def test_signed_out_is_401(client: AsyncClient) -> None:
    resp = await client.get(FEED)
    assert resp.status_code == 401


# --------------------------------------------------------------------------- setup needed


async def test_setup_needed_without_preferences_or_skills(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    drains: list[int],
) -> None:
    owner, headers = student
    (listing,) = await _listings(engine, db, 1)
    # Even a leftover score row is not read: setup decides first.
    _put_score(db, owner, listing, 90)
    body = (await client.get(FEED, headers=headers)).json()
    assert body == {
        "state": "setup_needed",
        "threshold": 60,
        "hidden_below_threshold": False,
        "hidden_below_threshold_count": 0,
        "hidden_below_threshold_capped": False,
        "items": [],
        "next_cursor": None,
        "level_filter": NO_LEVEL_FILTER,
        # spec-feed-ux: no visit recorded, no counts asked for.
        "new_since": None,
        "facets": None,
        "facets_approximate": False,
    }

    # An empty Preferences row and an empty Skill Profile are still no setup.
    db.set_preferences(owner, [])
    db.set_profile(owner, [])
    db.execute("UPDATE app.preferences SET threshold = 70 WHERE owner_id = %s", (owner,))
    body = (await client.get(FEED, headers=headers)).json()
    assert body == {
        "state": "setup_needed",
        "threshold": 70,
        "hidden_below_threshold": False,
        "hidden_below_threshold_count": 0,
        "hidden_below_threshold_capped": False,
        "items": [],
        "next_cursor": None,
        "level_filter": NO_LEVEL_FILTER,
        # spec-feed-ux: no visit recorded, no counts asked for.
        "new_since": None,
        "facets": None,
        "facets_approximate": False,
    }
    assert db.outbox() == [] and drains == []


# --------------------------------------------------------------------------- provisional


async def test_provisional_feed_scores_top_candidates_on_request(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    drains: list[int],
) -> None:
    owner, headers = student
    ids = await _listings(engine, db, 6)
    db.set_skills(ids[0], ["python"])
    db.set_skills(ids[1], ["python", "docker"])
    db.set_skills(ids[2], ["java", "docker", "aws", "kubernetes"])
    await ingest(engine, [draft(50, title="Pastry Chef")])
    chef = db.id_of("job-50")
    _setup(db, owner, threshold=0)

    # threshold 0 and a limit above the candidate count: every candidate is shown.
    resp = await client.get(FEED, params={"limit": 10}, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "provisional"
    assert body["next_cursor"] is None
    assert len(body["items"]) == 6
    assert str(chef) not in _ids(body)
    # The same scorer as the on-request endpoint.
    for item in body["items"]:
        match = await client.get(f"/api/v1/listings/{item['id']}/match", headers=headers)
        assert match.json()["score"] == item["score"]
    scores = [i["score"] for i in body["items"]]
    assert scores == sorted(scores, reverse=True)
    assert body["items"][0]["id"] == str(ids[0])
    # Nothing stored; one priority recompute queued and the drain started.
    assert db.scores(owner) == {}
    assert [(key, queue) for key, queue, _ in db.outbox()] == [
        (f"matching.recompute:student:{owner}:priority", "priority")
    ]
    assert [c for o, c in db.ops("matching.marked_stale") if o == owner] == [
        {"feed_first_open": 1}
    ]
    assert drains == [1]

    # Opening again while that priority job is pending queues nothing more.
    body = (await client.get(FEED, params={"limit": 10}, headers=headers)).json()
    assert body["state"] == "provisional"
    assert len(db.outbox()) == 1 and drains == [1]


@pytest.mark.usefixtures("drains")
async def test_provisional_applies_the_threshold_rule(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    good, weak = await _listings(engine, db, 2)
    db.set_skills(good, ["python"])
    db.set_skills(weak, ["java", "docker", "aws", "kubernetes", "react"])
    _setup(db, owner)

    shown = (await client.get(FEED, params={"show_below_threshold": True}, headers=headers)).json()
    scores = _score_map(shown)
    assert set(scores) == {str(good), str(weak)}
    assert scores[str(good)] >= 60 > scores[str(weak)]
    assert [i["below_threshold"] for i in shown["items"]] == [False, True]

    assert shown["hidden_below_threshold"] is False
    hidden = (await client.get(FEED, headers=headers)).json()
    assert hidden["state"] == "provisional"
    assert _ids(hidden) == [str(good)]
    assert hidden["hidden_below_threshold"] is True


async def test_provisional_with_no_candidates_is_empty(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    drains: list[int],
) -> None:
    owner, headers = student
    await ingest(engine, [draft(1, title="Pastry Chef")])
    _setup(db, owner)
    body = (await client.get(FEED, headers=headers)).json()
    assert body == {
        "state": "provisional",
        "threshold": 60,
        "hidden_below_threshold": False,
        "hidden_below_threshold_count": 0,
        "hidden_below_threshold_capped": False,
        "items": [],
        "next_cursor": None,
        "level_filter": NO_LEVEL_FILTER,
        # spec-feed-ux: no visit recorded, no counts asked for.
        "new_since": None,
        "facets": None,
        "facets_approximate": False,
    }
    assert len(db.outbox()) == 1


async def test_first_open_turns_ready_after_the_drain(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """UJ-1: a ranked feed at once, and the real after-response drain stores the scores, so
    the next load is ``ready`` with the same top Listings."""
    owner, headers = student
    ids = await _listings(engine, db, 5)
    db.set_skills(ids[0], ["python"])
    db.set_skills(ids[1], ["python", "docker"])
    _setup(db, owner)

    first = (await client.get(FEED, headers=headers)).json()
    assert first["state"] == "provisional" and first["items"]
    assert db.scores(owner)  # the drain ran after the response

    second = (await client.get(FEED, headers=headers)).json()
    assert second["state"] == "ready"
    assert _score_map(second) == _score_map(first)
    assert _ids(second) == _ids(first)


def _priority_key(owner: uuid.UUID) -> str:
    return f"matching.recompute:student:{owner}:priority"


@pytest.mark.usefixtures("drains")
async def test_scores_only_on_expired_listings_are_provisional(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    old_a, old_b, fresh = await _listings(engine, db, 3)
    _setup(db, owner, threshold=0)
    _put_score(db, owner, old_a, 90)
    _put_score(db, owner, old_b, 80)
    db.execute("UPDATE app.listings SET expired_at = now() WHERE id = ANY(%s)", ([old_a, old_b],))
    body = (await client.get(FEED, headers=headers)).json()
    assert body["state"] == "provisional"
    assert _ids(body) == [str(fresh)]


@pytest.mark.usefixtures("drains")
async def test_a_cursor_never_falls_back_to_the_provisional_page(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    a, b, c = await _listings(engine, db, 3)
    _setup(db, owner, threshold=0)
    _put_score(db, owner, a, 90)
    _put_score(db, owner, b, 80)
    first = (await client.get(FEED, params={"limit": 1}, headers=headers)).json()
    assert first["state"] == "ready" and first["next_cursor"]
    # Every stored score's Listing is gone from view; Listing c is still a candidate.
    db.execute("UPDATE app.listings SET expired_at = now() WHERE id = ANY(%s)", ([a, b],))
    body = (
        await client.get(
            FEED, params={"limit": 1, "cursor": first["next_cursor"]}, headers=headers
        )
    ).json()
    assert body == {
        "state": "ready",
        "threshold": 0,
        "hidden_below_threshold": False,
        "hidden_below_threshold_count": 0,
        "hidden_below_threshold_capped": False,
        "items": [],
        "next_cursor": None,
        "level_filter": NO_LEVEL_FILTER,
        # spec-feed-ux: no visit recorded, no counts asked for.
        "new_since": None,
        "facets": None,
        "facets_approximate": False,
    }
    assert db.outbox() == []


async def test_a_pending_default_job_still_gets_a_priority_job(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    drains: list[int],
) -> None:
    owner, headers = student
    await _listings(engine, db, 2)
    _setup(db, owner)
    await mark(engine, owner, priority=False)
    assert [k for k, _, _ in db.outbox()] == [f"matching.recompute:student:{owner}"]
    body = (await client.get(FEED, headers=headers)).json()
    assert body["state"] == "provisional"
    assert [(k, q) for k, q, _ in db.outbox()][-1] == (_priority_key(owner), "priority")
    assert drains == [1]


async def test_an_old_mark_is_made_again(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    drains: list[int],
) -> None:
    owner, headers = student
    await _listings(engine, db, 2)
    _setup(db, owner)
    await mark(engine, owner, priority=True)
    db.execute(
        "UPDATE app.match_state SET scores_stale_since = now() - interval '20 minutes' "
        "WHERE owner_id = %s",
        (owner,),
    )
    await client.get(FEED, headers=headers)
    assert [k for k, _, _ in db.outbox()] == [_priority_key(owner), _priority_key(owner)]
    assert drains == [1]


async def test_after_a_recompute_that_stored_nothing_no_job_is_queued(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    drains: list[int],
) -> None:
    owner, headers = student
    _setup(db, owner)  # no Listing in the pool: no candidate
    await mark(engine, owner)
    await recompute(owner)
    assert db.scores(owner) == {}
    db.clear_outbox()
    for _ in range(2):
        body = (await client.get(FEED, headers=headers)).json()
        assert body["state"] == "provisional"
        assert db.outbox() == []
    assert drains == []


@pytest.fixture
def cap_two(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("FEED_ON_REQUEST_CAP", "2")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.mark.usefixtures("drains", "cap_two")
async def test_provisional_scores_at_most_the_cap_newest_first(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _listings(engine, db, 4)
    base = datetime.now(UTC) - timedelta(days=1)
    for n, listing_id in enumerate(ids):  # ids[3] newest
        db.execute(
            "UPDATE app.listings SET first_seen_at = %s WHERE id = %s",
            (base + timedelta(minutes=n), listing_id),
        )
    _setup(db, owner, threshold=0)
    body = (await client.get(FEED, headers=headers)).json()
    assert body["state"] == "provisional"
    assert len(body["items"]) <= 2
    assert set(_ids(body)) == {str(ids[2]), str(ids[3])}


async def test_provisional_order_matches_the_ready_order(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """Tied scores with mixed ``posted_at``: the on-request sort equals the stored feed's."""
    owner, headers = student
    now = datetime.now(UTC)
    posted = [now - timedelta(days=1), None, now - timedelta(days=2), None]
    ids = await _listings(engine, db, 4, posted=posted)
    seen = now - timedelta(hours=1)
    # The NULL-posted ids[1] was first seen after every other Listing.
    for listing_id, minutes in zip(ids, (0, 30, 10, 5), strict=True):
        db.execute(
            "UPDATE app.listings SET first_seen_at = %s WHERE id = %s",
            (seen + timedelta(minutes=minutes), listing_id),
        )
    for listing_id in ids:
        db.set_skills(listing_id, ["python"])
    _setup(db, owner, threshold=0)

    first = (await client.get(FEED, headers=headers)).json()
    assert first["state"] == "provisional"
    assert len(set(_score_map(first).values())) == 1  # all tied
    assert _ids(first) == [str(i) for i in (ids[0], ids[2], ids[1], ids[3])]
    second = (await client.get(FEED, headers=headers)).json()
    assert second["state"] == "ready"
    assert _ids(second) == _ids(first)


# --------------------------------------------------------------------------- filters and sort


async def _varied(engine: AsyncEngine, db: MatchDb) -> dict[str, uuid.UUID]:
    """Five Listings with different job types, locations and titles."""
    now = datetime.now(UTC)
    await ingest(
        engine,
        [
            draft(1, job_type="internship", location_raw="BENGALURU, India", posted_at=now),
            # Not intern titles: an intern title would make these internships (algo 3 ingest).
            draft(
                2,
                job_type="full_time",
                title="Backend Engineer 2",
                location_raw="Pune",
                posted_at=now - timedelta(days=1),
            ),
            draft(
                3,
                job_type=None,
                title="Backend Engineer 3",
                location_raw="Remote",
                posted_at=now - timedelta(days=2),
            ),
            draft(
                4,
                job_type="internship",
                location_raw="Mumbai",
                title="Backend Intern Work From Home",
                posted_at=now - timedelta(days=3),
            ),
            draft(
                5,
                job_type="full_time",
                title="Backend Engineer 5",
                location_raw="Bengaluru 100%",
                posted_at=None,
            ),
        ],
    )
    return {
        "blr": db.id_of("job-1"),
        "pune": db.id_of("job-2"),
        "remote": db.id_of("job-3"),
        "wfh": db.id_of("job-4"),
        "blr_pct": db.id_of("job-5"),
    }


async def _scored_varied(
    engine: AsyncEngine, db: MatchDb, owner: uuid.UUID
) -> dict[str, uuid.UUID]:
    ids = await _varied(engine, db)
    _setup(db, owner)
    # Scores 90, 80, 70, 65, 50: the 50 is below the default threshold of 60.
    for key, value in zip(ids, (90, 80, 70, 65, 50), strict=True):
        _put_score(db, owner, ids[key], value)
    return ids


async def _feed(client: AsyncClient, headers: dict[str, str], **params: object) -> dict:
    resp = await client.get(FEED, params=params, headers=headers)  # type: ignore[arg-type]
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.usefixtures("drains")
async def test_job_type_filter_is_any_of_and_null_matches_only_without_it(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _scored_varied(engine, db, owner)
    show = {"show_below_threshold": True}

    body = await _feed(client, headers, job_type="internship", **show)
    assert _ids(body) == [str(ids["blr"]), str(ids["wfh"])]
    body = await _feed(client, headers, job_type=["internship", "full_time"], **show)
    assert set(_ids(body)) == {str(ids[k]) for k in ("blr", "pune", "wfh", "blr_pct")}
    body = await _feed(client, headers, **show)
    assert len(body["items"]) == 5  # the NULL job type only without a filter


@pytest.mark.usefixtures("drains")
async def test_location_filter_is_a_case_insensitive_substring(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _scored_varied(engine, db, owner)
    body = await _feed(client, headers, location="bengaluru", show_below_threshold=True)
    assert _ids(body) == [str(ids["blr"]), str(ids["blr_pct"])]
    # LIKE wildcards are literal.
    body = await _feed(client, headers, location="%", show_below_threshold=True)
    assert _ids(body) == [str(ids["blr_pct"])]
    body = await _feed(client, headers, location="_", show_below_threshold=True)
    assert _ids(body) == []


@pytest.mark.usefixtures("drains")
async def test_location_filter_agrees_between_ready_and_provisional(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
) -> None:
    """The SQL ``ILIKE`` (ready) and its Python twin (provisional) match the same Listings."""
    ready_owner, ready_headers = student
    ids = await _scored_varied(engine, db, ready_owner)
    provisional_owner, provisional_headers = other_student
    _setup(db, provisional_owner, threshold=0)

    for location in ("bEnGaLuRu", "BENGALURU, india", "PUNE"):
        ready = await _feed(
            client, ready_headers, location=location, show_below_threshold=True
        )
        provisional = await _feed(
            client, provisional_headers, location=location, show_below_threshold=True
        )
        assert ready["state"] == "ready" and provisional["state"] == "provisional"
        assert set(_ids(ready)) == set(_ids(provisional)), location
        assert _ids(ready)
    assert set(_ids(ready)) == {str(ids["pune"])}


@pytest.mark.usefixtures("drains")
async def test_remote_matches_location_or_title(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
) -> None:
    owner, headers = student
    ids = await _scored_varied(engine, db, owner)
    body = await _feed(client, headers, remote=True)
    assert _ids(body) == [str(ids["remote"]), str(ids["wfh"])]
    body = await _feed(client, headers, remote=False)
    assert len(body["items"]) == 4  # remote=false is no filter

    await ingest(
        engine,
        [
            draft(11, location_raw="Pune", title="REMOTE Backend Engineer"),
            draft(12, location_raw="Work From Home, India"),
            draft(13, location_raw="Pune", title="Backend Intern (Work-From-Home)"),
            draft(14, location_raw="WFH / Bengaluru"),
            draft(15, location_raw="Pune", title="Backend Intern, wfh"),
            draft(16, location_raw="Pune", title="Backend Intern, on site"),
        ],
    )
    extra = {n: db.id_of(f"job-{n}") for n in range(11, 17)}
    for listing_id in extra.values():
        _put_score(db, owner, listing_id, 95)
    body = await _feed(client, headers, remote=True)
    assert set(_ids(body)) == {
        *(str(extra[n]) for n in range(11, 16)),
        str(ids["remote"]),
        str(ids["wfh"]),
    }
    # The provisional feed's Python twin matches the same Listings.
    other, other_headers = other_student
    _setup(db, other, threshold=0)
    provisional = await _feed(client, other_headers, remote=True, limit=50)
    assert provisional["state"] == "provisional"
    assert set(_ids(provisional)) == set(_ids(body))


@pytest.mark.usefixtures("drains")
async def test_sort_newest_orders_by_posted_then_first_seen(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _scored_varied(engine, db, owner)
    body = await _feed(client, headers, sort="newest", show_below_threshold=True)
    assert _ids(body) == [str(ids[k]) for k in ("blr", "pune", "remote", "wfh", "blr_pct")]
    body = await _feed(client, headers, sort="score", show_below_threshold=True)
    assert [i["score"] for i in body["items"]] == [90, 80, 70, 65, 50]


@pytest.mark.usefixtures("drains")
async def test_sort_newest_breaks_ties_by_first_seen_then_id_with_null_posted_last(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    now = datetime.now(UTC)
    day = now - timedelta(days=1)
    older = now - timedelta(days=3)
    # Four share one posted_at; three have none.
    ids = await _listings(
        engine, db, 8, posted=[day, day, day, day, older, None, None, None]
    )
    same_a, same_b, twin_a, twin_b, old, unposted_new, unposted_twin_a, unposted_twin_b = ids
    seen = now - timedelta(hours=2)
    for listing_id, minutes in (
        (same_a, 50),
        (same_b, 40),
        (twin_a, 10),
        (twin_b, 10),
        (old, 60),
        (unposted_new, 70),
        (unposted_twin_a, 0),
        (unposted_twin_b, 0),
    ):
        db.execute(
            "UPDATE app.listings SET first_seen_at = %s WHERE id = %s",
            (seen + timedelta(minutes=minutes), listing_id),
        )
    _setup(db, owner)
    # Scores in the reverse order, so the score sort would differ.
    for n, listing_id in enumerate(ids):
        _put_score(db, owner, listing_id, 60 + n)

    expected = [
        same_a,
        same_b,
        *sorted([twin_a, twin_b], reverse=True),
        old,
        unposted_new,
        *sorted([unposted_twin_a, unposted_twin_b], reverse=True),
    ]
    body = await _feed(client, headers, sort="newest", limit=50)
    assert _ids(body) == [str(i) for i in expected]
    # Paged two at a time: the same order.
    seen_ids: list[str] = []
    cursor = None
    while True:
        params: dict[str, object] = {"sort": "newest", "limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = await _feed(client, headers, **params)
        seen_ids += _ids(page)
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen_ids == [str(i) for i in expected]


@pytest.mark.usefixtures("drains")
async def test_filters_combine(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _scored_varied(engine, db, owner)
    body = await _feed(
        client,
        headers,
        job_type="full_time",
        location="BENGALURU",
        sort="newest",
        show_below_threshold=True,
    )
    assert _ids(body) == [str(ids["blr_pct"])]
    body = await _feed(client, headers, job_type="internship", remote=True)
    assert _ids(body) == [str(ids["wfh"])]
    body = await _feed(client, headers, job_type="full_time", remote=True)
    assert body["items"] == [] and body["state"] == "ready"


@pytest.mark.usefixtures("drains")
async def test_newest_paging_is_stable_and_cursors_are_bound_to_their_sort(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    now = datetime.now(UTC)
    posted = [None if n % 4 == 0 else now - timedelta(hours=n % 5) for n in range(25)]
    ids = await _listings(engine, db, 25, posted=posted)
    _setup(db, owner)
    for n, listing_id in enumerate(ids):
        _put_score(db, owner, listing_id, 60 + n % 7)

    for sort in ("newest", "score"):
        full = await _feed(client, headers, sort=sort, limit=50, job_type="internship")
        assert len(full["items"]) == 25
        seen: list[str] = []
        cursor = None
        while True:
            params: dict[str, object] = {"limit": 7, "sort": sort, "job_type": "internship"}
            if cursor:
                params["cursor"] = cursor
            body = await _feed(client, headers, **params)
            seen += _ids(body)
            cursor = body["next_cursor"]
            if cursor is None:
                break
        assert seen == _ids(full)

    score_cursor = (await _feed(client, headers, limit=5))["next_cursor"]
    newest_cursor = (await _feed(client, headers, limit=5, sort="newest"))["next_cursor"]
    assert score_cursor and newest_cursor
    for cursor, sort in ((score_cursor, "newest"), (newest_cursor, "score")):
        resp = await client.get(
            FEED, params={"cursor": cursor, "sort": sort}, headers=headers
        )
        assert resp.status_code == 422, resp.text
        assert resp.headers["content-type"].startswith(PROBLEM)
    # Omitting sort means score.
    resp = await client.get(FEED, params={"cursor": newest_cursor}, headers=headers)
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "params",
    [
        {"job_type": "x"},
        {"job_type": ["internship", "contract"]},
        {"location": ""},
        {"location": "   "},
        {"location": "Pune\x00"},
        {"location": "Pu\tne"},
        {"location": "Pune\u202e"},
        {"location": "a" * 101},
        {"remote": "maybe"},
        {"sort": "oldest"},
    ],
)
@pytest.mark.usefixtures("drains")
async def test_invalid_filters_are_422(
    client: AsyncClient, db: MatchDb, student: Student, params: dict[str, object]
) -> None:
    owner, headers = student
    _setup(db, owner)
    resp = await client.get(FEED, params=params, headers=headers)  # type: ignore[arg-type]
    assert resp.status_code == 422, resp.text
    assert resp.headers["content-type"].startswith(PROBLEM)


@pytest.mark.usefixtures("drains")
async def test_location_is_stripped(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _scored_varied(engine, db, owner)
    body = await _feed(client, headers, location="  pune \n", show_below_threshold=True)
    assert _ids(body) == [str(ids["pune"])]


@pytest.mark.usefixtures("drains")
async def test_location_of_100_characters_is_accepted(
    client: AsyncClient, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    _setup(db, owner)
    resp = await client.get(FEED, params={"location": "a" * 100}, headers=headers)
    assert resp.status_code == 200, resp.text


@pytest.mark.usefixtures("drains")
async def test_hidden_count_when_everything_is_below_the_threshold(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """The real Student: threshold 81, best score 66, 200 scored Listings."""
    owner, headers = student
    ids = await _listings(engine, db, 200)
    _setup(db, owner, threshold=81)
    for n, listing_id in enumerate(ids):
        _put_score(db, owner, listing_id, 30 + n % 37)  # 30..66

    body = await _feed(client, headers)
    assert body["state"] == "ready"
    assert body["items"] == []
    assert body["threshold"] == 81
    assert body["hidden_below_threshold_count"] == 200
    assert body["hidden_below_threshold"] is True

    shown = await _feed(client, headers, show_below_threshold=True, limit=50)
    assert shown["hidden_below_threshold_count"] == 0
    assert shown["hidden_below_threshold"] is False
    assert len(shown["items"]) == 50 and max(i["score"] for i in shown["items"]) == 66


@pytest.mark.usefixtures("drains")
async def test_hidden_count_follows_the_filters_and_the_read_guard(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _scored_varied(engine, db, owner)
    db.execute(
        "UPDATE app.preferences SET threshold = 75 WHERE owner_id = %s", (owner,)
    )  # 70, 65, 50 hidden
    assert (await _feed(client, headers))["hidden_below_threshold_count"] == 3
    assert (await _feed(client, headers, remote=True))["hidden_below_threshold_count"] == 2
    assert (await _feed(client, headers, location="pune"))["hidden_below_threshold_count"] == 0
    db.execute("UPDATE app.listings SET expired_at = now() WHERE id = %s", (ids["remote"],))
    assert (await _feed(client, headers))["hidden_below_threshold_count"] == 2


@pytest.mark.usefixtures("drains")
async def test_hidden_count_is_only_counted_on_the_first_page(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _listings(engine, db, 5)
    _setup(db, owner)
    for listing_id, value in zip(ids, (90, 80, 70, 50, 40), strict=True):
        _put_score(db, owner, listing_id, value)

    first = await _feed(client, headers, limit=2)
    assert first["hidden_below_threshold_count"] == 2
    assert first["hidden_below_threshold"] is True
    assert first["next_cursor"]
    second = await _feed(client, headers, limit=2, cursor=first["next_cursor"])
    assert _ids(second) == [str(ids[2])]
    assert second["hidden_below_threshold_count"] == 0
    assert second["hidden_below_threshold"] is False


@pytest.mark.usefixtures("drains")
async def test_setup_needed_has_a_zero_count(
    client: AsyncClient, student: Student
) -> None:
    _, headers = student
    body = await _feed(client, headers, job_type="internship", sort="newest")
    assert body["state"] == "setup_needed"
    assert body["hidden_below_threshold_count"] == 0


@pytest.mark.usefixtures("drains")
async def test_provisional_applies_filters_sort_and_count_to_the_scored_set(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    ids = await _varied(engine, db)
    _setup(db, owner, threshold=0)

    body = await _feed(client, headers, limit=10)
    assert body["state"] == "provisional"
    assert set(_ids(body)) == {str(i) for i in ids.values()}
    assert body["hidden_below_threshold_count"] == 0

    body = await _feed(client, headers, job_type="internship")
    assert body["state"] == "provisional"
    assert set(_ids(body)) == {str(ids["blr"]), str(ids["wfh"])}
    body = await _feed(client, headers, location="bengaluru")
    assert set(_ids(body)) == {str(ids["blr"]), str(ids["blr_pct"])}
    body = await _feed(client, headers, remote=True)
    assert set(_ids(body)) == {str(ids["remote"]), str(ids["wfh"])}
    body = await _feed(client, headers, sort="newest", limit=10)
    assert _ids(body) == [str(ids[k]) for k in ("blr", "pune", "remote", "wfh", "blr_pct")]
    assert body["next_cursor"] is None

    db.execute("UPDATE app.preferences SET threshold = 100 WHERE owner_id = %s", (owner,))
    shown = await _feed(client, headers, job_type="full_time", show_below_threshold=True)
    assert shown["hidden_below_threshold_count"] == 0
    assert set(_ids(shown)) == {str(ids["pune"]), str(ids["blr_pct"])}
    below = [i["id"] for i in shown["items"] if i["below_threshold"]]
    assert below  # these Listings score under 100
    body = await _feed(client, headers, job_type="full_time")
    assert body["state"] == "provisional"
    assert body["hidden_below_threshold_count"] == len(below)
    assert set(_ids(body)) == set(_ids(shown)) - set(below)


@pytest.mark.usefixtures("drains")
async def test_hidden_count_is_never_bounded_by_the_page_size(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """E2E finding: the feed (limit 20) and the dashboard (limit 5) must report the same count,
    the true number of stored scores below the threshold, whatever the page size."""
    owner, headers = student
    ids = await _listings(engine, db, 230)
    _setup(db, owner, threshold=81)
    for n, listing_id in enumerate(ids):
        _put_score(db, owner, listing_id, 30 + n % 37)  # 30..66: all below 81
    counts = {
        limit: (await _feed(client, headers, limit=limit)) for limit in (1, 5, 20, 50)
    }
    for body in counts.values():
        assert body["state"] == "ready"
        assert body["hidden_below_threshold_count"] == 230
        assert body["hidden_below_threshold_capped"] is False
    newest = await _feed(client, headers, limit=5, sort="newest")
    assert newest["hidden_below_threshold_count"] == 230


@pytest.mark.usefixtures("drains", "cap_two")
async def test_provisional_count_is_a_lower_bound_when_the_cap_is_reached(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    await _listings(engine, db, 4)
    _setup(db, owner, threshold=100)  # everything scores below 100
    for limit in (1, 20):
        body = await _feed(client, headers, limit=limit)
        assert body["state"] == "provisional"
        assert body["hidden_below_threshold_count"] == 2  # only the 2 scored on request
        assert body["hidden_below_threshold_capped"] is True
    shown = await _feed(client, headers, show_below_threshold=True)
    assert shown["hidden_below_threshold_capped"] is False


@pytest.mark.usefixtures("drains")
async def test_provisional_count_is_exact_under_the_cap(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    await _listings(engine, db, 3)  # fewer than the default cap (60)
    _setup(db, owner, threshold=100)
    body = await _feed(client, headers, limit=1)
    assert body["state"] == "provisional"
    assert body["hidden_below_threshold_count"] == 3
    assert body["hidden_below_threshold_capped"] is False


@pytest.fixture
def cap_four(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("FEED_ON_REQUEST_CAP", "4")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.mark.usefixtures("drains", "cap_four")
@pytest.mark.parametrize(
    ("pool", "manual", "count", "capped"),
    [
        (4, 0, 4, False),  # exactly at the cap: nothing was left out
        (5, 0, 4, True),  # one more than the cap: a lower bound
        (1, 3, 4, False),  # manual Listings come on top of the cap and never count
        (5, 3, 7, True),
    ],
)
async def test_provisional_capped_only_when_the_cap_left_listings_out(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    migrated_db: str,
    student: Student,
    pool: int,
    manual: int,
    count: int,
    capped: bool,
) -> None:
    owner, headers = student
    await _listings(engine, db, pool)
    own = MaintenanceDb(migrated_db)
    for n in range(manual):
        own.add(
            f"manual-{n}",
            source="manual",
            url=f"https://jobs.example.com/{n}",
            visibility_owner_id=owner,
        )
    _setup(db, owner, threshold=100)  # everything scores below 100
    body = await _feed(client, headers, limit=1)
    assert body["state"] == "provisional"
    assert body["hidden_below_threshold_count"] == count
    assert body["hidden_below_threshold_capped"] is capped


@pytest.mark.usefixtures("drains", "cap_four")
async def test_provisional_not_capped_when_nothing_is_hidden(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    """Over the cap but every scored Listing passes the threshold: no count, no "0+"."""
    owner, headers = student
    await _listings(engine, db, 6)
    _setup(db, owner, threshold=0)
    body = await _feed(client, headers, limit=1)
    assert body["state"] == "provisional"
    assert body["hidden_below_threshold_count"] == 0
    assert body["hidden_below_threshold_capped"] is False


# --------------------------------------------------------------------------- source filter


async def _multi_source(engine: AsyncEngine, db: MatchDb, owner: uuid.UUID) -> dict[str, uuid.UUID]:
    await ingest(
        engine,
        [
            draft(1, location_raw="Bengaluru"),
            draft(2, source="greenhouse", source_job_id="acme:2", company_raw="Beta",
                  url="https://boards.greenhouse.io/beta/jobs/2"),
            draft(3, source="himalayas", source_job_id="gamma/jobs/3", company_raw="Gamma",
                  location_raw="Remote (India)", url="https://himalayas.app/companies/gamma/jobs/3"),
        ],
    )
    ids = {
        "linkedin": db.id_of("job-1"),
        "greenhouse": db.id_of("acme:2"),
        "himalayas": db.id_of("gamma/jobs/3"),
    }
    _setup(db, owner)
    for listing_id, value in zip(ids.values(), (90, 80, 70), strict=True):
        _put_score(db, owner, listing_id, value)
    return ids


@pytest.mark.usefixtures("drains")
async def test_source_filter_is_any_of_and_items_carry_source_and_label(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
) -> None:
    owner, headers = student
    ids = await _multi_source(engine, db, owner)
    body = await _feed(client, headers, source="greenhouse")
    assert _ids(body) == [str(ids["greenhouse"])]
    assert (body["items"][0]["source"], body["items"][0]["source_label"]) == (
        "greenhouse",
        "Greenhouse",
    )
    body = await _feed(client, headers, source=["himalayas", "linkedin", "himalayas"])
    assert _ids(body) == [str(ids["linkedin"]), str(ids["himalayas"])]
    assert body["items"][1]["source_label"] == "Himalayas"
    assert len((await _feed(client, headers))["items"]) == 3
    # The provisional feed's Python twin agrees.
    other, other_headers = other_student
    _setup(db, other, threshold=0)
    provisional = await _feed(client, other_headers, source="himalayas")
    assert provisional["state"] == "provisional"
    assert _ids(provisional) == [str(ids["himalayas"])]


@pytest.mark.usefixtures("drains")
async def test_unknown_source_is_a_422(client: AsyncClient, student: Student) -> None:
    _, headers = student
    for value in ("remotive", "x" * 40):
        resp = await client.get(FEED, params={"source": value}, headers=headers)
        assert resp.status_code == 422, value
        assert resp.headers["content-type"].startswith(PROBLEM)


async def test_sources_endpoint_lists_kinds_and_attribution(
    client: AsyncClient, student: Student
) -> None:
    _, headers = student
    resp = await client.get("/api/v1/listings/sources", headers=headers)
    assert resp.status_code == 200, resp.text
    items = {s["id"]: s for s in resp.json()["items"]}
    assert items["linkedin"]["kind"] == "linkedin"
    assert items["manual"]["kind"] == "manual" and items["manual"]["home_url"] is None
    assert items["greenhouse"] == {
        "id": "greenhouse",
        "label": "Greenhouse",
        "kind": "ats",
        "enabled": True,
        "home_url": "https://www.greenhouse.com/",
    }
    assert items["remoteok"]["kind"] == "aggregator"
    assert items["remoteok"]["label"] == "Remote OK"
    assert items["himalayas"]["home_url"] == "https://himalayas.app/"
    assert (await client.get("/api/v1/listings/sources")).status_code == 401
