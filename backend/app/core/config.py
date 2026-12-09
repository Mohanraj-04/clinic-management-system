from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_DIR / ".env"

_MIN_JWT_SECRET_BYTES = 32
_INSECURE_JWT_MARKERS = (
    "replace-with",
    "changeme",
    "dev-secret",
    "test-secret",
    "secret-key",
    "example",
    "generate-",
    "placeholder",
)


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    app_name: str = "Valoxis Clinic OS API"
    app_env: str = "development"
    app_debug: bool = False

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = ""
    db_password: str = ""
    db_name: str = ""
    raw_database_url: str = Field(
        default="",
        validation_alias=AliasChoices("DATABASE_URL", "MYSQL_URL", "raw_database_url"),
    )

    jwt_secret_key: str = ""
    jwt_access_token_expire_minutes: int = Field(default=30, ge=1)
    integration_encryption_key: str = ""
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    rate_limit_enabled: bool = True
    auth_rate_limit_requests: int = Field(default=30, ge=1)
    auth_rate_limit_window_seconds: int = Field(default=60, ge=1)
    integration_rate_limit_requests: int = Field(default=60, ge=1)
    integration_rate_limit_window_seconds: int = Field(default=60, ge=1)
    request_max_body_bytes: int = Field(default=1_048_576, ge=1024)
    trust_proxy_headers: bool = False
    enable_api_docs_in_prod: bool = False
    webhook_timeout_seconds: float = Field(default=5.0, ge=0.5, le=30.0)
    webhook_max_attempts: int = Field(default=2, ge=1, le=5)
    webhook_allow_http_in_dev: bool = True
    webhook_encryption_enabled: bool = False

    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    razorpay_api_base_url: str = "https://api.razorpay.com/v1"

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def is_production(self) -> bool:
        """Return True when APP_ENV is set to production."""
        return self.app_env.strip().lower() == "production"

    @property
    def cors_origins(self) -> list[str]:
        """Parse configured comma-separated CORS allowed origins."""
        return [
            origin.strip().rstrip("/")
            for origin in self.cors_allowed_origins.split(",")
            if origin.strip()
        ]

    @property
    def has_database_config(self) -> bool:
        """Return True when either discrete DB settings or a database URL is set."""
        return bool(self.raw_database_url.strip() or (self.db_user and self.db_name))

    @property
    def database_url(self) -> URL:
        """Build a SQLAlchemy MySQL URL without interpolating raw password strings."""
        if self.db_user and self.db_name:
            return URL.create(
                drivername="mysql+pymysql",
                username=self.db_user,
                password=self.db_password,
                host=self.db_host,
                port=self.db_port,
                database=self.db_name,
            )

        raw_url = self.raw_database_url.strip()
        if raw_url:
            parsed = make_url(raw_url)
            if parsed.drivername == "mysql":
                parsed = parsed.set(drivername="mysql+pymysql")
            elif parsed.drivername in ("postgres", "postgresql"):
                parsed = parsed.set(drivername="postgresql+psycopg")
            return parsed

        return URL.create(
            drivername="mysql+pymysql",
            username=self.db_user,
            password=self.db_password,
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )

    @model_validator(mode="after")
    def _validate_production_safety(self) -> "Settings":
        rzp_id = self.razorpay_key_id.strip()
        if rzp_id.lower().startswith("rzp_live_"):
            raise ValueError(
                "Only Razorpay TEST MODE keys (rzp_test_*) are allowed; live keys are blocked."
            )

        if not self.is_production:
            return self

        if self.app_debug:
            raise ValueError("APP_DEBUG must be false when APP_ENV=production.")

        secret = self.jwt_secret_key.strip()
        lowered_secret = secret.lower()
        if len(secret.encode("utf-8")) < _MIN_JWT_SECRET_BYTES or any(
            marker in lowered_secret for marker in _INSECURE_JWT_MARKERS
        ):
            raise ValueError(
                "JWT_SECRET_KEY must be a non-placeholder secret of at least 32 bytes in production."
            )

        if not self.has_database_config:
            raise ValueError(
                "Database connection configuration (DB_USER/DB_NAME or DATABASE_URL) is required in production."
            )

        origins = self.cors_origins
        if not origins:
            raise ValueError(
                "CORS_ALLOWED_ORIGINS must specify at least one allowed frontend origin in production."
            )
        if "*" in origins:
            raise ValueError(
                "CORS_ALLOWED_ORIGINS cannot contain wildcard '*' in production."
            )

        enc_key = self.integration_encryption_key.strip()
        if self.webhook_encryption_enabled and not enc_key:
            raise ValueError(
                "INTEGRATION_ENCRYPTION_KEY is required when WEBHOOK_ENCRYPTION_ENABLED is true in production."
            )
        if enc_key:
            lowered_enc = enc_key.lower()
            if len(enc_key.encode("utf-8")) < _MIN_JWT_SECRET_BYTES or any(
                marker in lowered_enc for marker in _INSECURE_JWT_MARKERS
            ):
                raise ValueError(
                    "INTEGRATION_ENCRYPTION_KEY must be a non-placeholder secret of at least 32 bytes in production."
                )

        return self


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()


settings = get_settings()
