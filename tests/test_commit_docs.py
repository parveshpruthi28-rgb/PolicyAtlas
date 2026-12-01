from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import get_session
from app.main import create_app
from app.schemas import CommitRequest
from app.services import commit_import


def test_commit_docs_default_to_empty_decisions_and_document_result():
    application = create_app(Settings(_env_file=None))
    with TestClient(application) as client:
        schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/api/v1/imports/{import_id}/commit"]["post"]
    example = operation["requestBody"]["content"]["application/json"]["examples"]
    assert example["save_new_policies"]["value"] == {"decisions": []}
    assert schema["components"]["schemas"]["CommitRequest"]["examples"] == [{"decisions": []}]
    result = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert result["$ref"] == "#/components/schemas/CommitResult"
    assert {"id", "status", "inserted", "updated", "unchanged", "skipped"} == set(
        schema["components"]["schemas"]["CommitResult"]["required"]
    )


@pytest.mark.parametrize("body", [{}, {"decisions": []}])
def test_empty_commit_requests_reach_service_without_placeholder_decisions(monkeypatch, body):
    application = create_app(Settings(_env_file=None, dev_auth_token="test-commit-token"))
    application.dependency_overrides[get_session] = lambda: object()
    result = {
        "id": "test-import",
        "status": "committed",
        "inserted": 1,
        "updated": 0,
        "unchanged": 0,
        "skipped": 0,
    }
    received = []

    def commit(session, import_id, request, actor):
        received.append((import_id, request.decisions))
        return result

    monkeypatch.setattr("app.main.commit_import", commit)
    with TestClient(application) as client:
        response = client.post(
            "/api/v1/imports/test-import/commit",
            json=body,
            headers={"Authorization": "Bearer test-commit-token"},
        )
    assert response.status_code == 200, response.text
    assert response.json() == result
    assert received == [("test-import", [])]


def test_foreign_row_decisions_remain_rejected_with_actionable_message():
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [None, SimpleNamespace(id="import-a", status="preview", document_type="nb_statement", row_count=1), None]
    session.scalars.return_value.all.return_value = [SimpleNamespace(id="row-in-import-a")]
    with pytest.raises(HTTPException) as error:
        commit_import(
            session, "import-a", CommitRequest(decisions=[{"row_id": "row-in-import-b"}]), "actor"
        )
    assert error.value.status_code == 422
    assert '{"decisions": []}' in error.value.detail
    session.commit.assert_not_called()
