import pytest
from app.payment_modes import canonical_mode
from app.schemas import PolicyCreate, PolicyPatch


@pytest.mark.parametrize(('raw', 'expected'), [
    ('M', 'M'), ('mly', 'M'), ('Monthly', 'M'), ('QLY', 'Q'), ('Quarterly', 'Q'),
    ('HLY', 'H'), ('Half-yearly', 'H'), ('Semi Annually', 'H'), ('YLY', 'Y'),
    ('Annual', 'Y'), ('Yearly', 'Y'), ('Single premium', 'SINGLE'), ('SP', 'SINGLE'),
])
def test_aliases_are_canonical_for_create_and_edit(raw, expected):
    assert canonical_mode(raw) == expected
    assert PolicyCreate(policy_number='1', mode=raw).mode == expected
    assert PolicyPatch(expected_version=1, values={'mode': raw}).values['mode'] == expected


@pytest.mark.parametrize('raw', ['', 'SPECIAL', 'Bi Monthly', '1', '3', '6', '12'])
def test_unknown_and_ambiguous_modes_are_not_guessed(raw):
    assert canonical_mode(raw) == ''


@pytest.mark.integration
def test_migration_normalizes_saved_values_and_preserves_original_history(client, postgres_engine):
    import importlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import text

    for number in ('ALIAS', 'UNKNOWN'):
        assert client.post('/api/v1/policies', json={'policy_number': number}).status_code == 201
    with postgres_engine.begin() as conn:
        conn.execute(text("UPDATE policies SET mode = CASE policy_number WHEN 'ALIAS' THEN ' qly ' ELSE 'SPECIAL' END"))
        with Operations.context(MigrationContext.configure(conn)):
            importlib.import_module('migrations.versions.0016_canonical_payment_modes').upgrade()
        assert dict(conn.execute(text('SELECT policy_number, mode FROM policies')).all()) == {'ALIAS': 'Q', 'UNKNOWN': ''}
        originals = conn.execute(text('SELECT "before"->>\'mode\', "after"->>\'mode\' FROM policy_changes WHERE action = \'payment_mode_normalize\'')).all()
        assert set(originals) == {(' qly ', 'Q'), ('SPECIAL', '')}
        assert conn.execute(text('SELECT min(version) FROM policy_metadata')).scalar() == 2


@pytest.mark.parametrize(('raw', 'expected'), [('MLY', 'M'), ('QLY', 'Q'), ('HLY', 'H'), ('YLY', 'Y'), ('SPECIAL', '')])
def test_nb_import_normalizes_modes_and_warns_for_unknown(raw, expected):
    from app.parser import extract_nb
    from tests.pdf_factory import make_pdf, example

    result = extract_nb(make_pdf([example(mode=raw)]))
    assert result.rows[0]['mode'] == expected
    assert any('Unrecognized payment mode' in note for note in result.warnings[0]) == (raw == 'SPECIAL')
