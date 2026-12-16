"""listings.key_schemas: API DTOs of the Apify key pool (spec-apify-key-pool).

The token itself is write-only (:class:`app.modules.accounts.schemas.ProviderKeyInput`); no
model here has a field that could carry it.
"""

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.accounts.schemas import ProviderKeyInput

MAX_KEYS = 5
LABEL_MAX_LENGTH = 40
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
LABEL_MESSAGE = "A label is at most 40 characters of plain text."

KeyStatus = Literal["ok", "invalid", "exhausted", "not_permitted", "blocked", "needs_reentry"]


def clean_label(value: object) -> object:
    """Trim and collapse whitespace; refuse control characters and anything over 40."""
    if value is None or not isinstance(value, str):
        return value
    if _CONTROL.search(value):
        raise PydanticCustomError("label_format", LABEL_MESSAGE)
    value = " ".join(value.split())
    if len(value) > LABEL_MAX_LENGTH:
        raise PydanticCustomError("label_format", LABEL_MESSAGE)
    return value


class ProviderKeyOut(BaseModel):
    """One of my Apify keys. Never the token: ``last4`` only. ``status`` is the effective
    status now (an exhausted key whose end time has passed reads ``ok``); ``usable`` is
    ``enabled`` and ``ok``. The spend figures are this UTC month's, from the key's runs;
    ``remaining_usd`` is ``max(0, cap - committed)``."""

    id: uuid.UUID
    label: str
    slot: int
    last4: str
    enabled: bool
    status: KeyStatus
    status_until: datetime | None
    usable: bool
    is_primary: bool
    validated_at: datetime
    created_at: datetime
    monthly_cap_usd: float
    monthly_cap_is_default: bool
    spent_usd: float
    committed_usd: float
    remaining_usd: float


class ProviderKeyPool(BaseModel):
    """My keys in slot order and the pooled budget: ``budget_left_usd`` is the sum of the
    usable keys' ``remaining_usd``; ``monthly_cap_usd`` the sum of the enabled keys' caps (the
    default cap with no key); ``next_key_id`` the key the next run would use (null when none)."""

    keys: list[ProviderKeyOut]
    max_keys: int
    usable_keys: int
    next_key_id: uuid.UUID | None
    budget_left_usd: float
    monthly_cap_usd: float


class ProviderKeyAdd(ProviderKeyInput):
    """A key to validate and store, with an optional label (default ``Key <slot>``)."""

    label: str | None = None

    @field_validator("label", mode="before")
    @classmethod
    def _label(cls, v: object) -> object:
        return clean_label(v)


class ProviderKeyTokenInput(ProviderKeyInput):
    """A new token for an existing key."""


class ProviderKeyUpdate(BaseModel):
    """Change a key. Every field is optional and at least one is required. ``monthly_cap_usd``
    null resets the cap to the default; otherwise 0.25 to 100 and at least the per-run cap."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1)
    enabled: bool | None = None
    monthly_cap_usd: Decimal | None = Field(
        default=None, ge=Decimal("0.25"), le=Decimal(100), decimal_places=4
    )

    @field_validator("label", mode="before")
    @classmethod
    def _label(cls, v: object) -> object:
        return clean_label(v)

    @model_validator(mode="after")
    def _something(self) -> "ProviderKeyUpdate":
        if not self.model_fields_set:
            raise PydanticCustomError("empty_update", "Send at least one field to change.")
        if "label" in self.model_fields_set and self.label is None:
            raise PydanticCustomError("label_format", LABEL_MESSAGE)
        if "enabled" in self.model_fields_set and self.enabled is None:
            raise PydanticCustomError("enabled_format", "enabled is true or false.")
        return self


__all__ = [
    "MAX_KEYS",
    "KeyStatus",
    "ProviderKeyAdd",
    "ProviderKeyOut",
    "ProviderKeyPool",
    "ProviderKeyTokenInput",
    "ProviderKeyUpdate",
]
