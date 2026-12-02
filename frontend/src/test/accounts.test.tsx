import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AccountGate, ProfileModal, type Account } from '../accounts'
import UserApprovalsModal from '../components/UserApprovalsModal'
import { activeAccount } from './accountFixture'

vi.mock('../auth', () => ({
  useAuth: () => ({ token: 'test-token', userId: 'applicant', signOut: vi.fn() }),
  Brand: () => <div>PolicyAtlas</div>,
}))
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
let account: Account
let queue: Account[]
let fetchMock: ReturnType<typeof vi.fn>
let accessFails: boolean
beforeEach(() => {
  account = { ...activeAccount, id: 'applicant', email: 'applicant@example.test', full_name: 'Sample Applicant', status: 'pending' }
  queue = [account]; accessFails = false
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) {
      if (init.method === 'PATCH') {
        const { expected_version, ...fields } = JSON.parse(init.body as string)
        if (expected_version !== account.version) return response({ detail: 'Your profile changed. Refresh and try again.' }, 409)
        account = { ...account, ...fields, version: account.version + 1 }
      }
      return response(account)
    }
    if (url.pathname.endsWith('/admin/users')) return response({ items: queue, total: queue.length })
    if (url.pathname.endsWith('/access')) {
      if (accessFails) return response({ detail: 'This user changed. Refresh the list before deciding.' }, 409)
      queue = []; return response({ ...account, status: JSON.parse(init.body as string).status })
    }
    throw new Error(`Unexpected API request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
function open(children = <p>Private register</p>) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(<QueryClientProvider client={client}><AccountGate>{children}</AccountGate></QueryClientProvider>)
  return userEvent.setup()
}

describe('Account access', () => {
  it('holds pending users outside the register and opens it after approval', async () => {
    const user = open()
    expect(await screen.findByRole('heading', { name: 'Awaiting approval' })).toBeVisible()
    expect(screen.queryByText('Private register')).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.every(([url]) => url.endsWith('/account'))).toBe(true)
    account = { ...account, status: 'active' }
    await user.click(screen.getByRole('button', { name: 'Check approval' }))
    expect(await screen.findByText('Private register')).toBeVisible()
  })
  it.each(['rejected', 'disabled'] as const)('keeps %s accounts outside the register', async status => {
    account.status = status; open()
    expect(await screen.findByRole('heading', { name: status === 'rejected' ? 'Request not approved' : 'Access is disabled' })).toBeVisible()
    expect(screen.queryByText('Private register')).not.toBeInTheDocument()
  })
  it('saves optional profile details without sending access or admin fields', async () => {
    const user = open()
    await user.click(await screen.findByRole('button', { name: 'Edit profile' }))
    const modal = within(screen.getByRole('dialog', { name: 'My profile' }))
    await user.clear(modal.getByLabelText('Full name'))
    await user.type(modal.getByLabelText('Full name'), 'Updated Applicant')
    await user.type(modal.getByLabelText(/Mobile number/), '0001234567')
    await user.type(modal.getByLabelText(/Date of birth/), '1990-01-02')
    await user.type(modal.getByLabelText(/Agency \/ business name/), 'Sample Agency')
    await user.click(modal.getByRole('button', { name: 'Save profile' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const saved = fetchMock.mock.calls.find(([, init]) => init.method === 'PATCH')!
    expect(JSON.parse(saved[1].body)).toEqual({ full_name: 'Updated Applicant', mobile: '0001234567', agency_name: 'Sample Agency', date_of_birth: '1990-01-02', expected_version: 1 })
    expect(screen.getByRole('heading', { name: 'Awaiting approval' })).toBeVisible()
  })
  it('supports profile editing for an approved account', async () => {
    account.status = 'active'
    open(<ProfileModal onClose={() => {}} />)
    expect(await screen.findByRole('dialog', { name: 'My profile' })).toBeVisible()
    expect(screen.getByLabelText('Full name')).toHaveValue('Sample Applicant')
  })
  it('reloads a stale profile before allowing another save', async () => {
    const user = open()
    await user.click(await screen.findByRole('button', { name: 'Edit profile' }))
    account = { ...account, version: 2, full_name: 'Changed elsewhere' }
    await user.click(screen.getByRole('button', { name: 'Save profile' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Your profile changed')
    await user.click(screen.getByRole('button', { name: 'Reload profile' }))
    await waitFor(() => expect(screen.getByLabelText('Full name')).toHaveValue('Changed elsewhere'))
    await user.click(screen.getByRole('button', { name: 'Save profile' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const attempts = fetchMock.mock.calls.filter(([, init]) => init.method === 'PATCH')
    expect(attempts.map(([, init]) => JSON.parse(init.body).expected_version)).toEqual([1, 2])
  })
})

describe('User approval review', () => {
  it.each(['Approve', 'Reject'])('sends the reviewed account version when choosing %s', async action => {
    account = { ...activeAccount, full_name: 'Admin', is_admin: true }
    const user = open(<UserApprovalsModal onClose={() => {}} />)
    const modal = await screen.findByRole('dialog', { name: 'User approvals' })
    await user.click(await within(modal).findByRole('button', { name: action }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => url.endsWith('/applicant/access') && init.method === 'PATCH')).toBe(true))
    const saved = fetchMock.mock.calls.find(([url]) => url.endsWith('/applicant/access'))!
    expect(JSON.parse(saved[1].body)).toEqual({ status: action === 'Approve' ? 'active' : 'rejected', expected_version: 1 })
    expect(await screen.findByText('No accounts to review')).toBeVisible()
  })
  it('shows a failed decision without removing the applicant', async () => {
    account = { ...activeAccount, is_admin: true }; accessFails = true
    const user = open(<UserApprovalsModal onClose={() => {}} />)
    await user.click(await screen.findByRole('button', { name: 'Approve' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This user changed')
    expect(screen.getByText('Sample Applicant')).toBeVisible()
  })
})
