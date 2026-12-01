import { completedSave } from './saveJob'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthGate } from '../auth'
import ReviewModal from '../components/ReviewModal'
import { emptyValues, type DocumentType, type ImportRow } from '../types'

const response = (body: unknown) => new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })
function row(number: number, action: ImportRow['proposed_action']): ImportRow {
  return { row_id: `row-${number}`, row_number: number, values: { ...emptyValues(), policy_number: `P${number}`, policy_holder: `Holder ${number}`, address: `Address ${number}` }, warnings: [], errors: [], proposed_action: action,
    current_version: ['new', 'invalid', 'skipped'].includes(action) ? null : 7,
    changes: action === 'update' ? { mobile: { current: 'OLD', incoming: 'NEW' } } : {},
    conflicting_import_ids: [], requires_decision: ['update', 'conflict', 'invalid', 'archived'].includes(action) }
}
let rows: ImportRow[]
let type: DocumentType
let status: 'preview' | 'committed' | 'discarded'
let submitted: unknown
let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  rows = (['new', 'update', 'unchanged', 'skipped', 'archived', 'invalid', 'conflict'] as const).map((action, i) => row(i + 1, action))
  type = 'nb_statement'; status = 'preview'; submitted = undefined
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/save') && init.method !== 'POST') return response(null)
    if (url.pathname.endsWith('/save')) { submitted = JSON.parse(init.body as string); status = 'committed'; return response(completedSave({ inserted: 0, updated: 1, unchanged: 1, skipped: 5 })) }
    if (url.pathname.endsWith('/discard')) { status = 'discarded'; return response({ id: 'test', status, skipped: rows.length, discarded_at: '2026-11-09T00:00:00Z' }) }
    if (url.pathname.endsWith('/imports/test')) {
      const counts = rows.reduce<Record<string, number>>((current, item) => { current[item.proposed_action] = (current[item.proposed_action] ?? 0) + 1; return current }, {})
      const offset = Number(url.searchParams.get('offset') ?? 0)
      return response({ id: 'test', uploaded_file: { original_filename: 'test.pdf' }, document_type: type, status, total_rows: rows.length, counts, rows: rows.slice(offset, offset + 500), commit_result: status === 'committed' ? { inserted: 0, updated: 1, unchanged: 1, skipped: 5 } : null })
    }
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
async function openReview() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><AuthGate><ReviewModal id="test" onClose={() => {}} notify={() => {}} /></AuthGate></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('group', { name: 'Filter import review by result' })
  return user
}
const filters = () => within(screen.getByRole('group', { name: 'Filter import review by result' }))
const table = () => within(screen.getByRole('table'))

describe('Document review result filters', () => {
  it.each(['nb_statement', 'commission_bill', 'policy_list'] as const)('filters every existing category in %s previews and restores All', async documentType => {
    type = documentType
    const user = await openReview()
    if (documentType === 'policy_list') expect(screen.queryByText('Automatic FC Codes')).not.toBeInTheDocument()
    else expect(screen.getByText('Automatic FC Codes')).toBeInTheDocument()
    for (const [label, number] of [['New', 1], ['Changes', 2], ['Unchanged', 3], ['Skipped', 4], ['Archived', 5], ['Invalid', 6], ['Conflict', 7]] as const) {
      const button = filters().getByRole('button', { name: new RegExp(`^${label}:`) })
      await user.click(button)
      expect(button).toHaveAttribute('aria-pressed', 'true')
      expect(table().getAllByRole('row')).toHaveLength(2)
      expect(table().getByText(`P${number}`)).toBeInTheDocument()
    }
    await user.click(filters().getByRole('button', { name: /^All:/ }))
    expect(table().getAllByRole('row')).toHaveLength(8)
    expect(fetchMock.mock.calls.some(([, init]) => (init as RequestInit)?.method === 'POST')).toBe(false)
  })

  it('preserves decisions across filters and includes hidden rows in confirmation and saving', async () => {
    const user = await openReview()
    await user.click(filters().getByRole('button', { name: /^Changes:/ }))
    await user.selectOptions(screen.getByLabelText('Decision for row 2'), 'skip')
    await user.click(filters().getByRole('button', { name: /^New:/ }))
    await user.selectOptions(screen.getByLabelText('Decision for row 1'), 'skip')
    // Result counts describe the import category, independently of Apply/Skip.
    expect(filters().getByRole('button', { name: /^New:/ })).toHaveTextContent('1')
    await user.click(filters().getByRole('button', { name: /^Changes:/ }))
    expect(screen.getByLabelText('Decision for row 2')).toHaveValue('skip')
    await user.click(screen.getByRole('button', { name: 'Confirm import' }))
    const confirm = within(screen.getByRole('dialog', { name: 'Save this import?' }))
    expect(confirm.getByText(/rows included/)).toHaveTextContent('2 rows included · 5 skipped')
    await user.click(confirm.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(submitted).toEqual({ decisions: [
      { row_id: 'row-1', action: 'skip' }, { row_id: 'row-2', action: 'skip' },
      { row_id: 'row-5', action: 'skip' }, { row_id: 'row-6', action: 'skip' },
      { row_id: 'row-7', action: 'apply', expected_version: 7 },
    ] }))
    expect(filters().getByRole('button', { name: /^All:/ })).toHaveAttribute('aria-pressed', 'true')
  })

  it('resets pagination on category changes and pages through the filtered set', async () => {
    rows = [...Array.from({ length: 30 }, (_, i) => row(i + 1, 'new')), ...Array.from({ length: 30 }, (_, i) => row(i + 31, 'update')), row(61, 'skipped')]
    const user = await openReview()
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    expect(table().queryByText('P1')).not.toBeInTheDocument()
    await user.click(filters().getByRole('button', { name: /^Changes:/ }))
    expect(table().getByText('P31')).toBeInTheDocument()
    expect(screen.getByText('1–25 of 30')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    expect(table().getByText('P60')).toBeInTheDocument()
    expect(table().queryByText('P31')).not.toBeInTheDocument()
    await user.click(filters().getByRole('button', { name: /^Skipped:/ }))
    expect(table().getByText('P61')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled()
    await user.click(filters().getByRole('button', { name: /^All:/ }))
    expect(table().getByText('P1')).toBeInTheDocument()
  })

  it('finds matching rows beyond the first API page', async () => {
    rows = [...Array.from({ length: 500 }, (_, i) => row(i + 1, 'new')), row(501, 'update')]
    const user = await openReview()
    await user.click(filters().getByRole('button', { name: /^Changes:/ }))
    expect(table().getByText('P501')).toBeInTheDocument()
    expect(table().getAllByRole('row')).toHaveLength(2)
    expect(fetchMock.mock.calls.some(([input]) => new URL(input as string, 'http://localhost').searchParams.get('offset') === '500')).toBe(true)
  })

  it('returns to all rows after discarding and filters skipped history without decisions', async () => {
    const user = await openReview()
    await user.click(filters().getByRole('button', { name: /^Changes:/ }))
    await user.click(screen.getByRole('button', { name: 'Discard entire import' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Discard this entire import?' })).getByRole('button', { name: 'Discard import' }))
    await screen.findByText('Entire import discarded.')
    expect(filters().getByRole('button', { name: /^All:/ })).toHaveAttribute('aria-pressed', 'true')
    await user.click(filters().getByRole('button', { name: /^Skipped:/ }))
    expect(table().getAllByRole('row')).toHaveLength(8)
    expect(screen.queryByLabelText('Decision for row 1')).not.toBeInTheDocument()
  })

  it('shows a usable All filter and empty state for a zero-row preview', async () => {
    rows = []
    await openReview()
    expect(filters().getByRole('button', { name: /^All:/ })).toHaveTextContent('0')
    expect(table().getByText('No rows in this category.')).toBeInTheDocument()
  })
})
