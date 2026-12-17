from fastapi import APIRouter, FastAPI
from httpx import AsyncClient

from app.core.db import get_session
from app.main import include_internal_router


async def test_health_ok(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/public/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert resp.headers["x-request-id"]


async def test_request_id_is_echoed(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/public/health", headers={"x-request-id": "abc123"})
    assert resp.headers["x-request-id"] == "abc123"


async def test_cors_allows_localhost_only(client: AsyncClient) -> None:
    ok = await client.get("/api/v1/public/health", headers={"Origin": "http://localhost:3000"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    bad = await client.get("/api/v1/public/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in bad.headers


async def test_cors_exposes_the_request_id_and_retry_after(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/public/health", headers={"Origin": "http://localhost:3000"})
    exposed = {h.strip().lower() for h in resp.headers["access-control-expose-headers"].split(",")}
    assert {"x-request-id", "retry-after"} <= exposed


async def test_internal_routes_excluded_from_openapi(app: FastAPI, client: AsyncClient) -> None:
    internal = APIRouter()

    @internal.get("/ping")
    async def ping() -> dict[str, str]:
        return {"status": "ok"}

    include_internal_router(app, internal)
    app.openapi_schema = None
    paths = app.openapi()["paths"]
    assert "/api/v1/public/health" in paths
    assert "/api/v1/public/keepalive" in paths
    assert "security" not in paths["/api/v1/public/keepalive"]["get"]
    assert not [p for p in paths if p.startswith("/internal")]
    served = await client.get("/internal/ping")
    assert served.status_code == 200


async def test_keepalive_queries_db(app: FastAPI, client: AsyncClient) -> None:
    executed: list[str] = []

    class _FakeSession:
        async def execute(self, stmt: object) -> None:
            executed.append(str(stmt))

    async def _fake_session():
        yield _FakeSession()

    app.dependency_overrides[get_session] = _fake_session
    try:
        resp = await client.get("/api/v1/public/keepalive")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert executed == ["SELECT 1"]
