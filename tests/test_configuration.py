import time

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app
from app.schemas import PolicyValues
from app.storage import FileStorage, StorageError


def test_production_cannot_fall_back_to_local():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production")


def test_production_requires_encryption_and_distinct_approved_accounts():
    fields = {
        "app_env": "production",
        "database_url": "postgresql+psycopg://owner:password@db.example.test/postgres",
        "auth_mode": "supabase",
        "file_storage": "supabase",
        "supabase_url": "https://example.supabase.co",
        "supabase_service_role_key": "server-only",
        "allowed_user_ids": ["first", "second"],
    }
    with pytest.raises(ValidationError, match="SSL"):
        Settings(_env_file=None, **fields)
    fields["database_url"] += "?sslmode=require"
    assert Settings(_env_file=None, **fields).app_env == "production"
    fields["allowed_user_ids"].append("third")
    assert len(Settings(_env_file=None, **fields).allowed_user_ids) == 3
    fields["allowed_user_ids"].append("third")
    with pytest.raises(ValidationError, match="distinct"):
        Settings(_env_file=None, **fields)


def test_policy_values_never_coerce_numbers_or_null():
    for value in [100, None, True]:
        with pytest.raises(ValidationError):
            PolicyValues(policy_number="001", base_premium=value)


def test_existing_register_owner_must_be_an_approved_account():
    with pytest.raises(ValidationError, match="LEGACY_REGISTER_OWNER_ID"):
        Settings(_env_file=None, allowed_user_ids=["approved"], legacy_register_owner_id="outsider")


def test_storage_rejects_path_traversal(tmp_path):
    storage = FileStorage(Settings(_env_file=None, local_storage_dir=tmp_path))
    with pytest.raises(StorageError, match="key"):
        storage.put("../outside.pdf", b"data")


@pytest.mark.integration
def test_supabase_auth_validation_without_network(postgres_engine):
    secret = "test-jwt-secret-at-least-32-bytes-long"
    settings = Settings(
        _env_file=None,
        auth_mode="supabase",
        allowed_user_ids=["approved"],
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=secret,
    )
    app = create_app(settings, engine=postgres_engine)
    claims = {
        "sub": "approved",
        "exp": int(time.time()) + 300,
        "aud": "authenticated",
        "iss": "https://example.supabase.co/auth/v1",
    }
    # Verify signed tokens and application approval without a live Supabase account.
    from fastapi import Depends

    from app.auth import current_user

    @app.get("/auth-probe")
    def probe(actor: str = Depends(current_user)):
        return {"actor": actor}

    with TestClient(app) as client:

        def check(values):
            token = jwt.encode(values, secret, algorithm="HS256")
            return client.get("/auth-probe", headers={"Authorization": f"Bearer {token}"})

        assert check(claims).json() == {"actor": "approved"}
        assert check({**claims, "sub": "outsider"}).status_code == 403
        assert check({**claims, "exp": 1}).status_code == 401
        assert check({**claims, "aud": "wrong"}).status_code == 401
        assert check({**claims, "iss": "https://attacker.example"}).status_code == 401


def test_storage_remote_errors_do_not_leak_credentials(monkeypatch):
    import httpx

    def request(*args, **kwargs):
        raise httpx.ConnectError("secret credential and URL")

    monkeypatch.setattr(httpx, "request", request)
    settings = Settings(
        _env_file=None,
        file_storage="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="very-secret",
    )
    with pytest.raises(StorageError) as error:
        FileStorage(settings).put("id/original.pdf", b"data")
    assert "secret" not in str(error.value)


def test_storage_uses_private_authenticated_download_route(monkeypatch):
    import httpx

    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return httpx.Response(200, content=b"%PDF-test", request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", request)
    settings = Settings(
        _env_file=None,
        file_storage="supabase",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="server-only",
    )
    storage = FileStorage(settings)
    storage.put("id/original.pdf", b"%PDF-test")
    assert storage.read("id/original.pdf") == b"%PDF-test"
    assert (
        calls[0][1] == "https://example.supabase.co/storage/v1/object/policy-pdfs/id/original.pdf"
    )
    assert (
        calls[1][1]
        == "https://example.supabase.co/storage/v1/object/authenticated/policy-pdfs/id/original.pdf"
    )
    assert calls[1][2]["headers"]["Authorization"] == "Bearer server-only"
