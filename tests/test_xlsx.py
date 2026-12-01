import os
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.models import DEFAULT_WORKSPACE_ID, Import, ImportRow, PolicyChange, PolicyMetadata
from app.parser import ExtractionError
from app.workspace_session import WorkspaceSession
from app.xlsx_parser import MIME_TYPE, extract_xlsx
from tests.test_commission_api import apply, commit, preview
from tests.test_workspaces import accounts as accounts
from tests.xlsx_factory import ABBREVIATED_HEADERS, abbreviated_record, make_xlsx, record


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


def test_abbreviated_export_maps_supported_fields_only_and_joins_address():
    result = extract_xlsx(make_xlsx([abbreviated_record()], headers=ABBREVIATED_HEADERS))
    row = result.rows[0]
    assert row['policy_number'] == '000123456'
    assert row['policy_holder'] == 'Sample Person'
    assert row['commencement_date'] == '15/05/2026'
    assert row['maturity_date'] == '15/05/2051'
    assert row['fup_date'] == '15/11/2026'
    assert row['date_of_birth'] == '03/02/1980'
    assert row['base_premium'] == row['total_premium'] == '001234.50'
    assert row['sum_assured'] == '00300000'
    assert (row['plan'], row['term'], row['ppt'], row['mode']) == ('0936', '025', '015', 'H')
    assert row['agent_code'] == '0007' and row['mobile'] == '0012345678'
    assert row['email'] == 'sample@example.test' and row['neft'] == 'Y'
    assert row['nominee'] == 'Sample Nominee'
    assert row['address'] == 'House 01, Example Road, Example City, 001234'
    assert row['f_code'] == row['source_page'] == ''
    assert not result.warnings[0]
    raw = result.details[0]['xlsx']['source_values']
    assert raw['address_line2'] == 'Example Road' and raw['address_pin'] == '001234'
    assert not set(raw) & {'PolCode', 'FamCode', 'Status', 'PreTax', 'FupNew', 'PolDOB'}


def test_smart_headers_ignore_case_punctuation_order_and_unmapped_formulas():
    headers = ['mail', 'C_NAME', 'Pol.Num', 'PreTax', 'fup', 'PREM', 'Payment Mode']
    source = {'mail': 'sample@example.test', 'C_NAME': 'Sample Person', 'Pol.Num': '000123456',
              'PreTax': ('1/0', '#DIV/0!'), 'fup': '31/09/2025', 'PREM': 0, 'Payment Mode': 'N/F'}
    result = extract_xlsx(make_xlsx([source], headers=headers))
    row = result.rows[0]
    assert row['policy_number'] == '000123456' and row['policy_holder'] == 'Sample Person'
    assert row['base_premium'] == row['total_premium'] == '0'
    assert row['fup_date'] == row['mode'] == ''
    assert len(result.warnings[0]) == 3
    assert result.details[0]['xlsx']['source_values']['fup_date'] == '31/09/2025'


@pytest.mark.parametrize('headers', [
    ['Policy Number', 'PolNum', 'CName'], ['PolNum', 'CName', 'Policy Holder'],
    ['PolNum', 'CName', 'Premium', 'Prem'], ['PolNum', 'CName', 'FUP', 'FUP Date'],
])
def test_conflicting_smart_header_aliases_require_unambiguous_columns(headers):
    with pytest.raises(ExtractionError, match='Duplicate XLSX column headers'):
        extract_xlsx(make_xlsx(headers=headers))


@pytest.mark.parametrize('address,expected', [
    ('Full postal address', 'Full postal address'), ('', 'House 01, 123456'),
])
def test_split_address_fallback_skips_blanks_and_formats_numeric_pin(address, expected):
    source = abbreviated_record(Address=address, add2='', Add3='', PIN=123456)
    row = extract_xlsx(make_xlsx([source], headers=[*ABBREVIATED_HEADERS, 'Address'])).rows[0]
    assert row['address'] == expected


def test_wide_exports_with_extra_columns_fit_cell_limit_without_losing_rows():
    extras = {f'Unsupported {i}': 'Ignored' for i in range(101 - len(ABBREVIATED_HEADERS))}
    source = [abbreviated_record(f'{i:09d}', **extras) for i in range(200)]
    result = extract_xlsx(make_xlsx(source, headers=[*ABBREVIATED_HEADERS, *extras]), max_rows=200)
    assert len(result.rows) == 200
    assert result.rows[-1]['policy_number'] == '000000199'


@pytest.mark.integration
@pytest.mark.parametrize('commission', [False, True])
def test_smart_export_review_save_preserves_existing_import_rules(client, postgres_engine, commission):
    client.post('/api/v1/policies', json={'policy_number': '000123456', 'policy_holder': 'Saved', 'mode': 'M',
                                        'fup_date': '01/01/2026', 'base_premium': '100', 'mobile': 'OLD'})
    if commission:
        with Session(postgres_engine) as session:
            session.get(PolicyMetadata, (DEFAULT_WORKSPACE_ID, '000123456')).created_from_commission_bill = 'yes'
            session.commit()
    source = [abbreviated_record(), abbreviated_record('000123457', FUP='31/09/2025'),
              abbreviated_record('1****2345')]
    file = upload(client, make_xlsx(source, headers=ABBREVIATED_HEADERS))
    assert file['status'] == 'processed'
    draft = preview(client, file)
    assert draft['counts'] == {'update': 1, 'new': 1, 'invalid': 1}
    assert any('invalid date' in warning for warning in draft['rows'][1]['warnings'])
    assert draft['rows'][2]['values']['policy_number'] == '1****2345'
    assert draft['rows'][2]['errors'][0]['field'] == 'policy_number'
    decisions = [apply(draft['rows'][0]), {'row_id': draft['rows'][2]['row_id'], 'action': 'skip'}]
    assert commit(client, file, decisions).status_code == 200
    existing = client.get('/api/v1/policies/000123456').json()['values']
    assert existing['policy_holder'] == ('Saved' if commission else 'Sample Person')
    assert existing['base_premium'] == ('100' if commission else '001234.50')
    assert existing['fup_date'] == ('01/01/2026' if commission else '15/11/2026')
    assert existing['address'] == 'House 01, Example Road, Example City, 001234'
    assert existing['mobile'] == '0012345678' and existing['neft'] == 'Y'
    created = client.get('/api/v1/policies/000123457').json()['values']
    assert created['fup_date'] == '' and created['policy_holder'] == 'Sample Person'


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
def test_private_abbreviated_workbook_in_bounded_parts_if_supplied(client):
    source = os.environ.get('ABBREVIATED_XLSX_SAMPLE_FILE')
    if not source:
        pytest.skip('Set ABBREVIATED_XLSX_SAMPLE_FILE for private abbreviated export acceptance')
    data = Path(source).read_bytes()
    with pytest.raises(ExtractionError, match='at most 2500 policies'):
        extract_xlsx(data)
    # Exercise bounded parts in memory. The private original is never edited or
    # copied into the repository, and no source records become test fixtures.
    with ZipFile(BytesIO(data)) as archive:
        path = 'xl/worksheets/sheet1.xml'
        sheet = ET.fromstring(archive.read(path))
        sheet_data = sheet.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}sheetData')
        header, *rows = list(sheet_data)
        total = skipped = 0
        for offset in range(0, len(rows), 2500):
            sheet_data[:] = [header, *rows[offset:offset + 2500]]
            part = BytesIO()
            with ZipFile(part, 'w') as output:
                for info in archive.infolist():
                        output.writestr(info.filename, ET.tostring(sheet) if info.filename == path else archive.read(info),
                                        compress_type=info.compress_type)
            extracted = extract_xlsx(part.getvalue())
            assert len(extracted.rows) == min(2500, len(rows) - offset)
            file = upload(client, part.getvalue(), name=f'part-{offset // 2500 + 1}.xlsx')
            assert file['status'] == 'processed'
            draft = preview(client, file)
            assert draft['total_rows'] == len(extracted.rows)
            masked = sum('*' in row['policy_number'] for row in extracted.rows)
            assert draft['counts'] == {'new': len(extracted.rows) - masked, 'invalid': masked}
            decisions = []
            for page_offset in range(0, len(extracted.rows), 500):
                page = client.get(f"/api/v1/imports/{file['import_id']}?offset={page_offset}&limit=500").json()
                decisions.extend({'row_id': row['row_id'], 'action': 'skip'} for row in page['rows'] if row['errors'])
            assert len(decisions) == masked
            result = commit(client, file, decisions)
            assert result.status_code == 200
            assert result.json()['inserted'] == len(extracted.rows) - masked
            assert result.json()['skipped'] == masked
            first = next(row for row in extracted.rows if '*' not in row['policy_number'])
            saved = client.get(f"/api/v1/policies/{first['policy_number']}").json()['values']
            for field in ('policy_holder', 'fup_date', 'total_premium', 'address', 'agent_code', 'neft'):
                assert saved[field] == first[field]
            total += len(extracted.rows)
            skipped += masked
        assert total == 4476
        assert skipped == 139
        assert client.get('/api/v1/policies?limit=1').json()['total'] == total - skipped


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
