import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import LateFeeModal, { rupees } from '../components/LateFeeModal'
import type { LateFeeResult } from '../types'

vi.mock('../auth', () => ({ useAuth: () => ({ token: 'test-token' }) }))
const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const estimate: LateFeeResult = {
  premium: '7312.00', mode: 'Q', annual_rate: '9.5', fup_date: '2026-06-15',
  calculation_date: '2027-06-30', grace_end: '2026-07-15', installment_count: 5,
  premium_total: '36560.00', late_fee: '2061.93', unrounded_total: '38621.93',
  total_payable: '38622.00', rounding_adjustment: '0.07', valid_until_date: '2027-07-28', model: 'month-end-half-yearly-v1',
  installments: [
    { installment: 1, due_date: '2026-06-15', included_from: '2026-06-15', interest_starts: '2026-07-16', interest_months: 13, premium: '7312.00', late_fee: '774.66', amount: '8086.66' },
    { installment: 2, due_date: '2026-09-15', included_from: '2026-09-16', interest_starts: '2026-09-30', interest_months: 10, premium: '7312.00', late_fee: '589.87', amount: '7901.87' },
  ],
}
let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  fetchMock = vi.fn(async (input: string) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/late-fees/calculate')) return response(estimate)
    if (url.pathname.endsWith('/policies/00123')) return response({ values: { policy_number: '00123', policy_holder: 'Sample Person', total_premium: '7312.00', mode: 'Q', fup_date: '15/06/2026' } })
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
function open() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } })
  const onClose = vi.fn()
  render(<QueryClientProvider client={client}><LateFeeModal onClose={onClose} /></QueryClientProvider>)
  return { user: userEvent.setup(), onClose }
}
async function fill(user: ReturnType<typeof userEvent.setup>, mode = 'Q') {
  await user.type(screen.getByLabelText('Installment premium'), '7,312.00')
  await user.selectOptions(screen.getByLabelText('Late fee payment mode'), mode)
  await user.type(screen.getByLabelText('Late fee FUP date'), '15/06/2026')
  fireEvent.change(screen.getByLabelText('Late fee calculation date'), { target: { value: '2027-06-30' } })
}

it('calculates from manual inputs and displays summary and installment breakdown without saving policies', async () => {
  const { user } = open()
  await fill(user)
  expect(screen.getByLabelText('Annual interest rate')).toHaveValue(9.5)
  await user.click(screen.getByRole('button', { name: 'Calculate late fee' }))
  const result = await screen.findByRole('region', { name: 'Late fee estimate' })
  expect(within(result).getByText('₹2,061.93')).toBeVisible()
  expect(within(result).getByText('₹38,622.00')).toBeVisible()
  expect(within(result).getByRole('table')).toHaveTextContent('15/09/2026')
  expect(within(result).getByRole('table')).toHaveTextContent('₹589.87')
  expect(fetchMock).toHaveBeenCalledTimes(1)
  const [, options] = fetchMock.mock.calls[0]
  expect(JSON.parse(options.body)).toEqual({ premium: '7312.00', mode: 'Q', fup_date: '2026-06-15', calculation_date: '2027-06-30', annual_rate: '9.5' })
  await user.clear(screen.getByLabelText('Installment premium'))
  expect(screen.queryByRole('region', { name: 'Late fee estimate' })).not.toBeInTheDocument()
})

it.each(['M', 'Q', 'H', 'Y'])('supports %s mode with a one-month grace period', async mode => {
  const { user } = open()
  await fill(user, mode)
  expect(screen.getByText('One calendar month')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Calculate late fee' }))
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
  expect(JSON.parse(fetchMock.mock.calls[0][1].body).mode).toBe(mode)
  expect(within(screen.getByLabelText('Late fee payment mode')).getAllByRole('option')).toHaveLength(5)
})

it('loads an existing policy without changing its values and calculates from the loaded fields', async () => {
  const { user } = open()
  await user.type(screen.getByLabelText('Policy number for late fee'), '00123')
  await user.click(screen.getByRole('button', { name: 'Load policy' }))
  expect(await screen.findByText('00123 · Sample Person')).toBeVisible()
  expect(screen.getByLabelText('Installment premium')).toHaveValue('7312.00')
  expect(screen.getByLabelText('Late fee FUP date')).toHaveValue('15/06/2026')
  expect(screen.getByLabelText('Late fee payment mode')).toHaveValue('Q')
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(fetchMock.mock.calls[0][1].method).toBeUndefined()
})

it('preserves an invalid loaded FUP and explains why it cannot calculate instead of correcting it', async () => {
  fetchMock.mockResolvedValue(response({ values: { policy_number: '00123', policy_holder: 'Sample Person', total_premium: '7312', mode: 'M', fup_date: '31/09/2026' } }))
  const { user } = open()
  await user.type(screen.getByLabelText('Policy number for late fee'), '00123')
  await user.click(screen.getByRole('button', { name: 'Load policy' }))
  await screen.findByText('00123 · Sample Person')
  expect(screen.getByLabelText('Late fee FUP date')).toHaveValue('31/09/2026')
  await user.click(screen.getByRole('button', { name: 'Calculate late fee' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('complete valid FUP date')
  expect(fetchMock).toHaveBeenCalledTimes(1)
})

it('shows calculator errors and closes without any save request', async () => {
  fetchMock.mockResolvedValue(response({ detail: 'Calculation date must be on or after the FUP date.' }, 422))
  const { user, onClose } = open()
  await fill(user)
  await user.click(screen.getByRole('button', { name: 'Calculate late fee' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Calculation date must be on or after')
  await user.click(screen.getByRole('button', { name: /^Close$/ }))
  expect(onClose).toHaveBeenCalledTimes(1)
  expect(fetchMock).toHaveBeenCalledTimes(1)
})

it('formats amounts exactly beyond floating-point precision', () => {
  expect(rupees('12345678901234567890.12')).toBe('₹1,23,45,67,89,01,23,45,67,890.12')
  expect(rupees('-0.07')).toBe('−₹0.07')
})
