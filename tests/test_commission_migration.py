import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

pytestmark = pytest.mark.integration


def test_upgrade_preserves_legacy_data_and_backfills_source_defaults(client, postgres_engine):
    assert client.post("/api/v1/policies", json={"policy_number": "0000123", "base_premium": "00123.00"}).status_code == 201
    # Exercise an actual 0001 -> 0002 upgrade, not just fresh database creation.
    with postgres_engine.begin() as connection:
        config = Config("alembic.ini")
        config.attributes["connection"] = connection
        command.downgrade(config, "0001")
        connection.execute(text(
            "INSERT INTO uploaded_files (id,original_filename,byte_size,uploaded_at,uploaded_by,status) "
            "VALUES ('legacy-upload','legacy.pdf',10,NOW(),'test','failed')"
        ))
        command.upgrade(config, "head")
    policy = client.get("/api/v1/policies/0000123").json()
    assert policy["values"]["base_premium"] == "00123.00"
    assert policy["metadata"]["created_from_commission_bill"] == "no"
    assert policy["metadata"]["updated_from_commission_bill"] == "no"
    assert client.get("/api/v1/uploaded-files").json()["items"][0]["document_type"] == "nb_statement"
