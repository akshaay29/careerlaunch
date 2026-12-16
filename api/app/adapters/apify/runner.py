"""``ApifyProviderRunner``: the ProviderRunner port on the Apify REST API (AD-12).

Every request sends ``Authorization: Bearer <token>`` and ``x-apify-integration-platform:
<APIFY_INTEGRATION_PLATFORM>``. The token is only ever in that header: never in a URL, a log
line, an exception message or a ``repr``.

Token validation is ``GET <APIFY_API_BASE>/v2/users/me``. Response mapping:

* 200 with a JSON object whose ``data`` is an object: valid; ``data.id`` is the provider
  user id when it is a non-empty string (else None). Any other 200 body: unavailable.
* 401: :class:`ProviderKeyInvalid` (Apify's ``invalid-token``: wrong, revoked or expired).
* 403 with error type ``insufficient-permissions``: valid. Apify authenticated the token but
  its scope does not cover reading the account (a scoped token with Run permission on
  approved actors only may be refused here); ``user_id`` is None.
* any other 403: :class:`ProviderKeyInvalid` (e.g. a blocked or disabled account).
* 429, 5xx, timeouts, transport errors and an unusable base URL (``InvalidURL``,
  ``UnsupportedProtocol``): :class:`ProviderUnavailable`.
* anything else (other 4xx, a 200 that is not JSON): :class:`ProviderUnavailable`, since
  it says nothing reliable about the token.

Runs (Story 2.3), same headers and the same transport mapping:

* ``start_run``: ``POST /v2/acts/<owner>~<name>/runs?maxItems=<n>&maxTotalChargeUsd=<usd>``
  with the input as the JSON body; returns ``data.id``. The run is asynchronous: the call
  never waits for it to finish. Whenever the POST may have reached Apify and its answer is
  unusable, it raises :class:`ProviderStartUnknown` (a run may be live, its id unknown): a
  read/write timeout or transport error after the connection opened, any 5xx (it may come
  from a proxy in front of a run that started), a 2xx that is not JSON or has no run id, any
  other status without Apify's own ``error`` body. Plain :class:`ProviderUnavailable` is kept
  for definite refusals: a connection that never opened (connect error or timeout, pool
  timeout, proxy error, unusable URL) and Apify's own 4xx/429 error answer. 401/402/403 map
  as below. A 400 ``max-total-charge-usd-below-minimum`` (the actor's minimum is above the
  run's cap) is :class:`ProviderChargeBelowMinimum` (spec-personal-sources).
* ``get_run``: ``GET /v2/actor-runs/<id>``: ``data.status``, ``data.usageTotalUsd`` and
  ``data.defaultDatasetId``. The transitional ``TIMING-OUT`` and ``ABORTING`` read as
  ``RUNNING`` (poll again).
* ``fetch_items``: ``GET /v2/datasets/<id>/items?format=json&clean=true&offset=<o>&limit=<n>``,
  paged by :data:`FETCH_PAGE_SIZE` items so each response stays far under the size cap.
* ``abort_run``: ``POST /v2/actor-runs/<id>/abort``; best effort: any error is logged (type
  and status only) and swallowed, and aborting a finished run is harmless.
* Status mapping for run calls: 401 :class:`ProviderKeyInvalid`; 402 and 403
  :class:`ProviderRejected`; 429, 5xx, other 4xx and unusable bodies
  :class:`ProviderUnavailable`. The rejection ``kind`` (Story 2.4) comes from the status and
  Apify's error type: an error type about usage, credit or payment (e.g.
  ``not-enough-usage-to-run-paid-actor``), or a 402 with no error type, is ``credit``; a 402
  or 403 about memory, concurrent runs or a rate limit (``actor-memory-limit-exceeded`` is
  Apify's documented 402 type) is ``limit``: the account is busy, not out of credit, so
  nothing is paused; 403 ``insufficient-permissions`` is ``permission``; any other 403 is
  ``blocked``.

Billing cycle (Story 2.4): ``billing_cycle_end`` reads ``data.monthlyUsageCycle.endAt``
(ISO 8601, UTC) from ``GET /v2/users/me/limits``. It never raises: any failure is logged and
gives None.

Response size: every response body is streamed and read up to ``max_response_bytes``
(``APIFY_MAX_RESPONSE_BYTES``, 10 MiB by default), the dataset download included. A body over
the cap (by ``Content-Length``, or while streaming, counting decoded bytes) is never held
whole: :class:`ProviderResponseTooLarge` (a :class:`ProviderUnavailable`) is raised and logged
by its type only. A non-2xx answer is never "too large": only its first
:data:`ERROR_PREFIX_BYTES` are read, and it is mapped by its status as usual.
"""

import json as jsonlib
import logging
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from pydantic import SecretStr

from app.core.config import ACTOR_RE, DEFAULT_APIFY_MAX_RESPONSE_BYTES, Settings, get_settings
from app.ports.provider_runner import (
    ProviderAccount,
    ProviderChargeBelowMinimum,
    ProviderKeyInvalid,
    ProviderRejected,
    ProviderResponseTooLarge,
    ProviderStartUnknown,
    ProviderUnavailable,
    RejectionKind,
    RunState,
    RunStatus,
)

logger = logging.getLogger("app.adapters.apify")

DEFAULT_TIMEOUT_SECONDS = 15.0
# Dataset items fetched per request: a normal page is far under the response size cap.
FETCH_PAGE_SIZE = 100
# How much of a non-2xx body is read (enough for Apify's error type).
ERROR_PREFIX_BYTES = 64 * 1024
INTEGRATION_HEADER = "x-apify-integration-platform"
INSUFFICIENT_PERMISSIONS = "insufficient-permissions"
# A start refused because ``maxTotalChargeUsd`` is below the actor's own minimum.
CHARGE_BELOW_MINIMUM = "max-total-charge-usd-below-minimum"
_MINIMUM_RE = re.compile(r"\$\s?([0-9]+(?:\.[0-9]+)?)")
# Error types about exhausted usage or credit (Apify uses e.g.
# ``not-enough-usage-to-run-paid-actor``). Matched on the lower-cased type.
_CREDIT_TYPE_RE = re.compile(r"usage|credit|payment")
_LIMIT_TYPE_RE = re.compile(r"memory|concurren|rate-limit|too-many")
_ID_RE = re.compile(r"^[A-Za-z0-9]{1,64}$")
_STATUSES: dict[str, RunStatus] = {
    "READY": "READY",
    "RUNNING": "RUNNING",
    "TIMING-OUT": "RUNNING",
    "ABORTING": "RUNNING",
    "SUCCEEDED": "SUCCEEDED",
    "FAILED": "FAILED",
    "TIMED-OUT": "TIMED-OUT",
    "ABORTED": "ABORTED",
}


@dataclass(frozen=True)
class _Reply:
    """A response read within the size cap: its status and its (decoded) body."""

    status_code: int
    content: bytes

    def json(self) -> Any:
        """The body as JSON (``ValueError`` when it is not)."""
        return jsonlib.loads(self.content)


def _error_type(response: _Reply) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    value = error.get("type") if isinstance(error, dict) else None
    return value if isinstance(value, str) else None


def _minimum_usd(response: _Reply) -> float | None:
    """The minimum named in Apify's message ("... allowed minimum of $0.50"), or None."""
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    match = _MINIMUM_RE.search(message) if isinstance(message, str) else None
    if match is None:
        return None
    value = float(match.group(1))
    return value if math.isfinite(value) else None


def rejection_kind(status: int, error_type: str | None) -> RejectionKind:
    """Why Apify refused a run call (HTTP 402 or 403). Apify documents 402 as "plan limit
    exceeded, insufficient usage": its only listed type is ``actor-memory-limit-exceeded``,
    which is NOT out of credit (the account's runs already use all its memory: try later), so
    only a credit/usage/payment error type, or a 402 with no type at all, is ``credit``; a
    memory, concurrency or rate limit is ``limit`` (the key is fine: no mark, no pause)."""
    kind = error_type.lower() if error_type is not None else None
    if kind is not None and _CREDIT_TYPE_RE.search(kind):
        return "credit"
    if status == 402:
        return "credit" if kind is None else "limit"
    if kind is not None and _LIMIT_TYPE_RE.search(kind):
        return "limit"
    if error_type == INSUFFICIENT_PERMISSIONS:
        return "permission"
    return "blocked"


def _data(body: Any, call: str) -> dict[str, Any]:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        logger.warning("apify_bad_response", extra={"call": call})
        raise ProviderUnavailable("Apify returned an unexpected response")
    return data


# Failures before the request could reach Apify: the connection never opened.
_PRE_SEND_ERRORS: tuple[type[Exception], ...] = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.ProxyError,
    httpx.UnsupportedProtocol,
    httpx.InvalidURL,
)


class _MaybeSent(ProviderUnavailable):
    """A transport failure after the connection opened: the request may have reached Apify.
    For a run start that is :class:`ProviderStartUnknown`; for anything else just
    :class:`ProviderUnavailable`."""


def _check_id(value: str, what: str) -> None:
    if not isinstance(value, str) or not _ID_RE.fullmatch(value):
        raise ValueError(f"{what} is not an Apify id")


def _raise_refusal(response: _Reply) -> None:
    """401 :class:`ProviderKeyInvalid`; 402/403 :class:`ProviderRejected`; else nothing."""
    status = response.status_code
    if status == 401:
        raise ProviderKeyInvalid("Apify rejected the token (401)")
    if status in (402, 403):
        error_type = _error_type(response)
        kind = rejection_kind(status, error_type)
        logger.warning(
            "apify_run_refused",
            extra={"status": status, "error_type": error_type, "kind": kind},
        )
        raise ProviderRejected(f"Apify refused the run call ({status})", kind=kind)


def _start_unknown(why: str, **extra: Any) -> ProviderStartUnknown:
    logger.warning("apify_start_unknown", extra={"why": why, **extra})
    return ProviderStartUnknown(f"Apify start could not be confirmed: {why}")


class ApifyProviderRunner:
    def __init__(
        self,
        api_base: str,
        integration_platform: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_response_bytes: int = DEFAULT_APIFY_MAX_RESPONSE_BYTES,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        self._base = api_base.rstrip("/")
        self._platform = integration_platform
        self._transport = transport
        self._timeout = timeout
        self._max_bytes = max_response_bytes

    def __repr__(self) -> str:
        return f"ApifyProviderRunner(api_base={self._base!r})"

    async def _send(
        self,
        method: str,
        path: str,
        token: SecretStr,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
    ) -> _Reply:
        """One request with the bearer token and the integration header, its body streamed
        and read up to the size cap. Transport failures are :class:`ProviderUnavailable` and
        a body over the cap :class:`ProviderResponseTooLarge`; mapping the status is the
        caller's job."""
        if not isinstance(token, SecretStr):
            raise TypeError("token must be a SecretStr")
        try:
            async with httpx.AsyncClient(
                base_url=self._base,
                transport=self._transport,
                timeout=self._timeout,
                follow_redirects=False,
            ) as client:
                async with client.stream(
                    method,
                    path,
                    params=params,
                    json=json,
                    headers={
                        "Authorization": f"Bearer {token.get_secret_value()}",
                        INTEGRATION_HEADER: self._platform,
                        "Accept": "application/json",
                    },
                ) as response:
                    return _Reply(response.status_code, await self._read_capped(response))
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            # HTTPError covers timeouts, transport errors and UnsupportedProtocol; a malformed
            # base URL raises InvalidURL, which is not an HTTPError.
            # Only the exception type: an httpx message can echo the request.
            logger.warning("apify_request_failed", extra={"exc_type": type(exc).__name__})
            error = ProviderUnavailable if isinstance(exc, _PRE_SEND_ERRORS) else _MaybeSent
            raise error(f"Apify request failed: {type(exc).__name__}") from None

    async def _read_capped(self, response: httpx.Response) -> bytes:
        """The body, refused as soon as it is over the cap: first by ``Content-Length``, then
        while streaming (decoded bytes), so an oversized body is never held whole. A non-2xx
        body is cut to its first :data:`ERROR_PREFIX_BYTES` instead (never refused)."""
        if not 200 <= response.status_code < 300:
            prefix = bytearray()
            async for chunk in response.aiter_bytes():
                prefix += chunk
                if len(prefix) >= ERROR_PREFIX_BYTES:
                    break
            return bytes(prefix[:ERROR_PREFIX_BYTES])
        declared = response.headers.get("content-length", "").strip()
        if declared.isascii() and declared.isdecimal() and int(declared) > self._max_bytes:
            self._too_large()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > self._max_bytes:
                self._too_large()
        return bytes(body)

    def _too_large(self) -> None:
        logger.warning(
            "apify_response_too_large", extra={"exc_type": ProviderResponseTooLarge.__name__}
        )
        raise ProviderResponseTooLarge(f"Apify response is larger than {self._max_bytes} bytes")

    async def validate_token(self, token: SecretStr) -> ProviderAccount:
        response = await self._send("GET", "/v2/users/me", token)
        status = response.status_code
        if status == 200:
            try:
                body = response.json()
            except ValueError:
                logger.warning("apify_bad_response", extra={"status": status})
                raise ProviderUnavailable("Apify returned an unreadable response") from None
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, dict):
                # Not Apify's user payload: nothing proves the token was checked.
                logger.warning("apify_bad_response", extra={"status": status})
                raise ProviderUnavailable("Apify returned an unexpected response")
            user_id = data.get("id")
            return ProviderAccount(
                user_id=user_id if isinstance(user_id, str) and user_id.strip() else None
            )
        if status == 401:
            raise ProviderKeyInvalid("Apify rejected the token (401)")
        if status == 403:
            if _error_type(response) == INSUFFICIENT_PERMISSIONS:
                return ProviderAccount(user_id=None)
            raise ProviderKeyInvalid("Apify refused the token (403)")
        logger.warning("apify_error_status", extra={"status": status})
        raise ProviderUnavailable(f"Apify returned HTTP {status}")

    # ----------------------------------------------------------------------- runs

    async def _run_call(
        self,
        method: str,
        path: str,
        token: SecretStr,
        *,
        ok: tuple[int, ...] = (200,),
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        """A run call: the parsed JSON body on an ``ok`` status, else the run-call mapping."""
        response = await self._send(method, path, token, params=params, json=json)
        status = response.status_code
        if status in ok:
            try:
                return response.json()
            except ValueError:
                logger.warning("apify_bad_response", extra={"status": status})
                raise ProviderUnavailable("Apify returned an unreadable response") from None
        _raise_refusal(response)
        logger.warning("apify_error_status", extra={"status": status})
        raise ProviderUnavailable(f"Apify returned HTTP {status}")

    async def start_run(
        self,
        token: SecretStr,
        actor: str,
        run_input: dict[str, Any],
        *,
        max_items: int,
        max_charge_usd: float,
    ) -> str:
        if not isinstance(actor, str) or not ACTOR_RE.fullmatch(actor):
            raise ValueError("actor must look like 'owner/name'")
        if max_items < 1 or not (math.isfinite(max_charge_usd) and max_charge_usd > 0):
            raise ValueError("every run needs a positive max_items and max_charge_usd")
        try:
            response = await self._send(
                "POST",
                f"/v2/acts/{actor.replace('/', '~')}/runs",
                token,
                params={
                    "maxItems": str(max_items),
                    "maxTotalChargeUsd": format(Decimal(str(max_charge_usd)), "f"),
                },
                json=run_input,
            )
        except _MaybeSent:
            raise _start_unknown("transport") from None
        except ProviderResponseTooLarge:
            raise _start_unknown("too_large") from None
        status = response.status_code
        if status in (200, 201):
            try:
                body = response.json()
            except ValueError:
                raise _start_unknown("unreadable", status=status) from None
            data = body.get("data") if isinstance(body, dict) else None
            run_id = data.get("id") if isinstance(data, dict) else None
            if not isinstance(run_id, str) or not _ID_RE.fullmatch(run_id):
                raise _start_unknown("no_run_id", status=status)
            return run_id
        _raise_refusal(response)
        if status == 400 and _error_type(response) == CHARGE_BELOW_MINIMUM:
            # spec-personal-sources: the actor's own minimum is above the run's cap. No run
            # started; the same cap gets the same answer, so it is never retried.
            minimum = _minimum_usd(response)
            logger.warning(
                "apify_charge_below_minimum", extra={"status": status, "minimum_usd": minimum}
            )
            raise ProviderChargeBelowMinimum(
                "Apify refused the run's cost cap as below the actor's minimum",
                minimum_usd=minimum,
            )
        if 400 <= status < 500 and _error_type(response) is not None:
            # Apify's own refusal (e.g. 400 invalid input, 404, 429): no run was started.
            logger.warning("apify_error_status", extra={"status": status})
            raise ProviderUnavailable(f"Apify returned HTTP {status}")
        raise _start_unknown("status", status=status)

    async def get_run(self, token: SecretStr, run_id: str) -> RunState:
        _check_id(run_id, "run_id")
        data = _data(await self._run_call("GET", f"/v2/actor-runs/{run_id}", token), "get_run")
        raw_status = data.get("status")
        status = _STATUSES.get(raw_status) if isinstance(raw_status, str) else None
        if status is None:
            logger.warning("apify_bad_response", extra={"call": "get_run"})
            raise ProviderUnavailable("Apify returned an unknown run status")
        usage = data.get("usageTotalUsd")
        dataset_id = data.get("defaultDatasetId")
        usage_usd = (
            float(usage)
            if isinstance(usage, (int, float))
            and not isinstance(usage, bool)
            and math.isfinite(usage)
            and usage >= 0
            else None
        )
        return RunState(
            status=status,
            usage_usd=usage_usd,
            dataset_id=dataset_id
            if isinstance(dataset_id, str) and _ID_RE.fullmatch(dataset_id)
            else None,
        )

    async def fetch_items(
        self, token: SecretStr, dataset_id: str, *, limit: int
    ) -> list[dict[str, Any]]:
        _check_id(dataset_id, "dataset_id")
        items: list[dict[str, Any]] = []
        offset = 0
        while offset < limit:
            page_limit = min(FETCH_PAGE_SIZE, limit - offset)
            body = await self._run_call(
                "GET",
                f"/v2/datasets/{dataset_id}/items",
                token,
                params={
                    "format": "json",
                    "clean": "true",
                    "offset": str(offset),
                    "limit": str(page_limit),
                },
            )
            if not isinstance(body, list):
                logger.warning("apify_bad_response", extra={"call": "fetch_items"})
                raise ProviderUnavailable("Apify returned an unexpected dataset response")
            page = body[:page_limit]
            items.extend(item for item in page if isinstance(item, dict))
            offset += len(page)
            if len(page) < page_limit:
                break  # the dataset has no more items
        return items

    async def abort_run(self, token: SecretStr, run_id: str) -> None:
        _check_id(run_id, "run_id")
        try:
            await self._run_call("POST", f"/v2/actor-runs/{run_id}/abort", token)
        except Exception as exc:  # best effort: never fails the caller
            logger.warning("apify_abort_failed", extra={"exc_type": type(exc).__name__})

    async def billing_cycle_end(self, token: SecretStr) -> datetime | None:
        try:
            body = await self._run_call("GET", "/v2/users/me/limits", token)
            cycle = _data(body, "limits").get("monthlyUsageCycle")
            end = cycle.get("endAt") if isinstance(cycle, dict) else None
            if not isinstance(end, str):
                raise ValueError("no monthlyUsageCycle.endAt")
            parsed = datetime.fromisoformat(end.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
        except Exception as exc:  # never raises: the caller falls back
            logger.warning("apify_limits_failed", extra={"exc_type": type(exc).__name__})
            return None


def from_settings(settings: Settings | None = None) -> ApifyProviderRunner:
    """The production adapter, from ``APIFY_API_BASE`` and ``APIFY_INTEGRATION_PLATFORM``."""
    settings = settings or get_settings()
    return ApifyProviderRunner(
        settings.apify_api_base,
        settings.apify_integration_platform,
        max_response_bytes=settings.apify_max_response_bytes,
    )
