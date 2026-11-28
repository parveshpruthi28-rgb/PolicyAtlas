import os
from pathlib import Path

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.models import DEFAULT_WORKSPACE_ID, Import, ImportRow, PolicyChange, PolicyMetadata
from app.parser import ExtractionError
from app.workspace_session import WorkspaceSession
from app.xlsx_parser import MIME_TYPE, extract_xlsx
from tests.test_commission_api import apply, commit, preview
from tests.test_workspaces import accounts as accounts
from tests.xlsx_factory import make_xlsx, record


def upload(client, data=None, *, name='policies.xlsx', **kwargs):
    result = client.post('/api/v1/xlsx-imports', files=[('files', (name, data or make_xlsx(), MIME_TYPE))], **kwargs)
    assert result.status_code == 200, result.text
    return result.json()['files'][0]


def test_values_dates_premiums_and_family_code_ignored():
    result = extract_xlsx(make_xlsx())
    assert len(result.rows) == 1
    row = result.rows[0]
    assert row['policy_number'] == '000123456' and row['mobile'] == '0012345678'
    assert row['date_of_birth'] == '03/02/1980' and row['fup_date'] == '15/11/2026'
    assert row['base_premium'] == row['total_premium'] == '001234.50'
    assert row['f_code'] == row['source_page'] == ''
    assert result.details[0]['xlsx']['row'] == 6
    assert not result.warnings[0]


@pytest.mark.parametrize('mode,expected', [('S', 'SINGLE'), ('Half-Yearly', 'H'), ('Monthly', 'M'), ('Y', 'Y'), ('UNKNOWN', '')])
def test_modes_and_invalid_dates(mode, expected):
    result = extract_xlsx(make_xlsx([record(**{'Mode': mode, 'DOB': '31-02-1980', 'FUP Date': '0000-00-00'})]))
    assert result.rows[0]['mode'] == expected
    assert result.rows[0]['date_of_birth'] == result.rows[0]['fup_date'] == ''
    assert sum('invalid date' in w for w in result.warnings[0]) == 2
    assert result.details[0]['xlsx']['source_values']['fup_date'] == '0000-00-00'


def test_numeric_dates_ids_and_zero_premium():
    row = extract_xlsx(make_xlsx([record(**{'Policy Number': 123456, 'DOB': 45292, 'Premium': 0})], padded_id=True)).rows[0]
    assert row['policy_number'] == '000123456'
    assert row['date_of_birth'] == '01/01/2024'
    assert row['base_premium'] == row['total_premium'] == '0'
    assert extract_xlsx(make_xlsx([record(**{'DOB': 0})], epoch1904=True)).rows[0]['date_of_birth'] == '01/01/1904'


@pytest.mark.parametrize('data', [b'not-xlsx', make_xlsx(headers=['Name']), make_xlsx(extra_sheet=True), make_xlsx([record(**{'Premium': ('1+1', '2')})]), make_xlsx([record(**{'Policy Number': 1234567890123456})])])
def test_invalid_or_ambiguous_files_rejected(data):
    with pytest.raises(ExtractionError):
        extract_xlsx(data)


def test_limits_and_optional_columns_and_footer():
    with pytest.raises(ExtractionError):
        extract_xlsx(make_xlsx([record('A'), record('B')]), max_rows=1)
    result = extract_xlsx(make_xlsx([record()], headers=['Policy Number', 'Policy Holder', 'Premium']))
    assert len(result.rows) == 1 and result.rows[0]['base_premium'] == '001234.50'


def test_xlsx_hard_limit_cannot_be_increased_by_general_pdf_row_setting():
    with pytest.raises(ExtractionError, match='at most 2500 policies'):
        extract_xlsx(make_xlsx([record(str(i)) for i in range(2501)]), max_rows=5000)


def test_xlsx_file_size_rejected_before_opening_archive():
    with pytest.raises(ExtractionError, match='2 MB or smaller'):
        extract_xlsx(b'PK\x03\x04' + b'x' * (2 * 1024 * 1024))


@pytest.mark.integration
def test_oversized_xlsx_rejected_before_storage_without_partial_import(client, monkeypatch):
    def unexpected_storage(*args):
        pytest.fail('Oversized workbook must not be sent to storage')
    monkeypatch.setattr(client.app.state.storage, 'put', unexpected_storage)
    file = upload(client, make_xlsx([record(str(i)) for i in range(2501)]))
    assert file['status'] == 'failed'
    assert 'at most 2500 policies' in file['error_message']
    assert file['import_id'] is None and not file['has_original']
    assert client.get('/api/v1/policies').json()['total'] == 0


@pytest.mark.integration
def test_multiple_xlsx_files_in_one_request_are_rejected(client):
    response = client.post('/api/v1/xlsx-imports', files=[
        ('files', ('one.xlsx', make_xlsx(), MIME_TYPE)),
        ('files', ('two.xlsx', make_xlsx(), MIME_TYPE)),
    ])
    assert response.status_code == 422
    assert 'one at a time' in response.json()['detail']


@pytest.mark.integration
def test_2500_policy_excel_can_be_reviewed_and_saved(client, postgres_engine):
    file = upload(client, make_xlsx([record(f'{i:09d}') for i in range(2500)]))
    assert file['status'] == 'processed'
    assert preview(client, file)['total_rows'] == 2500
    pending_counts = []

    def capture_flush(session, *_):
        pending_counts.append(sum(isinstance(row, PolicyMetadata) for row in session.new))

    event.listen(WorkspaceSession, 'before_flush', capture_flush)
    try:
        response = commit(client, file)
    finally:
        event.remove(WorkspaceSession, 'before_flush', capture_flush)
    assert response.status_code == 200, response.text
    assert response.json()['inserted'] == 2500
    assert client.get('/api/v1/policies').json()['total'] == 2500
    assert max(pending_counts) == 100
    assert commit(client, file).json() == response.json()
    with Session(postgres_engine) as session:
        assert session.scalar(select(func.count()).select_from(PolicyMetadata)) == 2500
        assert session.scalar(select(func.count()).select_from(PolicyChange)) == 2500


@pytest.mark.integration
def test_later_write_batch_failure_rolls_back_updates_inserts_history_and_fc_counter(client, postgres_engine):
    client.post('/api/v1/policies', json={'policy_number': '000000000', 'policy_holder': 'Original'})
    file = upload(client, make_xlsx([record(f'{i:09d}') for i in range(201)]))
    decisions = [apply(row) for row in preview(client, file)['rows'] if row['requires_decision']]
    completed_batches = []

    def fail_later_batch(session, *_):
        if any(isinstance(row, PolicyMetadata) and row.policy_number == '000000100' for row in session.new):
            completed_batches.append(True)
            # A real database error after the first batch has been flushed.
            session.connection().exec_driver_sql('SELECT 1 / 0')

    event.listen(WorkspaceSession, 'before_flush', fail_later_batch)
    try:
        response = commit(client, file, decisions)
    finally:
        event.remove(WorkspaceSession, 'before_flush', fail_later_batch)
    assert completed_batches and response.status_code == 503
    assert client.get('/api/v1/policies').json()['total'] == 1
    original = client.get('/api/v1/policies/000000000').json()
    assert original['values']['policy_holder'] == 'Original'
    assert original['metadata']['version'] == 1
    with Session(postgres_engine) as session:
        assert session.get(Import, file['import_id']).status == 'preview'
        assert session.scalar(select(func.count()).select_from(PolicyChange)) == 1
    response = commit(client, file, decisions)
    assert response.status_code == 200, response.text
    assert response.json()['inserted'] == 200 and response.json()['updated'] == 1
    assert client.get('/api/v1/policies/000000001').json()['fc_code'] == 'FC00002'
    assert commit(client, file, decisions).json() == response.json()


@pytest.mark.integration
def test_old_oversized_pending_excel_cannot_commit(client, postgres_engine):
    file = upload(client)
    with Session(postgres_engine) as session:
        session.get(Import, file['import_id']).row_count = 2501
        session.commit()
    response = commit(client, file)
    assert response.status_code == 422
    assert 'at most 2500 policies' in response.json()['detail']
    assert client.get('/api/v1/policies').json()['total'] == 0
    assert client.post(f"/api/v1/imports/{file['import_id']}/discard", json={}).status_code == 200


def test_private_workbook_if_supplied():
    source = os.environ.get('XLSX_SAMPLE_FILE')
    if not source:
        pytest.skip('Set XLSX_SAMPLE_FILE for private workbook acceptance')
    with pytest.raises(ExtractionError, match='at most 2500 policies|supported cell limit'):
        extract_xlsx(Path(source).read_bytes())


@pytest.mark.integration
def test_create_review_save_history_dedup_and_xlsx_download(client):
    data = make_xlsx([record('000123456'), record('000123457')])
    file = upload(client, data)
    assert file['status'] == 'processed' and file['document_type'] == 'xlsx'
    assert client.get('/api/v1/policies').json()['total'] == 0
    staged = preview(client, file)
    assert staged['counts'] == {'new': 2}
    assert commit(client, file).json()['inserted'] == 2
    rows = client.get('/api/v1/policies').json()['items']
    assert {r['fc_code'] for r in rows} == {'FC00001', 'FC00002'}
    assert all(r['values']['f_code'] == '' for r in rows)
    assert all(r['values']['total_premium'] == r['values']['base_premium'] == '001234.50' for r in rows)
    downloaded = client.get(f"/api/v1/uploaded-files/{file['id']}/download")
    assert downloaded.content == data and downloaded.headers['content-type'] == MIME_TYPE
    assert '.xlsx' in downloaded.headers['content-disposition']
    duplicate = upload(client, data)
    assert duplicate['import_id'] == file['import_id'] and duplicate['status'] == 'duplicate'
    assert commit(client, duplicate).json()['inserted'] == 2
    assert client.get('/api/v1/uploaded-files?document_type=xlsx').json()['total'] == 2
    cleared = client.request('DELETE', '/api/v1/maintenance/policies', json={
        'confirmation': 'DELETE_ALL_POLICIES', 'expected_policy_count': 2,
    })
    assert cleared.status_code == 200, cleared.text
    reuploaded = upload(client, data)
    assert reuploaded['status'] == 'processed' and reuploaded['import_id'] != file['import_id']
    assert commit(client, reuploaded).json()['inserted'] == 2
    assert {row['fc_code'] for row in client.get('/api/v1/policies').json()['items']} == {'FC00001', 'FC00002'}


@pytest.mark.integration
@pytest.mark.parametrize('commission', [False, True])
def test_update_nb_protection_blank_preservation_fc_and_source_family_kept(client, postgres_engine, commission):
    original = client.post('/api/v1/policies', json={'policy_number': '000123456', 'policy_holder': 'Saved', 'base_premium': '100', 'total_premium': '110', 'f_code': 'KEEP', 'date_of_birth': '01/01/1970', 'mobile': 'KEEP', 'fup_date': '01/01/2027'}).json()
    if commission:
        with Session(postgres_engine) as session:
            session.get(PolicyMetadata, (DEFAULT_WORKSPACE_ID, '000123456')).created_from_commission_bill = 'yes'
            session.commit()
    file = upload(client, make_xlsx([record(**{'Mobile': '', 'DOB': 'bad', 'FUP Date': '0000-00-00'})]))
    row = preview(client, file)['rows'][0]
    assert 'f_code' not in row['changes'] and 'fup_date' not in row['changes']
    assert commit(client, file).status_code == 409
    assert commit(client, file, [apply(row)]).status_code == 200
    saved = client.get('/api/v1/policies/000123456').json()
    assert saved['fc_code'] == original['fc_code']
    for field in ['f_code', 'date_of_birth', 'mobile', 'fup_date']:
        assert saved['values'][field] == original['values'][field]
    assert saved['values']['base_premium'] == ('100' if commission else '001234.50')
    assert saved['values']['total_premium'] == ('110' if commission else '001234.50')
    assert saved['values']['policy_holder'] == ('Saved' if commission else 'Sample Person')
    with Session(postgres_engine) as session:
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == file['import_id']))
        assert raw.source_details['xlsx']['source_values']['date_of_birth'] == 'bad'


@pytest.mark.integration
def test_duplicate_numbers_require_decisions_and_stale_versions_reject(client):
    file = upload(client, make_xlsx([record(), record()]))
    assert preview(client, file)['counts'] == {'conflict': 2}
    assert commit(client, file).status_code == 409
    rows = preview(client, file)['rows']
    assert commit(client, file, [{'row_id': rows[0]['row_id'], 'action': 'apply'}, {'row_id': rows[1]['row_id'], 'action': 'skip'}]).status_code == 200
    later = upload(client, make_xlsx([record(**{'Premium': '500'})]))
    row = preview(client, later)['rows'][0]
    client.patch('/api/v1/policies/000123456', json={'expected_version': 1, 'values': {'mobile': 'CHANGED'}})
    assert commit(client, later, [apply(row)]).status_code == 409


@pytest.mark.integration
def test_wrong_extension_and_family_override_rejected(client):
    assert upload(client, name='wrong.pdf')['status'] == 'failed'
    file = upload(client)
    row = preview(client, file)['rows'][0]
    assert commit(client, file, [{**apply(row), 'overrides': {'f_code': 'INJECT'}}]).status_code == 422


@pytest.mark.integration
def test_private_upload_access_and_cleanup(client, accounts):
    file = upload(client, **{'headers': accounts('alice')})
    assert client.get(f"/api/v1/imports/{file['import_id']}", headers=accounts('bob')).status_code == 404
    assert client.get(f"/api/v1/uploaded-files/{file['id']}/download", headers=accounts('bob')).status_code == 404
    assert client.post('/api/v1/xlsx-imports', files=[('files', ('x.xlsx', make_xlsx(), MIME_TYPE))], headers={'Authorization': ''}).status_code == 401
    result = client.request('DELETE', '/api/v1/maintenance/files', headers=accounts('alice'), json={'confirmation': 'DELETE_ALL_FILES', 'expected_file_count': 1})
    assert result.status_code == 200
    assert client.get(f"/api/v1/uploaded-files/{file['id']}/download", headers=accounts('alice')).status_code == 404


@pytest.mark.integration
def test_private_workbook_full_import_if_supplied(client):
    source = os.environ.get('XLSX_SAMPLE_FILE')
    if not source:
        pytest.skip('Set XLSX_SAMPLE_FILE for private end-to-end verification')
    data = Path(source).read_bytes()
    file = upload(client, data)
    assert file['status'] == 'processed'
    draft = preview(client, file)
    assert draft['total_rows'] == 4949 and draft['counts'] == {'new': 4946, 'invalid': 3}
    decisions = []
    for offset in range(0, 4949, 500):
        rows = client.get(f"/api/v1/imports/{file['import_id']}?offset={offset}&limit=500").json()['rows']
        decisions.extend({'row_id': r['row_id'], 'action': 'skip'} for r in rows if r['errors'])
    result = commit(client, file, decisions)
    assert result.status_code == 200
    assert result.json()['inserted'] == 4946 and result.json()['skipped'] == 3
    assert client.get('/api/v1/policies?limit=1').json()['total'] == 4946
