from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.models import PolicyChange
from app.policy_deposits import installment_preview

pytestmark = pytest.mark.integration
BASE = '/api/v1/policy-deposits'


def create(client, number='000123', fup='28/05/2026', mode='HLY', **values):
    response = client.post('/api/v1/policies', json={'policy_number': number, 'fup_date': fup, 'mode': mode,
                                                  'policy_holder': 'Sample Policyholder', 'total_premium': '003490.00', **values})
    assert response.status_code == 201, response.text
    # Compare persisted representations: PostgreSQL may return the same timestamp
    # in its session timezone rather than the create response's UTC timezone.
    return read(client, number)


def preview(client, number='000123', installments=1):
    response = client.get(f'{BASE}/{number}/preview', params={'installments': installments})
    assert response.status_code == 200, response.text
    return response.json()


def body(review):
    return {'review_id': review['review_id'], 'expected_version': review['policy']['metadata']['version'],
            'expected_fup_date': review['current_fup_date'], 'expected_mode': review['policy']['values']['mode'],
            'expected_next_fup_date': review['next_fup_date'] or '', 'installments': review['installments']}


def read(client, number='000123'):
    return client.get(f'/api/v1/policies/{number}?include_archived=true').json()


@pytest.mark.parametrize(('mode', 'months', 'expected'), [
    ('M', 1, '28/06/2026'), ('MLY', 1, '28/06/2026'), ('monthly', 1, '28/06/2026'),
    ('Q', 3, '28/08/2026'), ('QLY', 3, '28/08/2026'), ('Quarterly', 3, '28/08/2026'),
    ('H', 6, '28/11/2026'), (' HLY ', 6, '28/11/2026'), ('Half-yearly', 6, '28/11/2026'),
    ('Y', 12, '28/05/2027'), ('YLY', 12, '28/05/2027'), ('YEARLY', 12, '28/05/2027'),
])
def test_preview_and_payment_advance_exactly_one_saved_installment(client, mode, months, expected):
    original = create(client, mode=mode)
    review = preview(client)
    assert review['next_fup_date'] == expected and review['months'] == months
    assert review['can_mark_paid'] is True and review['reason'] is None
    assert read(client) == original  # Reviewing is read-only.
    response = client.post(f'{BASE}/000123', json=body(review))
    assert response.status_code == 200, response.text
    assert response.json()['previous_fup_date'] == '28/05/2026'
    assert response.json()['fup_date'] == expected
    after = read(client)
    assert after['values'] == {**original['values'], 'fup_date': expected}
    assert after['metadata']['version'] == 2
    assert after['values']['mode'] == mode


@pytest.mark.parametrize(('date', 'mode', 'expected'), [
    ('31/01/2026', 'M', '28/02/2026'), ('31/01/2024', 'M', '29/02/2024'),
    ('29/02/2024', 'Y', '28/02/2025'), ('31/08/2026', 'H', '28/02/2027'),
    ('30/11/2026', 'Q', '28/02/2027'), ('31/12/2026', 'M', '31/01/2027'),
    (' 2026-05-28 ', 'HLY', '28/11/2026'), ('1/1/0001', 'M', '01/02/0001'),
])
def test_calendar_boundaries_and_original_date_formats(date, mode, expected):
    assert installment_preview(date, mode)['next_fup_date'] == expected


@pytest.mark.parametrize(('mode', 'count', 'expected'), [
    ('M', 6, '28/11/2026'), ('Q', 3, '28/02/2027'),
    ('HLY', 2, '28/05/2027'), ('Y', 2, '28/05/2028'),
])
def test_multiple_installments_are_previewed_and_saved_once(client, mode, count, expected):
    original = create(client, mode=mode)
    review = preview(client, installments=count)
    assert review['installments'] == count and review['next_fup_date'] == expected
    assert read(client) == original
    payload = body(review)
    first = client.post(f'{BASE}/000123', json=payload)
    assert first.status_code == 200, first.text
    assert first.json()['fup_date'] == expected
    assert client.post(f'{BASE}/000123', json=payload).json() == first.json()
    after = read(client)
    assert after['metadata']['version'] == 2
    assert after['values'] == {**original['values'], 'fup_date': expected}
    history = client.get('/api/v1/policies/000123/history').json()['items']
    assert len([change for change in history if change['action'] == 'policy_deposit']) == 1
    assert client.post(f'{BASE}/000123', json={**payload, 'installments': count + 1}).status_code == 409


def test_multiple_installments_preserve_repeated_month_end_clamping_and_block_overflow(client):
    assert installment_preview('31/01/2026', 'M', 6)['next_fup_date'] == '28/07/2026'
    assert installment_preview('31/01/2024', 'M', 2)['next_fup_date'] == '29/03/2024'
    original = create(client, fup='30/11/9999', mode='M')
    review = preview(client, installments=2)
    assert not review['can_mark_paid'] and review['next_fup_date'] is None
    assert client.post(f'{BASE}/000123', json=body(review)).status_code == 422
    assert read(client) == original


@pytest.mark.parametrize('count', [0, -1, 120001, True, 1.5, '6'])
def test_installment_count_is_validated(client, count):
    original = create(client)
    payload = {**body(preview(client)), 'installments': count}
    assert client.post(f'{BASE}/000123', json=payload).status_code == 422
    assert read(client) == original


def test_competing_installment_counts_cannot_both_be_saved(client):
    create(client, mode='M')
    payloads = [body(preview(client, installments=count)) for count in [1, 6]]
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda payload: client.post(f'{BASE}/000123', json=payload), payloads))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert read(client)['metadata']['version'] == 2


def test_older_clients_can_still_save_one_installment_without_a_count(client):
    create(client)
    payload = body(preview(client))
    del payload['installments']
    assert client.post(f'{BASE}/000123', json=payload).status_code == 200


@pytest.mark.parametrize(('fup', 'mode'), [
    ('', 'M'), ('31/02/2026', 'M'), ('not a date', 'Y'), ('28/05/2026', ''),
    ('28/05/2026', 'unknown'), ('28/05/2026', 'SINGLE'), ('28/05/2026', 'S'),
    ('28/05/2026', 'Single premium'), ('31/12/9999', 'Y'),
])
def test_unpayable_policy_remains_reviewable_but_cannot_be_changed(client, fup, mode):
    original = create(client, fup=fup, mode=mode)
    review = preview(client)
    assert review['can_mark_paid'] is False and review['next_fup_date'] is None and review['reason']
    response = client.post(f'{BASE}/000123', json=body(review))
    assert response.status_code == 422, response.text
    assert read(client) == original


def test_retries_return_original_result_with_one_audit_entry_even_after_other_edits(client, postgres_engine):
    create(client)
    with postgres_engine.begin() as connection:
        connection.execute(text("UPDATE policy_metadata SET created_from_commission_bill='yes', updated_from_commission_bill='yes'"))
    original = read(client)
    review = preview(client)
    payload = body(review)
    first = client.post(f'{BASE}/000123', json=payload)
    assert first.status_code == 200, first.text
    second = client.post(f'{BASE}/000123', json=payload)
    assert second.json() == first.json()
    after = read(client)
    assert after['values'] == {**original['values'], 'fup_date': '28/11/2026'}
    for field in ['last_import_id', 'created_at', 'created_from_commission_bill', 'updated_from_commission_bill']:
        assert after['metadata'][field] == original['metadata'][field]
    history = client.get('/api/v1/policies/000123/history').json()['items']
    deposits = [change for change in history if change['action'] == 'policy_deposit']
    assert len(deposits) == 1
    assert deposits[0]['changed_by'] == 'local-developer'
    assert deposits[0]['before'] == original['values'] and deposits[0]['after'] == after['values']
    assert client.patch('/api/v1/policies/000123', json={'expected_version': 2, 'values': {'mobile': 'UPDATED'}}).status_code == 200
    assert client.delete('/api/v1/policies/000123?expected_version=3').status_code == 200
    assert client.post(f'{BASE}/000123', json=payload).json() == first.json()
    assert read(client)['values']['fup_date'] == '28/11/2026'
    assert read(client)['metadata']['version'] == 4


def test_concurrent_payment_clicks_are_one_deposit(client):
    create(client)
    payload = body(preview(client))
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: client.post(f'{BASE}/000123', json=payload), range(2)))
    assert [response.status_code for response in responses] == [200, 200]
    assert responses[0].json() == responses[1].json()
    assert read(client)['metadata']['version'] == 2
    assert read(client)['values']['fup_date'] == '28/11/2026'
    # A new, deliberately reviewed installment is a different payment.
    next_review = preview(client)
    assert next_review['review_id'] != payload['review_id']
    assert client.post(f'{BASE}/000123', json=body(next_review)).json()['fup_date'] == '28/05/2027'


@pytest.mark.parametrize(('field', 'value'), [
    ('expected_fup_date', '01/01/2026'), ('expected_mode', 'M'),
    ('expected_next_fup_date', '01/01/2099'), ('expected_version', 3), ('review_id', str(uuid4())),
])
def test_tampered_review_is_rejected_before_writing(client, field, value):
    original = create(client)
    payload = {**body(preview(client)), field: value}
    result = client.post(f'{BASE}/000123', json=payload)
    assert result.status_code == 409, result.text
    assert read(client) == original


def test_changed_or_archived_policy_requires_a_fresh_review(client):
    create(client)
    old_review = preview(client)
    assert client.patch('/api/v1/policies/000123', json={'expected_version': 1, 'values': {'total_premium': '4000'}}).status_code == 200
    assert client.post(f'{BASE}/000123', json=body(old_review)).status_code == 409
    fresh = preview(client)
    assert fresh['policy']['metadata']['version'] == 2
    assert client.delete('/api/v1/policies/000123?expected_version=2').status_code == 200
    assert client.get(f'{BASE}/000123/preview').status_code == 404
    assert client.post(f'{BASE}/000123', json=body(fresh)).status_code == 409
    assert read(client)['values']['fup_date'] == '28/05/2026'


def test_candidate_search_is_number_only_literal_prioritizes_exact_and_excludes_archives(client):
    create(client, '123')
    create(client, '00123')
    create(client, 'OTHER', policy_holder='123 is only in this name')
    create(client, 'ARCH123')
    assert client.delete('/api/v1/policies/ARCH123?expected_version=1').status_code == 200
    assert client.get(f'{BASE}/candidates').json() == {'total': 0, 'items': []}
    response = client.get(f'{BASE}/candidates', params={'policy_number': '123', 'limit': 1})
    assert response.json()['total'] == 2 and response.json()['items'][0]['policy_number'] == '123'
    assert client.get(f'{BASE}/candidates', params={'policy_number': '%'}).json()['total'] == 0
    assert client.get(f'{BASE}/candidates', params={'policy_number': 'x' * 101}).status_code == 422
    create(client, 'candidates')
    assert preview(client, 'candidates')['policy']['values']['policy_number'] == 'candidates'


def test_deposit_endpoints_require_authentication_and_strict_review_fields(client):
    create(client)
    payload = body(preview(client))
    for path in [f'{BASE}/candidates?policy_number=123', f'{BASE}/000123/preview']:
        assert client.get(path, headers={'Authorization': ''}).status_code == 401
    assert client.post(f'{BASE}/000123', json=payload, headers={'Authorization': ''}).status_code == 401
    assert client.post(f'{BASE}/000123', json={**payload, 'expected_version': True}).status_code == 422
    assert client.post(f'{BASE}/000123', json={**payload, 'expected_mode': 1}).status_code == 422
    assert client.post(f'{BASE}/000123', json={**payload, 'paid_amount': '500'}).status_code == 422
    assert client.get(f'{BASE}/MISSING/preview').status_code == 404
    assert client.post(f'{BASE}/MISSING', json=payload).status_code == 404


def test_policy_update_rolls_back_if_audit_write_fails(client, postgres_engine):
    original = create(client)
    payload = body(preview(client))

    def fail_audit(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith('INSERT INTO policy_changes'):
            raise RuntimeError('Simulated history failure')

    event.listen(postgres_engine, 'before_cursor_execute', fail_audit)
    try:
        assert client.post(f'{BASE}/000123', json=payload).status_code == 500
    finally:
        event.remove(postgres_engine, 'before_cursor_execute', fail_audit)
    assert read(client) == original
    with Session(postgres_engine) as session:
        assert session.scalar(select(PolicyChange).where(PolicyChange.action == 'policy_deposit')) is None
