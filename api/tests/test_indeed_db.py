"""Indeed India as a personal source (spec-indeed-source) against the test database: the toggle
and its 409 rules, the sweep, a run on the Student's own key (private rows, notes, no contact
data), isolation between Students, the window of the next run (from the last SUCCEEDED run),
Refresh now, expiry, and migration 0030 with data. Apify is the in-memory fake."""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from alembic import command
from httpx import AsyncClient

from app.adapters.apify.indeed_source import INDEED_ACTOR
from app.core import skills as core_skills
from app.core.clock import utcnow
from app.core.db import dispose_engine
from app.main import create_app
from app.modules.listings import personal, service, tasks
from app.ports import provider_runner as provider_runner_port
from app.ports.provider_runner import ProviderChargeBelowMinimum, RunState
from tests.conftest import AccountFactory, TokenFactory, alembic_config
from tests.fakes.provider_runner import FakeProviderRunner
from tests.listing_fixtures import ListingDb, listing_db  # noqa: F401 (fixture)
from tests.provider_run_fixtures import (  # noqa: F401 (fixtures)
    RunsDb,
    connect,
    make_student,
    master_key,
    runner,
    runs_db,
)
from tests.test_indeed_source import _item
from tests.test_personal_sources_db import (  # noqa: F401 (fixtures and helpers)
    _age_listing,
    _clear_outbox,
    _headers,
    _insert_run,
    _latest_run,
    _outbox_owners,
    _pin,
    _rows,
    _turn_off,
    _turn_on,
    personal_mappings,
)
from tests.test_refresh_sources_db import _age, _finish, _lines, _plan, _purposes, _student

pytestmark = pytest.mark.usefixtures("clean_jobs", "listing_db", "personal_mappings")

URL = "/api/v1/personal-sources"
REFRESH = "/api/v1/listings/refresh"
FAKE_EMAIL = "hr.desk@example.test"
FAKE_PHONE = "9000000002"


@pytest.fixture
def app(runner: FakeProviderRunner):
    saved = provider_runner_port._installed
    yield create_app(provider_runner=runner)
    provider_runner_port._installed = saved


def _days_ago(days: float) -> str:
    return (utcnow() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def indeed_item(n: int, **overrides: Any) -> dict[str, Any]:
    """An item shaped like valig/indeed-jobs-scraper's output, with synthetic contact data
    that must never be stored."""
    values: dict[str, Any] = {
        "key": f"f00dfeed{n:08d}",
        "url": f"https://in.indeed.com/viewjob?jk=f00dfeed{n:08d}",
        "jobUrl": f"http://in.indeed.com/job/backend-developer-f00dfeed{n:08d}",
        "title": "Backend Developer Fresher",
        "datePublished": _days_ago(1),
        "employer": {"name": f"Company {n}"},
        "description": {
            "text": "Build backend services in Python.\nExperience: 0-1 Years\n"
            f"Location: Hyderabad, Telangana\nMail {FAKE_EMAIL} or call {FAKE_PHONE}."
        },
        "jobTypes": {"JT": "Internship"},  # the default Student asked for internships
        "recruiterName": "Someone Private",
        "contactEmail": FAKE_EMAIL,
    }
    values.update(overrides)
    return _item(**values)


async def _collect(
    db: RunsDb,
    runner: FakeProviderRunner,
    owner: uuid.UUID,
    items: list[dict[str, Any]],
    *,
    states: tuple[str, ...] = ("SUCCEEDED",),
) -> uuid.UUID:
    """Turn Indeed on, run its collection job and poll the run through ``states``."""
    _turn_on(db, owner, "indeed")
    before = len(runner.started)
    await tasks.collect_indeed(owner_id=owner)
    row = _latest_run(db, owner, "indeed")
    if len(runner.started) == before:
        return row["id"]
    dataset = f"ds-{row['id']}"
    runner.datasets[dataset] = items
    runner.states.clear()
    runner.queue(*(RunState(s, 0.002, dataset if s == "SUCCEEDED" else None) for s in states))
    for _ in states:
        if db.run(row["id"])["status"] != "running":
            break
        await tasks.poll_provider_run(provider_run_id=row["id"])
    return row["id"]


def _shift(db: RunsDb, run_id: uuid.UUID, hours: float) -> None:
    """Move a run ``hours`` back under another key (a new slot, past the gate's cooldown)."""
    db.execute(
        "UPDATE app.provider_runs SET run_key = run_key || ':old:' || id::text, "
        "created_at = now() - make_interval(secs => %s), "
        "finished_at = now() - make_interval(secs => %s) WHERE id = %s",
        (hours * 3600, hours * 3600 - 5, run_id),
    )


def _input(runner: FakeProviderRunner) -> dict[str, Any]:
    (call,) = [c for c in runner.started if c.actor == INDEED_ACTOR][-1:]
    return call.run_input


# --------------------------------------------------------------------------- toggles


async def test_indeed_starts_off_with_its_estimate(
    client: AsyncClient, accounts: AccountFactory, tokens: TokenFactory, runs_db: RunsDb
) -> None:
    owner = await make_student(accounts, runs_db)
    res = await client.get(URL, headers=_headers(accounts, tokens, owner))
    sources = res.json()["sources"]
    assert [s["source"] for s in sources] == ["naukri", "wellfound", "indeed", "unstop"]
    indeed = sources[2]
    assert indeed["label"] == "Indeed" and indeed["enabled"] is False
    assert indeed["paid"] and indeed["incremental"] and indeed["cadence_hours"] == 24
    assert indeed["estimated_run_usd"] == pytest.approx(0.011)
    assert indeed["estimated_monthly_usd"] == pytest.approx(0.33)


@pytest.mark.parametrize("case", ["no_key", "no_consent"])
async def test_indeed_needs_a_key_and_consent(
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
    res = await client.put(f"{URL}/indeed", json={"enabled": True}, headers=headers)
    assert res.status_code == 409 and res.json()["reason"] == case, res.text
    assert runs_db.execute(
        "SELECT count(*) FROM app.personal_sources WHERE owner_id = %s", (owner,)
    ) == [(0,)]


async def test_turning_indeed_on_and_off_is_the_students_own(
    client: AsyncClient, accounts: AccountFactory, tokens: TokenFactory, runs_db: RunsDb
) -> None:
    owner = await make_student(accounts, runs_db)
    other = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    res = await client.put(f"{URL}/indeed", json={"enabled": True}, headers=headers)
    assert res.status_code == 200 and res.json()["enabled"] is True
    listed = (await client.get(URL, headers=headers)).json()["sources"]
    assert [s["source"] for s in listed if s["enabled"]] == ["indeed"]
    theirs = (await client.get(URL, headers=_headers(accounts, tokens, other))).json()
    assert not any(s["enabled"] for s in theirs["sources"])
    res = await client.put(f"{URL}/indeed", json={"enabled": False}, headers=headers)
    assert res.status_code == 200 and res.json()["enabled"] is False


# --------------------------------------------------------------------------- sweep and runs


async def test_the_sweep_starts_one_capped_indeed_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    _turn_on(runs_db, owner, "indeed")
    now = utcnow()
    assert (await personal.sweep(now)).get("indeed") == 1
    ((key, _, args),) = runs_db.outbox(tasks.COLLECT_INDEED)
    assert key == personal.job_key("indeed", owner, now)
    await tasks.collect_indeed(owner_id=uuid.UUID(args["owner_id"]))
    await tasks.collect_indeed(owner_id=owner)  # a repeat delivery: still one run
    (call,) = runner.started
    assert call.actor == INDEED_ACTOR
    # The first read of a search is the wide one: 300 jobs, about USD 0.03, under the 0.05 cap.
    assert call.max_charge_usd == 0.05 and call.max_items == 300
    assert call.run_input == {
        "country": "in",
        "title": 'fresher "Backend Developer" OR "Backend Developer intern"',
        "location": "Bengaluru",
        "limit": 300,
        "datePosted": "7",  # no earlier run: a week
    }
    row = _latest_run(runs_db, owner, "indeed")
    assert row["run_key"] == personal.run_key("indeed", owner, now)
    assert row["window_from"] == now.date() - timedelta(days=7)
    assert float(row["estimated_cost_usd"]) == pytest.approx(0.031)
    # Once a day: nothing more in this slot, a new job tomorrow.
    _clear_outbox(runs_db)
    assert await personal.sweep(now) == {}
    assert (await personal.sweep(now + timedelta(hours=24))).get("indeed") == 1


async def test_a_run_brings_private_listings_without_contact_data(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    other = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    low_pay = {"min": 5000, "max": 8000, "unitOfWork": "MONTH", "currencyCode": "INR"}
    items = [
        indeed_item(1),
        indeed_item(
            2,
            employer=None,
            baseSalary=low_pay,
            description={"text": "Python.\nA 2 year service bond applies.\nLocation: Pune"},
            location={"admin1Code": "MH", "admin3Code": "PNQ", "city": ""},
            jobUrl="https://careers.acme-corp.test/jobs/7",
        ),
        indeed_item(3, title="Senior Staff Backend Engineer"),
        indeed_item(4, title="Field Sales Executive"),
        indeed_item(5, expired=True),
    ]
    run_id = await _collect(runs_db, runner, owner, items, states=("RUNNING", "SUCCEEDED"))
    run = runs_db.run(run_id)
    assert run["status"] == "succeeded" and run["hit_limit"] is False
    ((_, _, counts),) = runs_db.ops(service.RUN_SUCCEEDED_EVENT)
    assert counts["too_senior"] == 1 and counts["not_tech"] == 1

    rows = _rows(runs_db, owner, "indeed")
    assert len(rows) == 2
    by_company = {r["company"]: r for r in rows}
    plain, anonymous = by_company["Company 1"], by_company["Company not shown"]
    for row in rows:
        assert row["source_job_id"].startswith(f"{owner.hex}:")
        assert row["visibility_owner_id"] == owner
        assert len(row["description"] or "") <= 500
        flat = repr(row)
        assert "example.test" not in flat
        assert FAKE_EMAIL not in flat and FAKE_PHONE not in flat and "Someone Private" not in flat
    assert plain["salary"] == "₹18,000 - ₹25,000 a month" and plain["flags"] == []
    assert plain["location"] == "Hyderabad, Telangana"
    assert (plain["experience_min_years"], plain["experience_max_years"]) == (0, 1)
    assert plain["url"].startswith("https://in.indeed.com/viewjob?jk=")
    assert anonymous["salary"] == "₹5,000 - ₹8,000 a month"
    assert sorted(anonymous["flags"]) == ["bond", "low_pay"]
    assert anonymous["location"] == "Pune"
    assert anonymous["url"] == "https://careers.acme-corp.test/jobs/7"
    assert runs_db.execute(
        "SELECT count(*) FROM app.listings WHERE source = 'indeed' "
        "AND visibility_owner_id IS NULL"
    ) == [(0,)]

    mine = _headers(accounts, tokens, owner)
    theirs = _headers(accounts, tokens, other)
    ids = {str(r["id"]) for r in rows}
    feed = (await client.get("/api/v1/listings", headers=mine)).json()["items"]
    assert {i["id"] for i in feed} >= ids
    flagged = next(i for i in feed if i["id"] == str(anonymous["id"]))
    assert sorted(flagged["flags"]) == ["bond", "low_pay"] and flagged["source"] == "indeed"
    assert next(i for i in feed if i["id"] == str(plain["id"]))["flags"] == []
    detail = (await client.get(f"/api/v1/listings/{anonymous['id']}", headers=mine)).json()
    assert sorted(detail["flags"]) == ["bond", "low_pay"]
    # Positive control: A's own search finds them; B's finds nothing of A's.
    found = await client.get("/api/v1/listings/search", params={"q": "Backend"}, headers=mine)
    assert {i["id"] for i in found.json()["items"]} & ids
    other_feed = (await client.get("/api/v1/listings", headers=theirs)).json()["items"]
    assert not {i["id"] for i in other_feed} & ids
    found = await client.get("/api/v1/listings/search", params={"q": "Backend"}, headers=theirs)
    assert found.status_code == 200 and not {i["id"] for i in found.json()["items"]} & ids
    for row in rows:
        res = await client.get(f"/api/v1/listings/{row['id']}", headers=theirs)
        assert res.status_code == 404


async def test_two_students_get_separate_rows_and_never_touch_each_other(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    a = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    b = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, a, [indeed_item(1)])
    (row_a,) = _rows(runs_db, a, "indeed")
    await _collect(runs_db, runner, b, [indeed_item(1)])
    (row_b,) = _rows(runs_db, b, "indeed")
    assert row_a["id"] != row_b["id"]
    (again_a,) = _rows(runs_db, a, "indeed")
    assert again_a["last_seen_at"] == row_a["last_seen_at"]
    assert again_a["expired_at"] is None and row_b["expired_at"] is None


async def test_a_repeat_updates_the_row_and_replaces_its_notes(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    bond = {"text": "Python.\nBond period: 2 years\nLocation: Pune"}
    run_id = await _collect(runs_db, runner, owner, [indeed_item(1, description=bond)])
    (row,) = _rows(runs_db, owner, "indeed")
    assert row["flags"] == ["bond"]
    _shift(runs_db, run_id, 25)
    await _collect(runs_db, runner, owner, [indeed_item(1, description={"text": "Python.\nLocation: Pune"})])
    (again,) = _rows(runs_db, owner, "indeed", expired=None)
    assert again["id"] == row["id"] and again["flags"] == []  # one row; the bond note went
    assert again["last_seen_at"] > row["last_seen_at"]


async def test_a_failed_indeed_run_keeps_nothing_and_is_not_retried(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    run_id = await _collect(runs_db, runner, owner, [indeed_item(1)], states=("FAILED",))
    assert runs_db.run(run_id)["status"] == "failed"
    assert _rows(runs_db, owner, "indeed", expired=None) == []
    _clear_outbox(runs_db)
    await personal.sweep(utcnow())
    assert runs_db.outbox(tasks.COLLECT_INDEED) == []
    assert len(runner.started) == 1


async def test_a_cap_below_the_actor_minimum_fails_without_spend_and_rests_a_week(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    _turn_on(runs_db, owner, "indeed")
    runner.start_error = ProviderChargeBelowMinimum("below", minimum_usd=0.5)
    await tasks.collect_indeed(owner_id=owner)
    (row,) = runs_db.runs(owner)
    assert row["status"] == "failed" and row["error_kind"] == "charge_below_minimum"
    assert await personal.sweep(utcnow() + timedelta(hours=25)) == {}


async def test_the_monthly_cap_refuses_an_indeed_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    runs_db.execute(
        "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) VALUES (%s, 0.25, 0.25)",
        (owner,),
    )
    _insert_run(runs_db, owner, "naukri", "succeeded", hours_ago=30)
    runs_db.execute("UPDATE app.provider_runs SET cost_usd = 0.24 WHERE owner_id = %s", (owner,))
    _turn_on(runs_db, owner, "indeed")
    await tasks.collect_indeed(owner_id=owner)
    assert runner.started == []
    row = _latest_run(runs_db, owner, "indeed")
    assert row["status"] == "refused" and row["error_kind"] == "monthly_cap"


async def test_toggling_off_mid_run_keeps_nothing(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    _turn_on(runs_db, owner, "indeed")
    await tasks.collect_indeed(owner_id=owner)
    row = _latest_run(runs_db, owner, "indeed")
    _turn_off(runs_db, owner, "indeed")
    runner.datasets["dsX"] = [indeed_item(1), indeed_item(2)]
    runner.queue(RunState("SUCCEEDED", 0.002, "dsX"))
    await tasks.poll_provider_run(provider_run_id=row["id"])
    assert _rows(runs_db, owner, "indeed", expired=None) == []


async def test_a_run_that_returns_its_limit_is_flagged(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    items = [indeed_item(n) for n in range(1, 301)]
    run_id = await _collect(runs_db, runner, owner, items)
    assert runs_db.run(run_id)["hit_limit"] is True
    listed = (await client.get(URL, headers=_headers(accounts, tokens, owner))).json()["sources"]
    assert next(s for s in listed if s["source"] == "indeed")["hit_limit"] is True


# --------------------------------------------------------------------------- the window


async def test_the_next_run_asks_for_the_time_since_the_last_succeeded_one(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    first = await _collect(runs_db, runner, owner, [indeed_item(1)])
    assert _input(runner)["datePosted"] == "7"
    # A day later (24 h past the cooldown): 25 hours of postings need the 3-day window.
    _shift(runs_db, first, 24)
    second = await _collect(runs_db, runner, owner, [indeed_item(2)])
    assert _input(runner)["datePosted"] == "3"
    assert runs_db.run(second)["window_from"] == utcnow().date() - timedelta(days=2)
    # A failed run changes nothing: the window is measured from the last SUCCEEDED run.
    _shift(runs_db, second, 100)
    failed = _insert_run(runs_db, owner, "indeed", "failed", error_kind="unavailable", hours_ago=25)
    assert failed is not None
    await _collect(runs_db, runner, owner, [indeed_item(3)])
    assert _input(runner)["datePosted"] == "7"  # 101 hours back


async def test_a_changed_search_reads_a_week_again(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    first = await _collect(runs_db, runner, owner, [indeed_item(1)])
    _shift(runs_db, first, 24)
    await _collect(runs_db, runner, owner, [indeed_item(2)])
    assert _input(runner)["datePosted"] == "3"
    # The same titles in other case and spacing are the same search ...
    runs_db.set_preferences(owner, ["backend  developer"], ["Bengaluru, Karnataka, India"], ["internship"])
    run_id = _latest_run(runs_db, owner, "indeed")["id"]
    _shift(runs_db, run_id, 24)
    await _collect(runs_db, runner, owner, [indeed_item(3)])
    assert _input(runner)["datePosted"] == "3"
    # ... other titles are a new one.
    runs_db.set_preferences(owner, ["Data Engineer"], ["Bengaluru, Karnataka, India"], ["internship"])
    _shift(runs_db, _latest_run(runs_db, owner, "indeed")["id"], 24)
    await _collect(runs_db, runner, owner, [indeed_item(4)])
    assert _input(runner)["datePosted"] == "7"
    assert 'fresher "Data Engineer"' in _input(runner)["title"]


async def test_turning_off_and_on_reads_a_week_again(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    first = await _collect(runs_db, runner, owner, [indeed_item(1)])
    _shift(runs_db, first, 24)
    _turn_off(runs_db, owner, "indeed")
    runs_db.execute(
        "UPDATE app.personal_sources SET enabled = true, enabled_since = now() "
        "WHERE owner_id = %s AND source = 'indeed'",
        (owner,),
    )
    await _collect(runs_db, runner, owner, [indeed_item(2)])
    assert _input(runner)["datePosted"] == "7"  # the old run is from before it was turned on


# --------------------------------------------------------------------------- Refresh now


async def test_the_plan_and_the_click_include_indeed(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "naukri", "wellfound", "indeed")
    headers = _headers(accounts, tokens, owner)
    plan = (await client.get(REFRESH, headers=headers)).json()
    assert list(_plan(plan)) == ["linkedin", "naukri", "wellfound", "indeed"]
    assert _plan(plan)["indeed"]["usd"] == 0.05 and _plan(plan)["indeed"]["up_to"] is True
    assert _plan(plan)["indeed"]["label"] == "Indeed"
    assert runner.started == []
    res = await client.post(REFRESH, headers=headers)
    assert res.status_code == 202, res.text
    assert [c.actor for c in runner.started][-1] == INDEED_ACTOR
    assert len(runner.started) == 4 and runner.started[-1].max_charge_usd == 0.05
    runs = _purposes(runs_db, owner)
    assert runs["indeed"]["run_key"] == f"{runs['jobs']['run_key']}:indeed"
    assert [s["source"] for s in res.json()["sources"]] == [
        "linkedin", "naukri", "wellfound", "indeed"
    ]
    await _finish(runs_db, runner, owner, {"indeed": [indeed_item(1), indeed_item(2)]})
    body = (await client.get(REFRESH, headers=headers)).json()
    assert _lines(body)["indeed"]["state"] == "succeeded" and _lines(body)["indeed"]["added"] == 2
    assert len(_rows(runs_db, owner, "indeed")) == 2
    # Its own 2-hour cooldown: a second click right away skips nothing it can start.
    again = await client.post(REFRESH, headers=headers)
    assert again.status_code in (409, 429), again.text


async def test_a_manual_refresh_asks_only_for_the_hours_since_the_last_run(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "indeed")
    first = await _collect(runs_db, runner, owner, [indeed_item(1)])
    _age(runs_db, first, 3)  # three hours ago: past the 2-hour manual cooldown
    runs_db.execute(
        "UPDATE app.provider_runs SET run_key = run_key || ':old' WHERE id = %s", (first,)
    )
    res = await client.post(REFRESH, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    assert _input(runner)["datePosted"] == "1"  # 4 hours of postings need one day


async def test_a_manual_refresh_inside_the_cooldown_skips_indeed_with_its_reason(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await _student(accounts, runs_db, "indeed", "naukri")
    await _collect(runs_db, runner, owner, [indeed_item(1)])
    res = await client.post(REFRESH, headers=_headers(accounts, tokens, owner))
    assert res.status_code == 202, res.text
    lines = _lines(res.json())
    assert lines["indeed"]["state"] == "skipped" and lines["indeed"]["reason"] == "cooldown"
    assert lines["naukri"]["state"] == "running"


# --------------------------------------------------------------------------- expiry


@pytest.mark.parametrize(
    ("posted_days", "seen_days", "expires"),
    [
        (20, 20, False),  # not returned by an incremental run is not gone
        (44, 44, False),
        (60, 1, True),  # posted more than 45 days ago, though just seen
        (None, 0, False),
        (None, 29, False),
        (None, 31, True),
    ],
)
async def test_indeed_rows_expire_by_age_never_by_not_being_returned(
    posted_days: float | None,
    seen_days: float,
    expires: bool,
    accounts: AccountFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, [indeed_item(1)])
    (row,) = _rows(runs_db, owner, "indeed")
    _age_listing(runs_db, row["id"], posted_days=posted_days, seen_days=seen_days)
    for n in range(5):
        _insert_run(runs_db, owner, "indeed", "succeeded", hours_ago=24 + n)
    await service.expire_listings()
    assert bool(_rows(runs_db, owner, "indeed", expired=True)) is expires


async def test_turning_indeed_off_expires_its_unpinned_rows_and_saved_ones_stay(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, [indeed_item(1), indeed_item(2)])
    kept, _ = _rows(runs_db, owner, "indeed")
    _pin(runs_db, kept["id"])
    res = await client.put(
        f"{URL}/indeed", json={"enabled": False}, headers=_headers(accounts, tokens, owner)
    )
    assert res.status_code == 200
    assert len(_rows(runs_db, owner, "indeed", expired=True)) == 1
    assert [r["id"] for r in _rows(runs_db, owner, "indeed")] == [kept["id"]]


# --------------------------------------------------------------------------- patch round (PR 46)


def _open_feed(db: RunsDb, owner: uuid.UUID) -> None:
    """Preferences that list every job (no place or type filter, threshold 0)."""
    db.set_preferences(owner, ["Backend Developer"], [], [])
    db.execute("UPDATE app.preferences SET threshold = 0 WHERE owner_id = %s", (owner,))
    db.execute(
        "INSERT INTO app.skill_profiles (owner_id, status, extracted_skills, added_skills, "
        "removed_skills, vocab_version) VALUES (%s, 'ready', %s, '{}', '{}', %s) "
        "ON CONFLICT (owner_id) DO NOTHING",
        (owner, ["python"], core_skills.VOCAB_VERSION),
    )


async def test_anonymous_postings_stay_separate_cards_and_hiding_one_keeps_the_other(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    _open_feed(runs_db, owner)
    anonymous = {"employer": {"name": None}, "title": "Backend Developer Fresher"}
    await _collect(runs_db, runner, owner, [indeed_item(1, **anonymous), indeed_item(2, **anonymous)])
    first, second = _rows(runs_db, owner, "indeed")
    assert first["company"] == second["company"] == "Company not shown"
    assert first["title"] == second["title"] and first["location"] == second["location"]
    assert first["fingerprint"] is None and second["fingerprint"] is None  # never merged
    headers = _headers(accounts, tokens, owner)
    params = {"show_below_threshold": "true"}
    both = {str(first["id"]), str(second["id"])}
    shown = (await client.get("/api/v1/feed", params=params, headers=headers)).json()["items"]
    assert {i["id"] for i in shown} == both
    res = await client.put(f"/api/v1/feed/hidden/{first['id']}", headers=headers)
    assert res.status_code == 204, res.text
    shown = (await client.get("/api/v1/feed", params=params, headers=headers)).json()["items"]
    assert {i["id"] for i in shown} == {str(second["id"])}


async def test_a_named_company_posting_still_has_a_fingerprint(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, [indeed_item(1)])
    (row,) = _rows(runs_db, owner, "indeed")
    assert row["fingerprint"] is not None


async def test_a_run_that_hit_its_limit_is_followed_by_a_wide_run_from_an_older_anchor(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    # A: the first read, 300 jobs wide, comes back short of its limit: a complete run.
    first = await _collect(runs_db, runner, owner, [indeed_item(1)])
    assert runs_db.run(first)["max_items"] == 300 and _input(runner)["limit"] == 300
    assert runs_db.run(first)["hit_limit"] is False
    _shift(runs_db, first, 100)
    # B: after a complete run, the usual 100 jobs; it returns all of them: cut off.
    second = await _collect(runs_db, runner, owner, [indeed_item(n) for n in range(10, 110)])
    assert runs_db.run(second)["max_items"] == 100 and _input(runner)["limit"] == 100
    assert _input(runner)["datePosted"] == "7"  # 101 hours back
    assert runs_db.run(second)["hit_limit"] is True
    _shift(runs_db, second, 24)
    # C: B may have left jobs behind, so C is wide again and starts at A, not at B (a window
    # from B, 25 hours back, would be the 3-day one: what B did not return would never be
    # asked for).
    third = await _collect(runs_db, runner, owner, [indeed_item(200)])
    assert _input(runner)["limit"] == 300 and _input(runner)["datePosted"] == "7"
    run = runs_db.run(third)
    assert run["max_items"] == 300 and float(run["estimated_cost_usd"]) == pytest.approx(0.031)
    assert run["window_from"] == utcnow().date() - timedelta(days=5)  # 101 h from A: 5 days
    assert run["hit_limit"] is False
    _shift(runs_db, third, 24)
    # D: after a complete run, back to 100 and the window from C alone.
    await _collect(runs_db, runner, owner, [indeed_item(201)])
    assert _input(runner)["limit"] == 100 and _input(runner)["datePosted"] == "3"


async def test_the_wide_run_is_cut_to_what_a_low_per_run_cap_pays_for(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    runs_db.execute(
        "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) VALUES (%s, 0.02, 1)",
        (owner,),
    )
    run_id = await _collect(runs_db, runner, owner, [indeed_item(1)])
    run = runs_db.run(run_id)
    assert run["status"] == "succeeded"
    assert run["max_items"] == 190 and _input(runner)["limit"] == 190
    assert float(run["estimated_cost_usd"]) == pytest.approx(0.02)


async def test_a_gap_longer_than_the_widest_window_reads_fourteen_days(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    first = await _collect(runs_db, runner, owner, [indeed_item(1)])
    _shift(runs_db, first, 24 * 20)  # the last good run is 20 days old
    second = await _collect(runs_db, runner, owner, [indeed_item(2)])
    # The actor's widest window is 14 days: older postings cannot be asked for (documented).
    assert _input(runner)["datePosted"] == "14"
    assert runs_db.run(second)["window_from"] == utcnow().date() - timedelta(days=14)
    assert _input(runner)["limit"] == 100


async def test_a_thin_scrape_keeps_the_notes_and_a_full_one_replaces_them(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    low_pay = {"min": 5000, "max": 8000, "unitOfWork": "MONTH", "currencyCode": "INR"}
    bond = {"text": "Python.\nBond period: 2 years\nLocation: Pune"}
    run_id = await _collect(
        runs_db, runner, owner, [indeed_item(1, description=bond, baseSalary=low_pay)]
    )
    (row,) = _rows(runs_db, owner, "indeed")
    assert sorted(row["flags"]) == ["bond", "low_pay"] and row["salary"]
    # No description and no pay this time: neither the pay text nor its notes are lost.
    _shift(runs_db, run_id, 25)
    run_id = await _collect(
        runs_db, runner, owner, [indeed_item(1, description={"text": ""}, baseSalary=None)]
    )
    (thin,) = _rows(runs_db, owner, "indeed")
    assert thin["id"] == row["id"] and thin["salary"] == row["salary"]
    assert sorted(thin["flags"]) == ["bond", "low_pay"]
    # A full scrape that states neither clears the notes (an empty array, not NULL).
    _shift(runs_db, run_id, 25)
    clean = {"text": "Python.\nLocation: Pune"}
    await _collect(
        runs_db,
        runner,
        owner,
        [indeed_item(1, description=clean, baseSalary={**low_pay, "min": 20000, "max": 30000})],
    )
    (full,) = _rows(runs_db, owner, "indeed")
    assert full["flags"] == [] and full["salary"] == "\u20b920,000 - \u20b930,000 a month"


async def test_a_students_indeed_rows_are_never_evicted(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    from app.core.db import get_sessionmaker
    from app.modules.listings import repo

    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, [indeed_item(1)])
    (row,) = _rows(runs_db, owner, "indeed")
    runs_db.execute("UPDATE app.listings SET relevance = 0 WHERE id = %s", (row["id"],))
    async with get_sessionmaker()() as session:
        assert await repo.evict_batch(session, batch=100) == 0
        await session.commit()
    assert [r["id"] for r in _rows(runs_db, owner, "indeed")] == [row["id"]]


async def test_indeed_serves_only_the_job_types_the_student_asked_for(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    runs_db.set_preferences(owner, ["Backend Developer"], ["Bengaluru, Karnataka, India"], ["full_time"])
    items = [
        indeed_item(1, jobTypes={"A": "Internship"}),  # an internship: not asked for
        indeed_item(2, jobTypes={"A": "Full-time"}),
        indeed_item(3, jobTypes={}, title="Backend Developer"),  # untyped: kept
        indeed_item(4, jobTypes={"A": "Full-time"}, title="Backend Developer Intern"),  # the title says intern
    ]
    await _collect(runs_db, runner, owner, items)
    assert _input(runner)["limit"] == 300
    kept = {r["source_job_id"].split(":")[1] for r in _rows(runs_db, owner, "indeed")}
    assert kept == {"f00dfeed00000002", "f00dfeed00000003"}
    ((_, _, counts),) = runs_db.ops(service.RUN_SUCCEEDED_EVENT)
    assert counts["job_type"] == 2 and counts["rejected"] == 2


async def test_a_pool_copy_of_an_indeed_job_is_dropped_and_never_superseded(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    from app.adapters.apify.indeed_source import indeed_item as mapped_item
    from app.core.db import get_sessionmaker
    from tests.listing_fixtures import draft

    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    item = indeed_item(1)
    mapped = mapped_item(item)
    assert mapped is not None
    pool = draft(
        77, title=mapped.title, company_raw=mapped.company_raw, location_raw=mapped.location_raw
    )
    async with get_sessionmaker()() as session:
        await service.ingest_drafts(session, [pool], collected_by=None)
        await session.commit()
    ((pool_id, pool_expired),) = runs_db.execute(
        "SELECT id, expired_at FROM app.listings WHERE source = 'linkedin'"
    )
    await _collect(runs_db, runner, owner, [item])
    assert _rows(runs_db, owner, "indeed", expired=None) == []  # the pool already has it
    assert runs_db.execute(
        "SELECT expired_at FROM app.listings WHERE id = %s", (pool_id,)
    ) == [(pool_expired,)]


async def test_another_students_feed_and_matches_never_show_indeed_rows(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    other = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    for student in (owner, other):
        _open_feed(runs_db, student)
    await _collect(runs_db, runner, owner, [indeed_item(1), indeed_item(2)])
    rows = _rows(runs_db, owner, "indeed")
    ids = {str(r["id"]) for r in rows}
    assert len(ids) == 2
    mine, theirs = _headers(accounts, tokens, owner), _headers(accounts, tokens, other)
    params = {"show_below_threshold": "true"}
    # Positive control: the owner's own feed lists them.
    feed = (await client.get("/api/v1/feed", params=params, headers=mine)).json()["items"]
    assert {i["id"] for i in feed} == ids
    for path, query in (("/api/v1/feed", params), ("/api/v1/matches", {})):
        res = await client.get(path, params=query, headers=theirs)
        assert res.status_code == 200, (path, res.text)
        assert not any(i in res.text for i in ids), path
        assert "Company 1" not in res.text and "Company 2" not in res.text, path
        assert "f00dfeed" not in res.text, path


def test_production_wiring_installs_the_indeed_mapping(runner: FakeProviderRunner) -> None:
    from app.adapters.apify import ApifyIndeedSource
    from app.ports import source_adapter as port

    saved_sources = dict(port._personal_sources)
    saved_runner = provider_runner_port._installed
    port._personal_sources.clear()
    try:
        create_app(provider_runner=runner)
        assert set(port._personal_sources) == set(port.APIFY_PERSONAL_SOURCES)
        mapping = port.get_personal_source("indeed")
        assert isinstance(mapping, ApifyIndeedSource) and mapping.actor == INDEED_ACTOR
    finally:
        port._personal_sources.clear()
        port._personal_sources.update(saved_sources)
        provider_runner_port._installed = saved_runner


# --------------------------------------------------------------------------- migration 0030


async def test_migration_0030_round_trip_with_data(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    other = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    await _collect(runs_db, runner, owner, [indeed_item(1), indeed_item(2)])
    naukri_run = _insert_run(runs_db, other, "naukri", "succeeded")
    _turn_on(runs_db, other, "naukri")
    runs_db.execute(
        "INSERT INTO app.job_outbox (id, task, key, args) VALUES (%s, %s, %s, '{}'::jsonb)",
        (uuid.uuid7(), tasks.COLLECT_INDEED, f"{tasks.COLLECT_INDEED}:test"),
    )
    pinned, _ = _rows(runs_db, owner, "indeed")
    _pin(runs_db, pinned["id"])
    # A pool Listing of another source, with a note of its own, rides through the round trip.
    from app.core.db import get_sessionmaker
    from tests.listing_fixtures import draft

    async with get_sessionmaker()() as session:
        await service.ingest_drafts(session, [draft(9)], collected_by=None)
        await session.commit()
    runs_db.execute("UPDATE app.listings SET flags = ARRAY['bond'] WHERE source = 'linkedin'")
    await dispose_engine()
    cfg = alembic_config()
    try:
        with pytest.raises(Exception, match="tracked Listings of Indeed"):
            await asyncio.to_thread(command.downgrade, cfg, "-1")
        _pin(runs_db, pinned["id"], 0)
        await asyncio.to_thread(command.downgrade, cfg, "-1")
        assert runs_db.execute("SELECT count(*) FROM app.sources WHERE id = 'indeed'") == [(0,)]
        assert runs_db.execute(
            "SELECT count(*) FROM app.listings WHERE source = 'indeed'"
        ) == [(0,)]
        assert runs_db.execute(
            "SELECT count(*) FROM app.provider_runs WHERE purpose = 'indeed'"
        ) == [(0,)]
        assert runs_db.execute(
            "SELECT count(*) FROM app.personal_sources WHERE source = 'indeed'"
        ) == [(0,)]
        assert runs_db.outbox(tasks.COLLECT_INDEED) == []
        assert runs_db.execute(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name = 'listings' AND column_name = 'flags'"
        ) == [(0,)]
        # The other personal sources are untouched, and the old checks are back.
        assert runs_db.run(naukri_run)["purpose"] == "naukri"
        with pytest.raises(Exception, match="provider_runs_purpose_check"):
            _insert_run(runs_db, owner, "indeed", "refused")
        with pytest.raises(Exception, match="personal_sources_source_check"):
            runs_db.execute(
                "INSERT INTO app.personal_sources (owner_id, source, enabled) "
                "VALUES (%s, 'indeed', true)",
                (owner,),
            )
        # Listings of other sources are untouched by the downgrade.
        assert runs_db.execute(
            "SELECT count(*) FROM app.listings WHERE source = 'linkedin'"
        ) == [(1,)]
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    # The column is back, empty (nothing is backfilled), and the pool Listing is still there.
    assert runs_db.execute(
        "SELECT count(*), count(flags) FROM app.listings WHERE source = 'linkedin'"
    ) == [(1, 0)]
    assert runs_db.execute("SELECT id, label, enabled FROM app.sources WHERE id = 'indeed'") == [
        ("indeed", "Indeed", True)
    ]
    assert runs_db.execute(
        "SELECT count(*) FROM app.personal_sources WHERE owner_id = %s AND source = 'naukri'",
        (other,),
    ) == [(1,)]


async def test_migration_0030_constraints(
    accounts: AccountFactory, runs_db: RunsDb, listing_db: ListingDb
) -> None:
    owner = accounts.create()
    _insert_run(runs_db, owner, "indeed", "refused")  # accepted as a purpose
    runs_db.execute(
        "INSERT INTO app.personal_sources (owner_id, source, enabled) VALUES (%s, 'indeed', true)",
        (owner,),
    )
    with pytest.raises(Exception, match="provider_runs_purpose_check"):
        _insert_run(runs_db, owner, "foundit", "refused")
    from app.modules.listings import service as svc
    from app.core.db import get_sessionmaker
    from tests.listing_fixtures import draft

    async with get_sessionmaker()() as session:
        await svc.ingest_drafts(session, [draft(5)], collected_by=None)
        await session.commit()
    runs_db.execute("UPDATE app.listings SET flags = ARRAY['low_pay', 'bond']")
    runs_db.execute("UPDATE app.listings SET flags = NULL")
    with pytest.raises(Exception, match="listings_flags_check"):
        runs_db.execute("UPDATE app.listings SET flags = ARRAY['scam']")
