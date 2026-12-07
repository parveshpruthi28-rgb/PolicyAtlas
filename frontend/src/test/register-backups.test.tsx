import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import App from '../App'

const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const reviewed = { sha256: 'a'.repeat(64), created_at: '2026-11-20T00:00:00Z', source_workspace: 'Original register', source_workspace_id: 'source-id', target_workspace: 'My register', policies: 12, archived: 2, family_heads: 3, fc_families: 4, can_restore: true, reason: null as string | null, excluded: [], existing_policies: 0, existing_archived: 0, existing_family_heads: 0, existing_changes: 0, register_revision: 'b'.repeat(64) }
let previewResult: typeof reviewed
let restoreBody: FormData | undefined
let previewBody: FormData | undefined
let restoreError: boolean
let fetchMock: ReturnType<typeof vi.fn>
let backupStatus: { last_attempt_at: string | null; last_success_at: string | null; status: string | null; error_message: string | null }
beforeEach(() => {
  previewResult = { ...reviewed }; restoreBody = undefined; previewBody = undefined; restoreError = false
  backupStatus = { last_attempt_at: null, last_success_at: null, status: null, error_message: null }
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const path = new URL(input, 'http://localhost').pathname
    if (path.endsWith('/account')) return response(activeAccount)
    if (new URL(path, 'http://localhost').pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (path.endsWith('/workspaces')) return response({ items: [{ id: 'own-register', name: 'My register', role: 'owner' }] })
    if (path.endsWith('/agent-codes')) return response({ items: [], has_unassigned: false })
    if (path.endsWith('/policies') || path.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    if (path.endsWith('/register-backups/status')) return response(backupStatus)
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
  await chooseMenuItem(user, 'Import options', 'Policy Register Backup')
  return { user, modal: within(await screen.findByRole('dialog', { name: 'Policy register backups' })) }
}
async function reviewBackup(user: ReturnType<typeof userEvent.setup>, modal: ReturnType<typeof within>) {
  await user.upload(modal.getByLabelText('Choose backup ZIP'), new File(['backup bytes'], 'daily.zip', { type: 'application/zip' }))
  expect(modal.getByText('daily.zip')).toBeVisible()
  await user.click(modal.getByRole('button', { name: 'Review backup' }))
  await modal.findByLabelText('Restore preview')
}

it('requires preview and confirmation, restores the same ZIP, and refreshes the register', async () => {
  const { user, modal } = await openBackups()
  expect(modal.queryByRole('button', { name: 'Restore policy register' })).not.toBeInTheDocument()
  await modal.findByText('No scheduled backup yet.')
  await reviewBackup(user, modal)
  expect(modal.getByText('12 policies')).toBeVisible()
  expect(modal.getByText(/2 archived · 3 chosen family heads/)).toBeVisible()
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  expect(restoreBody).toBeUndefined()
  await user.click(modal.getByRole('checkbox', { name: /^Restore all/ }))
  await user.click(modal.getByRole('button', { name: 'Restore policy register' }))
  await modal.findByText('Restore complete.')
  expect(restoreBody!.get('expected_sha256')).toBe(reviewed.sha256)
  expect(restoreBody!.get('confirmation')).toBe('RESTORE_EMPTY_REGISTER')
  expect(restoreBody!.get('restart_fc_codes')).toBe('true')
  expect(restoreBody!.get('file')).toBe(previewBody!.get('file'))
  const request = fetchMock.mock.calls.find(([path]) => path.endsWith('/register-backups/restore'))!
  expect((request[1].headers as Headers).get('X-Workspace-ID')).toBe('own-register')
  await waitFor(() => expect(fetchMock.mock.calls.filter(([path]) => path.includes('/overview?')).length).toBeGreaterThan(1))
})

it('keeps the last successful backup visible while a scheduled backup is still running', async () => {
  backupStatus = { last_success_at: '2026-12-01T11:41:00Z', last_attempt_at: '2026-12-02T11:41:00Z', status: 'running', error_message: null }
  const { modal } = await openBackups()
  const scheduled = within(modal.getByRole('region', { name: 'Scheduled backup status' }))
  expect(await scheduled.findByText('In progress')).toBeVisible()
  expect(scheduled.getByText(/1 Dec 2026/)).toBeVisible()
  expect(scheduled.queryByText('Saved')).not.toBeInTheDocument()
  expect(modal.getByRole('button', { name: 'Download policy backup (.zip)' })).toBeEnabled()
})

it('defaults to renumbering and lets users explicitly keep saved codes with fresh acknowledgement', async () => {
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  const restart = modal.getByRole('checkbox', { name: 'Restart FC Codes from FC00001' })
  expect(restart).toBeChecked()
  expect(modal.getByText(/4 families will be renumbered/)).toHaveTextContent('next new family will use FC00005')
  await user.click(modal.getByRole('checkbox', { name: /^Restore all/ }))
  await user.click(restart)
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  expect(modal.getByText(/Saved FC Codes and numbering are preserved/)).toBeVisible()
  await user.click(modal.getByRole('checkbox', { name: /^Restore all/ }))
  await user.click(modal.getByRole('button', { name: 'Restore policy register' }))
  await modal.findByText('Restore complete.')
  expect(restoreBody!.get('restart_fc_codes')).toBe('false')
})

it('keeps existing data unless replacement is chosen and a final deletion alert is confirmed', async () => {
  previewResult = { ...reviewed, can_restore: false, reason: 'Restore requires an empty policy register.', existing_policies: 20, existing_archived: 4, existing_family_heads: 5, existing_changes: 30 }
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  expect(modal.getByRole('alert')).toHaveTextContent('empty policy register')
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  await user.click(modal.getByRole('checkbox', { name: 'Delete existing data before restoring' }))
  expect(modal.getByRole('checkbox', { name: 'Restart FC Codes from FC00001' })).toBeChecked()
  expect(modal.getByRole('alert')).toHaveTextContent('20 existing policies (including 4 archived), 5 chosen family heads and 30 change history entries')
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  await user.click(modal.getByRole('checkbox', { name: /I understand/ }))
  await user.click(modal.getByRole('button', { name: 'Restore policy register' }))
  const warning = within(screen.getByRole('dialog', { name: 'Delete existing data and restore backup?' }))
  expect(warning.getByRole('alert')).toHaveTextContent('20 existing policies')
  expect(warning.getByRole('alert')).toHaveTextContent('daily.zip')
  expect(warning.getByText(/FC Codes will restart from FC00001/)).toBeVisible()
  expect(restoreBody).toBeUndefined()
  await user.click(warning.getByRole('button', { name: 'Cancel' }))
  expect(restoreBody).toBeUndefined()
  await user.click(modal.getByRole('button', { name: 'Restore policy register' }))
  await user.click(within(screen.getByRole('dialog', { name: 'Delete existing data and restore backup?' })).getByRole('button', { name: 'Delete data and restore backup' }))
  await modal.findByText('Restore complete.')
  expect(restoreBody!.get('replace_existing')).toBe('true')
  expect(restoreBody!.get('restart_fc_codes')).toBe('true')
  expect(restoreBody!.get('confirmation')).toBe('REPLACE_EXISTING_REGISTER')
  expect(restoreBody!.get('expected_register_revision')).toBe(reviewed.register_revision)
  expect(restoreBody!.get('expected_sha256')).toBe(reviewed.sha256)
  expect(restoreBody!.get('file')).toBe(previewBody!.get('file'))
})

it('requires fresh acknowledgement when replacement is toggled or another backup is chosen', async () => {
  previewResult = { ...reviewed, can_restore: false, existing_policies: 20 }
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  const replace = modal.getByRole('checkbox', { name: 'Delete existing data before restoring' })
  await user.click(replace)
  await user.click(modal.getByRole('checkbox', { name: /I understand/ }))
  await user.click(replace)
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  await user.click(replace)
  expect(modal.getByRole('checkbox', { name: /I understand/ })).not.toBeChecked()
  await user.upload(modal.getByLabelText('Choose backup ZIP'), new File(['other'], 'other.zip'))
  expect(modal.queryByRole('checkbox')).not.toBeInTheDocument()
  expect(modal.queryByRole('button', { name: 'Restore policy register' })).not.toBeInTheDocument()
  expect(restoreBody).toBeUndefined()
})

it('requires a new review after a failed restore', async () => {
  restoreError = true
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  await user.click(modal.getByRole('checkbox', { name: /^Restore all/ }))
  await user.click(modal.getByRole('button', { name: 'Restore policy register' }))
  await modal.findByText('Register changed. Review again.')
  expect(modal.getByRole('checkbox', { name: /^Restore all/ })).not.toBeChecked()
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeDisabled()
  restoreError = false
  await user.click(modal.getByRole('button', { name: 'Review backup' }))
  await waitFor(() => expect(modal.queryByText('Register changed. Review again.')).not.toBeInTheDocument())
  await user.click(modal.getByRole('checkbox', { name: /^Restore all/ }))
  expect(modal.getByRole('button', { name: 'Restore policy register' })).toBeEnabled()
})

it('invalidates the preview when another file is selected and rejects oversized files', async () => {
  const { user, modal } = await openBackups()
  await reviewBackup(user, modal)
  await user.click(modal.getByRole('checkbox', { name: /^Restore all/ }))
  await user.upload(modal.getByLabelText('Choose backup ZIP'), new File(['other'], 'other.zip'))
  expect(modal.queryByLabelText('Restore preview')).not.toBeInTheDocument()
  expect(modal.queryByRole('button', { name: 'Restore policy register' })).not.toBeInTheDocument()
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

it('opens ZIP restore from Import separately from Excel upload', async () => {
  const { user, modal } = await openBackups()
  await user.click(modal.getByRole('button', { name: 'Close' }))
  await chooseMenuItem(user, 'Import options', 'Excel Policy Import')
  const excel = within(await screen.findByRole('dialog', { name: 'Upload Excel policy list' }))
  expect(excel.queryByText('Have a PolicyAtlas backup ZIP?')).not.toBeInTheDocument()
  expect(excel.queryByRole('button', { name: 'Restore policy register backup' })).not.toBeInTheDocument()
  await user.click(excel.getByRole('button', { name: 'Cancel' }))
  await chooseMenuItem(user, 'Import options', 'Policy Register Backup')
  expect(await screen.findByRole('dialog', { name: 'Policy register backups' })).toBeVisible()
  expect(screen.queryByRole('dialog', { name: 'Upload Excel policy list' })).not.toBeInTheDocument()
})
