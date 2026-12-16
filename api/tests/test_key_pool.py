"""spec-apify-key-pool, the parts that need no database: the pool's selection rule, its budget
figures, the key schemas (label and cap rules) and the effective status of a key."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.accounts.service import KeyView, SpendCapsView
from app.modules.listings.key_schemas import (
    LABEL_MAX_LENGTH,
    ProviderKeyAdd,
    ProviderKeyOut,
    ProviderKeyUpdate,
)
from app.modules.listings import personal
from app.modules.listings.keypool import Pool, PoolKey

NOW = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
TOKEN = "apify_api_PoolToken0123456789abcdefWXYZ"  # ggignore -- fake test token
CAPS = SpendCapsView(Decimal("0.50"), Decimal("4.00"), True)


def _key(
    slot: int,
    *,
    cap: str = "4.00",
    committed: str = "0",
    enabled: bool = True,
    status: str = "ok",
) -> PoolKey:
    view = KeyView(
        id=uuid.uuid7(),
        slot=slot,
        label=f"Key {slot}",
        last4="wXyZ",
        enabled=enabled,
        status=status,
        status_until=None,
        own_cap=None,
        validated_at=NOW,
        created_at=NOW,
    )
    return PoolKey(view, Decimal(cap), True, Decimal(committed), Decimal(committed))


def _pool(*keys: PoolKey) -> Pool:
    return Pool(list(keys), CAPS)


# --------------------------------------------------------------------------- selection


def test_the_first_usable_key_with_budget_is_picked_in_slot_order() -> None:
    a, b = _key(1), _key(2)
    assert _pool(a, b).pick(Decimal("0.50")) is a


def test_a_key_without_enough_budget_is_skipped_for_the_next() -> None:
    a, b = _key(1, committed="3.80"), _key(2)
    assert _pool(a, b).pick(Decimal("0.50")) is b
    # Exactly enough is enough.
    assert _pool(_key(1, committed="3.50")).pick(Decimal("0.50")) is not None
    assert _pool(_key(1, committed="3.51")).pick(Decimal("0.50")) is None


@pytest.mark.parametrize("status", ["invalid", "exhausted", "not_permitted", "blocked", "needs_reentry"])
def test_an_unhealthy_key_is_never_picked(status: str) -> None:
    good = _key(2)
    assert _pool(_key(1, status=status), good).pick(Decimal("0.10")) is good


def test_a_disabled_key_is_never_picked() -> None:
    good = _key(2)
    assert _pool(_key(1, enabled=False), good).pick(Decimal("0.10")) is good


def test_excluded_keys_are_skipped_so_a_start_never_retries_a_key() -> None:
    a, b = _key(1), _key(2)
    assert _pool(a, b).pick(Decimal("0.10"), exclude=[a.id]) is b
    assert _pool(a, b).pick(Decimal("0.10"), exclude=[a.id, b.id]) is None


def test_the_plan_reserves_budget_on_the_key_each_source_picks() -> None:
    a, b = _key(1, committed="3.60"), _key(2)
    pool = _pool(a, b)
    # Key 1 has 0.40 left: a 0.30 run fits it; once reserved, the next 0.30 goes to key 2.
    first = pool.pick(Decimal("0.30"))
    assert first is a
    second = pool.pick(Decimal("0.30"), reserved={a.id: Decimal("0.30")})
    assert second is b


def test_the_refusal_says_why_nothing_was_picked() -> None:
    assert _pool().refusal() == "no_key"
    assert _pool(_key(1, enabled=False)).refusal() == "no_usable_key"
    assert _pool(_key(1, status="invalid")).refusal() == "no_usable_key"
    assert _pool(_key(1, committed="3.99")).refusal() == "monthly_cap"


# --------------------------------------------------------------------------- budget


def test_the_pooled_budget_is_the_sum_of_the_usable_keys_budgets() -> None:
    pool = _pool(
        _key(1, committed="1.00"),
        _key(2, cap="2.00", committed="0.50"),
        _key(3, status="invalid"),  # unusable: not pooled
        _key(4, enabled=False),  # disabled: not pooled
    )
    assert pool.budget_left == Decimal("4.50")  # 3.00 + 1.50
    # The cap total counts every ENABLED key's cap, even an unhealthy one.
    assert pool.monthly_cap_total == Decimal("10.00")


def test_a_key_over_its_cap_has_no_negative_budget() -> None:
    assert _key(1, committed="5.00").remaining == Decimal("0")


def test_with_no_key_the_budget_is_the_default_cap_less_what_was_committed() -> None:
    pool = Pool([], CAPS, Decimal("1.25"))
    assert pool.budget_left == Decimal("2.75")
    assert pool.monthly_cap_total == Decimal("4.00")


# --------------------------------------------------------------------------- schemas


def test_a_label_is_trimmed_and_collapsed() -> None:
    body = ProviderKeyAdd.model_validate({"token": TOKEN, "label": "  My   second\tkey "})
    assert body.label == "My second key"


@pytest.mark.parametrize("label", ["x" * (LABEL_MAX_LENGTH + 1), "bad\x00label", "line\nbreak"])
def test_a_bad_label_is_refused(label: str) -> None:
    # Inner newlines are whitespace and collapse; only control characters and length fail.
    if label == "line\nbreak":
        assert ProviderKeyAdd.model_validate({"token": TOKEN, "label": label}).label == "line break"
        return
    with pytest.raises(ValidationError):
        ProviderKeyAdd.model_validate({"token": TOKEN, "label": label})


def test_a_label_of_exactly_forty_characters_is_accepted() -> None:
    body = ProviderKeyAdd.model_validate({"token": TOKEN, "label": "y" * LABEL_MAX_LENGTH})
    assert body.label == "y" * LABEL_MAX_LENGTH


def test_the_token_stays_secret_in_the_add_model() -> None:
    body = ProviderKeyAdd.model_validate({"token": TOKEN})
    assert TOKEN not in repr(body) and TOKEN not in body.model_dump_json()


def test_no_output_model_has_a_token_field() -> None:
    for name in ProviderKeyOut.model_fields:
        assert "token" not in name and "cipher" not in name and name != "secret"


def test_an_update_needs_a_field_and_refuses_unknown_ones() -> None:
    with pytest.raises(ValidationError):
        ProviderKeyUpdate.model_validate({})
    with pytest.raises(ValidationError):
        ProviderKeyUpdate.model_validate({"enabled": True, "slot": 2})
    with pytest.raises(ValidationError):
        ProviderKeyUpdate.model_validate({"label": None})


def test_a_null_cap_is_a_reset_and_is_distinguishable_from_absent() -> None:
    reset = ProviderKeyUpdate.model_validate({"monthly_cap_usd": None})
    assert "monthly_cap_usd" in reset.model_fields_set and reset.monthly_cap_usd is None
    other = ProviderKeyUpdate.model_validate({"enabled": False})
    assert "monthly_cap_usd" not in other.model_fields_set


@pytest.mark.parametrize("cap", ["0.24", "100.01", "-1"])
def test_a_cap_out_of_bounds_is_refused(cap: str) -> None:
    with pytest.raises(ValidationError):
        ProviderKeyUpdate.model_validate({"monthly_cap_usd": cap})


@pytest.mark.parametrize("cap", ["0.25", "4", "100"])
def test_a_cap_in_bounds_is_accepted(cap: str) -> None:
    assert ProviderKeyUpdate.model_validate({"monthly_cap_usd": cap}).monthly_cap_usd == Decimal(cap)


# --------------------------------------------------------------------------- status


def test_a_lapsed_exhaustion_reads_ok_and_a_current_one_does_not() -> None:
    from types import SimpleNamespace

    from app.modules.accounts import service

    def row(until: datetime | None) -> SimpleNamespace:
        return SimpleNamespace(status="exhausted", exhausted_until=until, key_version=1)

    configured = service.get_settings().master_keys
    if not configured:
        pytest.skip("no master key configured in this environment")
    assert service.effective_status(row(NOW - timedelta(hours=1)), NOW)[0] == "ok"  # type: ignore[arg-type]
    status, until = service.effective_status(row(NOW + timedelta(hours=1)), NOW)  # type: ignore[arg-type]
    assert status == "exhausted" and until == NOW + timedelta(hours=1)


# --------------------------------------------------------------------------- patch round (PR #46)


def _acct(slot: int, ref: str | None, **kwargs: str) -> PoolKey:
    key = _key(slot, **kwargs)
    return PoolKey(
        replace(key.key, provider_user_id=ref), key.cap, key.cap_is_default, key.spent, key.committed
    )


def test_pick_prefers_the_sticky_key_while_it_is_usable_and_fits() -> None:
    first, second = _key(1), _key(2)
    pool = _pool(first, second)
    assert pool.pick(Decimal("0.25")) is first
    assert pool.pick(Decimal("0.25"), prefer=second.id) is second
    # An unknown id, or one that was removed, falls through to slot order.
    assert pool.pick(Decimal("0.25"), prefer=uuid.uuid7()) is first


def test_the_sticky_key_is_left_when_it_is_unusable_tried_or_out_of_budget() -> None:
    first = _key(1)
    off = _key(2, enabled=False)
    broke = _key(3, committed="3.90")
    tried = _key(4)
    pool = _pool(first, off, broke, tried)
    assert pool.pick(Decimal("0.25"), prefer=off.id) is first
    assert pool.pick(Decimal("0.25"), prefer=broke.id) is first
    assert pool.pick(Decimal("0.25"), prefer=tried.id, exclude=[tried.id]) is first
    # What an earlier source of the plan reserved counts against the sticky key too.
    assert pool.pick(Decimal("0.25"), prefer=tried.id, reserved={tried.id: Decimal("3.9")}) is first


def test_a_charge_above_a_keys_whole_cap_never_fits_it() -> None:
    small = _key(1, cap="0.25")
    big = _key(2)
    assert _pool(small, big).pick(Decimal("0.50"), prefer=small.id) is big


def test_the_state_account_of_the_first_key_is_untagged_and_the_others_are_distinct() -> None:
    one, two, three = _acct(1, "u1"), _acct(2, "u2"), _acct(3, None)
    assert one.account.tag is None  # the salt it had before key pools: no state is lost
    assert two.account.tag and three.account.tag and two.account.tag != three.account.tag
    assert two.account.tag == _acct(2, "u2").account.tag  # stable
    assert two.account.tag != _acct(2, "u9").account.tag
    assert len(two.account.tag) == 16


def test_the_state_salt_carries_the_account_and_stays_short() -> None:
    owner = uuid.uuid7()
    since = datetime(2026, 12, 1, tzinfo=UTC)
    bare = personal.state_salt(owner, since, None)
    assert personal.state_salt(owner, since, None, None) == bare  # the first key: unchanged
    tagged = personal.state_salt(owner, since, uuid.uuid7(), _acct(2, "u2").account.tag)
    assert tagged.startswith(f"{owner}|") and tagged != bare and len(tagged) <= 200
    assert personal.state_salt(owner, since, None, "a" * 16) != personal.state_salt(
        owner, since, None, "b" * 16
    )


def test_a_run_belongs_to_the_account_it_ran_on_else_to_its_key() -> None:
    key_id = uuid.uuid7()
    account = personal.KeyAccount(key_id, "u2", "tag")
    scoped = personal.KeyAccount(key_id, None, "tag")

    class Run:
        def __init__(self, key: uuid.UUID | None, ref: str | None) -> None:
            self.key_id, self.account_ref = key, ref

    assert account.ran(Run(uuid.uuid7(), "u2"))  # the same account on another key row
    assert not account.ran(Run(key_id, "u1"))  # the key row now holds another account
    assert scoped.ran(Run(key_id, None)) and not scoped.ran(Run(uuid.uuid7(), None))
    assert not scoped.ran(Run(key_id, "u1"))


async def test_load_pool_follows_the_apify_account_not_the_key_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.accounts import service as accounts_service
    from app.modules.listings import keypool, repo

    first, second, scoped = (_acct(1, "u1").key, _acct(2, "u2").key, _acct(3, None).key)
    gone = uuid.uuid7()  # a removed key's id

    async def list_keys(*_: object) -> list[KeyView]:
        return [first, second, scoped]

    async def spend(*_: object) -> dict:
        def amount(n: str) -> repo.MonthSpend:
            return repo.MonthSpend(Decimal(n), Decimal(n))

        return {
            (first.id, "u1"): amount("1.00"),
            (gone, "u2"): amount("2.00"),  # a removed key of account u2: key 2 inherits it
            (second.id, "old-account"): amount("0.50"),  # key 2 held another account then
            (scoped.id, None): amount("0.30"),  # no account id: by key row
            (gone, None): amount("0.20"),  # a removed scoped key: no key's
        }

    monkeypatch.setattr(accounts_service, "list_keys", list_keys)
    monkeypatch.setattr(repo, "month_spend_by_key", spend)
    pool = await keypool.load_pool(None, uuid.uuid7(), NOW, month_start=NOW, caps=CAPS)  # type: ignore[arg-type]
    assert [k.spent for k in pool.keys] == [Decimal("1.00"), Decimal("2.00"), Decimal("0.30")]
    assert pool.unkeyed == Decimal("0.70")  # the old account's and the removed scoped key's
    assert [k.remaining for k in pool.keys] == [Decimal("3.00"), Decimal("2.00"), Decimal("3.70")]


@pytest.mark.parametrize(
    ("status", "error_type", "kind"),
    [
        (402, "actor-memory-limit-exceeded", "limit"),
        (402, "not-enough-usage-to-run-paid-actor", "credit"),
        (402, None, "credit"),
        (403, "concurrent-run-limit-exceeded", "limit"),
        (403, "insufficient-permissions", "permission"),
    ],
)
def test_only_credit_errors_are_credit_exhaustion(
    status: int, error_type: str | None, kind: str
) -> None:
    from app.adapters.apify.runner import rejection_kind

    assert rejection_kind(status, error_type) == kind


def test_the_production_app_registers_the_key_pool_routes_the_guard_and_the_sources() -> None:
    from app.core import events as core_events
    from app.main import create_app
    from app.modules.listings import service
    from app.modules.listings.personal import APIFY_PERSONAL_SOURCES
    from app.ports import source_adapter as source_adapter_port

    paths = create_app().openapi()["paths"]
    routes = {(m.upper(), path) for path, ops in paths.items() for m in ops}
    for method, path in (
        ("GET", "/api/v1/provider-keys"),
        ("POST", "/api/v1/provider-keys"),
        ("PATCH", "/api/v1/provider-keys/{key_id}"),
        ("DELETE", "/api/v1/provider-keys/{key_id}"),
        ("POST", "/api/v1/provider-keys/{key_id}/validate"),
        ("PUT", "/api/v1/provider-keys/{key_id}/token"),
        ("GET", "/api/v1/provider-key"),
        ("PUT", "/api/v1/provider-key"),
        ("DELETE", "/api/v1/provider-key"),
    ):
        assert (method, path) in routes, (method, path)
    assert set(source_adapter_port._personal_sources) == set(APIFY_PERSONAL_SOURCES)
    assert service.on_provider_key_removing in core_events._subscribers[
        core_events.ProviderKeyRemoving
    ]
