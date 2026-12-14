"""Capped, retried, polite JSON GET/POST for the job-board adapters.

Every body is streamed and read only up to ``max_bytes`` (by ``Content-Length`` first, then
while streaming), so an oversized answer is never held whole. Network errors, 5xx and 429
are retried ``retries`` times with exponential backoff (``Retry-After`` honoured up to
``MAX_RETRY_AFTER``; never less than ``min_retry_wait``). Errors are :class:`BoardFetchError`
with a body-free ``kind``.

Redirects are not followed blindly: only a same-host https redirect is, at most
``MAX_REDIRECTS`` times (anything else is the ``redirect`` kind).

A :class:`BodyGate` keeps memory flat: a body over ``large_bytes`` (declared or found while
streaming) waits until no other body is being read or parsed, and holds the others back
until it is parsed.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.ports.job_board import BoardFetchError

logger = logging.getLogger("app.adapters.job_boards")

USER_AGENT = "CareerLaunchBot/1.0 (+https://getcareerlaunch.vercel.app)"
TIMEOUT = httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=10.0)
DEFAULT_MAX_BYTES = 20 * 1024 * 1024
LARGE_BODY_BYTES = 6 * 1024 * 1024
MAX_RETRY_AFTER = 30.0
BACKOFF_BASE = 1.5
MAX_REDIRECTS = 3
_REDIRECTS = (301, 302, 303, 307, 308)


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        follow_redirects=False,
        transport=transport,
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
    )


class BodyGate:
    """A readers-writer gate over response bodies: any number of small bodies at once, or
    one large body alone. A body turns large mid-read with :meth:`_Hold.go_large`."""

    def __init__(self, large_bytes: int = LARGE_BODY_BYTES) -> None:
        self.large_bytes = large_bytes
        self._cond = asyncio.Condition()
        self._readers = 0
        self._writer = False
        self._waiting = 0

    @asynccontextmanager
    async def hold(self) -> AsyncIterator["_Hold"]:
        held = _Hold(self)
        async with self._cond:
            await self._cond.wait_for(lambda: not self._writer and self._waiting == 0)
            self._readers += 1
        try:
            yield held
        finally:
            async with self._cond:
                if held.large:
                    self._writer = False
                else:
                    self._readers -= 1
                self._cond.notify_all()


class _Hold:
    def __init__(self, gate: BodyGate) -> None:
        self._gate = gate
        self.large = False

    async def go_large(self) -> None:
        """Wait until this is the only body in flight, then keep the others out."""
        if self.large:
            return
        gate = self._gate
        async with gate._cond:
            gate._readers -= 1
            gate._waiting += 1
            gate._cond.notify_all()
            try:
                await gate._cond.wait_for(lambda: not gate._writer and gate._readers == 0)
            except BaseException:
                gate._waiting -= 1
                gate._readers += 1  # released as a reader by hold()
                gate._cond.notify_all()
                raise
            gate._waiting -= 1
            gate._writer = True
            self.large = True


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        return min(max(float(value), 0.0), MAX_RETRY_AFTER)
    except ValueError:
        return None


async def _read_capped(
    response: httpx.Response, max_bytes: int, held: "_Hold | None" = None
) -> bytearray:
    declared = response.headers.get("content-length")
    if declared is not None and declared.isdigit():
        if int(declared) > max_bytes:
            raise BoardFetchError("too_large")
        if held is not None and int(declared) > held._gate.large_bytes:
            await held.go_large()
    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > max_bytes:
            raise BoardFetchError("too_large")
        body.extend(chunk)
        if held is not None and not held.large and len(body) > held._gate.large_bytes:
            await held.go_large()
    return body


def _status_kind(status: int) -> str:
    if status == 404:
        return "http_404"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "http_5xx"
    return "http_4xx"


def _same_host_redirect(response: httpx.Response) -> httpx.URL | None:
    """The redirect target when it is https on the same host, else None."""
    location = response.headers.get("location")
    if not location:
        return None
    try:
        target = response.url.join(location)
    except (httpx.InvalidURL, ValueError):
        return None
    if target.scheme != "https" or target.host != response.url.host:
        return None
    return target


async def fetch_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    method: str = "GET",
    json_body: Any = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    retries: int = 2,
    min_retry_wait: float = 0.0,
    gate: BodyGate | None = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> Any:
    """The parsed JSON answer of one request. Raises :class:`BoardFetchError`."""
    attempt = 0
    redirects = 0
    target: str | httpx.URL = url
    while True:
        wait: float | None = None
        try:
            async with client.stream(method, target, params=params, json=json_body) as response:
                if response.status_code in _REDIRECTS:
                    redirect = _same_host_redirect(response)
                    if redirect is None or redirects >= MAX_REDIRECTS:
                        raise BoardFetchError("redirect")
                    redirects += 1
                    target, params = redirect, None
                    continue
                if response.status_code >= 400:
                    kind = _status_kind(response.status_code)
                    if kind == "rate_limited" or kind == "http_5xx":
                        wait = _retry_after(response)
                    raise BoardFetchError(kind)  # type: ignore[arg-type]
                if gate is None:
                    return _parse(await _read_capped(response, max_bytes))
                async with gate.hold() as held:
                    return _parse(await _read_capped(response, max_bytes, held))
        except BoardFetchError as exc:
            if exc.kind in ("rate_limited", "http_5xx") and attempt < retries:
                attempt += 1
                delay = wait if wait is not None else BACKOFF_BASE**attempt
                await sleep(max(delay, min_retry_wait))
                continue
            raise
        except httpx.TimeoutException:
            if attempt < retries:
                attempt += 1
                await sleep(max(BACKOFF_BASE**attempt, min_retry_wait))
                continue
            raise BoardFetchError("timeout") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            if attempt < retries:
                attempt += 1
                await sleep(max(BACKOFF_BASE**attempt, min_retry_wait))
                continue
            raise BoardFetchError("network") from None


def _parse(body: bytearray) -> Any:
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise BoardFetchError("bad_payload") from None
    finally:
        del body[:]  # drop the raw bytes before the caller maps the parsed answer
