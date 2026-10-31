import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { currentBusinessYear, yearError } from '../newBusinessYear'
import { emptyValues, type Policy } from '../types'

const record: Policy = {
  values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Asha Sample', commencement_date: '03/01/2026', fup_date: '03/10/2027', total_premium: '00123.00' },
  metadata: { version: 1, created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', deleted_at: null, last_import_id: null },
}
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
let fetchMock: ReturnType<typeof vi.fn>
let businessResponse: () => Response

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-01T09:00:00Z'))
  businessResponse = () => response({ total: 60, unavailable_commencement_count: 1, items: [record] })
  fetchMock = vi.fn(async (input: string) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/new-business')) return businessResponse()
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

function requests() {
  return fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname.endsWith('/new-business'))
}
function latestParams() { return requests().at(-1)!.searchParams }

async function openBusiness() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  await user.click(screen.getByRole('button', { name: 'New Business' }))
  await screen.findByRole('heading', { name: /New business/ })
  return user
}

describe('New Business', () => {
  it('defaults to this calendar year with commencement sorting and no download', async () => {
    const user = await openBusiness()
    await screen.findByRole('button', { name: '000123' })
    expect(latestParams().get('year')).toBe('2026')
    expect(latestParams().get('sort_by')).toBe('commencement_date')
    expect(latestParams().get('include_archived')).toBe('false')
    expect(latestParams().has('date_from')).toBe(false)
    expect(screen.getByRole('button', { name: 'Current year' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('1 Jan 2026 – 31 Dec 2026')).toBeVisible()
    expect(screen.getByText('00123.00')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Commencement date' })).toBeVisible()
    expect(screen.queryByRole('columnheader', { name: /FUP date/ })).not.toBeInTheDocument()
    expect(screen.getByText(/1 policies with blank or unrecognized commencement dates/)).toBeVisible()
    expect(screen.queryByRole('button', { name: /download/i })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '000123' }))
    expect(within(await screen.findByRole('dialog')).getByText('03/01/2026')).toBeVisible()
  })

  it('selects last year and returns to this year, resetting pagination', async () => {
    const user = await openBusiness()
    await screen.findByRole('button', { name: '000123' })
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(latestParams().get('offset')).toBe('25'))
    await user.click(screen.getByRole('button', { name: 'Last year' }))
    await waitFor(() => {
      expect(latestParams().get('year')).toBe('2025')
      expect(latestParams().get('offset')).toBe('0')
    })
    expect(screen.getByRole('button', { name: 'Last year' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Current year' }))
    await waitFor(() => expect(latestParams().get('year')).toBe('2026'))
  })

  it('applies a custom year explicitly and blocks invalid years', async () => {
    const user = await openBusiness()
    await screen.findByRole('button', { name: '000123' })
    const input = screen.getByRole('spinbutton', { name: 'Custom commencement year' })
    const count = requests().length
    for (const value of ['', '0', '10000', '2026.5']) {
      fireEvent.change(input, { target: { value } })
      expect(screen.getByRole('button', { name: 'Apply year' })).toBeDisabled()
      expect(screen.getByRole('alert')).toHaveTextContent('Enter a whole year between 1 and 9999.')
    }
    fireEvent.change(input, { target: { value: '2024' } })
    expect(requests()).toHaveLength(count)
    await user.click(screen.getByRole('button', { name: 'Apply year' }))
    await waitFor(() => expect(latestParams().get('year')).toBe('2024'))
    expect(screen.getByText('1 Jan 2024 – 31 Dec 2024')).toBeVisible()
  })

  it('combines the year with agency, search, mode, commission, archive, and sort filters', async () => {
    const user = await openBusiness()
    await screen.findByRole('button', { name: '000123' })
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    await user.type(screen.getByLabelText('Search policies'), 'Asha')
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    expect(screen.queryByLabelText('FUP date filter')).not.toBeInTheDocument()
    await user.type(screen.getByLabelText('Payment mode filter'), 'YLY')
    await user.selectOptions(screen.getByLabelText('Commission source filter'), 'any')
    await user.click(screen.getByLabelText('Include archived'))
    await user.click(screen.getByRole('button', { name: 'Commencement date' }))
    await waitFor(() => {
      const params = latestParams()
      expect(params.get('year')).toBe('2026')
      expect(params.get('agent_code')).toBe('0007')
      expect(params.get('search')).toBe('Asha')
      expect(params.get('mode')).toBe('YLY')
      expect(params.get('commission_source')).toBe('any')
      expect(params.get('include_archived')).toBe('true')
      expect(params.get('sort_by')).toBe('commencement_date')
      expect(params.get('descending')).toBe('true')
    })
    expect(screen.queryByRole('button', { name: /download/i })).not.toBeInTheDocument()
  })

  it('keeps year controls usable for empty years and server errors', async () => {
    businessResponse = () => response({ total: 0, unavailable_commencement_count: 0, items: [] })
    const user = await openBusiness()
    expect(await screen.findByText('No policies commenced in this year')).toBeVisible()
    businessResponse = () => response({ detail: 'Unable to load new business.' }, 503)
    await user.click(screen.getByRole('button', { name: 'Last year' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load new business.')
    expect(screen.getByRole('button', { name: 'Current year' })).toBeEnabled()
  })
})

it('uses the Indian calendar year and validates whole supported years', () => {
  expect(currentBusinessYear(new Date('2026-12-31T18:29:00Z'))).toBe(2026)
  expect(currentBusinessYear(new Date('2026-12-31T18:30:00Z'))).toBe(2027)
  for (const year of ['1', '2024', '9999']) expect(yearError(year)).toBe('')
  for (const year of ['', '0', '-1', '10000', '2026.5', '2e3']) expect(yearError(year)).not.toBe('')
})
