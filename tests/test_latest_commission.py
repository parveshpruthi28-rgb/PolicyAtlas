from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.models import Import, now
from tests.commission_factory import commission_row, make_commission_pdf
from tests.test_commission_api import commission_upload, commit
from tests.test_workspaces import accounts as accounts

pytestmark = pytest.mark.integration
URL = "/api/v1/commission-imports/latest"


def test_latest_commission_uses_save_time_and_excludes_pending_uploads(client, postgres_engine):
    assert client.get(URL).json()["file"] is None
    first = commission_upload(client, name="first.pdf")
    assert client.get(URL).json()["file"] is None
    assert commit(client, first).status_code == 200
    second = commission_upload(client, [commission_row(cbo="OTHER")], name="second.pdf")
    assert client.get(URL).json()["file"]["original_filename"] == "first.pdf"
    assert commit(client, second).status_code == 200
    assert client.get(URL).json()["file"]["original_filename"] == "second.pdf"
    with Session(postgres_engine) as session:
        session.get(Import, first["import_id"]).committed_at = now() + timedelta(minutes=1)
        session.commit()
    latest = client.get(URL).json()
    assert latest["file"]["original_filename"] == "first.pdf"
    assert latest["file"]["import_status"] == "committed"
    assert latest["row_count"] == 1 and latest["committed_at"]
    commission_upload(client, [commission_row(cbo="PENDING")], name="pending.pdf")
    assert client.get(URL).json()["file"]["original_filename"] == "first.pdf"


def test_latest_commission_is_private_and_requires_login(client, accounts):
    headers = accounts("alice")
    uploaded = client.post("/api/v1/commission-imports", headers=headers, files=[
        ("files", ("alice-commission.pdf", make_commission_pdf([commission_row()]), "application/pdf")),
    ]).json()["files"][0]
    assert client.post(f"/api/v1/imports/{uploaded['import_id']}/commit", headers=headers, json={"decisions": []}).status_code == 200
    assert client.get(URL, headers=headers).json()["file"]["original_filename"] == "alice-commission.pdf"
    assert client.get(URL, headers=accounts("bob")).json()["file"] is None
    assert client.get(URL, headers={"Authorization": ""}).status_code == 401
