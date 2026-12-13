import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { completedSave } from './saveJob'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { emptyValues, type ImportRow, type Policy, type UploadedFile } from '../types'
import { validateFiles } from '../components/UploadModal'
import { monthRange } from '../dueDates'

const record: Policy = {
  values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Asha Sample', mode: 'YLY', total_premium: '00123.00', mobile: '0012345678', address: '12 Green Lane\nSample Town', fup_date: '01/02/2027' },
  metadata: { version: 7, created_at: '2026-10-01T10:00:00Z', updated_at: '2026-10-01T10:00:00Z', deleted_at: null, last_import_id: null },
}
const uploaded: UploadedFile = { id: 'file-1', original_filename: 'statement.pdf', uploaded_at: '2026-10-01T10:00:00Z', byte_size: 1000, status: 'processed', error_message: null, duplicate_of_id: null, import_id: 'import-1', has_original: true, uploaded_by: 'test' }
const row: ImportRow = { row_id: 'actual-row-id', row_number: 1, values: { ...record.values, policy_holder: 'Asha Updated' }, warnings: [], errors: [], proposed_action: 'update', current_version: 7, changes: { policy_holder: { current: 'Asha Sample', incoming: 'Asha Updated' } }, requires_decision: true, conflicting_import_ids: [] }
const jsonResponse = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
type Handler = (url: URL, init: RequestInit) => Response | undefined
let custom: Handler
let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  custom = () => undefined
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/save') && init.method !== 'POST') return jsonResponse(null)
    const response = custom(url, init); if (response) return response
    if (url.pathname.endsWith('/commission-imports/latest')) return jsonResponse({ file: null, committed_at: null, row_count: 0 })
    if (url.pathname.endsWith('/account')) return jsonResponse(activeAccount)
    if (url.pathname.endsWith('/workspaces')) return jsonResponse({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/payment-modes')) return jsonResponse({ items: ['YLY'] })
    if (url.pathname.endsWith('/overview')) return jsonResponse({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/agent-codes')) return jsonResponse({ items: ['0007', 'B02'], has_unassigned: true })
    if (url.pathname.endsWith('/policies') && !init.method) return jsonResponse({ total: 1, active_total: 1, due_this_month: 0, items: [record] })
    if (url.pathname.endsWith('/policies/000123')) return jsonResponse(record)
    if (url.pathname.endsWith('/uploaded-files')) return jsonResponse({ total: 1, items: [uploaded] })
    if (url.pathname.endsWith('/history')) return jsonResponse({ items: [] })
    if (url.pathname.endsWith('/imports/import-1')) return jsonResponse({ id: 'import-1', uploaded_file: uploaded, status: 'preview', total_rows: 1, counts: { update: 1 }, rows: [row], commit_result: null })
    throw new Error(`Unexpected API call: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
async function openWorkspace() {
  const user = userEvent.setup()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  return user
}
describe('Policy workspace', () => {
  it('shows the last saved commission bill and opens its import', async () => {
    custom = url => url.pathname.endsWith('/commission-imports/latest') ? jsonResponse({ file: { ...uploaded, original_filename: 'CM-November.pdf' }, committed_at: '2026-11-30T10:00:00Z', row_count: 87 }) : undefined
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Upload Commission Bill' }))
    const recent = await screen.findByRole('region', { name: 'Last imported commission bill' })
    expect(await within(recent).findByText('CM-November.pdf')).toBeVisible()
    expect(within(recent).getByText(/Imported .*87 policies/)).toBeVisible()
    await user.click(within(recent).getByRole('button', { name: 'View import' }))
    expect(await screen.findByRole('dialog', { name: 'Review your extracted policies' })).toBeVisible()
  })
  it('shows an empty commission history without blocking file selection', async () => {
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Upload Commission Bill' }))
    expect(await screen.findByText('No commission bill imported yet.')).toBeVisible()
    expect(screen.getByLabelText('Choose PDF files')).toBeEnabled()
  })
  it('shows approval management only for an account administrator', async () => {
    custom = url => {
      if (url.pathname.endsWith('/account')) return jsonResponse({ ...activeAccount, is_admin: true, full_name: 'Register Owner' })
      if (url.pathname.endsWith('/admin/users')) return jsonResponse({ items: [], total: 0 })
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'User approvals' }))
    expect(await screen.findByRole('dialog', { name: 'User approvals' })).toBeVisible()
    expect(await screen.findByText('No accounts to review')).toBeVisible()
  })
  it('opens the account register directly without workspace or member controls', async () => {
    await openWorkspace()
    expect(screen.getByText('My workspace')).toBeVisible()
    expect(screen.queryByText('Private · Policy management')).not.toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Workspace' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /new workspace|create workspace|members/i })).not.toBeInTheDocument()
    expect(screen.queryByText('Workspace owner')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'User approvals' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('columnheader').map(header => header.textContent)).toEqual(['FC Code', 'Policy number', 'Policyholder', 'Date of birth', 'Commencement date', 'PT/PPT', 'FUP date', 'Sum assured', 'Payment mode', 'Premium', 'Status', ''])
    const contact = screen.getByRole('row', { name: 'Contact details for policy 000123' })
    expect(contact).toHaveTextContent('12 Green Lane Sample Town')
    expect(contact).toHaveTextContent('Mobile0012345678')
    const calls = fetchMock.mock.calls.filter(([url]) => !url.endsWith('/workspaces') && !url.endsWith('/account'))
    expect(calls.length).toBeGreaterThan(0)
    expect(calls.every(([, init]) => new Headers(init.headers).get('X-Workspace-ID') === 'workspace-a')).toBe(true)
    expect(fetchMock.mock.calls.some(([url, init]) => url.endsWith('/workspaces') && init.method === 'POST' || url.includes('/workspace-members'))).toBe(false)
  })
  it('honors read-only access without displaying membership controls', async () => {
    custom = url => url.pathname.endsWith('/workspaces') ? jsonResponse({ items: [{ id: 'workspace-a', name: 'Shared register', role: 'viewer' }] }) : undefined
    const user = await openWorkspace()
    expect(screen.queryByRole('button', { name: 'Members' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Import options')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add policy' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Upload NB Statement' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '000123' }))
    expect(await screen.findByRole('dialog')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Save changes' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Archive policy' })).not.toBeInTheDocument()
  })
  it('sends server-side search, filters, and pagination while preserving displayed text', async () => {
    const user = await openWorkspace()
    expect(screen.getByText('00123.00')).toBeVisible()
    await user.type(screen.getByLabelText('Search policies'), 'Asha')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('search') === 'Asha')).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    await user.type(screen.getByLabelText('Payment mode filter'), 'YLY')
    await user.type(screen.getByLabelText('FUP date filter'), '01/02/2027')
    await user.selectOptions(screen.getByLabelText('Rows per page'), '50')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => {
      const p = new URL(url, 'http://localhost').searchParams
      return p.get('mode') === 'YLY' && p.get('fup_date') === '01/02/2027' && p.get('limit') === '50' && p.get('offset') === '0'
    })).toBe(true))
  })
  it('loads overview cards with one summary request and no list requests for counts', async () => {
    await openWorkspace()
    await waitFor(() => expect(within(screen.getByText('Active records').closest('article')!).getByText('1')).toBeVisible())
    const urls = fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost'))
    expect(urls.filter(url => url.pathname.endsWith('/overview'))).toHaveLength(1)
    expect(urls.some(url => url.searchParams.has('count_active'))).toBe(false)
    expect(urls.some(url => url.pathname.endsWith('/policies') && url.searchParams.get('limit') === '1')).toBe(false)
    expect(urls.some(url => url.pathname.endsWith('/uploaded-files'))).toBe(false)
  })
  it('shares the agency selection across policy search, family totals, and overview while leaving files unfiltered', async () => {
    custom = url => {
      if (url.pathname.endsWith('/overview')) return jsonResponse({ records: 30, all: 35, active: url.searchParams.has('without_agent_code') ? 0 : url.searchParams.has('agent_code') ? 2 : 7, due: url.searchParams.has('without_agent_code') ? 0 : url.searchParams.has('agent_code') ? 1 : 4, files: 1 })
      if (url.pathname.endsWith('/policies')) return jsonResponse({ total: url.searchParams.get('include_archived') === 'true' ? 35 : 30, active_total: url.searchParams.has('without_agent_code') ? 0 : url.searchParams.has('agent_code') ? 2 : 7, due_this_month: url.searchParams.has('without_agent_code') ? 0 : url.searchParams.has('agent_code') ? 1 : 4, items: [record] })
      if (url.pathname.endsWith('/due-list')) return jsonResponse({ total: 4, items: [record] })
      if (url.pathname.endsWith('/families')) return jsonResponse({ total: 12, items: [{ id: 'family:F001', fc_code: 'F001', policy_count: 1, matching_policy_count: 1, total_premium: url.searchParams.has('without_agent_code') ? '45.00' : '123.00', premium_unavailable_count: 0, policies: [{ ...record, matches_search: true, matched_fields: ['policy_holder'] }] }] })
    }
    const user = await openWorkspace()
    const metric = (label: string) => within(screen.getByText(label).closest('article')!)
    await waitFor(() => expect(metric('Active records').getByText('7')).toBeVisible())
    expect(metric('Total policies').getByText('35')).toBeVisible()
    expect(screen.queryByText('Archived records')).not.toBeInTheDocument()
    const dueCard = () => within(screen.getByRole('button', { name: 'Due this month — open Due List' }))
    expect(dueCard().getByText('4')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Policies 30' })).toBeVisible()
    const selector = screen.getByRole('combobox', { name: 'Agency / Agent code' })
    await waitFor(() => expect(selector).toBeEnabled())
    expect(selector).toHaveValue('all')
    await user.type(screen.getByLabelText('Search policies'), 'Asha')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('search') === 'Asha')).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    await user.type(screen.getByLabelText('Payment mode filter'), 'YLY')
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await user.selectOptions(selector, 'code:0007')
    await waitFor(() => expect(metric('Active records').getByText('2')).toBeVisible())
    expect(dueCard().getByText('1')).toBeVisible()
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => {
      const u = new URL(url, 'http://localhost'); return u.pathname.endsWith('/policies') && u.searchParams.get('agent_code') === '0007' && u.searchParams.get('offset') === '0' && u.searchParams.get('search') === 'Asha' && u.searchParams.get('mode') === 'YLY'
    })).toBe(true))
    expect(fetchMock.mock.calls.some(([url]) => { const u = new URL(url, 'http://localhost'); return u.pathname.endsWith('/overview') && u.searchParams.get('agent_code') === '0007' })).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    expect(await screen.findByText('123.00')).toBeVisible()
    await user.type(screen.getByLabelText('Search families'), 'Asha')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => { const u = new URL(url, 'http://localhost'); return u.pathname.endsWith('/families') && u.searchParams.get('search') === 'Asha' && u.searchParams.get('agent_code') === '0007' })).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await user.selectOptions(selector, 'unassigned')
    expect(screen.queryByRole('region', { name: 'Workspace overview' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Workspace actions')).not.toBeInTheDocument()
    expect(await screen.findByText('45.00')).toBeVisible()
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => { const u = new URL(url, 'http://localhost'); return u.pathname.endsWith('/families') && u.searchParams.get('without_agent_code') === 'true' && !u.searchParams.has('agent_code') && u.searchParams.get('offset') === '0' && u.searchParams.get('search') === 'Asha' })).toBe(true))
    await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
    expect(await screen.findByText('statement.pdf')).toBeVisible()
    expect(screen.queryByText('Agency workspace')).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([url]) => new URL(url, 'http://localhost').pathname.endsWith('/uploaded-files')).every(([url]) => { const u = new URL(url, 'http://localhost'); return !u.searchParams.has('agent_code') && !u.searchParams.has('without_agent_code') })).toBe(true)
    await user.selectOptions(selector, 'all')
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => { const u = new URL(url, 'http://localhost'); return u.pathname.endsWith('/families') && !u.searchParams.has('agent_code') && !u.searchParams.has('without_agent_code') })).toBe(true))
    await user.click(screen.getByRole('button', { name: /^Policies/ }))
    await user.click(screen.getByRole('button', { name: 'Due this month — open Due List' }))
    expect(await screen.findByRole('button', { name: 'Current month' })).toHaveAttribute('aria-pressed', 'true')
    const range = monthRange()
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => {
      const u = new URL(url, 'http://localhost')
      return u.pathname.endsWith('/due-list') && u.searchParams.get('date_from') === range.from && u.searchParams.get('date_to') === range.to
    })).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Last month' }))
    await user.click(screen.getByRole('button', { name: /^Policies/ }))
    await user.click(screen.getByRole('button', { name: 'Due this month — open Due List' }))
    expect(await screen.findByRole('button', { name: 'Current month' })).toHaveAttribute('aria-pressed', 'true')
  })
  it('uploads policy lists through Actions and reviews address-only changes with automatic skips', async () => {
    let submitted: unknown
    let uploadedAddress = false
    custom = (url, init) => {
      if (url.pathname.endsWith('/address-imports') && init.method === 'POST') { uploadedAddress = true; return jsonResponse({ files: [{ ...uploaded, document_type: 'policy_list', status: 'processed' }] }) }
      if (url.pathname.endsWith('/imports/import-1') && !init.method) return jsonResponse({ id: 'import-1', status: 'preview', document_type: 'policy_list', uploaded_file: uploaded, total_rows: 2, counts: { update: 1, skipped: 1 }, rows: [
        { ...row, values: { ...record.values, address: 'New postal address' }, current_address: 'Old postal address', changes: { address: { current: 'Old postal address', incoming: 'New postal address' } } },
        { ...row, row_id: 'unmatched', row_number: 2, values: { ...record.values, policy_number: '999999', address: 'Unmatched address' }, current_version: null, proposed_action: 'skipped', requires_decision: false, changes: {}, warnings: ['Policy number not found'] },
      ] })
      if (url.pathname.endsWith('/save')) { submitted = JSON.parse(init.body as string); return jsonResponse(completedSave({ id: 'import-1', status: 'committed', inserted: 0, updated: 1, unchanged: 0, skipped: 1 })) }
    }
    const user = await openWorkspace()
    await chooseMenuItem(user, 'Workspace actions', 'Update addresses')
    expect(screen.getByRole('dialog', { name: 'Update addresses from Policy List' })).toBeVisible()
    await user.upload(screen.getByLabelText('Choose PDF files'), new File(['%PDF-test'], 'policy-list.pdf', { type: 'application/pdf' }))
    await user.click(screen.getByRole('button', { name: 'Upload 1 PDF' }))
    await user.click(await screen.findByRole('button', { name: 'Review address updates' }))
    expect(uploadedAddress).toBe(true)
    expect(await screen.findByRole('dialog', { name: 'Review address updates' })).toBeVisible()
    expect(screen.getByText('Old postal address')).toBeVisible()
    expect(screen.getByText('New postal address')).toBeVisible()
    expect(screen.getByLabelText('Decision for row 2')).toHaveValue('skip')
    expect(within(screen.getByLabelText('Decision for row 2')).queryByRole('option', { name: 'Apply' })).not.toBeInTheDocument()
    expect(submitted).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Confirm import' }))
    expect(screen.getByText('Only addresses will be updated. No policies will be created; all other fields stay unchanged.')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(submitted).toEqual({ decisions: [{ row_id: 'actual-row-id', action: 'apply', expected_version: 7 }] }))
    expect(await screen.findByText('0 added · 1 updated · 0 unchanged · 1 skipped')).toBeVisible()
  })
  it('creates policies with string values including leading zeros', async () => {
    let created: unknown
    custom = (url, init) => { if (url.pathname.endsWith('/policies') && init.method === 'POST') { created = JSON.parse(init.body as string); return jsonResponse(record, 201) } }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Add policy' }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByLabelText(/Policy number/), '000999')
    await user.type(within(dialog).getByLabelText('Total premium'), '00025.00')
    await user.type(within(dialog).getByLabelText('Mobile'), '0012345')
    await user.click(within(dialog).getByRole('button', { name: 'Create policy' }))
    await waitFor(() => expect(created).toMatchObject({ policy_number: '000999', total_premium: '00025.00', mobile: '0012345' }))
    expect(typeof (created as Record<string, unknown>).total_premium).toBe('string')
  })
  it('adds miscellaneous policies under Others before that agency has any saved records', async () => {
    let saved: Policy | undefined
    custom = (url, init) => {
      if (url.pathname.endsWith('/agent-codes')) return jsonResponse({ items: saved ? ['0007', 'Others'] : ['0007'], has_unassigned: true })
      if (url.pathname.endsWith('/policies') && init.method === 'POST') {
        saved = { values: JSON.parse(init.body as string), metadata: { ...record.metadata, version: 1 } }
        return jsonResponse(saved, 201)
      }
      if (url.pathname.endsWith('/policies') && url.searchParams.get('agent_code') === 'Others') return jsonResponse({ total: saved ? 1 : 0, items: saved ? [saved] : [] })
    }
    const user = await openWorkspace()
    const selector = screen.getByLabelText('Agency / Agent code')
    await user.selectOptions(selector, 'code:Others')
    await screen.findByText('A fresh start for your policies')
    expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('agent_code') === 'Others')).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Add policy' }))
    const dialog = screen.getByRole('dialog', { name: 'Add a policy' })
    expect(within(dialog).getByLabelText('Agent code')).toHaveValue('Others')
    await user.type(within(dialog).getByLabelText(/Policy number/), 'MISC001')
    await user.type(within(dialog).getByLabelText('Policyholder'), 'Miscellaneous customer')
    await user.click(within(dialog).getByRole('button', { name: 'Create policy' }))
    expect(await screen.findByRole('button', { name: 'MISC001' })).toBeVisible()
    expect(saved?.values).toMatchObject({ policy_number: 'MISC001', agent_code: 'Others', policy_holder: 'Miscellaneous customer' })
    expect(selector).toHaveValue('code:Others')
    await waitFor(() => expect(within(selector).getAllByRole('option', { name: 'Others' })).toHaveLength(1))
  })
  it('offers Others in the agency dropdown and keeps existing policy codes when editing', async () => {
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Add policy' }))
    const input = screen.getByLabelText('Agent code') as HTMLSelectElement
    expect(input).toHaveValue('')
    expect(Array.from(input.options).map(option => option.value)).toContain('Others')
    await user.click(screen.getByRole('button', { name: 'Close' }))
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:Others')
    await user.click(await screen.findByRole('button', { name: '000123' }))
    await user.click(screen.getByRole('button', { name: 'Edit policy' }))
    expect(screen.getByLabelText('Agent code')).toHaveValue(record.values.agent_code)
  })
  it('closes a prefilled Others form without treating the preset as an unsaved edit', async () => {
    const user = await openWorkspace()
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:Others')
    await user.click(screen.getByRole('button', { name: 'Add policy' }))
    expect(screen.getByLabelText('Agent code')).toHaveValue('Others')
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
  it('uses the saved version for edits and provides recovery after a concurrent edit', async () => {
    let patched: unknown
    custom = (url, init) => {
      if (url.pathname.endsWith('/policies/000123') && init.method === 'PATCH') { patched = JSON.parse(init.body as string); return jsonResponse({ detail: { message: 'Policy has changed; refresh before saving', current_version: 8 } }, 409) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'View policy 000123' }))
    await user.click(screen.getByRole('button', { name: 'Edit policy' }))
    const premium = screen.getByLabelText('Total premium')
    await user.clear(premium); await user.type(premium, '00050.00')
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Policy has changed')
    expect(patched).toEqual({ expected_version: 7, values: { total_premium: '00050.00' } })
    custom = (url, init) => url.pathname.endsWith('/policies/000123') && !init.method ? jsonResponse({ ...record, values: { ...record.values, total_premium: '00999' }, metadata: { ...record.metadata, version: 8 } }) : undefined
    await user.click(screen.getByRole('button', { name: 'Refresh latest record' }))
    await waitFor(() => expect(screen.getByLabelText('Total premium')).toHaveValue('00999'))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
  it('requires confirmation to archive and sends the current version', async () => {
    let archiveUrl = ''
    custom = (url, init) => { if (init.method === 'DELETE') { archiveUrl = url.toString(); return jsonResponse(record) } }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'View policy 000123' }))
    await user.click(screen.getByRole('button', { name: 'Archive policy' }))
    expect(archiveUrl).toBe('')
    await user.click(within(screen.getByRole('dialog', { name: 'Archive this policy?' })).getByRole('button', { name: 'Archive policy' }))
    await waitFor(() => expect(archiveUrl).toContain('expected_version=7'))
    expect(await screen.findByRole('status')).toHaveTextContent('Policy archived')
  })
  it('searches uploaded filenames and status on the server', async () => {
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
    expect(await screen.findByText('statement.pdf')).toBeVisible()
    await user.type(screen.getByLabelText('Search uploaded files'), 'statement')
    await user.selectOptions(screen.getByLabelText('File status filter'), 'failed')
    await user.selectOptions(screen.getByLabelText('Document type filter'), 'commission_bill')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => {
      const u = new URL(url, 'http://localhost'); return u.pathname.endsWith('/uploaded-files') && u.searchParams.get('search') === 'statement' && u.searchParams.get('status') === 'failed' && u.searchParams.get('document_type') === 'commission_bill'
    })).toBe(true))
  })
  it('uploads multiple PDFs and commits updates only after explicit review using actual row IDs', async () => {
    let form: FormData | undefined; let body: unknown
    custom = (url, init) => {
      if (url.pathname.endsWith('/commission-imports') && init.method === 'POST') { form = init.body as FormData; return jsonResponse({ files: [uploaded, { ...uploaded, id: 'file-2', original_filename: 'invalid.pdf', status: 'failed', import_id: null, error_message: 'Unsupported PDF table format' }] }) }
      if (url.pathname.endsWith('/save')) { body = JSON.parse(init.body as string); return jsonResponse(completedSave({ inserted: 0, updated: 1, unchanged: 0, skipped: 0 })) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Upload Commission Bill' }))
    await user.upload(screen.getByLabelText('Choose PDF files'), [new File(['%PDF-1'], 'one.pdf', { type: 'application/pdf' }), new File(['%PDF-2'], 'two.pdf', { type: 'application/pdf' })])
    await user.click(screen.getByRole('button', { name: 'Upload 2 PDFs' }))
    expect(await screen.findByText('Unsupported PDF table format')).toBeVisible()
    expect(form?.getAll('files')).toHaveLength(2)
    await user.click(screen.getByRole('button', { name: 'Review extracted policies' }))
    const confirm = await screen.findByRole('button', { name: 'Confirm import' })
    expect(confirm).toBeEnabled()
    expect(screen.getByLabelText('Decision for row 1')).toHaveValue('apply')
    await user.click(confirm)
    expect(body).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(body).toEqual({ decisions: [{ row_id: 'actual-row-id', action: 'apply', expected_version: 7 }] }))
    expect(await screen.findByText('Everything is accounted for.')).toBeVisible()
  })
  it('clears private policy data from the UI on sign out', async () => {
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByLabelText('Local development token')).toBeVisible()
    expect(screen.queryByText('Asha Sample')).not.toBeInTheDocument()
  })
  it('explains commission values preserved during NB review and saves only the eligible change', async () => {
    let submitted: unknown
    const protectedRow: ImportRow = {
      ...row, values: { ...record.values, policy_holder: 'Commission name', mobile: 'NEW MOBILE' },
      changes: { mobile: { current: record.values.mobile, incoming: 'NEW MOBILE' } },
      preserved_commission_fields: {
        policy_holder: { current: 'Commission name', incoming: 'Ignored NB name' },
        ppt: { current: '', incoming: '015' },
        fup_date: { current: record.values.fup_date, incoming: '01/01/2030' },
      },
    }
    custom = (url, init) => {
      if (url.pathname.endsWith('/imports/import-1')) return jsonResponse({ id: 'import-1', uploaded_file: uploaded, document_type: 'nb_statement', status: 'preview', total_rows: 1, counts: { update: 1 }, rows: [protectedRow], commit_result: null })
      if (url.pathname.endsWith('/save')) { submitted = JSON.parse(init.body as string); return jsonResponse(completedSave({ inserted: 0, updated: 1, unchanged: 0, skipped: 0 })) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
    await user.click(await screen.findByRole('button', { name: 'Review import' }))
    expect(await screen.findByText('Commission values take priority')).toBeVisible()
    await user.click(screen.getByRole('button', { name: '1 changes' }))
    expect(screen.getByRole('heading', { name: 'Commission fields preserved' })).toBeVisible()
    const ignored = screen.getByText('Ignored NB name').closest('tr')!
    expect(ignored).toHaveTextContent('Commission name')
    const blank = screen.getByText('015').closest('tr')!
    expect(blank).toHaveTextContent('Premium paying term')
    expect(blank).toHaveTextContent('(empty)')
    expect(screen.getByRole('columnheader', { name: 'To save' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Back to review' }))
    await user.click(screen.getByRole('button', { name: 'Confirm import' }))
    expect(submitted).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(submitted).toEqual({ decisions: [{ row_id: 'actual-row-id', action: 'apply', expected_version: 7 }] }))
  })
  it('lets users skip default updates and automatically skips archived and invalid rows', async () => {
    let submitted: unknown
    custom = (url, init) => {
      if (url.pathname.endsWith('/imports/import-1')) return jsonResponse({ id: 'import-1', uploaded_file: uploaded, status: 'preview', total_rows: 5, counts: { update: 1, archived: 1, invalid: 1, new: 1, unchanged: 1 }, rows: [
        row,
        { ...row, row_id: 'archived', row_number: 2, proposed_action: 'archived' },
        { ...row, row_id: 'invalid', row_number: 3, proposed_action: 'invalid', current_version: null },
        { ...row, row_id: 'new', row_number: 4, proposed_action: 'new', current_version: null, requires_decision: false, changes: {} },
        { ...row, row_id: 'unchanged', row_number: 5, proposed_action: 'unchanged', requires_decision: false, changes: {} },
      ], commit_result: null })
      if (url.pathname.endsWith('/save')) { submitted = JSON.parse(init.body as string); return jsonResponse(completedSave({ inserted: 1, updated: 0, unchanged: 1, skipped: 3 })) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
    await user.click(await screen.findByRole('button', { name: 'Review import' }))
    await screen.findByLabelText('Decision for row 5')
    expect(screen.getByLabelText('Decision for row 1')).toHaveValue('apply')
    for (const number of [2, 3]) {
      const select = screen.getByLabelText(`Decision for row ${number}`)
      expect(select).toHaveValue('skip')
      expect(within(select).queryByRole('option', { name: 'Apply' })).not.toBeInTheDocument()
    }
    expect(screen.getByLabelText('Decision for row 4')).toHaveValue('apply')
    expect(screen.getByLabelText('Decision for row 5')).toHaveValue('apply')
    expect(screen.getByText('3 rows included · 2 skipped')).toBeVisible()
    await user.selectOptions(screen.getByLabelText('Decision for row 1'), 'skip')
    expect(screen.getByText('2 rows included · 3 skipped')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Confirm import' }))
    expect(submitted).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(submitted).toEqual({ decisions: [
      { row_id: 'actual-row-id', action: 'skip' }, { row_id: 'archived', action: 'skip' }, { row_id: 'invalid', action: 'skip' },
    ] }))
  })
  it('opens a fresh review for an already uploaded PDF when policies are missing', async () => {
    let saved: unknown
    custom = (url, init) => {
      if (url.pathname.endsWith('/commission-imports') && init.method === 'POST') return jsonResponse({ files: [{ ...uploaded, id: 'reupload', duplicate_of_id: 'original-file', import_id: 'reimport' }] })
      if (url.pathname.endsWith('/imports/reimport')) return jsonResponse({ id: 'reimport', uploaded_file: uploaded, status: 'preview', total_rows: 1, counts: { new: 1 }, rows: [{ ...row, proposed_action: 'new', current_version: null, changes: {}, requires_decision: false }], commit_result: null })
      if (url.pathname.endsWith('/imports/reimport/save')) { saved = JSON.parse(init.body as string); return jsonResponse(completedSave({ inserted: 1, updated: 0, unchanged: 0, skipped: 0 })) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Upload Commission Bill' }))
    await user.upload(screen.getByLabelText('Choose PDF files'), new File(['%PDF'], 'statement.pdf', { type: 'application/pdf' }))
    await user.click(screen.getByRole('button', { name: 'Upload 1 PDF' }))
    expect(await screen.findByText(/A fresh review has been created/)).toBeVisible()
    expect(saved).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Review extracted policies' }))
    const confirm = await screen.findByRole('button', { name: 'Confirm import' })
    expect(confirm).toBeEnabled()
    await user.click(confirm)
    expect(saved).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(saved).toEqual({ decisions: [] }))
    expect(await screen.findByText('Everything is accounted for.')).toBeVisible()
  })
  it('loads review rows beyond the first API page before allowing an import to save', async () => {
    let committed: unknown
    custom = (url, init) => {
      if (url.pathname.endsWith('/imports/import-1')) {
        const later = { ...row, row_id: 'row-on-second-page', row_number: 501 }
        const first = Array.from({ length: 500 }, (_, index) => ({ ...row, row_id: `new-${index}`, row_number: index + 1, values: { ...row.values, policy_number: `NEW-${index}` }, proposed_action: 'new', current_version: null, changes: {}, requires_decision: false }))
        return jsonResponse({ id: 'import-1', uploaded_file: uploaded, status: 'preview', total_rows: 501, counts: { new: 500, update: 1 }, rows: url.searchParams.get('offset') === '500' ? [later] : first, commit_result: null })
      }
      if (url.pathname.endsWith('/save')) { committed = JSON.parse(init.body as string); return jsonResponse(completedSave({ inserted: 500, updated: 1, unchanged: 0, skipped: 0 })) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
    await user.click(await screen.findByRole('button', { name: 'Review import' }))
    expect(await screen.findByRole('group', { name: 'Filter import review by result' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Confirm import' })).toBeEnabled()
    expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('offset') === '500')).toBe(true)
    await user.click(screen.getByRole('button', { name: 'Confirm import' }))
    await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(committed).toEqual({ decisions: [{ row_id: 'row-on-second-page', action: 'apply', expected_version: 7 }] }))
  })
  it('restores an archived policy with confirmation and its current version', async () => {
    let restored: unknown
    custom = (url, init) => {
      if (url.pathname.endsWith('/agent-codes')) return jsonResponse({ items: ['0007', 'B02'], has_unassigned: true })
    if (url.pathname.endsWith('/policies') && !init.method) return jsonResponse({ total: 1, items: [{ ...record, metadata: { ...record.metadata, deleted_at: '2026-10-02T10:00:00Z' } }] })
      if (url.pathname.endsWith('/restore')) { restored = JSON.parse(init.body as string); return jsonResponse(record) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'View policy 000123' }))
    expect(screen.queryByRole('button', { name: 'Edit policy' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Restore policy' }))
    expect(restored).toBeUndefined()
    await user.click(within(screen.getByRole('dialog', { name: 'Restore this policy?' })).getByRole('button', { name: 'Restore policy' }))
    await waitFor(() => expect(restored).toEqual({ expected_version: 7 }))
  })
  it('discards every row across API pages after confirmation and keeps a read-only history', async () => {
    let discarded = false
    let discardCalls = 0
    const receipt = { id: 'import-1', status: 'discarded', skipped: 501, discarded_at: '2026-10-24T10:00:00Z' }
    custom = (url, init) => {
      if (url.pathname.endsWith('/imports/import-1/discard') && init.method === 'POST') { discardCalls++; discarded = true; return jsonResponse(receipt) }
      if (url.pathname.endsWith('/uploaded-files')) return jsonResponse({ total: 1, items: [{ ...uploaded, status: discarded ? 'discarded' : 'processed', import_status: discarded ? 'discarded' : 'preview' }] })
      if (url.pathname.endsWith('/imports/import-1')) {
        const start = Number(url.searchParams.get('offset') || 0)
        return jsonResponse({ id: 'import-1', uploaded_file: uploaded, status: discarded ? 'discarded' : 'preview', total_rows: 501, counts: { update: 501 }, rows: Array.from({ length: start ? 1 : 500 }, (_, index) => ({ ...row, row_id: `row-${start + index}`, row_number: start + index + 1 })), commit_result: null, discard_result: discarded ? receipt : null })
      }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
    await user.click(await screen.findByRole('button', { name: 'Review import' }))
    const discardButton = await screen.findByRole('button', { name: 'Discard entire import' })
    await waitFor(() => expect(discardButton).toBeEnabled())
    await user.click(discardButton)
    let dialog = screen.getByRole('dialog', { name: 'Discard this entire import?' })
    expect(dialog).toHaveTextContent('All 501 policy rows will be skipped')
    expect(discardCalls).toBe(0)
    await user.click(within(dialog).getByRole('button', { name: 'Keep reviewing' }))
    expect(discardCalls).toBe(0)
    await user.click(discardButton)
    dialog = screen.getByRole('dialog', { name: 'Discard this entire import?' })
    await user.click(within(dialog).getByRole('button', { name: 'Discard import' }))
    expect(await screen.findByText('Entire import discarded.')).toBeVisible()
    expect(discardCalls).toBe(1)
    expect(screen.queryByRole('button', { name: 'Confirm import' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Decision for row 1')).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([url, init]) => new URL(url, 'http://localhost').pathname.endsWith('/save') && init.method === 'POST')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Close' }))
    await user.selectOptions(screen.getByLabelText('File status filter'), 'discarded')
    await user.click(await screen.findByRole('button', { name: 'View import' }))
    expect(await screen.findByText('Entire import discarded.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Discard entire import' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Confirm import' })).not.toBeInTheDocument()
  })
  it('recovers when another user saves an import before it can be discarded', async () => {
    let savedElsewhere = false
    custom = (url) => {
      if (url.pathname.endsWith('/discard')) { savedElsewhere = true; return jsonResponse({ detail: 'Only a pending import can be discarded; saved policies are not affected' }, 409) }
      if (url.pathname.endsWith('/imports/import-1') && savedElsewhere) return jsonResponse({ id: 'import-1', uploaded_file: uploaded, status: 'committed', total_rows: 1, counts: { unchanged: 1 }, rows: [row], commit_result: { inserted: 1, updated: 0, unchanged: 0, skipped: 0 } })
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
    await user.click(await screen.findByRole('button', { name: 'Review import' }))
    await user.click(await screen.findByRole('button', { name: 'Discard entire import' }))
    await user.click(screen.getByRole('button', { name: 'Discard import' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Only a pending import can be discarded')
    await user.click(screen.getByRole('button', { name: 'Refresh preview' }))
    expect(await screen.findByText('Everything is accounted for.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Discard entire import' })).not.toBeInTheDocument()
  })
  it('uses the commission endpoint, shows grouped installments and older-date warnings, and requires review', async () => {
    let submitted: unknown
    const commission: ImportRow = { ...row, values: { ...row.values, fup_date: '01/05/2026' }, proposed_action: 'conflict', warnings: ['Incoming FUP date is older than the saved date.'], source_details: { selected_serial: 2, selected_page: 1, selected_adjustment_date: '03/02/2026', conflicting_fields: ['policy_holder'], fup_calculation: { source_due_date: '01/02/2026', adjustment_date: '03/02/2026', payment_mode: 'QLY', effective_fup_date: '01/05/2026', reason: 'Adj.Date is present: DueDt 01/02/2026 + 3 month(s), using saved payment mode QLY.' }, source_rows: [
      { serial: 1, page: 1, adjustment_date: '', values: { ...record.values, plan: '0836', ppt: '015', fup_date: '01/01/2026' } },
      { serial: 2, page: 1, adjustment_date: '03/02/2026', values: { ...row.values, plan: '0836', ppt: '015', fup_date: '01/02/2026' } },
    ] } }
    custom = (url, init) => {
      if (url.pathname.endsWith('/commission-imports') && init.method === 'POST') return jsonResponse({ files: [{ ...uploaded, document_type: 'commission_bill' }] })
      if (url.pathname.endsWith('/imports/import-1')) return jsonResponse({ id: 'import-1', uploaded_file: uploaded, document_type: 'commission_bill', status: 'preview', total_rows: 1, source_totals: { source_rows: 2 }, counts: { conflict: 1 }, rows: [commission], commit_result: null })
      if (url.pathname.endsWith('/save')) { submitted = JSON.parse(init.body as string); return jsonResponse(completedSave({ inserted: 0, updated: 1, unchanged: 0, skipped: 0 })) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Upload Commission Bill' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('Only Agency Commission - Details is used')
    await user.upload(screen.getByLabelText('Choose PDF files'), new File(['%PDF'], 'bill.pdf', { type: 'application/pdf' }))
    await user.click(screen.getByRole('button', { name: 'Upload 1 PDF' }))
    await user.click(await screen.findByRole('button', { name: 'Review extracted policies' }))
    expect(await screen.findByText('Commission bill · 2 detail rows → 1 policies')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Confirm import' })).toBeEnabled()
    expect(screen.getByLabelText('Decision for row 1')).toHaveValue('apply')
    await user.click(screen.getByRole('button', { name: '1 changes' }))
    expect(await screen.findByText('Incoming FUP date is older than the saved date.')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Source installments · selected row 2, page 1' })).toBeVisible()
    expect(screen.getByText('Latest due date · selected')).toBeVisible()
    expect(screen.getByRole('heading', { name: 'FUP date calculation' })).toBeVisible()
    expect(screen.getByText('Adj.Date is present: DueDt 01/02/2026 + 3 month(s), using saved payment mode QLY.')).toBeVisible()
    expect(screen.getByText('FUP to save').parentElement).toHaveTextContent('01/05/2026')
    expect(screen.getByText('Source DueDt').parentElement).toHaveTextContent('01/02/2026')
    expect(screen.getByRole('columnheader', { name: 'Adj.Date' })).toBeVisible()
    expect(screen.getByRole('columnheader', { name: 'Plan / PPT' })).toBeVisible()
    expect(screen.getAllByText('0836 / 015')).toHaveLength(2)
    await user.click(screen.getByRole('button', { name: 'Back to review' }))
    await user.click(screen.getByRole('button', { name: 'Confirm import' }))
    expect(submitted).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(submitted).toEqual({ decisions: [{ row_id: 'actual-row-id', action: 'apply', expected_version: 7 }] }))
    expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').pathname.endsWith('/commission-imports'))).toBe(true)
    expect(fetchMock.mock.calls.some(([url, init]) => new URL(url, 'http://localhost').pathname.endsWith('/imports') && init.method === 'POST')).toBe(false)
  })
  it('shows both persistent commission flags and filters policies by commission source', async () => {
    custom = (url, init) => url.pathname.endsWith('/policies') && !init.method ? jsonResponse({ total: 1, items: [{ ...record, metadata: { ...record.metadata, created_from_commission_bill: 'yes', updated_from_commission_bill: 'yes' } }] }) : undefined
    const user = await openWorkspace()
    expect(screen.getByText('Commission: created')).toBeVisible()
    expect(screen.getByText('Commission: updated')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Filters' }))
    await user.selectOptions(screen.getByLabelText('Commission source filter'), 'any')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('commission_source') === 'any')).toBe(true))
    await user.click(screen.getByRole('button', { name: 'View policy 000123' }))
    expect(within(screen.getByRole('dialog')).getByText('Commission: created')).toBeVisible()
    expect(within(screen.getByRole('dialog')).getByText('Commission: updated')).toBeVisible()
  })
  it('shows whole families, highlights search matches, and edits a relative using the existing policy form', async () => {
    let patched: unknown
    const moved = false
    const matched = { ...record, values: { ...record.values, f_code: 'F001' }, matches_search: true, matched_fields: ['policy_holder'] }
    const relative = { ...record, values: { ...record.values, policy_number: '000456', policy_holder: 'Ravi Relative', f_code: 'F001' }, matches_search: false, matched_fields: [] }
    custom = (url, init) => {
      if (url.pathname.endsWith('/families')) return jsonResponse({ total: moved ? 2 : 1, items: [
        { id: 'family:F001', fc_code: 'F001', policy_count: moved ? 1 : 2, matching_policy_count: 1, policies: moved ? [matched] : [matched, relative] },
        ...(moved ? [{ id: 'family:F002', fc_code: 'F002', policy_count: 1, matching_policy_count: 0, policies: [{ ...relative, values: { ...relative.values, f_code: 'F002' } }] }] : []),
      ] })
      if (url.pathname.endsWith('/policies/000456') && init.method === 'PATCH') { patched = JSON.parse(init.body as string); return jsonResponse(relative) }
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    await user.type(screen.getByLabelText('Search families'), 'Asha')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('search') === 'Asha')).toBe(true))
    const family = await screen.findByRole('article', { name: 'Family F001' })
    expect(within(family).getByText('Asha Sample')).toBeVisible()
    expect(within(family).getByText('Ravi Relative')).toBeVisible()
    expect(within(family).getByText('Matched: Policyholder')).toBeVisible()
    expect(within(family).getByText('Family policy')).toBeVisible()
    expect(within(family).getByRole('button', { name: '000123' }).closest('tr')).toHaveClass('family-match')
    expect(within(family).getByRole('button', { name: '000456' }).closest('tr')).not.toHaveClass('family-match')
    await user.click(within(family).getByRole('button', { name: 'View policy 000456' }))
    await user.click(screen.getByRole('button', { name: 'Edit policy' }))
    await user.clear(screen.getByLabelText('Imported F Code'))
    await user.type(screen.getByLabelText('Imported F Code'), 'F002')
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(patched).toEqual({ expected_version: 7, values: { f_code: 'F002' } }))
    expect(await screen.findByRole('article', { name: 'Family F001' })).toHaveTextContent('Ravi Relative')
  })
  it('shows exact family premium totals and clearly labels incomplete totals', async () => {
    custom = url => url.pathname.endsWith('/families') ? jsonResponse({ total: 3, items: [
      { id: 'family:F001', fc_code: 'F001', policy_count: 2, matching_policy_count: 1, total_premium: '9007199254740993.301', premium_unavailable_count: 0, policies: [{ ...record, matches_search: true, matched_fields: [] }] },
      { id: 'family:F002', fc_code: 'F002', policy_count: 3, matching_policy_count: 0, total_premium: '1234.50', premium_unavailable_count: 1, policies: [{ ...record, matches_search: false, matched_fields: [] }] },
      { id: 'policy:000456', fc_code: null, policy_count: 1, matching_policy_count: 0, total_premium: '0.00', premium_unavailable_count: 1, policies: [{ ...record, values: { ...record.values, policy_number: '000456' }, matches_search: false, matched_fields: [] }] },
    ] }) : undefined
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    const family = await screen.findByRole('article', { name: 'Family F001' })
    expect(within(family).getByText('9,007,199,254,740,993.301')).toBeVisible()
    expect(within(family).queryByText(/Partial total/)).not.toBeInTheDocument()
    const partial = screen.getByRole('article', { name: 'Family F002' })
    expect(within(partial).getByText('1,234.50')).toBeVisible()
    expect(within(partial).getByText('1 policy without numeric premium · Partial total')).toBeVisible()
    const unavailable = screen.getByRole('article', { name: 'No FC Code · 000456' })
    expect(within(unavailable).getByText('1 policy without numeric premium · Total unavailable')).toBeVisible()
    expect(unavailable.querySelector('.family-premium strong')).toHaveTextContent('—')
  })
  it('sends family search, archive inclusion, and family pagination to the backend', async () => {
    custom = (url) => url.pathname.endsWith('/families') ? jsonResponse({ total: 6, items: [{ id: 'family:F001', fc_code: 'F001', policy_count: 1, matching_policy_count: 1, policies: [{ ...record, matches_search: true, matched_fields: ['email'] }] }] }) : undefined
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    await user.type(screen.getByLabelText('Search families'), 'asha@example.com')
    await user.click(screen.getByLabelText('Include archived'))
    await user.selectOptions(screen.getByLabelText('Families per page'), '5')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => {
      const u = new URL(url, 'http://localhost')
      return u.pathname.endsWith('/families') && u.searchParams.get('search') === 'asha@example.com' && u.searchParams.get('include_archived') === 'true' && u.searchParams.get('limit') === '5'
    })).toBe(true))
    await user.click(await screen.findByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => {
      const u = new URL(url, 'http://localhost')
      return u.pathname.endsWith('/families') && u.searchParams.get('offset') === '5'
    })).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Clear family search' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => {
      const u = new URL(url, 'http://localhost')
      return u.pathname.endsWith('/families') && u.searchParams.get('search') === '' && u.searchParams.get('offset') === '0' && u.searchParams.get('limit') === '5'
    })).toBe(true))
  })
  it('keeps blank-code records separate and supports empty family results and retry', async () => {
    let failed = true
    custom = (url) => {
      if (!url.pathname.endsWith('/families')) return
      if (failed) return jsonResponse({ detail: 'Database is unavailable' }, 503)
      if (url.searchParams.get('search')) return jsonResponse({ total: 0, items: [] })
      return jsonResponse({ total: 2, items: ['000123', '000456'].map(number => ({ id: `policy:${number}`, fc_code: null, policy_count: 1, matching_policy_count: 0, policies: [{ ...record, values: { ...record.values, policy_number: number }, matches_search: false, matched_fields: [] }] })) })
    }
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Database is unavailable')
    failed = false
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('article', { name: 'No FC Code · 000123' })).toBeVisible()
    expect(screen.getByRole('article', { name: 'No FC Code · 000456' })).toBeVisible()
    await user.type(screen.getByLabelText('Search families'), 'missing')
    expect(await screen.findByText('No matching families')).toBeVisible()
    expect(screen.queryByRole('article', { name: 'No FC Code · 000123' })).not.toBeInTheDocument()
  })
})
describe('Upload boundaries', () => {
  it('rejects non-PDFs, oversized files, and combined limits before upload', () => {
    expect(validateFiles([new File(['x'], 'notes.txt')])).toMatch(/PDF files only/)
    const big = new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'big.pdf')
    expect(validateFiles([big])).toMatch(/10 MB/)
    const ten = new File([new Uint8Array(10 * 1024 * 1024)], 'ten.pdf')
    expect(validateFiles([ten, ten, ten, ten])).toMatch(/30 MB/)
    expect(validateFiles(Array.from({ length: 11 }, () => ten))).toMatch(/at most 10/)
  })
})


it('opens the read-only late fee calculator from workspace Actions', async () => {
  const user = await openWorkspace()
  await chooseMenuItem(user, 'Workspace actions', 'Late fee calculator')
  const dialog = await screen.findByRole('dialog', { name: 'Late fee calculator' })
  expect(within(dialog).getByLabelText('Late fee payment mode')).toBeVisible()
  expect(within(dialog).queryByRole('button', { name: /Save|Mark as paid/ })).not.toBeInTheDocument()
  await user.click(within(dialog).getByRole('button', { name: /^Close$/ }))
  expect(screen.queryByRole('dialog', { name: 'Late fee calculator' })).not.toBeInTheDocument()
})
