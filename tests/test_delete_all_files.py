from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.file_locks import FILE_OPERATION_LOCK, lock_file_operations
from app.models import UploadedFile
from app.storage import FileStorage, StorageError
from tests.pdf_factory import example
from tests.test_api import upload
from tests.test_delete_all_policies import counts

pytestmark = pytest.mark.integration
ENDPOINT = '/api/v1/maintenance/files'


def body(count):
    return {'confirmation': 'DELETE_ALL_FILES', 'expected_file_count': count}


def test_delete_files_preserves_policies_and_audit_removes_imports_and_shared_pdfs(client, postgres_engine):
    first = upload(client)
    assert client.post(f"/api/v1/imports/{first['import_id']}/commit", json={}).status_code == 200
    duplicate = upload(client)
    assert duplicate['status'] == 'duplicate'
    pending = upload(client, records=[example('000000002')])
    failed = upload(client, content=b'not a PDF')
    assert failed['status'] == 'failed'
    policy = client.get('/api/v1/policies/000000001').json()
    history = client.get('/api/v1/policies/000000001/history').json()['items']
    storage = client.app.state.storage
    with Session(postgres_engine) as session:
        keys = set(session.scalars(select(UploadedFile.storage_path)).all()) - {None}
    assert len(keys) == 2
    result = client.request('DELETE', ENDPOINT, json=body(4))
    assert result.status_code == 200, result.text
    assert result.json() == {'deleted_files': 4, 'cleared_storage_paths': 2,
                             'deleted_imports': 2, 'deleted_import_rows': 2,
                             'detached_policy_metadata': 1, 'detached_policy_changes': 1}
    after = counts(postgres_engine)
    assert after['policies'] == after['policy_metadata'] == after['policy_changes'] == 1
    assert after['uploaded_files'] == after['imports'] == after['import_rows'] == 0
    saved = client.get('/api/v1/policies/000000001').json()
    assert saved == {**policy, 'metadata': {**policy['metadata'], 'last_import_id': None}}
    kept_history = client.get('/api/v1/policies/000000001/history').json()['items']
    assert len(kept_history) == len(history)
    assert kept_history[0]['before'] == history[0]['before']
    assert kept_history[0]['after'] == history[0]['after']
    assert all(not storage._local_path(key).exists() for key in keys)
    assert client.get(f"/api/v1/uploaded-files/{first['id']}/download").status_code == 404
    assert client.get(f"/api/v1/imports/{pending['import_id']}").status_code == 404
    assert client.post(f"/api/v1/imports/{pending['import_id']}/commit", json={}).status_code == 404
    # Deduplication history was cleared, so the same PDF gets a fresh preview.
    fresh = upload(client)
    assert fresh['status'] == 'processed' and fresh['import_id'] != first['import_id']


@pytest.mark.parametrize('payload', [{}, body(-1), body('1'), body(True),
                                     {'confirmation': 'yes', 'expected_file_count': 1},
                                     {**body(1), 'agent_code': 'A'}])
def test_invalid_request_never_deletes(client, payload):
    first = upload(client)
    assert client.request('DELETE', ENDPOINT, json=payload).status_code == 422
    assert client.get(f"/api/v1/uploaded-files/{first['id']}/download").status_code == 200


def test_count_and_authentication_checks_happen_before_storage(client, monkeypatch):
    upload(client)
    calls = []
    monkeypatch.setattr(FileStorage, 'delete_many', lambda *args: calls.append(args))
    assert client.request('DELETE', ENDPOINT, json=body(1), headers={'Authorization': ''}).status_code == 401
    assert client.request('DELETE', ENDPOINT, json=body(1), headers={'Authorization': 'Bearer wrong'}).status_code == 401
    response = client.request('DELETE', ENDPOINT, json=body(0))
    assert response.status_code == 409
    assert response.json()['detail']['current_file_count'] == 1
    assert calls == []


def test_partial_storage_failure_retains_records_and_retry_finishes(client, postgres_engine, monkeypatch):
    upload(client)
    upload(client, records=[example('000000002')])
    before = counts(postgres_engine)
    real_delete = FileStorage.delete_many

    def partial(storage, keys):
        real_delete(storage, keys[:1])
        raise StorageError('simulated storage error')

    monkeypatch.setattr(FileStorage, 'delete_many', partial)
    response = client.request('DELETE', ENDPOINT, json=body(2))
    assert response.status_code == 503
    assert 'retained' in response.json()['detail']
    assert counts(postgres_engine) == before
    monkeypatch.setattr(FileStorage, 'delete_many', real_delete)
    assert client.request('DELETE', ENDPOINT, json=body(2)).status_code == 200
    assert client.request('DELETE', ENDPOINT, json=body(0)).json()['deleted_files'] == 0


def test_foreign_key_failure_does_not_remove_pdfs(client, postgres_engine):
    first = upload(client)
    with postgres_engine.begin() as connection:
        connection.execute(text('CREATE TABLE future_file_reference (id TEXT REFERENCES uploaded_files(id))'))
        connection.execute(text('INSERT INTO future_file_reference VALUES (:id)'), {'id': first['id']})
    try:
        assert client.request('DELETE', ENDPOINT, json=body(1)).status_code == 409
        assert client.get(f"/api/v1/uploaded-files/{first['id']}/download").status_code == 200
    finally:
        with postgres_engine.begin() as connection:
            connection.execute(text('DROP TABLE future_file_reference'))


def test_cleanup_waits_for_file_operations(client, postgres_engine):
    upload(client)
    with Session(postgres_engine) as writer, ThreadPoolExecutor(max_workers=1) as executor:
        lock_file_operations(writer)
        future = executor.submit(client.request, 'DELETE', ENDPOINT, json=body(1))
        try:
            deadline = monotonic() + 5
            waiting = False
            while monotonic() < deadline:
                with postgres_engine.connect() as connection:
                    waiting = connection.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                        "AND objid = CAST((hashtext(:key)::bigint & 4294967295) AS oid))"
                    ), {'key': FILE_OPERATION_LOCK})
                if waiting:
                    break
                sleep(0.01)
            assert waiting and not future.done()
        finally:
            writer.rollback()
        assert future.result(timeout=5).status_code == 200


def test_supabase_delete_batches_and_deduplicates_tracked_paths(monkeypatch):
    calls = []

    def remote(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return httpx.Response(200, json=[], request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, 'request', remote)
    storage = FileStorage(Settings(_env_file=None, file_storage='supabase',
                                  supabase_url='https://example.supabase.co',
                                  supabase_secret_key='sb_secret_test', supabase_storage_bucket='policy-pdfs'))
    keys = [f'{n}/original.pdf' for n in range(205)]
    storage.delete_many(keys + keys)
    assert [len(call[2]['json']['prefixes']) for call in calls] == [100, 100, 5]
    assert all(call[0] == 'DELETE' and call[1].endswith('/object/policy-pdfs') for call in calls)
    assert set(key for call in calls for key in call[2]['json']['prefixes']) == set(keys)
    assert all('Authorization' not in call[2]['headers'] for call in calls)


def test_local_delete_checks_all_paths_before_deleting(tmp_path):
    storage = FileStorage(Settings(_env_file=None, local_storage_dir=tmp_path))
    storage.put('safe/original.pdf', b'pdf')
    with pytest.raises(StorageError):
        storage.delete_many(['safe/original.pdf', '../outside.pdf'])
    assert storage.read('safe/original.pdf') == b'pdf'


def test_cleanup_in_upload_history_gap_cannot_create_orphan_pdf(client, monkeypatch):
    import app.services as services
    from tests.pdf_factory import make_pdf

    original_lock = services.lock_file_operations
    calls = 0

    def gap_lock(session):
        nonlocal calls
        calls += 1
        if calls == 2:
            assert client.request('DELETE', ENDPOINT, json=body(1)).status_code == 200
        original_lock(session)

    monkeypatch.setattr(services, 'lock_file_operations', gap_lock)
    result = client.post('/api/v1/imports', files=[('files', ('sample.pdf', make_pdf([example()]), 'application/pdf'))])
    assert result.status_code == 409
    assert 'upload the PDF again' in result.json()['detail']
    assert client.get('/api/v1/uploaded-files').json()['total'] == 0
    assert not list(client.app.state.storage.settings.local_storage_dir.rglob('*.pdf'))
