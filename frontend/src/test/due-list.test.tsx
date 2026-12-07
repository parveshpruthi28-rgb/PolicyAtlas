import { activeAccount } from './accountFixture'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { maximumEndDate, monthRange, rangeError } from '../dueDates'
import { emptyValues, type Policy } from '../types'

const record: Policy = {
  values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Asha Sample', fup_date: '03/10/2026', total_premium: '00123.00' },
  metadata: { version: 1, created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', deleted_at: null, last_import_id: null },
}
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
let fetchMock: ReturnType<typeof vi.fn>
let dueResponse: (url: URL) => Response | Promise<Response>
let familyResponse: (url: URL) => Response
let downloadResponse: (url: URL) => Response
let modesResponse: () => Response

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-10-15T09:00:00Z'))
  familyResponse = () => response({ total: 1, policy_total: 1, unavailable_fup_count: 2, items: [{ id: 'family:F001', fc_code: 'F001', name: 'Asha Sample', policy_count: 1, policies: [record], phones: ['0012345678'], addresses: ['Sample family address'], total_premium: '123.00', premium_unavailable_count: 0 }] })
  dueResponse = () => response({ total: 60, unavailable_fup_count: 2, items: [record] })
  downloadResponse = () => new Response('%PDF-test-file', { headers: { 'Content-Type': 'application/pdf' } })
  modesResponse = () => response({ items: ['M', 'MLY', 'Q', 'H', 'Y', 'YLY', 'SPECIAL'] })
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = vi.fn(() => 'blob:due-list-test')
    static revokeObjectURL = vi.fn()
  })
  fetchMock = vi.fn(async (input: string, _init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/due-list/payment-modes')) return modesResponse()
    if (url.pathname.endsWith('/due-list/download')) return downloadResponse(url)
    if (url.pathname.endsWith('/due-list/families')) return familyResponse(url)
    if (url.pathname.endsWith('/due-list')) return dueResponse(url)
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
  return fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname.endsWith('/due-list'))
}
function latestParams() { return requests().at(-1)!.searchParams }

async function openDueList() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  await user.click(screen.getByRole('button', { name: 'Due List' }))
  await screen.findByRole('heading', { name: /Due list/ })
  await screen.findByRole('button', { name: '000123' })
  await waitFor(() => expect(screen.getByLabelText('Payment mode filter')).toBeEnabled())
  return user
}

describe('Due List', () => {
  it('defaults to the policy statement fields with contacts underneath and no Status', async () => {
    const user = await openDueList()
    const headers = screen.getAllByRole('columnheader').map(header => header.textContent)
    expect(headers).toEqual(['FC Code', 'Policyholder', 'Policy number', 'Total premium', 'Commencement date', 'Plan', 'Term', 'Sum assured', 'Payment mode', 'FUP date', 'Agent code', ''])
    expect(screen.getByRole('row', { name: 'Contact details for policy 000123' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Columns' }))
    expect(screen.getByRole('checkbox', { name: 'Address' })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Mobile' })).toBeChecked()
  })

  it('offers saved payment modes and keeps the selection across family view and PDF download', async () => {
    const user = await openDueList()
    const mode = screen.getByRole('combobox', { name: 'Payment mode filter' })
    expect(mode).toHaveValue('')
    expect(within(mode).getByRole('option', { name: 'SPECIAL' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(latestParams().get('offset')).toBe('25'))
    await user.selectOptions(mode, 'SPECIAL')
    await waitFor(() => {
      expect(latestParams().get('mode')).toBe('SPECIAL')
      expect(latestParams().get('offset')).toBe('0')
    })
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    expect(screen.getAllByLabelText('Payment mode filter')).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: 'Family view' }))
    await screen.findByRole('article', { name: 'Due family F001' })
    const familyUrl = fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).find(url => url.pathname.endsWith('/due-list/families'))!
    expect(familyUrl.searchParams.get('mode')).toBe('SPECIAL')
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    await user.click(screen.getByRole('button', { name: 'Download PDF (.pdf)' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.includes('/due-list/download'))).toBe(true))
    const download = new URL(fetchMock.mock.calls.find(([url]) => url.includes('/due-list/download'))![0], 'http://localhost')
    expect(download.searchParams.get('mode')).toBe('SPECIAL')
    await user.click(screen.getByRole('button', { name: 'Policy view' }))
    expect(screen.getByLabelText('Payment mode filter')).toHaveValue('SPECIAL')
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(latestParams().has('mode')).toBe(false))
    expect(screen.getByLabelText('Payment mode filter')).toHaveValue('')
  })

  it('refreshes payment mode choices for the selected agency and archive setting', async () => {
    const user = await openDueList()
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    await user.click(screen.getByLabelText('Include archived'))
    await waitFor(() => {
      const url = fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname.endsWith('/due-list/payment-modes')).at(-1)!
      expect(url.searchParams.get('agent_code')).toBe('0007')
      expect(url.searchParams.get('include_archived')).toBe('true')
    })
  })

  it('keeps the due list usable when mode choices fail and allows retry', async () => {
    modesResponse = () => response({ detail: 'Unable to load payment modes.' }, 503)
    const user = await openDueList()
    expect(screen.getByRole('alert')).toHaveTextContent('Unable to load payment modes.')
    expect(screen.getByRole('button', { name: '000123' })).toBeVisible()
    expect(screen.getByLabelText('Payment mode filter')).toHaveValue('')
    modesResponse = () => response({ items: ['M', 'Y'] })
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await screen.findByRole('option', { name: 'Y' })
    await user.selectOptions(screen.getByLabelText('Payment mode filter'), 'Y')
    await waitFor(() => expect(latestParams().get('mode')).toBe('Y'))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('downloads all filtered policies using the visible columns and a dated PDF filename', async () => {
    const user = await openDueList()
    let filename = ''
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { filename = this.download })
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    await user.type(screen.getByLabelText('Search policies'), 'Asha')
    await waitFor(() => expect(latestParams().get('search')).toBe('Asha'))
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    await user.selectOptions(screen.getByLabelText('Payment mode filter'), 'YLY')
    await user.selectOptions(screen.getByLabelText('Commission source filter'), 'any')
    await user.click(screen.getByLabelText('Include archived'))
    await user.click(screen.getByRole('button', { name: 'Columns' }))
    await user.click(screen.getByRole('checkbox', { name: 'Plan' }))
    expect(screen.getByRole('checkbox', { name: 'Agent code' })).toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Close column options' }))
    await user.click(screen.getByRole('button', { name: 'FUP date' }))
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(latestParams().get('offset')).toBe('25'))
    await user.click(screen.getByRole('button', { name: 'Custom dates' }))
    fireEvent.change(screen.getByLabelText('FUP end date'), { target: { value: '2026-12-31' } })
    const button = screen.getByRole('button', { name: 'Download PDF (.pdf)' })
    await waitFor(() => expect(button).toBeEnabled())
    await user.click(button)
    await waitFor(() => expect(filename).toBe('PolicyAtlas-Due-List-2026-10-01-to-2026-10-31.pdf'))
    const [url, init] = fetchMock.mock.calls.find(([value]) => value.includes('/due-list/download'))!
    const params = new URL(url, 'http://localhost').searchParams
    expect(params.get('date_from')).toBe('2026-10-01')
    expect(params.get('date_to')).toBe('2026-10-31')
    expect(params.get('agent_code')).toBe('0007')
    expect(params.get('search')).toBe('Asha')
    expect(params.get('mode')).toBe('YLY')
    expect(params.get('commission_source')).toBe('any')
    expect(params.get('include_archived')).toBe('true')
    expect(params.get('sort_by')).toBe('fup_date')
    expect(params.get('descending')).toBe('true')
    expect(params.get('view')).toBe('policy')
    expect(params.has('offset')).toBe(false)
    expect(params.has('limit')).toBe(false)
    expect(params.get('columns')!.split(',')).toContain('agent_code')
    expect(params.get('columns')!.split(',')).not.toContain('plan')
    expect(params.get('columns')!.split(',')).not.toContain('status')
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer test-token')
    expect(URL.createObjectURL).toHaveBeenCalledOnce()
    expect(await screen.findByText('PDF report downloaded for all matching policies.')).toBeVisible()
  })

  it('offers a family view with separate default columns and preserves the date and agency filters', async () => {
    const user = await openDueList()
    expect(screen.getByRole('button', { name: 'Policy view' })).toHaveAttribute('aria-pressed', 'true')
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    await user.type(screen.getByLabelText('Search policies'), 'Asha')
    await waitFor(() => expect(latestParams().get('search')).toBe('Asha'))
    await user.click(screen.getByLabelText('Include archived'))
    await user.click(screen.getByRole('button', { name: 'Family view' }))
    const family = await screen.findByRole('article', { name: 'Due family F001' })
    expect(screen.getByRole('button', { name: 'Family view' })).toHaveAttribute('aria-pressed', 'true')
    const headers = within(family).getAllByRole('columnheader').map(cell => cell.textContent)
    expect(headers).toEqual(['Policyholder', 'Date of birth', 'Policy number', 'Agent code', 'Commencement date', 'Plan', 'Term', 'Sum assured', 'Payment mode', 'FUP date', 'Total premium'])
    expect(within(family).getByText('123.00')).toBeVisible()
    expect(within(family).getByText('Sample family address')).toBeVisible()
    const familyUrl = fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).find(url => url.pathname.endsWith('/due-list/families'))!
    expect(familyUrl.searchParams.get('date_from')).toBe('2026-10-01')
    expect(familyUrl.searchParams.get('agent_code')).toBe('0007')
    expect(familyUrl.searchParams.get('search')).toBe('Asha')
    expect(familyUrl.searchParams.get('include_archived')).toBe('true')
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    await user.click(screen.getByRole('button', { name: 'Download PDF (.pdf)' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.includes('/due-list/download'))).toBe(true))
    const exported = new URL(fetchMock.mock.calls.find(([url]) => url.includes('/due-list/download'))![0], 'http://localhost').searchParams
    expect(exported.get('view')).toBe('family')
    expect(exported.get('columns')!.split(',')).toEqual(['policy_holder', 'date_of_birth', 'policy_number', 'agent_code', 'commencement_date', 'plan', 'term', 'sum_assured', 'mode', 'fup_date', 'total_premium'])
    await user.click(screen.getByRole('button', { name: 'Policy view' }))
    expect(await screen.findByRole('button', { name: '000123' })).toBeVisible()
    expect(screen.getByLabelText('Search policies')).toHaveValue('Asha')
    expect(screen.getByLabelText('Include archived')).toBeChecked()
  })

  it('changes family columns independently from policy view and opens policy details', async () => {
    const user = await openDueList()
    await user.click(screen.getByRole('button', { name: 'Family view' }))
    const family = await screen.findByRole('article', { name: 'Due family F001' })
    await user.click(within(family).getByRole('button', { name: '000123' }))
    expect(await screen.findByRole('dialog')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Close' }))
    await user.click(screen.getByRole('button', { name: 'Columns' }))
    await user.click(screen.getByRole('checkbox', { name: 'Plan' }))
    await user.click(screen.getByRole('button', { name: 'Close column options' }))
    expect(within(family).queryByRole('columnheader', { name: 'Plan' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Policy view' }))
    await user.click(screen.getByRole('button', { name: 'Columns' }))
    expect(screen.getByRole('checkbox', { name: 'Plan' })).toBeChecked()
  })

  it('shows download errors without saving a file and allows retry', async () => {
    const user = await openDueList()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    downloadResponse = () => response({ detail: 'The PDF report could not be generated.' }, 503)
    await user.click(screen.getByRole('button', { name: 'Download PDF (.pdf)' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The PDF report could not be generated.')
    expect(click).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Download PDF (.pdf)' })).toBeEnabled()
    downloadResponse = () => new Response('%PDF-test-file')
    await user.click(screen.getByRole('button', { name: 'Download PDF (.pdf)' }))
    await waitFor(() => expect(click).toHaveBeenCalledOnce())
  })
  it('opens the current month, preserves policy text, and opens policy details', async () => {
    const user = await openDueList()
    expect(latestParams().get('date_from')).toBe('2026-10-01')
    expect(latestParams().get('date_to')).toBe('2026-10-31')
    expect(latestParams().get('sort_by')).toBe('fup_date')
    expect(latestParams().get('include_archived')).toBe('false')
    expect(screen.getByRole('button', { name: 'Current month' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('00123.00')).toBeVisible()
    expect(screen.getByText(/2 policies with blank or unrecognized FUP dates/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: '000123' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('03/10/2026')).toBeVisible()
  })

  it('opens a filtered register from the missing FUP warning and returns to due list', async () => {
    const user = await openDueList()
    await user.click(screen.getByRole('button', { name: 'Review their dates in the policy register.' }))
    await screen.findByRole('heading', { name: /Policy register/ })
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => {
      const url = new URL(String(input), 'http://localhost')
      return url.pathname.endsWith('/policies') && url.searchParams.get('unavailable_fup') === 'true'
    })).toBe(true))
    await user.click(screen.getByRole('button', { name: '000123' }))
    expect(await screen.findByRole('dialog')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Close dialog' }))
    await user.click(screen.getByRole('button', { name: 'Back to due list' }))
    expect(await screen.findByRole('button', { name: 'Current month' })).toBeVisible()
  })

  it('switches to last month and returns pagination to the first page', async () => {
    const user = await openDueList()
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(latestParams().get('offset')).toBe('25'))
    await user.click(screen.getByRole('button', { name: 'Last month' }))
    await waitFor(() => {
      expect(latestParams().get('date_from')).toBe('2026-09-01')
      expect(latestParams().get('date_to')).toBe('2026-09-30')
      expect(latestParams().get('offset')).toBe('0')
    })
    expect(screen.getByRole('button', { name: 'Last month' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Current month' }))
    await waitFor(() => expect(latestParams().get('date_from')).toBe('2026-10-01'))
  })

  it('applies valid custom dates explicitly and prevents ranges over three calendar months', async () => {
    const user = await openDueList()
    await user.click(screen.getByRole('button', { name: 'Custom dates' }))
    const count = requests().length
    fireEvent.change(screen.getByLabelText('FUP start date'), { target: { value: '2026-08-01' } })
    fireEvent.change(screen.getByLabelText('FUP end date'), { target: { value: '2026-11-01' } })
    expect(screen.getByRole('alert')).toHaveTextContent('Date range cannot exceed three calendar months.')
    expect(screen.getByRole('button', { name: 'Apply range' })).toBeDisabled()
    expect(requests()).toHaveLength(count)
    fireEvent.change(screen.getByLabelText('FUP end date'), { target: { value: '2026-10-31' } })
    await user.click(screen.getByRole('button', { name: 'Apply range' }))
    await waitFor(() => {
      expect(latestParams().get('date_from')).toBe('2026-08-01')
      expect(latestParams().get('date_to')).toBe('2026-10-31')
    })
    expect(screen.getByText('1 Aug 2026 – 31 Oct 2026')).toBeVisible()
    fireEvent.change(screen.getByLabelText('FUP start date'), { target: { value: '2026-11-01' } })
    expect(screen.getByRole('alert')).toHaveTextContent('End date must be on or after start date.')
    expect(screen.getByRole('button', { name: 'Apply range' })).toBeDisabled()
    expect(latestParams().get('date_from')).toBe('2026-08-01')
  })

  it('combines dates with agency, search, archive, and chronological sorting', async () => {
    const user = await openDueList()
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    await user.type(screen.getByLabelText('Search policies'), 'Asha')
    await user.click(screen.getByLabelText('Include archived'))
    await user.click(screen.getByRole('button', { name: 'FUP date' }))
    await waitFor(() => {
      const params = latestParams()
      expect(params.get('agent_code')).toBe('0007')
      expect(params.get('search')).toBe('Asha')
      expect(params.get('include_archived')).toBe('true')
      expect(params.get('sort_by')).toBe('fup_date')
      expect(params.get('descending')).toBe('true')
      expect(params.get('date_from')).toBe('2026-10-01')
    })
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    expect(screen.queryByLabelText('FUP date filter')).not.toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Payment mode filter'), 'YLY')
    await waitFor(() => expect(latestParams().get('mode')).toBe('YLY'))
  })

  it('retains rows during pagination and filtering, cancels superseded requests, and replaces stale results', async () => {
    const user = await openDueList()
    await screen.findByRole('button', { name: '000123' })
    const pending: ((value: Response) => void)[] = []
    dueResponse = () => new Promise<Response>(resolve => { pending.push(resolve) })
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    expect(await screen.findByRole('status', { name: 'Updating results' })).toHaveTextContent('Showing previous results')
    expect(screen.getByRole('button', { name: '000123' })).toBeVisible()
    const obsolete = fetchMock.mock.calls.find(([url]) => {
      const parsed = new URL(url, 'http://localhost')
      return parsed.pathname.endsWith('/due-list') && parsed.searchParams.get('offset') === '25'
    })![1].signal as AbortSignal
    await user.selectOptions(screen.getByLabelText('Payment mode filter'), 'Q')
    await waitFor(() => expect(pending).toHaveLength(2))
    expect(obsolete.aborted).toBe(true)
    expect(screen.getByRole('button', { name: '000123' })).toBeVisible()
    pending[1](response({ total: 1, items: [{ ...record, values: { ...record.values, policy_number: '000456' } }] }))
    expect(await screen.findByRole('button', { name: '000456' })).toBeVisible()
    expect(screen.queryByRole('status', { name: 'Updating results' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '000123' })).not.toBeInTheDocument()
    pending[0](response({ total: 60, items: [record] }))
    await waitFor(() => expect(screen.queryByRole('button', { name: '000123' })).not.toBeInTheDocument())
  })

  it('clears previous rows immediately when switching agencies', async () => {
    const user = await openDueList()
    await screen.findByRole('button', { name: '000123' })
    let finish: (value: Response) => void = () => {}
    dueResponse = () => new Promise<Response>(resolve => { finish = resolve })
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    expect(await screen.findByText('Loading policies…')).toBeVisible()
    expect(screen.queryByRole('button', { name: '000123' })).not.toBeInTheDocument()
    expect(screen.queryByRole('status', { name: 'Updating results' })).not.toBeInTheDocument()
    finish(response({ total: 1, items: [{ ...record, values: { ...record.values, policy_number: 'NEW-AGENCY' } }] }))
    expect(await screen.findByRole('button', { name: 'NEW-AGENCY' })).toBeVisible()
  })

  it('shows an empty period with usable controls and displays server failures', async () => {
    dueResponse = () => response({ total: 0, unavailable_fup_count: 0, items: [] })
    const user = await openDueListWithoutRecords()
    expect(await screen.findByText('No policies due in this period')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Download PDF (.pdf)' })).toBeDisabled()
    dueResponse = () => response({ detail: 'Unable to load the due list.' }, 503)
    await user.click(screen.getByRole('button', { name: 'Last month' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Unable to load the due list.')
    expect(screen.getByRole('button', { name: 'Current month' })).toBeEnabled()
  })
})

async function openDueListWithoutRecords() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(<QueryClientProvider client={client}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  await user.click(screen.getByRole('button', { name: 'Due List' }))
  return user
}

describe('Due date calendar boundaries', () => {
  it('uses India time, including month/year changes and leap years', () => {
    expect(monthRange(0, new Date('2026-10-31T19:00:00Z'))).toEqual({ from: '2026-11-01', to: '2026-11-30' })
    expect(monthRange(-1, new Date('2027-01-02T00:00:00Z'))).toEqual({ from: '2026-12-01', to: '2026-12-31' })
    expect(monthRange(-1, new Date('2024-03-02T00:00:00Z'))).toEqual({ from: '2024-02-01', to: '2024-02-29' })
  })
  it('uses the same three-month boundary as the API and rejects missing or invalid dates', () => {
    expect(maximumEndDate('2026-01-01')).toBe('2026-03-31')
    expect(maximumEndDate('2026-10-31')).toBe('2027-01-30')
    expect(rangeError({ from: '2026-01-01', to: '2026-03-31' })).toBe('')
    expect(rangeError({ from: '2026-01-01', to: '2026-04-01' })).toContain('three calendar months')
    expect(rangeError({ from: '', to: '2026-03-31' })).toContain('valid start date')
    expect(rangeError({ from: '2026-02-30', to: '2026-03-31' })).toContain('valid start date')
  })
})
