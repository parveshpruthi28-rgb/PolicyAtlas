import time
from threading import Event

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app import import_jobs
from app.import_jobs import ImportSaveWorker
from app.models import ImportSaveJob
from tests.pdf_factory import example
from tests.test_commission_api import apply, commission_upload, preview
from tests.test_workspaces import accounts as accounts
from tests.test_xlsx import upload
from tests.xlsx_factory import make_xlsx, record

pytestmark = pytest.mark.integration


def wait_for_job(client, file, status="succeeded", headers=None):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/imports/{file['import_id']}/save", headers=headers or {})
        assert response.status_code == 200
        job = response.json()
        if job and job['status'] not in {'queued', 'running'}:
            assert job['status'] == status, job
            return job
        time.sleep(0.02)
    pytest.fail('Background import did not finish')


@pytest.mark.parametrize(("saved", "expected"), [
    ("27/08/2026", "28/09/2026"),
    ("28/08/2026", "28/08/2026"),
    ("29/08/2026", "29/08/2026"),
])
def test_background_commission_save_compares_saved_fup_to_source_due(client, saved, expected):
    assert client.post("/api/v1/policies", json=example(mode="M", fup_date=saved)).status_code == 201
    file = commission_upload(client)
    row = preview(client, file)["rows"][0]
    response = client.post(f"/api/v1/imports/{file['import_id']}/save", json={"decisions": [apply(row)]})
    assert response.status_code == 202
    job = wait_for_job(client, file)
    assert job["result"]["updated"] == 1
    policy = client.get("/api/v1/policies/000000001").json()
    assert policy["values"]["fup_date"] == expected
    assert policy["values"]["base_premium"] == "002283.00"


def test_progress_visible_before_atomic_commit_and_repeated_click_does_not_duplicate(client, monkeypatch, postgres_engine):
    file = upload(client, make_xlsx([record(f'{i:09d}') for i in range(300)]))
    reached, resume = Event(), Event()
    original = import_jobs.commit_import

    def delayed(*args, **kwargs):
        report = kwargs['progress']

        def progress(phase, processed, total):
            report(phase, processed, total)
            if phase == 'saving' and processed == 100:
                reached.set()
                assert resume.wait(10)

        return original(*args, **{**kwargs, 'progress': progress})

    monkeypatch.setattr(import_jobs, 'commit_import', delayed)
    try:
        response = client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []})
        assert response.status_code == 202
        assert reached.wait(5)
        job = client.get(f"/api/v1/imports/{file['import_id']}/save").json()
        assert job['status'] == 'running' and job['phase'] == 'saving'
        assert job['percent'] == 33 and job['processed_rows'] == 100 and job['total_rows'] == 300
        assert client.get('/api/v1/policies').json()['total'] == 0
        # These requests must return while the worker is still paused.
        repeated = client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []})
        assert repeated.status_code == 202 and repeated.json()['id'] == job['id']
        assert client.post(f"/api/v1/imports/{file['import_id']}/discard").status_code == 409
        assert client.post(f"/api/v1/imports/{file['import_id']}/commit", json={'decisions': []}).status_code == 409
        # A second process cannot claim the same job.
        ImportSaveWorker(postgres_engine).run_job('00000000-0000-0000-0000-000000000001', job['id'])
    finally:
        resume.set()
    finished = wait_for_job(client, file)
    assert finished['percent'] == 100 and finished['result']['inserted'] == 300
    assert client.get('/api/v1/policies').json()['total'] == 300
    assert client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []}).json()['result'] == finished['result']


def test_failure_rolls_back_all_batches_and_retry_is_explicit(client, monkeypatch):
    file = upload(client, make_xlsx([record(f'{i:09d}') for i in range(201)]))
    original = import_jobs.commit_import

    def fail(*args, **kwargs):
        report = kwargs['progress']

        def progress(phase, processed, total):
            report(phase, processed, total)
            if phase == 'saving' and processed == 100:
                raise SQLAlchemyError('Simulated database failure')

        return original(*args, **{**kwargs, 'progress': progress})

    monkeypatch.setattr(import_jobs, 'commit_import', fail)
    assert client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []}).status_code == 202
    job = wait_for_job(client, file, 'failed')
    assert job['percent'] < 100 and job['error']['status'] == 503
    assert client.get('/api/v1/policies').json()['total'] == 0
    assert preview(client, file)['status'] == 'preview'
    monkeypatch.setattr(import_jobs, 'commit_import', original)
    client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []})
    assert wait_for_job(client, file)['result']['inserted'] == 201


def test_restart_picks_up_persisted_running_job(client, postgres_engine):
    client.app.state.import_save_worker.stop()
    file = commission_upload(client)
    response = client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []})
    with Session(postgres_engine) as session:
        job = session.scalar(select(ImportSaveJob).where(ImportSaveJob.id == response.json()['id']))
        job.status = 'running'  # Previous process ended before its policy transaction committed.
        session.commit()
    worker = ImportSaveWorker(postgres_engine)
    try:
        worker.start()
        assert wait_for_job(client, file)['result']['inserted'] == 1
    finally:
        worker.stop()


@pytest.mark.parametrize('after_commit', [False, True])
def test_interrupted_connection_recovers_or_keeps_atomic_success_receipt(client, monkeypatch, after_commit):
    file = commission_upload(client)
    original = import_jobs.commit_import
    attempts = []

    def interrupted(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            if after_commit:
                original(*args, **kwargs)
            raise OperationalError('COMMIT', None, RuntimeError('Connection interrupted'), connection_invalidated=True)
        return original(*args, **kwargs)

    monkeypatch.setattr(import_jobs, 'commit_import', interrupted)
    client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []})
    assert wait_for_job(client, file)['result']['inserted'] == 1
    assert client.get('/api/v1/policies').json()['total'] == 1
    assert len(attempts) == (1 if after_commit else 2)


def test_stale_review_fails_and_refresh_can_be_saved(client):
    client.post('/api/v1/policies', json={'policy_number': '000000001', 'policy_holder': 'Saved', 'mode': 'M'})
    file = commission_upload(client)
    row = preview(client, file)['rows'][0]
    client.patch('/api/v1/policies/000000001', json={'expected_version': 1, 'values': {'mobile': 'NEW'}})
    client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': [apply(row)]})
    failed = wait_for_job(client, file, 'failed')
    assert failed['error']['status'] == 409
    current = preview(client, file)['rows'][0]
    client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': [apply(current)]})
    assert wait_for_job(client, file)['result']['updated'] == 1


def test_save_job_access_is_workspace_scoped(client, accounts):
    file = upload(client, headers=accounts('alice'))
    assert client.post(f"/api/v1/imports/{file['import_id']}/save", json={'decisions': []}, headers=accounts('alice')).status_code == 202
    for method in ('get', 'post'):
        kwargs = {'json': {'decisions': []}} if method == 'post' else {}
        response = getattr(client, method)(f"/api/v1/imports/{file['import_id']}/save", headers=accounts('bob'), **kwargs)
        assert response.status_code == 404
    assert client.get(f"/api/v1/imports/{file['import_id']}/save", headers={'Authorization': ''}).status_code == 401
    wait_for_job(client, file, headers=accounts('alice'))
