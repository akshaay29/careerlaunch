"""Refresh now: ``POST /api/v1/listings/refresh`` starts a collection on the Student's own key
through the one spend path, at most once every 6 hours and one at a time; ``GET`` is its
status. The daily run goes through the same gate."""

import asyncio
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient

from app.core.clock import local_day, utcnow
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.main import create_app
from app.modules.listings import repo, service, tasks
from app.ports import provider_runner as provider_runner_port
from app.ports.provider_runner import (
    ProviderResponseTooLarge,
    ProviderStartUnknown,
    ProviderUnavailable,
    RunState,
)
from tests.conftest import AccountFactory, TokenFactory
from tests.fakes.provider_runner import FakeProviderRunner
from tests.listing_fixtures import ListingDb, listing_db  # noqa: F401 (fixture)
from tests.provider_run_fixtures import (  # noqa: F401 (fixtures)
    PRIMARY,
    TOKEN,
    RunsDb,
    curious_dataset,
    insert_run,
    make_student,
    master_key,
    pause_keys,
    runner,
    runs_db,
)

pytestmark = pytest.mark.usefixtures("clean_jobs", "listing_db")

URL = "/api/v1/listings/refresh"
PROBLEM = "application/problem+json"


@pytest.fixture
def app(runner: FakeProviderRunner):
    saved = provider_runner_port._installed
    yield create_app(provider_runner=runner)
    provider_runner_port._installed = saved


def _headers(accounts: AccountFactory, tokens: TokenFactory, owner: uuid.UUID) -> dict:
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return tokens.headers(tokens.token(owner, email))


def _age(db: RunsDb, run_id: uuid.UUID, hours: float) -> None:
    db.execute(
        "UPDATE app.provider_runs SET created_at = now() - make_interval(secs => %s) "
        "WHERE id = %s",
        (hours * 3600, run_id),
    )


def _iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --------------------------------------------------------------------------- POST


async def test_refresh_starts_a_run_on_my_key(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    before = utcnow()
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["state"] == "running" and body["trigger"] == "manual"
    assert body["can_refresh"] is False and body["blocking_reason"] == "in_progress"
    assert _iso(body["next_allowed_at"]) > before + timedelta(hours=5, minutes=59)

    (call,) = runner.started
    assert call.token == TOKEN and call.actor == PRIMARY and call.max_charge_usd == 0.25
    # Bengaluru plus the worldwide-remote search.
    assert len(call.run_input["urls"]) == 2
    assert "keywords=Backend+Engineering+Intern+remote" in call.run_input["urls"][1]
    assert "geoId=92000000" in call.run_input["urls"][1]

    (row,) = runs_db.runs(owner)
    assert str(row["id"]) == body["run_id"]
    assert row["status"] == "running" and row["run_key"].startswith(f"refresh:{owner}:")
    assert row["params"]["role_titles"] == ["Backend Engineering Intern"]
    # The first poll is deferred, sooner than a scheduled run's.
    ((key, run_at, args),) = runs_db.outbox(tasks.POLL_PROVIDER_RUN)
    assert key == f"{tasks.POLL_PROVIDER_RUN}:provider_run:{row['id']}"
    assert args == {"provider_run_id": str(row["id"])}
    assert before + timedelta(seconds=15) <= run_at <= utcnow() + timedelta(seconds=25)
    assert [(o, e) for o, e, _ in runs_db.ops(service.RUN_STARTED_EVENT)] == [(owner, row["id"])]


async def test_refresh_while_a_run_is_in_flight_is_409(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    running = insert_run(runs_db, owner, "running")
    _age(runs_db, running, 7)  # outside the cooldown: in flight is what blocks
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 409 and res.headers["content-type"].startswith(PROBLEM)
    body = res.json()
    assert body["type"] == "/problems/refresh-refused"
    assert body["reason"] == "in_progress" and body["run_id"] == str(running)
    assert runner.started == [] and len(runs_db.runs(owner)) == 1


async def test_refresh_within_six_hours_is_429_with_retry_after(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    done = insert_run(runs_db, owner, "succeeded", cost="0.05", items=3, ingested=3)
    _age(runs_db, done, 2)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 429 and res.headers["content-type"].startswith(PROBLEM)
    body = res.json()
    assert body["type"] == "/problems/refresh-cooldown" and body["reason"] == "cooldown"
    assert 4 * 3600 - 60 <= body["retry_after"] <= 4 * 3600
    assert res.headers["retry-after"] == str(body["retry_after"])
    expected = utcnow() + timedelta(seconds=body["retry_after"])
    assert abs((_iso(body["next_allowed_at"]) - expected).total_seconds()) < 5
    assert runner.started == [] and len(runs_db.runs(owner)) == 1


@pytest.mark.parametrize(("status", "error_kind"), [("refused", "no_key"), ("failed", "unavailable")])
async def test_runs_that_never_reached_apify_do_not_count(
    status: str,
    error_kind: str,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    run_id = insert_run(runs_db, owner, status, error_kind=error_kind)
    runs_db.execute("UPDATE app.provider_runs SET apify_run_id = NULL WHERE id = %s", (run_id,))
    _age(runs_db, run_id, 1)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    assert len(runner.started) == 1


async def test_a_failed_run_that_reached_apify_counts(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    run_id = insert_run(runs_db, owner, "failed", error_kind="timed_out")
    _age(runs_db, run_id, 5)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 429


@pytest.mark.parametrize(
    "error",
    [
        ProviderStartUnknown("read timeout after sending"),
        ProviderResponseTooLarge("too large"),
        RuntimeError("unexpected during the call"),
    ],
)
async def test_press_again_after_an_ambiguous_start_is_429_and_it_is_charged(
    error: Exception,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    """A start that may have reached Apify (its answer unusable) counts for the cooldown
    and at its cap in the month's spend, even with no Apify run id."""
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    runner.start_error = error
    first = await client.post(URL, headers=headers)
    assert first.status_code == 202, first.text
    assert first.json()["state"] == "failed" and first.json()["reason"] == "start_unknown"
    (row,) = runs_db.runs(owner)
    assert row["error_kind"] == "start_unknown" and row["apify_run_id"] is None
    async with get_sessionmaker()() as session:
        spend = await repo.month_spend(session, service.month_start(utcnow()), owner)
    assert spend.spent == Decimal("0.25") and spend.committed == Decimal("0.25")
    runner.start_error = None
    again = await client.post(URL, headers=headers)
    assert again.status_code == 429 and again.json()["reason"] == "cooldown"
    assert len(runner.started) == 1


async def test_a_definite_unavailable_start_does_not_block_a_retry(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    runner.start_error = ProviderUnavailable("connect error")
    first = await client.post(URL, headers=headers)
    assert first.json()["reason"] == "unavailable"
    runner.start_error = None
    assert (await client.post(URL, headers=headers)).status_code == 202


@pytest.mark.parametrize(
    "case",
    [
        "no_preferences",
        "no_consent",
        "paused",
        "exhausted",
        "disabled",
        "source_disabled",
        "no_key",
        "no_actor",
        "run_cap",
        "monthly_cap",
    ],
)
async def test_each_refusal_is_a_409_with_its_reason_and_writes_nothing(
    case: str,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    listing_db: ListingDb,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await make_student(
        accounts,
        runs_db,
        provider_runs=case != "no_consent",
        key=case != "no_key",
        role_titles=[] if case == "no_preferences" else None,
    )
    if case == "paused":
        pause_keys(runs_db, owner, "invalid")
        runs_db.execute(
            "INSERT INTO app.provider_status (owner_id, status, reason) "
            "VALUES (%s, 'paused', 'key_invalid')",
            (owner,),
        )
    if case == "exhausted":
        pause_keys(runs_db, owner, "exhausted", "3 days")
        runs_db.execute(
            "INSERT INTO app.provider_status (owner_id, status, exhausted_until) "
            "VALUES (%s, 'active', now() + interval '3 days')",
            (owner,),
        )
    if case == "source_disabled":
        listing_db.execute("UPDATE app.sources SET enabled = false WHERE id = 'linkedin'")
    if case == "run_cap":
        runs_db.execute(
            "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) "
            "VALUES (%s, 0.05, 4)",
            (owner,),
        )
    if case == "monthly_cap":
        runs_db.execute(
            "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) "
            "VALUES (%s, 0.25, 0.25)",
            (owner,),
        )
        spent = insert_run(runs_db, owner, "succeeded", cost="0.10")
        _age(runs_db, spent, 7)
    env = {"disabled": ("PROVIDER_RUNS_ENABLED", "false"), "no_actor": ("APIFY_ACTOR_ALLOWLIST", "")}
    if case in env:
        monkeypatch.setenv(*env[case])
        get_settings.cache_clear()
    headers = _headers(accounts, tokens, owner)
    before = len(runs_db.runs(owner))
    try:
        res = await client.post(URL, headers=headers)
        status = await client.get(URL, headers=headers)
    finally:
        if case in env:
            monkeypatch.delenv(env[case][0])
            get_settings.cache_clear()
    assert res.status_code == 409, res.text
    body = res.json()
    assert body["type"] == "/problems/refresh-refused" and body["reason"] == case
    assert "run_id" not in body and body["detail"]
    assert runner.started == [] and len(runs_db.runs(owner)) == before
    assert runs_db.ops(service.RUN_REFUSED_EVENT) == []
    # The status explains it without trying.
    assert status.status_code == 200
    assert status.json()["can_refresh"] is False
    assert status.json()["blocking_reason"] == case


async def test_platform_cap_refusal_on_post_and_status(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The POST checks the platform cap under the platform lock; the status reads it
    without the lock (lock_platform=False) and still explains it."""
    other = accounts.create()
    spent = insert_run(runs_db, other, "succeeded", cost="0.90")
    _age(runs_db, spent, 7)
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    monkeypatch.setenv("PLATFORM_MONTHLY_CAP_USD", "1.00")
    get_settings.cache_clear()
    try:
        res = await client.post(URL, headers=headers)
        status = await client.get(URL, headers=headers)
    finally:
        monkeypatch.delenv("PLATFORM_MONTHLY_CAP_USD")
        get_settings.cache_clear()
    assert res.status_code == 409 and res.json()["reason"] == "platform_cap"
    assert runner.started == [] and runs_db.runs(owner) == []
    assert status.json()["can_refresh"] is False
    assert status.json()["blocking_reason"] == "platform_cap"


async def test_a_refusal_wins_over_the_cooldown(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    """Gate order: in_progress, then the refusals, then the cooldown. With both a monthly cap
    refusal and a cooldown, the refusal is the reason (it is what the Student can act on);
    next_allowed_at is still given."""
    owner = await make_student(accounts, runs_db)
    runs_db.execute(
        "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) VALUES (%s, 0.25, 0.30)",
        (owner,),
    )
    recent = insert_run(runs_db, owner, "succeeded", cost="0.10")
    _age(runs_db, recent, 2)
    headers = _headers(accounts, tokens, owner)
    res = await client.post(URL, headers=headers)
    assert res.status_code == 409 and res.json()["reason"] == "monthly_cap"
    body = (await client.get(URL, headers=headers)).json()
    assert body["blocking_reason"] == "monthly_cap"
    assert body["next_allowed_at"] is not None


async def test_a_crashed_start_is_failed_not_in_flight_but_counts_for_the_cooldown(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    """A starting row older than 10 min crashed mid-start: the status shows it failed
    (start_unknown), it no longer blocks as in_progress, but it may have reached Apify, so
    the cooldown applies."""
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    crashed = insert_run(runs_db, owner, "starting")
    runs_db.execute(
        "UPDATE app.provider_runs SET created_at = now() - interval '11 minutes' WHERE id = %s",
        (crashed,),
    )
    body = (await client.get(URL, headers=headers)).json()
    assert body["state"] == "failed" and body["reason"] == "start_unknown"
    assert body["run_id"] == str(crashed)
    assert body["blocking_reason"] == "cooldown"
    res = await client.post(URL, headers=headers)
    assert res.status_code == 429 and res.json()["reason"] == "cooldown"
    # A younger one is still in flight.
    runs_db.execute(
        "UPDATE app.provider_runs SET created_at = now() - interval '5 minutes' WHERE id = %s",
        (crashed,),
    )
    body = (await client.get(URL, headers=headers)).json()
    assert body["state"] == "queued" and body["blocking_reason"] == "in_progress"


async def test_a_failed_start_unknown_without_an_apify_id_counts(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    run_id = insert_run(runs_db, owner, "failed", error_kind="start_unknown")
    runs_db.execute("UPDATE app.provider_runs SET apify_run_id = NULL WHERE id = %s", (run_id,))
    _age(runs_db, run_id, 3)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 429 and runner.started == []


async def test_the_request_session_is_released_before_the_start(
    app,  # noqa: ANN001
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No request transaction (and so no pooled connection) is held while the service
    talks to Apify."""
    from app.core.db import get_session

    sessions = []

    async def tracked():  # noqa: ANN202
        async with get_sessionmaker()() as session:
            sessions.append(session)
            yield session

    seen: list[bool] = []
    real = service.refresh_for_owner

    async def spy(owner_id: uuid.UUID) -> service.RunOutcome:
        seen.append(sessions[0].in_transaction())
        return await real(owner_id)

    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    app.dependency_overrides[get_session] = tracked
    monkeypatch.setattr(service, "refresh_for_owner", spy)
    try:
        res = await client.post(URL, headers=headers)
    finally:
        app.dependency_overrides.pop(get_session, None)
    assert res.status_code == 202, res.text
    assert seen == [False]


async def test_refresh_needs_a_token(client: AsyncClient) -> None:
    assert (await client.post(URL)).status_code == 401
    assert (await client.get(URL)).status_code == 401


async def test_two_refreshes_at_once_start_one_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    results = await asyncio.gather(
        service.refresh_for_owner(owner),
        service.refresh_for_owner(owner),
        return_exceptions=True,
    )
    started = [r for r in results if isinstance(r, service.RunOutcome)]
    refused = [r for r in results if not isinstance(r, service.RunOutcome)]
    assert len(started) == 1 and len(refused) == 1
    assert getattr(refused[0], "reason", None) == "in_progress"
    assert len(runner.started) == 1 and len(runs_db.runs(owner)) == 1


# --------------------------------------------------------------------------- GET status


async def test_status_without_runs(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    res = await client.get(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 200
    body = res.json()
    plan = body.pop("plan")
    assert body.pop("sources") == []
    assert body == {
        "state": "none",
        "trigger": None,
        "run_id": None,
        "started_at": None,
        "finished_at": None,
        "found": None,
        "added": None,
        "reason": None,
        "can_refresh": True,
        "blocking_reason": None,
        "next_allowed_at": None,
    }
    # With no personal source on, a click is LinkedIn's alone.
    assert [(p["source"], p["will_run"], p["up_to"]) for p in plan["sources"]] == [
        ("linkedin", True, False)
    ]
    assert plan["total_usd"] == plan["sources"][0]["usd"] > 0


async def test_status_follows_a_refresh_to_the_end(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    started = (await client.post(URL, headers=headers)).json()
    run_id = uuid.UUID(started["run_id"])

    runner.queue(RunState("RUNNING", 0.002, None))
    await tasks.poll_provider_run(provider_run_id=run_id)
    assert (await client.get(URL, headers=headers)).json()["state"] == "running"
    # A manual run is re-polled sooner than a scheduled one (40 s after the first poll).
    keys = [(k, at) for k, at, _ in runs_db.outbox(tasks.POLL_PROVIDER_RUN)]
    assert keys[-1][0].endswith(":1") and keys[-1][1] <= utcnow() + timedelta(seconds=41)

    # Apify finished; the items are being added: ingesting.
    runs_db.execute(
        "UPDATE app.provider_runs SET dataset_id = 'ds9' WHERE id = %s", (run_id,)
    )
    assert (await client.get(URL, headers=headers)).json()["state"] == "ingesting"

    runner.states.clear()
    runner.queue(RunState("SUCCEEDED", 0.01, "ds9"))
    runner.datasets["ds9"] = curious_dataset(5, 1)
    await tasks.poll_provider_run(provider_run_id=run_id)
    body = (await client.get(URL, headers=headers)).json()
    assert body["state"] == "succeeded" and body["trigger"] == "manual"
    assert (body["found"], body["added"]) == (6, 5)
    assert body["finished_at"] is not None and body["reason"] is None
    assert body["can_refresh"] is False and body["blocking_reason"] == "cooldown"


async def test_status_of_a_queued_and_a_failed_run(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    failed = insert_run(runs_db, owner, "failed", error_kind="timed_out")
    _age(runs_db, failed, 1)
    body = (await client.get(URL, headers=headers)).json()
    assert body["state"] == "failed" and body["reason"] == "timed_out"
    assert body["trigger"] == "scheduled" and body["blocking_reason"] == "cooldown"
    queued = insert_run(runs_db, owner, "starting")
    body = (await client.get(URL, headers=headers)).json()
    assert body["state"] == "queued" and body["run_id"] == str(queued)
    assert body["blocking_reason"] == "in_progress"


async def test_a_deferred_daily_run_does_not_hide_the_refresh(
    accounts: AccountFactory,
    client: AsyncClient,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    """The daily job within 6 h of a refresh is refused (cooldown) and the status keeps
    showing the refresh."""
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    started = (await client.post(URL, headers=headers)).json()
    await tasks.collect(owner_id=owner)  # in flight
    runs_db.execute(
        "UPDATE app.provider_runs SET status = 'succeeded', items = 1, ingested = 1, "
        "finished_at = now() WHERE id = %s",
        (uuid.UUID(started["run_id"]),),
    )
    daily = [r for r in runs_db.runs(owner) if r["run_key"].startswith("collect:")]
    assert [(r["status"], r["error_kind"]) for r in daily] == [("refused", "in_progress")]
    await tasks.collect(owner_id=owner)  # the same day's key is checked again: cooldown
    daily = [r for r in runs_db.runs(owner) if r["run_key"].startswith("collect:")]
    assert [(r["status"], r["error_kind"]) for r in daily] == [("refused", "cooldown")]
    assert len(runner.started) == 1
    body = (await client.get(URL, headers=headers)).json()
    assert body["run_id"] == started["run_id"] and body["state"] == "succeeded"


def _deferred(db: RunsDb) -> list[tuple]:
    """Collect jobs deferred by the gate (saving the key also enqueues one, without a day)."""
    return [row for row in db.outbox(tasks.COLLECT) if "day" in row[2]]


async def test_daily_3h_after_a_manual_run_is_deferred_to_6h_then_runs(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    manual = insert_run(runs_db, owner, "succeeded", cost="0.05")
    runs_db.execute(
        "UPDATE app.provider_runs SET run_key = %s WHERE id = %s",
        (f"refresh:{owner}:{manual}", manual),
    )
    _age(runs_db, manual, 3)
    (created,) = [r["created_at"] for r in runs_db.runs(owner)]

    outcome = await service.collect_for_owner(owner)
    assert outcome is not None and (outcome.status, outcome.error_kind) == ("refused", "cooldown")
    ((key, run_at, args),) = _deferred(runs_db)
    today = local_day("Asia/Kolkata")
    assert key == service.collect_key(owner, today)
    assert abs((run_at - (created + timedelta(hours=6))).total_seconds()) < 1
    assert args == {"owner_id": str(owner), "day": today.toordinal()}
    # A repeat of the refused job (at-least-once) reuses the day's one row.
    await service.collect_for_owner(owner)
    daily = [r for r in runs_db.runs(owner) if r["run_key"].startswith("collect:")]
    assert len(daily) == 1 and daily[0]["status"] == "refused"

    # 6 hours after the manual run, the deferred job runs that day's collection.
    _age(runs_db, manual, 6.01)
    await tasks.collect(owner_id=owner, day=args["day"])
    after = [r for r in runs_db.runs(owner) if r["run_key"].startswith("collect:")]
    assert [(r["id"], r["status"]) for r in after] == [(daily[0]["id"], "running")]
    assert after[0]["run_key"] == f"collect:{owner}:{today.isoformat()}"
    assert len(runner.started) == 1


async def test_a_deferred_daily_keeps_its_day(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    yesterday = local_day("Asia/Kolkata") - timedelta(days=1)
    await tasks.collect(owner_id=owner, day=yesterday.toordinal())
    (row,) = runs_db.runs(owner)
    assert row["run_key"] == f"collect:{owner}:{yesterday.isoformat()}"


async def test_daily_while_a_run_is_in_flight_retries_in_30_minutes(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    running = insert_run(runs_db, owner, "running")
    _age(runs_db, running, 7)
    before = utcnow()
    outcome = await service.collect_for_owner(owner)
    assert outcome is not None and outcome.error_kind == "in_progress"
    ((_, run_at, _),) = _deferred(runs_db)
    assert before + timedelta(minutes=29) <= run_at <= utcnow() + timedelta(minutes=31)


async def test_other_daily_refusals_are_not_deferred(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, provider_runs=False)
    outcome = await service.collect_for_owner(owner)
    assert outcome is not None and outcome.error_kind == "no_consent"
    assert _deferred(runs_db) == []


async def test_the_daily_run_still_runs_after_the_cooldown(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    old = insert_run(runs_db, owner, "succeeded", cost="0.05")
    _age(runs_db, old, 6.1)
    outcome = await service.collect_for_owner(owner)
    assert outcome is not None and outcome.status == "running"


async def test_another_student_sees_only_their_own_status(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    a = await make_student(accounts, runs_db)
    b = await make_student(accounts, runs_db)
    started = (await client.post(URL, headers=_headers(accounts, tokens, a))).json()
    body = (await client.get(URL, headers=_headers(accounts, tokens, b))).json()
    assert body["state"] == "none" and body["run_id"] is None
    assert body["can_refresh"] is True and body["next_allowed_at"] is None
    assert started["run_id"] not in str(body)
    # A's run never blocks B's refresh.
    res = await client.post(URL, headers=_headers(accounts, tokens, b))
    assert res.status_code == 202 and res.json()["run_id"] != started["run_id"]


def test_poll_delay_for_manual_runs() -> None:
    assert [service.poll_delay(n, manual=True).total_seconds() for n in range(5)] == [
        20,
        40,
        80,
        120,
        120,
    ]
    assert service.poll_delay(1).total_seconds() == 120  # scheduled runs unchanged


async def test_manual_needs_an_owner_and_a_refresh_key() -> None:
    with pytest.raises(ValueError):
        await service.start_provider_run(
            uuid.uuid4(), "jobs", {}, run_key="collect:x:2026-12-08", manual=True
        )
