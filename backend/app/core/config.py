from functools import lru_cache

from cryptography.fernet import Fernet
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "LedgerPrime API"
    app_version: str = "0.2.0"
    app_env: str = "development"
    database_url: str = "sqlite+aiosqlite:///./ledgerprime.db"
    frontend_origin: str = "http://localhost:5173,http://127.0.0.1:5173"
    sql_echo: bool = False

    # Milestone 8 Auth, Crypto, Invite-Gate, Demo Sandbox & Rate Limits
    secret_key: str = "dev-insecure-ledgerprime-change-me-in-production-32chars"
    jwt_algorithm: str = "HS256"
    jwt_access_exp_minutes: int = 480
    field_encryption_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "LEDGERPRIME_FIELD_ENCRYPTION_KEY", "FIELD_ENCRYPTION_KEY"
        ),
    )
    allow_public_signup: bool = False
    tester_invite_code: str = ""
    demo_mode_enabled: bool = True
    rate_limit_enabled: bool = True

    # Optional Milestone 6 India Automation & OCR Adapters
    ocr_api_key: str | None = None
    ocr_api_url: str | None = None
    setu_client_id: str | None = None
    setu_client_secret: str | None = None
    setu_webhook_secret: str | None = None
    gsp_api_key: str | None = None
    uploads_dir: str = "uploads"

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.frontend_origin.split(",")
            if origin.strip()
        ]

    def validate_production_readiness(self) -> None:
        if self.app_env.strip().lower() != "production":
            return
        sk = self.secret_key.strip()
        if sk.startswith("dev-insecure") or len(sk) < 32:
            raise RuntimeError(
                "SECRET_KEY must be set to a strong >=32-char secret in production."
            )
        fk = self.field_encryption_key.strip()
        if not fk:
            raise RuntimeError(
                "LEDGERPRIME_FIELD_ENCRYPTION_KEY must be set in production."
            )
        try:
            Fernet(fk.encode("utf-8"))
        except Exception as exc:
            raise RuntimeError(
                "LEDGERPRIME_FIELD_ENCRYPTION_KEY is not a valid Fernet key."
            ) from exc
        origins = self.cors_origins
        if not origins or "*" in origins:
            raise RuntimeError(
                "FRONTEND_ORIGIN must list explicit allowed origins (no '*') in production."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
