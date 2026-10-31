import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from tests.pdf_factory import example, make_pdf

pytestmark = pytest.mark.integration


def upload(client, records=None, *, content=None, name="report.pdf"):
    response = client.post(
        "/api/v1/imports",
        files=[("files", (name, content or make_pdf(records or [example()]), "application/pdf"))],
    )
    assert response.status_code == 200, response.text
    return response.json()["files"][0]


def test_policy_table_is_text_only_and_rls_enabled(client, postgres_engine):
    columns = [column for column in inspect(postgres_engine).get_columns("policies") if column["name"] != "workspace_id"]
    assert len(columns) == 21
    assert {str(column["type"]) for column in columns} == {"TEXT"}
    with postgres_engine.connect() as connection:
        assert connection.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid='policies'::regclass")
        )
    assert client.get("/ready").status_code == 200


def test_authentication_required(client):
    assert client.get("/api/v1/policies", headers={"Authorization": ""}).status_code == 401
    assert (
        client.get("/api/v1/policies", headers={"Authorization": "Bearer wrong"}).status_code == 401
    )


def test_batch_preview_commit_duplicate_and_history(client):
    data = make_pdf([example()])
    response = client.post(
        "/api/v1/imports",
        files=[
            ("files", ("report.pdf", data, "application/pdf")),
            ("files", ("invalid.pdf", b"not a PDF", "application/pdf")),
        ],
    )
    assert response.status_code == 200, response.text
    valid, invalid = response.json()["files"]
    assert valid["status"] == "processed"
    assert invalid["status"] == "failed"
    assert client.get("/api/v1/policies").json()["total"] == 0
    preview = client.get(f"/api/v1/imports/{valid['import_id']}").json()
    assert preview["counts"] == {"new": 1}
    assert preview["rows"][0]["values"]["base_premium"] == "00100"
    response = client.post(f"/api/v1/imports/{valid['import_id']}/commit", json={})
    assert response.status_code == 200, response.text
    assert response.json()["inserted"] == 1
    assert (
        client.post(f"/api/v1/imports/{valid['import_id']}/commit", json={}).json()
        == response.json()
    )
    duplicate = upload(client, content=data, name="renamed.pdf")
    assert duplicate["status"] == "duplicate"
    assert duplicate["import_id"] == valid["import_id"]
    assert client.get("/api/v1/uploaded-files").json()["total"] == 3
    assert client.get(f"/api/v1/uploaded-files/{duplicate['id']}/download").content == data
    policy = client.get("/api/v1/policies/000000001").json()
    assert policy["values"]["agent_code"] == "0084213R"
    assert policy["metadata"]["version"] == 1


def test_crud_strings_versioning_archive_restore(client):
    response = client.post(
        "/api/v1/policies",
        json={"policy_number": "000123", "mobile": "+910123", "sum_assured": "00100.00"},
    )
    assert response.status_code == 201, response.text
    assert client.post("/api/v1/policies", json={"policy_number": "000123"}).status_code == 409
    assert (
        client.post(
            "/api/v1/policies", json={"policy_number": "numeric", "base_premium": 100}
        ).status_code
        == 422
    )
    response = client.patch(
        "/api/v1/policies/000123",
        json={"expected_version": 1, "values": {"date_of_birth": "Unchanged source text"}},
    )
    assert response.status_code == 200
    assert response.json()["values"]["sum_assured"] == "00100.00"
    assert (
        client.patch(
            "/api/v1/policies/000123", json={"expected_version": 1, "values": {"mobile": "x"}}
        ).status_code
        == 409
    )
    assert (
        client.patch(
            "/api/v1/policies/000123",
            json={"expected_version": 2, "values": {"policy_number": "different"}},
        ).status_code
        == 422
    )
    assert client.delete("/api/v1/policies/000123?expected_version=2").status_code == 200
    assert client.get("/api/v1/policies/000123").status_code == 404
    assert client.get("/api/v1/policies?include_archived=true").json()["total"] == 1
    assert (
        client.post("/api/v1/policies/000123/restore", json={"expected_version": 3}).status_code
        == 200
    )
    assert len(client.get("/api/v1/policies/000123/history").json()["items"]) == 4


def test_update_requires_confirmation_preserves_existing_blanks(client):
    client.post(
        "/api/v1/policies",
        json={
            "policy_number": "000000001",
            "email": "saved@example.test",
            "policy_holder": "MANUAL NAME",
        },
    )
    imported = upload(client)
    preview = client.get(f"/api/v1/imports/{imported['import_id']}").json()
    assert preview["rows"][0]["proposed_action"] == "update"
    endpoint = f"/api/v1/imports/{imported['import_id']}/commit"
    assert client.post(endpoint, json={}).status_code == 409
    row_id = preview["rows"][0]["row_id"]
    result = client.post(endpoint, json={"decisions": [{"row_id": row_id, "expected_version": 1}]})
    assert result.status_code == 200, result.text
    assert result.json()["updated"] == 1
    values = client.get("/api/v1/policies/000000001").json()["values"]
    assert values["email"] == "saved@example.test"
    assert values["policy_holder"] == "EXAMPLE PERSON"


def test_explicit_override_can_clear_value(client):
    client.post(
        "/api/v1/policies",
        json={"policy_number": "000000001", **example(), "email": "saved@example.test"},
    )
    imported = upload(client)
    row = client.get(f"/api/v1/imports/{imported['import_id']}").json()["rows"][0]
    result = client.post(
        f"/api/v1/imports/{imported['import_id']}/commit",
        json={
            "decisions": [
                {"row_id": row["row_id"], "expected_version": 1, "overrides": {"email": ""}}
            ]
        },
    )
    assert result.status_code == 200, result.text
    assert client.get("/api/v1/policies/000000001").json()["values"]["email"] == ""


def test_conflicts_across_pending_pdfs_are_explicit(client):
    first = upload(client)
    second = upload(client, [example(policy_holder="OTHER PERSON")])
    endpoint = f"/api/v1/imports/{first['import_id']}/commit"
    row = client.get(f"/api/v1/imports/{first['import_id']}").json()["rows"][0]
    assert row["proposed_action"] == "conflict"
    assert client.post(endpoint, json={}).status_code == 409
    assert (
        client.post(
            endpoint, json={"decisions": [{"row_id": row["row_id"], "action": "apply"}]}
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/imports/{second['import_id']}/commit", json={}).status_code == 409


def test_conflicting_row_rolls_back_entire_file(client):
    client.post(
        "/api/v1/policies", json={"policy_number": "000000002", "policy_holder": "EXISTING"}
    )
    imported = upload(client, [example(), example("000000002")])
    result = client.post(f"/api/v1/imports/{imported['import_id']}/commit", json={})
    assert result.status_code == 409
    assert client.get("/api/v1/policies/000000001").status_code == 404
    assert client.get("/api/v1/policies/000000002").json()["values"]["policy_holder"] == "EXISTING"


def test_database_error_rolls_back_flushed_inserts(client, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    import app.services

    imported = upload(client, [example(), example("000000002")])

    def fail_audit(*args, **kwargs):
        raise IntegrityError("test", {}, Exception("injected database failure"))

    monkeypatch.setattr(app.services, "audit", fail_audit)
    assert (
        client.post(f"/api/v1/imports/{imported['import_id']}/commit", json={}).status_code == 409
    )
    assert client.get("/api/v1/policies").json()["total"] == 0
    assert client.get(f"/api/v1/imports/{imported['import_id']}").json()["status"] == "preview"


def test_same_number_repeated_in_pdf_requires_choice(client):
    imported = upload(client, [example(), example(policy_holder="OTHER PERSON")])
    endpoint = f"/api/v1/imports/{imported['import_id']}/commit"
    assert client.post(endpoint, json={}).status_code == 409
    rows = client.get(f"/api/v1/imports/{imported['import_id']}").json()["rows"]
    result = client.post(
        endpoint, json={"decisions": [{"row_id": rows[1]["row_id"], "action": "skip"}]}
    )
    assert result.status_code == 200, result.text
    assert result.json()["inserted"] == result.json()["skipped"] == 1


def test_concurrent_edits_reject_stale_version(client):
    client.post("/api/v1/policies", json={"policy_number": "000000001"})

    def edit(name):
        return client.patch(
            "/api/v1/policies/000000001",
            json={"expected_version": 1, "values": {"policy_holder": name}},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(edit, ["FIRST", "SECOND"]))
    assert sorted(results) == [200, 409]


def test_unknown_pdf_still_has_file_history(client):
    imported = upload(client, content=b"%PDF-invalid")
    assert imported["status"] == "failed"
    assert imported["has_original"]
    assert (
        client.get("/api/v1/uploaded-files").json()["items"][0]["original_filename"] == "report.pdf"
    )


def test_actual_sample_import_and_reimport(client):
    sample = os.environ.get("SAMPLE_PDF")
    if not sample:
        pytest.skip("Set SAMPLE_PDF for private sample acceptance")
    imported = upload(client, content=Path(sample).read_bytes())
    assert imported["status"] == "processed", imported
    result = client.post(f"/api/v1/imports/{imported['import_id']}/commit", json={})
    assert result.status_code == 200, result.text
    assert result.json()["inserted"] == 156
    assert client.get("/api/v1/policies").json()["total"] == 156
    duplicate = upload(client, content=Path(sample).read_bytes())
    assert duplicate["status"] == "duplicate"


def test_invalid_staged_policy_number_can_be_supplied_explicitly(client):
    imported = upload(client, [example(number="")])
    assert imported["status"] == "processed", imported
    row = client.get(f"/api/v1/imports/{imported['import_id']}").json()["rows"][0]
    assert row["proposed_action"] == "invalid"
    endpoint = f"/api/v1/imports/{imported['import_id']}/commit"
    assert client.post(endpoint, json={}).status_code == 422
    response = client.post(
        endpoint,
        json={
            "decisions": [
                {"row_id": row["row_id"], "overrides": {"policy_number": "corrected-001"}}
            ]
        },
    )
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/policies/corrected-001").status_code == 200
    assert (
        client.get(f"/api/v1/imports/{imported['import_id']}").json()["rows"][0]["values"][
            "policy_number"
        ]
        == ""
    )


def test_file_size_and_batch_count_limits(client):
    settings = client.app.state.settings
    settings.max_file_bytes = 10
    imported = upload(client)
    assert imported["status"] == "failed"
    assert imported["file_hash"] is None
    assert "per-file limit" in imported["error_message"]
    settings.max_files = 1
    assert (
        client.post(
            "/api/v1/imports",
            files=[("files", ("one.pdf", b"%PDF-1")), ("files", ("two.pdf", b"%PDF-2"))],
        ).status_code
        == 422
    )


def test_new_file_with_same_filename_is_not_deduplicated(client):
    first = upload(client)
    second = upload(client, [example("000000002")])
    assert first["original_filename"] == second["original_filename"]
    assert first["file_hash"] != second["file_hash"]
    assert second["status"] == "processed"
    assert first["import_id"] != second["import_id"]


def test_migration_matches_models(client, postgres_engine):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.models import Base

    with postgres_engine.connect() as connection:
        context = MigrationContext.configure(connection)
        assert compare_metadata(context, Base.metadata) == []


def test_archived_policy_cannot_be_reactivated_by_import(client):
    client.post("/api/v1/policies", json={"policy_number": "000000001"})
    client.delete("/api/v1/policies/000000001?expected_version=1")
    imported = upload(client)
    endpoint = f"/api/v1/imports/{imported['import_id']}/commit"
    assert client.post(endpoint, json={}).status_code == 409
    assert client.get("/api/v1/policies/000000001").status_code == 404


def test_chunked_upload_cannot_bypass_body_limit_without_database(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        _env_file=None,
        app_env="test",
        max_batch_bytes=100,
        local_storage_dir=tmp_path,
        dev_auth_token="test-development-token",
    )
    app = create_app(settings)
    boundary = b"policy-boundary"
    headers = {
        "Authorization": "Bearer test-development-token",
        "Content-Type": "multipart/form-data; boundary=policy-boundary",
    }
    first = (
        b"--"
        + boundary
        + b'\r\nContent-Disposition: form-data; name="files"; filename="large.pdf"\r\nContent-Type: application/pdf\r\n\r\n'
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        response = test_client.post(
            "/api/v1/imports",
            headers=headers,
            content=iter([first, b"x" * (1024 * 1024 + 200), b"\r\n--" + boundary + b"--\r\n"]),
        )
    assert response.status_code == 413, response.text


def test_deployment_migrations_and_preflight_use_the_configured_database(client, monkeypatch):
    from app import deployment
    from app.config import Settings

    # The integration fixture already selects a unique schema for this connection.
    url = os.environ["MIGRATION_DATABASE_URL"]
    settings = Settings(_env_file=None, database_url=url)
    monkeypatch.setattr(deployment, "get_settings", lambda: settings)
    deployment.apply_migrations()
    deployment.apply_migrations()  # A repeat deploy is a no-op at the current head.
    assert deployment.check_database(settings) == {"database": "ready", "migration_heads": ["0004"]}
