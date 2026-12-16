"""Personal sources (spec-personal-sources) against the test database: the toggles API, the
sweep (slots, starvation, gate refusals, the below-minimum rest), Naukri and Wellfound runs on
the Student's own key (private ingest, relevance, no contact data), expiry (unseen, toggle
off, the absolute window), the shared Unstop read (extra reads, failures, partial reads,
rotation), isolation between Students and migration 0027. Apify is the in-memory fake."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pytest
from alembic import command
from httpx import AsyncClient

from app.adapters.apify import ApifyIndeedSource, ApifyNaukriSource, ApifyWellfoundSource
from app.adapters.apify.personal_sources import NAUKRI_ACTOR, WELLFOUND_ACTOR
from app.core.clock import utcnow
from app.core.db import dispose_engine, get_sessionmaker
from app.main import create_app
from app.modules.listings import collection, personal, service, tasks
from app.ports import provider_runner as provider_runner_port
from app.ports import source_adapter as source_adapter_port
from app.ports.job_board import BoardFetchError, BoardPage, Posting, install_job_board_client
from app.ports.provider_runner import ProviderChargeBelowMinimum, RunState
from tests.conftest import AccountFactory, TokenFactory, alembic_config
from tests.fakes.job_board import FakeJobBoardClient, posting
from tests.fakes.provider_runner import FakeProviderRunner
from tests.listing_fixtures import ListingDb, draft, listing_db  # noqa: F401 (fixture)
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
COMPANIES = ("Acme Software", "Beta Labs", "Gamma Systems", "Delta Works", "Omega Tech")
FAKE_RUNS = iter(range(1, 100_000))


@pytest.fixture
def personal_mappings() -> Any:
    saved = dict(source_adapter_port._personal_sources)
    source_adapter_port.install_personal_source(ApifyNaukriSource())
    source_adapter_port.install_personal_source(ApifyWellfoundSource())
    source_adapter_port.install_personal_source(ApifyIndeedSource())
    yield
    source_adapter_port._personal_sources.clear()
    source_adapter_port._personal_sources.update(saved)


@pytest.fixture
def app(runner: FakeProviderRunner):
    saved = provider_runner_port._installed
    yield create_app(provider_runner=runner)
    provider_runner_port._installed = saved


@pytest.fixture
def board() -> Any:
    """Install a FakeJobBoardClient (``board.fake``) for the Unstop tests."""

    class Holder:
        fake = FakeJobBoardClient()

        def set(self, fake: FakeJobBoardClient) -> FakeJobBoardClient:
            self.fake = fake
            install_job_board_client(fake)
            return fake

    holder = Holder()
    install_job_board_client(holder.fake)
    yield holder
    install_job_board_client(None)


# --------------------------------------------------------------------------- helpers


def _headers(accounts: AccountFactory, tokens: TokenFactory, owner: uuid.UUID) -> dict:
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return tokens.headers(tokens.token(owner, email))


def _turn_on(db: RunsDb, owner: uuid.UUID, source: str) -> None:
    db.execute(
        "INSERT INTO app.personal_sources (owner_id, source, enabled) VALUES (%s, %s, true) "
        "ON CONFLICT (owner_id, source) DO UPDATE SET enabled = true",
        (owner, source),
    )


def _turn_off(db: RunsDb, owner: uuid.UUID, source: str) -> None:
    db.execute(
        "UPDATE app.personal_sources SET enabled = false WHERE owner_id = %s AND source = %s",
        (owner, source),
    )


def _days_ago(days: float) -> str:
    """A posting date a little way back (the age-based expiry rule must never depend on the
    day the suite runs)."""
    return (utcnow() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def naukri_item(n: int, **overrides: Any) -> dict[str, Any]:
    """An item shaped like blackfalcondata/naukri-jobs-feed's output (fetchDetails false),
    with synthetic contact data that must never be stored."""
    item: dict[str, Any] = {
        "jobId": f"16122600{n:04d}",
        "title": "Backend Developer Fresher",
        "companyName": COMPANIES[n % len(COMPANIES)],
        "experienceText": "0-1 Yrs",
        "minimumExperience": 0,
        "maximumExperience": 1,
        "salary": "3-5 Lacs PA",
        "location": "Bengaluru",
        "locations": [{"label": "Bengaluru"}],
        "createdDate": _days_ago(1),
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


def wellfound_item(n: int, **overrides: Any) -> dict[str, Any]:
    """An item shaped like blackfalcondata/wellfound-scraper's output, with synthetic contact
    data that must never be stored."""
    item: dict[str, Any] = {
        "id": f"49800{n:02d}",
        "title": "Backend Developer",
        "companyName": COMPANIES[n % len(COMPANIES)],
        "locationNames": ["Bengaluru"],
        "remote": False,
        "portalUrl": f"https://wellfound.com/jobs/49800{n:02d}-backend-developer",
        "description": f"**Python** and SQL. Mail {FAKE_EMAIL} or call {FAKE_PHONE}.",
        "yearsExperienceMin": 0,
        "yearsExperienceMax": 1,
        "compensation": "₹4L – ₹8L",
        "postedAt": _days_ago(2),
        "jobType": "full-time",
        "companyEmails": [FAKE_EMAIL],
        "extractedEmails": [FAKE_EMAIL],
        "recruiterName": "Someone Private",
    }
    item.update(overrides)
    return item


@dataclass(frozen=True)
class Paid:
    source: str
    task: Callable[..., Awaitable[None]]
    item: Callable[..., dict[str, Any]]
    actor: str
    max_charge: float
    max_items: int
    salary: str


NAUKRI = Paid("naukri", tasks.collect_naukri, naukri_item, NAUKRI_ACTOR, 0.05, 100, "3-5 Lacs PA")
WELLFOUND = Paid(
    "wellfound", tasks.collect_wellfound, wellfound_item, WELLFOUND_ACTOR, 0.06, 30, "₹4L – ₹8L"
)
PAID = {"naukri": NAUKRI, "wellfound": WELLFOUND}
BOTH = pytest.mark.parametrize("paid", [NAUKRI, WELLFOUND], ids=["naukri", "wellfound"])


def _latest_run(db: RunsDb, owner: uuid.UUID, source: str) -> dict[str, Any]:
    return [r for r in db.runs(owner) if r["purpose"] == source][-1]


async def _collect(
    db: RunsDb,
    runner: FakeProviderRunner,
    owner: uuid.UUID,
    source: str,
    items: list[dict[str, Any]],
    *,
    states: tuple[str, ...] = ("SUCCEEDED",),
) -> uuid.UUID:
    """Turn ``source`` on, run its collection job and poll the run through ``states``."""
    _turn_on(db, owner, source)
    before = len(runner.started)
    await PAID[source].task(owner_id=owner)
    row = _latest_run(db, owner, source)
    if len(runner.started) == before:
        return row["id"]
    dataset = f"ds-{row['id']}"
    runner.datasets[dataset] = items
    runner.states.clear()
    runner.queue(
        *(RunState(s, 0.012, dataset if s == "SUCCEEDED" else None) for s in states)
    )
    for _ in states:
        if db.run(row["id"])["status"] != "running":
            break
        await tasks.poll_provider_run(provider_run_id=row["id"])
    return row["id"]


def _rows(
    db: RunsDb, owner: uuid.UUID, source: str, *, expired: bool | None = False
) -> list[dict[str, Any]]:
    """The owner's private Listings of ``source`` (unexpired by default; None: all)."""
    where = {False: "AND expired_at IS NULL", True: "AND expired_at IS NOT NULL", None: ""}
    with connect(db.url) as conn:
        cur = conn.execute(
            "SELECT * FROM app.listings WHERE visibility_owner_id = %s AND source = %s "
            f"{where[expired]} ORDER BY source_job_id",
            (owner, source),
        )
        cols = [c.name for c in cur.description or ()]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _insert_run(
    db: RunsDb,
    owner: uuid.UUID,
    purpose: str,
    status: str,
    *,
    error_kind: str | None = None,
    hours_ago: float = 24,
    run_key: str | None = None,
) -> uuid.UUID:
    run_id = uuid.uuid7()
    apify = f"fakerun{next(FAKE_RUNS):05d}" if status in ("running", "succeeded") else None
    db.execute(
        "INSERT INTO app.provider_runs (id, owner_id, purpose, run_key, actor, status, "
        "apify_run_id, params, max_items, max_charge_usd, estimated_cost_usd, cost_usd, "
        "error_kind, created_at, finished_at) VALUES (%s, %s, %s, %s, %s, %s, %s, "
        "'{\"role_titles\": [\"Backend Developer\"]}'::jsonb, 30, 0.05, 0.02, %s, %s, "
        "now() - make_interval(secs => %s), "
        "CASE WHEN %s IN ('succeeded', 'failed') "
        "THEN now() - make_interval(secs => %s) END)",
        (
            run_id,
            owner,
            purpose,
            run_key or f"test:{run_id}",
            NAUKRI_ACTOR if purpose == "naukri" else WELLFOUND_ACTOR,
            status,
            apify,
            "0.01" if status == "succeeded" else None,
            error_kind,
            hours_ago * 3600,
            status,
            hours_ago * 3600 - 60,
        ),
    )
    return run_id


def _free_slot(db: RunsDb, owner: uuid.UUID) -> None:
    """Move the owner's personal runs 13 hours back under other keys (the next collection
    is a new slot past the cooldown)."""
    db.execute(
        "UPDATE app.provider_runs SET run_key = split_part(run_key, ':old:', 1) || ':old:' || id::text, "
        "created_at = created_at - interval '13 hours', "
        "finished_at = finished_at - interval '13 hours' "
        "WHERE owner_id = %s AND purpose <> 'jobs'",
        (owner,),
    )


def _clear_outbox(db: RunsDb) -> None:
    db.execute("DELETE FROM app.job_outbox")


def _pin(db: RunsDb, listing_id: uuid.UUID, pins: int = 1) -> None:
    db.execute("UPDATE app.listings SET pin_count = %s WHERE id = %s", (pins, listing_id))


def _outbox_owners(db: RunsDb, task: str) -> list[str]:
    return [args["owner_id"] for _, _, args in db.outbox(task)]


# --------------------------------------------------------------------------- toggles


async def test_every_source_starts_off(
    client: AsyncClient, accounts: AccountFactory, tokens: TokenFactory, runs_db: RunsDb
) -> None:
    owner = await make_student(accounts, runs_db)
    res = await client.get(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 200, res.text
    sources = {s["source"]: s for s in res.json()["sources"]}
    assert set(sources) == {"naukri", "wellfound", "indeed", "unstop"}
    assert not any(s["enabled"] for s in sources.values())
    assert sources["naukri"]["paid"] and sources["wellfound"]["paid"]
    assert sources["indeed"]["paid"] and sources["indeed"]["incremental"]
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
    other = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    res = await client.put(f"{URL}/wellfound", json={"enabled": True}, headers=headers)
    assert res.status_code == 200 and res.json()["enabled"] is True
    listed = (await client.get(URL, headers=headers)).json()["sources"]
    assert [s["source"] for s in listed if s["enabled"]] == ["wellfound"]
    # A's toggle is A's only.
    theirs = (await client.get(URL, headers=_headers(accounts, tokens, other))).json()
    assert not any(s["enabled"] for s in theirs["sources"])
    res = await client.put(f"{URL}/wellfound", json={"enabled": False}, headers=headers)
    assert res.status_code == 200 and res.json()["enabled"] is False
    bad = await client.put(f"{URL}/linkedin", json={"enabled": True}, headers=headers)
    assert bad.status_code == 422


# --------------------------------------------------------------------------- sweep


async def test_ac1_the_sweep_starts_one_capped_naukri_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    _turn_on(runs_db, owner, "naukri")
    now = utcnow()
    assert (await personal.sweep(now)).get("naukri") == 1
    ((key, _, args),) = runs_db.outbox(tasks.COLLECT_NAUKRI)
    assert key == personal.job_key("naukri", owner, now)
    await tasks.collect_naukri(owner_id=uuid.UUID(args["owner_id"]))
    await tasks.collect_naukri(owner_id=owner)  # a repeat delivery: still one run
    (call,) = runner.started
    assert call.actor == NAUKRI_ACTOR
    assert call.max_charge_usd == 0.05 and call.max_items == 100
    assert call.run_input["maxResults"] == 100


async def test_the_sweep_skips_a_slot_already_run_and_rolls_over(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    _turn_on(runs_db, owner, "naukri")
    now = utcnow()
    await personal.sweep(now)
    await personal.sweep(now)
    assert len(runs_db.outbox(tasks.COLLECT_NAUKRI)) == 1  # a waiting job is not doubled
    await tasks.collect_naukri(owner_id=owner)
    _clear_outbox(runs_db)
    assert await personal.sweep(now) == {}  # the slot's run key exists
    later = now + timedelta(hours=12)
    assert (await personal.sweep(later)).get("naukri") == 1
    ((key, _, _),) = runs_db.outbox(tasks.COLLECT_NAUKRI)
    assert key == personal.job_key("naukri", owner, later)


async def test_students_already_done_never_crowd_out_the_rest(
    accounts: AccountFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(personal, "SWEEP_BATCH", 2)
    owners = [await make_student(accounts, runs_db) for _ in range(3)]
    now = utcnow()
    for age, owner in enumerate(owners):
        _turn_on(runs_db, owner, "naukri")
        runs_db.execute(
            "UPDATE app.personal_sources SET updated_at = now() - make_interval(days => %s) "
            "WHERE owner_id = %s",
            (10 - age, owner),
        )
    for owner in owners[:2]:  # the two oldest choices already ran in this slot
        _insert_run(
            runs_db, owner, "naukri", "succeeded", hours_ago=1,
            run_key=personal.run_key("naukri", owner, now),
        )
    await personal.sweep(now)
    assert _outbox_owners(runs_db, tasks.COLLECT_NAUKRI) == [str(owners[2])]


async def test_a_gate_refusal_does_not_use_up_the_slot(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    _turn_on(runs_db, owner, "naukri")
    _insert_run(runs_db, owner, "naukri", "running", hours_ago=0.2)  # still in flight
    await tasks.collect_naukri(owner_id=owner)
    row = _latest_run(runs_db, owner, "naukri")
    assert row["status"] == "refused" and row["error_kind"] == "in_progress"
    assert runner.started == []
    _clear_outbox(runs_db)
    await personal.sweep(utcnow())
    assert _outbox_owners(runs_db, tasks.COLLECT_NAUKRI) == [str(owner)]


async def test_no_role_titles_is_a_refused_run_shown_in_settings(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=[])
    _turn_on(runs_db, owner, "naukri")
    now = utcnow()
    await personal.sweep(now)
    await tasks.collect_naukri(owner_id=owner)
    row = _latest_run(runs_db, owner, "naukri")
    assert row["status"] == "refused" and row["error_kind"] == "no_preferences"
    assert row["run_key"] == personal.run_key("naukri", owner, now)
    assert runner.started == []
    _clear_outbox(runs_db)
    assert await personal.sweep(now) == {}  # no job every hour
    sources = (await client.get(URL, headers=_headers(accounts, tokens, owner))).json()
    naukri = next(s for s in sources["sources"] if s["source"] == "naukri")
    assert naukri["last_status"] == "refused" and naukri["last_error"] == "no_preferences"


@pytest.mark.parametrize(("days_ago", "rests"), [(6, True), (8, False)])
async def test_the_below_minimum_rest_lasts_seven_days_per_student_and_source(
    days_ago: int,
    rests: bool,
    accounts: AccountFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    resting = await make_student(accounts, runs_db)
    other = await make_student(accounts, runs_db)
    for owner in (resting, other):
        _turn_on(runs_db, owner, "naukri")
        _turn_on(runs_db, owner, "wellfound")
    _insert_run(
        runs_db, resting, "naukri", "failed", error_kind=personal.CHARGE_BELOW_MINIMUM,
        hours_ago=days_ago * 24,
    )
    await personal.sweep(utcnow())
    naukri = set(_outbox_owners(runs_db, tasks.COLLECT_NAUKRI))
    assert (str(resting) in naukri) is not rests
    assert str(other) in naukri
    assert set(_outbox_owners(runs_db, tasks.COLLECT_WELLFOUND)) == {str(resting), str(other)}


async def test_a_cap_below_the_actor_minimum_fails_without_spend(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    _turn_on(runs_db, owner, "naukri")
    runner.start_error = ProviderChargeBelowMinimum("below", minimum_usd=0.5)
    await tasks.collect_naukri(owner_id=owner)
    (row,) = runs_db.runs(owner)
    assert row["status"] == "failed" and row["error_kind"] == "charge_below_minimum"
    assert len(runner.started) == 1
    headers = _headers(accounts, tokens, owner)
    sources = (await client.get(URL, headers=headers)).json()["sources"]
    naukri = next(s for s in sources if s["source"] == "naukri")
    assert naukri["last_status"] == "failed"
    assert naukri["last_error"] == "charge_below_minimum"
    usage = (await client.get("/api/v1/provider-usage", headers=headers)).json()
    assert usage["month"]["spent_usd"] == 0 and usage["month"]["committed_usd"] == 0
    # The next slots skip this Student for a week: no retry storm.
    assert await personal.sweep(utcnow() + timedelta(hours=13)) == {}


# --------------------------------------------------------------------------- runs


@BOTH
async def test_a_run_brings_private_listings_without_contact_data(
    paid: Paid,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    other = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    items = [
        paid.item(1),
        paid.item(2),
        paid.item(3, title="Senior Staff Backend Engineer"),
        paid.item(4, title="Field Sales Executive"),
    ]
    run_id = await _collect(
        runs_db, runner, owner, paid.source, items, states=("RUNNING", "SUCCEEDED")
    )
    (call,) = runner.started
    assert call.actor == paid.actor
    assert call.max_charge_usd == paid.max_charge and call.max_items == paid.max_items
    run = runs_db.run(run_id)
    assert run["status"] == "succeeded"
    assert run["run_key"].startswith(f"{paid.source}:{owner}:")
    ((_, _, counts),) = runs_db.ops(service.RUN_SUCCEEDED_EVENT)
    assert counts["too_senior"] == 1 and counts["not_tech"] == 1

    rows = _rows(runs_db, owner, paid.source)
    assert len(rows) == 2
    for row in rows:
        assert row["source_job_id"].startswith(f"{owner.hex}:")
        assert row["visibility_owner_id"] == owner
        assert row["salary"] == paid.salary
        assert len(row["description"] or "") <= 500
        flat = repr(row)
        for literal in (FAKE_EMAIL, "example.test", FAKE_PHONE, "Someone Private"):
            assert literal not in flat, literal
    assert runs_db.execute(
        "SELECT count(*) FROM app.listings WHERE source = %s AND visibility_owner_id IS NULL",
        (paid.source,),
    ) == [(0,)]

    mine = _headers(accounts, tokens, owner)
    theirs = _headers(accounts, tokens, other)
    ids = {str(r["id"]) for r in rows}
    feed = (await client.get("/api/v1/listings", headers=mine)).json()["items"]
    assert {i["id"] for i in feed} >= ids
    # Positive control: A's own search finds them; B's finds nothing of A's.
    found = await client.get("/api/v1/listings/search", params={"q": "Backend"}, headers=mine)
    assert {i["id"] for i in found.json()["items"]} >= ids
    other_feed = (await client.get("/api/v1/listings", headers=theirs)).json()["items"]
    assert not {i["id"] for i in other_feed} & ids
    found = await client.get("/api/v1/listings/search", params={"q": "Backend"}, headers=theirs)
    assert found.status_code == 200 and not {i["id"] for i in found.json()["items"]} & ids
    for row in rows:
        res = await client.get(f"/api/v1/listings/{row['id']}", headers=theirs)
        assert res.status_code == 404


async def test_a_failed_wellfound_run_keeps_nothing_and_is_not_retried(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    run_id = await _collect(
        runs_db, runner, owner, "wellfound", [wellfound_item(1)], states=("FAILED",)
    )
    assert runs_db.run(run_id)["status"] == "failed"
    assert _rows(runs_db, owner, "wellfound", expired=None) == []
    _clear_outbox(runs_db)
    await personal.sweep(utcnow())
    assert runs_db.outbox(tasks.COLLECT_WELLFOUND) == []
    assert len(runner.started) == 1


async def test_a_wellfound_run_blocks_neither_naukri_nor_refresh_now(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    _turn_on(runs_db, owner, "wellfound")
    _turn_on(runs_db, owner, "naukri")
    await tasks.collect_wellfound(owner_id=owner)
    assert _latest_run(runs_db, owner, "wellfound")["status"] == "running"
    await tasks.collect_naukri(owner_id=owner)
    assert _latest_run(runs_db, owner, "naukri")["status"] == "running"
    res = await client.post("/api/v1/listings/refresh", headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    assert len(runner.started) == 3


async def test_two_students_get_separate_rows_and_never_touch_each_other(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    a = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    b = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, a, "naukri", [naukri_item(1)])
    (row_a,) = _rows(runs_db, a, "naukri")
    await _collect(runs_db, runner, b, "naukri", [naukri_item(1)])
    (row_b,) = _rows(runs_db, b, "naukri")
    assert row_a["id"] != row_b["id"]
    (again_a,) = _rows(runs_db, a, "naukri")
    assert again_a["last_seen_at"] == row_a["last_seen_at"]
    assert again_a["expired_at"] is None and row_b["expired_at"] is None


async def test_a_personal_copy_of_a_pool_job_is_dropped_and_never_supersedes_it(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    item = naukri_item(1)
    (mapped,), _ = ApifyNaukriSource().drafts_from_items(NAUKRI_ACTOR, [item])
    pool = draft(
        77, title=mapped.title, company_raw=mapped.company_raw, location_raw=mapped.location_raw
    )
    async with get_sessionmaker()() as session:
        await service.ingest_drafts(session, [pool], collected_by=None)
        await session.commit()
    ((pool_id, pool_expired),) = runs_db.execute(
        "SELECT id, expired_at FROM app.listings WHERE source = 'linkedin'"
    )
    await _collect(runs_db, runner, owner, "naukri", [item])
    assert _rows(runs_db, owner, "naukri", expired=None) == []
    assert runs_db.execute(
        "SELECT expired_at FROM app.listings WHERE id = %s", (pool_id,)
    ) == [(pool_expired,)]


async def test_turning_off_mid_run_keeps_nothing(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    _turn_on(runs_db, owner, "naukri")
    await tasks.collect_naukri(owner_id=owner)
    row = _latest_run(runs_db, owner, "naukri")
    _turn_off(runs_db, owner, "naukri")
    runner.datasets["dsX"] = [naukri_item(1), naukri_item(2)]
    runner.queue(RunState("SUCCEEDED", 0.01, "dsX"))
    await tasks.poll_provider_run(provider_run_id=row["id"])
    assert _rows(runs_db, owner, "naukri", expired=None) == []
    ((_, _, counts),) = runs_db.ops(service.RUN_SUCCEEDED_EVENT)
    assert counts[personal.SOURCE_OFF] == 2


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
    row = _latest_run(runs_db, owner, "naukri")
    assert row["status"] == "refused" and row["error_kind"] == "monthly_cap"


# --------------------------------------------------------------------------- expiry


def _age_listing(
    db: RunsDb, listing_id: uuid.UUID, *, posted_days: float | None, seen_days: float
) -> None:
    """A Listing posted ``posted_days`` ago (None: no posting date), last seen ``seen_days`` ago."""
    db.execute(
        "UPDATE app.listings SET last_seen_at = now() - make_interval(secs => %s), "
        "posted_at = CASE WHEN %s::float8 IS NULL THEN NULL "
        "ELSE now() - make_interval(secs => %s::float8) END WHERE id = %s",
        (
            seen_days * 86400,
            posted_days,
            (posted_days or 0) * 86400,
            listing_id,
        ),
    )


@pytest.mark.parametrize("source", ["naukri", "wellfound"])
@pytest.mark.parametrize(
    ("posted_days", "seen_days", "expires"),
    [
        # An incremental run returns only new postings, so a job it does not return is
        # still live: never expired for that (the regression of spec-refresh-incremental).
        (20, 20, False),
        (29, 29, False),
        (44, 44, False),
        (60, 1, True),  # posted more than 45 days ago, though just seen
        (46, 46, True),
        (None, 0, False),  # no posting date, seen just now
        (None, 29, False),  # no posting date: 30 days unseen
        (None, 31, True),
    ],
)
async def test_naukri_and_wellfound_rows_expire_by_age_never_by_not_being_returned(
    source: str,
    posted_days: float | None,
    seen_days: float,
    expires: bool,
    accounts: AccountFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, source, [PAID[source].item(1)])
    (row,) = _rows(runs_db, owner, source)
    _age_listing(runs_db, row["id"], posted_days=posted_days, seen_days=seen_days)
    # Many succeeded runs since the job was last seen, none returning it: under the old rule
    # (three succeeded runs) every case here would have expired.
    for n in range(5):
        _insert_run(runs_db, owner, source, "succeeded", hours_ago=24 + n)
    await service.expire_listings()
    assert bool(_rows(runs_db, owner, source, expired=True)) is expires


@pytest.mark.parametrize("case", ["pinned", "toggle_off", "other_student_off"])
async def test_age_expiry_still_respects_pins_and_the_toggle(
    case: str, accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    other = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(1)])
    (row,) = _rows(runs_db, owner, "naukri")
    if case == "pinned":
        _age_listing(runs_db, row["id"], posted_days=60, seen_days=1)
        _pin(runs_db, row["id"])
    elif case == "toggle_off":
        _turn_off(runs_db, owner, "naukri")  # as when it was unsaved after being turned off
    else:
        _turn_off(runs_db, other, "naukri")  # another Student's toggle is not this one's
    await service.expire_listings()
    assert bool(_rows(runs_db, owner, "naukri", expired=True)) is (case == "toggle_off")


@pytest.mark.parametrize(("passes", "expires"), [((True, True, True), True), ((True, True, False), False)])
async def test_unstop_rows_expire_after_three_succeeded_reads(
    passes: tuple[bool, ...],
    expires: bool,
    accounts: AccountFactory,
    runs_db: RunsDb,
    board: Any,
) -> None:
    owner = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, owner, "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    await collection.collect_unstop()
    (row,) = _rows(runs_db, owner, "unstop")
    runs_db.execute(
        "UPDATE app.listings SET last_seen_at = now() - interval '15 days' WHERE id = %s",
        (row["id"],),
    )
    runs_db.execute("UPDATE app.source_passes SET started_at = now() - interval '20 days'")
    for n, ok in enumerate(passes):
        runs_db.execute(
            "INSERT INTO app.source_passes (id, pass_id, source, ok, failed, last_board_id, "
            "started_at, finished_at, succeeded) VALUES (%s, %s, 'unstop', %s, %s, 1, "
            "now() - make_interval(hours => %s), now() - make_interval(hours => %s), %s)",
            (uuid.uuid7(), uuid.uuid4(), int(ok), int(not ok), 24 + n, 23 + n, ok),
        )
    await service.expire_listings()
    assert bool(_rows(runs_db, owner, "unstop", expired=True)) is expires


async def test_an_unstop_row_expires_after_thirty_days_unseen_whatever_the_reads(
    accounts: AccountFactory, runs_db: RunsDb, board: Any
) -> None:
    """Unstop is read in full on every pass, so "unseen" still means gone for it."""
    owner = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, owner, "unstop")
    board.set(
        FakeJobBoardClient(
            unstop=[
                _unstop("101", "Software Engineer Intern"),
                _unstop("102", "Backend Engineer Intern"),
            ]
        )
    )
    await collection.collect_unstop()
    old, fresh = _rows(runs_db, owner, "unstop")
    runs_db.execute(
        "UPDATE app.listings SET last_seen_at = now() - interval '31 days' WHERE id = %s",
        (old["id"],),
    )
    await service.expire_listings()
    assert [r["id"] for r in _rows(runs_db, owner, "unstop")] == [fresh["id"]]


# --------------------------------------------------------------------------- toggle off


async def test_turning_off_expires_only_that_students_unsaved_rows_of_that_source(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    a = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    b = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, a, "naukri", [naukri_item(1), naukri_item(2)])
    await _collect(runs_db, runner, a, "wellfound", [wellfound_item(1)])
    await _collect(runs_db, runner, b, "naukri", [naukri_item(1)])
    saved, unsaved = _rows(runs_db, a, "naukri")
    _pin(runs_db, saved["id"])
    res = await client.put(
        f"{URL}/naukri", json={"enabled": False}, headers=_headers(accounts, tokens, a)
    )
    assert res.status_code == 200, res.text
    assert [r["id"] for r in _rows(runs_db, a, "naukri")] == [saved["id"]]
    assert [r["id"] for r in _rows(runs_db, a, "naukri", expired=True)] == [unsaved["id"]]
    assert len(_rows(runs_db, a, "wellfound")) == 1
    assert len(_rows(runs_db, b, "naukri")) == 1
    # Unsaved later: the next expiry takes it (its Source is off).
    _pin(runs_db, saved["id"], 0)
    await service.expire_listings()
    assert _rows(runs_db, a, "naukri") == []
    assert len(_rows(runs_db, b, "naukri")) == 1


@pytest.mark.parametrize("source", ["wellfound", "unstop"])
async def test_turning_off_cleans_up_wellfound_and_unstop(
    source: str,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    if source == "wellfound":
        await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(1)])
    else:
        _turn_on(runs_db, owner, "unstop")
        board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
        await collection.collect_unstop()
    assert len(_rows(runs_db, owner, source)) == 1
    res = await client.put(
        f"{URL}/{source}", json={"enabled": False}, headers=_headers(accounts, tokens, owner)
    )
    assert res.status_code == 200, res.text
    assert _rows(runs_db, owner, source) == []


async def test_off_then_on_then_a_new_run_brings_the_job_back(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    headers = _headers(accounts, tokens, owner)
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(1)])
    (row,) = _rows(runs_db, owner, "naukri")
    await client.put(f"{URL}/naukri", json={"enabled": False}, headers=headers)
    assert _rows(runs_db, owner, "naukri") == []
    await client.put(f"{URL}/naukri", json={"enabled": True}, headers=headers)
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(1)])
    assert [r["id"] for r in _rows(runs_db, owner, "naukri")] == [row["id"]]


# --------------------------------------------------------------------------- Unstop


def _unstop(
    job_id: str,
    title: str,
    *,
    fresher: bool = True,
    deadline: date | None = None,
    company: str = "Acme",
) -> Posting:
    base = posting("unstop", job_id, title, entry_level=fresher, company=company)
    return Posting(
        draft=base.draft.model_copy(
            update={"deadline": deadline or date.today() + timedelta(days=10)}
        ),
        remote=False,
        entry_level=fresher,
    )


async def test_one_unstop_read_serves_every_student_who_turned_it_on(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    board: Any,
) -> None:
    a = await make_student(accounts, runs_db, key=False, provider_runs=False)
    b = await make_student(accounts, runs_db, key=False, provider_runs=False)
    off = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, a, "unstop")
    _turn_on(runs_db, b, "unstop")
    closes = date.today() + timedelta(days=10)
    fake = board.set(
        FakeJobBoardClient(
            unstop=[
                _unstop("101", "Software Engineer Intern", deadline=closes),
                _unstop("102", "Software Engineer", fresher=False, deadline=closes),
                _unstop("103", "Marketing Intern", deadline=closes),
            ]
        )
    )
    result = await collection.collect_unstop()
    assert result is not None and result.ok
    assert fake.unstop_calls == 1
    for owner in (a, b):
        (row,) = _rows(runs_db, owner, "unstop")
        assert row["title"] == "Software Engineer Intern"
        assert row["deadline"] == closes
        assert row["source_job_id"] == f"{owner.hex}:101"
    assert _rows(runs_db, off, "unstop") == []
    # Settings shows when a read last served THIS Student.
    sources = (await client.get(URL, headers=_headers(accounts, tokens, a))).json()["sources"]
    assert next(s for s in sources if s["source"] == "unstop")["last_run_at"] is not None
    sources = (await client.get(URL, headers=_headers(accounts, tokens, off))).json()["sources"]
    assert next(s for s in sources if s["source"] == "unstop")["last_run_at"] is None
    # A second read in the same slot is skipped.
    assert await collection.collect_unstop() is None
    assert fake.unstop_calls == 1


async def test_a_student_who_turns_unstop_on_gets_an_extra_read_within_the_hour(
    accounts: AccountFactory, runs_db: RunsDb, board: Any
) -> None:
    first = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, first, "unstop")
    now = utcnow()
    assert (await personal.sweep(now)).get("unstop") == 1
    fake = board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    await collection.collect_unstop()
    _clear_outbox(runs_db)
    assert await personal.sweep(now) == {}  # the slot's read is done
    late = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, late, "unstop")
    assert await personal.sweep(now) == {}  # a read under an hour ago
    runs_db.execute("UPDATE app.personal_sources SET last_served_at = now() - interval '2 hours'")
    runs_db.execute("UPDATE app.source_passes SET started_at = now() - interval '2 hours'")
    runs_db.execute(
        "UPDATE app.personal_sources SET last_served_at = NULL WHERE owner_id = %s", (late,)
    )
    assert (await personal.sweep(now)).get("unstop") == 1
    passes_before = runs_db.execute("SELECT count(*) FROM app.source_passes")
    result = await collection.collect_unstop(personal.unstop_pass_id(now + timedelta(hours=1)))
    assert result is not None and result.owners == 1
    assert fake.unstop_calls == 2
    assert len(_rows(runs_db, late, "unstop")) == 1
    # An extra read keeps no pass row (the 12-hour slot is unchanged).
    assert runs_db.execute("SELECT count(*) FROM app.source_passes") == passes_before


async def test_a_failed_unstop_read_does_not_count_as_the_slot(
    accounts: AccountFactory, runs_db: RunsDb, board: Any
) -> None:
    owner = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, owner, "unstop")
    board.set(FakeJobBoardClient(unstop=BoardFetchError("http_5xx")))
    result = await collection.collect_unstop()
    assert result is not None and not result.ok
    assert runs_db.execute("SELECT succeeded FROM app.source_passes WHERE source = 'unstop'") == [
        (False,)
    ]
    now = utcnow()
    assert await personal.sweep(now) == {}  # retried after an hour, not at once
    runs_db.execute("UPDATE app.source_passes SET started_at = now() - interval '2 hours'")
    assert (await personal.sweep(now)).get("unstop") == 1


async def test_a_partial_unstop_read_serves_its_pages_but_is_not_the_slot(
    accounts: AccountFactory, runs_db: RunsDb, board: Any
) -> None:
    owner = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, owner, "unstop")
    board.set(
        FakeJobBoardClient(
            unstop=BoardPage([_unstop("101", "Software Engineer Intern")], complete=False)
        )
    )
    result = await collection.collect_unstop()
    assert result is not None and not result.ok and result.ingested == 1
    assert len(_rows(runs_db, owner, "unstop")) == 1
    assert runs_db.execute("SELECT succeeded FROM app.source_passes WHERE source = 'unstop'") == [
        (False,)
    ]


async def test_unstop_does_not_start_without_drain_time(
    accounts: AccountFactory, runs_db: RunsDb, board: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await make_student(accounts, runs_db, key=False, provider_runs=False)
    _turn_on(runs_db, owner, "unstop")
    fake = board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    monkeypatch.setattr(collection, "drain_time_left", lambda: 10.0)
    assert await collection.collect_unstop() is None
    assert fake.unstop_calls == 0
    assert runs_db.execute("SELECT count(*) FROM app.source_passes") == [(0,)]


async def test_students_deferred_by_the_drain_come_first_next_time(
    accounts: AccountFactory, runs_db: RunsDb, board: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = await make_student(accounts, runs_db, key=False, provider_runs=False)
    b = await make_student(accounts, runs_db, key=False, provider_runs=False)
    for age, owner in enumerate((a, b)):
        _turn_on(runs_db, owner, "unstop")
        runs_db.execute(
            "UPDATE app.personal_sources SET updated_at = now() - make_interval(days => %s) "
            "WHERE owner_id = %s",
            (5 - age, owner),
        )
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    left = iter([100.0, 100.0, 5.0, 100.0, 100.0, 5.0])
    monkeypatch.setattr(collection, "drain_time_left", lambda: next(left))
    first = await collection.collect_unstop()
    assert first is not None and first.owners == 1
    assert len(_rows(runs_db, a, "unstop")) == 1 and _rows(runs_db, b, "unstop") == []
    runs_db.execute("UPDATE app.source_passes SET started_at = now() - interval '12 hours'")
    runs_db.execute(
        "UPDATE app.personal_sources SET last_served_at = now() - interval '12 hours' "
        "WHERE owner_id = %s",
        (a,),
    )
    second = await collection.collect_unstop(personal.unstop_pass_id(utcnow() + timedelta(hours=1)))
    assert second is not None and second.owners == 1
    assert len(_rows(runs_db, b, "unstop")) == 1


# --------------------------------------------------------------------------- migration


async def test_migration_0027_round_trip_with_data(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(1), naukri_item(2)])
    pinned, _ = _rows(runs_db, owner, "naukri")
    _pin(runs_db, pinned["id"])
    boards = runs_db.execute("SELECT count(*) FROM app.company_boards")
    await dispose_engine()
    cfg = alembic_config()
    try:
        with pytest.raises(Exception, match="tracked Listings of personal sources"):
            await asyncio.to_thread(command.downgrade, cfg, "0026_fresher_polish")
        _pin(runs_db, pinned["id"], 0)
        await asyncio.to_thread(command.downgrade, cfg, "0026_fresher_polish")
        assert runs_db.execute("SELECT to_regclass('app.personal_sources')") == [(None,)]
        assert runs_db.execute(
            "SELECT count(*) FROM app.listings WHERE source IN ('naukri', 'wellfound', 'unstop')"
        ) == [(0,)]
        assert runs_db.execute(
            "SELECT count(*) FROM app.provider_runs WHERE purpose <> 'jobs'"
        ) == [(0,)]
        assert runs_db.execute(
            "SELECT count(*) FROM app.sources WHERE id IN ('naukri', 'wellfound', 'unstop')"
        ) == [(0,)]
        # The seeded boards stay (an admin may have added the same ones).
        assert runs_db.execute("SELECT count(*) FROM app.company_boards") == boards
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert runs_db.execute(
        "SELECT id, enabled FROM app.sources WHERE id IN ('naukri', 'wellfound', 'unstop') "
        "ORDER BY id"
    ) == [("naukri", True), ("unstop", True), ("wellfound", True)]
    assert runs_db.execute(
        "SELECT \"interval\" FROM app.schedules WHERE kind = %s AND owner_id IS NULL",
        (tasks.PERSONAL_SOURCES_SWEEP,),
    ) == [(timedelta(hours=1),)]


async def test_migration_0027_constraints_and_rls(
    runs_db: RunsDb, accounts: AccountFactory
) -> None:
    owner = accounts.create()
    with pytest.raises(Exception, match="provider_runs_purpose_check"):
        _insert_run(runs_db, owner, "foundit", "refused")
    async with get_sessionmaker()() as session:
        await service.ingest_drafts(session, [draft(5)], collected_by=None)
        await session.commit()
    runs_db.execute("UPDATE app.listings SET salary = %s", ("x" * 120,))
    with pytest.raises(Exception, match="listings_salary_check"):
        runs_db.execute("UPDATE app.listings SET salary = %s", ("x" * 121,))
    assert runs_db.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE oid = 'app.personal_sources'::regclass"
    ) == [(True, True)]
    with pytest.raises(Exception, match="personal_sources_source_check"):
        runs_db.execute(
            "INSERT INTO app.personal_sources (owner_id, source, enabled) "
            "VALUES (%s, 'linkedin', true)",
            (owner,),
        )


# --------------------------------------------------------------------------- only new jobs


def _state_key(runner: FakeProviderRunner) -> str:
    run_input = runner.started[-1].run_input
    assert run_input["incremental"] is True
    return run_input["stateKey"]


def _set_started(db: RunsDb, run_id: uuid.UUID, days_ago: float) -> None:
    db.execute(
        "UPDATE app.provider_runs SET started_at = now() - make_interval(secs => %s), "
        "created_at = now() - make_interval(secs => %s) WHERE id = %s",
        (days_ago * 86400, days_ago * 86400, run_id),
    )


def _from_date(runner: FakeProviderRunner) -> date:
    return date.fromisoformat(runner.started[-1].run_input["fromDate"])


async def test_naukri_state_key_is_stable_per_student_and_new_for_a_new_search_or_toggle(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    a = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    b = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, a, "naukri", [naukri_item(1)])
    first = _state_key(runner)
    assert first.startswith("cl-") and str(a) not in first and a.hex not in first
    _free_slot(runs_db, a)
    await _collect(runs_db, runner, a, "naukri", [naukri_item(2)])
    assert _state_key(runner) == first  # incremental: the same state run after run
    # Another Student with the same search has their own state.
    await _collect(runs_db, runner, b, "naukri", [naukri_item(1)])
    assert _state_key(runner) != first
    # A new search is a new state.
    runs_db.set_preferences(a, ["Data Analyst"], ["Bengaluru, Karnataka, India"], ["internship"])
    _free_slot(runs_db, a)
    await _collect(runs_db, runner, a, "naukri", [naukri_item(3)])
    changed = _state_key(runner)
    assert changed != first
    # Off then on again (their rows were expired while it was off) is a new state too.
    headers = _headers(accounts, tokens, a)
    await client.put(f"{URL}/naukri", json={"enabled": False}, headers=headers)
    await client.put(f"{URL}/naukri", json={"enabled": True}, headers=headers)
    _free_slot(runs_db, a)
    await _collect(runs_db, runner, a, "naukri", [naukri_item(4)])
    assert _state_key(runner) != changed


async def test_a_run_lost_on_our_side_starts_a_fresh_naukri_state_once(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    """The actor marks the jobs it emitted as seen; when the run then fails on our side
    (nothing stored), the next run must not depend on that state."""
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(1)])
    first = _state_key(runner)
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "naukri", [], states=("FAILED",))
    assert _latest_run(runs_db, owner, "naukri")["status"] == "failed"
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(2)])
    fresh = _state_key(runner)
    assert fresh != first
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(3)])
    assert _state_key(runner) == fresh  # and stable again afterwards


async def test_a_refused_or_unreached_run_does_not_reset_the_naukri_state(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(1)])
    first = _state_key(runner)
    _insert_run(runs_db, owner, "naukri", "refused", error_kind="monthly_cap", hours_ago=14)
    _insert_run(runs_db, owner, "naukri", "failed", error_kind="unavailable", hours_ago=14)
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(2)])
    assert _state_key(runner) == first


def _wf_state(runner: FakeProviderRunner) -> str:
    run_input = runner.started[-1].run_input
    assert run_input["incrementalMode"] is True
    return run_input["stateKey"]


async def test_wellfound_holds_its_window_and_state_still_between_runs(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    today = utcnow().date()
    run_id = await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(1)])
    assert _from_date(runner) == today - timedelta(days=14)  # no earlier run
    assert runner.started[-1].max_items == 30  # never lowered
    assert runs_db.run(run_id)["window_from"] == today - timedelta(days=14)
    first = _wf_state(runner)
    assert first.startswith("cl-") and str(owner) not in first and owner.hex not in first
    # The next run: the same date and the same state (the actor says what is new), however
    # long ago the last one was.
    _set_started(runs_db, run_id, 3)
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(2)])
    assert _from_date(runner) == today - timedelta(days=14)
    assert _wf_state(runner) == first
    assert runner.started[-1].run_input["maxResults"] == 30


async def test_two_limited_wellfound_runs_reach_the_jobs_the_first_cut_off(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    """Results are not sorted by date, so a limit's cut-off can only be reached by the
    actor's incremental state: runs 1 and 2 (each returning exactly its 30) ask the same
    window under the same key, so run 2 continues where run 1 stopped; every job is stored."""
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    first = [wellfound_item(n, postedAt=_days_ago(1 + n / 10)) for n in range(1, 31)]
    second = [wellfound_item(n, postedAt=_days_ago(1 + n / 10)) for n in range(31, 61)]
    run_1 = await _collect(runs_db, runner, owner, "wellfound", first)
    assert runs_db.run(run_1)["hit_limit"] is True
    key, date_1 = _wf_state(runner), _from_date(runner)
    _set_started(runs_db, run_1, 1)
    _free_slot(runs_db, owner)
    run_2 = await _collect(runs_db, runner, owner, "wellfound", second)
    assert runs_db.run(run_2)["hit_limit"] is True
    assert (_wf_state(runner), _from_date(runner)) == (key, date_1)
    assert len(_rows(runs_db, owner, "wellfound")) == 60
    # A third run that finds the rest short of the limit clears the flag.
    _set_started(runs_db, run_2, 1)
    _free_slot(runs_db, owner)
    run_3 = await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(61)])
    assert runs_db.run(run_3)["hit_limit"] is False
    assert (_wf_state(runner), _from_date(runner)) == (key, date_1)


async def test_an_old_wellfound_window_and_other_changes_start_a_new_state(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    today = utcnow().date()

    def move(run_id: uuid.UUID, window_days_ago: int) -> None:
        runs_db.execute(
            "UPDATE app.provider_runs SET window_from = %s WHERE id = %s",
            (today - timedelta(days=window_days_ago), run_id),
        )
        _set_started(runs_db, run_id, 2)
        _free_slot(runs_db, owner)

    run_id = await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(1)])
    first = _wf_state(runner)
    # An older window that is still young enough is kept as it is: the same date, and a key
    # of its own (the date is part of it).
    move(run_id, 30)
    run_id = await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(2)])
    assert _from_date(runner) == today - timedelta(days=30)
    kept = _wf_state(runner)
    assert kept != first
    # A window older than the age rule allows (a job in it could already have expired) is
    # replaced by a fresh one, with a new key.
    move(run_id, 50)
    run_id = await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(3)])
    assert _from_date(runner) == today - timedelta(days=14)
    fresh = _wf_state(runner)
    assert fresh != kept
    # A run lost on our side (it failed after reaching Apify) rotates the key, not the date.
    _set_started(runs_db, run_id, 2)
    _free_slot(runs_db, owner)
    failed = await _collect(runs_db, runner, owner, "wellfound", [], states=("FAILED",))
    assert runs_db.run(failed)["status"] == "failed"
    _set_started(runs_db, failed, 2)  # past Wellfound's daily cooldown
    _free_slot(runs_db, owner)
    run_id = await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(4)])
    assert _from_date(runner) == today - timedelta(days=14)
    lost = _wf_state(runner)
    assert lost != fresh
    # A new role title is a new search: a new key.
    runs_db.set_preferences(owner, ["Data Analyst"], ["Bengaluru, Karnataka, India"], ["internship"])
    _set_started(runs_db, run_id, 2)
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(5)])
    assert _wf_state(runner) != lost


async def test_wellfound_window_restarts_after_turning_the_source_off_and_on(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    headers = _headers(accounts, tokens, owner)
    run_id = await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(1)])
    key = _wf_state(runner)
    runs_db.execute(
        "UPDATE app.provider_runs SET window_from = %s WHERE id = %s",
        (utcnow().date() - timedelta(days=30), run_id),
    )
    _set_started(runs_db, run_id, 2)
    await client.put(f"{URL}/wellfound", json={"enabled": False}, headers=headers)
    await client.put(f"{URL}/wellfound", json={"enabled": True}, headers=headers)
    _free_slot(runs_db, owner)
    await _collect(runs_db, runner, owner, "wellfound", [wellfound_item(2)])
    # The rows were expired while it was off: read the whole window again, under a new state.
    assert _from_date(runner) == utcnow().date() - timedelta(days=14)
    assert _wf_state(runner) != key


async def test_enabled_since_moves_only_when_a_source_goes_from_off_to_on(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)

    def since() -> Any:
        return runs_db.execute(
            "SELECT enabled_since FROM app.personal_sources "
            "WHERE owner_id = %s AND source = 'wellfound'",
            (owner,),
        )[0][0]

    await client.put(f"{URL}/wellfound", json={"enabled": True}, headers=headers)
    first = since()
    assert first is not None
    await client.put(f"{URL}/wellfound", json={"enabled": True}, headers=headers)
    assert since() == first  # a repeated "on" changes nothing
    await client.put(f"{URL}/wellfound", json={"enabled": False}, headers=headers)
    await client.put(f"{URL}/wellfound", json={"enabled": True}, headers=headers)
    assert since() > first


async def test_a_run_that_returns_exactly_its_limit_is_flagged_and_settings_say_so(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    headers = _headers(accounts, tokens, owner)
    items = [wellfound_item(n, postedAt=_days_ago(n / 4)) for n in range(1, 31)]
    run_id = await _collect(runs_db, runner, owner, "wellfound", items)
    run = runs_db.run(run_id)
    assert run["status"] == "succeeded" and run["items"] == 30 and run["hit_limit"] is True
    oldest = run["oldest_posted_at"]
    assert oldest is not None and abs((utcnow() - oldest).total_seconds() - 7.5 * 86400) < 600
    listed = {s["source"]: s for s in (await client.get(URL, headers=headers)).json()["sources"]}
    assert listed["wellfound"]["hit_limit"] is True and listed["wellfound"]["incremental"] is True
    assert listed["naukri"]["hit_limit"] is False and listed["unstop"]["incremental"] is False
    # A run that stops short of the limit is not flagged.
    _free_slot(runs_db, owner)
    run_id = await _collect(runs_db, runner, owner, "wellfound", items[:29])
    assert runs_db.run(run_id)["hit_limit"] is False
    listed = {s["source"]: s for s in (await client.get(URL, headers=headers)).json()["sources"]}
    assert listed["wellfound"]["hit_limit"] is False


async def test_a_repeated_posting_is_one_row_whose_last_seen_moves(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, "naukri", [naukri_item(1), naukri_item(2)])
    before = {r["source_job_id"]: r for r in _rows(runs_db, owner, "naukri")}
    _free_slot(runs_db, owner)
    run_id = await _collect(runs_db, runner, owner, "naukri", [naukri_item(2), naukri_item(3)])
    after = {r["source_job_id"]: r for r in _rows(runs_db, owner, "naukri")}
    assert len(before) == 2 and len(after) == 3
    repeat = next(k for k in before if k.endswith(naukri_item(2)["jobId"]))
    assert after[repeat]["id"] == before[repeat]["id"]
    assert after[repeat]["first_seen_at"] == before[repeat]["first_seen_at"]
    assert after[repeat]["last_seen_at"] > before[repeat]["last_seen_at"]
    # The run counts what it stored, a repeat included; nothing was rejected.
    run = runs_db.run(run_id)
    assert (run["items"], run["ingested"], run["rejected"]) == (2, 2, 0)
