from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app.models import (
    DEFAULT_WORKSPACE_ID,
    Import,
    ImportRow,
    Policy,
    PolicyChange,
    PolicyMetadata,
    UploadedFile,
    Workspace,
)
from app.services import POLICY_WRITE_LOCK, lock_policy
from tests.pdf_factory import example
from tests.test_api import upload

pytestmark = pytest.mark.integration
ENDPOINT = "/api/v1/maintenance/policies"


def delete_body(count):
    return {"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": count}


def counts(engine):
    with Session(engine) as session:
        return {
            model.__tablename__: session.scalar(select(func.count()).select_from(model))
            for model in (Policy, PolicyMetadata, PolicyChange, UploadedFile, Import, ImportRow)
        }


def test_delete_all_removes_active_archived_and_dependents_retains_files(client, postgres_engine):
    uploaded = upload(client)
    assert client.post(f"/api/v1/imports/{uploaded['import_id']}/commit", json={}).status_code == 200
    assert client.post("/api/v1/policies", json={"policy_number": "ARCHIVED"}).status_code == 201
    assert client.delete("/api/v1/policies/ARCHIVED?expected_version=1").status_code == 200
    # Preserve a pending import too, not just the committed source.
    pending = upload(client, records=[example("000000002")], name="pending.pdf")
    assert pending["status"] == "processed"
    before = counts(postgres_engine)
    assert before["policies"] == 2
    result = client.request("DELETE", ENDPOINT, json=delete_body(2))
    assert result.status_code == 200, result.text
    assert result.json() == {
        "deleted_policies": before["policies"],
        "deleted_metadata": before["policy_metadata"],
        "deleted_changes": before["policy_changes"],
    }
    after = counts(postgres_engine)
    assert after["policies"] == after["policy_metadata"] == after["policy_changes"] == 0
    for name in ("uploaded_files", "imports", "import_rows"):
        assert after[name] == before[name]
    assert client.get("/api/v1/policies?include_archived=true").json()["total"] == 0
    assert client.get(f"/api/v1/uploaded-files/{uploaded['id']}/download").content.startswith(b"%PDF-")
    assert client.get(f"/api/v1/imports/{pending['import_id']}").status_code == 200
    assert client.post(f"/api/v1/imports/{pending['import_id']}/commit", json={}).status_code == 200
    assert client.get("/api/v1/policies/000000002").json()["fc_code"] == "FC00001"
    assert client.post("/api/v1/policies", json={"policy_number": "000000001"}).json()["fc_code"] == "FC00002"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"expected_policy_count": 1},
        {"confirmation": "DELETE_ALL_POLICIES"},
        {"confirmation": "yes", "expected_policy_count": 1},
        delete_body(-1),
        delete_body("1"),
        delete_body(True),
        {**delete_body(1), "other_table": "uploaded_files"},
    ],
)
def test_invalid_delete_request_does_not_change_data(client, postgres_engine, body):
    client.post("/api/v1/policies", json={"policy_number": "KEEP"})
    before = counts(postgres_engine)
    assert client.request("DELETE", ENDPOINT, json=body).status_code == 422
    assert counts(postgres_engine) == before


def test_delete_requires_auth_and_current_total(client, postgres_engine):
    client.post("/api/v1/policies", json={"policy_number": "KEEP"})
    before = counts(postgres_engine)
    assert client.request(
        "DELETE", ENDPOINT, json=delete_body(1), headers={"Authorization": ""}
    ).status_code == 401
    assert client.request(
        "DELETE", ENDPOINT, json=delete_body(1), headers={"Authorization": "Bearer wrong"}
    ).status_code == 401
    response = client.request("DELETE", ENDPOINT, json=delete_body(0))
    assert response.status_code == 409
    assert response.json()["detail"]["current_policy_count"] == 1
    assert counts(postgres_engine) == before


def test_empty_table_can_be_cleared_without_error(client, postgres_engine):
    with postgres_engine.begin() as connection:
        connection.execute(text("UPDATE workspaces SET last_fc_number = 700 WHERE id = :id"), {"id": DEFAULT_WORKSPACE_ID})
    for _ in range(2):
        response = client.request("DELETE", ENDPOINT, json=delete_body(0))
        assert response.status_code == 200
        assert response.json() == {
            "deleted_policies": 0, "deleted_metadata": 0, "deleted_changes": 0
        }
    assert client.post("/api/v1/policies", json={"policy_number": "FIRST"}).json()["fc_code"] == "FC00001"


def test_failed_counter_reset_rolls_back_deletion_and_counter(client, postgres_engine):
    assert client.post("/api/v1/policies", json={"policy_number": "KEEP"}).status_code == 201
    with postgres_engine.begin() as connection:
        connection.execute(text("UPDATE workspaces SET last_fc_number = 700 WHERE id = :id"), {"id": DEFAULT_WORKSPACE_ID})
    before = counts(postgres_engine)

    def fail_after_reset(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE workspaces SET last_fc_number="):
            raise RuntimeError("injected failure after counter reset")

    event.listen(postgres_engine, "after_cursor_execute", fail_after_reset)
    try:
        assert client.request("DELETE", ENDPOINT, json=delete_body(1)).status_code == 500
    finally:
        event.remove(postgres_engine, "after_cursor_execute", fail_after_reset)
    assert counts(postgres_engine) == before
    with postgres_engine.connect() as connection:
        assert connection.scalar(select(Workspace.last_fc_number).where(Workspace.id == DEFAULT_WORKSPACE_ID)) == 700
    assert client.post("/api/v1/policies", json={"policy_number": "NEXT"}).json()["fc_code"] == "FC00701"


def test_future_policy_reference_rolls_back_every_deletion(client, postgres_engine):
    client.post("/api/v1/policies", json={"policy_number": "KEEP"})
    before = counts(postgres_engine)
    with postgres_engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE future_policy_reference (workspace_id VARCHAR(36), policy_number TEXT, "
            "FOREIGN KEY (workspace_id, policy_number) REFERENCES policies(workspace_id, policy_number))"
        ))
        connection.execute(text("INSERT INTO future_policy_reference VALUES ('00000000-0000-0000-0000-000000000001', 'KEEP')"))
    try:
        result = client.request("DELETE", ENDPOINT, json=delete_body(1))
        assert result.status_code == 409
        assert counts(postgres_engine) == before
    finally:
        with postgres_engine.begin() as connection:
            connection.execute(text("DROP TABLE future_policy_reference"))


def test_clear_waits_for_in_flight_policy_writes(client, postgres_engine):
    client.post("/api/v1/policies", json={"policy_number": "KEEP"})
    with Session(postgres_engine) as writer, ThreadPoolExecutor(max_workers=1) as executor:
        lock_policy(writer, "KEEP")
        future = executor.submit(client.request, "DELETE", ENDPOINT, json=delete_body(1))
        try:
            deadline = monotonic() + 5
            waiting = False
            while monotonic() < deadline:
                with postgres_engine.connect() as connection:
                    waiting = connection.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' "
                        "AND NOT granted AND objid = "
                        "CAST((hashtext(:key)::bigint & 4294967295) AS oid))"
                    ), {"key": POLICY_WRITE_LOCK})
                if waiting:
                    break
                sleep(0.01)
            assert waiting, "Clear must wait for the writer's shared policy lock"
            assert not future.done()
        finally:
            writer.rollback()
        assert future.result(timeout=5).status_code == 200
    assert counts(postgres_engine)["policies"] == 0
