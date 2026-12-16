"""Refresh now for every source (spec-refresh-incremental): one click starts LinkedIn plus a
run of each personal source the Student has on (Naukri, Wellfound, Unstop), each with its own
cooldown, in-flight check and cost cap, in that order and never past the monthly cap; a source
that cannot start is skipped with its reason; the status has one line per source and a plan
(the cost before the click). Apify is the in-memory fake."""

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from alembic import command
from httpx import AsyncClient

from app.core.clock import utcnow
from app.core.config import get_settings
from app.main import create_app
from app.core.db import dispose_engine
from app.modules.listings import collection, personal, service, tasks
from app.ports import provider_runner as provider_runner_port
from app.ports.job_board import BoardFetchError, BoardPage
from app.ports.provider_runner import ProviderKeyInvalid
from app.ports.provider_runner import RunState
from tests.conftest import AccountFactory, TokenFactory, alembic_config
from tests.fakes.job_board import FakeJobBoardClient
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
from tests.test_personal_sources_db import (  # noqa: F401 (fixtures and helpers)
    _insert_run,
    _free_slot,
    _rows,
    _turn_on,
    _unstop,
    board,
    naukri_item,
    personal_mappings,
    wellfound_item,
)

pytestmark = pytest.mark.usefixtures("clean_jobs", "listing_db", "personal_mappings")

URL = "/api/v1/listings/refresh"
NAUKRI_ACTOR = "blackfalcondata/naukri-jobs-feed"
WELLFOUND_ACTOR = "blackfalcondata/wellfound-scraper"


@pytest.fixture
def app(runner: FakeProviderRunner):
    saved = provider_runner_port._installed
    yield create_app(provider_runner=runner)
    provider_runner_port._installed = saved


def _headers(accounts: AccountFactory, tokens: TokenFactory, owner: uuid.UUID) -> dict:
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return tokens.headers(tokens.token(owner, email))


def _iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _caps(db: RunsDb, owner: uuid.UUID, per_run: str, monthly: str) -> None:
    db.execute(
        "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) VALUES (%s, %s, %s)",
        (owner, per_run, monthly),
    )


def _lines(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["source"]: row for row in body["sources"]}


def _plan(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["source"]: row for row in body["plan"]["sources"]}


def _purposes(db: RunsDb, owner: uuid.UUID) -> dict[str, dict[str, Any]]:
    return {r["purpose"]: r for r in db.runs(owner)}


def _age(db: RunsDb, run_id: uuid.UUID, hours: float) -> None:
    db.execute(
        "UPDATE app.provider_runs SET created_at = now() - make_interval(secs => %s) "
        "WHERE id = %s",
        (hours * 3600, run_id),
    )


async def _student(
    accounts: AccountFactory, db: RunsDb, *sources: str, **kwargs: Any
) -> uuid.UUID:
    owner = await make_student(accounts, db, role_titles=["Backend Developer"], **kwargs)
    for source in sources:
        _turn_on(db, owner, source)
    return owner


async def _finish(
    db: RunsDb, runner: FakeProviderRunner, owner: uuid.UUID, datasets: dict[str, list]
) -> None:
    """Poll every running run of the Student to its end, each with its own items."""
    for row in db.runs(owner):
        if row["status"] != "running" or row["apify_run_id"] is None:
            continue
        dataset = f"ds-{row['purpose']}"
        runner.datasets[dataset] = datasets.get(row["purpose"], [])
        runner.states.clear()
        runner.queue(RunState("SUCCEEDED", 0.012, dataset))
        await tasks.poll_provider_run(provider_run_id=row["id"])


async def _unstop_job(db: RunsDb, owner: uuid.UUID) -> uuid.UUID:
    """Run the click's Unstop job; returns its run row's id."""
    ((_, _, args),) = db.outbox(tasks.REFRESH_UNSTOP)
    run_id = uuid.UUID(args["provider_run_id"])
    await tasks.refresh_unstop(owner_id=owner, provider_run_id=run_id)
    return run_id


# --------------------------------------------------------------------------- the click


async def test_a_click_with_no_personal_source_on_is_the_old_linkedin_click(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["state"] == "running" and body["trigger"] == "manual"
    assert list(_plan(body)) == ["linkedin"]
    assert [(s["source"], s["state"]) for s in body["sources"]] == [("linkedin", "running")]
    (row,) = runs_db.runs(owner)
    assert row["purpose"] == "jobs" and row["run_key"].startswith(f"refresh:{owner}:")
    assert len(runner.started) == 1


async def test_one_click_starts_every_source_the_student_has_on_in_order(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound", "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["state"] == "running" and body["trigger"] == "manual"
    # LinkedIn first, then Naukri, then Wellfound (each on the Student's own key), then Unstop.
    assert [c.actor for c in runner.started[1:]] == [NAUKRI_ACTOR, WELLFOUND_ACTOR]
    assert runner.started[1].run_input["incremental"] is True
    assert "fromDate" in runner.started[2].run_input
    runs = _purposes(runs_db, owner)
    assert set(runs) == {"jobs", "naukri", "wellfound", "unstop"}
    batch = runs["jobs"]["run_key"]
    assert batch.startswith(f"refresh:{owner}:")
    assert runs["naukri"]["run_key"] == f"{batch}:naukri"
    assert runs["wellfound"]["run_key"] == f"{batch}:wellfound"
    assert runs["unstop"]["run_key"] == f"{batch}:unstop"
    assert [(s["source"], s["state"]) for s in body["sources"]] == [
        ("linkedin", "running"),
        ("naukri", "running"),
        ("wellfound", "running"),
        ("unstop", "queued"),
    ]
    # Each paid run is charged at most its own cap; the free read has none.
    assert [c.max_charge_usd for c in runner.started] == [0.25, 0.05, 0.06]
    assert float(runs["unstop"]["max_charge_usd"]) == 0
    assert len(runs_db.outbox(tasks.POLL_PROVIDER_RUN)) == 3
    ((_, _, args),) = runs_db.outbox(tasks.REFRESH_UNSTOP)
    assert args == {"owner_id": str(owner), "provider_run_id": str(runs["unstop"]["id"])}


async def test_a_source_the_student_has_off_is_never_run_or_listed(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "wellfound", "naukri")
    runs_db.execute(
        "UPDATE app.personal_sources SET enabled = false WHERE owner_id = %s AND source = 'naukri'",
        (owner,),
    )
    body = (await client.post(URL, headers=_headers(accounts, tokens, owner))).json()
    assert set(_purposes(runs_db, owner)) == {"jobs", "wellfound"}
    assert list(_lines(body)) == ["linkedin", "wellfound"]
    assert list(_plan(body)) == ["linkedin", "wellfound"]


async def test_the_status_follows_every_source_to_the_end_and_sums_what_came_in(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound", "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    headers = _headers(accounts, tokens, owner)
    started = (await client.post(URL, headers=headers)).json()
    first = started["run_id"]
    await _finish(
        runs_db,
        runner,
        owner,
        {"naukri": [naukri_item(1), naukri_item(2)], "wellfound": [wellfound_item(1)]},
    )
    body = (await client.get(URL, headers=headers)).json()
    # Unstop's job has not run yet: the click is still in flight, as one.
    assert body["state"] == "queued" and body["run_id"] == first
    assert body["finished_at"] is None
    assert {k: v["state"] for k, v in _lines(body).items()} == {
        "linkedin": "succeeded",
        "naukri": "succeeded",
        "wellfound": "succeeded",
        "unstop": "queued",
    }
    await _unstop_job(runs_db, owner)
    body = (await client.get(URL, headers=headers)).json()
    assert body["state"] == "succeeded" and body["finished_at"] is not None
    lines = _lines(body)
    assert lines["naukri"]["added"] == 2 and lines["wellfound"]["added"] == 1
    assert lines["unstop"]["added"] == 1
    # The headline counts every source, and the click is one thing.
    assert body["found"] == sum(s["found"] or 0 for s in body["sources"])
    assert body["added"] == sum(s["added"] or 0 for s in body["sources"]) == 4
    assert body["can_refresh"] is False and body["blocking_reason"] == "cooldown"
    assert len(_rows(runs_db, owner, "naukri")) == 2
    assert len(_rows(runs_db, owner, "unstop")) == 1
    # Private rows stay private: no pool copy was made.
    assert runs_db.execute(
        "SELECT count(*) FROM app.listings WHERE source IN ('naukri', 'wellfound', 'unstop') "
        "AND visibility_owner_id IS NULL"
    ) == [(0,)]


async def test_a_failed_source_does_not_fail_the_others(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    headers = _headers(accounts, tokens, owner)
    await client.post(URL, headers=headers)
    runs = _purposes(runs_db, owner)
    runner.datasets["ds-jobs"] = []
    runner.queue(RunState("SUCCEEDED", 0.01, "ds-jobs"))
    await tasks.poll_provider_run(provider_run_id=runs["jobs"]["id"])
    runner.states.clear()
    runner.queue(RunState("FAILED", 0.002, None))
    await tasks.poll_provider_run(provider_run_id=runs["naukri"]["id"])
    body = (await client.get(URL, headers=headers)).json()
    assert body["state"] == "succeeded"  # LinkedIn did
    lines = _lines(body)
    assert lines["linkedin"]["state"] == "succeeded"
    assert lines["naukri"]["state"] == "failed" and lines["naukri"]["reason"] == "failed"


# --------------------------------------------------------------------------- cooldowns


async def test_a_source_run_recently_is_skipped_with_its_reason_and_the_rest_run(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    _insert_run(runs_db, owner, "naukri", "succeeded", hours_ago=40 / 60)
    headers = _headers(accounts, tokens, owner)
    res = await client.post(URL, headers=headers)
    assert res.status_code == 202, res.text
    assert runner.started[1].actor == WELLFOUND_ACTOR and len(runner.started) == 2
    lines = _lines(res.json())
    assert lines["naukri"]["state"] == "skipped" and lines["naukri"]["reason"] == "cooldown"
    ran_at = _iso(lines["naukri"]["ran_at"])
    assert abs((utcnow() - ran_at).total_seconds() - 40 * 60) < 120
    assert _iso(lines["naukri"]["next_allowed_at"]) > utcnow() + timedelta(minutes=70)
    assert lines["linkedin"]["state"] == "running" and lines["wellfound"]["state"] == "running"
    # The skip is stored for the status (a reload shows it) but is not a run: it counts toward
    # no cooldown, and the real run stays Naukri's latest everywhere else.
    skip = next(r for r in runs_db.runs(owner) if r["status"] == "refused")
    assert skip["purpose"] == "naukri" and skip["error_kind"] == "cooldown"
    again = _lines((await client.get(URL, headers=headers)).json())
    assert again["naukri"]["state"] == "skipped" and again["naukri"]["reason"] == "cooldown"
    listed = {
        s["source"]: s
        for s in (await client.get("/api/v1/personal-sources", headers=headers)).json()["sources"]
    }
    assert listed["naukri"]["last_status"] == "succeeded" and listed["naukri"]["last_error"] is None
    usage = (await client.get("/api/v1/provider-usage", headers=headers)).json()
    assert [r["status"] for r in usage["runs"] if r["source"] == "naukri"] == ["succeeded"]


async def test_the_manual_cooldown_of_a_personal_source_is_two_hours(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    # Three hours ago: past the manual cooldown, inside the scheduled one (11.5 hours).
    _insert_run(runs_db, owner, "naukri", "succeeded", hours_ago=3)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    assert _lines(res.json())["naukri"]["state"] == "running"


async def test_linkedin_in_cooldown_does_not_stop_the_other_sources(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "wellfound")
    done = insert_run(runs_db, owner, "succeeded", cost="0.05", items=3, ingested=3)
    _age(runs_db, done, 2)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    assert lines["linkedin"]["state"] == "skipped" and lines["linkedin"]["reason"] == "cooldown"
    assert lines["wellfound"]["state"] == "running"
    assert [c.actor for c in runner.started] == [WELLFOUND_ACTOR]


async def test_when_nothing_can_start_the_click_is_refused_as_before_and_writes_nothing(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    done = insert_run(runs_db, owner, "succeeded", cost="0.05", items=3, ingested=3)
    _age(runs_db, done, 2)
    _insert_run(runs_db, owner, "naukri", "succeeded", hours_ago=1)
    _insert_run(runs_db, owner, "wellfound", "succeeded", hours_ago=1)
    before = len(runs_db.runs(owner))
    headers = _headers(accounts, tokens, owner)
    res = await client.post(URL, headers=headers)
    assert res.status_code == 429, res.text
    body = res.json()
    # Not LinkedIn's 4 hours left but the EARLIEST unlock: Naukri and Wellfound's two-hour
    # cooldowns, an hour from now.
    assert body["reason"] == "cooldown" and 3000 < body["retry_after"] <= 3600
    assert runner.started == [] and len(runs_db.runs(owner)) == before
    status = (await client.get(URL, headers=headers)).json()
    assert status["can_refresh"] is False and status["blocking_reason"] == "cooldown"
    unlock = _iso(status["next_allowed_at"])
    assert timedelta(minutes=50) < unlock - utcnow() <= timedelta(hours=1)
    assert _iso(body["next_allowed_at"]) - unlock < timedelta(seconds=5)


async def test_a_second_click_while_the_first_is_running_is_refused(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    headers = _headers(accounts, tokens, owner)
    assert (await client.post(URL, headers=headers)).status_code == 202
    assert len(runner.started) == 3
    res = await client.post(URL, headers=headers)
    assert res.status_code == 409 and res.json()["reason"] == "in_progress"
    assert len(runner.started) == 3


# --------------------------------------------------------------------------- cost and caps


async def test_the_plan_says_what_a_click_costs_before_it_is_made(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound", "unstop")
    res = await client.get(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 200, res.text
    body = res.json()
    lines = _plan(body)
    assert list(lines) == ["linkedin", "naukri", "wellfound", "unstop"]
    expected = float(service.estimate_usd(get_settings().collect_max_items))
    assert lines["linkedin"]["usd"] == pytest.approx(expected) and not lines["linkedin"]["up_to"]
    # A personal Apify source shows the most a run can cost (its own cap), as "up to".
    assert lines["naukri"]["usd"] == 0.05 and lines["naukri"]["up_to"] is True
    assert lines["wellfound"]["usd"] == 0.06 and lines["wellfound"]["up_to"] is True
    assert lines["unstop"]["usd"] == 0 and all(p["will_run"] for p in lines.values())
    assert body["plan"]["total_usd"] == pytest.approx(expected + 0.05 + 0.06)
    assert body["plan"]["budget_left_usd"] > body["plan"]["total_usd"]
    assert body["can_refresh"] is True
    # Reading the plan starts nothing and writes nothing.
    assert runner.started == [] and runs_db.runs(owner) == []


async def test_the_plan_and_the_click_run_what_fits_the_monthly_cap_in_order(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    # LinkedIn may take 0.25, Naukri 0.05: 0.30 fits, Wellfound's 0.06 would pass the cap.
    _caps(runs_db, owner, "0.25", "0.30")
    headers = _headers(accounts, tokens, owner)
    plan = _plan((await client.get(URL, headers=headers)).json())
    assert [(k, p["will_run"], p["reason"]) for k, p in plan.items()] == [
        ("linkedin", True, None),
        ("naukri", True, None),
        ("wellfound", False, "monthly_cap"),
    ]
    res = await client.post(URL, headers=headers)
    assert res.status_code == 202, res.text
    assert [(k, s["state"], s["reason"]) for k, s in _lines(res.json()).items()] == [
        ("linkedin", "running", None),
        ("naukri", "running", None),
        ("wellfound", "skipped", "monthly_cap"),
    ]
    assert len(runner.started) == 2
    # Never over the cap: what is committed is at most the month's cap.
    running = [float(r["max_charge_usd"]) for r in runs_db.runs(owner) if r["status"] == "running"]
    assert sum(running) <= 0.30


async def test_when_linkedin_does_not_fit_the_cheaper_sources_still_run(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    _caps(runs_db, owner, "0.05", "0.25")
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    # LinkedIn's estimate is above the 0.05 per-run cap; the two Apify sources' cost caps are
    # lowered to it and fit the month.
    assert (lines["linkedin"]["state"], lines["linkedin"]["reason"]) == ("skipped", "run_cap")
    assert lines["naukri"]["state"] == "running"
    assert lines["wellfound"]["state"] == "running"
    assert [c.actor for c in runner.started] == [NAUKRI_ACTOR, WELLFOUND_ACTOR]
    assert all(float(r["max_charge_usd"]) <= 0.05 for r in runs_db.runs(owner) if r["status"] == "running")


async def test_a_click_where_nothing_fits_is_the_old_refusal(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db)
    _caps(runs_db, owner, "0.05", "0.25")
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 409, res.text
    assert res.json()["reason"] == "run_cap"
    assert runner.started == [] and runs_db.runs(owner) == []


@pytest.mark.parametrize("case", ["no_key", "no_consent"])
async def test_a_missing_key_or_consent_starts_nothing_and_says_why(
    case: str,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    if case == "no_key":
        runs_db.execute("DELETE FROM app.provider_credentials WHERE owner_id = %s", (owner,))
    else:
        runs_db.execute(
            "UPDATE app.consents SET revoked_at = now(), end_reason = 'revoked' "
            "WHERE owner_id = %s AND purpose = 'provider_runs'",
            (owner,),
        )
    headers = _headers(accounts, tokens, owner)
    status = (await client.get(URL, headers=headers)).json()
    assert status["can_refresh"] is False and status["blocking_reason"] == case
    assert {p["reason"] for p in status["plan"]["sources"]} == {case}
    res = await client.post(URL, headers=headers)
    assert res.status_code == 409 and res.json()["reason"] == case
    assert runner.started == [] and runs_db.runs(owner) == []


# --------------------------------------------------------------------------- Unstop


async def test_unstop_is_read_for_this_student_only_and_privately(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    other = await _student(accounts, runs_db, "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    await client.post(URL, headers=_headers(accounts, tokens, owner))
    run_id = await _unstop_job(runs_db, owner)
    run = runs_db.run(run_id)
    assert run["status"] == "succeeded" and run["purpose"] == "unstop"
    assert run["ingested"] == 1 and run["apify_run_id"] is None
    assert len(_rows(runs_db, owner, "unstop")) == 1
    assert _rows(runs_db, other, "unstop") == []  # the other Student was not served
    # A repeat delivery of the job does nothing.
    await tasks.refresh_unstop(owner_id=owner, provider_run_id=run_id)
    assert len(_rows(runs_db, owner, "unstop")) == 1
    # Someone else's id cannot run it.
    await tasks.refresh_unstop(owner_id=other, provider_run_id=run_id)
    assert _rows(runs_db, other, "unstop") == []


async def test_unstop_within_an_hour_of_a_read_is_skipped(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    runs_db.execute(
        "UPDATE app.personal_sources SET last_served_at = now() - interval '20 minutes' "
        "WHERE owner_id = %s AND source = 'unstop'",
        (owner,),
    )
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    # LinkedIn started, so the click went ahead with Unstop skipped.
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    assert lines["unstop"]["state"] == "skipped" and lines["unstop"]["reason"] == "cooldown"
    assert runs_db.outbox(tasks.REFRESH_UNSTOP) == []


async def test_a_failed_unstop_read_fails_its_line_only_and_may_be_retried(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    board.set(FakeJobBoardClient(unstop=BoardFetchError("timeout")))  # type: ignore[arg-type]
    headers = _headers(accounts, tokens, owner)
    await client.post(URL, headers=headers)
    run_id = await _unstop_job(runs_db, owner)
    assert runs_db.run(run_id)["status"] == "failed" and runs_db.run(run_id)["error_kind"]
    status = (await client.get(URL, headers=headers)).json()
    assert _lines(status)["unstop"]["state"] == "failed"
    # A failed read never counts toward a cooldown: Unstop may be tried again.
    assert _plan(status)["unstop"]["will_run"] is True


async def test_unstop_turned_off_while_it_runs_keeps_nothing(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    await client.post(URL, headers=_headers(accounts, tokens, owner))
    runs_db.execute(
        "UPDATE app.personal_sources SET enabled = false WHERE owner_id = %s AND source = 'unstop'",
        (owner,),
    )
    run_id = await _unstop_job(runs_db, owner)
    assert runs_db.run(run_id)["status"] == "failed"
    assert _rows(runs_db, owner, "unstop", expired=None) == []


# --------------------------------------------------------------------------- the status


async def test_another_student_sees_only_their_own_refresh(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    other = await _student(accounts, runs_db)
    await client.post(URL, headers=_headers(accounts, tokens, owner))
    theirs = (await client.get(URL, headers=_headers(accounts, tokens, other))).json()
    assert theirs["state"] == "none" and theirs["sources"] == []
    assert list(_plan(theirs)) == ["linkedin"]


async def test_a_scheduled_linkedin_run_newer_than_the_click_is_the_status(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    headers = _headers(accounts, tokens, owner)
    await client.post(URL, headers=headers)
    runs_db.execute(
        "UPDATE app.provider_runs SET status = 'failed', error_kind = 'failed', "
        "finished_at = now(), created_at = now() - interval '9 hours' WHERE owner_id = %s",
        (owner,),
    )
    insert_run(runs_db, owner, "succeeded", cost="0.1", items=5, ingested=5)
    body = (await client.get(URL, headers=headers)).json()
    assert body["trigger"] == "scheduled" and body["state"] == "succeeded"
    assert list(_lines(body)) == ["linkedin"]


async def test_a_manual_naukri_run_pushes_the_scheduled_one_back_without_error(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    headers = _headers(accounts, tokens, owner)
    assert (await client.post(URL, headers=headers)).status_code == 202
    await _finish(runs_db, runner, owner, {"naukri": [naukri_item(1)]})
    manual = _purposes(runs_db, owner)["naukri"]
    assert manual["run_key"].startswith("refresh:") and manual["status"] == "succeeded"
    started = len(runner.started)
    runs_db.execute("DELETE FROM app.job_outbox")

    def scheduled() -> dict[str, Any]:
        return next(
            r for r in runs_db.runs(owner) if r["purpose"] == "naukri" and r["run_key"].startswith("naukri:")
        )

    # The sweep's job, inside the scheduled cooldown of the real manual run: refused, no error.
    await tasks.collect_naukri(owner_id=owner)
    assert scheduled()["status"] == "refused" and scheduled()["error_kind"] == "cooldown"
    assert len(runner.started) == started
    # A cooldown refusal does not use up the slot: the next sweep offers it again.
    runs_db.execute("DELETE FROM app.job_outbox")
    assert (await personal.sweep(utcnow())).get("naukri") == 1
    # And once the cooldown is over the same slot runs.
    _age(runs_db, manual["id"], 12)
    runs_db.execute("DELETE FROM app.job_outbox")
    await tasks.collect_naukri(owner_id=owner)
    assert len(runner.started) == started + 1
    assert scheduled()["status"] == "running"


@pytest.mark.parametrize(
    ("source", "minutes", "runs"),
    [
        ("naukri", 115, False),
        ("naukri", 125, True),
        ("wellfound", 115, False),
        ("wellfound", 125, True),
        ("unstop", 59, False),
        ("unstop", 61, True),
    ],
)
async def test_the_manual_cooldown_values_are_two_hours_and_one_hour(
    source: str,
    minutes: int,
    runs: bool,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, source)
    if source == "unstop":
        runs_db.execute(
            "UPDATE app.personal_sources SET last_served_at = now() - make_interval(mins => %s) "
            "WHERE owner_id = %s AND source = 'unstop'",
            (minutes, owner),
        )
    else:
        _insert_run(runs_db, owner, source, "succeeded", hours_ago=minutes / 60)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text  # LinkedIn always starts: the click goes on
    line = _lines(res.json())[source]
    if runs:
        assert line["state"] in ("running", "queued") and line["reason"] is None
    else:
        assert (line["state"], line["reason"]) == ("skipped", "cooldown")


# --------------------------------------------------------------------------- the monthly cap


def _spend(db: RunsDb, owner: uuid.UUID, usd: str) -> None:
    """Prior LinkedIn spend this month: a succeeded run seven hours back, or (early on the
    first of the month) right after the month began; the test is skipped in the few hours
    where neither is clear of LinkedIn's six-hour cooldown."""
    now = utcnow()
    since_month = now - service.month_start(now)
    if since_month < timedelta(hours=6, minutes=30):
        pytest.skip("too early in the UTC month to place spend clear of the cooldown")
    run_id = insert_run(db, owner, "succeeded", cost=usd, items=3, ingested=3)
    _age(db, run_id, min(7.0, since_month.total_seconds() / 3600 - 0.01))


async def test_linkedin_not_fitting_the_month_still_lets_naukri_and_wellfound_run(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound", "unstop")
    _caps(runs_db, owner, "0.25", "0.60")
    _spend(runs_db, owner, "0.40")  # 0.20 of the month is left
    headers = _headers(accounts, tokens, owner)
    body = (await client.get(URL, headers=headers)).json()
    plan = _plan(body)
    assert [(k, p["will_run"], p["reason"]) for k, p in plan.items()] == [
        ("linkedin", False, "monthly_cap"),
        ("naukri", True, None),
        ("wellfound", True, None),
        ("unstop", True, None),
    ]
    # Exact numbers: what the click would add (the two Apify caps; Unstop is free), and what
    # the month has left before it.
    assert body["plan"]["total_usd"] == pytest.approx(0.05 + 0.06)
    assert body["plan"]["budget_left_usd"] == pytest.approx(0.20)
    before_next = plan["linkedin"]["next_allowed_at"]
    res = await client.post(URL, headers=headers)
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    assert (lines["linkedin"]["state"], lines["linkedin"]["reason"]) == ("skipped", "monthly_cap")
    assert lines["naukri"]["state"] == "running" and lines["wellfound"]["state"] == "running"
    assert [c.actor for c in runner.started] == [NAUKRI_ACTOR, WELLFOUND_ACTOR]
    # The skipped LinkedIn row spent nothing and started no cooldown: the month has exactly
    # the two runs' caps committed on top of the earlier spend, and LinkedIn's next_allowed_at
    # is what it was.
    after = (await client.get(URL, headers=headers)).json()
    assert after["plan"]["budget_left_usd"] == pytest.approx(0.20 - 0.05 - 0.06)
    assert _plan(after)["linkedin"]["next_allowed_at"] == before_next
    # The status is the click: LinkedIn's skip is a line, not the click's run.
    skip = next(r for r in runs_db.runs(owner) if r["status"] == "refused")
    assert skip["purpose"] == "jobs" and after["run_id"] != str(skip["id"])
    assert after["state"] in ("running", "queued")


@pytest.mark.parametrize(("spent", "fits"), [("0.3500", True), ("0.3501", False)])
async def test_one_unit_over_the_monthly_cap_is_refused_exactly_at_the_line(
    spent: str,
    fits: bool,
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    _caps(runs_db, owner, "0.25", "0.60")
    _spend(runs_db, owner, spent)
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    linkedin = _lines(res.json())["linkedin"]
    assert (linkedin["state"] == "running") is fits
    assert linkedin["reason"] == (None if fits else "monthly_cap")


async def test_a_budget_partly_used_by_a_run_in_flight_counts(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    _caps(runs_db, owner, "0.25", "0.30")
    # A Wellfound run (the Student has it off, so it is not in the click) is in flight and
    # may still cost its 0.05 cap.
    _insert_run(runs_db, owner, "wellfound", "running", hours_ago=0.5)
    headers = _headers(accounts, tokens, owner)
    body = (await client.get(URL, headers=headers)).json()
    assert body["plan"]["budget_left_usd"] == pytest.approx(0.25)
    assert [(k, p["will_run"], p["reason"]) for k, p in _plan(body).items()] == [
        ("linkedin", True, None),  # 0.05 + 0.25 fits 0.30 exactly
        ("naukri", False, "monthly_cap"),
    ]
    res = await client.post(URL, headers=headers)
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    assert lines["linkedin"]["state"] == "running"
    assert (lines["naukri"]["state"], lines["naukri"]["reason"]) == ("skipped", "monthly_cap")


async def test_unstop_is_free_and_never_capped(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    _caps(runs_db, owner, "0.25", "0.25")
    _spend(runs_db, owner, "0.30")  # the month is already over its cap
    res = await client.post(URL, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    assert (lines["linkedin"]["state"], lines["linkedin"]["reason"]) == ("skipped", "monthly_cap")
    assert lines["unstop"]["state"] == "queued"
    assert runner.started == []
    assert runs_db.run(uuid.UUID(runs_db.outbox(tasks.REFRESH_UNSTOP)[0][2]["provider_run_id"]))[
        "max_charge_usd"
    ] == 0


# --------------------------------------------------------------------------- failures of one source


async def test_an_unexpected_failure_of_one_source_does_not_undo_the_others(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    real = service.start_provider_run

    async def flaky(owner_id: uuid.UUID, purpose: str, *args: Any, **kwargs: Any) -> Any:
        if purpose == "naukri":
            raise RuntimeError("boom")
        return await real(owner_id, purpose, *args, **kwargs)

    monkeypatch.setattr(service, "start_provider_run", flaky)
    headers = _headers(accounts, tokens, owner)
    res = await client.post(URL, headers=headers)
    assert res.status_code == 202, res.text  # never a 500 once LinkedIn has started
    lines = _lines(res.json())
    assert lines["linkedin"]["state"] == "running"
    assert (lines["naukri"]["state"], lines["naukri"]["reason"]) == ("failed", "start_error")
    assert lines["wellfound"]["state"] == "running"
    assert [c.actor for c in runner.started][1:] == [WELLFOUND_ACTOR]
    # The failed row spent nothing and starts no cooldown: Naukri may be tried again.
    row = _purposes(runs_db, owner)["naukri"]
    assert row["status"] == "failed" and row["apify_run_id"] is None
    plan = _plan((await client.get(URL, headers=headers)).json())
    assert plan["naukri"]["will_run"] is True


async def test_a_rejected_key_pauses_the_rest_of_the_click(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound")
    runner.start_error = ProviderKeyInvalid("rejected")
    headers = _headers(accounts, tokens, owner)
    res = await client.post(URL, headers=headers)
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    assert (lines["linkedin"]["state"], lines["linkedin"]["reason"]) == ("failed", "key_invalid")
    # LinkedIn's rejection paused the account: the sources after it are skipped for that.
    assert (lines["naukri"]["state"], lines["naukri"]["reason"]) == ("skipped", "paused")
    assert (lines["wellfound"]["state"], lines["wellfound"]["reason"]) == ("skipped", "paused")
    assert len(runner.started) == 1


# --------------------------------------------------------------------------- Unstop failures


async def test_the_admin_kill_switch_stops_the_unstop_refresh(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    headers = _headers(accounts, tokens, owner)
    runs_db.execute("UPDATE app.sources SET enabled = false WHERE id = 'unstop'")
    plan = _plan((await client.get(URL, headers=headers)).json())
    assert (plan["unstop"]["will_run"], plan["unstop"]["reason"]) == (False, "source_disabled")
    res = await client.post(URL, headers=headers)
    assert res.status_code == 202, res.text  # LinkedIn started
    line = _lines(res.json())["unstop"]
    assert (line["state"], line["reason"]) == ("skipped", "source_disabled")
    assert runs_db.outbox(tasks.REFRESH_UNSTOP) == []


async def test_the_kill_switch_thrown_after_the_click_stops_the_unstop_job(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    await client.post(URL, headers=_headers(accounts, tokens, owner))
    runs_db.execute("UPDATE app.sources SET enabled = false WHERE id = 'unstop'")
    run_id = await _unstop_job(runs_db, owner)
    run = runs_db.run(run_id)
    assert run["status"] == "failed" and run["error_kind"] == "source_disabled"
    assert board.fake.unstop_calls == 0 and _rows(runs_db, owner, "unstop", expired=None) == []


async def test_a_crash_after_the_unstop_row_is_running_fails_it_and_frees_the_next_click(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    board.set(FakeJobBoardClient(unstop=[_unstop("101", "Software Engineer Intern")]))
    headers = _headers(accounts, tokens, owner)
    await client.post(URL, headers=headers)

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("ingest exploded")

    monkeypatch.setattr(collection, "_serve_owner", boom)
    run_id = await _unstop_job(runs_db, owner)  # the job does not raise: it ends the row
    run = runs_db.run(run_id)
    assert run["status"] == "failed" and run["error_kind"] == "read_failed"
    assert run["finished_at"] is not None
    # A retry of the job leaves the finished row alone ...
    await tasks.refresh_unstop(owner_id=owner, provider_run_id=run_id)
    assert runs_db.run(run_id)["status"] == "failed"
    # ... and the Student is not blocked: a failed read counts toward no cooldown.
    status = (await client.get(URL, headers=headers)).json()
    assert _lines(status)["unstop"]["state"] == "failed"
    assert _plan(status)["unstop"]["will_run"] is True


async def test_the_reaper_fails_a_stuck_unstop_row_after_fifteen_minutes(
    accounts: AccountFactory, runs_db: RunsDb
) -> None:
    owner = await make_student(accounts, runs_db, key=False, provider_runs=False)

    def row(minutes: int) -> uuid.UUID:
        run_id = uuid.uuid7()
        runs_db.execute(
            "INSERT INTO app.provider_runs (id, owner_id, purpose, run_key, status, params, "
            "max_items, max_charge_usd, estimated_cost_usd, started_at, created_at) "
            "VALUES (%s, %s, 'unstop', %s, 'running', '{}'::jsonb, 180, 0, 0, "
            "now() - make_interval(mins => %s), now() - make_interval(mins => %s))",
            (run_id, owner, f"refresh:{owner}:{run_id}:unstop", minutes, minutes),
        )
        return run_id

    stuck, fresh = row(20), row(5)
    assert await service.reap_stale_runs() == 1
    assert runs_db.run(stuck)["status"] == "failed"
    assert runs_db.run(stuck)["error_kind"] == "read_stalled"
    assert runs_db.run(fresh)["status"] == "running"


async def test_an_unstop_read_serves_the_student_with_their_job_types_and_says_if_partial(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    board: Any,
) -> None:
    owner = await _student(accounts, runs_db, "unstop")
    runs_db.set_preferences(owner, ["Backend Developer"], ["Bengaluru, Karnataka, India"], ["full_time"])
    headers = _headers(accounts, tokens, owner)
    board.set(
        FakeJobBoardClient(
            unstop=BoardPage(
                [
                    _unstop("101", "Software Engineer Intern"),  # an internship: not asked for
                    _unstop("102", "Backend Developer"),  # untyped: kept
                ],
                complete=False,
            )
        )
    )
    assert runs_db.execute(
        "SELECT last_served_at FROM app.personal_sources WHERE owner_id = %s AND source = 'unstop'",
        (owner,),
    ) == [(None,)]
    await client.post(URL, headers=headers)
    run_id = await _unstop_job(runs_db, owner)
    titles = {r["title"] for r in _rows(runs_db, owner, "unstop")}
    assert titles == {"Backend Developer"}  # the Preferences job types applied
    served = runs_db.execute(
        "SELECT last_served_at FROM app.personal_sources WHERE owner_id = %s AND source = 'unstop'",
        (owner,),
    )[0][0]
    assert served is not None  # the Student is marked served
    run = runs_db.run(run_id)
    assert run["status"] == "succeeded" and run["hit_limit"] is True  # a partial read
    listed = {
        s["source"]: s
        for s in (await client.get("/api/v1/personal-sources", headers=headers)).json()["sources"]
    }
    assert listed["unstop"]["hit_limit"] is True
    # Once a later read has served the Student, the note is gone.
    runs_db.execute(
        "UPDATE app.personal_sources SET last_served_at = now() + interval '1 minute' "
        "WHERE owner_id = %s AND source = 'unstop'",
        (owner,),
    )
    listed = {
        s["source"]: s
        for s in (await client.get("/api/v1/personal-sources", headers=headers)).json()["sources"]
    }
    assert listed["unstop"]["hit_limit"] is False


# --------------------------------------------------------------------------- the status


async def test_waiting_lines_come_from_the_click_not_from_a_toggle_flipped_since(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    headers = _headers(accounts, tokens, owner)
    await client.post(URL, headers=headers)
    # Wellfound turned on after the click began, while it is still in flight: not part of it.
    _turn_on(runs_db, owner, "wellfound")
    runs_db.execute(
        "UPDATE app.personal_sources SET enabled_since = now() + interval '1 minute' "
        "WHERE owner_id = %s AND source = 'wellfound'",
        (owner,),
    )
    status = (await client.get(URL, headers=headers)).json()
    assert [s["source"] for s in status["sources"]] == ["linkedin", "naukri"]


# --------------------------------------------------------------------------- migration 0028


def _raw_run(
    db: RunsDb,
    owner: uuid.UUID,
    purpose: str,
    status: str,
    *,
    apify: str | None = None,
    charge: str = "0.05",
) -> uuid.UUID:
    run_id = uuid.uuid7()
    db.execute(
        "INSERT INTO app.provider_runs (id, owner_id, purpose, run_key, actor, status, "
        "apify_run_id, params, max_items, max_charge_usd, estimated_cost_usd, error_kind, "
        "finished_at) VALUES (%s, %s, %s, %s, %s, %s, %s, '{}'::jsonb, 30, %s, 0, "
        "CASE WHEN %s = 'refused' THEN 'cooldown' END, now())",
        (
            run_id,
            owner,
            purpose,
            f"test:{run_id}",
            None if purpose == "unstop" else NAUKRI_ACTOR,
            status,
            apify,
            charge,
            status,
        ),
    )
    return run_id


async def test_migration_0028_constraints_backfill_and_downgrade_with_data(
    accounts: AccountFactory, runs_db: RunsDb
) -> None:
    owner = accounts.create()
    # The new constraints: an Unstop refresh row has no Apify run and no charge ...
    _raw_run(runs_db, owner, "unstop", "succeeded", charge="0")
    # ... any other source still needs both.
    with pytest.raises(Exception, match="provider_runs_running_has_run_id_check"):
        _raw_run(runs_db, owner, "naukri", "succeeded", apify=None)
    with pytest.raises(Exception, match="provider_runs_caps_check"):
        _raw_run(runs_db, owner, "naukri", "refused", charge="0")
    naukri = _raw_run(runs_db, owner, "naukri", "succeeded", apify="fakerun-0028")
    assert runs_db.run(naukri)["hit_limit"] is False
    # Jobs for a downgrade to remove: the refresh job in the outbox and one waiting in the queue.
    runs_db.execute(
        "INSERT INTO app.job_outbox (id, task, key, args) VALUES (%s, %s, %s, '{}'::jsonb)",
        (uuid.uuid7(), tasks.REFRESH_UNSTOP, f"{tasks.REFRESH_UNSTOP}:test"),
    )
    with connect(runs_db.url) as conn:
        conn.execute("SET search_path TO app")
        conn.execute(
            "INSERT INTO app.procrastinate_jobs (queue_name, task_name, status, args) "
            "VALUES ('default', %s, 'todo', '{}')",
            (tasks.REFRESH_UNSTOP,),
        )
    await dispose_engine()
    cfg = alembic_config()
    try:
        await asyncio.to_thread(command.downgrade, cfg, "0027_personal_sources")
        assert runs_db.execute("SELECT count(*) FROM app.provider_runs WHERE purpose = 'unstop'") == [(0,)]
        assert runs_db.run(naukri)["purpose"] == "naukri"  # the others are kept
        assert runs_db.outbox(tasks.REFRESH_UNSTOP) == []
        assert runs_db.execute(
            "SELECT count(*) FROM app.procrastinate_jobs WHERE task_name = %s",
            (tasks.REFRESH_UNSTOP,),
        ) == [(0,)]
        assert runs_db.execute(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'app' AND "
            "((table_name = 'personal_sources' AND column_name = 'enabled_since') OR "
            "(table_name = 'provider_runs' AND column_name IN "
            "('hit_limit', 'window_from', 'oldest_posted_at')))"
        ) == [(0,)]
        # The old constraints are back.
        with pytest.raises(Exception, match="provider_runs_purpose_check"):
            _raw_run(runs_db, owner, "unstop", "succeeded", apify="fakerun-0027")
        with pytest.raises(Exception, match="provider_runs_running_has_run_id_check"):
            _raw_run(runs_db, owner, "naukri", "succeeded", apify=None)
        # Rows for the backfill of the upgrade: one on, one off.
        runs_db.execute(
            "INSERT INTO app.personal_sources (owner_id, source, enabled, updated_at) VALUES "
            "(%s, 'naukri', true, '2026-12-01T10:00:00Z'), "
            "(%s, 'wellfound', false, '2026-12-02T10:00:00Z')",
            (owner, owner),
        )
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    assert runs_db.execute(
        "SELECT source, enabled_since FROM app.personal_sources WHERE owner_id = %s ORDER BY source",
        (owner,),
    ) == [
        ("naukri", datetime.fromisoformat("2026-12-01T10:00:00+00:00")),
        ("wellfound", None),  # off rows stay NULL
    ]
    assert runs_db.run(naukri)["hit_limit"] is False and runs_db.run(naukri)["window_from"] is None
    _raw_run(runs_db, owner, "unstop", "succeeded", charge="0")  # accepted again
