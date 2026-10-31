from contextlib import nullcontext

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.workspaces import WorkspaceAccess, get_workspace


def test_upload_schema_marks_each_array_item_as_a_binary_file():
    application = create_app(Settings(_env_file=None))
    with TestClient(application) as client:
        schema = client.get("/openapi.json").json()
        body = schema["paths"]["/api/v1/imports"]["post"]["requestBody"]
        reference = body["content"]["multipart/form-data"]["schema"]["$ref"]
        body_schema = schema["components"]["schemas"][reference.rsplit("/", 1)[-1]]
        assert body_schema["required"] == ["files"]
        files = body_schema["properties"]["files"]
        assert files["type"] == "array"
        assert files["items"] == {
            "type": "string",
            "format": "binary",
            "contentMediaType": "application/pdf",
        }


def test_multipart_upload_still_receives_multiple_binary_files(monkeypatch):
    application = create_app(Settings(_env_file=None, dev_auth_token="test-upload-token"))
    application.dependency_overrides[get_workspace] = lambda: WorkspaceAccess("test", "Test", "owner")
    monkeypatch.setattr("app.main.WorkspaceSession", lambda **kwargs: nullcontext(object()))
    received = []

    def receive_file(session, settings, storage, **kwargs):
        received.append((kwargs["filename"], kwargs["data"]))
        return {"original_filename": kwargs["filename"], "status": "processed"}

    monkeypatch.setattr("app.main.receive_file", receive_file)
    first = b"%PDF-1.7\n\x00\xff\xfe\x80"
    second = b"%PDF-1.7\n\x81\x82\x83"
    with TestClient(application) as client:
        response = client.post(
            "/api/v1/imports",
            headers={"Authorization": "Bearer test-upload-token"},
            files=[
                ("files", ("first.pdf", first, "application/pdf")),
                ("files", ("second.pdf", second, "application/pdf")),
            ],
        )
    assert response.status_code == 200, response.text
    assert received == [("first.pdf", first), ("second.pdf", second)]
    assert len(response.json()["files"]) == 2
