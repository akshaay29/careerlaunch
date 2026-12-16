"""listings.keys_router: the Apify key pool (spec-apify-key-pool), mounted under ``/api/v1``.

Served from ``listings`` because a key's spend is derived from ``provider_runs`` (a listings
table) and ``accounts`` may not import ``listings``; every secret operation stays in
``accounts.service``. A key is never returned: ``last4`` only.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, current_actor
from app.core.db import get_session
from app.modules.listings.key_schemas import (
    ProviderKeyAdd,
    ProviderKeyOut,
    ProviderKeyPool,
    ProviderKeyTokenInput,
    ProviderKeyUpdate,
)
from app.ports.provider_runner import ProviderRunner, provider_runner_dependency

router = APIRouter(tags=["provider-keys"])

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentActor = Annotated[Actor, Depends(current_actor)]
Runner = Annotated[ProviderRunner, Depends(provider_runner_dependency)]

_PROBLEM = {"content": {"application/problem+json": {}}}
_NOT_FOUND = {404: {"description": "Not one of my keys", **_PROBLEM}}


def _stub() -> HTTPException:
    return HTTPException(status.HTTP_501_NOT_IMPLEMENTED, "not implemented yet")


@router.get("/provider-keys", response_model=ProviderKeyPool, operation_id="listProviderKeys")
async def list_provider_keys(actor: CurrentActor, session: Session) -> ProviderKeyPool:
    """My Apify keys in slot order with this month's spend, and the pooled budget."""
    raise _stub()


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
    """Validate the token with Apify, then store it encrypted under a label. Never returned."""
    raise _stub()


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
    raise _stub()


@router.delete(
    "/provider-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    operation_id="removeProviderKey",
    responses=_NOT_FOUND,
)
async def delete_provider_key(key_id: uuid.UUID, actor: CurrentActor, session: Session) -> Response:
    """Remove a key. Its past runs keep their cost, with no key."""
    raise _stub()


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
    raise _stub()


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
    raise _stub()
