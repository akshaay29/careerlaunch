"""App factory: CORS, route classes, the problem+json handlers, JSON logging.

Route classes (AD-14) are applied by router-level dependencies, so a new route is protected by
default:

* ``/api/v1/*``         -- valid Supabase token (``include_api_router``)
* ``/api/v1/admin/*``   -- valid token + DB role ``admin`` (``include_admin_router``)
* ``/api/v1/public/*``  -- no token (``include_public_router``)
* ``/internal/*``       -- drain secret, not in the OpenAPI schema (``include_internal_router``)

With ``ENVIRONMENT=prod`` the app refuses to start when its configuration cannot work
(:func:`app.core.config.check_prod_config`, run by the lifespan) and serves no interactive docs
or OpenAPI schema (``app.openapi()`` still builds it for ``scripts/export_openapi.py``).
"""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters import apify, job_boards, supabase_auth, supabase_storage
from app.core.auth import JwksCache, current_actor, install_auth, require_admin
from app.core.config import Settings, check_prod_config, get_settings
from app.core.db import dispose_engine, get_session
from app.core.errors import install_error_handlers
from app.core.limits import BodySizeLimitMiddleware
from app.core.internal import router as internal_router
from app.core.logging import REQUEST_ID_HEADER, RequestIdMiddleware, configure_logging
from app.modules.accounts import events as accounts_events
from app.modules.accounts.router import admin_router as accounts_admin_router
from app.modules.accounts.router import router as accounts_router
from app.modules.accounts.service import get_or_provision
from app.modules.listings import events as listings_events
from app.modules.listings.keys_router import router as keys_router
from app.modules.listings.router import router as listings_router
from app.modules.matching import events as matching_events
from app.modules.matching.router import router as matching_router
from app.modules.profile import events as profile_events
from app.modules.profile.files import MAX_FILE_BYTES
from app.modules.profile.router import router as profile_router
from app.modules.profile.service import DOCUMENT_TOO_LARGE_DETAIL, TOO_LARGE_DETAIL
from app.modules.tracker import events as tracker_events
from app.modules.tracker.router import router as tracker_router
from app.ports.auth_admin import AuthAdmin, LazyAuthAdmin, install_auth_admin
from app.ports.file_store import FileStore, LazyFileStore, install_file_store
from app.ports.job_board import JobBoardClient, install_job_board_client
from app.ports.provider_runner import (
    LazyProviderRunner,
    ProviderRunner,
    install_provider_runner,
)
from app.ports.source_adapter import (
    ProviderSource,
    install_personal_source,
    install_provider_source,
)

API_V1 = "/api/v1"
API_ADMIN = f"{API_V1}/admin"
API_PUBLIC = f"{API_V1}/public"
INTERNAL = "/internal"
# Room for the multipart boundaries and part headers around a 5 MB file.
MULTIPART_OVERHEAD_BYTES = 64 * 1024


class Health(BaseModel):
    status: Literal["ok"]


system_router = APIRouter(tags=["system"])


@system_router.get("/health", response_model=Health, operation_id="getHealth")
async def health() -> Health:
    return Health(status="ok")


@system_router.get("/keepalive", response_model=Health, operation_id="getKeepalive")
async def keepalive(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Health:
    """Ping Postgres (``SELECT 1``) so external monitors keep both the API and Supabase active."""
    await session.execute(text("SELECT 1"))
    return Health(status="ok")


def _check_no_nested_class(router: APIRouter) -> None:
    """A module router mounted under /api/v1 must not define /admin/* or /public/* paths:
    those would carry the wrong guard."""
    for route in router.routes:
        path = getattr(route, "path", "")
        if path == "/admin" or path.startswith(("/admin/", "/public/")) or path == "/public":
            raise ValueError(f"route {path!r} belongs in the admin or public router class")


def include_api_router(app: FastAPI, router: APIRouter) -> None:
    """Mount under /api/v1. Every route requires a valid token (401 otherwise)."""
    _check_no_nested_class(router)
    app.include_router(router, prefix=API_V1, dependencies=[Depends(current_actor)])


def include_admin_router(app: FastAPI, router: APIRouter) -> None:
    """Mount under /api/v1/admin. Every route requires the admin role (401 / 403 otherwise)."""
    app.include_router(router, prefix=API_ADMIN, dependencies=[Depends(require_admin)])


def include_public_router(app: FastAPI, router: APIRouter) -> None:
    """Mount under /api/v1/public. No token is needed."""
    app.include_router(router, prefix=API_PUBLIC)


def include_internal_router(app: FastAPI, router: APIRouter) -> None:
    """Mount a router under /internal. Internal routes never appear in the OpenAPI schema."""
    app.include_router(router, prefix=INTERNAL, include_in_schema=False)


def _lifespan_for(settings: Settings) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """The app's lifespan. Startup fails fast (uvicorn exits) when ``ENVIRONMENT=prod`` and
    the configuration cannot work, with one message listing every problem and no value. It
    runs here, not in Settings, so migrations and scripts that load Settings with
    ``ENVIRONMENT=prod`` but without the api's runtime secrets are unaffected."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        check_prod_config(settings)
        yield
        await dispose_engine()

    return lifespan


def install_files(app: FastAPI, store: FileStore | None = None) -> FileStore:
    """Wire the FileStore (``app.state.file_store`` for routers, process-wide for tasks).

    Without an injected store, the Supabase Storage adapter is built from Settings on first
    use, so creating the app (OpenAPI export, tests) never needs the service-role key.
    """
    if store is None:
        store = LazyFileStore(supabase_storage.from_settings)
    app.state.file_store = store
    install_file_store(store)
    return store


def install_auth_admin_port(app: FastAPI, admin: AuthAdmin | None = None) -> AuthAdmin:
    """Wire the AuthAdmin port (``app.state.auth_admin``, process-wide for tasks), like
    :func:`install_files`: without an injected one, the Supabase Auth admin adapter is built
    from Settings on first use."""
    if admin is None:
        admin = LazyAuthAdmin(supabase_auth.from_settings)
    app.state.auth_admin = admin
    install_auth_admin(admin)
    return admin


def install_provider_runner_port(
    app: FastAPI, runner: ProviderRunner | None = None
) -> ProviderRunner:
    """Wire the ProviderRunner port (``app.state.provider_runner``, process-wide for tasks),
    like :func:`install_files`: without an injected one, the Apify adapter is built from
    Settings on first use."""
    if runner is None:
        runner = LazyProviderRunner(apify.from_settings)
    app.state.provider_runner = runner
    install_provider_runner(runner)
    return runner


def check_actor_allowlist(actors: tuple[str, ...]) -> None:
    """Every allowlisted actor must have a LinkedIn mapping (``SUPPORTED_ACTORS``)."""
    unsupported = [a for a in actors if a not in apify.SUPPORTED_ACTORS]
    if unsupported:
        raise ValueError(
            "APIFY_ACTOR_ALLOWLIST has actors with no LinkedIn mapping: "
            + ", ".join(unsupported)
            + f" (supported: {', '.join(apify.SUPPORTED_ACTORS)})"
        )


def install_provider_source_port(
    app: FastAPI, source: ProviderSource | None = None
) -> ProviderSource:
    """Wire the ProviderSource (the LinkedIn mapping of the allowlisted Apify actors) for
    the collection tasks. Without an injected one, every ``APIFY_ACTOR_ALLOWLIST`` entry must
    have a mapping, else startup fails with ``ValueError`` naming the unsupported actors."""
    if source is None:
        check_actor_allowlist(get_settings().apify_actors)
        source = apify.ApifyLinkedInSource()
    app.state.provider_source = source
    install_provider_source(source)
    # spec-personal-sources: the Naukri, Wellfound and Indeed mappings (fixed actors).
    install_personal_source(apify.ApifyNaukriSource())
    install_personal_source(apify.ApifyWellfoundSource())
    install_personal_source(apify.ApifyIndeedSource())
    return source


def create_app(
    settings: Settings | None = None,
    jwks: JwksCache | None = None,
    file_store: FileStore | None = None,
    auth_admin: AuthAdmin | None = None,
    provider_runner: ProviderRunner | None = None,
    job_board_client: JobBoardClient | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    prod = settings.environment == "prod"
    app = FastAPI(
        title="CareerLaunch API",
        version="0.1.0",
        lifespan=_lifespan_for(settings),
        # Prod serves no interactive docs and no schema URL; web's client is generated from
        # the exported schema (scripts/export_openapi.py calls app.openapi(), which still works).
        docs_url=None if prod else "/docs",
        redoc_url=None if prod else "/redoc",
        openapi_url=None if prod else "/openapi.json",
    )

    install_error_handlers(app)  # first => its middleware is innermost
    # Inside CORS (added below), so a browser can read the 413 detail. Every body is capped
    # (MAX_REQUEST_BODY_BYTES) before parsing and auth; the uploads below get more room.
    app.add_middleware(
        BodySizeLimitMiddleware,
        limits={
            ("POST", f"{API_V1}/resumes"): (
                MAX_FILE_BYTES + MULTIPART_OVERHEAD_BYTES,
                TOO_LARGE_DETAIL,
            ),
            ("POST", f"{API_V1}/documents"): (
                MAX_FILE_BYTES + MULTIPART_OVERHEAD_BYTES,
                DOCUMENT_TOO_LARGE_DETAIL,
            ),
        },
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens only; the api uses no cookies (AD-14)
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
        # Retry-After: the web reads a refused "Refresh now" (429) cooldown from it.
        expose_headers=[REQUEST_ID_HEADER, "Retry-After"],
    )
    app.add_middleware(RequestIdMiddleware)

    # The role is loaded by accounts.service, injected here so core never imports modules.
    install_auth(app, account_loader=get_or_provision, jwks=jwks)
    install_files(app, file_store)
    install_auth_admin_port(app, auth_admin)
    install_provider_runner_port(app, provider_runner)
    install_provider_source_port(app)
    # Board and aggregator collection (spec-multi-source-collection): a fresh httpx client
    # per job run, unless one is injected (tests).
    if job_board_client is not None:
        install_job_board_client(job_board_client)
    else:
        install_job_board_client(factory=job_boards.from_settings)
    # Domain-event subscribers, registered explicitly at startup (idempotent).
    accounts_events.register()
    profile_events.register()
    listings_events.register()
    matching_events.register()
    tracker_events.register()

    # Admin and public first: routes match in mount order, so a token-only route such as
    # /{id}/... can never shadow /api/v1/admin/* or /api/v1/public/*.
    include_public_router(app, system_router)
    include_admin_router(app, accounts_admin_router)
    for router in (
        accounts_router,
        profile_router,
        listings_router,
        keys_router,
        matching_router,
        tracker_router,
    ):
        include_api_router(app, router)
    include_internal_router(app, internal_router)
    return app


app = create_app()
