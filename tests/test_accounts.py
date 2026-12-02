from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Membership, UserProfile, Workspace
from tests.test_workspaces import accounts as accounts

pytestmark = pytest.mark.integration


@pytest.fixture
def verified_users(monkeypatch):
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        import jwt
        actor = jwt.decode(kwargs["headers"]["Authorization"].split()[1], options={"verify_signature": False})["sub"]
        return httpx.Response(200, json={
            "id": actor, "email": f"{actor}@example.test", "email_confirmed_at": "2026-12-01T00:00:00Z",
            "user_metadata": {"full_name": f"{actor.title()} Sample", "status": "active", "is_admin": True},
        }, request=httpx.Request("GET", url))

    monkeypatch.setattr("app.accounts.httpx.get", get)
    return calls


def signup(client, accounts, actor="applicant"):
    # Settings normally wraps this in SecretStr; preserve that behavior in fixtures.
    from pydantic import SecretStr
    client.app.state.settings.supabase_publishable_key = SecretStr("test-public-key")
    response = client.get("/api/v1/account", headers=accounts(actor))
    assert response.status_code == 200, response.text
    return response.json()


def decision(client, accounts, profile, status="active", admin="alice"):
    return client.patch(f"/api/v1/admin/users/{profile['id']}/access", headers=accounts(admin),
                        json={"status": status, "expected_version": profile["version"]})


def test_verified_signup_is_pending_cannot_self_approve_or_access_register(client, accounts, verified_users, postgres_engine):
    profile = signup(client, accounts)
    assert profile["email"] == "applicant@example.test"
    assert profile["full_name"] == "Applicant Sample"
    assert profile["status"] == "pending" and not profile["is_admin"]
    for path in ["/api/v1/workspaces", "/api/v1/policies", "/api/v1/uploaded-files", "/api/v1/admin/users"]:
        assert client.get(path, headers=accounts("applicant")).status_code == 403
    assert client.post("/api/v1/policies", headers=accounts("applicant"), json={"policy_number": "NO"}).status_code == 403
    assert decision(client, accounts, profile, admin="applicant").status_code == 403
    assert client.patch("/api/v1/account", headers=accounts("applicant"), json={
        "full_name": "Applicant", "expected_version": profile["version"], "status": "active", "is_admin": True,
    }).status_code == 422
    with Session(postgres_engine) as session:
        assert session.scalar(select(func.count()).select_from(Membership).where(Membership.user_id == "applicant")) == 0
    assert len(verified_users) == 1


def test_admin_approves_without_environment_edit_and_new_register_is_private(client, accounts, verified_users):
    profile = signup(client, accounts)
    assert client.get("/api/v1/account", headers=accounts("alice")).json()["is_admin"] is True
    assert client.get("/api/v1/account", headers=accounts("bob")).json()["is_admin"] is False
    listed = client.get("/api/v1/admin/users?status=pending", headers=accounts("alice")).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == "applicant"
    assert decision(client, accounts, profile, admin="bob").status_code == 403
    approved = decision(client, accounts, profile)
    assert approved.status_code == 200
    assert approved.json()["status"] == "active" and approved.json()["reviewed_by"] == "alice"
    assert "applicant" not in client.app.state.settings.allowed_user_ids
    assert client.post("/api/v1/policies", headers=accounts("alice"), json={"policy_number": "PRIVATE"}).status_code == 201
    first = client.get("/api/v1/workspaces", headers=accounts("applicant")).json()["items"][0]
    assert client.get("/api/v1/policies", headers=accounts("applicant")).json()["total"] == 0
    assert client.get("/api/v1/workspaces", headers=accounts("applicant")).json()["items"][0] == first
    assert client.get("/api/v1/admin/users", headers=accounts("applicant")).status_code == 403


@pytest.mark.parametrize("status", ["rejected", "disabled"])
def test_rejected_or_disabled_accounts_cannot_enter_and_can_be_approved_later(client, accounts, verified_users, status):
    profile = signup(client, accounts)
    changed = decision(client, accounts, profile, status)
    assert changed.status_code == 200
    assert client.get("/api/v1/account", headers=accounts("applicant")).json()["status"] == status
    assert client.get("/api/v1/policies", headers=accounts("applicant")).status_code == 403
    assert decision(client, accounts, changed.json()).status_code == 200
    assert client.get("/api/v1/policies", headers=accounts("applicant")).status_code == 200


def test_disable_blocks_existing_sessions_even_for_bootstrap_user_and_admin_cannot_disable_self(client, accounts):
    profile = client.get("/api/v1/account", headers=accounts("bob")).json()
    assert decision(client, accounts, profile, "disabled").status_code == 200
    assert client.get("/api/v1/policies", headers=accounts("bob")).status_code == 403
    admin = client.get("/api/v1/account", headers=accounts("alice")).json()
    assert decision(client, accounts, admin, "disabled").status_code == 409


def test_profile_update_preserves_access_and_rejects_stale_decisions_invalid_dates(client, accounts, verified_users):
    profile = signup(client, accounts)
    body = {"full_name": "  Updated Applicant  ", "mobile": "0001234567", "agency_name": "Sample Agency",
            "date_of_birth": "1990-01-02", "expected_version": profile["version"]}
    updated = client.patch("/api/v1/account", headers=accounts("applicant"), json=body)
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Updated Applicant"
    assert updated.json()["mobile"] == "0001234567"
    assert updated.json()["date_of_birth"] == "1990-01-02"
    assert updated.json()["status"] == "pending"
    assert client.patch("/api/v1/account", headers=accounts("applicant"), json=body).status_code == 409
    assert decision(client, accounts, profile).status_code == 409
    assert decision(client, accounts, updated.json()).status_code == 200
    for changes in [{"date_of_birth": "2999-01-01"}, {"date_of_birth": "2026-09-31"}, {"full_name": " \t"}, {"email": "spoof@example.test"}, {"reviewed_by": "alice"}]:
        assert client.patch("/api/v1/account", headers=accounts("applicant"), json={**body, **changes}).status_code == 422


@pytest.mark.parametrize("response", [
    {"id": "applicant", "email": "test@example.test", "user_metadata": {"email_verified": True}},
    {"id": "different", "email": "test@example.test", "email_confirmed_at": "2026-12-01"},
])
def test_confirmation_and_identity_are_checked_with_supabase(client, accounts, monkeypatch, response):
    monkeypatch.setattr("app.accounts.httpx.get", lambda url, **kwargs: httpx.Response(200, json=response, request=httpx.Request("GET", url)))
    from pydantic import SecretStr
    client.app.state.settings.supabase_publishable_key = SecretStr("test-public-key")
    assert client.get("/api/v1/account", headers=accounts("applicant")).status_code == 403
    assert client.get("/api/v1/admin/users?status=pending", headers=accounts("alice")).json()["total"] == 0


def test_concurrent_registration_creates_one_pending_profile_and_no_workspace(client, accounts, verified_users, postgres_engine):
    from pydantic import SecretStr
    client.app.state.settings.supabase_publishable_key = SecretStr("test-public-key")
    with ThreadPoolExecutor(max_workers=4) as executor:
        profiles = list(executor.map(lambda _: client.get("/api/v1/account", headers=accounts("applicant")).json(), range(8)))
    assert all(p["status"] == "pending" and p["version"] == 1 for p in profiles)
    with Session(postgres_engine) as session:
        assert session.scalar(select(func.count()).select_from(UserProfile)) == 1
        assert session.scalar(select(func.count()).select_from(Workspace)) == 1


def test_explicit_admin_list_overrides_legacy_owner(client, accounts):
    client.app.state.settings.account_admin_user_ids = ["bob"]
    assert client.get("/api/v1/admin/users", headers=accounts("alice")).status_code == 403
    assert client.get("/api/v1/admin/users", headers=accounts("bob")).status_code == 200
