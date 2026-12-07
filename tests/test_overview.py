from datetime import date

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models import UploadedFile
from tests.test_families import create
from tests.test_workspaces import accounts as accounts, workspace

pytestmark = pytest.mark.integration


def test_overview_matches_existing_counts_across_statuses_archives_and_agencies(client, monkeypatch, postgres_engine):
    monkeypatch.setattr('app.policy_status.current_date', lambda: date(2026, 11, 9))
    for number, values in [
        ('ACTIVE', {}), ('LAPSED', {'fup_date': '01/01/2020'}),
        ('MATURE', {'commencement_date': '01/01/2000', 'term': '20', 'ppt': '10'}),
        ('PAID', {'commencement_date': '01/01/2000', 'term': '40', 'ppt': '10'}),
        ('SURRENDER', {'manual_status': 'surrender'}), ('DEATH', {'manual_status': 'death_claim'}),
        ('OTHER', {'agent_code': 'B'}), ('ARCHIVED', {}),
        ('NOAGENT', {'agent_code': ' \t', 'fup_date': ''}),
        ('INVALID', {'fup_date': '31/09/2026'}), ('ISO', {'fup_date': '2026-11-30'}),
    ]:
        create(client, number, **{'agent_code': 'A', 'fup_date': '09/11/2026', **values})
    assert client.delete('/api/v1/policies/ARCHIVED?expected_version=1').status_code == 200
    with Session(postgres_engine) as session:
        for status in ['failed', 'processed', 'committed', 'duplicate', 'discarded']:
            session.add(UploadedFile(original_filename='synthetic.pdf', byte_size=1, uploaded_by='test', status=status))
        session.commit()
    for filters in [{}, {'agent_code': 'A'}, {'agent_code': 'B'}, {'without_agent_code': True}, {'agent_code': 'NONE'}]:
        old = client.get('/api/v1/policies', params={**filters, 'count_active': True, 'limit': 1}).json()
        all_rows = client.get('/api/v1/policies', params={**filters, 'include_archived': True, 'limit': 1}).json()
        response = client.get('/api/v1/overview', params=filters)
        assert response.status_code == 200
        assert response.json() == {'records': old['total'], 'all': all_rows['total'],
                                   'active': old['active_total'], 'due': old['due_this_month'], 'files': 5}
    assert client.get('/api/v1/overview?agent_code=A&without_agent_code=true').status_code == 422


def test_overview_is_private_and_uses_only_access_and_two_summary_reads(client, accounts, postgres_engine):
    for actor in ['alice', 'bob']:
        workspace(client, accounts, actor)
    assert client.post('/api/v1/policies', headers=accounts('alice'), json={'policy_number': 'PRIVATE'}).status_code == 201
    statements = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(postgres_engine, 'before_cursor_execute', capture)
    try:
        response = client.get('/api/v1/overview', headers=accounts('alice'))
    finally:
        event.remove(postgres_engine, 'before_cursor_execute', capture)
    assert response.status_code == 200 and response.json()['all'] == 1
    assert len(statements) == 3  # One access check, one narrow policy scan, one upload count.
    assert all(sql.startswith('SELECT') and 'FOR UPDATE' not in sql for sql in statements)
    assert all('family_heads' not in sql and 'policy_holder' not in sql for sql in statements)
    assert client.get('/api/v1/overview', headers=accounts('bob')).json() == {
        'records': 0, 'all': 0, 'active': 0, 'due': 0, 'files': 0,
    }
    assert client.get('/api/v1/overview', headers=accounts('bob', workspace(client, accounts, 'alice'))).status_code == 403
    assert client.get('/api/v1/overview', headers={'Authorization': ''}).status_code == 401


def test_overview_due_count_observes_leap_month_and_invalid_dates(client, monkeypatch):
    monkeypatch.setattr('app.policy_status.current_date', lambda: date(2024, 2, 29))
    for number, fup in [('START', ' 1/2/2024 '), ('END', '2024-02-29'), ('AFTER', '01/03/2024'), ('INVALID', '30/02/2024')]:
        create(client, number, fup_date=fup)
    assert client.get('/api/v1/overview').json()['due'] == 2
