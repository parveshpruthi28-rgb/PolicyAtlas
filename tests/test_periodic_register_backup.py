from datetime import UTC, datetime, timedelta

import pytest

from app.daily_register_backup import daily_retention_candidates
from app.policy_register_backup import FORMAT


@pytest.mark.parametrize('cadence,count,spacing', [('weekly', 13, 7), ('monthly', 12, 32)])
def test_periodic_retention_is_separate_and_keeps_newest_per_period(cadence, count, spacing):
    now = datetime(2026, 11, 29, tzinfo=UTC)
    files = []
    for index in range(20):
        timestamp = now - timedelta(days=index * spacing)
        files.append({
            'id': f'point-{index}',
            'name': f'PolicyAtlas-register-{timestamp:%Y-%m-%dT%H-%M-%SZ}.zip',
            'createdTime': timestamp.isoformat(),
            'appProperties': {'policyatlas_backup': FORMAT, 'workspace_id': 'workspace', 'cadence': cadence},
        })
    files.extend([
        {**files[0], 'id': 'duplicate', 'createdTime': (now - timedelta(minutes=1)).isoformat()},
        {**files[-1], 'id': 'other-workspace', 'appProperties': {**files[0]['appProperties'], 'workspace_id': 'other'}},
        {**files[-1], 'id': 'other-cadence', 'appProperties': {**files[0]['appProperties'], 'cadence': 'daily'}},
    ])
    removed = daily_retention_candidates(files, 'workspace', 'point-19', cadence=cadence)
    assert all(f'point-{index}' not in removed for index in range(count))
    assert f'point-{count}' in removed
    assert 'duplicate' in removed
    assert 'point-19' not in removed
    assert 'other-workspace' not in removed and 'other-cadence' not in removed
