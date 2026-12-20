from datetime import date
from decimal import Decimal, localcontext

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.late_fees import calculate_late_fees
from app.models import UserProfile
from tests.test_workspaces import accounts as accounts, workspace

# User-provided quarterly examples; each amount is checked independently.
EXAMPLES = [
 ('2026-06-15','0',7312), ('2026-07-15','0',7312),
 ('2026-07-16','57.89',7370), ('2026-07-28','57.89',7370),
 ('2026-07-29','115.77',7428), ('2026-07-30','115.77',7428),
 ('2026-08-20','115.77',7428), ('2026-08-29','173.66',7486),
 ('2026-09-14','173.66',7486), ('2026-09-16','173.66',14798),
 ('2026-09-28','173.66',14798), ('2026-09-29','231.55',14856),
 ('2026-09-30','289.44',14913), ('2026-10-16','289.44',14913),
 ('2026-10-28','289.44',14913), ('2026-10-29','405.20',15029),
 ('2026-11-29','520.98',15145), ('2026-12-16','520.98',22457),
 ('2026-12-29','639.51',22576), ('2026-12-30','697.40',22633),
 ('2027-01-16','697.40',22633), ('2027-01-29','873.79',22810),
 ('2027-02-28','873.79',22810), ('2027-03-01','1050.21',22986),
 ('2027-03-16','1050.21',30298), ('2027-03-29','1229.38',30477),
 ('2027-03-30','1287.27',30535), ('2027-04-29','1524.29',30772),
 ('2027-05-29','1761.35',31009), ('2027-06-16','1761.35',38321),
 ('2027-06-29','2004.04',38564), ('2027-06-30','2061.93',38622),
]


def calculate(as_of, *, mode='Q', fup='2026-06-15', rate='9.5', premium='7312'):
    return calculate_late_fees(premium=Decimal(premium), mode=mode,
        fup_date=date.fromisoformat(fup), calculation_date=date.fromisoformat(as_of), annual_rate=Decimal(rate))


@pytest.mark.parametrize('as_of,fee,payable', EXAMPLES)
def test_matches_every_supplied_quarterly_example(as_of, fee, payable):
    result = calculate(as_of)
    assert Decimal(result['late_fee']) == Decimal(fee)
    assert Decimal(result['total_payable']) == payable
    assert sum(Decimal(row['late_fee']) for row in result['installments']) == Decimal(fee)
    assert sum(Decimal(row['premium']) for row in result['installments']) == Decimal(result['premium_total'])


@pytest.mark.parametrize('as_of,fee,payable', [
 ('2026-05-28','0.00','2780.00'), ('2026-06-28','0.00','2780.00'),
 ('2026-06-29','22.01','2802.00'), ('2026-07-11','22.01','2802.00'),
 ('2026-07-12','44.02','2824.00'), ('2026-08-11','66.03','2846.00'),
 ('2026-08-28','66.03','2846.00'), ('2026-08-29','66.03','5626.00'),
 ('2026-09-10','66.03','5626.00'), ('2026-09-11','88.03','5648.00'),
 ('2026-09-12','110.04','5670.00'), ('2026-09-28','110.04','5670.00'),
 ('2026-10-11','110.04','5670.00'), ('2026-10-12','154.06','5714.00'),
 ('2026-11-11','198.08','5758.00'), ('2026-11-28','198.08','5758.00'),
 ('2026-11-29','198.08','8538.00'), ('2026-12-12','243.13','8583.00'),
 ('2026-12-13','265.14','8605.00'), ('2027-01-11','332.22','8672.00'),
])
def test_matches_second_quarterly_policy_checkpoints(as_of, fee, payable):
    result = calculate(as_of, fup='2026-05-28', premium='2780')
    assert Decimal(result['late_fee']) == Decimal(fee)
    assert Decimal(result['total_payable']) == Decimal(payable)


def test_later_installments_have_independent_first_fee_dates():
    result = calculate('2026-09-12', fup='2026-05-28', premium='2780')
    assert [(row['included_from'], row['interest_starts'], row['interest_months'])
            for row in result['installments']] == [
        ('2026-05-28', '2026-06-29', 4),
        ('2026-08-29', '2026-09-12', 1),
    ]


@pytest.mark.parametrize('mode', ['M','Q','H','Y'])
def test_all_modes_have_one_calendar_month_grace(mode):
    assert calculate('2026-07-15', mode=mode)['late_fee'] == '0.00'
    assert calculate('2026-07-16', mode=mode)['late_fee'] == '57.89'


@pytest.mark.parametrize('mode,day,count,fee,payable', [
 ('M','2026-07-16',2,'57.89','14682.00'),
 ('M','2026-07-30',2,'173.66','14798.00'),
 ('H','2026-12-16',2,'347.32','14971.00'),
 ('H','2026-12-30',2,'465.85','15090.00'),
 ('Y','2027-06-16',2,'711.14','15335.00'),
 ('Y','2027-06-30',2,'832.55','15457.00'),
])
def test_mode_controls_installment_frequency(mode, day, count, fee, payable):
    result = calculate(day, mode=mode)
    assert (result['installment_count'],result['late_fee'],result['total_payable']) == (count,fee,payable)


def test_subsequent_premium_starts_on_day_after_due_date():
    assert calculate('2026-09-15')['installment_count'] == 1
    assert calculate('2026-09-16')['installment_count'] == 2


def test_half_year_compounding_and_per_installment_rounding():
    rows = calculate('2026-12-29')['installments']
    assert [(row['interest_months'],row['late_fee']) for row in rows] == [(7,'407.96'),(4,'231.55'),(0,'0.00')]
    assert calculate('2026-10-29')['late_fee'] == '405.20'


@pytest.mark.parametrize('fup,grace,first', [
 ('2026-01-31','2026-02-28','2026-03-01'),
 ('2024-01-31','2024-02-29','2024-03-01'),
 ('2026-06-28','2026-07-28','2026-07-29'),
 ('2026-06-30','2026-07-30','2026-07-31'),
])
def test_month_end_grace_and_cutoff_coincidence_do_not_double_charge(fup, grace, first):
    assert calculate(grace, fup=fup)['late_fee'] == '0.00'
    result = calculate(first, fup=fup)
    assert result['installments'][0]['interest_months'] == 1


def test_monthly_february_rollover_rule_is_explicit_and_calendar_anchored():
    result = calculate('2027-03-02', mode='M', fup='2027-01-31')
    assert [row['due_date'] for row in result['installments']] == ['2027-01-31','2027-02-28']
    assert result['installments'][1]['interest_starts'] == '2027-03-15'
    assert result['installments'][1]['interest_months'] == 0
    assert calculate('2027-03-15', mode='M', fup='2027-01-31')['installments'][1]['interest_months'] == 1
    assert calculate('2027-03-31', mode='M', fup='2027-01-31')['installment_count'] == 2
    assert calculate('2027-04-01', mode='M', fup='2027-01-31')['installment_count'] == 3


def test_zero_rate_and_large_values_remain_exact():
    assert calculate('2027-06-30',rate='0')['late_fee'] == '0.00'
    result = calculate('2126-06-15',mode='Y',rate='100',premium='1000000000')
    assert Decimal(result['late_fee']).is_finite()
    with localcontext() as context:
        context.prec = 80
        for row in result['installments']:
            assert Decimal(row['amount']) - Decimal(row['late_fee']) == Decimal(row['premium'])



@pytest.mark.integration
def test_endpoint_is_read_only_and_requires_current_approval(client, accounts, postgres_engine):
    workspace(client, accounts, 'alice')
    statements = []
    def capture(conn,cursor,statement,parameters,context,many): statements.append(statement)
    event.listen(postgres_engine,'before_cursor_execute',capture)
    try:
        response=client.post('/api/v1/late-fees/calculate',headers=accounts('alice'),json={
            'premium':'7312','mode':'Q','fup_date':'2026-06-15','calculation_date':'2027-06-30'})
    finally:
        event.remove(postgres_engine,'before_cursor_execute',capture)
    assert response.status_code == 200, response.text
    assert response.json()['late_fee'] == '2061.93'
    assert all(statement.startswith('SELECT') for statement in statements)
    payload={'premium':'7312','mode':'M','fup_date':'2026-06-15','calculation_date':'2026-07-16'}
    assert client.post('/api/v1/late-fees/calculate',headers={'Authorization':''},json=payload).status_code == 401
    with Session(postgres_engine) as session:
        session.get(UserProfile,'alice').status='disabled';session.commit()
    assert client.post('/api/v1/late-fees/calculate',headers=accounts('alice'),json=payload).status_code == 403


@pytest.mark.integration
@pytest.mark.parametrize('changes', [
 {'premium':'NaN'},{'premium':'Infinity'},{'premium':'0'},{'premium':'1.001'},
 {'mode':'SINGLE'},{'mode':'UNKNOWN'},{'annual_rate':'NaN'},{'annual_rate':'-1'},
 {'fup_date':'31/09/2026'},{'calculation_date':'2025-06-15'},
 {'calculation_date':'2127-06-15'},{'policy_number':'unexpected'},
])
def test_api_rejects_invalid_calculator_inputs_without_touching_records(client, changes):
    response=client.post('/api/v1/late-fees/calculate',json={
        'premium':'7312','mode':'Q','fup_date':'2026-06-15','calculation_date':'2027-06-30',**changes})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize('mode', ['M','Q','H','Y'])
def test_interest_never_starts_before_installment_is_included(mode):
    result = calculate('2028-02-01',mode=mode,fup='2026-01-31')
    assert all(row['interest_starts'] >= row['included_from'] for row in result['installments'])
