"""FR-18, AD-7, AD-5: adding a job from another site as a private manual Listing, saved and
scored like any other (Story 4.3). One test (or more) per row of the I/O matrix."""

import asyncio
import logging
import os
import socket
import urllib.request
import uuid
from collections.abc import Iterator
from urllib.parse import urlsplit

import httpx
import psycopg
import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.errors import NotFoundError
from app.modules.listings import service as listings_service
from app.modules.tracker import repo as tracker_repo
from app.modules.tracker import service as tracker_service
from app.modules.tracker import router as tracker_router
from app.ports.source_adapter import ListingDraft
from tests.maintenance_fixtures import MaintenanceDb, mdb  # noqa: F401 (fixture)
from tests.match_fixtures import MatchDb, recompute
from tests.tracker_fixtures import (  # noqa: F401 (fixtures)
    APPLICATIONS,
    PROBLEM,
    EventLog,
    Student,
    TrackerDb,
    event_log,
    move,
    other_student,
    save,
    student,
)

pytestmark = pytest.mark.usefixtures("clean_jobs")

MANUAL = f"{APPLICATIONS}/manual"
LISTINGS = "/api/v1/listings"
# A word only in the description of FULL (never in the title or company).
SECRET_WORD = "quokkaplatformzeta"
FULL = {
    "url": "https://jobs.example.com/123",
    "title": "Platform Intern",
    "company": "Example Labs",
    "location": "Pune",
    "job_type": "internship",
    "deadline": "2030-06-30",
    "description": f"You will write Python services and ship them with Docker. {SECRET_WORD}.",
}


class ManualDb(TrackerDb, MatchDb):
    def manual_rows(self, owner_id: uuid.UUID) -> list[tuple]:
        return self.execute(
            "SELECT id, url, title, visibility_owner_id, collected_by, private_description "
            "FROM app.listings WHERE source = 'manual' AND visibility_owner_id = %s",
            (owner_id,),
        )

    def manual_count(self) -> int:
        return self.execute("SELECT count(*) FROM app.listings WHERE source = 'manual'")[0][0]


@pytest.fixture
def db(mdb: MaintenanceDb, migrated_db: str) -> ManualDb:  # noqa: F811
    """Listings and takedowns start and end empty (``mdb``); Applications go with accounts."""
    return ManualDb(migrated_db)


@pytest.fixture
def drains(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the after-response drain with a counter."""
    calls: list[int] = []

    async def counted() -> None:
        calls.append(1)

    monkeypatch.setattr(tracker_router, "drain_priority", counted)
    return calls


async def _add(client: AsyncClient, headers: dict[str, str], body: dict) -> httpx.Response:
    return await client.post(MANUAL, json=body, headers=headers)


def _error_loc(resp: httpx.Response) -> list[str]:
    assert resp.status_code == 422, resp.text
    assert resp.headers["content-type"].startswith(PROBLEM)
    return resp.json()["errors"][0]["loc"]


# --------------------------------------------------------------------------- full form


async def test_full_form_creates_a_private_saved_pinned_application(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    resp = await _add(client, headers, FULL)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "saved" and body["allowed_next"] == ["applied", "withdrawn"]
    assert body["is_manual"] is True
    assert body["description"] == FULL["description"]
    assert body["title"] == "Platform Intern" and body["company"] == "Example Labs"
    assert body["url"] == FULL["url"] and body["deadline"] == "2030-06-30"
    assert body["listing_available"] is True

    ((listing_id, url, title, visible_to, collector, private),) = db.manual_rows(owner)
    assert str(listing_id) == body["listing_id"]
    assert (url, title, visible_to, collector) == (FULL["url"], "Platform Intern", owner, owner)
    assert private == FULL["description"]
    row = db.listing(listing_id)
    assert row is not None
    assert {"python", "docker"} <= set(row["skills"])
    assert row["location"] == "Pune" and row["job_type"] == "internship"
    assert SECRET_WORD[:8] in row["search_doc_text"]  # description lexemes are searchable
    assert db.pin_count(listing_id) == 1
    assert db.history_rows(body["id"]) == [(None, "saved")]

    # The Student's scores are marked stale on the priority queue, then drained after the
    # response.
    keys = [(key, queue) for key, queue, _ in db.outbox()]
    assert (f"matching.recompute:student:{owner}:priority", "priority") in keys
    assert db.state(owner)[0] is not None  # type: ignore[index]
    assert {"manual_listing": 1} in db.ops("matching.marked_stale")
    assert drains == [1]


async def test_owner_sees_it_as_added_by_them(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    _, headers = student
    body = (await _add(client, headers, FULL)).json()
    detail = await client.get(f"{LISTINGS}/{body['listing_id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["source"] == "manual" and detail.json()["url"] == FULL["url"]
    # spec-feed-ux: the detail's pool ``description`` is never a manual Listing's private one.
    assert detail.json()["description"] is None
    assert detail.json()["description_kind"] is None
    again = await client.get(f"{APPLICATIONS}/{body['id']}", headers=headers)
    assert again.json()["is_manual"] is True
    assert again.json()["description"] == FULL["description"]
    # The owner can search it, including by a word from the description.
    found = await client.get(f"{LISTINGS}/search", params={"q": SECRET_WORD}, headers=headers)
    assert [i["id"] for i in found.json()["items"]] == [body["listing_id"]]
    # Tracker rows say it is manual but leave the description to the Application.
    page = (await client.get(APPLICATIONS, headers=headers)).json()
    assert page["items"][0]["is_manual"] is True
    assert page["items"][0]["description"] is None


async def test_scored_after_the_drain(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    db.set_profile(owner, ["python"])
    db.set_preferences(owner, ["Data Analyst"])  # the manual title does not match: still scored
    body = (await _add(client, headers, FULL)).json()
    await recompute(owner, priority=True)
    listing_id = uuid.UUID(body["listing_id"])
    assert listing_id in db.scores(owner)
    page = (await client.get(APPLICATIONS, headers=headers)).json()
    assert page["items"][0]["score"] == db.scores(owner)[listing_id]


# --------------------------------------------------------------------------- partial forms


async def test_url_only_derives_the_title(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    _, headers = student
    resp = await _add(client, headers, {"url": "https://Jobs.Example.com/123"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["title"] == "Job at jobs.example.com"
    assert resp.json()["description"] is None and resp.json()["company"] == ""


@pytest.mark.parametrize(
    ("url", "title"),
    [
        ("https://Bücher.Example/jobs/1", "Job at bücher.example"),  # IDN kept as typed
        ("https://x.com:99999/job", "Job at x.com"),
        ("HTTPS://user@Jobs.Example.com:8443/a?b#c", "Job at jobs.example.com"),
        ("https://[::1]:8080/x", "Job at [::1]"),
    ],
)
async def test_derived_title_uses_the_raw_host(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int], url: str, title: str
) -> None:
    resp = await _add(client, student[1], {"url": url})
    assert resp.status_code == 201, resp.text
    assert resp.json()["title"] == title


async def test_title_only_has_no_url(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    resp = await _add(client, headers, {"title": "  Data Intern  ", "url": "  "})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["title"] == "Data Intern" and body["url"] is None
    ((_, url, _, _, _, private),) = db.manual_rows(owner)
    assert url is None and private is None
    assert db.application(body["id"])["url"] is None  # type: ignore[index]
    detail = await client.get(f"{LISTINGS}/{body['listing_id']}", headers=headers)
    assert detail.json()["url"] is None


async def test_title_only_twice_makes_two_listings(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    a = await _add(client, headers, {"title": "Data Intern"})
    b = await _add(client, headers, {"title": "Data Intern"})
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]
    assert len(db.manual_rows(owner)) == 2


# --------------------------------------------------------------------------- invalid input


@pytest.mark.parametrize("body", [{}, {"title": "   "}, {"title": None, "url": None}])
async def test_neither_title_nor_url_is_422_on_title(
    client: AsyncClient, student: Student, db: ManualDb, body: dict
) -> None:
    resp = await _add(client, student[1], body)
    assert _error_loc(resp) == ["body", "title"]
    assert db.manual_count() == 0


@pytest.mark.parametrize(
    "url",
    ["ftp://x", "javascript:alert(1)", "https://", "jobs.example.com/1", "https://a b.com/x"],
)
async def test_bad_url_is_422_on_url(
    client: AsyncClient, student: Student, db: ManualDb, url: str
) -> None:
    for body in ({"url": url}, {"url": url, "title": "Data Intern"}):
        resp = await _add(client, student[1], body)
        assert _error_loc(resp) == ["body", "url"]
    assert db.manual_count() == 0


async def test_description_limit_counts_code_points(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    _, headers = student
    too_long = await _add(client, headers, {"title": "Data Intern", "description": "😀" * 4001})
    assert _error_loc(too_long) == ["body", "description"]
    assert db.manual_count() == 0
    fits = await _add(client, headers, {"title": "Data Intern", "description": "😀" * 4000})
    assert fits.status_code == 201, fits.text


@pytest.mark.parametrize(
    ("field", "value"),
    [("title", "x" * 301), ("company", "x" * 201), ("location", "x" * 201)],
)
async def test_over_long_text_is_422_on_its_field(
    client: AsyncClient, student: Student, db: ManualDb, field: str, value: str
) -> None:
    body = {"title": "Data Intern", field: value}
    assert _error_loc(await _add(client, student[1], body)) == ["body", field]


async def test_old_deadline_is_422(client: AsyncClient, student: Student, db: ManualDb) -> None:
    resp = await _add(client, student[1], {"title": "Data Intern", "deadline": "1999-12-31"})
    assert _error_loc(resp) == ["body", "deadline"]
    assert db.manual_count() == 0


async def test_unknown_job_type_is_422(
    client: AsyncClient, student: Student, db: ManualDb
) -> None:
    resp = await _add(client, student[1], {"title": "Data Intern", "job_type": "contract"})
    assert _error_loc(resp) == ["body", "job_type"]


async def test_nul_in_title_is_422(client: AsyncClient, student: Student, db: ManualDb) -> None:
    resp = await _add(client, student[1], {"title": "Data\x00Intern"})
    assert _error_loc(resp) == ["body", "title"]


# --------------------------------------------------------------------------- duplicates


async def test_same_canonical_url_returns_the_existing_application(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    first = await _add(client, headers, FULL)
    db.clear_outbox()
    again = await _add(
        client,
        headers,
        {"url": "HTTPS://jobs.EXAMPLE.com:443/123/#top", "title": "Something else"},
    )
    assert first.status_code == 201 and again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["title"] == "Platform Intern"  # nothing changed
    assert len(db.manual_rows(owner)) == 1
    assert db.pin_count(uuid.UUID(first.json()["listing_id"])) == 1
    assert db.outbox() == [] and drains == [1]


async def test_query_string_tells_jobs_apart(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    board = "https://boards.example.com/acme/jobs"
    first = await _add(client, headers, {"url": f"{board}?gh_jid=1"})
    second = await _add(client, headers, {"url": f"{board}?gh_jid=2"})
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    again = await _add(client, headers, {"url": f"HTTPS://Boards.Example.com:443/acme/jobs/?gh_jid=1#x"})
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    assert len(db.manual_rows(owner)) == 2


async def test_readding_a_link_whose_listing_expired_returns_its_application(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    first = (await _add(client, headers, FULL)).json()
    db.execute(
        "UPDATE app.listings SET expired_at = now() WHERE id = %s", (first["listing_id"],)
    )
    again = await _add(client, headers, FULL)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first["id"]
    assert again.json()["listing_available"] is False and again.json()["is_manual"] is True
    assert len(db.manual_rows(owner)) == 1


async def test_readding_a_link_whose_listing_has_no_application_adds_a_new_one(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    first = (await _add(client, headers, FULL)).json()
    # An orphan: the Application is gone but its manual Listing is not.
    db.execute("DELETE FROM app.applications WHERE id = %s", (first["id"],))
    again = await _add(client, headers, FULL)
    assert again.status_code == 201, again.text
    assert again.json()["listing_id"] != first["listing_id"]
    assert len(db.manual_rows(owner)) == 2


async def test_readding_a_link_taken_down_since_is_422(
    client: AsyncClient,
    engine: AsyncEngine,
    student: Student,
    db: ManualDb,
    drains: list[int],
) -> None:
    owner, headers = student
    first = (await _add(client, headers, FULL)).json()
    async with AsyncSession(engine) as session:
        await listings_service.block(session, "url", FULL["url"])
        await session.commit()
    again = await _add(client, headers, FULL)
    assert _error_loc(again) == ["body", "url"]
    assert db.exists(uuid.UUID(first["listing_id"]))  # the sweep spares manual Listings


async def test_another_student_gets_their_own_listing(
    client: AsyncClient, student: Student, other_student: Student, db: ManualDb, drains: list[int]
) -> None:
    a = (await _add(client, student[1], FULL)).json()
    resp = await _add(client, other_student[1], FULL)
    assert resp.status_code == 201
    b = resp.json()
    assert a["listing_id"] != b["listing_id"]
    assert len(db.manual_rows(student[0])) == len(db.manual_rows(other_student[0])) == 1


async def test_a_pool_listing_with_the_same_url_is_not_reused(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    pool = db.add("job-1", url=FULL["url"])
    body = (await _add(client, student[1], FULL)).json()
    assert body["listing_id"] != str(pool)
    assert db.manual_count() == 1


# --------------------------------------------------------------------------- takedown


@pytest.mark.parametrize(
    ("kind", "value", "body"),
    [
        ("url", "https://jobs.example.com/123/", {"url": "https://JOBS.example.com/123?x=1"}),
        ("company", "Example Labs", {"title": "Data Intern", "company": " example labs "}),
    ],
)
async def test_blocked_job_is_422_and_nothing_is_written(
    client: AsyncClient,
    engine: AsyncEngine,
    student: Student,
    db: ManualDb,
    drains: list[int],
    kind: str,
    value: str,
    body: dict,
) -> None:
    owner, headers = student
    async with AsyncSession(engine) as session:
        await listings_service.block(session, kind, value)
        await session.commit()
    resp = await _add(client, headers, body)
    assert _error_loc(resp) == ["body", "url" if kind == "url" else "company"]
    assert resp.json()["errors"][0]["msg"] == "This job can't be added."
    assert db.manual_count() == 0
    assert db.count_applications(owner) == 0
    assert db.outbox() == [] and drains == []


@pytest.mark.parametrize(
    ("kind", "value"), [("url", "https://jobs.example.com/123"), ("company", "Example Labs")]
)
async def test_a_later_takedown_spares_manual_listings(
    client: AsyncClient,
    engine: AsyncEngine,
    student: Student,
    db: ManualDb,
    drains: list[int],
    kind: str,
    value: str,
) -> None:
    _, headers = student
    body = (await _add(client, headers, FULL)).json()
    pool = db.add("job-1", url=FULL["url"], company="Example Labs")
    async with AsyncSession(engine) as session:
        assert await listings_service.block(session, kind, value) == 1
        await session.commit()
    assert not db.exists(pool)
    assert db.exists(uuid.UUID(body["listing_id"]))
    assert (await client.get(f"{APPLICATIONS}/{body['id']}", headers=headers)).json()[
        "listing_available"
    ] is True


async def test_a_url_takedown_works_beside_a_urlless_manual_listing(
    client: AsyncClient, engine: AsyncEngine, student: Student, db: ManualDb, drains: list[int]
) -> None:
    body = (await _add(client, student[1], {"title": "Data Intern"})).json()
    pool = db.add("job-1")
    async with AsyncSession(engine) as session:
        removed = await listings_service.block(
            session, "url", "https://www.linkedin.com/jobs/view/job-1"
        )
        await session.commit()
    assert removed == 1 and not db.exists(pool)
    assert db.exists(uuid.UUID(body["listing_id"]))


# --------------------------------------------------------------------------- expiry


async def test_an_expired_manual_listing_still_shows_as_added_by_you(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    body = (await _add(client, headers, {**FULL, "deadline": "2000-01-02"})).json()
    listing_id = uuid.UUID(body["listing_id"])
    # The expire job never expires a pinned Listing (its Application pins it)...
    await listings_service.expire_listings()
    assert not db.expired(listing_id)
    # ...but if it has expired anyway (e.g. pinned only later), the owner still sees it as theirs.
    db.execute("UPDATE app.listings SET expired_at = now() WHERE id = %s", (listing_id,))
    app = (await client.get(f"{APPLICATIONS}/{body['id']}", headers=headers)).json()
    assert app["listing_available"] is False
    assert app["is_manual"] is True and app["description"] == FULL["description"]
    assert app["deadline"] == "2000-01-02"  # the snapshot
    row = (await client.get(APPLICATIONS, headers=headers)).json()["items"][0]
    assert row["is_manual"] is True and row["in_pool"] is False and row["score"] is None


# --------------------------------------------------------------------------- no fetch


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Record (and refuse) any outbound connection: sockets, DNS, httpx and urllib. The
    database driver (libpq) does not use Python sockets, and the test client talks to the
    app in-process (ASGITransport). psycopg resolves the database host itself with
    ``getaddrinfo`` (``localhost`` in CI), so lookups of that one host are allowed."""
    attempts: list[str] = []
    db_host = urlsplit(os.environ.get("DATABASE_URL", "")).hostname
    real_getaddrinfo = socket.getaddrinfo

    def refuse(what: str):  # noqa: ANN202
        def _refused(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            attempts.append(what)
            raise OSError(f"network access attempted in a test ({what})")

        return _refused

    refused_lookup = refuse("socket.getaddrinfo")

    def getaddrinfo(host, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if db_host is not None and host == db_host:
            return real_getaddrinfo(host, *args, **kwargs)
        return refused_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", refuse("socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", refuse("socket.connect_ex"))
    monkeypatch.setattr(socket, "create_connection", refuse("socket.create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", refuse("httpx.AsyncHTTPTransport")
    )
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse("httpx.HTTPTransport"))
    monkeypatch.setattr(urllib.request, "urlopen", refuse("urllib.urlopen"))
    yield attempts


async def test_the_url_is_never_fetched(
    client: AsyncClient,
    student: Student,
    db: ManualDb,
    drains: list[int],
    no_network: list[str],
) -> None:
    owner, headers = student
    for url in ("https://jobs.example.com/123", "http://127.0.0.1:9/x", "https://localhost/a"):
        resp = await _add(client, headers, {"url": url})
        assert resp.status_code == 201, resp.text
    assert no_network == []
    assert len(db.manual_rows(owner)) == 3


# --------------------------------------------------------------------------- privacy


async def test_another_student_never_sees_it(
    client: AsyncClient,
    student: Student,
    other_student: Student,
    db: ManualDb,
    drains: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.matching import router as matching_router

    async def no_drain() -> None:
        return None

    monkeypatch.setattr(matching_router, "drain_priority", no_drain)
    owner, headers = student
    other, other_headers = other_student
    db.grant_pool(owner)  # even a pool-contributing Student's manual job stays private
    for who in (owner, other):
        db.set_profile(who, ["python", "docker"])
        db.set_preferences(who, ["Platform Intern"])
    body = (await _add(client, headers, FULL)).json()
    listing_id = body["listing_id"]
    await recompute(owner, priority=True)
    await recompute(other, priority=True)
    assert uuid.UUID(listing_id) in db.scores(owner)
    assert db.scores(other) == {}

    browse = await client.get(LISTINGS, headers=other_headers)
    assert listing_id not in [i["id"] for i in browse.json()["items"]]
    for q in ("Platform Intern", SECRET_WORD, "Example Labs"):
        found = await client.get(f"{LISTINGS}/search", params={"q": q}, headers=other_headers)
        assert listing_id not in [i["id"] for i in found.json()["items"]]
    assert (await client.get(f"{LISTINGS}/{listing_id}", headers=other_headers)).status_code == 404
    feed = await client.get("/api/v1/feed", headers=other_headers)
    assert feed.status_code == 200
    assert listing_id not in [i["id"] for i in feed.json()["items"]]
    matches = await client.get("/api/v1/matches", params={"ids": [listing_id]}, headers=other_headers)
    assert matches.json()["items"] == []
    match = await client.get(f"{LISTINGS}/{listing_id}/match", headers=other_headers)
    assert match.status_code == 404
    saved = await client.post(APPLICATIONS, json={"listing_id": listing_id}, headers=other_headers)
    assert saved.status_code == 404
    # Nor their Application.
    assert (
        await client.get(f"{APPLICATIONS}/{body['id']}", headers=other_headers)
    ).status_code == 404
    ((_, _, _, visible_to, _, _),) = db.manual_rows(owner)
    assert visible_to == owner


async def test_the_description_is_never_logged(
    client: AsyncClient,
    student: Student,
    db: ManualDb,
    drains: list[int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    resp = await _add(client, student[1], FULL)
    assert resp.status_code == 201
    # 4,100 code points: within the request schema's cap, over the service's limit.
    text = f"{SECRET_WORD} " + "x" * (4100 - len(SECRET_WORD) - 1)
    assert len(text) == 4100
    refused = await _add(client, student[1], {**FULL, "description": text})
    assert _error_loc(refused) == ["body", "description"]
    assert SECRET_WORD not in refused.text
    assert SECRET_WORD not in caplog.text
    assert all(SECRET_WORD not in str(r.__dict__) for r in caplog.records)


# --------------------------------------------------------------------------- delete


async def test_deleting_the_application_deletes_the_manual_listing(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    db.set_profile(owner, ["python"])
    body = (await _add(client, headers, FULL)).json()
    listing_id = uuid.UUID(body["listing_id"])
    await recompute(owner, priority=True)
    assert listing_id in db.scores(owner)
    resp = await client.delete(f"{APPLICATIONS}/{body['id']}", headers=headers)
    assert resp.status_code == 204
    assert not db.exists(listing_id)
    assert db.scores(owner) == {}
    assert db.application(body["id"]) is None
    # Added again after deleting: a new Listing and Application.
    again = await _add(client, headers, FULL)
    assert again.status_code == 201 and again.json()["id"] != body["id"]


async def test_deleting_a_pool_application_never_deletes_the_listing(
    client: AsyncClient, student: Student, db: ManualDb
) -> None:
    owner, headers = student
    pool = db.add("job-1")
    private = db.add("job-2", visibility_owner_id=owner)  # collected privately, not manual
    for listing in (pool, private):
        app = await save(client, headers, listing)
        assert app["is_manual"] is False and app["description"] is None
        resp = await client.delete(f"{APPLICATIONS}/{app['id']}", headers=headers)
        assert resp.status_code == 204
        assert db.exists(listing) and db.pin_count(listing) == 0


async def test_account_deletion_cascades(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    body = (await _add(client, headers, FULL)).json()
    db.execute("DELETE FROM app.accounts WHERE id = %s", (owner,))
    assert not db.exists(uuid.UUID(body["listing_id"]))
    assert db.application(body["id"]) is None


# --------------------------------------------------------------------------- delete a manual Listing


def _orphan(db: ManualDb, owner: uuid.UUID, job_id: str) -> uuid.UUID:
    """A manual Listing of ``owner`` that no Application holds."""
    return db.add(
        job_id, source="manual", url=f"https://jobs.example.com/{job_id}", visibility_owner_id=owner
    )


async def test_deleting_a_tracked_manual_listing_deletes_its_application(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    db.set_profile(owner, ["python"])
    body = (await _add(client, headers, FULL)).json()
    listing_id = uuid.UUID(body["listing_id"])
    await recompute(owner, priority=True)
    assert listing_id in db.scores(owner)
    resp = await client.delete(f"{LISTINGS}/{listing_id}", headers=headers)
    assert resp.status_code == 204, resp.text
    assert not db.exists(listing_id)
    assert db.application(body["id"]) is None
    assert db.history_rows(body["id"]) == []
    assert db.scores(owner) == {}
    again = await client.delete(f"{LISTINGS}/{listing_id}", headers=headers)
    assert again.status_code == 404
    assert (await client.get(f"{APPLICATIONS}/{body['id']}", headers=headers)).status_code == 404


async def test_deleting_an_untracked_manual_listing(
    client: AsyncClient, student: Student, db: ManualDb
) -> None:
    owner, headers = student
    orphan = _orphan(db, owner, "orphan-1")
    resp = await client.delete(f"{LISTINGS}/{orphan}", headers=headers)
    assert resp.status_code == 204, resp.text
    assert not db.exists(orphan)


async def test_only_my_own_manual_listing_can_be_deleted(
    client: AsyncClient,
    student: Student,
    other_student: Student,
    db: ManualDb,
    drains: list[int],
) -> None:
    owner, headers = student
    other, other_headers = other_student
    pool = db.add("job-1")
    private = db.add("job-2", visibility_owner_id=owner)  # collected privately, not manual
    theirs = (await _add(client, other_headers, FULL)).json()
    their_orphan = _orphan(db, other, "their-orphan")
    saved_pool = await save(client, headers, pool)
    for listing_id in (pool, private, uuid.UUID(theirs["listing_id"]), their_orphan, uuid.uuid4()):
        resp = await client.delete(f"{LISTINGS}/{listing_id}", headers=headers)
        assert resp.status_code == 404, resp.text
        assert resp.headers["content-type"].startswith(PROBLEM)
        assert resp.json()["detail"] == "No such Listing."
    for listing_id in (pool, private, uuid.UUID(theirs["listing_id"]), their_orphan):
        assert db.exists(listing_id)
    assert db.application(theirs["id"]) is not None
    assert db.application(saved_pool["id"]) is not None and db.pin_count(pool) == 1
    resp = await client.delete(f"{LISTINGS}/not-a-uuid", headers=headers)
    assert resp.status_code == 422


async def test_deleting_unused_manual_listings_keeps_tracked_ones_and_others(
    client: AsyncClient,
    student: Student,
    other_student: Student,
    db: ManualDb,
    drains: list[int],
) -> None:
    owner, headers = student
    other, _ = other_student
    tracked = (await _add(client, headers, FULL)).json()
    orphans = [_orphan(db, owner, f"orphan-{n}") for n in range(3)]
    expired = db.add(
        "orphan-expired",
        source="manual",
        url="https://jobs.example.com/orphan-expired",
        visibility_owner_id=owner,
        expired_days_ago=1,
    )
    their_orphan = _orphan(db, other, "their-orphan")
    pool = db.add("job-1")
    private = db.add("job-2", visibility_owner_id=owner)

    resp = await client.delete(f"{LISTINGS}/manual/unused", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deleted": 4}
    assert not any(db.exists(o) for o in [*orphans, expired])
    assert db.exists(uuid.UUID(tracked["listing_id"]))
    assert db.application(tracked["id"]) is not None
    for kept in (their_orphan, pool, private):
        assert db.exists(kept)
    again = await client.delete(f"{LISTINGS}/manual/unused", headers=headers)
    assert again.json() == {"deleted": 0}


async def test_an_unpinned_manual_listing_with_an_application_is_not_unused(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    """The pin is a hint; the Tracker's own rows decide."""
    owner, headers = student
    tracked = (await _add(client, headers, FULL)).json()
    db.execute("UPDATE app.listings SET pin_count = 0 WHERE id = %s", (tracked["listing_id"],))
    resp = await client.delete(f"{LISTINGS}/manual/unused", headers=headers)
    assert resp.json() == {"deleted": 0}
    assert db.exists(uuid.UUID(tracked["listing_id"]))


async def test_deleting_a_tracked_open_manual_listing_publishes_application_closed(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int], event_log: EventLog
) -> None:
    owner, headers = student
    body = (await _add(client, headers, FULL)).json()
    listing_id = uuid.UUID(body["listing_id"])
    assert db.pin_count(listing_id) == 1
    event_log.events.clear()
    resp = await client.delete(f"{LISTINGS}/{listing_id}", headers=headers)
    assert resp.status_code == 204, resp.text
    ((event, seen, in_tx),) = event_log.events
    assert type(event).__name__ == "ApplicationClosed"
    assert event.owner_id == owner and str(event.application_id) == body["id"]  # type: ignore[attr-defined]
    assert event.listing_id == listing_id  # type: ignore[attr-defined]
    assert seen == "saved" and in_tx  # published before the row is deleted
    assert not db.exists(listing_id) and db.application(body["id"]) is None

    # An Application already closed publishes nothing.
    closed = (await _add(client, headers, {**FULL, "url": "https://jobs.example.com/9"})).json()
    assert (await move(client, headers, closed["id"], "withdrawn")).status_code == 200
    event_log.events.clear()
    resp = await client.delete(f"{LISTINGS}/{closed['listing_id']}", headers=headers)
    assert resp.status_code == 204 and event_log.events == []


async def _wait_for_a_lock_wait(db: ManualDb) -> None:
    """Return once some backend of this database waits on a lock (or fail after ~5 s)."""
    for _ in range(100):
        waiting = db.execute(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )[0][0]
        if waiting:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("no session waited on a lock")


async def test_a_save_landing_during_the_delete_is_deleted_too(
    engine: AsyncEngine, student: Student, db: ManualDb
) -> None:
    """Tab B saves the untracked Listing (pins it, uncommitted) while tab A deletes it: A's
    ``DELETE ... pin_count = 0`` waits, then matches nothing, and A deletes B's Application
    through the Application path. No Application is left without its Listing."""
    owner, _ = student
    orphan = _orphan(db, owner, "orphan-race")
    async with AsyncSession(engine) as tab_b:
        view, created = await tracker_service.save_listing(tab_b, owner, orphan)
        assert created
        application_id = view.application.id

        async def tab_a() -> None:
            async with AsyncSession(engine) as session:
                await tracker_service.delete_manual_listing(session, owner, orphan)
                await session.commit()

        deleting = asyncio.create_task(tab_a())
        await _wait_for_a_lock_wait(db)
        assert not deleting.done()
        await tab_b.commit()
        await deleting
    assert not db.exists(orphan)
    assert db.application(application_id) is None
    assert db.count_applications(owner) == 0


async def test_a_pinned_listing_found_untracked_goes_through_the_application(
    client: AsyncClient,
    student: Student,
    db: ManualDb,
    drains: list[int],
    event_log: EventLog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first Application lookup misses (the save had not committed yet), the guarded
    delete then finds the Listing pinned: the Application is re-read and deleted with it."""
    owner, headers = student
    body = (await _add(client, headers, FULL)).json()
    listing_id = uuid.UUID(body["listing_id"])
    real = tracker_repo.get_by_listing
    calls: list[int] = []

    async def first_misses(*args, **kwargs):  # noqa: ANN202
        calls.append(1)
        return None if len(calls) == 1 else await real(*args, **kwargs)

    monkeypatch.setattr(tracker_repo, "get_by_listing", first_misses)
    event_log.events.clear()
    resp = await client.delete(f"{LISTINGS}/{listing_id}", headers=headers)
    assert resp.status_code == 204, resp.text
    assert len(calls) == 2
    assert event_log.kinds() == ["ApplicationClosed"]
    assert not db.exists(listing_id) and db.application(body["id"]) is None


async def test_an_application_deleted_meanwhile_is_a_listing_404(
    engine: AsyncEngine, student: Student, db: ManualDb, drains: list[int]
) -> None:
    """Tab B deletes the Application (and the Listing with it, uncommitted) while tab A
    deletes the Listing: A waits on the Application, then finds nothing: "No such Listing."."""
    owner, _ = student
    async with AsyncSession(engine) as session:
        view, _ = await tracker_service.save_listing(session, owner, _orphan(db, owner, "o-2"))
        application_id = view.application.id
        listing_id = view.application.listing_id
        await session.commit()
    assert listing_id is not None
    async with AsyncSession(engine) as tab_b:
        await tracker_service.delete_application(tab_b, owner, application_id)

        async def tab_a() -> str:
            async with AsyncSession(engine) as session:
                try:
                    await tracker_service.delete_manual_listing(session, owner, listing_id)
                except NotFoundError as exc:
                    return exc.detail
                return "deleted"

        deleting = asyncio.create_task(tab_a())
        await _wait_for_a_lock_wait(db)
        await tab_b.commit()
        assert await deleting == "No such Listing."
    assert not db.exists(listing_id) and db.application(application_id) is None


async def test_deleting_manual_listings_signed_out_is_401(
    client: AsyncClient, student: Student, db: ManualDb
) -> None:
    owner, _ = student
    orphan = _orphan(db, owner, "orphan-1")
    assert (await client.delete(f"{LISTINGS}/{orphan}")).status_code == 401
    assert (await client.delete(f"{LISTINGS}/manual/unused")).status_code == 401
    assert db.exists(orphan)


# --------------------------------------------------------------------------- list my manual Listings


async def test_listing_my_manual_listings(
    client: AsyncClient,
    student: Student,
    other_student: Student,
    db: ManualDb,
    drains: list[int],
) -> None:
    owner, headers = student
    other, _ = other_student
    tracked = (await _add(client, headers, FULL)).json()
    orphan = db.add(
        "orphan-1",
        source="manual",
        url="https://jobs.example.com/orphan-1",
        visibility_owner_id=owner,
        seen_days_ago=1,
    )
    expired = db.add(
        "orphan-expired",
        source="manual",
        url="https://jobs.example.com/orphan-expired",
        visibility_owner_id=owner,
        seen_days_ago=2,
        expired_days_ago=1,
    )
    _orphan(db, other, "their-orphan")
    db.add("job-1")
    db.add("job-2", visibility_owner_id=owner)  # collected privately, not manual

    resp = await client.get(f"{LISTINGS}/manual", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["next_cursor"] is None
    assert [i["id"] for i in body["items"]] == [tracked["listing_id"], str(orphan)]
    first = body["items"][0]
    assert first["tracked"] is True and first["expired"] is False
    assert first["source"] == "manual"
    assert first["title"] == "Platform Intern" and first["company"] == "Example Labs"
    assert first["url"] == FULL["url"]
    assert "description" not in first
    assert body["items"][1]["tracked"] is False

    everything = await client.get(
        f"{LISTINGS}/manual", params={"include_expired": "true"}, headers=headers
    )
    items = everything.json()["items"]
    assert [i["id"] for i in items] == [tracked["listing_id"], str(orphan), str(expired)]
    assert items[2]["expired"] is True and items[2]["tracked"] is False

    # Paged, newest first.
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, object] = {"include_expired": "true", "limit": 1}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get(f"{LISTINGS}/manual", params=params, headers=headers)).json()
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [i["id"] for i in items]
    bad = await client.get(f"{LISTINGS}/manual", params={"cursor": "nope"}, headers=headers)
    assert bad.status_code == 422
    assert (await client.get(f"{LISTINGS}/manual")).status_code == 401


# --------------------------------------------------------------------------- auth, schema


async def test_signed_out_is_401(client: AsyncClient, db: ManualDb) -> None:
    resp = await client.post(MANUAL, json=FULL)
    assert resp.status_code == 401
    assert db.manual_count() == 0


def test_pool_listings_cannot_hold_a_description_or_lack_a_url(db: ManualDb) -> None:
    listing = db.add("job-1")
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "UPDATE app.listings SET private_description = 'x' WHERE id = %s", (listing,)
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute("UPDATE app.listings SET url = NULL WHERE id = %s", (listing,))
    manual = db.add("manual-1", source="manual")
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "UPDATE app.listings SET private_description = repeat('x', 4001) WHERE id = %s",
            (manual,),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute("UPDATE app.listings SET url = 'ftp://x' WHERE id = %s", (manual,))
    db.execute("UPDATE app.listings SET url = NULL WHERE id = %s", (manual,))


def test_only_a_manual_draft_may_leave_out_the_url() -> None:
    with pytest.raises(ValidationError):
        ListingDraft(source="linkedin", source_job_id="job-1", title="Backend Intern")
    draft = ListingDraft(source="manual", source_job_id="m-1", title="Backend Intern")
    assert draft.url is None


# --------------------------------------------------------------------------- the cap (Story 4.4)

LIMIT_MESSAGE = "You've reached the limit of 200 added jobs. Delete some to add more."


def _seed_manual(
    db: ManualDb, owner: uuid.UUID, n: int, *, tracked: bool = True, prefix: str = "cap"
) -> None:
    """``n`` manual Listings for ``owner``, written straight to the table. ``tracked`` ones
    are pinned (as an Application pins its Listing); the others are orphans."""
    db.execute(
        "INSERT INTO app.listings (id, source, source_job_id, url, title, company, "
        "vocab_version, search_doc, visibility_owner_id, collected_by, pin_count) "
        "SELECT gen_random_uuid(), 'manual', %s || '-' || %s || '-' || g, "
        "'https://jobs.example.com/' || %s || '/' || g, 'Seeded Job', 'Example Labs', 'v1', "
        "to_tsvector('english', 'x'), %s, %s, %s FROM generate_series(1, %s) AS g",
        (prefix, str(owner), prefix, owner, owner, 1 if tracked else 0, n),
    )


def test_default_cap_is_200(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings

    monkeypatch.delenv("MANUAL_LISTINGS_MAX", raising=False)
    assert Settings(_env_file=None).manual_listings_max == 200
    with pytest.raises(ValidationError):
        Settings(_env_file=None, manual_listings_max=0)


async def test_the_201st_added_job_is_refused_but_a_repeat_link_is_not(
    client: AsyncClient,
    student: Student,
    other_student: Student,
    db: ManualDb,
    drains: list[int],
) -> None:
    owner, headers = student
    _seed_manual(db, owner, 199)
    # The 200th is accepted.
    first = await _add(client, headers, FULL)
    assert first.status_code == 201, first.text
    assert len(db.manual_rows(owner)) == 200

    # The 201st is a 422 with the limit message, and nothing is written.
    resp = await _add(client, headers, {"url": "https://jobs.example.com/new", "title": "New"})
    assert resp.status_code == 422, resp.text
    assert resp.headers["content-type"].startswith(PROBLEM)
    assert resp.json()["errors"] == [{"loc": ["body"], "msg": LIMIT_MESSAGE}]
    assert len(db.manual_rows(owner)) == 200
    # Title only (no link to reuse) is refused too.
    resp = await _add(client, headers, {"title": "Another"})
    assert resp.status_code == 422

    # Adding a link already added returns its Application unchanged (200).
    again = await _add(client, headers, FULL)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]

    # The cap is per Student.
    other, other_headers = other_student
    assert (await _add(client, other_headers, FULL)).status_code == 201
    assert len(db.manual_rows(other)) == 1


async def test_deleting_one_makes_room(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    _seed_manual(db, owner, 199)
    added = (await _add(client, headers, FULL)).json()
    assert (await _add(client, headers, {"title": "Over"})).status_code == 422
    before = len(db.manual_rows(owner))
    deleted = await client.delete(f"{APPLICATIONS}/{added['id']}", headers=headers)
    assert deleted.status_code == 204, deleted.text
    assert len(db.manual_rows(owner)) == before - 1  # its manual Listing went with it
    assert (await _add(client, headers, {"title": "Fits"})).status_code == 201


async def test_orphan_manual_listings_do_not_count(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    owner, headers = student
    _seed_manual(db, owner, 199)
    _seed_manual(db, owner, 5, tracked=False, prefix="orphan")
    resp = await _add(client, headers, {"title": "The 200th tracked"})
    assert resp.status_code == 201, resp.text
    assert (await _add(client, headers, {"title": "Over"})).status_code == 422


async def test_at_the_cap_re_adding_an_orphans_link_succeeds(
    client: AsyncClient, student: Student, db: ManualDb, drains: list[int]
) -> None:
    """A link whose manual Listing lost its Application is re-added even at the cap; the
    next re-add returns that Application (the tracked Listing is found first)."""
    owner, headers = student
    _seed_manual(db, owner, 200)
    _seed_manual(db, owner, 1, tracked=False, prefix="orphan")
    link = {"url": "https://jobs.example.com/orphan/1", "title": "Orphan Job"}
    first = await _add(client, headers, link)
    assert first.status_code == 201, first.text
    again = await _add(client, headers, link)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]
    assert (await _add(client, headers, {"title": "Over"})).status_code == 422


async def test_a_smaller_configured_cap_is_named_in_the_message(
    client: AsyncClient,
    student: Student,
    db: ManualDb,
    drains: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("MANUAL_LISTINGS_MAX", "2")
    get_settings.cache_clear()
    try:
        _, headers = student
        assert (await _add(client, headers, {"title": "One"})).status_code == 201
        assert (await _add(client, headers, {"title": "Two"})).status_code == 201
        resp = await _add(client, headers, {"title": "Three"})
        assert resp.status_code == 422
        assert resp.json()["errors"][0]["msg"] == (
            "You've reached the limit of 2 added jobs. Delete some to add more."
        )
    finally:
        monkeypatch.delenv("MANUAL_LISTINGS_MAX")
        get_settings.cache_clear()
