import pytest

from tests.test_due_list import create

pytestmark = pytest.mark.integration
ENDPOINT = '/api/v1/due-list/families'
PERIOD = {'date_from': '2026-10-01', 'date_to': '2026-10-31'}


def test_due_families_paginate_whole_groups_and_do_not_expand_to_other_relatives(client):
    for number, fup, code, name, premium, agency in [
        ('A1', '03/10/2026', 'fc001', 'Alice', '10.25', '0007'),
        ('A2', '05/10/2026', 'fc001', 'Bob', '20.25', '0007'),
        ('FUTURE', '01/11/2026', 'fc001', 'Future', '9000', '0007'),
        ('OTHER', '03/10/2026', 'fc001', 'Other agency', '8000', 'B02'),
        ('B1', '07/10/2026', 'fc002', 'Carol', '5', '0007'),
    ]:
        create(client, number, fup, family=code if code.strip() else None, policy_holder=name, total_premium=premium, agent_code=agency)
    response = client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'limit': 1})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['total'] == 2 and result['policy_total'] == 3
    group = result['items'][0]
    assert group['fc_code'] == 'fc001' and group['policy_count'] == 2
    assert [p['values']['policy_number'] for p in group['policies']] == ['A1', 'A2']
    assert group['total_premium'] == '30.50'
    assert client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'limit': 1, 'offset': 1}).json()['items'][0]['fc_code'] == 'fc002'
    searched = client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'search': 'Alice'}).json()
    assert searched['policy_total'] == 1 and searched['items'][0]['total_premium'] == '10.25'


def test_blank_family_codes_stay_separate_and_invalid_premiums_are_identified(client):
    for number, code, premium in [('BLANK1', '', '10'), ('BLANK2', ' \t', '20'), ('GROUP1', 'fc003', '3.10'), ('GROUP2', 'fc003', 'N/A')]:
        create(client, number, '03/10/2026', family=code if code.strip() else None, total_premium=premium, mobile='0012345', address='Sample address')
    result = client.get(ENDPOINT, params=PERIOD).json()
    assert result['total'] == 3 and result['policy_total'] == 4
    assert [item['policy_count'] for item in result['items'] if item['fc_code'] != 'fc003'] == [1, 1]
    family = next(item for item in result['items'] if item['fc_code'] == 'fc003')
    assert family['total_premium'] == '3.10' and family['premium_unavailable_count'] == 1
    assert family['phones'] == ['0012345'] and family['addresses'] == ['Sample address']


def test_due_family_filters_archive_and_authentication(client):
    create(client, 'ARCHIVE', '03/10/2026', family='fc001', mode='YLY', total_premium='10')
    assert client.delete('/api/v1/policies/ARCHIVE?expected_version=1').status_code == 200
    assert client.get(ENDPOINT, params=PERIOD).json()['total'] == 0
    assert client.get(ENDPOINT, params={**PERIOD, 'include_archived': True, 'mode': 'YLY'}).json()['total'] == 1
    assert client.get(ENDPOINT, params={**PERIOD, 'include_archived': True, 'mode': 'MLY'}).json()['total'] == 0
    assert client.get(ENDPOINT, headers={'Authorization': ''}).status_code == 401
    assert client.get(ENDPOINT, params={**PERIOD, 'agent_code': '0007', 'without_agent_code': True}).status_code == 422
