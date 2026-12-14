"""Capped, retried, polite JSON GET/POST for the job-board adapters.

Every body is streamed and read only up to ``max_bytes`` (by ``Content-Length`` first, then
while streaming), so an oversized answer is never held whole. Network errors, 5xx and 429
are retried ``retries`` times with exponential backoff (``Retry-After`` honoured up to
``MAX_RETRY_AFTER``). Errors are :class:`BoardFetchError` with a body-free ``kind``.
"""

import asyncio
import json
import logging
from typing import Any

import httpx

from app.ports.job_board import BoardFetchError

logger = logging.getLogger("app.adapters.job_boards")

USER_AGENT = "CareerLaunchBot/1.0 (+https://getcareerlaunch.vercel.app)"
TIMEOUT = httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=10.0)
DEFAULT_MAX_BYTES = 12 * 1024 * 1024
MAX_RETRY_AFTER = 30.0
BACKOFF_BASE = 1.5


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        follow_redirects=True,
        transport=transport,
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
    )


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        return min(max(float(value), 0.0), MAX_RETRY_AFTER)
    except ValueError:
        return None


async def _read_capped(response: httpx.Response, max_bytes: int) -> bytes:
    declared = response.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > max_bytes:
        raise BoardFetchError("too_large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > max_bytes:
            raise BoardFetchError("too_large")
        chunks.append(chunk)
    return b"".join(chunks)


def _status_kind(status: int) -> str:
    if status == 404:
        return "http_404"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "http_5xx"
    return "http_4xx"


async def fetch_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    method: str = "GET",
    json_body: Any = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    retries: int = 2,
    sleep: Any = asyncio.sleep,
) -> Any:
    """The parsed JSON answer of one request. Raises :class:`BoardFetchError`."""
    attempt = 0
    while True:
        wait: float | None = None
        try:
            async with client.stream(method, url, params=params, json=json_body) as response:
                if response.status_code >= 400:
                    kind = _status_kind(response.status_code)
                    if kind in ("rate_limited", "http_5xx") and attempt < retries:
                        wait = _retry_after(response)
                        raise BoardFetchError(kind)  # retried below
                    raise BoardFetchError(kind)  # type: ignore[arg-type]
                body = await _read_capped(response, max_bytes)
        except BoardFetchError as exc:
            if exc.kind in ("rate_limited", "http_5xx") and attempt < retries:
                attempt += 1
                await sleep(wait if wait is not None else BACKOFF_BASE**attempt)
                continue
            raise
        except httpx.TimeoutException:
            if attempt < retries:
                attempt += 1
                await sleep(BACKOFF_BASE**attempt)
                continue
            raise BoardFetchError("timeout") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            if attempt < retries:
                attempt += 1
                await sleep(BACKOFF_BASE**attempt)
                continue
            raise BoardFetchError("network") from None
        try:
            return json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise BoardFetchError("bad_payload") from None
