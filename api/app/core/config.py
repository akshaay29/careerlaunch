"""The one pydantic-settings class. Every key is listed in the repo-root .env.example."""

import base64
import ipaddress
import os
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

API_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = API_DIR.parent

LOCAL_DATABASE_URL = "postgresql+psycopg://postgres:postgres@127.0.0.1:54322/postgres"
# Extra CORS origins when CORS_EXTRA_ORIGINS is unset, outside prod (local web dev servers).
LOCAL_CORS_EXTRA_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"
# Supavisor's transaction pooler; the api and jobs need the session pooler (5432).
TRANSACTION_POOLER_PORT = 6543
# The default cap on one Apify response body (APIFY_MAX_RESPONSE_BYTES): 10 MiB.
DEFAULT_APIFY_MAX_RESPONSE_BYTES = 10 * 1024 * 1024

# The per-run cap a Student may set (USD); the platform default must be inside it.
PER_RUN_CAP_MIN_USD = Decimal("0.05")
PER_RUN_CAP_MAX_USD = Decimal("2.00")

# An Apify actor name, ``owner/name`` (shared with the Apify adapter).
ACTOR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Later files win: api/.env overrides the repo-root .env. Real env vars beat both.
        env_file=(REPO_DIR / ".env", API_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        # A ValidationError names the field and the problem, never the input: a failing
        # validator would otherwise echo raw env values (secrets) in its message.
        hide_input_in_errors=True,
    )

    environment: Literal["local", "ci", "prod"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Postgres via the Supavisor *session* pooler (port 5432) in prod; Supabase CLI locally.
    database_url: SecretStr = SecretStr(LOCAL_DATABASE_URL)
    # Used only by Alembic in the release workflow (GitHub secret); falls back to database_url.
    migration_database_url: SecretStr | None = None
    # Connection budget (Supabase Free session pooler): the api's SQLAlchemy pool holds at most
    # DB_POOL_SIZE + DB_MAX_OVERFLOW connections, Procrastinate's at most JOBS_POOL_MAX_SIZE.
    db_pool_size: int = Field(default=3, ge=1, le=50)
    db_max_overflow: int = Field(default=2, ge=0, le=50)
    jobs_pool_max_size: int = Field(default=2, ge=1, le=20)

    # CORS: the Vercel origin plus, outside prod, localhost (AD-14). Comma-separated in env.
    # Unset: LOCAL_CORS_EXTRA_ORIGINS, except with ENVIRONMENT=prod, where it means none.
    web_origin: str = "http://localhost:3000"
    cors_extra_origins: str | None = None

    # Background-job drain (AD-4). /internal/* requires `Authorization: Bearer <secret>`.
    # Both values are accepted so the secret can be rotated without downtime.
    drain_secret: SecretStr | None = None
    drain_secret_previous: SecretStr | None = None
    # Hard cap on one drain (asyncio.timeout); the spine allows at most 4 minutes.
    drain_timeout_seconds: int = Field(default=240, ge=1, le=240)
    # GET /internal/health returns 503 when the last drain is older than this.
    drain_stale_after_minutes: int = Field(default=15, ge=1)

    # Supabase Auth (AD-5). Tokens must have iss == <supabase_url>/auth/v1; asymmetric keys come
    # from <supabase_url>/auth/v1/.well-known/jwks.json. Local default: the Supabase CLI stack.
    supabase_url: str = "http://127.0.0.1:54321"
    # Legacy HS256 secret (the local CLI signs with it). Unset = HS256 tokens are rejected.
    supabase_jwt_secret: SecretStr | None = None

    # Supabase Storage (FileStore adapter, Files convention). The service-role key is used only
    # by the api, server side; required whenever the real Storage adapter is used.
    supabase_service_role_key: SecretStr | None = None
    # The PRIVATE bucket holding every Student file at <owner_id>/<kind>/<uuid>.
    storage_bucket: str = Field(default="private", pattern=r"^[a-z0-9][a-z0-9_-]{1,62}$")
    # Resume versions a Student may keep (FR-3); one more upload is a 409.
    resume_max_versions: int = Field(default=10, ge=1, le=100)
    # Documents a Student may keep (FR-26); one more upload is a 409.
    document_max_count: int = Field(default=20, ge=1, le=100)

    # Provider Key encryption (AD-6, core.crypto): "1:<base64 of 32 bytes>[,2:<...>]".
    # Encryption uses the highest version; decryption the version in the blob. Unset: storing
    # or decrypting a credential fails with 503 credentials-unavailable (startup is unaffected).
    credentials_master_keys: SecretStr | None = None
    # Apify (ProviderRunner adapter, AD-12). Sent as x-apify-integration-platform.
    apify_integration_platform: str = Field(
        default="careerlaunch", pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
    )
    apify_api_base: str = "https://api.apify.com"
    # The largest Apify response body read (dataset downloads included); a larger one fails.
    apify_max_response_bytes: int = Field(
        default=DEFAULT_APIFY_MAX_RESPONSE_BYTES, ge=64 * 1024, le=200 * 1024 * 1024
    )

    # Collection (Story 2.3, AD-12). Allowlisted actors, comma-separated, in order of use: the
    # first one runs. ``owner/name`` each. harvestapi/linkedin-job-search (still mapped) is
    # NOT allowlisted by default: since 2026-12 it requires "full access" approval on the
    # Apify account that runs it, which Students should never be asked to grant.
    apify_actor_allowlist: str = "curious_coder/linkedin-jobs-scraper"
    # Hours between a Student's scheduled collection runs.
    collect_interval_hours: int = Field(default=24, ge=24, le=24 * 7)
    # Scheduled runs happen at this hour in the Student's time zone.
    collect_local_hour: int = Field(default=6, ge=0, le=23)
    # Every run sets these caps on Apify (maxItems, maxTotalChargeUsd).
    collect_max_items: int = Field(default=100, ge=1, le=1000)
    collect_max_charge_usd: float = Field(default=0.25, gt=0, le=50)
    # Platform kill switch: false refuses every new provider run.
    provider_runs_enabled: bool = True
    # Spend caps (Story 2.4). A Student without their own caps gets COLLECT_MAX_CHARGE_USD per
    # run and this monthly cap (under Apify's USD 5 of free monthly credit).
    default_monthly_cap_usd: float = Field(default=4.00, ge=0.25, le=100)
    # The estimate of one run is max_items x this price (the primary actor's price per item).
    # spec-fresher-polish: 0.002, the measured cost of a 100-item run (USD 0.20) over 100.
    apify_price_per_item_usd: float = Field(default=0.002, gt=0, le=1)
    # Optional platform-wide monthly cap over every Student's committed spend; unset = off.
    platform_monthly_cap_usd: float | None = Field(default=None, gt=0)
    # Expiry, eviction and the quota check (Story 2.5). A Listing not seen for this many days
    # AND this many succeeded provider runs since is marked expired; an expired Listing is
    # deleted after the grace period. Active Listings above the pool cap are evicted.
    listing_unseen_days: int = Field(default=14, ge=7)
    listing_unseen_runs: int = Field(default=3, ge=1)
    listing_purge_grace_days: int = Field(default=30, ge=1)
    # spec-feed-ux: 20,000 (was 30,000). Measured 13.6 KB per Listing all in, plus up to
    # 1.4 KB of stored description: 30k would pass the 80 % quota alert (≈ 470 MB of 500).
    listing_pool_cap: int = Field(default=20000, ge=1)
    # Multi-source collection (spec-multi-source-collection): the System collects public
    # company career boards (ATS job-board APIs) and remote-job aggregators into the pool.
    # Kill switches: false makes the job record ``listings.collect_skipped`` and stop.
    board_collection_enabled: bool = True
    aggregator_collection_enabled: bool = True
    # One board job handles at most this many boards and starts no new board after the
    # budget, then re-enqueues itself with a cursor (well inside the 240 s drain).
    board_batch_size: int = Field(default=40, ge=1, le=200)
    board_job_budget_seconds: int = Field(default=90, ge=5, le=180)
    board_concurrency: int = Field(default=3, ge=1, le=5)
    board_max_response_bytes: int = Field(
        default=20 * 1024 * 1024, ge=64 * 1024, le=50 * 1024 * 1024
    )
    # Details (descriptions) fetched per board for kept postings, where the list has none.
    board_detail_max: int = Field(default=15, ge=0, le=100)
    # A board that fails this many passes in a row is disabled (``company_boards.enabled``).
    board_disable_after_failures: int = Field(default=5, ge=1, le=100)
    # Board Listings expire unseen after this many days AND this many succeeded passes of
    # their Source since (aggregators use LISTING_UNSEEN_DAYS / LISTING_UNSEEN_RUNS).
    board_unseen_days: int = Field(default=4, ge=1)
    board_unseen_passes: int = Field(default=2, ge=1)
    # Seconds between two Workable requests (it rate-limits hard).
    workable_spacing_seconds: float = Field(default=10.0, ge=0, le=120)
    # The free database quota and the percentage of it that raises ``listings.quota_alert``.
    db_quota_bytes: int = Field(default=500 * 1024 * 1024, ge=1)
    db_quota_alert_percent: int = Field(default=80, ge=1, le=100)
    # Keyword search (Story 2.6): the least trigram word similarity (title + company) that still
    # counts as a match when full-text search finds nothing, so a typo still matches.
    search_trigram_threshold: float = Field(default=0.35, ge=0.1, le=0.9)
    # Stored Match Scores (Story 3.2): at most this many pool Listings per Student are scored
    # and stored (newest first); their own manual Listings are added beyond the cap (a Student
    # with no Preferences filter and no skill has no candidates at all).
    match_candidate_cap: int = Field(default=500, ge=1, le=5000)
    # The ranked feed (Story 3.3): before a Student has stored scores, at most this many of their
    # candidates are scored on request (never stored) so the first feed is ranked at once.
    feed_on_request_cap: int = Field(default=60, ge=1, le=500)
    # Manual Listings (Story 4.4): the most jobs from other sites one Student may hold; one
    # more is a 422. Re-adding a link already added is never blocked.
    manual_listings_max: int = Field(default=200, ge=1)
    # Retention (Story 4.4, AD-17): the daily ``core.purge_history`` job deletes finished
    # Procrastinate jobs (and their events) and leaked outbox rows older than
    # JOB_HISTORY_RETENTION_DAYS, and ``ops_events`` older than OPS_EVENTS_RETENTION_DAYS.
    job_history_retention_days: int = Field(default=7, ge=1)
    ops_events_retention_days: int = Field(default=90, ge=1)
    # The owner's Apify token, used ONLY by scripts/seed_pool.py.
    seed_apify_token: SecretStr | None = None

    @field_validator(
        "migration_database_url",
        "drain_secret",
        "drain_secret_previous",
        "supabase_jwt_secret",
        "supabase_service_role_key",
        "credentials_master_keys",
        "seed_apify_token",
        "platform_monthly_cap_usd",
        mode="before",
    )
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        """Blank is unset; otherwise surrounding whitespace (a pasted newline) is dropped."""
        if isinstance(v, str):
            return v.strip() or None
        return v

    @field_validator("database_url", mode="before")
    @classmethod
    def _strip_secret(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v

    @field_validator("supabase_url", "apify_api_base", mode="after")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.strip().rstrip("/")

    @model_validator(mode="after")
    def _master_keys_format(self) -> Self:
        # A model-level check: a field-level error would echo the raw value (the key) in the
        # ValidationError's input_value; here the input is the model, whose repr masks it.
        if self.credentials_master_keys is not None:
            parse_master_keys(self.credentials_master_keys.get_secret_value())
        return self

    @model_validator(mode="after")
    def _apify_base_is_https(self) -> Self:
        # The token travels as a bearer header: never in cleartext outside local / CI.
        parts = urlsplit(self.apify_api_base)
        allowed = ("https",) if self.environment not in ("local", "ci") else ("https", "http")
        if parts.scheme not in allowed or not parts.hostname:
            raise ValueError(
                "APIFY_API_BASE must be an https:// URL (http:// only when ENVIRONMENT is "
                "local or ci)"
            )
        return self

    @model_validator(mode="after")
    def _spend_defaults_are_consistent(self) -> Self:
        """A default run must fit its own charge cap, the charge cap must be a per-run cap a
        Student could set, and the default monthly cap must allow at least one such run.
        Otherwise every scheduled run would be refused or fail."""
        charge = Decimal(str(self.collect_max_charge_usd))
        estimate = Decimal(str(self.apify_price_per_item_usd)) * self.collect_max_items
        if estimate > charge:
            raise ValueError(
                f"COLLECT_MAX_ITEMS x APIFY_PRICE_PER_ITEM_USD ({estimate}) must not exceed "
                f"COLLECT_MAX_CHARGE_USD ({charge}): every default run would be refused"
            )
        if not PER_RUN_CAP_MIN_USD <= charge <= PER_RUN_CAP_MAX_USD:
            raise ValueError(
                f"COLLECT_MAX_CHARGE_USD ({charge}) must be between {PER_RUN_CAP_MIN_USD} and "
                f"{PER_RUN_CAP_MAX_USD}, the per-run caps a Student can set"
            )
        if charge > Decimal(str(self.default_monthly_cap_usd)):
            raise ValueError(
                f"COLLECT_MAX_CHARGE_USD ({charge}) must not exceed DEFAULT_MONTHLY_CAP_USD "
                f"({self.default_monthly_cap_usd}): the default monthly cap must allow one run"
            )
        return self

    @field_validator("apify_actor_allowlist", mode="after")
    @classmethod
    def _actor_names(cls, v: str) -> str:
        for actor in (a.strip() for a in v.split(",")):
            if actor and not ACTOR_RE.fullmatch(actor):
                raise ValueError("APIFY_ACTOR_ALLOWLIST entries must look like 'owner/name'")
        return v

    @property
    def apify_actors(self) -> tuple[str, ...]:
        """The allowlisted actors, in order (empty: no run can start)."""
        return tuple(a.strip() for a in self.apify_actor_allowlist.split(",") if a.strip())

    @model_validator(mode="after")
    def _prod_needs_real_supabase(self) -> Self:
        # The default is the local CLI URL; in prod it would silently reject every real token.
        if self.environment == "prod" and _is_loopback(self.supabase_url):
            raise ValueError("SUPABASE_URL must be set to the project URL when ENVIRONMENT=prod")
        # https is checked at api startup (prod_config_problems), with every other problem.
        return self

    @property
    def supabase_issuer(self) -> str:
        return f"{self.supabase_url}/auth/v1"

    @property
    def supabase_jwks_url(self) -> str:
        return f"{self.supabase_issuer}/.well-known/jwks.json"

    @property
    def supabase_storage_url(self) -> str:
        return f"{self.supabase_url}/storage/v1"

    @property
    def master_keys(self) -> dict[int, bytes]:
        """``{version: 32-byte key}``; empty when CREDENTIALS_MASTER_KEYS is unset."""
        if self.credentials_master_keys is None:
            return {}
        return parse_master_keys(self.credentials_master_keys.get_secret_value())

    @property
    def cors_origins(self) -> list[str]:
        extra = self.cors_extra_origins
        if extra is None:
            extra = "" if self.environment == "prod" else LOCAL_CORS_EXTRA_ORIGINS
        raw = [self.web_origin, *extra.split(",")]
        seen: list[str] = []
        for origin in (o.strip().rstrip("/") for o in raw):
            if origin and origin not in seen:
                seen.append(origin)
        return seen

    @property
    def sqlalchemy_url(self) -> str:
        """Runtime database URL normalised to the psycopg 3 driver."""
        return to_sqlalchemy_url(self.database_url.get_secret_value())

    @property
    def migration_sqlalchemy_url(self) -> str:
        secret = self.migration_database_url or self.database_url
        return to_sqlalchemy_url(secret.get_secret_value())


MAX_KEY_VERSION = 32767  # provider_credentials.key_version is a smallint


def parse_master_keys(raw: str) -> dict[int, bytes]:
    """Parse ``"1:<base64-32-bytes>[,2:<...>]"`` into ``{version: key}``.

    Raises ``ValueError`` naming only the problem (never the key material)."""
    keys: dict[int, bytes] = {}
    for part in (p.strip() for p in raw.split(",")):
        if not part:
            continue
        version_text, sep, encoded = part.partition(":")
        version_text = version_text.strip()
        if not sep or not (version_text.isascii() and version_text.isdecimal()):
            raise ValueError("CREDENTIALS_MASTER_KEYS entries must look like '<version>:<base64>'")
        version = int(version_text)
        if not 1 <= version <= MAX_KEY_VERSION:
            raise ValueError(f"CREDENTIALS_MASTER_KEYS versions must be 1..{MAX_KEY_VERSION}")
        if version in keys:
            raise ValueError(f"CREDENTIALS_MASTER_KEYS has version {version} twice")
        try:
            key = base64.b64decode(encoded.strip(), validate=True)
        except ValueError:  # binascii.Error is a ValueError
            raise ValueError(
                f"CREDENTIALS_MASTER_KEYS version {version} is not valid base64"
            ) from None
        if len(key) != 32:
            raise ValueError(f"CREDENTIALS_MASTER_KEYS version {version} must decode to 32 bytes")
        keys[version] = key
    if not keys:
        raise ValueError("CREDENTIALS_MASTER_KEYS has no keys")
    return keys


def _is_loopback(url: str) -> bool:
    return _is_loopback_host(urlsplit(url).hostname or "")


def _is_loopback_host(host: str) -> bool:
    """``localhost`` (or ``*.localhost``), a loopback IP, or no host at all. A host starting
    with ``/`` is a Unix-socket directory on this machine, so it is local too."""
    host = host.strip().strip("[]").lower()
    if not host or host.startswith("/") or host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# Stands for a host that cannot be known from the URL (a parse error, a pg_service.conf entry):
# never local, so the guards fail closed.
NOT_LOCAL_HOST = "<not local>"


def database_endpoints(
    url: str, environ: "os._Environ[str] | dict[str, str] | None" = None
) -> list[tuple[str, int | None]]:
    """The ``(host, port)`` pairs a libpq-style database URL connects to, in order: a
    ``host1:5432,host2:5433`` list, bracketed IPv6 hosts, and the ``host`` / ``port`` /
    ``hostaddr`` query parameters (``host`` wins over the authority; every ``hostaddr`` is
    added). Fails closed: a URL that does not parse, a ``service`` parameter or a ``PGSERVICE``
    gives :data:`NOT_LOCAL_HOST`. An empty host is the local Unix socket only when ``PGHOST``,
    ``PGHOSTADDR`` and ``PGSERVICE`` are unset; otherwise their hosts are used. An absent or
    unparsable port is None. Never raises."""
    env = os.environ if environ is None else environ
    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query)
    except ValueError:
        return [(NOT_LOCAL_HOST, None)]
    if "service" in query:
        return [(NOT_LOCAL_HOST, None)]
    authority = parts.netloc.rpartition("@")[2]
    endpoints: list[tuple[str, int | None]] = []
    for item in authority.split(","):
        if item.startswith("["):
            host, _, rest = item[1:].partition("]")
            port_text = rest[1:] if rest.startswith(":") else ""
        else:
            host, _, port_text = item.partition(":")
        if port_text and _port(port_text) is None:
            return [(NOT_LOCAL_HOST, None)]  # a malformed port: fail closed
        endpoints.append((unquote(host), _port(port_text)))
    if "host" in query:
        hosts = [h for value in query["host"] for h in value.split(",")]
        authority_port = endpoints[0][1] if len(endpoints) == 1 else None
        endpoints = [(host, authority_port) for host in hosts]
    ports = [p for value in query.get("port", []) for p in value.split(",")]
    if len(ports) == 1:  # one port applies to every host
        endpoints = [(host, _port(ports[0])) for host, _ in endpoints]
    elif ports:
        endpoints = [
            (host, _port(ports[i]) if i < len(ports) else None)
            for i, (host, _) in enumerate(endpoints)
        ]
    hostaddrs = [a for value in query.get("hostaddr", []) for a in value.split(",") if a]
    port = endpoints[0][1] if endpoints else None
    endpoints += [(addr, port) for addr in hostaddrs]
    resolved: list[tuple[str, int | None]] = []
    for host, port in endpoints or [("", None)]:
        if host:
            resolved.append((host, port))
            continue
        # No host in the URL: libpq falls back to the environment, then the local socket.
        if env.get("PGSERVICE", "").strip():
            resolved.append((NOT_LOCAL_HOST, port))
            continue
        env_hosts = [
            h.strip()
            for key in ("PGHOST", "PGHOSTADDR")
            for h in env.get(key, "").split(",")
            if h.strip()
        ]
        if env_hosts:
            resolved.extend((h, port) for h in env_hosts)
        else:
            resolved.append(("", port))
    return resolved


def _port(text: str) -> int | None:
    text = text.strip()
    return int(text) if text.isascii() and text.isdecimal() else None


def is_loopback_database_url(
    url: str, environ: "os._Environ[str] | dict[str, str] | None" = None
) -> bool:
    """True when every host the database URL connects to is on this machine (a loopback
    address, ``localhost`` or a Unix socket). Anything unknown counts as not local."""
    return all(
        host != NOT_LOCAL_HOST and _is_loopback_host(host)
        for host, _ in database_endpoints(url, environ)
    )


SECURE_SSLMODES = ("require", "verify-ca", "verify-full")


class ProdConfigError(RuntimeError):
    """The api refuses to start with ENVIRONMENT=prod. The message lists every problem found,
    by key, and never a value."""


def prod_config_problems(settings: Settings) -> list[str]:
    """What would keep the api from working in prod (empty: nothing found). Run at api
    startup, not by Settings, so migrations and scripts that run with ENVIRONMENT=prod but
    without the api's runtime secrets are unaffected. Messages name keys, never values."""
    problems: list[str] = []
    database_url = settings.database_url.get_secret_value()
    endpoints = database_endpoints(database_url)
    if any(host != NOT_LOCAL_HOST and _is_loopback_host(host) for host, _ in endpoints):
        problems.append(
            "DATABASE_URL points at a loopback host (is it unset?): use the Supabase session "
            "pooler URL"
        )
    if any(port == TRANSACTION_POOLER_PORT for _, port in endpoints):
        problems.append(
            f"DATABASE_URL uses port {TRANSACTION_POOLER_PORT}, the transaction pooler: use "
            "the session pooler (port 5432)"
        )
    try:
        sslmodes = parse_qs(urlsplit(database_url).query).get("sslmode", [])
    except ValueError:
        sslmodes = []
    if not sslmodes or sslmodes[-1] not in SECURE_SSLMODES:
        problems.append(
            "DATABASE_URL must carry sslmode=require (or verify-ca / verify-full)"
        )
    if not _is_https_origin(settings.web_origin):
        problems.append(
            "WEB_ORIGIN must be an https:// origin with a host and no path (the Vercel "
            "production origin)"
        )
    if urlsplit(settings.supabase_url).scheme != "https":
        problems.append("SUPABASE_URL must be an https:// URL (the Supabase project URL)")
    if settings.cors_extra_origins is not None and settings.cors_extra_origins.strip():
        problems.append("CORS_EXTRA_ORIGINS must be unset in prod (CORS allows WEB_ORIGIN only)")
    for key, value in (
        ("DRAIN_SECRET", settings.drain_secret),
        ("SUPABASE_SERVICE_ROLE_KEY", settings.supabase_service_role_key),
        ("CREDENTIALS_MASTER_KEYS", settings.credentials_master_keys),
    ):
        if value is None:
            problems.append(f"{key} is not set")
    return problems


def _is_https_origin(value: str) -> bool:
    try:
        parts = urlsplit(value.strip())
        return (
            parts.scheme == "https"
            and bool(parts.hostname)
            and parts.path in ("", "/")
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        return False


def check_prod_config(settings: Settings) -> None:
    """With ENVIRONMENT=prod, raise :class:`ProdConfigError` listing every
    :func:`prod_config_problems` entry. Does nothing in any other environment."""
    if settings.environment != "prod":
        return
    problems = prod_config_problems(settings)
    if problems:
        raise ProdConfigError(
            "Refusing to start with ENVIRONMENT=prod. Fix these settings and deploy again:\n"
            + "\n".join(f"  - {problem}" for problem in problems)
        )


def to_sqlalchemy_url(url: str) -> str:
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def to_libpq_url(url: str) -> str:
    """The same URL in plain libpq form (for psycopg.connect)."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
