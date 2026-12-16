"""accounts.repo: SQL for the ``accounts``, ``consents``, ``deleted_accounts``,
``provider_credentials``, ``provider_status`` and ``spend_caps`` tables only (AD-2)."""

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import Text, Uuid, delete, exists, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError
from app.modules.accounts.models import (
    Account,
    Consent,
    DeletedAccount,
    ProviderCredential,
    ProviderStatus,
    SpendCaps,
)


async def get(session: AsyncSession, account_id: uuid.UUID) -> Account | None:
    return await session.get(Account, account_id, populate_existing=True)


async def get_by_email(session: AsyncSession, email: str) -> Account | None:
    result = await session.execute(select(Account).where(Account.email == email))
    return result.scalar_one_or_none()


async def get_by_email_for_update(session: AsyncSession, email: str) -> Account | None:
    result = await session.execute(
        select(Account).where(Account.email == email).with_for_update()
    )
    return result.scalar_one_or_none()


async def upsert_email(
    session: AsyncSession, account_id: uuid.UUID, email: str
) -> Account | None:
    """Insert ``(id, email)`` with the default role, or refresh the email of an existing row.
    The role is never written here.

    The insert is conditional, in the same statement, on ``account_id`` having no tombstone in
    ``deleted_accounts``; returns None when nothing was written because of a tombstone.
    """
    tombstoned = exists().where(DeletedAccount.id == account_id)
    source = select(
        literal(account_id, type_=Uuid()).label("id"), literal(email, type_=Text()).label("email")
    ).where(~tombstoned)
    stmt = (
        insert(Account)
        .from_select(["id", "email"], source)
        .on_conflict_do_update(index_elements=[Account.id], set_={"email": email})
        .returning(Account)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def set_role(session: AsyncSession, account_id: uuid.UUID, role: str) -> None:
    await session.execute(update(Account).where(Account.id == account_id).values(role=role))


async def lock_for_consent_change(session: AsyncSession, account_id: uuid.UUID) -> bool:
    """Lock the account row (``FOR NO KEY UPDATE``) so consent changes of one owner are
    serialised. Returns False when the account does not exist."""
    result = await session.execute(
        select(Account.id).where(Account.id == account_id).with_for_update(key_share=True)
    )
    return result.scalar_one_or_none() is not None


async def get_for_update(session: AsyncSession, account_id: uuid.UUID) -> Account | None:
    result = await session.execute(
        select(Account)
        .where(Account.id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def delete_account(session: AsyncSession, account_id: uuid.UUID) -> bool:
    """Delete the ``accounts`` row; every Student-owned row goes with it (ON DELETE CASCADE)
    and global rows' Student references become NULL (ON DELETE SET NULL)."""
    result = await session.execute(
        delete(Account)
        .where(Account.id == account_id)
        .returning(Account.id)
        .execution_options(synchronize_session=False)
    )
    return result.scalar_one_or_none() is not None


# --------------------------------------------------------------------------- tombstones


async def is_deleted(session: AsyncSession, account_id: uuid.UUID) -> bool:
    result = await session.execute(
        select(DeletedAccount.id).where(DeletedAccount.id == account_id)
    )
    return result.scalar_one_or_none() is not None


async def mark_files_purged(session: AsyncSession, account_id: uuid.UUID) -> None:
    """Record that the account's stored files are gone (first success wins; no-op without a
    tombstone)."""
    await session.execute(
        update(DeletedAccount)
        .where(DeletedAccount.id == account_id, DeletedAccount.files_purged_at.is_(None))
        .values(files_purged_at=func.now())
        .execution_options(synchronize_session=False)
    )


async def mark_auth_deleted(session: AsyncSession, account_id: uuid.UUID) -> None:
    """Record that the account's Auth user is gone (first success wins; no-op without a
    tombstone)."""
    await session.execute(
        update(DeletedAccount)
        .where(DeletedAccount.id == account_id, DeletedAccount.auth_deleted_at.is_(None))
        .values(auth_deleted_at=func.now())
        .execution_options(synchronize_session=False)
    )


async def pending_deletions(
    session: AsyncSession, older_than: timedelta, limit: int
) -> list[DeletedAccount]:
    """Tombstones older than ``older_than`` whose files or Auth user are not yet removed."""
    result = await session.execute(
        select(DeletedAccount)
        .where(
            DeletedAccount.deleted_at < func.now() - older_than,
            or_(
                DeletedAccount.files_purged_at.is_(None),
                DeletedAccount.auth_deleted_at.is_(None),
            ),
        )
        .order_by(DeletedAccount.deleted_at)
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars())


async def insert_tombstone(session: AsyncSession, account_id: uuid.UUID) -> None:
    """Record ``account_id`` as deleted (idempotent)."""
    await session.execute(
        insert(DeletedAccount).values(id=account_id).on_conflict_do_nothing(index_elements=["id"])
    )


# --------------------------------------------------------------------------- consents


async def get_active_consent(
    session: AsyncSession, owner_id: uuid.UUID, purpose: str
) -> Consent | None:
    result = await session.execute(
        select(Consent)
        .where(
            Consent.owner_id == owner_id,
            Consent.purpose == purpose,
            Consent.revoked_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def current_consents(session: AsyncSession, owner_id: uuid.UUID) -> dict[str, Consent]:
    """Per purpose: the active row if there is one, else the most recent row."""
    result = await session.execute(
        select(Consent)
        .where(Consent.owner_id == owner_id)
        .ext(distinct_on(Consent.purpose))
        .order_by(
            Consent.purpose,
            Consent.revoked_at.is_(None).desc(),
            Consent.granted_at.desc(),
            Consent.id.desc(),
        )
        .execution_options(populate_existing=True)
    )
    return {row.purpose: row for row in result.scalars()}


async def insert_consent(
    session: AsyncSession, owner_id: uuid.UUID, purpose: str, version: str
) -> Consent:
    stmt = (
        insert(Consent)
        .values(id=uuid.uuid7(), owner_id=owner_id, purpose=purpose, version=version)
        .returning(Consent)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one()


async def end_active_consent(
    session: AsyncSession,
    owner_id: uuid.UUID,
    purpose: str,
    reason: Literal["revoked", "superseded"],
) -> uuid.UUID | None:
    """End the active row: ``revoked_at = now()`` and ``end_reason = reason``. Returns its id,
    or None if none was active."""
    result = await session.execute(
        update(Consent)
        .where(
            Consent.owner_id == owner_id,
            Consent.purpose == purpose,
            Consent.revoked_at.is_(None),
        )
        .values(revoked_at=func.now(), end_reason=reason)
        .returning(Consent.id)
        .execution_options(synchronize_session=False)
    )
    return result.scalar_one_or_none()


async def has_active_consent(
    session: AsyncSession, owner_id: uuid.UUID, purpose: str, version: str
) -> bool:
    result = await session.execute(
        select(Consent.id)
        .where(
            Consent.owner_id == owner_id,
            Consent.purpose == purpose,
            Consent.version == version,
            Consent.revoked_at.is_(None),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


# --------------------------------------------------------------------------- provider keys


async def list_credentials(
    session: AsyncSession, owner_id: uuid.UUID, provider: str = "apify", *, for_update: bool = False
) -> list[ProviderCredential]:
    """The owner's keys for ``provider`` in slot order (the primary key first)."""
    stmt = (
        select(ProviderCredential)
        .where(ProviderCredential.owner_id == owner_id, ProviderCredential.provider == provider)
        .order_by(ProviderCredential.slot)
        .execution_options(populate_existing=True)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return list((await session.execute(stmt)).scalars())


async def get_credential(
    session: AsyncSession, owner_id: uuid.UUID, provider: str
) -> ProviderCredential | None:
    """The owner's PRIMARY key for ``provider`` (the lowest slot), or None."""
    result = await session.execute(
        select(ProviderCredential)
        .where(ProviderCredential.owner_id == owner_id, ProviderCredential.provider == provider)
        .order_by(ProviderCredential.slot)
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def get_credential_by_id(
    session: AsyncSession, owner_id: uuid.UUID, key_id: uuid.UUID, *, for_update: bool = False
) -> ProviderCredential | None:
    """One of the OWNER's keys by id (another Student's key is None, like a missing one)."""
    stmt = (
        select(ProviderCredential)
        .where(ProviderCredential.id == key_id, ProviderCredential.owner_id == owner_id)
        .execution_options(populate_existing=True)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def insert_credential(
    session: AsyncSession,
    *,
    credential_id: uuid.UUID,
    owner_id: uuid.UUID,
    provider: str,
    slot: int,
    label: str,
    ciphertext: bytes,
    key_version: int,
    last4: str,
    provider_user_id: str | None,
) -> ProviderCredential:
    """Insert a key in ``slot`` (callers hold the owner's account lock, so the slot is free)."""
    stmt = (
        insert(ProviderCredential)
        .values(
            id=credential_id,
            owner_id=owner_id,
            provider=provider,
            slot=slot,
            label=label,
            ciphertext=ciphertext,
            key_version=key_version,
            last4=last4,
            provider_user_id=provider_user_id,
            validated_at=func.now(),
            created_at=func.now(),
            updated_at=func.now(),
            token_updated_at=func.now(),
        )
        .returning(ProviderCredential)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one()


async def replace_credential_token(
    session: AsyncSession,
    *,
    credential_id: uuid.UUID,
    owner_id: uuid.UUID,
    ciphertext: bytes,
    key_version: int,
    last4: str,
    provider_user_id: str | None,
) -> ProviderCredential:
    """Replace the secret of one key in place (same id: the AAD binds it): the key is healthy
    again (``status`` ok) and keeps its label, slot, cap and ``enabled``."""
    stmt = (
        update(ProviderCredential)
        .where(ProviderCredential.id == credential_id, ProviderCredential.owner_id == owner_id)
        .values(
            ciphertext=ciphertext,
            key_version=key_version,
            last4=last4,
            provider_user_id=provider_user_id,
            status="ok",
            exhausted_until=None,
            validated_at=func.now(),
            updated_at=func.now(),
            token_updated_at=func.now(),
        )
        .returning(ProviderCredential)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one()


async def update_credential(
    session: AsyncSession, owner_id: uuid.UUID, key_id: uuid.UUID, **values: object
) -> ProviderCredential | None:
    """Update the settings of one of the owner's keys (never the secret); ``updated_at`` moves."""
    stmt = (
        update(ProviderCredential)
        .where(ProviderCredential.id == key_id, ProviderCredential.owner_id == owner_id)
        .values(**values, updated_at=func.now())
        .returning(ProviderCredential)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def delete_credential_by_id(
    session: AsyncSession, owner_id: uuid.UUID, key_id: uuid.UUID
) -> bool:
    result = await session.execute(
        delete(ProviderCredential)
        .where(ProviderCredential.id == key_id, ProviderCredential.owner_id == owner_id)
        .returning(ProviderCredential.id)
        .execution_options(synchronize_session=False)
    )
    return result.scalar_one_or_none() is not None


async def upsert_credential(
    session: AsyncSession,
    *,
    credential_id: uuid.UUID,
    owner_id: uuid.UUID,
    provider: str,
    ciphertext: bytes,
    key_version: int,
    last4: str,
    provider_user_id: str | None,
) -> ProviderCredential:
    """Insert the owner's key for ``provider`` or replace it in place. A replacement keeps the
    existing row id (the AAD binds it), so the caller must pass that id when a row exists;
    callers serialise per owner by locking the account row first."""
    values = {
        "ciphertext": ciphertext,
        "key_version": key_version,
        "last4": last4,
        "provider_user_id": provider_user_id,
        "validated_at": func.now(),
        "updated_at": func.now(),
        "token_updated_at": func.now(),
    }
    stmt = (
        insert(ProviderCredential)
        .values(id=credential_id, owner_id=owner_id, provider=provider, slot=1, **values)
        .on_conflict_do_update(
            constraint="provider_credentials_owner_provider_key",
            set_=values,
            where=ProviderCredential.id == credential_id,
        )
        .returning(ProviderCredential)
        .execution_options(populate_existing=True)
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        # The row on conflict has another id: its AAD would not match this ciphertext.
        raise ConflictError("Your Apify token was changed at the same time. Try again.")
    return row


async def delete_credential(
    session: AsyncSession, owner_id: uuid.UUID, provider: str
) -> uuid.UUID | None:
    """Delete the owner's PRIMARY key for ``provider`` (the lowest slot); its id, or None."""
    primary = await get_credential(session, owner_id, provider)
    if primary is None:
        return None
    await session.execute(
        delete(ProviderCredential)
        .where(ProviderCredential.id == primary.id)
        .execution_options(synchronize_session=False)
    )
    return primary.id


async def get_provider_status(
    session: AsyncSession, owner_id: uuid.UUID
) -> ProviderStatus | None:
    return await session.get(ProviderStatus, owner_id, populate_existing=True)


async def upsert_provider_status(
    session: AsyncSession,
    owner_id: uuid.UUID,
    *,
    status: str,
    reason: str | None,
    exhausted_until: datetime | None,
) -> None:
    values = {
        "status": status,
        "reason": reason,
        "exhausted_until": exhausted_until,
        "updated_at": func.now(),
    }
    await session.execute(
        insert(ProviderStatus)
        .values(owner_id=owner_id, **values)
        .on_conflict_do_update(index_elements=[ProviderStatus.owner_id], set_=values)
    )


async def delete_provider_status(session: AsyncSession, owner_id: uuid.UUID) -> None:
    await session.execute(
        delete(ProviderStatus)
        .where(ProviderStatus.owner_id == owner_id)
        .execution_options(synchronize_session=False)
    )


async def get_spend_caps(session: AsyncSession, owner_id: uuid.UUID) -> SpendCaps | None:
    return await session.get(SpendCaps, owner_id, populate_existing=True)


async def upsert_spend_caps(
    session: AsyncSession, owner_id: uuid.UUID, *, per_run_usd: Decimal, monthly_usd: Decimal
) -> None:
    values = {"per_run_usd": per_run_usd, "monthly_usd": monthly_usd, "updated_at": func.now()}
    await session.execute(
        insert(SpendCaps)
        .values(owner_id=owner_id, **values)
        .on_conflict_do_update(index_elements=[SpendCaps.owner_id], set_=values)
    )
