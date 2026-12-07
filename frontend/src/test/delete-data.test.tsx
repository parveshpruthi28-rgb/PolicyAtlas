import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import DeleteDataModal from '../components/DeleteDataModal'
import { emptyValues } from '../types'

const policy = { fc_code: 'FC001', values: { ...emptyValues(), policy_number: 'KEEP', policy_holder: 'Example' }, metadata: { version: 1, created_at: '', updated_at: '', deleted_at: null, last_import_id: null } }
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
let fetchMock: ReturnType<typeof vi.fn>
let policyTotal: number
let fileTotal: number
let role: string
let deleteResponse: (url: URL) => Response | Promise<Response>
let countFailure: boolean
beforeEach(() => {
  policyTotal = 12; fileTotal = 8; role = 'owner'; countFailure = false
  deleteResponse = url => {
    if (url.pathname.endsWith('/files')) { const removed = fileTotal; fileTotal = 0; return response({ deleted_files: removed }) }
    const removed = policyTotal; policyTotal = 0; return response({ deleted_policies: removed })
  }
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'my-workspace', name: 'My private register', role }] })
    if (init.method === 'DELETE') return deleteResponse(url)
    if (url.pathname.endsWith('/agent-codes')) return response({ items: ['0007'], has_unassigned: false })
    if (url.pathname.endsWith('/policies')) {
      if (countFailure && url.searchParams.get('include_archived') === 'true') return response({ detail: 'Cannot load count' }, 503)
      return response({ total: url.searchParams.has('agent_code') ? 1 : policyTotal, items: policyTotal ? [policy] : [] })
    }
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: fileTotal, items: [] })
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
const deletes = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'DELETE')
async function signIn() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: 'KEEP' })
  return user
}
async function openDeletion(kind: 'policies' | 'files') {
  const user = await signIn()
  if (kind === 'policies') await chooseMenuItem(user, 'Workspace actions', 'Delete Policies')
  else await chooseMenuItem(user, 'Workspace actions', 'Delete all uploaded files…')
  const modal = within(await screen.findByRole('dialog', { name: kind === 'files' ? 'Delete all uploaded files' : 'Delete all policies' }))
  await waitFor(() => expect(modal.getByRole('status')).toHaveTextContent('will be deleted'))
  return { user, modal }
}

describe('Delete workspace data', () => {
  it('deletes policies only after exact confirmation and uses the unfiltered archived-inclusive total', async () => {
    const user = await signIn()
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'code:0007')
    await chooseMenuItem(user, 'Workspace actions', 'Delete Policies')
    const modal = within(await screen.findByRole('dialog', { name: 'Delete all policies' }))
    await waitFor(() => expect(modal.getByRole('status')).toHaveTextContent('12 policies'))
    expect(modal.getByText('Workspace: My private register')).toBeVisible()
    expect(modal.getByText(/including archived policies/)).toBeVisible()
    expect(modal.getByText(/FC Code numbering resets/)).toHaveTextContent('starts at FC001')
    const button = modal.getByRole('button', { name: 'Permanently delete policies' })
    expect(button).toBeDisabled()
    await user.type(modal.getByLabelText('Deletion confirmation'), 'delete_all_policies')
    expect(button).toBeDisabled(); expect(deletes()).toHaveLength(0)
    await user.clear(modal.getByLabelText('Deletion confirmation'))
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_POLICIES')
    await user.click(button)
    await waitFor(() => expect(deletes()).toHaveLength(1))
    const [url, options] = deletes()[0]
    expect(url).toMatch(/\/maintenance\/policies$/)
    expect(JSON.parse(options!.body as string)).toEqual({ confirmation: 'DELETE_ALL_POLICIES', expected_policy_count: 12 })
    expect(new Headers(options!.headers).get('X-Workspace-ID')).toBe('my-workspace')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByRole('status')).toHaveTextContent('12 policies permanently deleted')
    expect(screen.getByLabelText('Agency / Agent code')).toHaveValue('all')
    expect(fileTotal).toBe(8)
  })

  it('deletes PDFs and import history independently while keeping saved policies', async () => {
    const { user, modal } = await openDeletion('files')
    expect(modal.getByText(/Saved policies and their change history remain/)).toBeVisible()
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_FILES')
    await user.click(modal.getByRole('button', { name: 'Permanently delete uploaded files' }))
    await waitFor(() => expect(deletes()).toHaveLength(1))
    expect(JSON.parse(deletes()[0][1]!.body as string)).toEqual({ confirmation: 'DELETE_ALL_FILES', expected_file_count: 8 })
    expect(deletes()[0][0]).toMatch(/\/maintenance\/files$/)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'KEEP' })).toBeVisible()
    expect(policyTotal).toBe(12)
  })

  it('cancels without sending a delete request', async () => {
    const { user, modal } = await openDeletion('policies')
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_POLICIES')
    await user.click(modal.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(deletes()).toHaveLength(0)
  })

  it('blocks stale-count retries until the count is refreshed and confirmation is typed again', async () => {
    deleteResponse = () => { fileTotal = 9; return response({ detail: 'File count has changed; review all uploads before deleting' }, 409) }
    const { user, modal } = await openDeletion('files')
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_FILES')
    await user.click(modal.getByRole('button', { name: 'Permanently delete uploaded files' }))
    await modal.findByRole('alert')
    expect(deletes()).toHaveLength(1)
    expect(modal.getByLabelText('Deletion confirmation')).toHaveValue('')
    expect(modal.getByLabelText('Deletion confirmation')).toBeDisabled()
    await user.click(modal.getByRole('button', { name: 'Refresh count and review again' }))
    await waitFor(() => expect(modal.getByRole('status')).toHaveTextContent('9 uploaded files'))
    expect(modal.getByRole('button', { name: 'Permanently delete uploaded files' })).toBeDisabled()
    deleteResponse = () => response({ deleted_files: 9 })
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_FILES')
    await user.click(modal.getByRole('button', { name: 'Permanently delete uploaded files' }))
    await waitFor(() => expect(deletes()).toHaveLength(2))
    expect(JSON.parse(deletes()[1][1]!.body as string).expected_file_count).toBe(9)
  })

  it('does not retry an uncertain storage failure automatically', async () => {
    deleteResponse = () => response({ detail: 'File cleanup did not finish' }, 503)
    const { user, modal } = await openDeletion('files')
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_FILES')
    await user.click(modal.getByRole('button', { name: 'Permanently delete uploaded files' }))
    await modal.findByRole('alert')
    expect(modal.getByText(/may already have removed some PDFs/)).toBeVisible()
    expect(modal.getByRole('button', { name: 'Permanently delete uploaded files' })).toBeDisabled()
    expect(deletes()).toHaveLength(1)
  })

  it('keeps the dialog open and prevents duplicate requests while deletion is running', async () => {
    let finish!: (result: Response) => void
    deleteResponse = () => new Promise(resolve => { finish = resolve })
    const { user, modal } = await openDeletion('policies')
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_POLICIES')
    await user.click(modal.getByRole('button', { name: 'Permanently delete policies' }))
    expect(modal.getByRole('button', { name: 'Deleting…' })).toBeDisabled()
    expect(modal.getByRole('button', { name: 'Cancel' })).toBeDisabled()
    await user.keyboard('{Escape}')
    expect(screen.getByRole('dialog')).toBeVisible()
    expect(deletes()).toHaveLength(1)
    finish(response({ deleted_policies: 12 }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('disables deletion for an empty file library', async () => {
    fileTotal = 0
    const { modal } = await openDeletion('files')
    expect(modal.getByRole('status')).toHaveTextContent('There is nothing to delete')
    expect(modal.getByLabelText('Deletion confirmation')).toBeDisabled()
    expect(modal.getByRole('button', { name: 'Permanently delete uploaded files' })).toBeDisabled()
    expect(deletes()).toHaveLength(0)
  })

  it('blocks deletion if loading the count fails', async () => {
    countFailure = true
    const user = await signIn()
    await chooseMenuItem(user, 'Workspace actions', 'Delete Policies')
    const modal = within(await screen.findByRole('dialog', { name: 'Delete all policies' }))
    await modal.findByRole('alert')
    expect(modal.getByLabelText('Deletion confirmation')).toBeDisabled()
    expect(modal.getByRole('button', { name: 'Permanently delete policies' })).toBeDisabled()
    expect(deletes()).toHaveLength(0)
  })

  it('clears typed confirmation if the reviewed count changes', async () => {
    const user = userEvent.setup()
    const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
    render(<QueryClientProvider client={cache}><DeleteDataModal kind="files" onClose={() => {}} onDeleted={() => {}} /></QueryClientProvider>)
    const modal = within(screen.getByRole('dialog'))
    await waitFor(() => expect(modal.getByRole('status')).toHaveTextContent('8 uploaded files'))
    await user.type(modal.getByLabelText('Deletion confirmation'), 'DELETE_ALL_FILES')
    fileTotal = 9
    await cache.invalidateQueries()
    await waitFor(() => expect(modal.getByRole('status')).toHaveTextContent('9 uploaded files'))
    expect(modal.getByLabelText('Deletion confirmation')).toHaveValue('')
    expect(modal.getByRole('button', { name: 'Permanently delete uploaded files' })).toBeDisabled()
    expect(deletes()).toHaveLength(0)
  })

  it('hides delete actions from viewers', async () => {
    role = 'viewer'
    await signIn()
    expect(screen.queryByLabelText('Workspace actions')).not.toBeInTheDocument()
    expect(deletes()).toHaveLength(0)
  })
})
