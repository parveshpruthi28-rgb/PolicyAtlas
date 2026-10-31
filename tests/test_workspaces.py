import time
from concurrent.futures import ThreadPoolExecutor

import jwt
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import DEFAULT_WORKSPACE_ID, Policy, PolicyMetadata, Workspace
from app.register_backup import export_register, restore_register
from app.workspace_session import WorkspaceSession
from tests.pdf_factory import example, make_pdf

pytestmark = pytest.mark.integration


@pytest.fixture
def accounts(client):
    secret = "workspace-test-jwt-secret-at-least-32-bytes"
    client.app.state.settings = client.app.state.settings.model_copy(update={
        "auth_mode": "supabase", "allowed_user_ids": ["alice", "bob"],
        "legacy_register_owner_id": "alice",
        "supabase_url": "https://example.supabase.co", "supabase_jwt_secret": SecretStr(secret),
    })

    def headers(actor, workspace=None):
        token = jwt.encode({"sub": actor, "aud": "authenticated", "exp": int(time.time()) + 300,
                            "iss": "https://example.supabase.co/auth/v1"}, secret, algorithm="HS256")
        result = {"Authorization": f"Bearer {token}"}
        if workspace:
            result["X-Workspace-ID"] = workspace
        return result

    return headers


def workspace(client, accounts, actor):
    response = client.get("/api/v1/workspaces", headers=accounts(actor))
    assert response.status_code == 200, response.text
    return response.json()["items"][0]["id"]


def upload(client, headers):
    result = client.post("/api/v1/imports", headers=headers,
                         files=[("files", ("same.pdf", make_pdf([example()]), "application/pdf"))])
    assert result.status_code == 200, result.text
    return result.json()["files"][0]


def test_login_provisions_stable_private_register_and_preserves_existing(client, accounts):
    # Ownership is explicit and must not depend on allowlist order or who logs in first.
    client.app.state.settings.allowed_user_ids.reverse()
    bob = workspace(client, accounts, "bob")
    alice, bob = [workspace(client, accounts, actor) for actor in ["alice", "bob"]]
    assert alice == DEFAULT_WORKSPACE_ID and alice != bob
    for actor, personal in [("alice", alice), ("bob", bob)]:
        assert workspace(client, accounts, actor) == personal
        items = client.get("/api/v1/workspaces", headers=accounts(actor)).json()["items"]
        assert {item["id"] for item in items} == {personal}
        assert client.get("/api/v1/policies", headers=accounts(actor)).json()["total"] == 0
    client.app.state.settings.allowed_user_ids.append("carol")
    items = client.get("/api/v1/workspaces", headers=accounts("carol")).json()["items"]
    assert len(items) == 1 and items[0]["role"] == "owner"


def test_concurrent_first_requests_create_only_one_personal_workspace(client, accounts, postgres_engine):
    with ThreadPoolExecutor(max_workers=4) as executor:
        ids = list(executor.map(lambda _: workspace(client, accounts, "bob"), range(8)))
    assert len(set(ids)) == 1
    with Session(postgres_engine) as session:
        assert len(session.scalars(select(Workspace)).all()) == 2


def test_identical_policy_numbers_are_independent_and_views_are_scoped(client, accounts):
    for actor, name, agency, premium in [("alice", "Alice policy", "A", "100"), ("bob", "Bob policy", "B", "900")]:
        result = client.post("/api/v1/policies", headers=accounts(actor), json={
            "policy_number": "000001", "policy_holder": name, "agent_code": agency,
            "f_code": "F1", "total_premium": premium, "fup_date": "01/11/2026",
            "commencement_date": "01/04/2026",
        })
        assert result.status_code == 201, result.text
    for actor, name, agency, premium in [("alice", "Alice policy", "A", "100.00"), ("bob", "Bob policy", "B", "900.00")]:
        headers = accounts(actor)
        assert client.get("/api/v1/policies", headers=headers).json()["total"] == 1
        assert client.get("/api/v1/policies/000001", headers=headers).json()["values"]["policy_holder"] == name
        assert client.get("/api/v1/agent-codes", headers=headers).json()["items"] == [agency]
        families = client.get("/api/v1/families", headers=headers).json()
        assert families["total"] == 1 and families["items"][0]["total_premium"] == premium
        assert client.get("/api/v1/due-list?date_from=2026-11-01&date_to=2026-11-30", headers=headers).json()["total"] == 1
        assert client.get("/api/v1/new-business?financial_year=2026", headers=headers).json()["total"] == 1
        assert client.get("/api/v1/fcode-transfers/candidates", headers=headers).json()["total"] == 1
        history = client.get("/api/v1/policies/000001/history", headers=headers).json()["items"]
        assert len(history) == 1 and history[0]["after"]["policy_holder"] == name
    edit = client.patch("/api/v1/policies/000001", headers=accounts("alice"),
                        json={"expected_version": 1, "values": {"mobile": "111"}})
    assert edit.status_code == 200, edit.text
    assert client.get("/api/v1/policies/000001", headers=accounts("bob")).json()["values"]["mobile"] == ""


def test_workspace_header_and_guessed_policy_ids_cannot_cross_accounts(client, accounts):
    alice = workspace(client, accounts, "alice")
    assert client.post("/api/v1/policies", headers=accounts("alice"), json={"policy_number": "ALICE"}).status_code == 201
    assert client.get("/api/v1/policies", headers=accounts("bob", alice)).status_code == 403
    assert client.get("/api/v1/policies", headers=accounts("bob", "invalid")).status_code == 422
    for method, path, body in [
        ("GET", "/policies/ALICE", None), ("GET", "/policies/ALICE/history", None),
        ("PATCH", "/policies/ALICE", {"expected_version": 1, "values": {"mobile": "stolen"}}),
        ("DELETE", "/policies/ALICE?expected_version=1", None),
        ("POST", "/policies/ALICE/restore", {"expected_version": 1}),
    ]:
        assert client.request(method, "/api/v1" + path, headers=accounts("bob"), json=body).status_code == 404
    assert client.get("/api/v1/workspaces", headers=accounts("outsider")).status_code == 403


def test_uploads_deduplication_imports_and_downloads_are_private(client, accounts):
    alice, bob = [upload(client, accounts(actor)) for actor in ["alice", "bob"]]
    assert alice["status"] == bob["status"] == "processed"
    assert alice["import_id"] != bob["import_id"]
    assert upload(client, accounts("bob"))["status"] == "duplicate"
    for actor, own, other in [("alice", alice, bob), ("bob", bob, alice)]:
        headers = accounts(actor)
        assert client.get(f"/api/v1/uploaded-files/{own['id']}/download", headers=headers).content.startswith(b"%PDF-")
        assert client.get(f"/api/v1/uploaded-files/{other['id']}/download", headers=headers).status_code == 404
        assert client.get(f"/api/v1/imports/{other['import_id']}", headers=headers).status_code == 404
        for action in ["commit", "discard"]:
            assert client.post(f"/api/v1/imports/{other['import_id']}/{action}", headers=headers, json={}).status_code == 404
        preview = client.get(f"/api/v1/imports/{own['import_id']}", headers=headers).json()
        assert preview["counts"] == {"new": 1}
        committed = client.post(f"/api/v1/imports/{own['import_id']}/commit", headers=headers, json={})
        assert committed.status_code == 200 and committed.json()["inserted"] == 1


def test_bulk_cleanup_only_affects_active_workspace(client, accounts):
    alice, bob = [upload(client, accounts(actor)) for actor in ["alice", "bob"]]
    for actor, item in [("alice", alice), ("bob", bob)]:
        assert client.post(f"/api/v1/imports/{item['import_id']}/commit", headers=accounts(actor), json={}).status_code == 200
    result = client.request("DELETE", "/api/v1/maintenance/files", headers=accounts("alice"),
                            json={"confirmation": "DELETE_ALL_FILES", "expected_file_count": 1})
    assert result.status_code == 200, result.text
    assert client.get(f"/api/v1/uploaded-files/{bob['id']}/download", headers=accounts("bob")).status_code == 200
    assert client.get(f"/api/v1/imports/{bob['import_id']}", headers=accounts("bob")).status_code == 200
    result = client.request("DELETE", "/api/v1/maintenance/policies", headers=accounts("alice"),
                            json={"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": 1})
    assert result.status_code == 200, result.text
    assert client.get("/api/v1/policies", headers=accounts("alice")).json()["total"] == 0
    assert client.get("/api/v1/policies", headers=accounts("bob")).json()["total"] == 1
    assert client.get("/api/v1/policies/000000001", headers=accounts("bob")).json()["metadata"]["last_import_id"] == bob["import_id"]


def test_explicit_sharing_permissions_and_last_owner_guard(client, accounts):
    alice = workspace(client, accounts, "alice")
    owner, viewer = accounts("alice", alice), accounts("bob", alice)
    assert client.post("/api/v1/workspace-members", headers=owner, json={"user_id": "bob", "role": "viewer"}).status_code == 200
    assert client.post("/api/v1/policies", headers=owner, json={"policy_number": "SHARED"}).status_code == 201
    assert client.get("/api/v1/policies", headers=viewer).json()["total"] == 1
    assert client.get("/api/v1/policies", headers=accounts("bob")).json()["total"] == 0
    for method, path, body in [("POST", "/policies", {"policy_number": "NO"}),
                               ("POST", "/workspace-members", {"user_id": "bob", "role": "owner"}),
                               ("DELETE", "/maintenance/policies", {"confirmation": "DELETE_ALL_POLICIES", "expected_policy_count": 1})]:
        assert client.request(method, "/api/v1" + path, headers=viewer, json=body).status_code == 403
    assert client.post("/api/v1/workspace-members", headers=owner, json={"user_id": "alice", "role": "viewer"}).status_code == 409
    assert client.delete("/api/v1/workspace-members/alice", headers=owner).status_code == 409
    assert client.delete("/api/v1/workspace-members/bob", headers=owner).status_code == 200
    assert client.get("/api/v1/policies", headers=viewer).status_code == 403


def test_invited_user_still_gets_private_workspace_on_first_login(client, accounts):
    alice = workspace(client, accounts, "alice")
    result = client.post("/api/v1/workspace-members", headers=accounts("alice", alice),
                         json={"user_id": "bob", "role": "editor"})
    assert result.status_code == 200
    assert workspace(client, accounts, "bob") != alice


def test_workspace_session_rejects_cross_workspace_writes_and_foreign_keys(client, accounts, postgres_engine):
    alice, bob = [workspace(client, accounts, actor) for actor in ["alice", "bob"]]
    with WorkspaceSession(bind=postgres_engine, workspace_id=alice) as session:
        session.add(Policy(policy_number="BAD", workspace_id=bob))
        with pytest.raises(ValueError, match="different workspace"):
            session.flush()
    client.post("/api/v1/policies", headers=accounts("alice"), json={"policy_number": "ALICE"})
    with Session(postgres_engine) as session:
        session.add(PolicyMetadata(workspace_id=bob, policy_number="ALICE"))
        with pytest.raises(IntegrityError):
            session.flush()


def test_backup_export_and_restore_are_scoped(client, accounts, postgres_engine, tmp_path):
    alice, bob = [workspace(client, accounts, actor) for actor in ["alice", "bob"]]
    for actor in ["alice", "bob"]:
        client.post("/api/v1/policies", headers=accounts(actor), json={"policy_number": actor.upper()})
    archive = tmp_path / "alice.zip"
    manifest = export_register(postgres_engine, archive, workspace_id=alice)
    assert manifest["tables"]["policies"]["rows"] == 1 and manifest["workspace"]["id"] == alice
    created = client.post("/api/v1/workspaces", headers=accounts("alice"), json={"name": "Restored"}).json()
    restore_register(postgres_engine, archive, "RESTORE_EMPTY_REGISTER", workspace_id=created["id"])
    assert client.get("/api/v1/policies", headers=accounts("alice", created["id"])).json()["items"][0]["values"]["policy_number"] == "ALICE"
    assert client.get("/api/v1/policies", headers=accounts("bob", bob)).json()["items"][0]["values"]["policy_number"] == "BOB"
