import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import App from '../App'

const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const reviewed = { sha256: 'a'.repeat(64), created_at: '2026-11-20T00:00:00Z', source_workspace: 'Original register', source_workspace_id: 'source-id', target_workspace: 'My register', policies: 12, archived: 2, family_heads: 3, can_restore: true, reason: null as string | null, excluded: [] }
let previewResult: typeof reviewed
let restoreBody: FormData | undefined
let previewBody: FormData | undefined
let restoreError: boolean
let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  previewResult = { ...reviewed }; restoreBody = undefined; previewBody = undefined; restoreError = false
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const path = new URL(input, 'http://localhost').pathname
    if (path.endsWith('/workspaces')) return response({ items: [{ id: 'own-register', name: 'My register', role: 'owner' }] })
    if (path.endsWith('/agent-codes')) return response({ items: [], has_unassigned: false })
    if (path.endsWith('/policies') || path.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    if (path.endsWith('/register-backups/status')) return response({ last_attempt_at: null, last_success_at: null, status: null, error_message: null })
    if (path.endsWith('/register-backups/download')) return new Response('zip bytes', { headers: { 'Content-Type': 'application/zip' } })
    if (path.endsWith('/register-backups/preview')) { previewBody = init.body as FormData; return response(previewResult) }
    if (path.endsWith('/register-backups/restore')) { restoreBody = init.body as FormData; return restoreError ? response({ detail: 'Register changed. Review again.' }, 409) : response({ restored_policies: 12, restored_family_heads: 3 }) }
    throw new Error(`Unexpected request ${path}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
async function openBackups() {
  const user = userEvent.setup()
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await user.selectOptions(await screen.findByLabelText('Workspace actions'), 'register-backups')
  return { user, modal: within(await screen.findByRole('dialog', { name: 'Policy register backups' })) }
}
async function reviewBackup(user: ReturnType<typeof userEvent.setup>, modal: ReturnType<typeof within>) {
  await user.upload(modal.getByLabelText('Choose backup ZIP'), new File(['backup bytes'], 'daily.zip', { type: 'application/zip' }))
  await user.click(modal.getByRole('button', { name: 'Review backup' }))
  await modal.findByLabelText('Restore preview')
}

it('requires preview and confirmation, restores the same ZIP, and refreshes the register', async () => {
  const { user, modal } = await openBackups()
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  await modal.findByText('No successful daily backup recorded yet.')
  await reviewBackup(user, modal)
  expect(modal.getByText('12 policies')).toBeVisible()
  expect(modal.getByText(/2 archived · 3 chosen family heads/)).toBeVisible()
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  expect(restoreBody).toBeUndefined()
  await user.click(modal.getByRole('checkbox'))
  await user.click(modal.getByRole('button', { name: 'Restore policy register' }))
  await modal.findByText('Restore complete.')
  expect(restoreBody!.get('expected_sha256')).toBe(reviewed.sha256)
  expect(restoreBody!.get('confirmation')).toBe('RESTORE_EMPTY_REGISTER')
  expect(restoreBody!.get('file')).toBe(previewBody!.get('file'))
  const request = fetchMock.mock.calls.find(([path]) => path.endsWith('/register-backups/restore'))!
  expect((request[1].headers as Headers).get('X-Workspace-ID')).toBe('own-register')
  await waitFor(() => expect(fetchMock.mock.calls.filter(([path]) => path.includes('/policies?')).length).toBeGreaterThan(2))
})

it('blocks restore into an existing register', async () => {
  previewResult = { ...reviewed, can_restore: false, reason: 'Restore requires an empty policy register.' }
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  expect(modal.getByRole('alert')).toHaveTextContent('empty policy register')
  expect(modal.queryByRole('checkbox')).not.toBeInTheDocument()
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
})

it('requires a new review after a failed restore', async () => {
  restoreError = true
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  await user.click(modal.getByRole('checkbox'))
  await user.click(modal.getByRole('button', { name: 'Restore policy register' }))
  await modal.findByText('Register changed. Review again.')
  expect(modal.getByRole('checkbox')).not.toBeChecked()
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  restoreError = false
  await user.click(modal.getByRole('button', { name: 'Review backup' }))
  await waitFor(() => expect(modal.queryByText('Register changed. Review again.')).not.toBeInTheDocument())
  await user.click(modal.getByRole('checkbox'))
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeEnabled()
})

it('invalidates the preview when another file is selected and rejects oversized files', async () => {
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  await user.click(modal.getByRole('checkbox'))
  await user.upload(modal.getByLabelText('Choose backup ZIP'), new File(['other'], 'other.zip'))
  expect(modal.queryByLabelText('Restore preview')).not.toBeInTheDocument()
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  await user.upload(modal.getByLabelText('Choose backup ZIP'), new File([new Uint8Array(16 * 1024 * 1024 + 1)], 'large.zip'))
  expect(modal.getByRole('alert')).toHaveTextContent('16 MB or smaller')
  expect(modal.getByRole('button', { name: 'Review backup' })).toBeDisabled()
})

it('downloads a ZIP through the authenticated endpoint', async () => {
  const create = vi.fn(() => 'blob:backup')
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() }))
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const { user, modal } = await openBackups()
  await user.click(modal.getByRole('button', { name: 'Download policy backup (.zip)' }))
  await waitFor(() => expect(create).toHaveBeenCalled())
  expect(click).toHaveBeenCalled()
  click.mockRestore()
})

it('offers the ZIP restore flow from the Excel upload action', async () => {
  const { user, modal } = await openBackups()
  await user.click(modal.getByRole('button', { name: 'Close' }))
  await user.selectOptions(screen.getByLabelText('Workspace actions'), 'upload-xlsx')
  await user.click(await screen.findByRole('button', { name: 'Restore policy register backup' }))
  expect(await screen.findByRole('dialog', { name: 'Policy register backups' })).toBeVisible()
  expect(screen.queryByRole('dialog', { name: 'Upload Excel policy list' })).not.toBeInTheDocument()
})
