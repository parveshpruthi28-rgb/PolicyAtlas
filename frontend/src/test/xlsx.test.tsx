import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { completedSave } from './saveJob'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import App from '../App'
import { emptyValues } from '../types'
import { validateFiles } from '../components/UploadModal'

const values = { ...emptyValues(), policy_number: '000123456', policy_holder: 'Excel Person', base_premium: '001234.50', total_premium: '001234.50', mode: 'M' }
const saved = { fc_code: 'FC001', values, metadata: { version: 1, created_at: '', updated_at: '', deleted_at: null, last_import_id: null } }
const file = { id: 'xlsx-file', original_filename: 'policy-list.xlsx', uploaded_at: '', byte_size: 200, status: 'processed', error_message: null, duplicate_of_id: null, import_id: 'xlsx-import', document_type: 'xlsx', has_original: true, uploaded_by: 'test' }
const response = (data: unknown) => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
let fetchMock: ReturnType<typeof vi.fn>
let committed: boolean
let uploadBody: FormData | undefined
let commitBody: unknown
beforeEach(() => {
  committed = false; uploadBody = undefined; commitBody = undefined
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/save') && init.method !== 'POST') return response(null)
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'private-workspace', name: 'Register', role: 'owner' }] })
    if (url.pathname.endsWith('/agent-codes')) return response({ items: [], has_unassigned: false })
    if (url.pathname.endsWith('/policies')) return response({ total: committed ? 1 : 0, items: committed ? [saved] : [] })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 1, items: [file] })
    if (url.pathname.endsWith('/xlsx-imports') && init.method === 'POST') { uploadBody = init.body as FormData; return response({ files: [file] }) }
    if (url.pathname.endsWith('/imports/xlsx-import/save')) { committed = true; commitBody = JSON.parse(init.body as string); return response(completedSave({ inserted: 1, updated: 0, unchanged: 0, skipped: 0 })) }
    if (url.pathname.endsWith('/imports/xlsx-import')) return response({ id: 'xlsx-import', status: committed ? 'committed' : 'preview', document_type: 'xlsx', uploaded_file: file, total_rows: 1, counts: { new: 1 }, rows: [{ row_id: 'excel-row', row_number: 1, values, warnings: ['Invalid date left blank'], errors: [], proposed_action: 'new', current_version: null, changes: {}, requires_decision: false, conflicting_import_ids: [], source_details: { xlsx: { sheet: 'Policy List Report', row: 6, source_values: values } } }], commit_result: committed ? { inserted: 1, updated: 0, unchanged: 0, skipped: 0 } : null })
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
async function signIn() {
  const user = userEvent.setup()
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByLabelText('Import options')
  return user
}

it('uploads XLSX from Actions and reviews both premiums and source row before saving', async () => {
  const user = await signIn()
  await chooseMenuItem(user, 'Import options', 'Excel Policy Import')
  const modal = within(await screen.findByRole('dialog', { name: 'Upload Excel policy list' }))
  expect(modal.getByText('Maximum 2,500 policies · 2 MB per file.')).toBeVisible()
  const source = new File(['PK-test'], 'policy-list.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })
  await user.upload(modal.getByLabelText('Choose XLSX files'), source)
  await user.click(modal.getByRole('button', { name: 'Upload 1 XLSX file' }))
  await modal.findByRole('button', { name: 'Review extracted policies' })
  expect((uploadBody!.get('files') as File).name).toBe('policy-list.xlsx')
  expect(committed).toBe(false)
  await user.click(modal.getByRole('button', { name: 'Review extracted policies' }))
  const review = within(await screen.findByRole('dialog', { name: 'Review your extracted policies' }))
  expect(review.queryByText('Excel policy import')).not.toBeInTheDocument()
  expect(review.queryByText('Automatic FC Codes')).not.toBeInTheDocument()
  await review.findByText('Excel Person')
  await user.click(review.getByRole('button', { name: 'View details' }))
  expect(await screen.findByText('Worksheet: Policy List Report · Row 6')).toBeVisible()
  const detail = within(screen.getAllByRole('dialog').at(-1)!)
  expect(detail.getByText('Base premium')).toBeVisible()
  expect(detail.getByText('Total premium')).toBeVisible()
  expect(detail.getAllByText('001234.50')).toHaveLength(2)
  await user.click(detail.getByRole('button', { name: 'Back to review' }))
  await user.click(review.getByRole('button', { name: 'Confirm import' }))
  await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
  await waitFor(() => expect(commitBody).toEqual({ decisions: [] }))
  await screen.findByText('Everything is accounted for.')
})

it('lists Excel files with an XLSX badge and an Excel type filter', async () => {
  const user = await signIn()
  await user.click(screen.getByRole('button', { name: /Uploaded files/ }))
  expect(await screen.findByText('policy-list.xlsx')).toBeVisible()
  expect(screen.getByText('XLSX')).toBeVisible()
  await user.selectOptions(screen.getByLabelText('Document type filter'), 'xlsx')
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => new URL(url, 'http://localhost').searchParams.get('document_type') === 'xlsx')).toBe(true))
})

it('keeps XLSX and PDF selection separate and enforces upload size limits', () => {
  const excel = new File(['x'], 'policies.xlsx')
  const pdf = new File(['x'], 'policies.pdf')
  expect(validateFiles([excel], 'xlsx')).toBeNull()
  expect(validateFiles([excel, excel], 'xlsx')).toMatch(/one XLSX file at a time/)
  expect(validateFiles([new File([new Uint8Array(2 * 1024 * 1024 + 1)], 'large.xlsx')], 'xlsx')).toMatch(/2 MB or smaller/)
  expect(validateFiles([pdf], 'xlsx')).toMatch(/XLSX files only/)
  expect(validateFiles([excel])).toMatch(/PDF files only/)
  expect(validateFiles(Array(11).fill(excel), 'xlsx')).toMatch(/one XLSX file at a time/)
})
