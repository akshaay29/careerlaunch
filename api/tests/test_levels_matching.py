"""spec-experience-and-batch-filter: the Preferences fields, the feed's experience and batch
filters (Preferences by default, per-request overrides, ready and provisional alike) and the
Match Score adjustments."""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.matching import router as matching_router
from app.modules.matching.schemas import ScoreBreakdown
from app.modules.matching.scoring import (
    BATCH_PENALTY,
    LEVEL_FIT_BONUS,
    ScoringListing,
    ScoringProfile,
    level_adjustments,
    score,
)
from app.modules.matching.weights import ALGO_VERSION, current_weights
from tests.conftest import AccountFactory, TokenFactory
from tests.listing_fixtures import draft
from tests.match_fixtures import MatchDb, ingest, mark, recompute

pytestmark = pytest.mark.usefixtures("clean_jobs")

FEED = "/api/v1/feed"
PREFS = "/api/v1/preferences"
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
    calls: list[int] = []

    async def counted() -> None:
        calls.append(1)

    monkeypatch.setattr(matching_router, "drain_priority", counted)
    return calls


# key -> description (titles "Backend Developer <letter>", full time: no intern zero marker;
# a letter, as a bare 2-5 after the title reads as a senior level)
LEVELS = {
    "zero_two": "We need 0-2 years of experience with Python.",
    "one_three": "We need 1-3 years of experience with Python.",
    "unstated": "We use Python and Postgres.",
    "three_2025": "3+ years of experience with Python. Open to the 2025 batch.",
    "fresher_2026": "Freshers welcome. Open to the 2026 batch. Python.",
}


async def _levels_pool(engine: AsyncEngine, db: MatchDb) -> dict[str, uuid.UUID]:
    drafts = [
        draft(n, title=f"Backend Developer {chr(64 + n)}", job_type="full_time", description=text)
        for n, text in enumerate(LEVELS.values(), start=1)
    ]
    await ingest(engine, drafts)
    return {key: db.id_of(f"job-{n}") for n, key in enumerate(LEVELS, start=1)}


def _set_levels(
    db: MatchDb,
    owner: uuid.UUID,
    *,
    experience: int | None = None,
    hide: bool = False,
    batch_filter: bool = False,
    batch_year: int | None = None,
    threshold: int = 0,
) -> None:
    db.set_preferences(owner, ["Backend"])
    db.set_profile(owner, ["python"])
    db.execute(
        "UPDATE app.preferences SET experience_max_years = %s, hide_unstated_experience = %s, "
        "batch_filter = %s, batch_year = %s, threshold = %s WHERE owner_id = %s",
        (experience, hide, batch_filter, batch_year, threshold, owner),
    )


def _put_scores(db: MatchDb, owner: uuid.UUID, ids: dict[str, uuid.UUID]) -> None:
    for listing_id in ids.values():
        db.execute(
            "INSERT INTO app.match_scores (owner_id, listing_id, score, breakdown, "
            "algo_version, weights_version, vocab_version, computed_at) "
            "VALUES (%s, %s, 80, '{}'::jsonb, 2, 1, 'test', now())",
            (owner, listing_id),
        )


async def _feed(client: AsyncClient, headers: dict[str, str], **params: Any) -> dict:
    resp = await client.get(FEED, params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _keys(body: dict, ids: dict[str, uuid.UUID]) -> set[str]:
    by_id = {str(v): k for k, v in ids.items()}
    return {by_id[item["id"]] for item in body["items"]}


CASES: list[tuple[dict[str, Any], set[str]]] = [
    ({}, set(LEVELS)),
    ({"experience": "0"}, {"zero_two", "unstated", "fresher_2026"}),
    ({"experience": "1"}, {"zero_two", "one_three", "unstated", "fresher_2026"}),
    ({"experience": "3"}, set(LEVELS)),
    ({"experience": "0", "hide_unstated_experience": True}, {"zero_two", "fresher_2026"}),
    ({"hide_unstated_experience": True}, set(LEVELS) - {"unstated"}),
    ({"batch_filter": True}, set(LEVELS) - {"three_2025"}),
    ({"experience": "any", "batch_filter": False}, set(LEVELS)),
]


@pytest.mark.usefixtures("drains")
@pytest.mark.parametrize(("params", "expected"), CASES)
async def test_feed_level_filters_ready_and_provisional_agree(
    client: AsyncClient,
    engine: AsyncEngine,
    db: MatchDb,
    student: Student,
    other_student: Student,
    params: dict[str, Any],
    expected: set[str],
) -> None:
    ids = await _levels_pool(engine, db)
    ready_owner, ready_headers = student
    _set_levels(db, ready_owner, batch_year=2026)
    _put_scores(db, ready_owner, ids)
    provisional_owner, provisional_headers = other_student
    _set_levels(db, provisional_owner, batch_year=2026)

    ready = await _feed(client, ready_headers, show_below_threshold=True, **params)
    provisional = await _feed(client, provisional_headers, show_below_threshold=True, **params)
    assert ready["state"] == "ready" and provisional["state"] == "provisional"
    assert _keys(ready, ids) == expected
    assert _keys(provisional, ids) == expected


@pytest.mark.usefixtures("drains")
async def test_feed_applies_preferences_and_overrides_them(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    ids = await _levels_pool(engine, db)
    owner, headers = student
    _set_levels(db, owner, experience=0, hide=True, batch_filter=True, batch_year=2025)
    _put_scores(db, owner, ids)

    body = await _feed(client, headers)
    assert _keys(body, ids) == {"zero_two"}  # 0 yrs, stated, not 2026-only
    assert body["level_filter"] == {
        "experience_max_years": 0,
        "hide_unstated_experience": True,
        "batch_filter": True,
        "batch_year": 2025,
    }
    body = await _feed(
        client, headers, experience="any", hide_unstated_experience=False, batch_filter=False
    )
    assert _keys(body, ids) == set(LEVELS)
    assert body["level_filter"] == {
        "experience_max_years": None,
        "hide_unstated_experience": False,
        "batch_filter": False,
        "batch_year": 2025,
    }
    # The listing fields ride along on every item.
    item = next(i for i in body["items"] if i["id"] == str(ids["three_2025"]))
    assert (item["experience_min_years"], item["experience_max_years"]) == (3, None)
    assert item["eligible_batches"] == [2025]


@pytest.mark.usefixtures("drains")
async def test_batch_filter_without_a_year_is_a_no_op(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    ids = await _levels_pool(engine, db)
    owner, headers = student
    _set_levels(db, owner, batch_filter=True)
    _put_scores(db, owner, ids)
    body = await _feed(client, headers, show_below_threshold=True)
    assert _keys(body, ids) == set(LEVELS)
    assert body["level_filter"]["batch_filter"] is True
    assert body["level_filter"]["batch_year"] is None


@pytest.mark.usefixtures("drains")
async def test_hidden_count_follows_the_level_filters(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    ids = await _levels_pool(engine, db)
    owner, headers = student
    _set_levels(db, owner, threshold=90)
    _put_scores(db, owner, ids)  # every score is 80: all below 90
    body = await _feed(client, headers, experience="0")
    assert body["hidden_below_threshold_count"] == 3


async def test_bad_experience_param_is_422(client: AsyncClient, student: Student) -> None:
    _, headers = student
    for value in ("4", "-1", "fresher"):
        resp = await client.get(FEED, params={"experience": value}, headers=headers)
        assert resp.status_code == 422, value


@pytest.mark.usefixtures("drains")
async def test_setup_needed_still_reports_the_level_filter(
    client: AsyncClient, student: Student
) -> None:
    _, headers = student
    body = await _feed(client, headers)
    assert body["state"] == "setup_needed"
    assert body["level_filter"]["experience_max_years"] is None


# --------------------------------------------------------------------------- Preferences

BASE_PREFS = {
    "role_titles": ["Backend"],
    "locations": [],
    "job_types": [],
    "batch_year": 2026,
    "cgpa": None,
    "degree": None,
    "degree_other": None,
    "work_authorisation": None,
    "threshold": 60,
    "alert_frequency": "daily",
    "timezone": "Asia/Kolkata",
}


async def test_preferences_level_fields_round_trip(client: AsyncClient, student: Student) -> None:
    _, headers = student
    resp = await client.get(PREFS, headers=headers)
    body = resp.json()
    assert (body["experience_max_years"], body["hide_unstated_experience"],
            body["batch_filter"]) == (None, False, False)

    saved = {**BASE_PREFS, "experience_max_years": 2, "hide_unstated_experience": True,
             "batch_filter": True}
    resp = await client.put(PREFS, json=saved, headers=headers)
    assert resp.status_code == 200, resp.text
    body = (await client.get(PREFS, headers=headers)).json()
    assert (body["experience_max_years"], body["hide_unstated_experience"],
            body["batch_filter"]) == (2, True, True)

    # An older client that leaves them out keeps the stored values.
    resp = await client.put(PREFS, json={**BASE_PREFS, "threshold": 41}, headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert (body["experience_max_years"], body["hide_unstated_experience"],
            body["batch_filter"], body["threshold"]) == (2, True, True, 41)
    # Sent explicitly, they change.
    resp = await client.put(
        PREFS, json={**BASE_PREFS, "experience_max_years": None, "batch_filter": False},
        headers=headers,
    )
    body = resp.json()
    assert (body["experience_max_years"], body["hide_unstated_experience"],
            body["batch_filter"]) == (None, True, False)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("experience_max_years", 4),
        ("experience_max_years", -1),
        ("experience_max_years", "1"),
        ("experience_max_years", 1.5),
        ("hide_unstated_experience", "yes"),
        ("batch_filter", 1),
    ],
)
async def test_preferences_level_fields_are_validated(
    client: AsyncClient, student: Student, field: str, value: Any
) -> None:
    _, headers = student
    resp = await client.put(PREFS, json={**BASE_PREFS, field: value}, headers=headers)
    assert resp.status_code == 422, (field, value)


async def test_preferences_change_marks_scores_stale(
    client: AsyncClient, db: MatchDb, student: Student
) -> None:
    owner, headers = student
    resp = await client.put(PREFS, json=BASE_PREFS, headers=headers)
    assert resp.status_code == 200
    first = db.execute(
        "SELECT scores_stale_since FROM app.match_state WHERE owner_id = %s", (owner,)
    )[0][0]
    resp = await client.put(
        PREFS, json={**BASE_PREFS, "experience_max_years": 0}, headers=headers
    )
    assert resp.status_code == 200
    second = db.execute(
        "SELECT scores_stale_since FROM app.match_state WHERE owner_id = %s", (owner,)
    )[0][0]
    assert second > first
    # The batch filter changes the score (its penalty): it re-scores too.
    resp = await client.put(PREFS, json={**BASE_PREFS, "experience_max_years": 0,
                                         "batch_filter": True}, headers=headers)
    third = db.execute(
        "SELECT scores_stale_since FROM app.match_state WHERE owner_id = %s", (owner,)
    )[0][0]
    assert third > second
    # Hiding unstated Listings is a feed filter only: saved, but no re-score.
    resp = await client.put(PREFS, json={**BASE_PREFS, "experience_max_years": 0,
                                         "batch_filter": True,
                                         "hide_unstated_experience": True}, headers=headers)
    assert resp.status_code == 200 and resp.json()["hide_unstated_experience"] is True
    fourth = db.execute(
        "SELECT scores_stale_since FROM app.match_state WHERE owner_id = %s", (owner,)
    )[0][0]
    assert fourth == third


# --------------------------------------------------------------------------- Match Score


def _profile(**kw: Any) -> ScoringProfile:
    return ScoringProfile(frozenset({"python"}), None, ("Backend Developer",), **kw)


def _listing(**kw: Any) -> ScoringListing:
    return ScoringListing(
        "Backend Developer", frozenset({"python"}), "v", frozenset({"backend", "python"}), **kw
    )


def test_no_adjustment_without_a_bucket_or_year() -> None:
    value, breakdown = score(
        _profile(), _listing(experience_min_years=5, eligible_batches=frozenset({2024})),
        current_weights(),
    )
    assert breakdown.adjustments == []
    assert value == breakdown.total
    assert breakdown.algo_version == ALGO_VERSION == 4


@pytest.mark.parametrize(
    ("bucket", "listing_min", "penalty", "fits"),
    [
        (0, 0, 0, True),
        (0, 1, 5, False),
        (1, 3, 10, False),
        (0, 3, 15, False),
        (0, 9, 15, False),
        (3, 2, 0, True),
        (2, None, 0, False),
    ],
)
def test_experience_penalty(
    bucket: int, listing_min: int | None, penalty: int, fits: bool
) -> None:
    base, _ = score(_profile(), _listing(), current_weights())
    value, breakdown = score(
        _profile(experience_max_years=bucket),
        _listing(experience_min_years=listing_min),
        current_weights(),
    )
    # Algo 3: a stated minimum within the bucket earns the level-fit bonus instead.
    bonus = min(LEVEL_FIT_BONUS, 100 - base) if fits else 0
    assert value == base - penalty + bonus
    assert value == breakdown.total
    if penalty:
        (adj,) = breakdown.adjustments
        assert adj.name == "experience" and adj.points == -penalty
        assert (adj.listing_min_years, adj.student_max_years) == (listing_min, bucket)
    elif fits:
        (adj,) = breakdown.adjustments
        assert adj.name == "level_fit" and adj.points == bonus
    else:
        assert breakdown.adjustments == []


def test_batch_penalty_only_with_the_batch_filter() -> None:
    base, _ = score(_profile(), _listing(), current_weights())
    value, breakdown = score(
        _profile(batch_year=2026, batch_filter=True),
        _listing(eligible_batches=frozenset({2024, 2025})),
        current_weights(),
    )
    assert value == base - BATCH_PENALTY
    (adj,) = breakdown.adjustments
    assert adj.name == "batch" and adj.eligible_batches == [2024, 2025] and not adj.info
    assert adj.batch_year == 2026
    # With the filter off: an info line worth 0 points.
    value, breakdown = score(
        _profile(batch_year=2026),
        _listing(eligible_batches=frozenset({2024, 2025})),
        current_weights(),
    )
    assert value == base
    (adj,) = breakdown.adjustments
    assert adj.info and adj.points == 0
    # Included, or no batch info: nothing.
    for batches in (frozenset({2026}), frozenset()):
        assert score(
            _profile(batch_year=2026, batch_filter=True),
            _listing(eligible_batches=batches),
            current_weights(),
        )[1].adjustments == []


BOTH = {"experience_max_years": 0, "batch_year": 2026, "batch_filter": True}
BOTH_LISTING = {"experience_min_years": 5, "eligible_batches": frozenset({2024})}


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        (80, [("experience", -15), ("batch", -15)]),  # 50
        (20, [("experience", -15), ("batch", -5)]),  # cut to 0
        (10, [("experience", -10)]),  # nothing left: no zero-point batch line
        (0, []),
    ],
)
def test_both_penalties(base: int, expected: list[tuple[str, int]]) -> None:
    adjustments = level_adjustments(_profile(**BOTH), _listing(**BOTH_LISTING), base)
    assert [(a.name, a.points) for a in adjustments] == expected
    assert base + sum(a.points for a in adjustments) >= 0
    assert all(a.points < 0 for a in adjustments)


def test_both_penalties_never_go_below_zero() -> None:
    profile = ScoringProfile(frozenset(), None, ("Chef",), **BOTH)
    listing = ScoringListing("Backend Developer", frozenset({"go"}), "v", frozenset(),
                             **BOTH_LISTING)
    value, breakdown = score(profile, listing, current_weights())
    assert value == breakdown.total >= 0
    assert all(a.points < 0 for a in breakdown.adjustments)


def test_algo_1_breakdown_without_adjustments_is_still_valid() -> None:
    raw = {
        "algo_version": 1, "weights_version": 1, "vocab_version": "t",
        "matched_skills": [], "missing_skills": [],
        "components": [{"name": "skills", "points": 0, "max_points": 0},
                       {"name": "text", "points": 40, "max_points": 100}],
    }
    assert ScoreBreakdown.model_validate(raw).total == 40


@pytest.mark.usefixtures("drains")
async def test_recompute_stores_the_adjusted_score_and_its_reason(
    client: AsyncClient, engine: AsyncEngine, db: MatchDb, student: Student
) -> None:
    ids = await _levels_pool(engine, db)
    owner, headers = student
    _set_levels(db, owner, experience=1, batch_year=2026, batch_filter=True)
    await mark(engine, owner)
    await recompute(owner)
    body = (
        await client.get(f"/api/v1/listings/{ids['three_2025']}/match", headers=headers)
    ).json()
    assert body["source"] == "stored"
    components = sum(c["points"] for c in body["breakdown"]["components"])
    assert components > 25  # room for both penalties in full
    names = {a["name"]: a["points"] for a in body["breakdown"]["adjustments"]}
    assert names == {"experience": -10, "batch": -15}
    assert body["score"] == components - 25
