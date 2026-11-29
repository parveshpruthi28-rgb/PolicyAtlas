import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_hosted_docs_require_separate_admin_password(path, tmp_path):
    settings = Settings(_env_file=None, auth_mode="supabase", supabase_url="https://example.supabase.co",
                        allowed_user_ids=["approved"], local_storage_dir=tmp_path,
                        api_docs_username="owner", api_docs_password="a-private-docs-password")
    with TestClient(create_app(settings)) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer ordinary-ui-token"}).status_code == 401
        assert client.get(path, auth=("owner", "wrong")).status_code == 401
        assert client.get(path, auth=("other", "a-private-docs-password")).status_code == 401
        assert client.get(path, auth=("owner", "a-private-docs-password")).status_code == 200
        assert client.get('/api/v1/policies', auth=("owner", "a-private-docs-password")).status_code == 401
    settings.api_docs_password = SecretStr("")
    with TestClient(create_app(settings)) as client:
        assert client.get(path).status_code == 404
