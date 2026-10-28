import json
import stat
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("google_auth_oauthlib")
from google.oauth2.credentials import Credentials  # noqa: E402
from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: E402

from app.register_backup import DRIVE_SCOPE, BackupError  # noqa: E402
from scripts.setup_backup_drive import private_write, setup_drive  # noqa: E402


@pytest.fixture
def oauth(monkeypatch):
    credentials = SimpleNamespace(
        refresh_token="test-refresh",
        token="test-access",
        valid=True,
        client_id="test-client",
        to_json=lambda: json.dumps({"refresh_token": "test-refresh"}),
    )
    calls = []

    def flow(client, scopes):
        assert scopes == [DRIVE_SCOPE]

        def run_local_server(**kwargs):
            calls.append(kwargs)
            return credentials

        return SimpleNamespace(run_local_server=run_local_server)

    monkeypatch.setattr(InstalledAppFlow, "from_client_config", flow)
    monkeypatch.setattr(
        Credentials, "from_authorized_user_file", lambda *args, **kwargs: credentials
    )
    return {"installed": {"client_id": "test-client"}}, credentials, calls


def response(payload):
    return httpx.Response(
        200, json=payload, request=httpx.Request("GET", "https://www.googleapis.com")
    )


def test_private_write_is_private_and_atomic_when_replacing(tmp_path):
    path = tmp_path / "secret.json"
    private_write(path, "first")
    private_write(path, "second")
    assert path.read_text() == "second"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [path]


def test_setup_saves_authorization_before_folder_request_and_resumes(oauth, tmp_path, monkeypatch):
    client, credentials, calls = oauth
    root = tmp_path / "secrets"

    def interrupted(*args, **kwargs):
        assert (root / "drive-token.json").exists()
        raise httpx.ConnectError("simulated interruption")

    monkeypatch.setattr(httpx, "get", interrupted)
    with pytest.raises(httpx.ConnectError):
        setup_drive(client, root)
    assert len(calls) == 1
    assert calls[0]["access_type"] == "offline"
    assert calls[0]["prompt"] == "consent"
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE((root / "drive-token.json").stat().st_mode) == 0o600
    monkeypatch.setattr(httpx, "get", lambda *args, **kwargs: response({"files": []}))

    def create_folder(url, **kwargs):
        assert kwargs["json"]["mimeType"] == "application/vnd.google-apps.folder"
        assert "permissions" not in kwargs["json"]
        return response({"id": "test-folder"})

    monkeypatch.setattr(httpx, "post", create_folder)
    assert setup_drive(client, root) == "test-folder"
    assert (root / "drive-folder-id.txt").read_text() == "test-folder"
    assert len(calls) == 1  # Resume uses the saved token rather than another consent flow.


def test_reauthorize_keeps_existing_folder_and_recovers_interrupted_folder_save(
    oauth, tmp_path, monkeypatch
):
    client, _, calls = oauth
    root = tmp_path / "secrets"
    monkeypatch.setattr(
        httpx, "get", lambda *args, **kwargs: response({"files": [{"id": "existing-folder"}]})
    )
    monkeypatch.setattr(
        httpx, "post", lambda *args, **kwargs: pytest.fail("Folder should be reused")
    )
    assert setup_drive(client, root) == "existing-folder"
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *args, **kwargs: response(
            {"mimeType": "application/vnd.google-apps.folder", "trashed": False}
        ),
    )
    assert setup_drive(client, root, reauthorize=True) == "existing-folder"
    assert len(calls) == 2


def test_setup_rejects_wrong_client_type_before_authorizing(oauth, tmp_path):
    with pytest.raises(BackupError, match="Desktop"):
        setup_drive({"web": {}}, tmp_path)
    assert oauth[2] == []
