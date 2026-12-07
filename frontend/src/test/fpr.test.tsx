import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { completedSave } from './saveJob'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { emptyValues } from '../types'

const values = { ...emptyValues(), policy_number: '000123456', policy_holder: 'Receipt Holder', date_of_birth: '30/07/1990', commencement_date: '15/05/2026', maturity_date: '15/05/2042', term: '016', ppt: '010', sum_assured: '00300000', mode: 'H', address: 'Sample Lane', fup_date: '15/11/2026', agent_code: '0007123R', base_premium: '0013753', total_premium: '0013753' }
const record = { values: { ...emptyValues(), policy_number: 'EXISTING' }, fc_code: 'FC001', metadata: { version: 7, created_at: '', updated_at: '', deleted_at: null, last_import_id: null } }
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
let existing: boolean
let uploadFails: boolean
let submitted: Record<string, unknown> | undefined
let decisions: unknown
let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  existing = false; uploadFails = false; submitted = undefined; decisions = undefined
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/save') && init.method !== 'POST') return response(null)
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'ws', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/agent-codes') || url.pathname.endsWith('/payment-modes')) return response({ items: [] })
    if (url.pathname.endsWith('/fpr-imports')) return response({ files: [{ id: 'file', original_filename: 'receipt.pdf', document_type: 'fpr', status: uploadFails ? 'failed' : 'processed', error_message: uploadFails ? 'Unsupported FPR layout' : null, import_id: uploadFails ? null : 'fpr-test' }] })
    if (url.pathname.endsWith('/imports/fpr-test/save')) { decisions = JSON.parse(init.body as string); return response(completedSave({ inserted: 0, updated: 1, unchanged: 0, skipped: 0 })) }
    if (url.pathname.endsWith('/imports/fpr-test')) return response({ id: 'fpr-test', document_type: 'fpr', status: 'preview', uploaded_file: { original_filename: 'receipt.pdf' }, total_rows: 1, counts: existing ? { update: 1 } : { skipped: 1 }, rows: [{ row_id: 'row-1', row_number: 1, values, warnings: ['FUP day taken from commencement date; verify before saving.'], errors: [], proposed_action: existing ? 'update' : 'skipped', current_version: existing ? 7 : null, changes: existing ? { term: { current: '', incoming: '016' } } : {}, conflicting_import_ids: [], requires_decision: existing, source_details: { fpr: { next_premium_due: '11/2026', mode_of_premium: '6' } } }] })
    if (url.pathname.endsWith('/policies') && init.method === 'POST') { submitted = JSON.parse(init.body as string); return response({ ...record, values: submitted }, 201) }
    if (url.pathname.endsWith('/policies')) return response({ total: 1, items: [record] })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    throw new Error(`Unexpected path ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
async function signIn() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: 'EXISTING' })
  return user
}
const file = () => new File(['%PDF-synthetic'], 'receipt.pdf', { type: 'application/pdf' })

describe('FPR uploads', () => {
  it('autofills blank new-policy fields, keeps typed values, and links the receipt only on save', async () => {
    const user = await signIn()
    await user.click(screen.getByRole('button', { name: 'Add policy' }))
    const form = within(screen.getByRole('dialog', { name: 'Add a policy' }))
    await user.type(form.getByLabelText('Policyholder'), 'Manual Holder')
    await user.upload(form.getByLabelText('FPR PDF'), file())
    await form.findByText('FPR linked to this policy')
    expect(form.getByLabelText('Policyholder')).toHaveValue('Manual Holder')
    expect(form.getByLabelText('Policy number')).toHaveValue('000123456')
    expect(form.getByLabelText('Policy number')).toHaveAttribute('readonly')
    expect(form.getByLabelText('Date of birth')).toHaveValue('1990-07-30')
    expect(form.getByLabelText('FUP date')).toHaveValue('2026-11-15')
    expect(form.getByText(/FUP day taken from commencement/)).toBeInTheDocument()
    expect(form.getByText('Receipt Next Premium Due: 11/2026')).toBeInTheDocument()
    expect(form.getByLabelText('Payment mode')).toHaveValue('H')
    expect(submitted).toBeUndefined()
    await user.click(form.getByRole('button', { name: 'Create policy' }))
    await waitFor(() => expect(submitted).toMatchObject({ fpr_import_id: 'fpr-test', policy_number: '000123456', policy_holder: 'Manual Holder', date_of_birth: '30/07/1990', fup_date: '15/11/2026', f_code: '', agent_code: '0007123R', base_premium: '0013753', total_premium: '0013753' }))
  })

  it.each(['mismatch', 'existing', 'unreadable'])('keeps the form intact for a %s receipt', async failure => {
    const user = await signIn()
    existing = failure === 'existing'; uploadFails = failure === 'unreadable'
    await user.click(screen.getByRole('button', { name: 'Add policy' }))
    const form = within(screen.getByRole('dialog', { name: 'Add a policy' }))
    await user.type(form.getByLabelText('Policyholder'), 'Keep Me')
    if (failure === 'mismatch') await user.type(form.getByLabelText('Policy number'), 'OTHER')
    await user.upload(form.getByLabelText('FPR PDF'), file())
    await form.findByRole('alert')
    expect(form.getByLabelText('Policyholder')).toHaveValue('Keep Me')
    expect(form.getByLabelText('Date of birth')).toHaveValue('')
    expect(form.queryByText('FPR linked to this policy')).not.toBeInTheDocument()
    expect(submitted).toBeUndefined()
  })

  it('supports the separate existing-policy action and confirms versioned blank-field fills', async () => {
    const user = await signIn(); existing = true
    await chooseMenuItem(user, 'Workspace actions', 'Update from FPR')
    const upload = within(await screen.findByRole('dialog', { name: 'Update from FPR' }))
    await user.upload(upload.getByLabelText('Choose PDF files'), file())
    await user.click(upload.getByRole('button', { name: 'Upload 1 PDF' }))
    await user.click(await upload.findByRole('button', { name: 'Review extracted policies' }))
    const review = within(await screen.findByRole('dialog', { name: 'Review policy updates from FPR' }))
    expect(await review.findByText('Fill missing details and advance FUP')).toBeInTheDocument()
    expect(review.queryByText('Automatic FC Codes')).not.toBeInTheDocument()
    await user.click(review.getByRole('button', { name: 'Confirm import' }))
    const confirm = within(screen.getByRole('dialog', { name: 'Save this import?' }))
    expect(confirm.getByText(/Only empty fields on matched/)).toBeInTheDocument()
    await user.click(confirm.getByRole('button', { name: 'Save to policy register' }))
    await waitFor(() => expect(decisions).toEqual({ decisions: [{ row_id: 'row-1', action: 'apply', expected_version: 7 }] }))
    expect(submitted).toBeUndefined()
  })
})
