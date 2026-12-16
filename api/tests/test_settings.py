import pytest

from app.core.config import Settings


def test_database_url_normalised_to_psycopg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host:5432/db")
    s = Settings(_env_file=None)
    assert s.sqlalchemy_url == "postgresql+psycopg://u:p@host:5432/db"
    assert s.migration_sqlalchemy_url == s.sqlalchemy_url


def test_migration_url_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@a:5432/db")
    monkeypatch.setenv("MIGRATION_DATABASE_URL", "postgres://m:p@b:5432/db")
    s = Settings(_env_file=None)
    assert s.migration_sqlalchemy_url == "postgresql+psycopg://m:p@b:5432/db"


def test_secrets_are_not_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:topsecret@a:5432/db")
    s = Settings(_env_file=None)
    assert "topsecret" not in repr(s)
    assert "topsecret" not in str(s.model_dump())


def test_cors_origins_include_vercel_and_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEB_ORIGIN", "https://careerlaunch.vercel.app/")
    s = Settings(_env_file=None)
    assert s.cors_origins[0] == "https://careerlaunch.vercel.app"
    assert "http://localhost:3000" in s.cors_origins


def test_drain_settings_defaults_and_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    for k in ("DRAIN_SECRET", "DRAIN_SECRET_PREVIOUS", "DRAIN_TIMEOUT_SECONDS", "DRAIN_STALE_AFTER_MINUTES"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert s.drain_secret is None and s.drain_secret_previous is None
    assert (s.drain_timeout_seconds, s.drain_stale_after_minutes) == (240, 15)
    monkeypatch.setenv("DRAIN_SECRET", "  ")
    monkeypatch.setenv("DRAIN_SECRET_PREVIOUS", "old-drain-value")
    s = Settings(_env_file=None)
    assert s.drain_secret is None
    assert "old-drain-value" not in repr(s)
    monkeypatch.setenv("DRAIN_TIMEOUT_SECONDS", "241")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_supabase_url_normalised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", "  https://x.supabase.co/ ")
    s = Settings(_env_file=None)
    assert s.supabase_issuer == "https://x.supabase.co/auth/v1"
    assert s.supabase_jwks_url == "https://x.supabase.co/auth/v1/.well-known/jwks.json"


@pytest.mark.parametrize(
    "url", [None, "http://localhost:54321", "http://127.0.0.1:54321", "http://[::1]:54321"]
)
def test_prod_rejects_local_supabase_url(monkeypatch: pytest.MonkeyPatch, url: str | None) -> None:
    from pydantic import ValidationError

    monkeypatch.setenv("ENVIRONMENT", "prod")
    if url is None:
        monkeypatch.delenv("SUPABASE_URL", raising=False)
    else:
        monkeypatch.setenv("SUPABASE_URL", url)
    with pytest.raises(ValidationError, match="SUPABASE_URL"):
        Settings(_env_file=None)
    monkeypatch.setenv("SUPABASE_URL", "https://x.supabase.co")
    assert Settings(_env_file=None).supabase_url == "https://x.supabase.co"


def test_blank_platform_cap_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PLATFORM_MONTHLY_CAP_USD", raising=False)
    assert Settings(_env_file=None).platform_monthly_cap_usd is None
    assert Settings(_env_file=None, platform_monthly_cap_usd="").platform_monthly_cap_usd is None  # type: ignore[arg-type]
    monkeypatch.setenv("PLATFORM_MONTHLY_CAP_USD", "  ")
    assert Settings(_env_file=None).platform_monthly_cap_usd is None
    monkeypatch.setenv("PLATFORM_MONTHLY_CAP_USD", "12.5")
    assert Settings(_env_file=None).platform_monthly_cap_usd == 12.5


def test_spend_defaults_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("COLLECT_MAX_ITEMS", "COLLECT_MAX_CHARGE_USD", "DEFAULT_MONTHLY_CAP_USD", "APIFY_PRICE_PER_ITEM_USD"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert (s.collect_max_items, s.collect_max_charge_usd, s.default_monthly_cap_usd) == (100, 0.25, 4.0)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"COLLECT_MAX_ITEMS": "500"}, "COLLECT_MAX_ITEMS x APIFY_PRICE_PER_ITEM_USD"),
        ({"APIFY_PRICE_PER_ITEM_USD": "0.01"}, "COLLECT_MAX_ITEMS x APIFY_PRICE_PER_ITEM_USD"),
        ({"COLLECT_MAX_CHARGE_USD": "0.04", "COLLECT_MAX_ITEMS": "10"}, "between 0.05 and 2.00"),
        ({"COLLECT_MAX_CHARGE_USD": "3", "COLLECT_MAX_ITEMS": "10"}, "between 0.05 and 2.00"),
        ({"COLLECT_MAX_CHARGE_USD": "0.50", "DEFAULT_MONTHLY_CAP_USD": "0.25"}, "DEFAULT_MONTHLY_CAP_USD"),
    ],
)
def test_inconsistent_spend_defaults_fail_at_startup(
    env: dict[str, str], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic import ValidationError

    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValidationError, match=message):
        Settings(_env_file=None)


def test_a_larger_consistent_setup_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    # 250 x USD 0.002 (spec-fresher-polish) = 0.50, within the charge.
    monkeypatch.setenv("COLLECT_MAX_ITEMS", "250")
    monkeypatch.setenv("COLLECT_MAX_CHARGE_USD", "0.50")
    s = Settings(_env_file=None)
    assert s.collect_max_items == 250


# --------------------------------------------------------------------------- pre-launch review

# Low-entropy fake values only (never real credentials).
FAKE_DB_PASSWORD = "db-password-not-shown"  # ggignore -- fake, low entropy
FAKE_SECRETS = {
    "DATABASE_URL": f"postgresql://postgres:{FAKE_DB_PASSWORD}@db.example.test:5432/postgres",
    "DRAIN_SECRET": "drain-secret-not-shown",
    "DRAIN_SECRET_PREVIOUS": "drain-previous-not-shown",
    "SUPABASE_JWT_SECRET": "jwt-secret-not-shown",
    "SUPABASE_SERVICE_ROLE_KEY": "service-role-not-shown",
    "SEED_APIFY_TOKEN": "seed-token-not-shown",
}


def test_secret_values_are_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    key = "1:" + base64.b64encode(b"k" * 32).decode()
    monkeypatch.setenv("DATABASE_URL", "  postgresql://u:p@host:5432/db\n")
    monkeypatch.setenv("DRAIN_SECRET", " drain-value\r\n")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "\tservice-role-value \n")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", " jwt-value ")
    monkeypatch.setenv("CREDENTIALS_MASTER_KEYS", f" {key}\n")
    monkeypatch.setenv("SEED_APIFY_TOKEN", "seed-value\n")
    s = Settings(_env_file=None)
    assert s.database_url.get_secret_value() == "postgresql://u:p@host:5432/db"
    assert s.sqlalchemy_url == "postgresql+psycopg://u:p@host:5432/db"
    assert s.drain_secret is not None and s.drain_secret.get_secret_value() == "drain-value"
    assert s.supabase_service_role_key is not None
    assert s.supabase_service_role_key.get_secret_value() == "service-role-value"
    assert s.supabase_jwt_secret is not None
    assert s.supabase_jwt_secret.get_secret_value() == "jwt-value"
    assert s.credentials_master_keys is not None
    assert s.credentials_master_keys.get_secret_value() == key
    assert s.seed_apify_token is not None and s.seed_apify_token.get_secret_value() == "seed-value"


@pytest.mark.parametrize("url", ["http://project.supabase.example", "ftp://project.supabase.example"])
def test_prod_https_supabase_url_is_a_startup_check(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Settings load a non-https (non-loopback) SUPABASE_URL in prod, so migrations keep
    working and the api's startup check reports it together with every other problem."""
    from app.core.config import prod_config_problems

    monkeypatch.setenv("ENVIRONMENT", "prod")
    monkeypatch.setenv("SUPABASE_URL", url)
    s = Settings(_env_file=None)
    assert s.supabase_url == url
    assert any("SUPABASE_URL must be an https:// URL" in p for p in prod_config_problems(s))


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ({"CREDENTIALS_MASTER_KEYS": "1:not-base64-master-key-not-shown"}, "not valid base64"),
        ({"CREDENTIALS_MASTER_KEYS": "nonsense-master-key-not-shown"}, "<version>:<base64>"),
        ({"DRAIN_TIMEOUT_SECONDS": "secret-looking-number"}, "valid integer"),
        ({"ENVIRONMENT": "prod", "SUPABASE_URL": "http://127.0.0.1:54321"}, "SUPABASE_URL"),
    ],
)
def test_a_settings_error_never_shows_a_value(
    bad: dict[str, str], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing validator used to echo the input (every env value, secrets included) in the
    ValidationError; now only the field and the problem are printed."""
    import traceback

    from pydantic import ValidationError

    from app.core.config import get_settings

    for key, value in {**FAKE_SECRETS, **bad}.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        with pytest.raises(ValidationError) as caught:
            get_settings()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    shown = "\n".join(
        [str(caught.value), repr(caught.value), *traceback.format_exception(caught.value)]
    )
    assert message in shown
    for value in [*FAKE_SECRETS.values(), FAKE_DB_PASSWORD, *bad.values()]:
        if value not in ("prod",):
            assert value not in shown, value
    assert "input_value" not in shown


def test_prod_cors_has_no_localhost_unless_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CORS_EXTRA_ORIGINS", raising=False)
    monkeypatch.setenv("WEB_ORIGIN", "https://careerlaunch.example")
    monkeypatch.setenv("ENVIRONMENT", "prod")
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.example")
    assert Settings(_env_file=None).cors_origins == ["https://careerlaunch.example"]
    monkeypatch.setenv("CORS_EXTRA_ORIGINS", "https://preview.example")
    assert Settings(_env_file=None).cors_origins == [
        "https://careerlaunch.example",
        "https://preview.example",
    ]
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.delenv("CORS_EXTRA_ORIGINS")
    assert "http://localhost:3000" in Settings(_env_file=None).cors_origins


def test_apify_response_cap_defaults_to_10_mib(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import ValidationError

    monkeypatch.delenv("APIFY_MAX_RESPONSE_BYTES", raising=False)
    assert Settings(_env_file=None).apify_max_response_bytes == 10 * 1024 * 1024
    monkeypatch.setenv("APIFY_MAX_RESPONSE_BYTES", "1048576")
    assert Settings(_env_file=None).apify_max_response_bytes == 1024 * 1024
    monkeypatch.setenv("APIFY_MAX_RESPONSE_BYTES", "100")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
