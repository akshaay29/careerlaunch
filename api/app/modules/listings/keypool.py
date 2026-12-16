"""listings.keypool: the Student's Apify key pool as the spend path sees it (spec-apify-key-pool).

Pure selection over what the database says: the keys (``accounts``), each key's monthly cap and
what its runs have spent and committed this UTC month (``provider_runs.key_id``). The same code
serves the real start (under the owner's spend lock) and the read-only plan.
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.accounts import service as accounts_service
from app.modules.listings import repo

ZERO = Decimal("0")


@dataclass(frozen=True)
class PoolKey:
    """One key with its effective monthly cap and this month's spend. ``committed`` is spent
    plus what its runs in flight may still charge."""

    key: accounts_service.KeyView
    cap: Decimal
    cap_is_default: bool
    spent: Decimal
    committed: Decimal

    @property
    def id(self) -> uuid.UUID:
        return self.key.id

    @property
    def usable(self) -> bool:
        return self.key.usable

    @property
    def remaining(self) -> Decimal:
        return max(ZERO, self.cap - self.committed)


@dataclass(frozen=True)
class Pool:
    """The owner's keys in slot order, their caps and spend. ``unkeyed`` is the committed spend
    of runs with no key (a removed key's), which no key's budget counts."""

    keys: list[PoolKey]
    caps: accounts_service.SpendCapsView
    unkeyed: Decimal = ZERO

    @property
    def usable(self) -> list[PoolKey]:
        return [k for k in self.keys if k.usable]

    def has_usable(self) -> bool:
        return any(k.usable for k in self.keys)

    def rollup_is_stale(self) -> bool:
        """The owner-level pause (written when no key was usable) no longer holds: a key whose
        credit exhaustion has ended is usable again. Otherwise the roll-up stands."""
        return any(k.usable and k.key.lapsed for k in self.keys)

    def pick(
        self,
        charge: Decimal,
        *,
        reserved: Mapping[uuid.UUID, Decimal] | None = None,
        exclude: Collection[uuid.UUID] = (),
    ) -> PoolKey | None:
        """The first usable key, in slot order, whose budget left (less what earlier sources of
        the same plan ``reserved`` on it) covers ``charge`` (a run's worst case)."""
        reserved = reserved or {}
        for key in self.keys:
            if not key.usable or key.id in exclude:
                continue
            if key.remaining - reserved.get(key.id, ZERO) >= charge:
                return key
        return None

    def refusal(self) -> str:
        """Why :meth:`pick` found nothing: ``no_key`` (no keys), ``no_usable_key`` (none enabled
        and healthy) or ``monthly_cap`` (usable keys, none with the budget)."""
        if not self.keys:
            return "no_key"
        if not self.has_usable():
            return "no_usable_key"
        return "monthly_cap"

    @property
    def budget_left(self) -> Decimal:
        """The pooled budget: what the usable keys have left this month. With no key at all, the
        default monthly cap less what the Student's runs committed (the figure before keys had
        caps of their own)."""
        if not self.keys:
            return max(ZERO, self.caps.monthly_usd - self.unkeyed)
        return sum((k.remaining for k in self.usable), ZERO)

    @property
    def monthly_cap_total(self) -> Decimal:
        """The sum of the enabled keys' monthly caps (the default cap with no key)."""
        if not self.keys:
            return self.caps.monthly_usd
        return sum((k.cap for k in self.keys if k.key.enabled), ZERO)

    def get(self, key_id: uuid.UUID | None) -> PoolKey | None:
        return next((k for k in self.keys if k.id == key_id), None)


async def load_pool(
    session: AsyncSession,
    owner_id: uuid.UUID,
    now: datetime,
    *,
    month_start: datetime,
    caps: accounts_service.SpendCapsView | None = None,
) -> Pool:
    """Read the owner's pool: their keys, caps and this month's spend per key. Under the owner's
    spend lock for a start; lock-free for a status read."""
    caps = caps or await accounts_service.get_spend_caps(session, owner_id)
    keys = await accounts_service.list_keys(session, owner_id, now)
    spend = await repo.month_spend_by_key(session, month_start, owner_id)
    pooled = [
        PoolKey(
            key=k,
            cap=k.own_cap if k.own_cap is not None else caps.monthly_usd,
            cap_is_default=k.own_cap is None,
            spent=spend[k.id].spent if k.id in spend else ZERO,
            committed=spend[k.id].committed if k.id in spend else ZERO,
        )
        for k in keys
    ]
    unkeyed = spend[None].committed if None in spend else ZERO
    if not keys:
        # No key: every run of the owner counts toward the legacy figure.
        unkeyed = sum((m.committed for m in spend.values()), ZERO)
    return Pool(pooled, caps, unkeyed)
