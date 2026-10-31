import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.models import DEFAULT_WORKSPACE_ID
from app.schemas import POLICY_FIELDS

pytestmark = pytest.mark.integration


def test_upgrade_preserves_legacy_data_and_backfills_source_defaults(postgres_engine):
    # Start from the old schema: workspace migration deliberately has no downgrade.
    schema = "legacy_" + uuid.uuid4().hex
    with postgres_engine.begin() as connection:
        original = connection.scalar(text("SHOW search_path"))
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        values = dict.fromkeys(POLICY_FIELDS, "")
        values.update(policy_number="0000123", base_premium="00123.00")
        connection.execute(text(
            f"INSERT INTO policies ({', '.join(POLICY_FIELDS)}) "
            f"VALUES ({', '.join(':' + field for field in POLICY_FIELDS)})"
        ), values)
        connection.execute(text(
            "INSERT INTO policy_metadata (policy_number, created_at, updated_at, version) "
            "VALUES ('0000123', NOW(), NOW(), 1)"
        ))
        connection.execute(text(
            "INSERT INTO uploaded_files (id,original_filename,byte_size,uploaded_at,uploaded_by,status) "
            "VALUES ('legacy-upload','legacy.pdf',10,NOW(),'test','failed')"
        ))
        command.upgrade(config, "head")
        assert connection.execute(text("SELECT base_premium, workspace_id FROM policies")).one() == (
            "00123.00", DEFAULT_WORKSPACE_ID
        )
        assert connection.execute(text(
            "SELECT created_from_commission_bill, updated_from_commission_bill, workspace_id FROM policy_metadata"
        )).one() == ("no", "no", DEFAULT_WORKSPACE_ID)
        assert connection.execute(text(
            "SELECT document_type, workspace_id FROM uploaded_files"
        )).one() == ("nb_statement", DEFAULT_WORKSPACE_ID)
        connection.execute(text("SELECT set_config('search_path', :original, true)"), {"original": original})
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
