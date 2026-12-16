"""listings.keys_router: the Apify key pool (spec-apify-key-pool), mounted under ``/api/v1``.

Served from ``listings`` because a key's spend is derived from ``provider_runs`` (a listings
table) and ``accounts`` may not import ``listings``; every secret operation stays in
``accounts.service``. A key is never returned: ``last4`` only.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, current_actor
from app.core.clock import utcnow
from app.core.db import get_session
from app.core.errors import NotFoundError, ProviderUnavailableError
from app.modules.accounts import service as accounts_service
from app.modules.accounts.consent_text import ConsentPurpose
from app.modules.listings import keypool
from app.modules.listings.key_schemas import (
    MAX_KEYS,
    ProviderKeyAdd,
    ProviderKeyOut,
    ProviderKeyPool,
    ProviderKeyTokenInput,
    ProviderKeyUpdate,
)
from app.modules.listings.service import month_start
from app.ports.provider_runner import (
    ProviderKeyInvalid,
    ProviderRunner,
    ProviderUnavailable,
    provider_runner_dependency,
)

router = APIRouter(tags=["provider-keys"])

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentActor = Annotated[Actor, Depends(current_actor)]
Runner = Annotated[ProviderRunner, Depends(provider_runner_dependency)]

_PROBLEM = {"content": {"application/problem+json": {}}}
_NOT_FOUND = {404: {"description": "Not one of my keys", **_PROBLEM}}


def key_out(pool: keypool.Pool, key: keypool.PoolKey) -> ProviderKeyOut:
    """One key with its spend. The token never reaches a model: ``last4`` only."""
    k = key.key
    primary = pool.keys[0].id if pool.keys else None
    return ProviderKeyOut(
        id=k.id,
        label=k.label,
        slot=k.slot,
        last4=k.last4,
        enabled=k.enabled,
        status=k.status,  # type: ignore[arg-type]
        status_until=k.status_until,
        usable=k.usable,
        is_primary=k.id == primary,
        validated_at=k.validated_at,
        created_at=k.created_at,
        monthly_cap_usd=float(key.cap),
        monthly_cap_is_default=key.cap_is_default,
        spent_usd=float(key.spent),
        committed_usd=float(key.committed),
        remaining_usd=float(key.remaining),
    )


async def _load(session: AsyncSession, owner_id: uuid.UUID) -> keypool.Pool:
    now = utcnow()
    return await keypool.load_pool(session, owner_id, now, month_start=month_start(now))


async def _one(session: AsyncSession, owner_id: uuid.UUID, key_id: uuid.UUID) -> ProviderKeyOut:
    pool = await _load(session, owner_id)
    key = pool.get(key_id)
    if key is None:  # removed by a concurrent request
        raise NotFoundError("No such key.")
    return key_out(pool, key)


@router.get("/provider-keys", response_model=ProviderKeyPool, operation_id="listProviderKeys")
async def list_provider_keys(actor: CurrentActor, session: Session) -> ProviderKeyPool:
    """My Apify keys in slot order with this month's spend, and the pooled budget."""
    pool = await _load(session, actor.id)
    following = pool.pick(pool.caps.per_run_usd)
    return ProviderKeyPool(
        keys=[key_out(pool, k) for k in pool.keys],
        max_keys=MAX_KEYS,
        usable_keys=len(pool.usable),
        next_key_id=following.id if following is not None else None,
        budget_left_usd=float(pool.budget_left),
        monthly_cap_usd=float(pool.monthly_cap_total),
    )


@router.post(
    "/provider-keys",
    response_model=ProviderKeyOut,
    status_code=status.HTTP_201_CREATED,
    operation_id="addProviderKey",
    responses={
        403: {"description": "provider_runs consent is required", **_PROBLEM},
        409: {"description": "key_limit (already 5 keys) or duplicate_key", **_PROBLEM},
        422: {"description": "Bad token or label, or Apify did not accept the token", **_PROBLEM},
        503: {"description": "Apify or credential storage is unavailable", **_PROBLEM},
    },
)
async def add_provider_key(
    body: ProviderKeyAdd, actor: CurrentActor, session: Session, runner: Runner
) -> ProviderKeyOut:
    """Validate the token with Apify, then store it encrypted under a label. Never returned.
    Apify is called with no database transaction open."""
    await accounts_service.require_consent(session, actor.id, ConsentPurpose.PROVIDER_RUNS)
    accounts_service.ensure_credentials_available()
    await accounts_service.ensure_room_for_key(session, actor.id)
    await session.rollback()
    account = await accounts_service.validate_provider_key(runner, body.token)
    # Short store transaction: consent, the limit and duplicates are re-checked under the lock.
    view = await accounts_service.add_key(
        session, actor.id, body.token, account.user_id, body.label, utcnow()
    )
    out = await _one(session, actor.id, view.id)
    await session.commit()
    return out


@router.patch(
    "/provider-keys/{key_id}",
    response_model=ProviderKeyOut,
    operation_id="updateProviderKey",
    responses={**_NOT_FOUND, 422: {"description": "Bad label or cap", **_PROBLEM}},
)
async def update_provider_key(
    key_id: uuid.UUID, body: ProviderKeyUpdate, actor: CurrentActor, session: Session
) -> ProviderKeyOut:
    """Rename a key, enable or disable it, or set its monthly cap (null: the default)."""
    fields = body.model_fields_set
    view = await accounts_service.update_key(
        session,
        actor.id,
        key_id,
        utcnow(),
        label=body.label if "label" in fields else None,
        enabled=body.enabled if "enabled" in fields else None,
        monthly_cap_usd=(
            body.monthly_cap_usd if "monthly_cap_usd" in fields else accounts_service.UNSET
        ),
    )
    out = await _one(session, actor.id, view.id)
    await session.commit()
    return out


@router.delete(
    "/provider-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    operation_id="removeProviderKey",
    responses={
        **_NOT_FOUND,
        409: {"description": "key_in_use: a run is starting or running on this key", **_PROBLEM},
    },
)
async def remove_provider_key(
    key_id: uuid.UUID, actor: CurrentActor, session: Session
) -> Response:
    """Remove a key. Its past runs keep their cost (counted against the Apify account they ran
    on, so adding the same account again does not reset its budget). Refused with a 409
    ``key_in_use`` while a run is starting or running on it: remove it once the run ends."""
    await accounts_service.remove_key(session, actor.id, key_id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/provider-keys/{key_id}/validate",
    response_model=ProviderKeyOut,
    operation_id="validateProviderKey",
    responses={
        **_NOT_FOUND,
        409: {"description": "The stored key cannot be read: replace it", **_PROBLEM},
        503: {"description": "Apify is unavailable", **_PROBLEM},
    },
)
async def validate_provider_key(
    key_id: uuid.UUID, actor: CurrentActor, session: Session, runner: Runner
) -> ProviderKeyOut:
    """Re-check the stored token with Apify (a rejection is `status: invalid`, not an error)."""
    stamp = (await accounts_service.get_key(session, actor.id, key_id, utcnow())).token_updated_at
    token = await accounts_service.decrypt_key(session, actor.id, key_id)
    if token is None:
        raise NotFoundError("No such key.")
    # End the read transaction: no connection is held while Apify answers.
    await session.rollback()
    accepted, user_id = True, None
    try:
        user_id = (await runner.validate_token(token)).user_id
    except ProviderKeyInvalid:
        accepted = False
    except ProviderUnavailable:
        raise ProviderUnavailableError() from None
    await accounts_service.mark_key_checked(
        session,
        actor.id,
        key_id,
        utcnow(),
        accepted=accepted,
        provider_user_id=user_id,
        token_stamp=stamp,
    )
    out = await _one(session, actor.id, key_id)
    await session.commit()
    return out


@router.put(
    "/provider-keys/{key_id}/token",
    response_model=ProviderKeyOut,
    operation_id="replaceProviderKeyToken",
    responses={
        **_NOT_FOUND,
        403: {"description": "provider_runs consent is required", **_PROBLEM},
        409: {"description": "duplicate_key", **_PROBLEM},
        422: {"description": "Bad token, or Apify did not accept it", **_PROBLEM},
        503: {"description": "Apify or credential storage is unavailable", **_PROBLEM},
    },
)
async def replace_provider_key_token(
    key_id: uuid.UUID,
    body: ProviderKeyTokenInput,
    actor: CurrentActor,
    session: Session,
    runner: Runner,
) -> ProviderKeyOut:
    """Validate a new token, then replace the secret of this key in place."""
    # A key that is not yours is a 404 before anything else (consent, Apify) is looked at.
    await accounts_service.get_key(session, actor.id, key_id, utcnow())
    await accounts_service.require_consent(session, actor.id, ConsentPurpose.PROVIDER_RUNS)
    accounts_service.ensure_credentials_available()
    await session.rollback()
    account = await accounts_service.validate_provider_key(runner, body.token)
    view = await accounts_service.replace_key_token(
        session, actor.id, key_id, body.token, account.user_id, utcnow()
    )
    out = await _one(session, actor.id, view.id)
    await session.commit()
    return out
