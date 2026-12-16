"""spec-apify-key-pool, patch round for PR #46: spend follows the Apify account, the roll-up never
blocks a usable key, one lock order (spend, account, credential, run), no removal under a run in
flight, fallback edge cases, sticky keys for the personal sources, the 402 mapping, the guards on
checks and enabling, the old endpoints, and migration 0029 with data. Apify is the in-memory
fake."""

import asyncio
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from alembic import command
from httpx import AsyncClient
from pydantic import SecretStr

from app.core.clock import utcnow
from app.core.db import dispose_engine, get_sessionmaker
from app.core.errors import ConflictError, InvalidInputError
from app.main import create_app
from app.modules.accounts import service as accounts_service
from app.modules.listings import repo as listings_repo
from app.modules.listings import service, tasks
from app.ports.provider_runner import (
    ProviderKeyInvalid,
    ProviderRejected,
    ProviderUnavailable,
    RunState,
)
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
from tests.test_key_pool_db import (  # noqa: F401 (fixture app)
    TOKEN_2,
    TOKEN_3,
    TOKEN_4,
    TOKEN_5,
    TOKEN_6,
    URL,
    _add,
    _headers,
    _key_id,
    _keys,
    _pause,
    _set_key,
    _spend,
    _start,
    app,
)

pytestmark = pytest.mark.usefixtures("clean_jobs", "listing_db", "no_run_gate")


async def _fail_key(owner: uuid.UUID, key_id: uuid.UUID, reason: str = "key_invalid") -> bool:
    async with get_sessionmaker()() as session:
        done = await accounts_service.record_key_failure(
            session, owner, key_id, reason, None, since=None, now=utcnow()
        )
        await session.commit()
        return done


def _statuses(db: RunsDb, owner: uuid.UUID) -> list[str]:
    return [k["status"] for k in _keys(db, owner)]


# --------------------------------------------------------------------------- 1: budget by account


async def test_a_key_removed_and_added_again_keeps_its_accounts_spend(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, second.id, "3.90")
    assert (await client.delete(f"{URL}/{second.id}", headers=headers)).status_code == 204
    again = await _add(runner, owner, TOKEN_2)  # the same Apify account
    assert again.id != second.id
    pool = (await client.get(URL, headers=headers)).json()
    key = next(k for k in pool["keys"] if k["id"] == str(again.id))
    assert key["spent_usd"] == pytest.approx(3.9) and key["remaining_usd"] == pytest.approx(0.1)
    # So the run it cannot pay for goes to the key that can, not to a "fresh" budget.
    outcome = await _start(owner)
    assert runs_db.run(outcome.run_id)["key_id"] == _key_id(runs_db, owner, 1)
    # Another Apify account in the same place is a fresh budget.
    assert (await client.delete(f"{URL}/{again.id}", headers=headers)).status_code == 204
    other = await _add(runner, owner, TOKEN_3)
    pool = (await client.get(URL, headers=headers)).json()
    key = next(k for k in pool["keys"] if k["id"] == str(other.id))
    assert key["spent_usd"] == 0 and key["remaining_usd"] == pytest.approx(4.0)


async def test_replacing_a_token_with_another_account_starts_a_fresh_budget_and_the_same_keeps_it(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    _spend(runs_db, owner, second.id, "3.00")

    async def remaining() -> float:
        pool = (await client.get(URL, headers=headers)).json()
        return next(k for k in pool["keys"] if k["id"] == str(second.id))["remaining_usd"]

    runner.user_ids[TOKEN_3] = runner.user_ids[TOKEN_2]  # a new token of the same account
    same = await client.put(f"{URL}/{second.id}/token", json={"token": TOKEN_3}, headers=headers)
    assert same.status_code == 200, same.text
    assert await remaining() == pytest.approx(1.0)
    runner.user_ids[TOKEN_4] = "someone-else"
    other = await client.put(f"{URL}/{second.id}/token", json={"token": TOKEN_4}, headers=headers)
    assert other.status_code == 200, other.text
    assert await remaining() == pytest.approx(4.0)


async def test_a_scoped_token_without_an_account_id_is_counted_by_its_key(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    """The known gap (spec Risks): with no account id, only the key row identifies the spend,
    so removing and adding such a key again starts it fresh."""
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    async with get_sessionmaker()() as session:
        scoped = await accounts_service.add_key(
            session, owner, SecretStr(TOKEN_2), None, None, utcnow()
        )
        await session.commit()
    _spend(runs_db, owner, scoped.id, "3.90")
    pool = (await client.get(URL, headers=headers)).json()
    key = next(k for k in pool["keys"] if k["id"] == str(scoped.id))
    assert key["spent_usd"] == pytest.approx(3.9)
    other = next(k for k in pool["keys"] if k["id"] != str(scoped.id))
    assert other["spent_usd"] == 0  # the other key's budget is not touched


async def test_a_removed_keys_runs_still_count_in_the_month_and_have_no_label(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2, "Spare")
    _spend(runs_db, owner, second.id, "0.30")
    before = (await client.get("/api/v1/provider-usage", headers=headers)).json()
    assert before["month"]["spent_usd"] == pytest.approx(0.3)
    assert before["runs"][0]["key_label"] == "Spare"
    assert (await client.delete(f"{URL}/{second.id}", headers=headers)).status_code == 204
    after = (await client.get("/api/v1/provider-usage", headers=headers)).json()
    assert after["month"]["spent_usd"] == pytest.approx(0.3)  # the cost stays in the totals
    assert after["runs"][0]["key_id"] is None and after["runs"][0]["key_label"] is None
    assert [k["label"] for k in after["keys"]] == ["Main key"]


# --------------------------------------------------------------------------- 2: the roll-up


async def test_a_failure_waits_for_the_account_lock_and_then_sees_a_key_added_meanwhile(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    first = _key_id(runs_db, owner, 1)
    runner.user_ids[TOKEN_2] = "user-late"
    async with get_sessionmaker()() as adding:
        added = await accounts_service.add_key(
            adding, owner, SecretStr(TOKEN_2), "user-late", None, utcnow()
        )  # holds the account row until it commits
        failing = asyncio.create_task(_fail_key(owner, first))
        await asyncio.sleep(0.5)
        assert not failing.done()  # the failure takes the same lock first
        await adding.commit()
    assert await failing is True
    assert _statuses(runs_db, owner) == ["invalid", "ok"]
    assert _pause(runs_db, owner) is None  # key 2 is usable: no roll-up is left behind
    assert added.id == _key_id(runs_db, owner, 2)


async def test_the_last_usable_key_failing_writes_the_rollup_and_adding_one_clears_it(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    assert await _fail_key(owner, _key_id(runs_db, owner, 1)) is True
    assert _pause(runs_db, owner) == ("paused", "key_invalid")
    assert (await _start(owner)).error_kind == "paused"
    await _add(runner, owner, TOKEN_2)
    assert _pause(runs_db, owner) is None
    assert (await _start(owner, "d2")).status == "running"


# --------------------------------------------------------------------------- 3: key in use


async def test_a_key_with_a_run_in_flight_cannot_be_removed_until_it_ends(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    first = _key_id(runs_db, owner, 1)
    outcome = await _start(owner)
    assert outcome.status == "running"
    refused = await client.delete(f"{URL}/{first}", headers=headers)
    assert refused.status_code == 409 and refused.json()["reason"] == "key_in_use"
    old = await client.delete("/api/v1/provider-key", headers=headers)
    assert old.status_code == 409 and old.json()["reason"] == "key_in_use"
    assert [k["id"] for k in _keys(runs_db, owner)] == [first, second.id]
    # A key with no run on it is removable meanwhile, and the run is still polled with its key.
    assert (await client.delete(f"{URL}/{second.id}", headers=headers)).status_code == 204
    runner.queue(RunState("RUNNING", 0.01, None))
    await tasks.poll_provider_run(provider_run_id=outcome.run_id)
    assert runs_db.run(outcome.run_id)["status"] == "running"
    assert all(token == TOKEN for token, _ in runner.gets)
    # Once the run is over the key can go.
    runs_db.execute(
        "UPDATE app.provider_runs SET status = 'failed', finished_at = now() WHERE id = %s",
        (outcome.run_id,),
    )
    assert (await client.delete(f"{URL}/{first}", headers=headers)).status_code == 204


async def test_a_fresh_starting_row_blocks_removal_and_a_crashed_one_does_not(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    starting = insert_run(runs_db, owner, "starting")
    runs_db.execute("UPDATE app.provider_runs SET key_id = %s WHERE id = %s", (second.id, starting))
    blocked = await client.delete(f"{URL}/{second.id}", headers=headers)
    assert blocked.status_code == 409 and blocked.json()["reason"] == "key_in_use"
    runs_db.execute(
        "UPDATE app.provider_runs SET created_at = now() - interval '1 hour' WHERE id = %s",
        (starting,),
    )
    assert (await client.delete(f"{URL}/{second.id}", headers=headers)).status_code == 204


async def test_a_run_an_older_instance_started_has_no_key_and_is_polled_with_the_primary(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    run_id = insert_run(runs_db, owner, "running")
    runs_db.execute(
        "UPDATE app.provider_runs SET key_id = NULL, account_ref = NULL WHERE id = %s", (run_id,)
    )
    runner.queue(RunState("RUNNING", 0.01, None))
    await tasks.poll_provider_run(provider_run_id=run_id)
    row = runs_db.run(run_id)
    assert row["status"] == "running"
    assert runner.gets and all(token == TOKEN for token, _ in runner.gets)
    # Stamped, so its spend counts against the primary key from now on.
    assert row["key_id"] == _key_id(runs_db, owner, 1) and row["account_ref"] == "u1"


# --------------------------------------------------------------------------- 4: edges


async def test_a_key_deleted_while_the_fallback_moves_is_skipped_for_the_next(
    accounts: AccountFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    third = await _add(runner, owner, TOKEN_3)
    runner.start_errors[TOKEN] = ProviderKeyInvalid("x")
    real = listings_repo.update_run
    deleted: list[bool] = []

    async def update_run(session: Any, run_id: uuid.UUID, **values: Any) -> None:
        if values.get("key_id") == second.id and not deleted:
            deleted.append(True)  # the Student removes key 2 just before the move lands
            runs_db.execute("DELETE FROM app.provider_credentials WHERE id = %s", (second.id,))
        await real(session, run_id, **values)

    monkeypatch.setattr(listings_repo, "update_run", update_run)
    outcome = await _start(owner)
    assert deleted and outcome.status == "running"
    assert [c.token for c in runner.started] == [TOKEN, TOKEN_3]
    assert runs_db.run(outcome.run_id)["key_id"] == third.id


async def test_a_key_removed_between_the_gate_and_the_decrypt_falls_back_to_the_next(
    accounts: AccountFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    first = _key_id(runs_db, owner, 1)
    real = accounts_service.decrypt_key
    removed: list[bool] = []

    async def decrypt_key(session: Any, owner_id: uuid.UUID, key_id: uuid.UUID | None) -> Any:
        if key_id == first and not removed:
            removed.append(True)
            runs_db.execute("DELETE FROM app.provider_credentials WHERE id = %s", (first,))
        return await real(session, owner_id, key_id)

    monkeypatch.setattr(accounts_service, "decrypt_key", decrypt_key)
    outcome = await _start(owner)
    assert outcome.status == "running" and [c.token for c in runner.started] == [TOKEN_2]
    assert runs_db.run(outcome.run_id)["key_id"] == second.id


# --------------------------------------------------------------------------- 12: the chain


async def test_an_unreadable_key_hands_the_start_to_the_next_key(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    # Key 1 holds a blob sealed for another key row: it cannot be opened.
    runs_db.execute(
        "UPDATE app.provider_credentials SET ciphertext = "
        "(SELECT ciphertext FROM app.provider_credentials WHERE id = %s) WHERE id = %s",
        (second.id, _key_id(runs_db, owner, 1)),
    )
    outcome = await _start(owner)
    assert outcome.status == "running" and [c.token for c in runner.started] == [TOKEN_2]
    assert runs_db.run(outcome.run_id)["key_id"] == second.id
    assert _statuses(runs_db, owner) == ["ok", "ok"]  # unreadable is not Apify's verdict


async def test_the_chain_skips_a_disabled_and_an_unhealthy_middle_key(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    third = await _add(runner, owner, TOKEN_3)
    fourth = await _add(runner, owner, TOKEN_4)
    _set_key(runs_db, second.id, enabled=False)
    _set_key(runs_db, third.id, status="blocked")
    runner.start_errors[TOKEN] = ProviderKeyInvalid("x")
    outcome = await _start(owner)
    assert outcome.status == "running"
    assert [c.token for c in runner.started] == [TOKEN, TOKEN_4]
    assert runs_db.run(outcome.run_id)["key_id"] == fourth.id
    assert _statuses(runs_db, owner) == ["invalid", "ok", "blocked", "ok"]


async def test_a_chain_of_five_keys_tries_each_once_and_the_last_takes_the_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    tokens = [TOKEN, TOKEN_2, TOKEN_3, TOKEN_4, TOKEN_5]
    for token in tokens[1:]:
        await _add(runner, owner, token)
    for token in tokens[:4]:
        runner.start_errors[token] = ProviderKeyInvalid("x")
    outcome = await _start(owner)
    assert outcome.status == "running"
    assert [c.token for c in runner.started] == tokens
    assert _statuses(runs_db, owner) == ["invalid"] * 4 + ["ok"]
    assert _pause(runs_db, owner) is None
    assert runs_db.run(outcome.run_id)["key_id"] == _key_id(runs_db, owner, 5)


async def test_when_the_fifth_key_refuses_too_the_run_fails_once_and_the_rollup_is_written(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    tokens = [TOKEN, TOKEN_2, TOKEN_3, TOKEN_4, TOKEN_5]
    for token in tokens[1:]:
        await _add(runner, owner, token)
    runner.start_error = ProviderKeyInvalid("x")  # type: ignore[assignment]
    failed = await _start(owner)
    assert failed.status == "failed" and failed.error_kind == "key_invalid"
    assert [c.token for c in runner.started] == tokens  # five calls, no storm
    assert _statuses(runs_db, owner) == ["invalid"] * 5
    assert _pause(runs_db, owner) == ("paused", "key_invalid")


async def test_a_key_disabled_while_its_run_is_in_flight_still_finishes_the_poll(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    outcome = await _start(owner)
    _set_key(runs_db, _key_id(runs_db, owner, 1), enabled=False)
    runner.states.clear()
    runner.queue(RunState("SUCCEEDED", 0.02, "ds-x"))
    runner.datasets["ds-x"] = []
    await tasks.poll_provider_run(provider_run_id=outcome.run_id)
    assert runs_db.run(outcome.run_id)["status"] == "succeeded"
    assert all(token == TOKEN for token, _ in runner.gets)


@pytest.mark.parametrize(
    ("error", "status", "until"),
    [
        (ProviderKeyInvalid("x"), "invalid", False),
        (ProviderRejected("x", kind="credit"), "exhausted", True),
        (ProviderRejected("x", kind="permission"), "not_permitted", False),
    ],
)
async def test_a_rejection_while_polling_marks_only_that_key_and_writes_no_rollup(
    error: Exception,
    status: str,
    until: bool,
    accounts: AccountFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    await _add(runner, owner, TOKEN_2)
    runner.cycle_end = utcnow() + timedelta(days=5)
    outcome = await _start(owner)
    runner.get_error = error  # type: ignore[assignment]
    await tasks.poll_provider_run(provider_run_id=outcome.run_id)
    assert runs_db.run(outcome.run_id)["status"] == "failed"
    assert _statuses(runs_db, owner) == [status, "ok"]
    assert (_keys(runs_db, owner)[0]["exhausted_until"] is not None) is until
    assert _pause(runs_db, owner) is None
    runner.get_error = None
    assert (await _start(owner, "d2")).status == "running"  # key 2 takes the next one
    assert runner.started[-1].token == TOKEN_2


# --------------------------------------------------------------------------- 6: busy, not broken


async def test_a_busy_account_marks_no_key_pauses_nobody_and_the_next_key_takes_the_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    second = await _add(runner, owner, TOKEN_2)
    runner.start_errors[TOKEN] = ProviderRejected("memory", kind="limit")
    outcome = await _start(owner)
    assert outcome.status == "running" and runs_db.run(outcome.run_id)["key_id"] == second.id
    assert _statuses(runs_db, owner) == ["ok", "ok"] and _pause(runs_db, owner) is None
    assert runner.cycle_calls == 0


async def test_a_busy_only_key_fails_the_run_as_unavailable_and_changes_nothing_else(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    runner.start_error = ProviderRejected("memory", kind="limit")  # type: ignore[assignment]
    outcome = await _start(owner)
    assert outcome.status == "failed" and outcome.error_kind == "unavailable"
    assert _statuses(runs_db, owner) == ["ok"] and _pause(runs_db, owner) is None
    assert runner.cycle_calls == 0
    runner.start_error = None
    assert (await _start(owner, "d2")).status == "running"  # nothing was paused


async def test_a_busy_answer_while_polling_is_retried_not_failed(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    outcome = await _start(owner)
    runner.get_error = ProviderRejected("busy", kind="limit")  # type: ignore[assignment]
    with pytest.raises(ProviderUnavailable):
        await tasks.poll_provider_run(provider_run_id=outcome.run_id)
    assert runs_db.run(outcome.run_id)["status"] == "running"
    assert _statuses(runs_db, owner) == ["ok"] and _pause(runs_db, owner) is None


# --------------------------------------------------------------------------- 7, 8: guards


async def test_a_check_that_raced_a_token_replacement_records_nothing(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    key_id = _key_id(runs_db, owner, 1)
    async with get_sessionmaker()() as session:
        stamp = (await accounts_service.get_key(session, owner, key_id, utcnow())).token_updated_at
    runner.user_ids[TOKEN_2] = "the-new-account"
    async with get_sessionmaker()() as session:
        await accounts_service.replace_key_token(
            session, owner, key_id, SecretStr(TOKEN_2), "the-new-account", utcnow()
        )
        await session.commit()
    async with get_sessionmaker()() as session:
        # The answer was about the OLD token: rejected, or accepted for the old account.
        await accounts_service.mark_key_checked(
            session, owner, key_id, utcnow(), accepted=False, token_stamp=stamp
        )
        await accounts_service.mark_key_checked(
            session, owner, key_id, utcnow(), accepted=True, provider_user_id="u1", token_stamp=stamp
        )
        await session.commit()
    row = _keys(runs_db, owner)[0]
    assert row["status"] == "ok" and row["provider_user_id"] == "the-new-account"


async def test_a_validate_racing_a_token_replace_does_not_mark_the_new_key_invalid(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    key_id = _key_id(runs_db, owner, 1)

    async def rejected(token: SecretStr) -> Any:
        runs_db.execute(
            "UPDATE app.provider_credentials SET token_updated_at = now() + interval '1 second' "
            "WHERE id = %s",
            (key_id,),
        )
        raise ProviderKeyInvalid("the old token")

    runner.validate_token = rejected  # type: ignore[method-assign]
    resp = await client.post(f"{URL}/{key_id}/validate", headers=headers)
    assert resp.status_code == 200 and resp.json()["status"] == "ok"
    assert _statuses(runs_db, owner) == ["ok"] and _pause(runs_db, owner) is None


async def test_enabling_a_key_without_consent_resumes_nothing_and_enqueues_nothing(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    # Already enabled: PATCH enabled:true is no change and wakes nothing, consent or not.
    runs_db.execute("DELETE FROM app.job_outbox")
    same = await client.patch(f"{URL}/{second.id}", json={"enabled": True}, headers=headers)
    assert same.status_code == 200 and runs_db.outbox(tasks.COLLECT) == []
    assert (await client.patch(f"{URL}/{second.id}", json={"enabled": False}, headers=headers)).status_code == 200
    # Revoking the consent pauses the collection schedules; turning a key on must not undo it.
    assert (await client.delete("/api/v1/consents/provider_runs", headers=headers)).status_code == 204
    assert runs_db.execute("SELECT count(*) FROM app.schedules WHERE owner_id = %s", (owner,)) != [(0,)]
    runs_db.execute("DELETE FROM app.job_outbox")
    on = await client.patch(f"{URL}/{second.id}", json={"enabled": True}, headers=headers)
    assert on.status_code == 200 and on.json()["enabled"] is True
    assert runs_db.outbox(tasks.COLLECT) == []
    assert runs_db.execute(
        "SELECT count(*) FROM app.schedules WHERE owner_id = %s AND NOT paused", (owner,)
    ) == [(0,)]


async def test_a_key_turned_on_with_consent_resumes_the_schedule(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    assert (await client.patch(f"{URL}/{second.id}", json={"enabled": False}, headers=headers)).status_code == 200
    runs_db.execute("UPDATE app.schedules SET paused = true WHERE owner_id = %s", (owner,))
    on = await client.patch(f"{URL}/{second.id}", json={"enabled": True}, headers=headers)
    assert on.status_code == 200
    assert runs_db.execute(
        "SELECT count(*) FROM app.schedules WHERE owner_id = %s AND NOT paused", (owner,)
    ) != [(0,)]


# --------------------------------------------------------------------------- 9: old endpoints


async def test_the_old_put_refuses_an_account_that_is_another_key_and_the_old_delete_takes_only_the_primary(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    runner.user_ids[TOKEN_3] = runner.user_ids[TOKEN_2]  # the account of key 2
    dup = await client.put("/api/v1/provider-key", json={"token": TOKEN_3}, headers=headers)
    assert dup.status_code == 409 and dup.json()["reason"] == "duplicate_key"
    assert _keys(runs_db, owner)[0]["last4"].strip() == TOKEN[-4:]  # the primary is untouched
    # A new account replaces the primary in place; the second key stays.
    runner.user_ids[TOKEN_4] = "yet-another"
    ok = await client.put("/api/v1/provider-key", json={"token": TOKEN_4}, headers=headers)
    assert ok.status_code == 200 and len(_keys(runs_db, owner)) == 2
    assert (await client.delete("/api/v1/provider-key", headers=headers)).status_code == 204
    assert [k["id"] for k in _keys(runs_db, owner)] == [second.id]
    assert (await client.get("/api/v1/provider-key", headers=headers)).json()["has_key"] is True
    # The schedule is paused only when no key is left.
    assert (await client.delete(f"{URL}/{second.id}", headers=headers)).status_code == 204
    assert (await client.get("/api/v1/provider-key", headers=headers)).json()["has_key"] is False


# --------------------------------------------------------------------------- 10: caps


async def test_the_per_run_cap_cannot_rise_above_an_enabled_keys_own_cap(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    assert (await client.patch(f"{URL}/{second.id}", json={"monthly_cap_usd": 0.5}, headers=headers)).status_code == 200
    too_high = await client.put(
        "/api/v1/spend-caps", json={"per_run_usd": 1.0, "monthly_usd": 4.0}, headers=headers
    )
    assert too_high.status_code == 422
    assert too_high.json()["errors"][0]["loc"] == ["body", "per_run_usd"]
    exact = await client.put(
        "/api/v1/spend-caps", json={"per_run_usd": 0.5, "monthly_usd": 4.0}, headers=headers
    )
    assert exact.status_code == 200  # the boundary: equal to the key's cap is fine
    # A disabled key with a lower cap does not hold the per-run cap down.
    back = await client.put(
        "/api/v1/spend-caps", json={"per_run_usd": 0.25, "monthly_usd": 4.0}, headers=headers
    )
    assert back.status_code == 200
    off = await client.patch(
        f"{URL}/{second.id}", json={"enabled": False, "monthly_cap_usd": 0.3}, headers=headers
    )
    assert off.status_code == 200, off.text
    again = await client.put(
        "/api/v1/spend-caps", json={"per_run_usd": 1.0, "monthly_usd": 4.0}, headers=headers
    )
    assert again.status_code == 200


async def test_key_caps_at_the_boundaries_of_the_service(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    key_id = _key_id(runs_db, owner, 1)

    async def cap(value: str) -> None:
        async with get_sessionmaker()() as session:
            await accounts_service.update_key(
                session, owner, key_id, utcnow(), monthly_cap_usd=Decimal(value)
            )
            await session.commit()

    # The default per-run cap is 0.25: a key cap equal to it is the least that is allowed.
    await cap("0.25")
    await cap("100")
    assert _keys(runs_db, owner)[0]["monthly_cap_usd"] == Decimal("100.0000")
    for bad in ("0.2499", "100.0001", "0"):
        with pytest.raises(InvalidInputError):
            await cap(bad)
    outcome = await _start(owner)  # a key whose cap equals the run's charge can still run
    assert outcome.status == "running"
    await cap("0.25")
    again = await _start(owner, "d2")
    assert again.status == "refused" and again.error_kind == "monthly_cap"  # 0.25 is committed


# --------------------------------------------------------------------------- 16: add and limits


async def test_two_adds_racing_at_four_keys_store_exactly_one(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)
    for token in (TOKEN_2, TOKEN_3, TOKEN_4):
        await _add(runner, owner, token)

    async def add(token: str, account: str) -> Any:
        async with get_sessionmaker()() as session:
            try:
                view = await accounts_service.add_key(
                    session, owner, SecretStr(token), account, None, utcnow()
                )
                await session.commit()
                return view
            except ConflictError as exc:
                return exc

    results = await asyncio.gather(add(TOKEN_5, "acct-5"), add(TOKEN_6, "acct-6"))
    refused = [r for r in results if isinstance(r, ConflictError)]
    assert len(refused) == 1 and refused[0].extra == {"reason": "key_limit"}
    assert len(_keys(runs_db, owner)) == 5
    assert sorted(k["slot"] for k in _keys(runs_db, owner)) == [1, 2, 3, 4, 5]


async def test_two_adds_of_the_same_account_racing_store_one(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db)

    async def add(token: str) -> Any:
        async with get_sessionmaker()() as session:
            try:
                view = await accounts_service.add_key(
                    session, owner, SecretStr(token), "same-account", None, utcnow()
                )
                await session.commit()
                return view
            except ConflictError as exc:
                return exc

    results = await asyncio.gather(add(TOKEN_2), add(TOKEN_3))
    refused = [r for r in results if isinstance(r, ConflictError)]
    assert len(refused) == 1 and refused[0].extra == {"reason": "duplicate_key"}
    assert len(_keys(runs_db, owner)) == 2


async def test_apify_down_on_add_is_a_503_and_stores_nothing(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    runner.mode = "unavailable"
    resp = await client.post(URL, json={"token": TOKEN_2}, headers=_headers(accounts, tokens, owner))
    assert resp.status_code == 503 and TOKEN_2 not in resp.text
    assert len(_keys(runs_db, owner)) == 1


async def test_replacing_a_token_without_consent_is_a_403_and_changes_nothing(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    assert (await client.delete("/api/v1/consents/provider_runs", headers=headers)).status_code == 204
    before = _keys(runs_db, owner)[0]
    resp = await client.put(
        f"{URL}/{before['id']}/token", json={"token": TOKEN_2}, headers=headers
    )
    assert resp.status_code == 403 and resp.json()["type"] == "/problems/consent-required"
    assert TOKEN_2 not in runner.validated
    assert _keys(runs_db, owner)[0]["last4"] == before["last4"]


async def test_a_key_sealed_with_a_retired_master_key_needs_reentry_until_replaced(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    runs_db.execute("UPDATE app.provider_credentials SET key_version = 99 WHERE id = %s", (second.id,))
    listed = (await client.get(URL, headers=headers)).json()
    key = next(k for k in listed["keys"] if k["id"] == str(second.id))
    assert key["status"] == "needs_reentry" and key["usable"] is False
    assert listed["usable_keys"] == 1
    outcome = await _start(owner)  # the healthy key runs meanwhile
    assert runs_db.run(outcome.run_id)["key_id"] == _key_id(runs_db, owner, 1)
    runner.user_ids[TOKEN_3] = runner.user_ids[TOKEN_2]
    fixed = await client.put(f"{URL}/{second.id}/token", json={"token": TOKEN_3}, headers=headers)
    assert fixed.status_code == 200
    assert fixed.json()["status"] == "ok" and fixed.json()["usable"] is True
    assert (await client.get(URL, headers=headers)).json()["usable_keys"] == 2


async def test_keys_without_an_account_id_are_all_allowed(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    runner.user_ids[TOKEN_2] = None  # a scoped token: Apify gives no account id
    runner.user_ids[TOKEN_3] = None
    one = await client.post(URL, json={"token": TOKEN_2}, headers=headers)
    two = await client.post(URL, json={"token": TOKEN_3}, headers=headers)
    assert one.status_code == 201 and two.status_code == 201  # nothing to compare: no duplicate
    assert [k["provider_user_id"] for k in _keys(runs_db, owner)] == ["u1", None, None]


# --------------------------------------------------------------------------- 13: refresh now


@pytest.mark.usefixtures("personal_mappings")
async def test_refresh_across_two_keys_runs_each_source_on_the_key_with_budget(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    from tests.test_personal_sources_db import _turn_on

    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    headers = _headers(accounts, tokens, owner)
    second = await _add(runner, owner, TOKEN_2)
    first = _key_id(runs_db, owner, 1)
    for source in ("naukri", "wellfound", "indeed"):
        _turn_on(runs_db, owner, source)
    # Key 1 has the budget for exactly two of the four runs: LinkedIn (0.25) and Naukri (0.05)
    # leave it 0.02, less than Wellfound (0.06) or Indeed (0.05) needs.
    _set_key(runs_db, first, monthly_cap_usd=Decimal("0.32"))
    body = (await client.get("/api/v1/listings/refresh", headers=headers)).json()
    plan = {line["source"]: line for line in body["plan"]["sources"]}
    assert list(plan) == ["linkedin", "naukri", "wellfound", "indeed"]
    assert [plan[s]["key_id"] for s in plan] == [str(first)] * 2 + [str(second.id)] * 2
    assert [plan[s]["key_label"] for s in plan] == ["Main key"] * 2 + ["Key 2"] * 2
    assert all(line["will_run"] for line in plan.values())
    assert body["plan"]["usable_keys"] == 2
    # The pooled budget is read before this click's own reservations: 0.32 + 4.00.
    assert body["plan"]["budget_left_usd"] == pytest.approx(4.32)
    click = await client.post("/api/v1/listings/refresh", headers=headers)
    assert click.status_code == 202, click.text
    by_purpose = {r["purpose"]: r for r in runs_db.runs(owner)}
    assert by_purpose["jobs"]["key_id"] == first and by_purpose["naukri"]["key_id"] == first
    assert by_purpose["wellfound"]["key_id"] == second.id
    assert by_purpose["indeed"]["key_id"] == second.id
    assert [c.token for c in runner.started] == [TOKEN, TOKEN, TOKEN_2, TOKEN_2]
    after = (await client.get("/api/v1/listings/refresh", headers=headers)).json()
    assert after["plan"]["budget_left_usd"] == pytest.approx(0.02 + 4.00 - 0.11)


async def test_refresh_with_no_usable_key_says_so_in_the_plan_and_the_click(
    client: AsyncClient,
    accounts: AccountFactory,
    tokens: TokenFactory,
    runs_db: RunsDb,
    runner: FakeProviderRunner,
) -> None:
    owner = await make_student(accounts, runs_db)
    headers = _headers(accounts, tokens, owner)
    _set_key(runs_db, _key_id(runs_db, owner, 1), enabled=False)
    body = (await client.get("/api/v1/listings/refresh", headers=headers)).json()
    assert body["plan"]["usable_keys"] == 0 and body["plan"]["budget_left_usd"] == 0
    (linkedin,) = body["plan"]["sources"]
    assert linkedin["will_run"] is False and linkedin["reason"] == "no_usable_key"
    assert body["can_refresh"] is False and body["blocking_reason"] == "no_usable_key"
    click = await client.post("/api/v1/listings/refresh", headers=headers)
    assert click.status_code == 409 and click.json()["reason"] == "no_usable_key"
    assert click.json()["type"] == "/problems/refresh-refused" and runner.started == []


# --------------------------------------------------------------------------- 5: sticky keys


@pytest.fixture
def personal_mappings() -> Any:
    from app.adapters.apify import ApifyIndeedSource, ApifyNaukriSource, ApifyWellfoundSource
    from app.ports import source_adapter as source_adapter_port

    saved = dict(source_adapter_port._personal_sources)
    for source in (ApifyNaukriSource(), ApifyWellfoundSource(), ApifyIndeedSource()):
        source_adapter_port.install_personal_source(source)
    yield
    source_adapter_port._personal_sources.clear()
    source_adapter_port._personal_sources.update(saved)


def _free_slot(db: RunsDb, owner: uuid.UUID) -> None:
    db.execute(
        "UPDATE app.provider_runs SET run_key = split_part(run_key, ':old:', 1) || ':old:' || id::text, "
        "created_at = created_at - interval '25 hours', "
        "finished_at = finished_at - interval '25 hours' "
        "WHERE owner_id = %s AND purpose <> 'jobs'",
        (owner,),
    )


async def _personal(
    db: RunsDb, runner: FakeProviderRunner, owner: uuid.UUID, source: str
) -> dict[str, Any]:
    """Run ``source`` once (collect, then poll to success) and return its run row."""
    from tests.test_personal_sources_db import _collect, naukri_item, wellfound_item

    item = naukri_item(1) if source == "naukri" else wellfound_item(1)
    run_id = await _collect(db, runner, owner, source, [item])
    return db.run(run_id)


@pytest.mark.usefixtures("personal_mappings")
async def test_a_personal_source_keeps_its_key_and_its_state_run_after_run(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    second = await _add(runner, owner, TOKEN_2)
    first = _key_id(runs_db, owner, 1)
    _set_key(runs_db, first, enabled=False)  # the first run can only go on key 2
    one = await _personal(runs_db, runner, owner, "naukri")
    assert one["key_id"] == second.id and one["account_ref"] == second.provider_user_id
    state_one = runner.started[-1].run_input["stateKey"]
    _set_key(runs_db, first, enabled=True)  # key 1 is back, and first in slot order
    _free_slot(runs_db, owner)
    two = await _personal(runs_db, runner, owner, "naukri")
    assert two["key_id"] == second.id  # sticky: no flapping to the first key
    assert runner.started[-1].token == TOKEN_2
    assert runner.started[-1].run_input["stateKey"] == state_one
    _free_slot(runs_db, owner)
    three = await _personal(runs_db, runner, owner, "naukri")
    assert three["key_id"] == second.id and runner.started[-1].run_input["stateKey"] == state_one


@pytest.mark.usefixtures("personal_mappings")
async def test_a_forced_switch_rotates_the_state_key_and_resets_the_wellfound_window(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    second = await _add(runner, owner, TOKEN_2)
    first = _key_id(runs_db, owner, 1)
    _set_key(runs_db, first, enabled=False)
    today = utcnow().date()
    one = await _personal(runs_db, runner, owner, "wellfound")
    state_one = runner.started[-1].run_input["stateKey"]
    # Hold the window in the past so a reset is visible.
    runs_db.execute(
        "UPDATE app.provider_runs SET window_from = %s WHERE id = %s",
        (today - timedelta(days=10), one["id"]),
    )
    _set_key(runs_db, first, enabled=True)
    _free_slot(runs_db, owner)
    await _personal(runs_db, runner, owner, "wellfound")
    held = runner.started[-1].run_input
    assert date.fromisoformat(held["fromDate"]) == today - timedelta(days=10)  # held still
    assert held["stateKey"] != state_one  # (the date is part of the key: the window moved)
    state_two = held["stateKey"]
    # Key 2 stops working: the switch to key 1 is a new account, a new state and a new window.
    _set_key(runs_db, second.id, status="invalid")
    _free_slot(runs_db, owner)
    switched = await _personal(runs_db, runner, owner, "wellfound")
    assert switched["key_id"] == first and runner.started[-1].token == TOKEN
    moved = runner.started[-1].run_input
    assert moved["stateKey"] not in (state_one, state_two)
    assert date.fromisoformat(moved["fromDate"]) == today - timedelta(days=14)
    assert switched["window_from"] == today - timedelta(days=14)
    # Key 2 comes back: the source stays where it last succeeded (no flapping back).
    _set_key(runs_db, second.id, status="ok")
    _free_slot(runs_db, owner)
    stayed = await _personal(runs_db, runner, owner, "wellfound")
    assert stayed["key_id"] == first and runner.started[-1].run_input["stateKey"] == moved["stateKey"]


@pytest.mark.usefixtures("personal_mappings")
async def test_a_fallback_inside_one_start_uses_the_state_of_the_key_that_ran(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    second = await _add(runner, owner, TOKEN_2)
    first = _key_id(runs_db, owner, 1)
    _set_key(runs_db, first, enabled=False)
    await _personal(runs_db, runner, owner, "naukri")
    key_two_state = runner.started[-1].run_input["stateKey"]
    _set_key(runs_db, first, enabled=True)
    _free_slot(runs_db, owner)
    runner.start_errors[TOKEN_2] = ProviderKeyInvalid("x")  # the sticky key is refused now
    row = await _personal(runs_db, runner, owner, "naukri")
    assert [c.token for c in runner.started[-2:]] == [TOKEN_2, TOKEN]
    refused_state, ran_state = (c.run_input["stateKey"] for c in runner.started[-2:])
    assert refused_state == key_two_state and ran_state != key_two_state
    assert row["key_id"] == first and row["account_ref"] == "u1"
    assert _statuses(runs_db, owner) == ["ok", "invalid"]
    assert second.id == _key_id(runs_db, owner, 2)


@pytest.mark.usefixtures("personal_mappings")
async def test_a_sticky_key_without_the_budget_falls_through_to_slot_order(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    owner = await make_student(accounts, runs_db, role_titles=["Backend Developer"])
    second = await _add(runner, owner, TOKEN_2)
    first = _key_id(runs_db, owner, 1)
    _set_key(runs_db, first, enabled=False)
    await _personal(runs_db, runner, owner, "naukri")
    _set_key(runs_db, first, enabled=True)
    _spend(runs_db, owner, second.id, "3.98")  # key 2 cannot pay another run
    _free_slot(runs_db, owner)
    row = await _personal(runs_db, runner, owner, "naukri")
    assert row["key_id"] == first


# --------------------------------------------------------------------------- 15: migration 0029


async def test_migration_0029_moves_a_pause_onto_the_key_and_back_and_keeps_keyless_runs_null(
    accounts: AccountFactory, runs_db: RunsDb, runner: FakeProviderRunner
) -> None:
    exhausted = await make_student(accounts, runs_db)
    invalid = await make_student(accounts, runs_db)
    keyless = accounts.create()
    exhausted_key = _key_id(runs_db, exhausted, 1)
    ends = utcnow() + timedelta(days=6)
    # A key exhausted with an end time and NO roll-up row (as the pool writes it with a second
    # usable key): the older code must still see the pause.
    _set_key(runs_db, exhausted_key, status="exhausted", exhausted_until=ends)
    spent = _spend(runs_db, exhausted, exhausted_key, "0.40")
    keyless_run = insert_run(runs_db, keyless, "succeeded", cost="0.10")
    await dispose_engine()
    cfg = alembic_config()
    try:
        await asyncio.to_thread(command.downgrade, cfg, "0028_refresh_incremental")
        assert runs_db.execute(
            "SELECT status, reason, exhausted_until FROM app.provider_status WHERE owner_id = %s",
            (exhausted,),
        ) == [("paused", "credit_exhausted", ends)]
        assert runs_db.execute(
            "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'app' AND "
            "table_name = 'provider_runs' AND column_name IN ('key_id', 'account_ref')"
        ) == [(0,)]
        # The older release's state at 0028: a credit pause and a key-invalid pause.
        runs_db.execute("DELETE FROM app.provider_status WHERE owner_id = %s", (exhausted,))
        runs_db.execute(
            "INSERT INTO app.provider_status (owner_id, status, reason, exhausted_until) "
            "VALUES (%s, 'paused', 'credit_exhausted', %s)",
            (exhausted, ends),
        )
        runs_db.execute(
            "INSERT INTO app.provider_status (owner_id, status, reason) "
            "VALUES (%s, 'paused', 'key_invalid')",
            (invalid,),
        )
        runs_db.execute("DELETE FROM app.job_outbox")
        outbox = runs_db.execute("SELECT count(*) FROM app.job_outbox")
        schedules = runs_db.execute("SELECT count(*) FROM app.schedules")
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
    # The credit pause is on the key with its end time; the key-invalid pause too.
    row = _keys(runs_db, exhausted)[0]
    assert row["status"] == "exhausted" and row["exhausted_until"] == ends
    assert _keys(runs_db, invalid)[0]["status"] == "invalid"
    assert _keys(runs_db, invalid)[0]["exhausted_until"] is None
    # Backfilled: the key and its Apify account; a keyless Student's run stays unkeyed.
    run = runs_db.run(spent)
    assert run["key_id"] == exhausted_key and run["account_ref"] == "u1"
    assert runs_db.run(keyless_run)["key_id"] is None
    assert runs_db.run(keyless_run)["account_ref"] is None
    # Upgrading starts and enqueues nothing.
    assert runs_db.execute("SELECT count(*) FROM app.job_outbox") == outbox
    assert runs_db.execute("SELECT count(*) FROM app.schedules") == schedules
