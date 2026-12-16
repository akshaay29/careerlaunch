"""Personal sources (spec-personal-sources) against the test database: the toggles API, the
sweep, a Naukri run on the Student's own key (private ingest, relevance, no contact data),
the below-minimum refusal and its rest, the monthly cap, the shared Unstop read and
isolation between Students. Apify is the in-memory fake throughout."""

import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from alembic import command
from httpx import AsyncClient

from app.adapters.apify import ApifyNaukriSource, ApifyWellfoundSource
from app.adapters.apify.personal_sources import NAUKRI_ACTOR
from app.core.clock import utcnow
from app.main import create_app
from app.modules.listings import collection, personal, tasks
from app.ports import provider_runner as provider_runner_port
from app.ports import source_adapter as source_adapter_port
from app.ports.job_board import Posting, install_job_board_client
from app.ports.provider_runner import ProviderChargeBelowMinimum, RunState
from tests.conftest import AccountFactory, TokenFactory, alembic_config
from tests.fakes.job_board import FakeJobBoardClient, posting
from tests.fakes.provider_runner import FakeProviderRunner
from tests.listing_fixtures import ListingDb, listing_db  # noqa: F401 (fixture)
from tests.provider_run_fixtures import (  # noqa: F401 (fixtures)
    RunsDb,
    connect,
    insert_run,
    make_student,
    master_key,
    runner,
    runs_db,
)

pytestmark = pytest.mark.usefixtures("clean_jobs", "listing_db", "personal_mappings")

URL = "/api/v1/personal-sources"
FAKE_EMAIL = "hr.desk@example.test"
FAKE_PHONE = "9000000002"


@pytest.fixture
def personal_mappings() -> Any:
    saved = dict(source_adapter_port._personal_sources)
    source_adapter_port.install_personal_source(ApifyNaukriSource())
    source_adapter_port.install_personal_source(ApifyWellfoundSource())
    yield
    source_adapter_port._personal_sources.clear()
    source_adapter_port._personal_sources.update(saved)


@pytest.fixture
def app(runner: FakeProviderRunner):
    saved = provider_runner_port._installed
    yield create_app(provider_runner=runner)
    provider_runner_port._installed = saved


def _headers(accounts: AccountFactory, tokens: TokenFactory, owner: uuid.UUID) -> dict:
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return tokens.headers(tokens.token(owner, email))


def _turn_on(db: RunsDb, owner: uuid.UUID, source: str) -> None:
    db.execute(
        "INSERT INTO app.personal_sources (owner_id, source, enabled) VALUES (%s, %s, true) "
        "ON CONFLICT (owner_id, source) DO UPDATE SET enabled = true",
        (owner, source),
    )


def naukri_item(n: int, **overrides: Any) -> dict[str, Any]:
    """An item shaped like blackfalcondata/naukri-jobs-feed's output (fetchDetails false),
    with synthetic contact data that must never be stored."""
    item: dict[str, Any] = {
        "jobId": f"16122600{n:04d}",
        "title": f"Backend Developer Fresher {n}",
        "companyName": "Acme Software",
        "experienceText": "0-1 Yrs",
        "minimumExperience": 0,
        "maximumExperience": 1,
        "salary": "3-5 Lacs PA",
        "location": "Bengaluru",
        "locations": [{"label": "Bengaluru"}],
        "createdDate": "2026-12-15T09:46:43.154Z",
        "portalUrl": f"https://www.naukri.com/job-listings-backend-developer-16122600{n:04d}",
        "companyApplyUrl": None,
        "applyRedirectUrl": None,
        "descriptionSnippet": f"Python and SQL. Mail {FAKE_EMAIL} or call {FAKE_PHONE}.",
        "consultant": False,
        "isRepost": False,
        "repostOfId": None,
        "contactName": "Someone Private",
        "contactEmail": FAKE_EMAIL,
        "contactPhone": FAKE_PHONE,
        "extractedEmails": [FAKE_EMAIL],
        "extractedPhones": [FAKE_PHONE],
        "recruiterName": "Someone Private",
    }
    item.update(overrides)
    return item


async def _naukri_run(
    db: RunsDb, runner: FakeProviderRunner, owner: uuid.UUID, items: list[dict[str, Any]]
) -> uuid.UUID:
    """Turn Naukri on, collect, and poll the run to success with ``items``."""
    _turn_on(db, owner, "naukri")
    await tasks.collect_naukri(owner_id=owner)
    (row,) = [r for r in db.runs(owner) if r["purpose"] == "naukri"]
    dataset = f"ds-{row['id']}"
    runner.queue(RunState("SUCCEEDED", 0.012, dataset))
    runner.datasets[dataset] = items
    await tasks.poll_provider_run(provider_run_id=row["id"])
    return row["id"]


def _private(db: RunsDb, owner: uuid.UUID, source: str) -> list[dict[str, Any]]:
    with connect(db.url) as conn:
        cur = conn.execute(
            "SELECT * FROM app.listings WHERE visibility_owner_id = %s AND source = %s "
            "AND expired_at IS NULL ORDER BY source_job_id",
            (owner, source),
        )
        cols = [c.name for c in cur.description or ()]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


# --------------------------------------------------------------------------- toggles


async def test_every_source_starts_off(
    client: AsyncClient, accounts: AccountFactory, tokens: TokenFactory, runs_db: RunsDb
) -> None:
    owner = await make_student(accounts, runs_db)
    res = await client.get(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 200, res.text
    sources = {s["source"]: s for s in res.json()["sources"]}
    assert set(sources) == {"naukri", "wellfound", "unstop"}
    assert not any(s["enabled"] for s in sources.values())
    assert sources["naukri"]["paid"] and sources["wellfound"]["paid"]
    assert not sources["unstop"]["paid"] and sources["unstop"]["estimated_monthly_usd"] == 0
    assert 0 < sources["naukri"]["estimated_monthly_usd"] < 4


@pytest.mark.parametrize("case", ["no_key", "no_consent"])
async def test_a_paid_source_needs_a_key_and_consent(
    case: str,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
) -> None:
    owner = await make_student(
        accounts, runs_db, key=case != "no_key", provider_runs=case != "no_consent"
    )
    headers = _headers(accounts, tokens, owner)
    res = await client.put(f"{URL}/naukri", json={"enabled": True}, headers=headers)
    assert res.status_code == 409, res.text
    assert res.json()["reason"] == case
    assert runs_db.execute(
        "SELECT count(*) FROM app.personal_sources WHERE owner_id = %s", (owner,)
    ) == [(0,)]
    # Unstop is free: no key needed.
    res = await client.put(f"{URL}/unstop", json={"enabled": True}, headers=headers)
    assert res.status_code == 200 and res.json()["enabled"] is True


async def test_turning_a_source_on_and_off(
    client: AsyncClient, accounts: AccountFactory, tokens: TokenFactory, runs_db: RunsDb
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    res = await client.put(f"{URL}/wellfound", json={"enabled": True}, headers=headers)
    assert res.status_code == 200 and res.json()["enabled"] is True
    listed = (await client.get(URL, headers=headers)).json()["sources"]
    assert [s["source"] for s in listed if s["enabled"]] == ["wellfound"]
    res = await client.put(f"{URL}/wellfound", json={"enabled": False}, headers=headers)
    assert res.status_code == 200 and res.json()["enabled"] is False
    bad = await client.put(f"{URL}/linkedin", json={"enabled": True}, headers=headers)
    assert bad.status_code == 422


# --------------------------------------------------------------------------- sweep


async def test_the_sweep_enqueues_one_collection_per_slot(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    on = await make_student(accounts, runs_db)
    off = await make_student(accounts, runs_db)
    _turn_on(runs_db, on, "naukri")
    now = utcnow()
    await personal.sweep(now)
    await personal.sweep(now)
    keys = [k for k, _, _ in runs_db.outbox(tasks.COLLECT_NAUKRI)]
    assert keys == [personal.job_key("naukri", on, now)]
    assert all(str(off) not in k for k in keys)
    assert runs_db.outbox(tasks.COLLECT_WELLFOUND) == []
    assert runs_db.outbox(tasks.COLLECT_UNSTOP) == []


# --------------------------------------------------------------------------- Naukri run


async def test_a_naukri_run_brings_private_listings_without_contact_data(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    other = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    # Distinct jobs (the same company and title would be one job, deduped).
    items = [
        naukri_item(1),
        naukri_item(2, title="Python Developer Trainee", companyName="Beta Labs"),
        naukri_item(3, title="Senior Staff Backend Engineer", minimumExperience=8,
                    maximumExperience=12),
        naukri_item(4, title="Field Sales Executive"),
    ]
    run_id = await _naukri_run(runs_db, runner, owner, items)

    (call,) = runner.started
    assert call.actor == NAUKRI_ACTOR and call.max_charge_usd <= 0.05
    assert call.run_input["searchQueries"] == ["Backend Developer"]
    assert call.run_input["fetchDetails"] is False
    run = runs_db.run(run_id)
    assert run["status"] == "succeeded" and run["run_key"].startswith(f"naukri:{owner}:")

    rows = _private(runs_db, owner, "naukri")
    assert len(rows) == 2
    for row in rows:
        assert row["source_job_id"].startswith(f"{owner.hex}:")
        assert row["visibility_owner_id"] == owner
        assert row["salary"] == "3-5 Lacs PA"
        assert len(row["description"] or "") <= 500
        flat = repr(row)
        assert FAKE_EMAIL not in flat and FAKE_PHONE not in flat
        assert "Someone Private" not in flat
    assert runs_db.execute(
        "SELECT count(*) FROM app.listings WHERE source = 'naukri' AND visibility_owner_id IS NULL"
    ) == [(0,)]

    # The owner sees them; another Student cannot list, search or open them.
    mine = _headers(accounts, tokens, owner)
    theirs = _headers(accounts, tokens, other)
    feed = (await client.get("/api/v1/listings", headers=mine)).json()["items"]
    assert {i["id"] for i in feed} >= {str(r["id"]) for r in rows}
    assert any(i["salary"] == "3-5 Lacs PA" for i in feed)
    other_feed = (await client.get("/api/v1/listings", headers=theirs)).json()["items"]
    assert not {i["id"] for i in other_feed} & {str(r["id"]) for r in rows}
    found = await client.get(
        "/api/v1/listings/search", params={"q": "Backend Developer Fresher"}, headers=theirs
    )
    assert found.status_code == 200 and found.json()["items"] == []
    for row in rows:
        res = await client.get(f"/api/v1/listings/{row['id']}", headers=theirs)
        assert res.status_code == 404


async def test_two_students_get_separate_private_rows(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    a = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    b = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _naukri_run(runs_db, runner, a, [naukri_item(1)])
    await _naukri_run(runs_db, runner, b, [naukri_item(1)])
    (row_a,) = _private(runs_db, a, "naukri")
    (row_b,) = _private(runs_db, b, "naukri")
    assert row_a["id"] != row_b["id"]


async def test_turning_naukri_off_expires_its_listings(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _naukri_run(
        runs_db,
        runner,
        owner,
        [naukri_item(1), naukri_item(2, title="Python Developer Trainee", companyName="Beta Labs")],
    )
    assert len(_private(runs_db, owner, "naukri")) == 2
    headers = _headers(accounts, tokens, owner)
    res = await client.put(f"{URL}/naukri", json={"enabled": False}, headers=headers)
    assert res.status_code == 200, res.text
    assert _private(runs_db, owner, "naukri") == []
    # Off: the next collection is skipped without a run.
    await tasks.collect_naukri(owner_id=owner)
    assert len([r for r in runs_db.runs(owner) if r["purpose"] == "naukri"]) == 1


async def test_a_cap_below_the_actor_minimum_fails_the_run_and_rests_the_source(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    _turn_on(runs_db, owner, "naukri")
    runner.start_error = ProviderChargeBelowMinimum("below", minimum_usd=0.5)
    await tasks.collect_naukri(owner_id=owner)
    (row,) = runs_db.runs(owner)
    assert row["status"] == "failed" and row["error_kind"] == "charge_below_minimum"
    assert len(runner.started) == 1
    # The next slots skip this Student for a week: no retry storm.
    later = utcnow() + timedelta(hours=13)
    counts = await personal.sweep(later)
    assert counts.get("naukri_resting") == 1 and "naukri" not in counts
    assert runs_db.outbox(tasks.COLLECT_NAUKRI) == []


async def test_the_monthly_cap_refuses_a_personal_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    runs_db.execute(
        "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) VALUES (%s, 0.25, 0.25)",
        (owner,),
    )
    insert_run(runs_db, owner, "succeeded", cost="0.24")
    _turn_on(runs_db, owner, "naukri")
    await tasks.collect_naukri(owner_id=owner)
    assert runner.started == []
    (row,) = [r for r in runs_db.runs(owner) if r["purpose"] == "naukri"]
    assert row["status"] == "refused" and row["error_kind"] == "monthly_cap"


async def test_a_personal_run_does_not_block_refresh_now(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    _turn_on(runs_db, owner, "naukri")
    await tasks.collect_naukri(owner_id=owner)
    assert runs_db.runs(owner)[0]["status"] == "running"
    res = await client.post("/api/v1/listings/refresh", headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text


# --------------------------------------------------------------------------- Unstop


def _unstop_posting(job_id: str, title: str, *, fresher: bool, deadline: date) -> Posting:
    base = posting("unstop", job_id, title, entry_level=fresher)
    return Posting(
        draft=base.draft.model_copy(update={"deadline": deadline}),
        remote=False,
        entry_level=fresher,
    )


async def test_one_unstop_read_serves_every_student_who_turned_it_on(
    accounts: AccountFactory, runs_db: RunsDb
) -> None:
    a = await make_student(accounts, runs_db, key=False, provider_runs=False)
    b = await make_student(accounts, runs_db, key=False, provider_runs=False)
    off = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, a, "unstop")
    _turn_on(runs_db, b, "unstop")
    closes = date.today() + timedelta(days=10)
    fake = FakeJobBoardClient(
        unstop=[
            _unstop_posting("101", "Software Engineer Intern", fresher=True, deadline=closes),
            _unstop_posting("102", "Software Engineer", fresher=False, deadline=closes),
            _unstop_posting("103", "Marketing Intern", fresher=True, deadline=closes),
        ]
    )
    install_job_board_client(fake)
    try:
        result = await collection.collect_unstop()
    finally:
        install_job_board_client(None)
    assert result is not None and result.ok
    assert fake.unstop_calls == 1
    for owner in (a, b):
        (row,) = _private(runs_db, owner, "unstop")
        assert row["title"] == "Software Engineer Intern"
        assert row["deadline"] == closes
        assert row["source_job_id"] == f"{owner.hex}:101"
    assert _private(runs_db, off, "unstop") == []
    # A second read in the same slot is skipped.
    install_job_board_client(fake)
    try:
        assert await collection.collect_unstop() is None
    finally:
        install_job_board_client(None)
    assert fake.unstop_calls == 1


# --------------------------------------------------------------------------- migration


def test_migration_0027_round_trip(runs_db: RunsDb) -> None:
    cfg = alembic_config()
    command.downgrade(cfg, "0026_fresher_polish")
    try:
        assert runs_db.execute("SELECT to_regclass('app.personal_sources')") == [(None,)]
        assert runs_db.execute(
            "SELECT count(*) FROM app.sources WHERE id IN ('naukri', 'wellfound', 'unstop')"
        ) == [(0,)]
    finally:
        command.upgrade(cfg, "head")
    assert runs_db.execute(
        "SELECT id, enabled FROM app.sources WHERE id IN ('naukri', 'wellfound', 'unstop') "
        "ORDER BY id"
    ) == [("naukri", True), ("unstop", True), ("wellfound", True)]
    assert runs_db.execute(
        "SELECT \"interval\" FROM app.schedules WHERE kind = %s AND owner_id IS NULL",
        (tasks.PERSONAL_SOURCES_SWEEP,),
    ) == [(timedelta(hours=1),)]
