import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config import Settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
AUTH = {"Authorization": "Bearer test-development-token"}


@pytest.fixture(scope="session")
def postgres_engine():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run the PostgreSQL integration tests")
    # A new isolated schema prevents tests from touching application tables.
    schema = "test_" + uuid.uuid4().hex
    engine = create_engine(url, hide_parameters=True)
    with engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    test_engine = create_engine(
        url, connect_args={"options": f"-csearch_path={schema}"}, hide_parameters=True, pool_size=5
    )
    previous = os.environ.get("MIGRATION_DATABASE_URL")
    from sqlalchemy.engine import make_url

    migration_url = make_url(url).update_query_dict({"options": f"-csearch_path={schema}"})
    os.environ["MIGRATION_DATABASE_URL"] = migration_url.render_as_string(hide_password=False)
    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        yield test_engine
    finally:
        if previous is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = previous
        test_engine.dispose()
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


@pytest.fixture
def client(postgres_engine, tmp_path):
    with postgres_engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE workspace_memberships, user_profiles, workspaces, policy_changes, policy_metadata, import_rows, imports, uploaded_files, policies CASCADE"
            )
        )
    with postgres_engine.begin() as connection:
        connection.execute(text("INSERT INTO workspaces (id, name, created_at, initialized) VALUES ('00000000-0000-0000-0000-000000000001', 'Family workspace', CURRENT_TIMESTAMP, false)"))
    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=str(postgres_engine.url),
        local_storage_dir=tmp_path / "uploads",
        dev_auth_token="test-development-token",
    )
    app = create_app(settings, engine=postgres_engine)
    with TestClient(app, headers=AUTH, raise_server_exceptions=False) as test_client:
        yield test_client
