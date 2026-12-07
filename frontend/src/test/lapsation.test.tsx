import { activeAccount } from './accountFixture'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { lapsePeriodError, lapseRangeLabel } from '../lapsationPeriod'
import { emptyValues, type Policy } from '../types'

const record: Policy = {
  status: 'lapsed', status_label: 'Lapsed',
  values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Asha Sample', fup_date: '31/05/2026', total_premium: '00123.00', mode: 'M' },
  metadata: { version: 1, created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', deleted_at: null, last_import_id: null },
}
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
let fetchMock: ReturnType<typeof vi.fn>
let lapseResponse: (url: URL) => Response | Promise<Response>
let modesResponse: () => Response

function result(url: URL) {
  const months = Number(url.searchParams.get('months_ago') ?? 6)
  const from = new Date(Date.UTC(2026, 10 - months, 1)).toISOString().slice(0, 10)
  const to = new Date(Date.UTC(2026, 11 - months, 0)).toISOString().slice(0, 10)
  return { total: 60, items: [record], unavailable_fup_count: 2, target_month_from: from, target_month_to: to, include_earlier: url.searchParams.get('include_earlier') === 'true' }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-04T09:00:00Z'))
  lapseResponse = url => response(result(url))
  modesResponse = () => response({ items: ['M', 'MLY', 'Q', 'SPECIAL', 'Y'] })
  fetchMock = vi.fn(async (input: string) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/policy-lapsation/payment-modes')) return modesResponse()
    if (url.pathname.endsWith('/policy-lapsation')) return lapseResponse(url)
    if (url.pathname.endsWith('/agent-codes')) return response({ items: ['0007', 'B02'], has_unassigned: true })
    if (url.pathname.endsWith('/policies')) return response({ total: 1, items: [record] })
    if (url.pathname.endsWith('/policies/000123')) return response(record)
    if (url.pathname.endsWith('/history')) return response({ items: [] })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    throw new Error(`Unexpected API path: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

function requests(suffix = '/policy-lapsation') {
  return fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname.endsWith(suffix))
}
function latestParams() { return requests().at(-1)!.searchParams }

async function openLapsation() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  await user.click(screen.getByRole('button', { name: 'Policy Lapsation' }))
  await screen.findByRole('heading', { name: /Policy lapsation/ })
  await waitFor(() => expect(screen.getByLabelText('Payment mode filter')).toBeEnabled())
  return user
}

describe('Policy Lapsation', () => {
  it('defaults to the complete month six months ago and keeps policy details accessible', async () => {
    const user = await openLapsation()
    await screen.findByRole('button', { name: '000123' })
    expect(screen.queryByRole('button', { name: '3 months' })).not.toBeInTheDocument()
    expect(latestParams().get('months_ago')).toBe('6')
    expect(latestParams().get('include_earlier')).toBe('false')
    expect(latestParams().get('sort_by')).toBe('fup_date')
    expect(latestParams().get('include_archived')).toBe('false')
    expect(latestParams().has('date_from')).toBe(false)
    expect(screen.getByRole('button', { name: '6 months' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Exact month' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('1 May 2026 – 31 May 2026')).toBeVisible()
    expect(screen.getByText(/2 policies with blank or unrecognized FUP dates/)).toBeVisible()
    expect(screen.getByText('00123.00')).toBeVisible()
    expect(screen.queryByRole('button', { name: /download/i })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '000123' }))
    expect(within(await screen.findByRole('dialog')).getByText('31/05/2026')).toBeVisible()
  })

  it('changes to one year and resets pagination', async () => {
    const user = await openLapsation()
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(latestParams().get('offset')).toBe('25'))
    await user.click(screen.getByRole('button', { name: '1 year' }))
    await waitFor(() => {
      expect(latestParams().get('months_ago')).toBe('12')
      expect(latestParams().get('offset')).toBe('0')
    })
    expect(await screen.findByText('1 Nov 2025 – 30 Nov 2025')).toBeVisible()
  })

  it('selects five years and includes every FUP through the end of November 2021', async () => {
    const user = await openLapsation()
    await user.click(screen.getByRole('button', { name: '5 years' }))
    expect(await screen.findByText('1 Nov 2021 – 30 Nov 2021')).toBeVisible()
    expect(screen.getByRole('spinbutton', { name: 'Lapse period' })).toHaveValue(5)
    expect(screen.getByLabelText('Lapse period unit')).toHaveValue('years')
    await user.click(screen.getByRole('button', { name: 'Target month and earlier' }))
    await waitFor(() => {
      expect(latestParams().get('months_ago')).toBe('60')
      expect(latestParams().get('include_earlier')).toBe('true')
    })
    expect(await screen.findByText('On or before 30 Nov 2021')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Exact month' }))
    expect(await screen.findByText('1 Nov 2021 – 30 Nov 2021')).toBeVisible()
  })

  it('applies custom periods only after validation and explicit submission', async () => {
    const user = await openLapsation()
    const input = screen.getByRole('spinbutton', { name: 'Lapse period' })
    await user.selectOptions(screen.getByLabelText('Lapse period unit'), 'years')
    const count = requests().length
    for (const value of ['', '0', '-1', '101', '1.5']) {
      fireEvent.change(input, { target: { value } })
      expect(screen.getByRole('button', { name: 'Apply period' })).toBeDisabled()
      expect(screen.getByRole('alert')).toHaveTextContent('Enter a whole number between 1 and 100 years.')
    }
    fireEvent.change(input, { target: { value: '2' } })
    expect(requests()).toHaveLength(count)
    await user.click(screen.getByRole('button', { name: 'Apply period' }))
    await waitFor(() => expect(latestParams().get('months_ago')).toBe('24'))
    expect(await screen.findByText('1 Nov 2024 – 30 Nov 2024')).toBeVisible()
  })

  it('rejects custom month periods below six without making a request', async () => {
    const user = await openLapsation()
    const input = screen.getByRole('spinbutton', { name: 'Lapse period' })
    expect(input).toHaveAttribute('min', '6')
    const count = requests().length
    for (const value of ['1', '2', '3', '4', '5']) {
      fireEvent.change(input, { target: { value } })
      expect(screen.getByRole('button', { name: 'Apply period' })).toBeDisabled()
      expect(screen.getByRole('alert')).toHaveTextContent('Enter a whole number between 6 and 1200 months.')
      fireEvent.submit(screen.getByRole('form', { name: 'Custom lapse period' }))
    }
    expect(requests()).toHaveLength(count)
    expect(latestParams().get('months_ago')).toBe('6')
    fireEvent.change(input, { target: { value: '7' } })
    await user.click(screen.getByRole('button', { name: 'Apply period' }))
    await waitFor(() => expect(latestParams().get('months_ago')).toBe('7'))
  })

  it('combines saved payment modes with agency, search, archive, commission and sorting filters', async () => {
    const user = await openLapsation()
    expect(screen.getByRole('option', { name: 'SPECIAL' })).toBeVisible()
    await user.selectOptions(screen.getByLabelText('Payment mode filter'), 'M')
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    await user.type(screen.getByLabelText('Search policies'), 'Asha')
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    expect(screen.getAllByLabelText('Payment mode filter')).toHaveLength(1)
    expect(screen.queryByLabelText('FUP date filter')).not.toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Commission source filter'), 'any')
    await user.click(screen.getByLabelText('Include archived'))
    await user.click(screen.getByRole('button', { name: 'FUP date' }))
    await waitFor(() => {
      const params = latestParams()
      expect(params.get('agent_code')).toBe('0007')
      expect(params.get('mode')).toBe('M')
      expect(params.get('search')).toBe('Asha')
      expect(params.get('commission_source')).toBe('any')
      expect(params.get('include_archived')).toBe('true')
      expect(params.get('descending')).toBe('true')
      const modeParams = requests('/payment-modes').at(-1)!.searchParams
      expect(modeParams.get('agent_code')).toBe('0007')
      expect(modeParams.get('include_archived')).toBe('true')
    })
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(latestParams().has('mode')).toBe(false))
    expect(latestParams().get('months_ago')).toBe('6')
  })

  it('keeps previous results visible with an updating notice while loading a new month', async () => {
    const user = await openLapsation()
    await screen.findByRole('button', { name: '000123' })
    let finish: (value: Response) => void = () => {}
    lapseResponse = () => new Promise<Response>(resolve => { finish = resolve })
    await user.click(screen.getByRole('button', { name: '1 year' }))
    expect(await screen.findByRole('status', { name: 'Updating results' })).toHaveTextContent('Showing previous results')
    expect(screen.getByRole('button', { name: '000123' })).toBeVisible()
    expect(screen.getByText('1 May 2026 – 31 May 2026')).toBeVisible()
    finish(response(result(new URL('http://localhost?months_ago=12'))))
    expect(await screen.findByText('1 Nov 2025 – 30 Nov 2025')).toBeVisible()
  })

  it('keeps period and payment controls usable with empty results and server errors', async () => {
    lapseResponse = url => response({ ...result(url), total: 0, items: [], unavailable_fup_count: 0 })
    const user = await openLapsation()
    expect(await screen.findByText('No policies match this lapse period')).toBeVisible()
    lapseResponse = () => response({ detail: 'Unable to load lapsation records.' }, 503)
    await user.click(screen.getByRole('button', { name: '1 year' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load lapsation records.')
    expect(screen.getByLabelText('Payment mode filter')).toBeEnabled()
    expect(screen.getByRole('button', { name: '5 years' })).toBeEnabled()
  })
})

it('validates month/year limits and formats inclusive cutoff dates', () => {
  for (const value of ['6', '7', '1200']) expect(lapsePeriodError(value, 'months')).toBe('')
  for (const value of ['1', '5', '100']) expect(lapsePeriodError(value, 'years')).toBe('')
  for (const value of ['', '0', '1', '2', '3', '4', '5', '-1', '1201', '1.5', '1e2']) expect(lapsePeriodError(value, 'months')).not.toBe('')
  expect(lapsePeriodError('101', 'years')).not.toBe('')
  expect(lapseRangeLabel('2021-11-01', '2021-11-30', true)).toBe('On or before 30 Nov 2021')
  expect(lapseRangeLabel('2024-02-01', '2024-02-29', false)).toBe('1 Feb 2024 – 29 Feb 2024')
})
