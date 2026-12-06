"""The global request body cap (``MAX_REQUEST_BODY_BYTES``, 64 KiB), enforced before any
parsing or auth, with the larger per-route limits for uploads kept."""

import json
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient

from app.core.limits import (
    DEFAULT_TOO_LARGE_DETAIL,
    MAX_REQUEST_BODY_BYTES,
    BodySizeLimitMiddleware,
)
from app.main import MULTIPART_OVERHEAD_BYTES
from app.modules.profile.files import MAX_FILE_BYTES

PREFS = "/api/v1/preferences"
PROBLEM = "application/problem+json"
ONE_MB = 1024 * 1024


def test_the_default_cap_is_64_kib() -> None:
    assert MAX_REQUEST_BODY_BYTES == 64 * 1024
    assert "64 KiB" in DEFAULT_TOO_LARGE_DETAIL


def _assert_413(status: int, content_type: str, body: bytes) -> None:
    assert status == 413, body
    assert content_type.startswith(PROBLEM)
    problem = json.loads(body)
    assert problem["type"] == "/problems/payload-too-large"
    assert problem["detail"] == DEFAULT_TOO_LARGE_DETAIL


async def _call(app, method: str, path: str, headers: list[tuple[bytes, bytes]], chunks: list[bytes]):
    """Drive the ASGI app directly and count the body chunks it pulls from ``receive``."""
    pulled: list[int] = []
    sent: list[dict] = []
    queue = list(chunks)

    async def receive() -> dict:
        if not queue:
            return {"type": "http.disconnect"}
        chunk = queue.pop(0)
        pulled.append(len(chunk))
        return {"type": "http.request", "body": chunk, "more_body": bool(queue)}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), *headers],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    content_type = dict(start["headers"]).get(b"content-type", b"").decode()
    return start["status"], content_type, body, pulled


async def test_unauthenticated_big_json_is_413_and_never_read(app) -> None:
    """1 MB of JSON, no token: 413 (not 401 or 422) from Content-Length alone; the body is
    never pulled from the connection, so neither parsing nor auth ran."""
    body = json.dumps({"role_titles": ["x" * 100] * (ONE_MB // 104)}).encode()
    assert len(body) >= ONE_MB - 1024
    status, content_type, payload, pulled = await _call(
        app,
        "PUT",
        PREFS,
        [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        [body],
    )
    _assert_413(status, content_type, payload)
    assert pulled == []


async def test_unauthenticated_big_json_through_the_client_is_413(client: AsyncClient) -> None:
    resp = await client.put(PREFS, content=b"{" + b" " * ONE_MB + b"}", headers={"Content-Type": "application/json"})
    _assert_413(resp.status_code, resp.headers["content-type"], resp.content)


async def test_chunked_body_over_the_cap_is_413(client: AsyncClient) -> None:
    """No Content-Length (chunked): the middleware stops reading once 64 KiB have passed."""

    async def body() -> AsyncIterator[bytes]:
        for _ in range(10):  # 100 KiB in all
            yield b" " * (10 * 1024)

    resp = await client.put(PREFS, content=body(), headers={"Content-Type": "application/json"})
    assert "content-length" not in {k.lower() for k in resp.request.headers}
    _assert_413(resp.status_code, resp.headers["content-type"], resp.content)


async def test_chunked_body_is_not_read_past_the_cap(app) -> None:
    chunks = [b" " * (16 * 1024)] * 8  # 128 KiB, no Content-Length
    status, content_type, payload, pulled = await _call(
        app, "PUT", PREFS, [(b"content-type", b"application/json")], chunks
    )
    _assert_413(status, content_type, payload)
    assert sum(pulled) <= MAX_REQUEST_BODY_BYTES + 16 * 1024  # stopped right after the cap


async def test_any_path_and_method_is_capped(client: AsyncClient) -> None:
    for method, path in (
        ("POST", "/api/v1/listings/manual"),
        ("POST", "/internal/jobs/drain"),
        ("PATCH", "/api/v1/skill-profile"),
        ("POST", "/no/such/route"),
    ):
        resp = await client.request(method, path, content=b"x" * (MAX_REQUEST_BODY_BYTES + 1))
        _assert_413(resp.status_code, resp.headers["content-type"], resp.content)


async def test_normal_requests_still_work(client: AsyncClient) -> None:
    health = await client.get("/api/v1/public/health")
    assert health.status_code == 200 and health.json() == {"status": "ok"}
    # A body just under the cap reaches the app: no token, so 401 (auth), not 413.
    resp = await client.put(
        PREFS,
        content=b"{" + b" " * (MAX_REQUEST_BODY_BYTES - 2) + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 401, resp.text


@pytest.mark.parametrize("path", ["/api/v1/resumes", "/api/v1/documents"])
async def test_uploads_keep_their_larger_limit(client: AsyncClient, path: str) -> None:
    """A 4 MB upload is far over 64 KiB but under the upload limit: it is not refused by the
    cap (no token here, so the route answers 401 after reading it)."""
    resp = await client.post(
        path, files={"file": ("cv.pdf", b"%PDF-" + b"0" * (4 * ONE_MB), "application/pdf")}
    )
    assert resp.status_code == 401, resp.text
    too_big = MAX_FILE_BYTES + MULTIPART_OVERHEAD_BYTES + 1
    resp = await client.post(
        path,
        content=b"--x--",
        headers={"Content-Type": "multipart/form-data; boundary=x", "Content-Length": str(too_big)},
    )
    assert resp.status_code == 413


async def test_per_route_limits_override_the_default() -> None:
    seen: list[bytes] = []

    async def inner(scope, receive, send) -> None:
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        seen.append(body)
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = BodySizeLimitMiddleware(
        inner, limits={("POST", "/big/"): (1000, "big")}, default_max_bytes=10
    )
    status, _, _, _ = await _call(middleware, "POST", "/big", [], [b"x" * 900])
    assert status == 204 and seen == [b"x" * 900]
    status, _, payload, _ = await _call(middleware, "POST", "/other", [], [b"x" * 11])
    assert status == 413 and json.loads(payload)["detail"] == DEFAULT_TOO_LARGE_DETAIL
    status, _, payload, _ = await _call(middleware, "GET", "/big", [], [b"x" * 11])
    assert status == 413  # the per-route limit is for POST only
