import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["local", "test", "production"] = "local"
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://policyatlas:policyatlas@localhost:5432/policyatlas"
    )
    database_pool_size: int = 3
    file_storage: Literal["local", "supabase"] = "local"
    local_storage_dir: Path = Path("data/uploads")
    auth_mode: Literal["development", "supabase"] = "development"
    dev_auth_token: SecretStr = SecretStr("local-development-token")
    supabase_url: str = ""
    supabase_secret_key: SecretStr = SecretStr("")
    supabase_publishable_key: SecretStr = SecretStr("")
    # Backwards compatibility for projects configured with the legacy JWT key.
    supabase_service_role_key: SecretStr = SecretStr("")
    supabase_storage_bucket: str = "policy-pdfs"
    supabase_jwt_secret: SecretStr = SecretStr("")
    allowed_user_ids: list[str] = []
    account_admin_user_ids: list[str] = []
    api_docs_username: str = "admin"
    api_docs_password: SecretStr = SecretStr("")
    backup_admin_user_ids: list[str] = []
    legacy_register_owner_id: str = ""
    cors_origins: list[str] = ["http://localhost:5173"]
    max_files: int = 10
    max_file_bytes: int = 10 * 1024 * 1024
    max_batch_bytes: int = 30 * 1024 * 1024
    max_pdf_pages: int = 100
    max_policy_rows: int = 5000

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value):
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        url = make_url(raw)
        if url.drivername in {"postgres", "postgresql"}:
            url = url.set(drivername="postgresql+psycopg")
        return SecretStr(url.render_as_string(hide_password=False))

    @property
    def supabase_server_key(self) -> str:
        return (
            self.supabase_secret_key.get_secret_value()
            or self.supabase_service_role_key.get_secret_value()
        )

    @model_validator(mode="after")
    def validate_configuration(self):
        url = make_url(self.database_url.get_secret_value())
        if url.drivername != "postgresql+psycopg":
            raise ValueError("DATABASE_URL must use postgresql+psycopg://")
        limits = [
            self.max_files,
            self.max_file_bytes,
            self.max_batch_bytes,
            self.max_pdf_pages,
            self.max_policy_rows,
            self.database_pool_size,
        ]
        if min(limits) < 1:
            raise ValueError("Upload and connection limits must be positive")
        if self.database_pool_size < 3:
            raise ValueError("DATABASE_POOL_SIZE must be at least 3 for background saving, progress, and API requests")
        if len(set(self.allowed_user_ids)) != len(
            self.allowed_user_ids
        ):
            raise ValueError("ALLOWED_USER_IDS must be distinct")
        if self.legacy_register_owner_id and self.legacy_register_owner_id not in self.allowed_user_ids:
            raise ValueError("LEGACY_REGISTER_OWNER_ID must be an approved user ID")
        if len(set(self.account_admin_user_ids)) != len(self.account_admin_user_ids):
            raise ValueError("ACCOUNT_ADMIN_USER_IDS must be distinct")
        if self.auth_mode == "supabase" and set(self.account_admin_user_ids) - set(self.allowed_user_ids):
            raise ValueError("ACCOUNT_ADMIN_USER_IDS must contain only bootstrap approved user IDs")
        if len(set(self.backup_admin_user_ids)) != len(self.backup_admin_user_ids):
            raise ValueError("BACKUP_ADMIN_USER_IDS must be distinct")
        if self.auth_mode == "supabase" and set(self.backup_admin_user_ids) - set(self.allowed_user_ids):
            raise ValueError("BACKUP_ADMIN_USER_IDS must contain only approved user IDs")
        if self.auth_mode == "development" and not self.dev_auth_token.get_secret_value():
            raise ValueError("DEV_AUTH_TOKEN cannot be empty")
        if self.auth_mode == "supabase":
            if not self.supabase_url.startswith("https://") or not self.allowed_user_ids:
                raise ValueError(
                    "Supabase authentication requires HTTPS SUPABASE_URL and ALLOWED_USER_IDS"
                )
        if self.file_storage == "supabase":
            if not self.supabase_url.startswith("https://") or not self.supabase_server_key:
                raise ValueError("Supabase storage requires its URL and a server-side secret key")
            if self.supabase_server_key.startswith("sb_publishable_"):
                raise ValueError("Storage requires a server secret key, not a publishable key")
        if self.app_env == "production":
            if self.auth_mode != "supabase" or self.file_storage != "supabase":
                raise ValueError("Production requires Supabase authentication and storage")
            if not url.host or url.host in {"localhost", "127.0.0.1", "::1"}:
                raise ValueError("Production requires an explicit hosted database URL")
            if url.query.get("sslmode") not in {"require", "verify-ca", "verify-full"}:
                raise ValueError("Production DATABASE_URL must require SSL")
            if url.host.endswith("pooler.supabase.com") and url.port == 6543:
                raise ValueError(
                    "Use the Supabase session pooler on port 5432, not the transaction pooler"
                )
            if "*" in self.cors_origins:
                raise ValueError("Production requires explicit CORS origins")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings(_env_file=os.environ.get("POLICYATLAS_ENV_FILE", ".env"))
