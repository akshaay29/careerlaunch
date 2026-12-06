"""Pre-launch hardening of the prod api: the startup checks (fail fast, one message, no value),
the prod API surface (no docs, no schema URL, no SQL parameters or query strings in logs), the
connection budget, and the release workflow / Render blueprint that configure it."""

import base64
import logging
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import db as core_db
from app.core import jobs as core_jobs
from app.core.config import (
    ProdConfigError,
    Settings,
    check_prod_config,
    database_endpoints,
    get_settings,
    is_loopback_database_url,
    prod_config_problems,
)
from app.core.logging import AccessLogQueryFilter, JsonFormatter, configure_logging
from app.main import create_app

API_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = API_DIR.parent

# Low-entropy fake values only: none of them is a real credential.
DB_PASSWORD = "db-password-not-shown"  # ggignore -- fake, low entropy
POOLER_URL = (
    f"postgresql://postgres.ref:{DB_PASSWORD}@aws-0-ap-south-1.pooler.supabase.example:5432/"
    "postgres?sslmode=require"
)
DRAIN = "drain-secret-not-shown"  # ggignore -- fake
SERVICE_ROLE = "service-role-key-not-shown"  # ggignore -- fake
MASTER_KEYS = "1:" + base64.b64encode(b"k" * 32).decode()
SECRETS = (DB_PASSWORD, DRAIN, SERVICE_ROLE, MASTER_KEYS, base64.b64encode(b"k" * 32).decode())

GOOD = {
    "environment": "prod",
    "database_url": POOLER_URL,
    "web_origin": "https://careerlaunch.example",
    "supabase_url": "https://project.supabase.example",
    "drain_secret": DRAIN,
    "supabase_service_role_key": SERVICE_ROLE,
    "credentials_master_keys": MASTER_KEYS,
}


def prod_settings(**overrides: object) -> Settings:
    values = {**GOOD, **overrides}
    return Settings(_env_file=None, **{k: v for k, v in values.items() if v is not None})  # type: ignore[arg-type]


def _no_secrets(text_: str) -> None:
    for secret in SECRETS:
        assert secret not in text_, "a secret value leaked into the message"


# --------------------------------------------------------------------------- startup checks


def test_a_good_prod_config_has_no_problems() -> None:
    settings = prod_settings()
    assert prod_config_problems(settings) == []
    check_prod_config(settings)  # does not raise


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"database_url": f"postgresql://postgres:{DB_PASSWORD}@127.0.0.1:5432/postgres?sslmode=require"}, "loopback"),
        ({"database_url": f"postgresql://postgres:{DB_PASSWORD}@localhost:5432/postgres?sslmode=require"}, "loopback"),
        ({"database_url": POOLER_URL.replace(":5432/", ":6543/")}, "port 6543"),
        ({"database_url": POOLER_URL.replace("?sslmode=require", "")}, "sslmode=require"),
        ({"database_url": POOLER_URL.replace("sslmode=require", "sslmode=prefer")}, "sslmode=require"),
        ({"web_origin": "http://careerlaunch.example"}, "WEB_ORIGIN must be an https:// origin"),
        ({"web_origin": "https://"}, "WEB_ORIGIN must be an https:// origin"),
        ({"web_origin": "https://careerlaunch.example/app"}, "WEB_ORIGIN must be an https:// origin"),
        ({"supabase_url": "http://project.supabase.example"}, "SUPABASE_URL must be an https:// URL"),
        ({"cors_extra_origins": "https://preview.example"}, "CORS_EXTRA_ORIGINS must be unset"),
        ({"drain_secret": None}, "DRAIN_SECRET is not set"),
        ({"drain_secret": "   "}, "DRAIN_SECRET is not set"),
        ({"supabase_service_role_key": None}, "SUPABASE_SERVICE_ROLE_KEY is not set"),
        ({"credentials_master_keys": None}, "CREDENTIALS_MASTER_KEYS is not set"),
    ],
)
def test_each_rule(overrides: dict[str, object], problem: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("DATABASE_URL", "DRAIN_SECRET", "SUPABASE_SERVICE_ROLE_KEY", "CREDENTIALS_MASTER_KEYS"):
        monkeypatch.delenv(key, raising=False)
    problems = prod_config_problems(prod_settings(**overrides))
    assert len(problems) == 1 and problem in problems[0], problems
    assert prod_config_problems(prod_settings(web_origin="https://careerlaunch.example/")) == []
    with pytest.raises(ProdConfigError, match=re.escape(problem)):
        check_prod_config(prod_settings(**overrides))


def test_unset_database_url_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    problems = prod_config_problems(prod_settings(database_url=None))  # the local CLI default
    assert any("loopback" in p for p in problems) and any("sslmode" in p for p in problems)


def test_an_http_supabase_url_loads_and_is_reported_with_the_rest() -> None:
    """Settings accept it, so the startup check can report it together with every other
    problem instead of a lone validation error."""
    settings = prod_settings(supabase_url="http://project.supabase.example", drain_secret=None)
    assert settings.supabase_url == "http://project.supabase.example"
    with pytest.raises(ProdConfigError) as caught:
        check_prod_config(settings)
    assert "SUPABASE_URL must be an https:// URL" in str(caught.value)
    assert "DRAIN_SECRET is not set" in str(caught.value)


def test_bad_prod_config_lists_every_problem_once_and_no_value() -> None:
    """The I/O matrix row: DATABASE_URL on 127.0.0.1, WEB_ORIGIN http, no DRAIN_SECRET."""
    settings = prod_settings(
        database_url=f"postgresql://postgres:{DB_PASSWORD}@127.0.0.1:5432/postgres",
        web_origin="http://careerlaunch.example",
        drain_secret=None,
    )
    with pytest.raises(ProdConfigError) as caught:
        check_prod_config(settings)
    message = str(caught.value)
    assert message.startswith("Refusing to start with ENVIRONMENT=prod")
    assert "DATABASE_URL points at a loopback host" in message
    assert "sslmode=require" in message
    assert "WEB_ORIGIN must be an https:// origin" in message
    assert "DRAIN_SECRET is not set" in message
    assert message.count("\n  - ") == 4
    _no_secrets(message)
    _no_secrets("".join(traceback.format_exception(caught.value)))


def test_other_environments_are_never_checked() -> None:
    for environment in ("local", "ci"):
        check_prod_config(Settings(_env_file=None, environment=environment, drain_secret=None))


def test_migrations_and_scripts_load_prod_settings_without_api_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checks are not Settings validators: ENVIRONMENT=prod Settings load without them."""
    for key in ("DRAIN_SECRET", "SUPABASE_SERVICE_ROLE_KEY", "CREDENTIALS_MASTER_KEYS", "WEB_ORIGIN"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(
        _env_file=None,
        environment="prod",
        supabase_url="https://project.supabase.example",
        database_url=POOLER_URL,
    )
    assert settings.drain_secret is None
    assert prod_config_problems(settings)  # the api would refuse; Settings did not


@pytest.mark.parametrize(
    ("url", "loopback"),
    [
        ("postgresql://u:p@127.0.0.1:5432/db", True),
        ("postgresql+psycopg://u:p@localhost:54322/db", True),
        ("postgresql://u:p@[::1]:5432/db", True),
        ("postgresql:///db", True),
        ("postgresql://u@/db?host=/var/run/postgresql", True),
        (POOLER_URL, False),
        ("postgresql://u:p@db.example.com/db", False),
        ("postgresql://u:p@127.0.0.1:5432,db.example.com:5432/db", False),
        ("postgresql://u@localhost/db?host=db.example.com", False),
        ("postgresql://u@localhost/db?hostaddr=10.0.0.5", False),
        ("postgresql://u@localhost/db?hostaddr=127.0.0.1", True),
        ("postgresql://u@localhost/db?service=prod", False),
        ("postgresql://u:p@[::1/db", False),  # does not parse: fail closed
        ("postgresql://u:p@localhost:notaport/db", False),
    ],
)
def test_loopback_database_hosts(url: str, loopback: bool) -> None:
    assert is_loopback_database_url(url, environ={}) is loopback


@pytest.mark.parametrize(
    ("environ", "loopback"),
    [
        ({}, True),
        ({"PGHOST": "localhost"}, True),
        ({"PGHOST": "db.example.com"}, False),
        ({"PGHOST": "localhost,db.example.com"}, False),
        ({"PGHOSTADDR": "10.0.0.5"}, False),
        ({"PGHOSTADDR": "127.0.0.1"}, True),
        ({"PGSERVICE": "prod"}, False),
    ],
)
def test_an_empty_host_follows_the_libpq_environment(
    environ: dict[str, str], loopback: bool
) -> None:
    assert is_loopback_database_url("postgresql:///db", environ=environ) is loopback


def test_the_default_environ_is_the_process_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGSERVICE", "prod")
    assert is_loopback_database_url("postgresql:///db") is False


def test_database_ports_from_the_authority_or_the_query() -> None:
    assert database_endpoints(POOLER_URL) == [("aws-0-ap-south-1.pooler.supabase.example", 5432)]
    assert database_endpoints("postgresql://u@/db?host=h&port=6543") == [("h", 6543)]
    assert database_endpoints("postgresql://u:p@a:5432,b:6543/db") == [("a", 5432), ("b", 6543)]


async def test_the_lifespan_refuses_to_start_a_bad_prod_config() -> None:
    app = create_app(settings=prod_settings(drain_secret=None, web_origin="http://x.example"))
    with pytest.raises(ProdConfigError, match="DRAIN_SECRET is not set"):
        async with app.router.lifespan_context(app):
            pass


async def test_a_good_prod_config_starts_without_docs_or_schema() -> None:
    app = create_app(settings=prod_settings())
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
                assert (await client.get(path)).status_code == 404, path
            health = await client.get("/api/v1/public/health")
            assert health.status_code == 200
    # The exported schema (scripts/export_openapi.py) still builds in prod.
    schema = app.openapi()
    assert "/api/v1/public/health" in schema["paths"]
    assert schema == create_app().openapi()


async def test_outside_prod_the_docs_and_schema_are_served(client: AsyncClient) -> None:
    assert (await client.get("/openapi.json")).status_code == 200
    assert (await client.get("/docs")).status_code == 200


def test_export_openapi_works_with_environment_prod(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    env = {
        **os.environ,
        "ENVIRONMENT": "prod",
        "SUPABASE_URL": "https://project.supabase.example",
    }
    for key in ("DRAIN_SECRET", "SUPABASE_SERVICE_ROLE_KEY", "CREDENTIALS_MASTER_KEYS"):
        env.pop(key, None)
    done = subprocess.run(
        [sys.executable, "scripts/export_openapi.py", str(out)],
        cwd=API_DIR, env=env, capture_output=True, text=True, timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert '"/api/v1/public/health"' in out.read_text(encoding="utf-8")


def test_uvicorn_exits_with_one_message_on_a_bad_prod_config() -> None:
    """The real server: startup fails (exit 3) and the log names every problem, no value."""
    env = {**os.environ}
    for key in [k for k in env if k.upper() in {
        "DRAIN_SECRET", "DRAIN_SECRET_PREVIOUS", "CORS_EXTRA_ORIGINS", "SUPABASE_JWT_SECRET",
    }]:
        env.pop(key)
    env.update(
        ENVIRONMENT="prod",
        DATABASE_URL=f"postgresql://postgres:{DB_PASSWORD}@127.0.0.1:5432/postgres",
        WEB_ORIGIN="http://careerlaunch.example",
        SUPABASE_URL="http://project.supabase.example",
        SUPABASE_SERVICE_ROLE_KEY=SERVICE_ROLE,
        CREDENTIALS_MASTER_KEYS=MASTER_KEYS,
    )
    loop = ["--loop", "asyncio:SelectorEventLoop"] if sys.platform == "win32" else []
    done = subprocess.run(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", "0", *loop],
        cwd=API_DIR, env=env, capture_output=True, text=True, timeout=120,
    )
    output = done.stdout + done.stderr
    assert done.returncode == 3, output
    assert "Refusing to start with ENVIRONMENT=prod" in output
    for problem in ("DATABASE_URL points at a loopback host", "sslmode=require",
                    "WEB_ORIGIN must be an https://", "SUPABASE_URL must be an https://",
                    "DRAIN_SECRET is not set"):
        assert problem in output, problem
    _no_secrets(output)


# --------------------------------------------------------------------------- prod API surface


async def test_sql_parameters_are_hidden(engine: AsyncEngine) -> None:
    assert engine.sync_engine.hide_parameters is True
    value = "student-data-not-shown"
    with pytest.raises(Exception) as caught:
        async with engine.connect() as conn:
            # Fails on the missing table, so Postgres' own message never quotes the value.
            await conn.execute(
                text("SELECT CAST(:v AS text) FROM app.cl_no_such_table"), {"v": value}
            )
    assert value not in str(caught.value)
    assert "hide_parameters" in str(caught.value)


def _access_record(path: str) -> logging.LogRecord:
    """A record shaped like uvicorn's access log line."""
    return logging.getLogger("uvicorn.access").makeRecord(
        "uvicorn.access", logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ("203.0.113.5:4000", "GET", path, "1.1", 200), None,
    )


def test_access_log_never_has_the_query_string() -> None:
    record = _access_record("/api/v1/listings/search?q=secret+term&cursor=abc")
    assert AccessLogQueryFilter().filter(record) is True
    message = record.getMessage()
    assert message == '203.0.113.5:4000 - "GET /api/v1/listings/search?… HTTP/1.1" 200'
    assert "secret" not in JsonFormatter().format(record)
    plain = _access_record("/api/v1/feed")
    AccessLogQueryFilter().filter(plain)
    assert plain.getMessage() == '203.0.113.5:4000 - "GET /api/v1/feed HTTP/1.1" 200'


def test_access_log_filter_is_installed_once_on_uvicorn_access() -> None:
    configure_logging("INFO")
    configure_logging("INFO")
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, AccessLogQueryFilter) for f in access.filters) == 1

    seen: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record.getMessage())

    handler = Capture()
    logging.getLogger().addHandler(handler)
    try:
        access.info(
            '%s - "%s %s HTTP/%s" %d', "203.0.113.5:4000", "GET",
            "/api/v1/listings/search?q=secret+term", "1.1", 200,
        )
    finally:
        logging.getLogger().removeHandler(handler)
    assert seen and "secret" not in seen[-1] and "/api/v1/listings/search?…" in seen[-1]


def test_access_log_filter_rewrites_a_preformatted_message() -> None:
    """The fallback branch: a record with no args keeps no query string either."""
    record = logging.getLogger("uvicorn.access").makeRecord(
        "uvicorn.access", logging.INFO, __file__, 1,
        '203.0.113.5:4000 - "GET /api/v1/listings/search?q=secret+term HTTP/1.1" 200', None, None,
    )
    AccessLogQueryFilter().filter(record)
    assert record.getMessage() == (
        '203.0.113.5:4000 - "GET /api/v1/listings/search?… HTTP/1.1" 200'
    )


def test_outgoing_request_urls_are_never_logged() -> None:
    configure_logging("DEBUG")
    try:
        for name in ("httpx", "httpcore"):
            logger = logging.getLogger(name)
            assert logger.getEffectiveLevel() == logging.WARNING, name
            assert not logger.isEnabledFor(logging.INFO)
    finally:
        configure_logging("INFO")


def test_prod_cors_allows_only_the_web_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CORS_EXTRA_ORIGINS", raising=False)
    assert prod_settings().cors_origins == ["https://careerlaunch.example"]


def test_render_blueprint_has_no_localhost_cors_and_the_pool_budget() -> None:
    blueprint = (REPO_DIR / "render.yaml").read_text(encoding="utf-8")
    assert "http://localhost" not in blueprint and "127.0.0.1" not in blueprint
    assert "key: CORS_EXTRA_ORIGINS" not in blueprint
    for key, value in (("DB_POOL_SIZE", "3"), ("DB_MAX_OVERFLOW", "2"), ("JOBS_POOL_MAX_SIZE", "2")):
        assert re.search(rf'- key: {key}\n\s+value: "{value}"', blueprint), key
    example = (REPO_DIR / ".env.example").read_text(encoding="utf-8")
    for key in ("DB_POOL_SIZE=3", "DB_MAX_OVERFLOW=2", "JOBS_POOL_MAX_SIZE=2", "APIFY_MAX_RESPONSE_BYTES="):
        assert key in example, key


# --------------------------------------------------------------------------- connection budget


def test_pool_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "JOBS_POOL_MAX_SIZE"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    assert (settings.db_pool_size, settings.db_max_overflow, settings.jobs_pool_max_size) == (3, 2, 2)


async def test_pool_settings_feed_the_engine_and_the_jobs_connector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "4")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "1")
    monkeypatch.setenv("JOBS_POOL_MAX_SIZE", "3")
    get_settings.cache_clear()
    await core_db.dispose_engine()
    try:
        engine = core_db.get_engine()
        assert engine.pool.size() == 4
        assert engine.pool._max_overflow == 1  # type: ignore[attr-defined]
        assert engine.sync_engine.hide_parameters is True
        connector = core_jobs._make_connector()
        assert connector._pool_args["max_size"] == 3
        assert connector._pool_args["min_size"] == 1
    finally:
        await core_db.dispose_engine()
        monkeypatch.undo()
        get_settings.cache_clear()
    # The process-wide connector uses the default budget.
    assert core_jobs.procrastinate_app.connector._pool_args["max_size"] == 2  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- release workflow


def _job_env(workflow: str, job: str) -> dict[str, str]:
    """The job-level ``env:`` of ``job`` in a workflow file (a small reader for this file's
    layout: jobs at 2 spaces, job keys at 4, env entries at 6)."""
    lines = (REPO_DIR / ".github" / "workflows" / workflow).read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  {job}:")
    env: dict[str, str] = {}
    in_env = False
    for line in lines[start + 1 :]:
        if line.strip() == "" or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= 2:
            break  # the next job
        if indent == 4:
            in_env = line.strip() == "env:"
            continue
        if in_env and indent == 6:
            key, _, value = line.strip().partition(":")
            env[key] = value.strip().strip('"')
    return env


_SECRET_REF = re.compile(r"^\$\{\{\s*secrets\.([A-Z0-9_]+)\s*\}\}$")
# Fake values for the GitHub secrets the migrate job reads (low entropy, never real).
FAKE_SECRETS = {"MIGRATION_DATABASE_URL": POOLER_URL, "SUPABASE_URL": "https://project.supabase.example"}


def test_release_migrate_job_env_loads_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings built from exactly the migrate job's env (Alembic's env.py and
    check_exposed_schema.py) load without error, and need no api-only secret."""
    job_env = _job_env("migrate-deploy.yml", "migrate")
    assert job_env["ENVIRONMENT"] == "prod"
    assert set(job_env) == {"ENVIRONMENT", "MIGRATION_DATABASE_URL", "SUPABASE_URL"}
    resolved: dict[str, str] = {}
    for key, value in job_env.items():
        match = _SECRET_REF.match(value)
        resolved[key] = FAKE_SECRETS[match.group(1)] if match else value

    for name, field in Settings.model_fields.items():
        monkeypatch.delenv((field.alias or name).upper(), raising=False)
    for key, value in resolved.items():
        monkeypatch.setenv(key, value)
    settings = Settings(_env_file=None)
    assert settings.environment == "prod"
    assert settings.migration_sqlalchemy_url.startswith("postgresql+psycopg://")
    assert "pooler.supabase.example" in settings.migration_sqlalchemy_url
    # The exposed-schema step adds DATABASE_URL (the same secret) on top of the job env.
    monkeypatch.setenv("DATABASE_URL", POOLER_URL)
    assert Settings(_env_file=None).environment == "prod"


def test_every_checkout_drops_its_credentials() -> None:
    workflows = REPO_DIR / ".github" / "workflows"
    files = sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")])
    assert files
    for workflow in files:
        lines = workflow.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if "uses: actions/checkout@" in line:
                following = "\n".join(lines[i + 1 : i + 3])
                assert re.search(r"with:\n\s+persist-credentials: false", following), (
                    f"{workflow.name}:{i + 1}"
                )
