import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

pytestmark = pytest.mark.integration


def test_registration_migration_preserves_existing_accounts_and_defaults_new_accounts_to_pending(postgres_engine):
    schema = "registration_" + uuid.uuid4().hex
    with postgres_engine.begin() as connection:
        original = connection.scalar(text("SHOW search_path"))
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, "0014")
        connection.execute(text("INSERT INTO user_profiles (id, created_at) VALUES ('existing', '2026-01-01T00:00:00Z')"))
        connection.execute(text("INSERT INTO workspace_memberships (workspace_id, user_id, role) VALUES ('00000000-0000-0000-0000-000000000001', 'existing', 'owner')"))
        command.upgrade(config, "head")
        row = connection.execute(text("SELECT status, version, created_at = updated_at FROM user_profiles WHERE id = 'existing'")).one()
        assert row == ("active", 1, True)
        assert connection.scalar(text("SELECT count(*) FROM workspace_memberships WHERE user_id = 'existing'")) == 1
        connection.execute(text("INSERT INTO user_profiles (id, created_at) VALUES ('new', CURRENT_TIMESTAMP)"))
        assert connection.scalar(text("SELECT status FROM user_profiles WHERE id = 'new'")) == "pending"
        connection.execute(text("SELECT set_config('search_path', :original, true)"), {"original": original})
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
