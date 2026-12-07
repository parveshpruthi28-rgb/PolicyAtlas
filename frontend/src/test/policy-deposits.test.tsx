import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { emptyValues, type Policy, type PolicyDepositPreview } from '../types'

const policy: Policy = { values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Asha Sample', mode: 'HLY', total_premium: '003490.00', fup_date: '28/05/2026', f_code: 'F001' }, metadata: { version: 7, created_at: '', updated_at: '', deleted_at: null, last_import_id: null } }
const original: PolicyDepositPreview = { policy, review_id: 'review-7', current_fup_date: '28/05/2026', next_fup_date: '28/11/2026', months: 6, interval_label: 'Half-yearly', can_mark_paid: true, reason: null, installments: 1 }
const expected = { review_id: 'review-7', expected_version: 7, expected_fup_date: '28/05/2026', expected_mode: 'HLY', expected_next_fup_date: '28/11/2026', installments: 1 }
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
let review: PolicyDepositPreview
let failure: number
let submitted: unknown[]
let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  review = structuredClone(original); failure = 0; submitted = []
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/policy-deposits/candidates')) return response({ total: 1, items: [{ policy_number: '000123', policy_holder: 'Asha Sample' }] })
    if (url.pathname.endsWith('/policy-deposits/000123/preview')) {
      const installments = Number(url.searchParams.get('installments') ?? 1)
      const date = new Date(Date.UTC(2026, 4 + (review.months ?? 0) * installments, 28))
      const next_fup_date = review.can_mark_paid ? `${String(date.getUTCDate()).padStart(2, '0')}/${String(date.getUTCMonth() + 1).padStart(2, '0')}/${date.getUTCFullYear()}` : null
      return response({ ...review, installments, next_fup_date })
    }
    if (url.pathname.endsWith('/policy-deposits/000123') && init.method === 'POST') {
      submitted.push(JSON.parse(init.body as string))
      if (failure) return response({ detail: failure === 409 ? 'Policy has changed. Refresh and review the policy.' : 'Save timed out.' }, failure)
      return response({ change_id: 'review-7', policy_number: '000123', previous_fup_date: '28/05/2026', fup_date: JSON.parse(init.body as string).expected_next_fup_date, payment_mode: review.policy.values.mode, version: 8 })
    }
    if (url.pathname.endsWith('/agent-codes')) return response({ items: [], has_unassigned: true })
    if (url.pathname.endsWith('/policies')) return response({ total: 1, items: [policy] })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})

async function openDeposit() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  await chooseMenuItem(user, 'Workspace actions', 'FUP update')
  return user
}

async function choosePolicy(user: ReturnType<typeof userEvent.setup>, keyboard = false) {
  await user.type(screen.getByRole('combobox', { name: 'Search policy number' }), '123')
  const option = await screen.findByRole('option', { name: '000123 Asha Sample' })
  if (keyboard) await user.keyboard('{ArrowDown}{Enter}')
  else await user.click(option)
  await screen.findByRole('region', { name: 'Review deposit' })
}

describe('FUP update', () => {
  it('searches by number, reviews the proposed date and saves one installment', async () => {
    const user = await openDeposit()
    expect(screen.getByRole('button', { name: 'Mark as paid' })).toBeDisabled()
    await choosePolicy(user, true)
    const details = screen.getByRole('region', { name: 'Review deposit' })
    for (const value of ['Asha Sample', '003490.00', 'HLY', '28/05/2026', '28/11/2026']) expect(within(details).getByText(value)).toBeVisible()
    expect(submitted).toEqual([])
    await user.dblClick(screen.getByRole('button', { name: 'Mark as paid' }))
    await waitFor(() => expect(submitted).toEqual([expected]))
    expect(await screen.findByRole('status')).toHaveTextContent('Policy 000123 marked as paid. FUP: 28/05/2026 → 28/11/2026.')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('policy_number') === '123')).toBe(true)
  })

  it('blocks unsupported policies and cancels without saving', async () => {
    review = { ...review, can_mark_paid: false, next_fup_date: null, reason: 'FUP date is blank or invalid.' }
    const user = await openDeposit()
    await choosePolicy(user)
    expect(screen.getByRole('button', { name: 'Mark as paid' })).toBeDisabled()
    expect(screen.getByText('FUP date is blank or invalid.')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(submitted).toEqual([])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('previews six monthly installments with arrows and saves them in one deposit', async () => {
    review = { ...review, months: 1, interval_label: 'Monthly', policy: { ...policy, values: { ...policy.values, mode: 'M' } } }
    const user = await openDeposit()
    await choosePolicy(user)
    expect(screen.getByRole('button', { name: 'Previous FUP installment' })).toBeDisabled()
    for (let count = 1; count < 6; count++) await user.click(screen.getByRole('button', { name: 'Next FUP installment' }))
    expect(await screen.findByText(/6 monthly installments · Advance the saved FUP by 6 months/)).toBeVisible()
    expect(screen.getByText('28/11/2026')).toBeVisible()
    expect(submitted).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Previous FUP installment' }))
    expect(await screen.findByText('28/10/2026')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Next FUP installment' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Mark as paid' })).toBeEnabled())
    await user.dblClick(screen.getByRole('button', { name: 'Mark as paid' }))
    await waitFor(() => expect(submitted).toEqual([{ ...expected, expected_mode: 'M', installments: 6 }]))
    expect(await screen.findByRole('status')).toHaveTextContent('28/05/2026 → 28/11/2026')
  })

  it('cancels an advance preview without saving and resets the count when reselecting', async () => {
    const user = await openDeposit()
    await choosePolicy(user)
    await user.click(screen.getByRole('button', { name: 'Next FUP installment' }))
    expect(await screen.findByText('28/05/2027')).toBeVisible()
    await user.clear(screen.getByRole('combobox', { name: 'Search policy number' }))
    await choosePolicy(user)
    expect(screen.getByRole('group', { name: 'Installments paid' })).toHaveTextContent('1 installment')
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(submitted).toEqual([])
  })

  it('clears the selected review as soon as the search changes', async () => {
    const user = await openDeposit()
    await choosePolicy(user)
    await user.type(screen.getByRole('combobox', { name: 'Search policy number' }), '9')
    expect(screen.queryByRole('region', { name: 'Review deposit' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Mark as paid' })).toBeDisabled()
    expect(submitted).toEqual([])
  })

  it('requires a refreshed review after a concurrent policy change', async () => {
    failure = 409
    const user = await openDeposit()
    await choosePolicy(user)
    await user.click(screen.getByRole('button', { name: 'Mark as paid' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Policy has changed')
    expect(screen.getByRole('button', { name: 'Mark as paid' })).toBeDisabled()
    review = { ...review, review_id: 'review-8', policy: { ...policy, metadata: { ...policy.metadata, version: 8 } } }
    failure = 0
    await user.click(screen.getByRole('button', { name: 'Refresh policy details' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Mark as paid' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Mark as paid' }))
    await waitFor(() => expect(submitted).toEqual([expected, { ...expected, review_id: 'review-8', expected_version: 8 }]))
  })

  it('retries the same review after an uncertain save result', async () => {
    failure = 503
    const user = await openDeposit()
    await choosePolicy(user)
    await user.click(screen.getByRole('button', { name: 'Next FUP installment' }))
    await screen.findByText('28/05/2027')
    await user.click(screen.getByRole('button', { name: 'Mark as paid' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Save timed out.')
    expect(screen.getByRole('button', { name: 'Refresh policy details' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Previous FUP installment' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Next FUP installment' })).toBeDisabled()
    expect(screen.getByText(/A retry will not add another installment/)).toBeVisible()
    failure = 0
    await user.click(screen.getByRole('button', { name: 'Mark as paid' }))
    const advanced = { ...expected, installments: 2, expected_next_fup_date: '28/05/2027' }
    await waitFor(() => expect(submitted).toEqual([advanced, advanced]))
  })
})
