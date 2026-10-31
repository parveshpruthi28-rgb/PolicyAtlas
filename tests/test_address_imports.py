import os
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.address_parser import extract_addresses
from app.models import ImportRow
from app.parser import ExtractionError
from tests.address_factory import address_row, make_address_pdf
from tests.pdf_factory import example, make_pdf
from tests.test_commission_api import apply, commit, preview


def upload_addresses(client, rows=None, data=None):
    response = client.post('/api/v1/address-imports', files=[('files', ('list.pdf', data or make_address_pdf(rows or [address_row()]), 'application/pdf'))])
    assert response.status_code == 200, response.text
    return response.json()['files'][0]


def test_address_parser_excludes_name_phone_email_preserves_postcode_and_zeros():
    result = extract_addresses(make_address_pdf([address_row(), address_row('000002', name='', mobile='0', email='', address=[])]))
    assert result.rows[0]['address'] == 'S/O Sample Parent 12 Example Street 152123'
    assert result.rows[0]['policy_number'] == '000001'
    assert all(not value for key, value in result.rows[0].items() if key not in {'policy_number', 'address'})
    assert result.rows[1]['address'] == ''
    assert result.warnings[1]


def test_address_parser_checks_layout_totals_limits_and_conflicting_candidates():
    rows = [address_row(), address_row(), address_row(address=['Other Street'])]
    result = extract_addresses(make_address_pdf(rows, per_page=1))
    assert len(result.rows) == 2 and result.controls['source_rows'] == 3
    assert len(result.details[0]['address_sources']) == 2
    assert all(result.warnings)
    with pytest.raises(ExtractionError):
        extract_addresses(make_pdf([example()]))
    with pytest.raises(ExtractionError):
        extract_addresses(make_address_pdf(rows, total_adjustment=1))
    with pytest.raises(ExtractionError):
        extract_addresses(make_address_pdf(rows, per_page=1), max_pages=1)
    with pytest.raises(ExtractionError):
        extract_addresses(make_address_pdf(rows), max_rows=1)


@pytest.mark.parametrize('fail_second_page', [False, True])
def test_address_page_caches_are_released_before_advancing_and_on_failure(monkeypatch, fail_second_page):
    from pdfplumber.page import Page
    from pdfplumber.pdf import PDF

    extract_words = Page.extract_words
    close_pdf = PDF.close
    visited = []

    def assert_released(page):
        assert all(name not in page.__dict__ for name in Page.cached_properties)

    def checked_words(page, *args, **kwargs):
        # Check during parsing, before the outer PDF close can mask retained
        # layouts. This includes first/last pages read to validate report totals.
        for other in page.pdf.pages:
            if other is not page:
                assert_released(other)
        visited.append(page.page_number)
        words = extract_words(page, *args, **kwargs)
        if fail_second_page and page.page_number == 2:
            raise ValueError('Simulated failure after allocating page layout')
        return words

    def checked_close(pdf):
        # The current page must already be released even when extraction raises.
        for page in pdf.pages:
            assert_released(page)
        return close_pdf(pdf)

    monkeypatch.setattr(Page, 'extract_words', checked_words)
    monkeypatch.setattr(PDF, 'close', checked_close)
    data = make_address_pdf([address_row(str(index)) for index in range(3)], per_page=1)
    if fail_second_page:
        with pytest.raises(ExtractionError):
            extract_addresses(data)
        assert visited == [1, 2]
    else:
        result = extract_addresses(data)
        assert len(result.rows) == 3
        assert visited == [1, 2, 3]


@pytest.mark.integration
def test_address_updates_are_only_for_matching_active_policies_and_preserve_every_other_field(client, postgres_engine):
    original = example('000001', address='Old Street')
    client.post('/api/v1/policies', json=original)
    client.post('/api/v1/policies', json=example('000002', address='Keep Blank'))
    client.post('/api/v1/policies', json=example('000003', address='Archived'))
    client.delete('/api/v1/policies/000003?expected_version=1')
    with Session(postgres_engine) as session:
        from app.models import PolicyMetadata
        metadata = session.get(PolicyMetadata, ("00000000-0000-0000-0000-000000000001", '000001'))
        metadata.created_from_commission_bill = metadata.updated_from_commission_bill = 'yes'
        session.commit()
    before = client.get('/api/v1/policies/000001').json()
    file = upload_addresses(client, [address_row(), address_row('999999'), address_row('000002', address=[], email=''), address_row('000003'), address_row('4****123')])
    assert file['status'] == 'processed', file
    rows = preview(client, file)['rows']
    assert rows[0]['changes'] == {'address': {'current': 'Old Street', 'incoming': 'S/O Sample Parent 12 Example Street 152123'}}
    assert rows[1]['proposed_action'] == rows[2]['proposed_action'] == 'skipped'
    assert rows[3]['proposed_action'] == 'archived' and rows[4]['proposed_action'] == 'invalid'
    assert commit(client, file).status_code == 409
    assert client.get('/api/v1/policies/000001').json() == before
    # Even explicitly applying unmatchable / archived rows cannot insert or restore.
    result = commit(client, file, [apply(row) for row in rows]).json()
    assert result['inserted'] == 0 and result['updated'] == 1 and result['skipped'] == 4
    saved = client.get('/api/v1/policies/000001').json()
    assert saved['values'] == {**before['values'], 'address': 'S/O Sample Parent 12 Example Street 152123'}
    assert saved['metadata']['version'] == before['metadata']['version'] + 1
    assert saved['metadata']['created_from_commission_bill'] == saved['metadata']['updated_from_commission_bill'] == 'yes'
    assert client.get('/api/v1/policies/999999').status_code == 404
    assert client.get('/api/v1/policies/000002').json()['values']['address'] == 'Keep Blank'
    assert client.get('/api/v1/policies/000003').status_code == 404
    history = client.get('/api/v1/policies/000001/history').json()['items'][0]
    assert history['action'] == 'address_update' and history['source_document_type'] == 'policy_list'
    assert {key for key in history['after'] if history['before'][key] != history['after'][key]} == {'address'}
    assert commit(client, file).json() == result
    assert client.get('/api/v1/uploaded-files?document_type=policy_list').json()['total'] == 1
    assert client.get(f"/api/v1/uploaded-files/{file['id']}/download").status_code == 200


@pytest.mark.integration
def test_overrides_stale_versions_and_wrong_pdf_cannot_bypass_address_only_guard(client, postgres_engine):
    client.post('/api/v1/policies', json=example('000001'))
    file = upload_addresses(client)
    row = preview(client, file)['rows'][0]
    for overrides in ({'mobile': '123'}, {'address': 'Manual'}, {'policy_number': 'NEW'}):
        assert commit(client, file, [{**apply(row), 'overrides': overrides}]).status_code == 422
    client.patch('/api/v1/policies/000001', json={'expected_version': 1, 'values': {'mobile': 'latest'}})
    assert commit(client, file, [apply(row)]).status_code == 409
    # Defense in depth: even extra source fields staged by a faulty parser cannot write them.
    with Session(postgres_engine) as session:
        raw = session.scalar(select(ImportRow).where(ImportRow.import_id == file['import_id']))
        raw.values = {**raw.values, 'total_premium': '99999', 'mobile': 'malicious', 'f_code': 'WRONG'}
        session.commit()
    row = preview(client, file)['rows'][0]
    assert set(row['changes']) == {'address'}
    assert commit(client, file, [apply(row)]).status_code == 200
    saved = client.get('/api/v1/policies/000001').json()['values']
    assert saved['mobile'] == 'latest' and saved['f_code'] == 'F001' and saved['total_premium'] == '00100'
    assert upload_addresses(client, data=make_pdf([example()]))['status'] == 'failed'
    assert client.post('/api/v1/address-imports', files=[('files', ('x.pdf', b'%PDF-test'))], headers={'Authorization': ''}).status_code == 401


@pytest.mark.integration
def test_duplicate_addresses_require_one_choice_and_missing_duplicates_skip(client):
    client.post('/api/v1/policies', json=example('000001'))
    file = upload_addresses(client, [address_row(), address_row(address=['Other Street']), address_row('999999'), address_row('999999', address=['Different'])])
    rows = preview(client, file)['rows']
    assert rows[0]['proposed_action'] == rows[1]['proposed_action'] == 'conflict'
    assert commit(client, file, [apply(row) for row in rows]).status_code == 409
    result = commit(client, file, [apply(rows[0]), {'row_id': rows[1]['row_id'], 'action': 'skip'}])
    assert result.status_code == 200, result.text
    assert result.json()['updated'] == 1 and result.json()['skipped'] == 3


@pytest.mark.integration
def test_address_upload_retries_discard_and_reupload_after_commit(client):
    client.post('/api/v1/policies', json=example('000001'))
    first = upload_addresses(client)
    assert upload_addresses(client)['import_id'] == first['import_id']
    client.post(f"/api/v1/imports/{first['import_id']}/discard")
    second = upload_addresses(client)
    assert second['import_id'] != first['import_id']
    assert commit(client, second, [apply(preview(client, second)['rows'][0])]).status_code == 200
    third = upload_addresses(client)
    assert third['import_id'] != second['import_id']
    assert preview(client, third)['rows'][0]['proposed_action'] == 'unchanged'
    assert commit(client, third).json()['unchanged'] == 1


def test_private_policy_list_sample():
    path = os.environ.get('POLICY_LIST_SAMPLE_PDF')
    if not path:
        pytest.skip('Set POLICY_LIST_SAMPLE_PDF to check the private sample')
    result = extract_addresses(Path(path).read_bytes())
    assert result.controls['source_rows'] == 738 and len(result.rows) == 738
    assert sum(not row['address'] for row in result.rows) == 7
    assert all('@' not in row['address'] for row in result.rows)
