import io

import pdfplumber
import pytest

from tests.test_due_list import create

pytestmark = pytest.mark.integration
ENDPOINT = '/api/v1/due-list/families'
PERIOD = {'date_from': '2026-10-01', 'date_to': '2026-10-31'}


def test_due_families_paginate_whole_groups_and_do_not_expand_to_other_relatives(client):
    for number, fup, code, name, premium, agency in [
        ('A1', '03/10/2026', 'FC001', 'Alice', '10.25', '0007'),
        ('A2', '05/10/2026', 'FC001', 'Bob', '20.25', '0007'),
        ('FUTURE', '01/11/2026', 'FC001', 'Future', '9000', '0007'),
        ('OTHER', '03/10/2026', 'FC001', 'Other agency', '8000', 'B02'),
        ('B1', '07/10/2026', 'FC002', 'Carol', '5', '0007'),
    ]:
        create(client, number, fup, family=code if code.strip() else None, policy_holder=name, total_premium=premium, agent_code=agency)
    response = client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'limit': 1})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['total'] == 2 and result['policy_total'] == 3
    group = result['items'][0]
    assert group['fc_code'] == 'FC001' and group['policy_count'] == 2
    assert [p['values']['policy_number'] for p in group['policies']] == ['A1', 'A2']
    assert group['total_premium'] == '30.50'
    assert client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'limit': 1, 'offset': 1}).json()['items'][0]['fc_code'] == 'FC002'
    searched = client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'search': 'Alice'}).json()
    assert searched['policy_total'] == 1 and searched['items'][0]['total_premium'] == '10.25'


def test_blank_family_codes_stay_separate_and_invalid_premiums_are_identified(client):
    for number, code, premium in [('BLANK1', '', '10'), ('BLANK2', ' \t', '20'), ('GROUP1', 'FC003', '3.10'), ('GROUP2', 'FC003', 'N/A')]:
        create(client, number, '03/10/2026', family=code if code.strip() else None, total_premium=premium, mobile='0012345', address='Sample address')
    result = client.get(ENDPOINT, params=PERIOD).json()
    assert result['total'] == 3 and result['policy_total'] == 4
    assert [item['policy_count'] for item in result['items'] if item['fc_code'] != 'FC003'] == [1, 1]
    family = next(item for item in result['items'] if item['fc_code'] == 'FC003')
    assert family['total_premium'] == '3.10' and family['premium_unavailable_count'] == 1
    assert family['phones'] == ['0012345'] and family['addresses'] == ['Sample address']


def test_due_family_filters_archive_and_authentication(client):
    create(client, 'ARCHIVE', '03/10/2026', family='FC001', mode='YLY', total_premium='10')
    assert client.delete('/api/v1/policies/ARCHIVE?expected_version=1').status_code == 200
    assert client.get(ENDPOINT, params=PERIOD).json()['total'] == 0
    assert client.get(ENDPOINT, params={**PERIOD, 'include_archived': True, 'mode': 'YLY'}).json()['total'] == 1
    assert client.get(ENDPOINT, params={**PERIOD, 'include_archived': True, 'mode': 'MLY'}).json()['total'] == 0
    assert client.get(ENDPOINT, headers={'Authorization': ''}).status_code == 401
    assert client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'without_agent_code': True}).status_code == 422


def test_family_head_alphabetical_order_matches_pagination_and_download(client):
    for index, (head, member) in enumerate([
        ("Zoya Head", "A member"), ("alice Head", "Z member"), ("Bob Head", "M member"),
    ], 1):
        code = f"FC{index:05d}"
        create(client, f"HEAD{index}", "01/11/2026", family=code, policy_holder=head)
        create(client, f"DUE{index}", f"0{index}/10/2026", family=code, policy_holder=member)
        chosen = client.post('/api/v1/family-heads', json={
            'policy_number': f'HEAD{index}', 'expected_version': 1,
            'expected_fc_code': code, 'expected_head_revision': None,
        })
        assert chosen.status_code == 200, chosen.text
    expected = ['FC00002', 'FC00003', 'FC00001']
    for descending in (False, True):
        params = {**PERIOD, 'descending': descending, 'sort_by': 'policy_holder'}
        result = client.get(ENDPOINT, params=params).json()
        assert [group['fc_code'] for group in result['items']] == expected
        assert all(group['policy_count'] == 1 for group in result['items'])
        for offset, code in enumerate(expected):
            page = client.get(ENDPOINT, params={**params, 'limit': 1, 'offset': offset}).json()
            assert page['items'][0]['fc_code'] == code
        response = client.get('/api/v1/due-list/download', params={**params, 'view': 'family'})
        assert response.status_code == 200
        with pdfplumber.open(io.BytesIO(response.content)) as pdf:
            content = '\n'.join(page.extract_text() or '' for page in pdf.pages)
        positions = [content.index(code + ' |') for code in expected]
        assert positions == sorted(positions)


def test_family_download_uses_only_head_address_and_keeps_member_phones(client):
    create(client, 'HEAD', '01/11/2026', family='FC00001', policy_holder='Family Head',
           address='Head home address', mobile='1111111111')
    for number, address, phone in [('MEMBER1', 'First member address', '2222222222'),
                                   ('MEMBER2', 'Second member address', '3333333333')]:
        create(client, number, '03/10/2026', family='FC00001', address=address, mobile=phone)
    chosen = client.post('/api/v1/family-heads', json={
        'policy_number': 'HEAD', 'expected_version': 1,
        'expected_fc_code': 'FC00001', 'expected_head_revision': None,
    })
    assert chosen.status_code == 200, chosen.text
    response = client.get('/api/v1/due-list/download', params={**PERIOD, 'view': 'family'})
    assert response.status_code == 200
    with pdfplumber.open(io.BytesIO(response.content)) as pdf:
        content = '\n'.join(page.extract_text() or '' for page in pdf.pages)
    assert content.count('Head home address') == 1
    assert 'First member address' not in content
    assert 'Second member address' not in content
    assert '2222222222' in content and '3333333333' in content


def test_register_unavailable_fup_filter_matches_due_warning_before_pagination(client):
    for number, fup, agency in [('EMPTY', '', 'A'), ('INVALID', '31/02/2026', 'A'),
                                 ('VALID', '03/10/2026', 'A'), ('OTHER', '', 'B')]:
        create(client, number, fup, agent_code=agency)
    params = {'agent_code': 'A', 'unavailable_fup': True, 'limit': 1}
    first = client.get('/api/v1/policies', params=params).json()
    assert first['total'] == 2
    assert first['items'][0]['values']['policy_number'] == 'EMPTY'
    second = client.get('/api/v1/policies', params={**params, 'offset': 1}).json()
    assert second['items'][0]['values']['fup_date'] == '31/02/2026'
    due = client.get('/api/v1/due-list', params={**PERIOD, 'agent_code': 'A'}).json()
    assert due['unavailable_fup_count'] == first['total']
    assert client.get('/api/v1/policies', params={'agent_code': 'A'}).json()['total'] == 3
