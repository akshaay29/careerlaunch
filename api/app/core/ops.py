"""Operational log and admin audit (AD-18).

``ops_events`` is append-only and holds ids and integer counts only; ``admin_audit`` is
insert-only.

Every module writes through :func:`record_event`. It inserts on the caller's session and never
commits; the caller's unit of work decides. Never pass personal data, bodies or secrets: the
signature only admits ids, a short type name and integer counts.
"""

import json
import logging
import re
import uuid
from collections.abc import Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("app.ops")

# Kinds and entity types are short machine names, e.g. ``job.succeeded`` / ``accounts.purge_files``.
_NAME_RE = re.compile(r"^[a-z][a-z0-9_.:-]{0,99}$")
_COUNT_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# An owner whose account no longer exists (deleted, e.g. a purge job running after account
# deletion) is stored as NULL instead of failing the foreign key (AD-17: Student FKs on
# global rows are NULL once the Student is gone).
_INSERT = text(
    """
    INSERT INTO ops_events (id, kind, owner_id, entity_type, entity_id, counts)
    SELECT :id, :kind,
           (SELECT a.id FROM accounts a WHERE a.id = CAST(:owner_id AS uuid)),
           :entity_type, :entity_id, CAST(:counts AS jsonb)
    RETURNING owner_id
    """
)


def _check_name(field: str, value: str) -> None:
    if not isinstance(value, str) or not _NAME_RE.fullmatch(value):
        raise ValueError(f"{field} must be a short lower-case machine name, got {value!r}")


def _check_id(field: str, value: object) -> None:
    if value is not None and not isinstance(value, uuid.UUID):
        raise ValueError(f"{field} must be a uuid.UUID or None")


def _check_counts(counts: Mapping[str, int] | None) -> dict[str, int]:
    if counts is None:
        return {}
    checked: dict[str, int] = {}
    for key, value in counts.items():
        if not isinstance(key, str) or not _COUNT_KEY_RE.fullmatch(key):
            raise ValueError(f"counts keys must be snake_case names, got {key!r}")
        # bool is an int subclass; it is not a count.
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"counts[{key!r}] must be an int")
        checked[key] = value
    return checked


async def record_event(
    session: AsyncSession,
    kind: str,
    *,
    owner_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    counts: dict[str, int] | None = None,
) -> uuid.UUID:
    """Append one ``ops_events`` row on ``session`` (no commit). Returns the new id.

    An ``owner_id`` with no ``accounts`` row (a deleted Student) is stored as NULL."""
    _check_name("kind", kind)
    if entity_type is not None:
        _check_name("entity_type", entity_type)
    _check_id("owner_id", owner_id)
    _check_id("entity_id", entity_id)
    payload = _check_counts(counts)

    event_id = uuid.uuid7()
    stored_owner = (
        await session.execute(
            _INSERT,
            {
                "id": event_id,
                "kind": kind,
                "owner_id": owner_id,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "counts": json.dumps(payload),
            },
        )
    ).scalar_one()
    if owner_id is not None and stored_owner is None:
        # Expected for a deleted owner (purge jobs); otherwise a caller passed a wrong id.
        logger.warning(
            "ops_event_owner_dropped",
            extra={"event_id": str(event_id), "kind": kind, "owner_id": str(owner_id)},
        )
    return event_id


_LOCK_KEY = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
_EXISTS = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM ops_events
        WHERE owner_id = :owner_id AND kind = :kind
          AND entity_type = :entity_type AND entity_id = :entity_id
    )
    """
)


async def record_event_once(
    session: AsyncSession,
    kind: str,
    *,
    owner_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    counts: dict[str, int] | None = None,
) -> bool:
    """Like :func:`record_event`, unless an event with the same ``kind``, ``owner_id``,
    ``entity_type`` and ``entity_id`` is already there: then nothing is written. Returns
    whether the event was recorded. Concurrent callers are serialised by a transaction-level
    advisory lock on that key (held until the caller's commit or rollback), so at most one
    of them records it. Never commits."""
    _check_name("kind", kind)
    _check_name("entity_type", entity_type)
    _check_id("owner_id", owner_id)
    _check_id("entity_id", entity_id)
    if owner_id is None or entity_id is None:
        raise ValueError("record_event_once needs an owner_id and an entity_id")
    params = {
        "owner_id": owner_id,
        "kind": kind,
        "entity_type": entity_type,
        "entity_id": entity_id,
    }
    await session.execute(_LOCK_KEY, {"key": f"{kind}:{owner_id}:{entity_type}:{entity_id}"})
    if (await session.execute(_EXISTS, params)).scalar():
        return False
    await record_event(
        session,
        kind,
        owner_id=owner_id,
        entity_type=entity_type,
        entity_id=entity_id,
        counts=counts,
    )
    return True


# --------------------------------------------------------------------------- admin audit

_INSERT_AUDIT = text(
    """
    INSERT INTO admin_audit (id, actor_id, action, target_account_id)
    VALUES (:id, :actor_id, :action, :target_account_id)
    """
)


async def record_audit(
    session: AsyncSession,
    action: str,
    *,
    actor_id: uuid.UUID | None,
    target_account_id: uuid.UUID | None,
) -> uuid.UUID:
    """Insert one ``admin_audit`` row on ``session`` (no commit). Returns the new id.

    ``admin_audit`` is insert-only (AD-18): a trigger rejects DELETE and every UPDATE except
    ``ON DELETE SET NULL`` on the account references. ``actor_id=None`` means the system (e.g.
    the ``promote-admin`` CLI). ``action`` is a machine name such as ``account.promote_admin``.
    """
    _check_name("action", action)
    _check_id("actor_id", actor_id)
    _check_id("target_account_id", target_account_id)
    audit_id = uuid.uuid7()
    await session.execute(
        _INSERT_AUDIT,
        {
            "id": audit_id,
            "actor_id": actor_id,
            "action": action,
            "target_account_id": target_account_id,
        },
    )
    return audit_id
