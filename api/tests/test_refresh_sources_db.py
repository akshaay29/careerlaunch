"""Refresh now for every source (spec-refresh-incremental): one click starts LinkedIn plus a
run of each personal source the Student has on (Naukri, Wellfound, Unstop), each with its own
cooldown, in-flight check and cost cap, in that order and never past the monthly cap; a source
that cannot start is skipped with its reason; the status has one line per source and a plan
(the cost before the click). Apify is the in-memory fake."""

import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from app.core.clock import utcnow
from app.core.config import get_settings
from app.main import create_app
from app.modules.listings import personal, service, tasks
from app.ports import provider_runner as provider_runner_port
from app.ports.job_board import BoardFetchError
from app.ports.provider_runner import RunState
from tests.conftest import AccountFactory, TokenFactory
from tests.fakes.job_board import FakeJobBoardClient
from tests.fakes.provider_runner import FakeProviderRunner
from tests.listing_fixtures import ListingDb, listing_db  # noqa: F401 (fixture)
from tests.provider_run_fixtures import (  # noqa: F401 (fixtures)
    RunsDb,
    insert_run,
    make_student,
    master_key,
    runner,
    runs_db,
)
from tests.test_personal_sources_db import (  # noqa: F401 (fixtures and helpers)
    _insert_run,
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
    assert body["reason"] == "cooldown" and 3 * 3600 < body["retry_after"] <= 4 * 3600
    assert runner.started == [] and len(runs_db.runs(owner)) == before
    status = (await client.get(URL, headers=headers)).json()
    assert status["can_refresh"] is False and status["blocking_reason"] == "cooldown"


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
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await _student(accounts, runs_db, "naukri")
    _insert_run(runs_db, owner, "naukri", "succeeded", hours_ago=1)
    await tasks.collect_naukri(owner_id=owner)
    row = [r for r in runs_db.runs(owner) if r["purpose"] == "naukri"][-1]
    # The scheduled run is refused by the cooldown (a gate refusal: the next sweep retries).
    assert row["status"] == "refused" and row["error_kind"] in personal.GATE_REFUSALS
    assert runner.started == []
