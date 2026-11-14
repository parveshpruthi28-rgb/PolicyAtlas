from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import ValidationError

from app import deployment
from app.config import Settings, get_settings
from app.storage import FileStorage, StorageError


def production(**overrides):
    values = {
        "app_env": "production",
        "database_url": "postgresql://owner:private@db.example.test/postgres?sslmode=require",
        "auth_mode": "supabase",
        "file_storage": "supabase",
        "supabase_url": "https://project.supabase.co",
        "supabase_secret_key": "sb_secret_test-only",
        "allowed_user_ids": ["user-one", "user-two"],
        "cors_origins": [],
    }
    return Settings(_env_file=None, **{**values, **overrides})


def test_copying_supabase_postgres_uri_uses_psycopg_without_changing_password():
    settings = production(
        database_url="postgres://postgres.project:p%40ss@pooler.supabase.com:5432/postgres?sslmode=require"
    )
    assert (
        settings.database_url.get_secret_value()
        == "postgresql+psycopg://postgres.project:p%40ss@pooler.supabase.com:5432/postgres?sslmode=require"
    )


def test_new_secret_key_sent_as_apikey_not_jwt(monkeypatch):
    calls = []

    def request(method, url, **kwargs):
        calls.append(kwargs)
        return httpx.Response(200, content=b"pdf", request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", request)
    storage = FileStorage(production())
    storage.put("file/original.pdf", b"pdf")
    assert storage.read("file/original.pdf") == b"pdf"
    assert calls[0]["headers"]["apikey"] == "sb_secret_test-only"
    assert "Authorization" not in calls[0]["headers"]


def test_publishable_key_cannot_be_used_for_private_storage():
    with pytest.raises(ValidationError, match="publishable"):
        production(supabase_secret_key="sb_publishable_wrong-key")


@pytest.mark.parametrize(
    "status,payload,expected",
    [
        (400, {"error": "InvalidMimeType"}, "does not allow this file type"),
        (400, {"statusCode": "415"}, "does not allow this file type"),
        (400, {"message": "mime type application/test is not supported"}, "does not allow this file type"),
        (401, {}, "authorization failed"),
        (400, {"statusCode": "403"}, "authorization failed"),
        (404, {"code": "NoSuchBucket"}, "bucket is missing"),
        (413, {}, "file size"),
        (503, {}, "HTTP 503"),
        (500, ["unexpected response"], "HTTP 500"),
    ],
)
def test_private_storage_errors_are_actionable_without_exposing_provider_details(
    monkeypatch, status, payload, expected,
):
    if isinstance(payload, dict):
        payload = {**payload, "private_detail": "credential-do-not-expose"}
    monkeypatch.setattr(
        httpx, "request",
        lambda method, url, **kwargs: httpx.Response(
            status, json=payload, request=httpx.Request(method, url),
        ),
    )
    with pytest.raises(StorageError, match=expected) as error:
        FileStorage(production()).put("private-workspace/original.xlsx", b"zip")
    assert "credential-do-not-expose" not in str(error.value)
    assert "project.supabase.co" not in str(error.value)
    assert "sb_secret" not in str(error.value)
    assert "private-workspace" not in str(error.value)


def test_private_storage_connection_error_is_safe(monkeypatch):
    def request(method, url, **kwargs):
        raise httpx.ConnectError("credential-do-not-expose", request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", request)
    with pytest.raises(StorageError, match="Cannot connect") as error:
        FileStorage(production()).put("file/original.pdf", b"pdf")
    assert "credential-do-not-expose" not in str(error.value)


def test_transaction_pooler_is_rejected():
    with pytest.raises(ValidationError, match="session pooler"):
        production(
            database_url="postgres://owner:password@aws-0-region.pooler.supabase.com:6543/postgres?sslmode=require"
        )


def test_private_bucket_setup_creates_only_a_private_pdf_bucket(monkeypatch):
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, kwargs))
        payload = (
            {"statusCode": "404"} if len(calls) == 1 else {"id": "policy-pdfs", "public": False}
        )
        status = 404 if len(calls) == 1 else 200
        return httpx.Response(status, json=payload, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", request)
    assert FileStorage(production()).ensure_private_bucket(create=True)["private"]
    assert [method for method, _ in calls] == ["GET", "POST", "GET"]
    assert calls[1][1]["json"]["public"] is False
    assert calls[1][1]["json"]["allowed_mime_types"] == ["application/pdf", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"]


def test_read_only_check_never_creates_missing_bucket(monkeypatch):
    calls = []

    def request(method, url, **kwargs):
        calls.append(method)
        return httpx.Response(400, json={"statusCode": "404"}, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", request)
    with pytest.raises(StorageError):
        FileStorage(production()).ensure_private_bucket()
    assert calls == ["GET"]


@pytest.mark.parametrize(
    "payload",
    [
        {"public": True},
        {"public": False, "file_size_limit": 100},
        {"public": False, "allowed_mime_types": ["image/png"]},
    ],
)
def test_incompatible_bucket_is_refused(monkeypatch, payload):
    monkeypatch.setattr(
        httpx,
        "request",
        lambda method, url, **kw: httpx.Response(
            200, json=payload, request=httpx.Request(method, url)
        ),
    )
    with pytest.raises(StorageError):
        FileStorage(production()).ensure_private_bucket()


def test_selected_env_file_does_not_change_local_configuration(monkeypatch, tmp_path):
    env_file = tmp_path / ".env.production"
    env_file.write_text("APP_ENV=local\nDEV_AUTH_TOKEN=selected-token\n")
    monkeypatch.setenv("POLICYATLAS_ENV_FILE", str(env_file))
    get_settings.cache_clear()
    try:
        assert get_settings().dev_auth_token.get_secret_value() == "selected-token"
    finally:
        get_settings.cache_clear()


def test_local_environment_cannot_be_served_as_production(monkeypatch, capsys):
    monkeypatch.setattr(deployment, "get_settings", lambda: Settings(_env_file=None))
    assert deployment.main(["serve"]) == 1
    assert "APP_ENV=production" in capsys.readouterr().err


def test_startup_runs_checks_and_migrations_before_server(monkeypatch):
    settings = production()
    monkeypatch.setattr(deployment, "production_settings", lambda: settings)
    calls = []
    monkeypatch.setattr(
        FileStorage, "ensure_private_bucket", lambda *a, **k: calls.append("storage")
    )
    monkeypatch.setattr(deployment, "check_auth_users", lambda s: calls.append("users"))
    monkeypatch.setattr(deployment, "apply_migrations", lambda: calls.append("migrations"))
    monkeypatch.setattr(deployment, "check_database", lambda s: calls.append("database"))
    monkeypatch.setenv("PORT", "12345")

    def execute(executable, args):
        calls.append("serve")
        assert args[-2:] == ["--port", "12345"]
        assert "--reload" not in args

    monkeypatch.setattr(deployment.os, "execv", execute)
    assert deployment.main(["serve"]) == 0
    assert calls == ["storage", "users", "migrations", "database", "serve"]


def test_migration_failure_does_not_bind_public_server_or_leak_password(monkeypatch, capsys):
    from sqlalchemy.exc import OperationalError

    monkeypatch.setattr(deployment, "production_settings", production)
    monkeypatch.setattr(FileStorage, "ensure_private_bucket", lambda *a, **k: None)
    monkeypatch.setattr(deployment, "check_auth_users", lambda s: None)

    def fail():
        raise OperationalError("sensitive-sql", {}, Exception("private-password"))

    monkeypatch.setattr(deployment, "apply_migrations", fail)
    execute = MagicMock()
    monkeypatch.setattr(deployment.os, "execv", execute)
    assert deployment.main(["serve"]) == 1
    assert "private-password" not in capsys.readouterr().err
    execute.assert_not_called()


def test_login_prints_only_approved_user_token(monkeypatch, capsys):
    settings = production(supabase_publishable_key="sb_publishable_test-only")
    monkeypatch.setattr(deployment.getpass, "getpass", lambda _: "user-password")

    def post(url, **kwargs):
        assert kwargs["headers"]["apikey"] == "sb_publishable_test-only"
        assert "Authorization" not in kwargs["headers"]
        return httpx.Response(
            200,
            json={"user": {"id": "user-one"}, "access_token": "user-jwt"},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "post", post)
    deployment.login(settings, "father@example.test")
    output = capsys.readouterr().out
    assert "user-jwt" in output
    assert "user-password" not in output
    assert "sb_secret_" not in output


def test_setup_adds_xlsx_mime_to_existing_private_pdf_bucket(monkeypatch):
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, kwargs))
        return httpx.Response(200, json={'public': False, 'allowed_mime_types': ['application/pdf']}, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, 'request', request)
    FileStorage(production()).ensure_private_bucket(create=True)
    assert [method for method, _ in calls] == ['GET', 'PUT']
    assert calls[1][1]['json'] == {'public': False, 'allowed_mime_types': ['application/pdf', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet']}


def test_xlsx_storage_uses_spreadsheet_mime(monkeypatch):
    calls = []

    def request(method, url, **kwargs):
        calls.append(kwargs)
        return httpx.Response(200, content=b'zip', request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, 'request', request)
    FileStorage(production()).put('workspace/original.xlsx', b'zip')
    assert calls[0]['headers']['Content-Type'] == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
