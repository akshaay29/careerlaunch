"""spec-apify-key-pool (migration 0029): up to five Apify keys per Student, each stored like the
single key was, each with its own cap and month-to-date spend; a run goes on the first enabled,
healthy key whose budget covers it; a key Apify refuses falls through to the next one in the
same start; the pooled budget; user isolation; the previous release's endpoints on the primary
key; migration 0029 with data. Apify is the in-memory fake."""

import asyncio
import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from alembic import command
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.clock import utcnow
from app.core.db import dispose_engine, get_sessionmaker
from app.main import create_app
from app.modules.accounts import service as accounts_service
from app.modules.listings import service, tasks
from app.ports import provider_runner as provider_runner_port
from app.ports.provider_runner import ProviderKeyInvalid, ProviderRejected, RunState
from tests.conftest import AccountFactory, TokenFactory, alembic_config
from tests.fakes.provider_runner import FakeProviderRunner
from tests.listing_fixtures import listing_db  # noqa: F401 (fixture)
from tests.provider_run_fixtures import (  # noqa: F401 (fixtures)
    TOKEN,
    RunsDb,
    connect,
    insert_run,
    make_student,
    master_key,
    no_run_gate,
    runner,
    runs_db,
)

pytestmark = pytest.mark.usefixtures("clean_jobs", "listing_db", "no_run_gate")

TOKEN_2 = "apify_api_PoolSecondToken9876543210zyxwvQRS"  # ggignore -- fake test token
TOKEN_3 = "apify_api_PoolThirdToken1122334455667788aBCD"  # ggignore -- fake test token
TOKEN_4 = "apify_api_PoolFourthToken5566778899001122eFGH"  # ggignore -- fake test token
TOKEN_5 = "apify_api_PoolFifthToken3344556677889900iJKL"  # ggignore -- fake test token
TOKEN_6 = "apify_api_PoolSixthToken7788990011223344mNOP"  # ggignore -- fake test token
URL = "/api/v1/provider-keys"
PARAMS = {"role_titles": ["Backend Engineering Intern"], "locations": [], "job_types": []}


@pytest.fixture
def app(runner: FakeProviderRunner):
    saved = provider_runner_port._installed
    yield create_app(provider_runner=runner)
    provider_runner_port._installed = saved


def _headers(accounts: AccountFactory, tokens: TokenFactory, owner: uuid.UUID) -> dict:
    _, email, _ = accounts.row(owner)  # type: ignore[misc]
    return tokens.headers(tokens.token(owner, email))


async def _start(owner: uuid.UUID, day: str = "d1") -> service.RunOutcome:
    return await service.start_provider_run(
        owner, "jobs", PARAMS, run_key=f"collect:{owner}:{day}"
    )


async def _add(
    runner: FakeProviderRunner, owner: uuid.UUID, token: str, label: str | None = None
) -> accounts_service.KeyView:
    """Add a key through the service, as the endpoint does (each token its own Apify account)."""
    runner.user_ids[token] = f"user-{token[-8:]}"
    async with get_sessionmaker()() as session:
        view = await accounts_service.add_key(
            session, owner, SecretStr(token), runner.user_ids[token], label, utcnow()
        )
        await session.commit()
    return view


def _keys(db: RunsDb, owner: uuid.UUID) -> list[dict[str, Any]]:
    with connect(db.url) as conn:
        cur = conn.execute(
            "SELECT id, slot, label, enabled, status, exhausted_until, monthly_cap_usd, last4, "
            "ciphertext, provider_user_id FROM app.provider_credentials WHERE owner_id = %s "
            "ORDER BY slot",
            (owner,),
        )
        cols = [c.name for c in cur.description or ()]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _key_id(db: RunsDb, owner: uuid.UUID, slot: int) -> uuid.UUID:
    return next(k["id"] for k in _keys(db, owner) if k["slot"] == slot)


def _set_key(db: RunsDb, key_id: uuid.UUID, **values: Any) -> None:
    sets = ", ".join(f"{k} = %s" for k in values)
    db.execute(
        f"UPDATE app.provider_credentials SET {sets} WHERE id = %s", (*values.values(), key_id)
    )


def _spend(db: RunsDb, owner: uuid.UUID, key_id: uuid.UUID, cost: str) -> uuid.UUID:
    """A succeeded run of the Student that the given key paid for."""
    run_id = insert_run(db, owner, "succeeded", cost=cost)
    db.execute(
        "UPDATE app.provider_runs SET key_id = %s, account_ref = "
        "(SELECT provider_user_id FROM app.provider_credentials WHERE id = %s) WHERE id = %s",
        (key_id, key_id, run_id),
    )
    return run_id


def _pause(db: RunsDb, owner: uuid.UUID) -> tuple | None:
    rows = db.execute(
        "SELECT status, reason FROM app.provider_status WHERE owner_id = %s", (owner,)
    )
    return rows[0] if rows else None


# --------------------------------------------------------------------------- the endpoints


async def test_the_existing_key_is_key_one_and_nothing_secret_is_returned(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    resp = await client.get(URL, headers=_headers(accounts, tokens, owner))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["max_keys"] == 5 and body["usable_keys"] == 1
    (key,) = body["keys"]
    assert key["slot"] == 1 and key["is_primary"] and key["usable"] and key["enabled"]
    assert key["status"] == "ok" and key["last4"] == TOKEN[-4:]
    assert key["monthly_cap_usd"] == 4.0 and key["monthly_cap_is_default"] is True
    assert key["spent_usd"] == 0 and key["remaining_usd"] == 4.0
    assert body["budget_left_usd"] == 4.0 and body["monthly_cap_usd"] == 4.0
    assert body["next_key_id"] == key["id"]
    assert TOKEN not in resp.text and "ciphertext" not in resp.text


async def test_adding_keys_validates_stores_encrypted_and_never_returns_the_token(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    runner.user_ids[TOKEN_2] = "user-two"
    caplog.set_level(logging.DEBUG)
    resp = await client.post(
        URL, json={"token": f"  {TOKEN_2}  ", "label": " Second   account "}, headers=headers
    )
    assert resp.status_code == 201, resp.text
    key = resp.json()
    assert key["label"] == "Second account" and key["slot"] == 2 and key["is_primary"] is False
    assert key["last4"] == TOKEN_2[-4:] and key["usable"] is True
    assert TOKEN_2 not in resp.text and TOKEN_2 not in caplog.text
    assert TOKEN_2 in runner.validated  # Apify was asked first
    stored = _keys(runs_db, owner)[1]
    assert TOKEN_2.encode() not in bytes(stored["ciphertext"])
    async with get_sessionmaker()() as session:
        secret = await accounts_service.decrypt_key(session, owner, stored["id"])
    assert secret is not None and secret.get_secret_value() == TOKEN_2
    # A missing label becomes "Key <slot>".
    runner.user_ids[TOKEN_3] = "user-three"
    third = await client.post(URL, json={"token": TOKEN_3}, headers=headers)
    assert third.json()["label"] == "Key 3"
    listed = (await client.get(URL, headers=headers)).json()
    assert [k["slot"] for k in listed["keys"]] == [1, 2, 3]
    assert listed["usable_keys"] == 3 and listed["budget_left_usd"] == 12.0
    assert TOKEN_2 not in str(listed) and TOKEN_3 not in str(listed)


async def test_a_sixth_key_is_refused_before_apify_is_called(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    for token in (TOKEN_2, TOKEN_3, TOKEN_4, TOKEN_5):
        await _add(runner, owner, token)
    runner.validated.clear()
    runner.user_ids[TOKEN_6] = "user-six"
    resp = await client.post(
        URL, json={"token": TOKEN_6}, headers=_headers(accounts, tokens, owner)
    )
    assert resp.status_code == 409 and resp.json()["reason"] == "key_limit"
    assert runner.validated == [] and len(_keys(runs_db, owner)) == 5


async def test_the_same_apify_account_twice_is_refused(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    runner.user_ids[TOKEN_2] = "u1"  # the account make_student's key already belongs to
    resp = await client.post(
        URL, json={"token": TOKEN_2}, headers=_headers(accounts, tokens, owner)
    )
    assert resp.status_code == 409 and resp.json()["reason"] == "duplicate_key"
    assert len(_keys(runs_db, owner)) == 1


async def test_a_token_apify_rejects_or_a_bad_label_stores_nothing(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    runner.invalid_tokens.add(TOKEN_2)
    rejected = await client.post(URL, json={"token": TOKEN_2}, headers=headers)
    assert rejected.status_code == 422
    assert rejected.json()["errors"][0]["loc"] == ["body", "token"]
    assert TOKEN_2 not in rejected.text
    too_long = await client.post(URL, json={"token": TOKEN_3, "label": "x" * 41}, headers=headers)
    assert too_long.status_code == 422 and "label" in too_long.json()["errors"][0]["loc"]
    assert TOKEN_3 not in too_long.text
    bad_format = await client.post(URL, json={"token": "has space in it"}, headers=headers)
    assert bad_format.status_code == 422 and "has space in it" not in bad_format.text
    assert len(_keys(runs_db, owner)) == 1


async def test_adding_a_key_needs_consent_and_a_token(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = accounts.create()  # no consent
    resp = await client.post(
        URL, json={"token": TOKEN_2}, headers=_headers(accounts, tokens, owner)
    )
    assert resp.status_code == 403
    assert resp.json()["type"] == "/problems/consent-required"
    assert runner.validated == [] and _keys(runs_db, owner) == []
    assert (await client.get(URL)).status_code == 401


async def test_rename_disable_and_set_or_reset_a_cap(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    url = f"{URL}/{_key_id(runs_db, owner, 1)}"
    resp = await client.patch(
        url, json={"label": "Personal", "enabled": False, "monthly_cap_usd": 2.5}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    key = resp.json()
    assert key["label"] == "Personal" and key["enabled"] is False and key["usable"] is False
    assert key["monthly_cap_usd"] == 2.5 and key["monthly_cap_is_default"] is False
    # A disabled key is not pooled.
    pool = (await client.get(URL, headers=headers)).json()
    assert pool["usable_keys"] == 0 and pool["budget_left_usd"] == 0 and pool["next_key_id"] is None
    reset = await client.patch(url, json={"monthly_cap_usd": None, "enabled": True}, headers=headers)
    assert reset.json()["monthly_cap_is_default"] is True and reset.json()["monthly_cap_usd"] == 4.0
    assert _keys(runs_db, owner)[0]["monthly_cap_usd"] is None


async def test_a_bad_update_is_a_422_and_changes_nothing(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    url = f"{URL}/{_key_id(runs_db, owner, 1)}"
    for body in (
        {},
        {"label": ""},
        {"label": "x" * 41},
        {"monthly_cap_usd": 0.1},
        {"monthly_cap_usd": 101},
        {"slot": 3},
    ):
        resp = await client.patch(url, json=body, headers=headers)
        assert resp.status_code == 422, (body, resp.text)
    # Below the per-run cap: refused by the service.
    runs_db.execute(
        "INSERT INTO app.spend_caps (owner_id, per_run_usd, monthly_usd) VALUES (%s, 1.00, 4)",
        (owner,),
    )
    below = await client.patch(url, json={"monthly_cap_usd": 0.5}, headers=headers)
    assert below.status_code == 422
    assert below.json()["errors"][0]["loc"] == ["body", "monthly_cap_usd"]
    assert _keys(runs_db, owner)[0]["monthly_cap_usd"] is None
    assert _keys(runs_db, owner)[0]["label"] == "Main key"


async def test_removing_a_key_keeps_its_runs_with_no_key_and_the_last_removal_acts_as_no_key(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    first_id = _key_id(runs_db, owner, 1)
    spent_run = _spend(runs_db, owner, second.id, "0.30")
    assert (await client.delete(f"{URL}/{second.id}", headers=headers)).status_code == 204
    row = runs_db.run(spent_run)
    assert row["key_id"] is None and row["cost_usd"] == Decimal("0.300000")  # cost stays
    # A key that is gone (or never was yours) is a 404.
    assert (await client.delete(f"{URL}/{second.id}", headers=headers)).status_code == 404
    assert (await client.delete(f"{URL}/{first_id}", headers=headers)).status_code == 204
    pool = (await client.get(URL, headers=headers)).json()
    assert pool["keys"] == [] and pool["usable_keys"] == 0 and pool["next_key_id"] is None
    outcome = await _start(owner)
    assert outcome.status == "refused" and outcome.error_kind == "no_key"
    assert runner.started == []


async def test_validate_accepts_marks_invalid_and_reports_an_unavailable_provider(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    key_id = _key_id(runs_db, owner, 1)
    _set_key(runs_db, key_id, status="invalid")
    ok = await client.post(f"{URL}/{key_id}/validate", headers=headers)
    assert ok.status_code == 200 and ok.json()["status"] == "ok" and TOKEN in runner.validated
    assert _pause(runs_db, owner) is None
    runner.invalid_tokens.add(TOKEN)
    bad = await client.post(f"{URL}/{key_id}/validate", headers=headers)
    assert bad.status_code == 200 and bad.json()["status"] == "invalid"
    assert bad.json()["usable"] is False
    # It was the only usable key: the owner-level roll-up reads paused, as the old web expects.
    assert _pause(runs_db, owner) == ("paused", "key_invalid")
    runner.invalid_tokens.clear()
    runner.mode = "unavailable"
    down = await client.post(f"{URL}/{key_id}/validate", headers=headers)
    assert down.status_code == 503
    runner.mode = "valid"
    fixed = await client.post(f"{URL}/{key_id}/validate", headers=headers)
    assert fixed.json()["status"] == "ok" and _pause(runs_db, owner) is None


async def test_replacing_a_token_keeps_the_slot_label_and_cap_and_heals_the_key(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2, "Spare")
    _set_key(runs_db, second.id, status="invalid", monthly_cap_usd=Decimal("2.0"), enabled=False)
    before = _keys(runs_db, owner)[1]
    runner.user_ids[TOKEN_3] = "user-three"
    resp = await client.put(f"{URL}/{second.id}/token", json={"token": TOKEN_3}, headers=headers)
    assert resp.status_code == 200, resp.text
    key = resp.json()
    assert key["id"] == str(second.id) and key["slot"] == 2 and key["label"] == "Spare"
    assert key["status"] == "ok" and key["enabled"] is False  # enabled is the Student's choice
    assert key["monthly_cap_usd"] == 2.0 and key["last4"] == TOKEN_3[-4:]
    after = _keys(runs_db, owner)[1]
    assert after["ciphertext"] != before["ciphertext"]
    async with get_sessionmaker()() as session:
        secret = await accounts_service.decrypt_key(session, owner, second.id)
    assert secret is not None and secret.get_secret_value() == TOKEN_3
    assert TOKEN_3 not in resp.text
    # The same Apify account as another key is refused.
    runner.user_ids[TOKEN_4] = "u1"
    dup = await client.put(f"{URL}/{second.id}/token", json={"token": TOKEN_4}, headers=headers)
    assert dup.status_code == 409 and dup.json()["reason"] == "duplicate_key"


# --------------------------------------------------------------------------- isolation


async def test_nobody_can_list_touch_or_use_another_students_keys(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    a = await make_student(accounts, runs_db)
    b = await make_student(accounts, runs_db, key=False)
    second = await _add(runner, a, TOKEN_2)
    key_a = _key_id(runs_db, a, 1)
    hb = _headers(accounts, tokens, b)
    _spend(runs_db, a, key_a, "1.00")
    listed = (await client.get(URL, headers=hb)).json()
    assert listed["keys"] == [] and listed["budget_left_usd"] == 4.0
    for k in (key_a, second.id):
        patch = await client.patch(f"{URL}/{k}", json={"enabled": False}, headers=hb)
        assert patch.status_code == 404
        assert (await client.delete(f"{URL}/{k}", headers=hb)).status_code == 404
        assert (await client.post(f"{URL}/{k}/validate", headers=hb)).status_code == 404
        put = await client.put(f"{URL}/{k}/token", json={"token": TOKEN_3}, headers=hb)
        assert put.status_code == 404
    assert [k["enabled"] for k in _keys(runs_db, a)] == [True, True]
    assert runner.validated.count(TOKEN_3) == 0  # B's attempts never reached Apify
    # B's run can never be paid for with A's keys.
    outcome = await _start(b)
    assert outcome.status == "refused" and outcome.error_kind == "no_key"
    assert runner.started == []
    async with get_sessionmaker()() as session:
        assert await accounts_service.decrypt_key(session, b, key_a) is None
        with pytest.raises(Exception, match="No such key"):
            await accounts_service.get_key(session, b, key_a, utcnow())


# --------------------------------------------------------------------------- selection


async def test_a_run_goes_on_the_first_key_and_records_it(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    outcome = await _start(owner)
    assert outcome.status == "running"
    assert [c.token for c in runner.started] == [TOKEN]
    assert runs_db.run(outcome.run_id)["key_id"] == _key_id(runs_db, owner, 1)


async def test_a_key_without_budget_for_the_run_hands_it_to_the_next(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, _key_id(runs_db, owner, 1), "3.90")  # 0.10 left < 0.25
    outcome = await _start(owner)
    assert outcome.status == "running" and [c.token for c in runner.started] == [TOKEN_2]
    assert runs_db.run(outcome.run_id)["key_id"] == second.id


async def test_the_cap_is_per_key_and_a_key_own_cap_overrides_the_default(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    first_id = _key_id(runs_db, owner, 1)
    _set_key(runs_db, first_id, monthly_cap_usd=Decimal("0.30"))
    _spend(runs_db, owner, first_id, "0.10")  # 0.20 left on key 1
    outcome = await _start(owner)
    assert runs_db.run(outcome.run_id)["key_id"] == second.id
    # The exact boundary: 0.25 left covers a 0.25 run.
    _set_key(runs_db, first_id, monthly_cap_usd=Decimal("0.35"))
    again = await _start(owner, "d2")
    assert runs_db.run(again.run_id)["key_id"] == first_id


async def test_every_key_out_of_budget_is_a_monthly_cap_refusal_and_spends_nothing(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    for slot in (1, 2):
        _spend(runs_db, owner, _key_id(runs_db, owner, slot), "3.90")
    outcome = await _start(owner)
    assert outcome.status == "refused" and outcome.error_kind == "monthly_cap"
    assert runner.started == []


async def test_disabled_and_unhealthy_keys_are_skipped_and_none_left_says_so(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    _set_key(runs_db, _key_id(runs_db, owner, 1), enabled=False)
    outcome = await _start(owner)
    assert runs_db.run(outcome.run_id)["key_id"] == second.id
    _set_key(runs_db, second.id, status="invalid")
    refused = await _start(owner, "d2")
    assert refused.status == "refused" and refused.error_kind == "no_usable_key"


async def test_an_exhausted_key_is_skipped_until_its_cycle_ends(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    first_id = _key_id(runs_db, owner, 1)
    _set_key(runs_db, first_id, status="exhausted", exhausted_until=utcnow() + timedelta(days=3))
    outcome = await _start(owner)
    assert runs_db.run(outcome.run_id)["key_id"] == second.id
    # Once its end time has passed the key reads healthy again, with no action needed.
    _set_key(runs_db, first_id, exhausted_until=utcnow() - timedelta(minutes=1))
    again = await _start(owner, "d2")
    assert runs_db.run(again.run_id)["key_id"] == first_id


async def test_a_rollup_pause_counts_only_while_no_key_is_usable(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    first_id = _key_id(runs_db, owner, 1)
    _set_key(runs_db, first_id, status="exhausted", exhausted_until=utcnow() + timedelta(days=2))
    runs_db.execute(
        "INSERT INTO app.provider_status (owner_id, status, reason, exhausted_until) "
        "VALUES (%s, 'paused', 'credit_exhausted', now() + interval '2 days')",
        (owner,),
    )
    assert (await _start(owner)).error_kind == "exhausted"  # no key is usable: the roll-up holds
    # A race left a stale roll-up behind a key that is healthy: the key settles it.
    _set_key(runs_db, first_id, status="ok", exhausted_until=None)
    runs_db.execute(
        "UPDATE app.provider_status SET status = 'paused', reason = 'key_invalid', "
        "exhausted_until = NULL WHERE owner_id = %s",
        (owner,),
    )
    assert (await _start(owner, "d2")).status == "running"
    async with get_sessionmaker()() as session:
        assert (await service.provider_usage(session, owner)).status.status == "active"


async def test_the_selection_order_is_the_slot_order_not_the_age(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    third = await _add(runner, owner, TOKEN_3)
    runs_db.execute(
        "DELETE FROM app.provider_credentials WHERE owner_id = %s AND slot = 2", (owner,)
    )
    fourth = await _add(runner, owner, TOKEN_4)  # takes the free slot 2
    assert fourth.slot == 2 and third.slot == 3
    _spend(runs_db, owner, _key_id(runs_db, owner, 1), "3.90")
    outcome = await _start(owner)
    assert runs_db.run(outcome.run_id)["key_id"] == fourth.id


# --------------------------------------------------------------------------- fallback


async def test_a_rejected_key_is_marked_and_the_same_start_falls_through_to_the_next(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    runner.start_errors[TOKEN] = ProviderKeyInvalid("x")
    outcome = await _start(owner)
    assert outcome.status == "running"
    assert [c.token for c in runner.started] == [TOKEN, TOKEN_2]  # one call per key, no storm
    assert [k["status"] for k in _keys(runs_db, owner)] == ["invalid", "ok"]
    # One start: one row, on the key that ran, no owner-level pause (a key is still usable).
    (row,) = runs_db.runs(owner)
    assert row["key_id"] == second.id and row["status"] == "running"
    assert _pause(runs_db, owner) is None
    assert runs_db.ops("listings.provider_run_failed") == []


async def test_credit_exhausted_on_one_key_moves_on_and_remembers_until_the_cycle_end(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    runner.cycle_end = utcnow() + timedelta(days=9)
    runner.start_errors[TOKEN] = ProviderRejected("no credit", kind="credit")
    outcome = await _start(owner)
    assert outcome.status == "running"
    assert runs_db.run(outcome.run_id)["key_id"] == second.id
    first = _keys(runs_db, owner)[0]
    assert first["status"] == "exhausted"
    assert first["exhausted_until"] > utcnow() + timedelta(days=8)
    assert _pause(runs_db, owner) is None


@pytest.mark.parametrize(
    ("kind", "status"), [("permission", "not_permitted"), ("blocked", "blocked")]
)
async def test_other_rejections_mark_the_key_with_their_own_status(
    kind: str, status: str, accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    runner.start_errors[TOKEN] = ProviderRejected("x", kind=kind)  # type: ignore[arg-type]
    assert (await _start(owner)).status == "running"
    assert _keys(runs_db, owner)[0]["status"] == status


async def test_when_every_key_is_rejected_the_run_fails_like_today_and_each_key_was_tried_once(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    runner.start_error = ProviderKeyInvalid("x")  # type: ignore[assignment]
    outcome = await _start(owner)
    assert outcome.status == "failed" and outcome.error_kind == "key_invalid"
    assert [c.token for c in runner.started] == [TOKEN, TOKEN_2]
    assert [k["status"] for k in _keys(runs_db, owner)] == ["invalid", "invalid"]
    assert _pause(runs_db, owner) == ("paused", "key_invalid")
    runner.start_error = None
    refused = await _start(owner, "d2")
    assert refused.status == "refused" and refused.error_kind == "paused"
    assert len(runner.started) == 2


async def test_a_fallback_only_goes_to_a_key_whose_budget_covers_the_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, _key_id(runs_db, owner, 2), "3.90")  # key 2 cannot pay for a run
    runner.start_errors[TOKEN] = ProviderKeyInvalid("x")
    outcome = await _start(owner)
    assert outcome.status == "failed" and outcome.error_kind == "key_invalid"
    assert [c.token for c in runner.started] == [TOKEN]


async def test_a_rejection_of_a_key_replaced_meanwhile_does_not_mark_the_new_token(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    key_id = _key_id(runs_db, owner, 1)

    async def rejected_start(*args: Any, **kwargs: Any) -> str:
        # The Student saves a new token for the key while Apify is still answering.
        runs_db.execute(
            "UPDATE app.provider_credentials SET token_updated_at = now() + interval '1 second' "
            "WHERE id = %s",
            (key_id,),
        )
        raise ProviderKeyInvalid("old token")

    runner.start_run = rejected_start  # type: ignore[method-assign]
    outcome = await _start(owner)
    assert outcome.status == "failed"
    assert _keys(runs_db, owner)[0]["status"] == "ok" and _pause(runs_db, owner) is None


async def test_polling_uses_the_key_the_run_started_on(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, _key_id(runs_db, owner, 1), "3.90")
    outcome = await _start(owner)
    assert [c.token for c in runner.started] == [TOKEN_2]
    runner.states.clear()
    runner.queue(RunState("RUNNING", 0.01, None))
    await tasks.poll_provider_run(provider_run_id=outcome.run_id)
    assert runner.gets and all(token == TOKEN_2 for token, _ in runner.gets)


async def test_a_run_of_a_removed_key_cannot_be_polled_with_another_key(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, _key_id(runs_db, owner, 1), "3.90")
    outcome = await _start(owner)
    async with get_sessionmaker()() as session:
        await accounts_service.remove_key(session, owner, second.id)
        await session.commit()
    assert runs_db.run(outcome.run_id)["key_id"] is None
    await tasks.poll_provider_run(provider_run_id=outcome.run_id)
    row = runs_db.run(outcome.run_id)
    assert row["status"] == "failed" and row["error_kind"] == "no_key"
    assert runner.gets == []  # key 1's token was never used for it


# --------------------------------------------------------------------------- concurrency


async def test_two_clicks_at_once_never_overspend_one_key(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    _spend(runs_db, owner, _key_id(runs_db, owner, 1), "3.75")  # room for exactly one run
    first, second = await asyncio.gather(_start(owner, "a"), _start(owner, "b"))
    assert sorted([first.status, second.status]) == ["refused", "running"]
    assert len(runner.started) == 1
    refused = first if first.status == "refused" else second
    assert refused.error_kind == "monthly_cap"


async def test_two_clicks_at_once_use_two_keys_when_one_cannot_cover_both(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, _key_id(runs_db, owner, 1), "3.75")
    results = await asyncio.gather(_start(owner, "a"), _start(owner, "b"))
    assert [r.status for r in results] == ["running", "running"]
    assert sorted(c.token for c in runner.started) == sorted([TOKEN, TOKEN_2])


# --------------------------------------------------------------------------- budget and usage


async def test_usage_and_the_refresh_plan_show_per_key_spend_the_pooled_budget_and_the_key(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2, "Spare")
    first_id = _key_id(runs_db, owner, 1)
    _set_key(runs_db, second.id, monthly_cap_usd=Decimal("2.00"))
    _spend(runs_db, owner, first_id, "1.00")
    _spend(runs_db, owner, second.id, "0.50")
    usage = (await client.get("/api/v1/provider-usage", headers=headers)).json()
    by_label = {k["label"]: k for k in usage["keys"]}
    assert by_label["Main key"]["spent_usd"] == 1.0 and by_label["Main key"]["remaining_usd"] == 3.0
    assert by_label["Spare"]["spent_usd"] == 0.5 and by_label["Spare"]["monthly_cap_usd"] == 2.0
    assert usage["month"]["spent_usd"] == 1.5
    assert usage["month"]["budget_left_usd"] == 4.5 and usage["month"]["monthly_cap_usd"] == 6.0
    assert {r["key_label"] for r in usage["runs"]} == {"Main key", "Spare"}
    assert TOKEN not in str(usage) and TOKEN_2 not in str(usage)
    plan = (await client.get("/api/v1/listings/refresh", headers=headers)).json()["plan"]
    assert plan["budget_left_usd"] == 4.5 and plan["usable_keys"] == 2
    (linkedin,) = plan["sources"]
    assert linkedin["will_run"] is True and linkedin["key_label"] == "Main key"
    # With key 1 out of budget the plan names the next key.
    _spend(runs_db, owner, first_id, "2.80")
    plan = (await client.get("/api/v1/listings/refresh", headers=headers)).json()["plan"]
    assert plan["sources"][0]["key_label"] == "Spare"


async def test_the_old_default_monthly_cap_endpoint_is_every_keys_default(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    await _add(runner, owner, TOKEN_2)
    put = await client.put(
        "/api/v1/spend-caps", json={"per_run_usd": 0.25, "monthly_usd": 1.5}, headers=headers
    )
    assert put.status_code == 200
    pool = (await client.get(URL, headers=headers)).json()
    assert [k["monthly_cap_usd"] for k in pool["keys"]] == [1.5, 1.5]
    assert pool["monthly_cap_usd"] == 3.0 and pool["budget_left_usd"] == 3.0


# --------------------------------------------------------------------------- previous release


async def test_the_old_provider_key_endpoints_act_on_the_primary_key(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    await _add(runner, owner, TOKEN_2, "Spare")
    first_id = _key_id(runs_db, owner, 1)
    old = (await client.get("/api/v1/provider-key", headers=headers)).json()
    assert old["has_key"] is True and old["last4"] == TOKEN[-4:]
    runner.user_ids[TOKEN_3] = "user-three"
    put = await client.put("/api/v1/provider-key", json={"token": TOKEN_3}, headers=headers)
    assert put.status_code == 200 and put.json()["last4"] == TOKEN_3[-4:]
    keys = _keys(runs_db, owner)
    assert keys[0]["id"] == first_id and len(keys) == 2  # replaced in place
    assert keys[1]["label"] == "Spare" and keys[1]["last4"] == TOKEN_2[-4:]
    # DELETE removes the primary only.
    assert (await client.delete("/api/v1/provider-key", headers=headers)).status_code == 204
    assert [k["slot"] for k in _keys(runs_db, owner)] == [2]
    now = (await client.get("/api/v1/provider-key", headers=headers)).json()
    assert now["last4"] == TOKEN_2[-4:]
    assert (await client.delete("/api/v1/provider-key", headers=headers)).status_code == 204
    assert (await client.get("/api/v1/provider-key", headers=headers)).json()["has_key"] is False


# --------------------------------------------------------------------------- migration 0029


def test_the_table_keeps_forced_rls_and_the_pool_constraints(runs_db: RunsDb) -> None:
    assert runs_db.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE oid = 'app.provider_credentials'::regclass"
    ) == [(True, True)]
    names = {
        r[0]
        for r in runs_db.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'app.provider_credentials'::regclass"
        )
    }
    assert {
        "provider_credentials_owner_provider_key",
        "provider_credentials_slot_check",
        "provider_credentials_label_check",
        "provider_credentials_status_check",
        "provider_credentials_cap_check",
    } <= names


async def test_the_database_itself_limits_slots_labels_caps_and_statuses(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    key_id = _key_id(runs_db, owner, 1)
    for column, bad, constraint in (
        ("slot", 6, "provider_credentials_slot_check"),
        ("slot", 0, "provider_credentials_slot_check"),
        ("label", "x" * 41, "provider_credentials_label_check"),
        ("label", "", "provider_credentials_label_check"),
        ("status", "weird", "provider_credentials_status_check"),
        ("monthly_cap_usd", Decimal("0.10"), "provider_credentials_cap_check"),
        ("monthly_cap_usd", Decimal("101"), "provider_credentials_cap_check"),
    ):
        with pytest.raises(Exception, match=constraint):
            _set_key(runs_db, key_id, **{column: bad})
    # Two keys cannot share a slot.
    second = await _add(runner, owner, TOKEN_2)
    with pytest.raises(Exception, match="provider_credentials_owner_provider_key"):
        _set_key(runs_db, second.id, slot=1)


async def test_deleting_the_account_deletes_its_keys_and_runs(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, _key_id(runs_db, owner, 2), "0.10")
    runs_db.execute("DELETE FROM app.accounts WHERE id = %s", (owner,))
    assert runs_db.execute(
        "SELECT count(*) FROM app.provider_credentials WHERE owner_id = %s", (owner,)
    ) == [(0,)]
    assert runs_db.runs(owner) == []


async def test_migration_0029_backfills_with_data_and_downgrades_with_data(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    keyed = await make_student(accounts, runs_db)
    paused = await make_student(accounts, runs_db)
    keyless = accounts.create()
    await _add(runner, keyed, TOKEN_2)
    key_1 = _key_id(runs_db, keyed, 1)
    paused_key = _key_id(runs_db, paused, 1)
    runs_db.execute(
        "INSERT INTO app.provider_status (owner_id, status, reason) "
        "VALUES (%s, 'paused', 'key_invalid')",
        (paused,),
    )
    _set_key(runs_db, paused_key, status="invalid")
    run = _spend(runs_db, keyed, _key_id(runs_db, keyed, 2), "0.20")
    await dispose_engine()
    cfg = alembic_config()
    try:
        await asyncio.to_thread(command.downgrade, cfg, "0028_refresh_incremental")
        # Gone: the new columns and key_id; one key per Student again (the primary is kept).
        assert runs_db.execute(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'app' AND "
            "((table_name = 'provider_credentials' AND column_name IN ('slot', 'label', "
            "'enabled', 'status', 'exhausted_until', 'monthly_cap_usd', 'token_updated_at')) OR "
            "(table_name = 'provider_runs' AND column_name = 'key_id'))"
        ) == [(0,)]
        assert runs_db.execute(
            "SELECT id FROM app.provider_credentials WHERE owner_id = %s", (keyed,)
        ) == [(key_1,)]
        # The old one-key-per-owner rule is back.
        with pytest.raises(Exception, match="provider_credentials_owner_provider_key"):
            runs_db.execute(
                "INSERT INTO app.provider_credentials (id, owner_id, provider, ciphertext, "
                "key_version, last4, validated_at) SELECT gen_random_uuid(), owner_id, "
                "provider, ciphertext, key_version, last4, validated_at "
                "FROM app.provider_credentials WHERE owner_id = %s",
                (keyed,),
            )
        assert runs_db.execute(
            "SELECT status, reason FROM app.provider_status WHERE owner_id = %s", (paused,)
        ) == [("paused", "key_invalid")]
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    # Upgrade again: the key is key #1, healthy, enabled, "Main key"; runs are backfilled to
    # it; a paused Student's pause is on their key.
    rows = _keys(runs_db, keyed)
    assert [r["id"] for r in rows] == [key_1] and rows[0]["slot"] == 1
    assert rows[0]["label"] == "Main key" and rows[0]["enabled"] is True
    assert rows[0]["status"] == "ok" and rows[0]["monthly_cap_usd"] is None
    assert runs_db.run(run)["key_id"] == key_1
    assert _keys(runs_db, paused)[0]["status"] == "invalid"
    assert _keys(runs_db, keyless) == []
    assert runs_db.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE oid = 'app.provider_credentials'::regclass"
    ) == [(True, True)]
