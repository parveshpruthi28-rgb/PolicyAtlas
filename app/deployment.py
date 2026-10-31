"""Production setup, read-only preflight, and native Python hosting entry point."""

import argparse
import getpass
import os
import sys
from pathlib import Path
from urllib.parse import quote

import httpx
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import create_engine, pool, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings, get_settings
from app.storage import FileStorage, StorageError

ROOT = Path(__file__).resolve().parents[1]


def migration_config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def apply_migrations() -> None:
    """Serialize startup migrations across overlapping service deploys."""
    settings = get_settings()
    url = os.environ.get("MIGRATION_DATABASE_URL") or settings.database_url.get_secret_value()
    engine = create_engine(
        url, poolclass=pool.NullPool, hide_parameters=True, connect_args={"connect_timeout": 10}
    )
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT pg_advisory_lock(hashtext('policyatlas:migrations'))"))
            connection.commit()
            try:
                config = migration_config()
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
            finally:
                if connection.in_transaction():
                    connection.rollback()
                connection.execute(
                    text("SELECT pg_advisory_unlock(hashtext('policyatlas:migrations'))")
                )
                connection.commit()
    finally:
        engine.dispose()


def check_database(settings: Settings) -> dict:
    engine = create_engine(
        settings.database_url.get_secret_value(),
        poolclass=pool.NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": 10},
    )
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(connection)
            expected = set(ScriptDirectory.from_config(migration_config()).get_heads())
            if set(context.get_current_heads()) != expected:
                raise RuntimeError("Database migrations are not current; run the setup command")
            columns = connection.execute(
                text(
                    "SELECT column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = 'policies'"
                )
            ).all()
            from app.schemas import POLICY_FIELDS

            if {name for name, _ in columns} != (set(POLICY_FIELDS) | {"workspace_id"}) or any(
                kind != "text" for name, kind in columns if name != "workspace_id"
            ):
                raise RuntimeError("Policies table must contain the 21 TEXT source fields and workspace ownership")
        return {"database": "ready", "migration_heads": sorted(expected)}
    finally:
        engine.dispose()


def check_auth_users(settings: Settings) -> None:
    headers = FileStorage(settings)._remote_headers()
    try:
        with httpx.Client(timeout=15) as client:
            for user_id in settings.allowed_user_ids:
                # Configuration is local/trusted; quote IDs to avoid accidental path changes.
                response = client.get(
                    f"{settings.supabase_url.rstrip('/')}/auth/v1/admin/users/{quote(user_id, safe='')}",
                    headers=headers,
                )
                response.raise_for_status()
                payload = response.json()
                if payload.get("id") != user_id or not payload.get("email_confirmed_at"):
                    raise RuntimeError(
                        "Every allowed account must exist and have a confirmed email in Supabase Auth"
                    )
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(
            "Cannot verify approved Auth users; check user UUIDs and the Supabase secret key"
        ) from exc


def production_settings() -> Settings:
    settings = get_settings()
    if settings.app_env != "production":
        raise RuntimeError("Set APP_ENV=production in the selected deployment environment")
    return settings


def login(settings: Settings, email: str) -> None:
    key = settings.supabase_publishable_key.get_secret_value()
    if not key or key.startswith("sb_secret_"):
        raise RuntimeError("Set SUPABASE_PUBLISHABLE_KEY to the public application key for login")
    password = getpass.getpass("Supabase account password: ")
    try:
        response = httpx.post(
            f"{settings.supabase_url.rstrip('/')}/auth/v1/token",
            params={"grant_type": "password"},
            headers={"apikey": key},
            json={"email": email, "password": password},
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("user", {}).get("id") not in settings.allowed_user_ids:
            raise RuntimeError("Signed-in account is not on ALLOWED_USER_IDS")
        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            raise RuntimeError("Supabase did not return an access token")
        print("Paste this user access token into Swagger Authorize (without a Bearer prefix):")
        print(token)
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(
            "Login failed; check the confirmed email, password, and publishable key"
        ) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "setup", "serve", "login"])
    parser.add_argument(
        "--env-file", type=Path, help="Read an ignored environment file such as .env.production"
    )
    parser.add_argument("--email", help="Approved account email for the login command")
    args = parser.parse_args(argv)
    if args.env_file:
        if not args.env_file.is_file():
            parser.error("The selected environment file does not exist")
        os.environ["POLICYATLAS_ENV_FILE"] = str(args.env_file.resolve())
        get_settings.cache_clear()
    try:
        settings = production_settings()
        if args.action == "login":
            if not args.email:
                parser.error("login requires --email")
            login(settings, args.email)
            return 0
        storage = FileStorage(settings)
        # Verify that the project, private bucket and accounts are usable before binding a public port.
        if args.action == "setup":
            check_auth_users(settings)
            storage.ensure_private_bucket(create=True)
            apply_migrations()
        else:
            storage.ensure_private_bucket()
            check_auth_users(settings)
        if args.action == "serve":
            # Free hosting has no separate migration phase; startup is lock-protected.
            apply_migrations()
        check_database(settings)
        print("Supabase database, private PDF bucket, and approved accounts are ready.", flush=True)
        if args.action == "serve":
            port = int(os.environ.get("PORT", "8000"))
            if not 1 <= port <= 65535:
                raise ValueError("PORT must be between 1 and 65535")
            os.execv(
                sys.executable,
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app.main:create_app",
                    "--factory",
                    "--host",
                    "0.0.0.0",
                    "--port",
                    str(port),
                ],
            )
        return 0
    except ValidationError:
        # Pydantic error representations can include environment input values.
        print(
            "Invalid production configuration. Check .env.production.example; secret values are hidden.",
            file=sys.stderr,
        )
    except SQLAlchemyError:
        print(
            "Database connection/migration failed. Check the session-pooler URI, password, SSL, and network access.",
            file=sys.stderr,
        )
    except (RuntimeError, StorageError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
