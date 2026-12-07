import { activeAccount } from './accountFixture'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { emptyValues, policyStatusLabels, type ManualStatus, type Policy, type PolicyStatus } from '../types'

const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
let records: Policy[]
let submitted: { expected_version?: number; values?: Record<string, string>; manual_status?: ManualStatus } | undefined
let fail: boolean
beforeEach(() => {
  submitted = undefined; fail = false
  records = (Object.keys(policyStatusLabels) as PolicyStatus[]).map((status, index) => ({
    values: { ...emptyValues(), policy_number: `P${index}`, policy_holder: `Holder ${index}`, mobile: '00123' },
    metadata: { version: 7, created_at: '', updated_at: '', deleted_at: null, last_import_id: null, manual_status: status === 'surrender' || status === 'death_claim' ? status : null },
    status, status_label: policyStatusLabels[status], status_reason: 'Status calculated using saved dates.',
  }))
  vi.stubGlobal('fetch', vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/agent-codes') || url.pathname.endsWith('/payment-modes')) return response({ items: [] })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    if (url.pathname.endsWith('/policies') && init.method === 'POST') {
      const { manual_status, ...values } = JSON.parse(init.body as string)
      submitted = JSON.parse(init.body as string)
      const policy = { ...records[0], values, status: manual_status ?? 'active', metadata: { ...records[0].metadata, manual_status } }
      records.push(policy)
      return response(policy, 201)
    }
    if (url.pathname.endsWith('/policies')) return response({ total: records.length, items: records })
    const number = url.pathname.split('/').at(-1)
    const index = records.findIndex(record => record.values.policy_number === number)
    if (index >= 0) {
      if (init.method === 'PATCH') {
        submitted = JSON.parse(init.body as string)
        if (fail) return response({ detail: 'Policy has changed; refresh before saving' }, 409)
        const status: PolicyStatus = submitted?.manual_status ?? 'maturity'
        records[index] = { ...records[index], values: { ...records[index].values, ...submitted?.values }, status, status_label: policyStatusLabels[status], metadata: { ...records[index].metadata, version: 8, manual_status: submitted?.manual_status ?? null } }
      }
      return response(records[index])
    }
    throw new Error(`Unexpected request: ${url.pathname}`)
  }))
})
async function openWorkspace() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: 'P0' })
  return user
}

describe('Policy business status', () => {
  it('replaces Record with Status and shows all calculated and manual labels', async () => {
    await openWorkspace()
    expect(screen.getByRole('columnheader', { name: 'Status' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Record' })).not.toBeInTheDocument()
    Object.values(policyStatusLabels).forEach((label, index) => {
      expect(screen.getByRole('button', { name: `P${index}` }).closest('tr')).toHaveTextContent(label)
    })
  })

  it('saves a manual choice and policy edits together using the reviewed version', async () => {
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'P0' }))
    await user.click(screen.getByRole('button', { name: 'Edit policy' }))
    const form = within(screen.getByRole('dialog'))
    await user.click(form.getByRole('radio', { name: 'Surrender' }))
    await user.clear(form.getByLabelText('Mobile')); await user.type(form.getByLabelText('Mobile'), '00999')
    await user.click(form.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(submitted).toEqual({ expected_version: 7, values: { mobile: '00999' }, manual_status: 'surrender' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'P0' }).closest('tr')).toHaveTextContent('Surrender')
  })

  it('lets an existing manual choice return to Automatic with no policy-field edits', async () => {
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'P4' }))
    await user.click(screen.getByRole('button', { name: 'Edit policy' }))
    expect(screen.getByRole('radio', { name: 'Surrender' })).toBeChecked()
    await user.click(screen.getByRole('radio', { name: 'Automatic' }))
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(submitted).toEqual({ expected_version: 7, values: {}, manual_status: null }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'P4' }).closest('tr')).toHaveTextContent('Maturity')
  })

  it('refreshes the saved manual choice after a concurrent update', async () => {
    fail = true
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'P0' }))
    await user.click(screen.getByRole('button', { name: 'Edit policy' }))
    await user.click(screen.getByRole('radio', { name: 'Surrender' }))
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Policy has changed; refresh before saving')
    records[0] = { ...records[0], status: 'death_claim', metadata: { ...records[0].metadata, version: 8, manual_status: 'death_claim' } }
    await user.click(screen.getByRole('button', { name: 'Refresh latest record' }))
    await waitFor(() => expect(screen.getByRole('radio', { name: 'Death claim' })).toBeChecked())
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
  })

  it('allows a new policy to start with a manual status', async () => {
    const user = await openWorkspace()
    await user.click(screen.getByRole('button', { name: 'Add policy' }))
    await user.type(screen.getByLabelText('Policy number'), 'NEW')
    await user.click(screen.getByRole('radio', { name: 'Death claim' }))
    await user.click(screen.getByRole('button', { name: 'Create policy' }))
    await waitFor(() => expect(submitted).toMatchObject({ policy_number: 'NEW', manual_status: 'death_claim' }))
    expect((await screen.findByRole('button', { name: 'NEW' })).closest('tr')).toHaveTextContent('Death claim')
  })

  it('shows archiving separately from the business status', async () => {
    records[1].metadata.deleted_at = '2026-11-09T00:00:00Z'
    await openWorkspace()
    const row = screen.getByRole('button', { name: 'P1' }).closest('tr')!
    expect(row).toHaveTextContent('Fully paid up')
    expect(row).toHaveTextContent('Archived')
  })
})
