import { activeAccount } from './accountFixture'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { calendarDate, policyDate } from '../policyForm'
import { emptyValues, type FamilyMember } from '../types'

const alice: FamilyMember = { policy_number: '000001', policy_holder: 'Alice Family', date_of_birth: '1/2/1980', mobile: '00012345', address: 'House 01\nGreen Lane', email: 'alice@example.test', policy_count: 2 }
const bob: FamilyMember = { ...alice, policy_number: '000002', policy_holder: 'Bob Family', date_of_birth: '', mobile: '00999', address: '', email: '' }
const record = { fc_code: 'FC007', values: { ...emptyValues(), policy_number: 'EXISTING' }, metadata: { version: 1, created_at: '', updated_at: '', deleted_at: null, last_import_id: null } }
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
type Fetch = (input: string, init?: RequestInit) => Promise<Response>
let fetchMock: ReturnType<typeof vi.fn<Fetch>>
let submitted: Record<string, string> | undefined
let membersResponse: (url: URL) => Response | Promise<Response>
beforeEach(() => {
  submitted = undefined
  membersResponse = url => response({ total: 2, offset: Number(url.searchParams.get('offset')), limit: 50, items: url.searchParams.get('fc_code') === 'FC001' ? [alice, bob] : [] })
  fetchMock = vi.fn<Fetch>(async (input, init = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/agent-codes')) return response({ items: ['0007', 'B02', 'Others'], has_unassigned: true })
    if (url.pathname.endsWith('/payment-modes')) return response({ items: ['YLY', 'CUSTOM'] })
    if (url.pathname.endsWith('/family-members')) return membersResponse(url)
    if (url.pathname.endsWith('/policies') && init.method === 'POST') { submitted = JSON.parse(init.body as string); return response({ ...record, values: submitted }, 201) }
    if (url.pathname.endsWith('/policies')) return response({ total: 1, items: [record] })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
async function openForm() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: 'EXISTING' })
  await user.click(screen.getByRole('button', { name: 'Add policy' }))
  return { user, form: within(screen.getByRole('dialog', { name: 'Add a policy' })) }
}
async function findAlice() { return screen.findByRole('option', { name: /Alice Family.*Policy 000001/ }) }

describe('Add Policy form', () => {
  it('groups the form, offers a clear upload action, and keeps status inline', async () => {
    const { form } = await openForm()
    for (const name of ['Policy details', 'Premium details', 'Policyholder & contact', 'Additional details']) {
      expect(form.getByRole('region', { name })).toBeVisible()
    }
    expect(form.getByRole('button', { name: 'Upload receipt' })).toBeEnabled()
    expect(form.getByRole('radio', { name: 'Automatic' })).toBeChecked()
    expect(form.queryByRole('combobox', { name: 'Status setting' })).not.toBeInTheDocument()
    expect(form.queryByText(/Values are stored exactly/)).not.toBeInTheDocument()
    expect(form.queryByText('Saved as DD/MM/YYYY')).not.toBeInTheDocument()
  })

  it('shows the generated FC Code in the register and keeps it read-only while editing', async () => {
    const { user, form } = await openForm()
    await user.click(form.getByRole('button', { name: 'Close' }))
    expect(screen.getByRole('columnheader', { name: 'FC Code' })).toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'FC007' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'EXISTING' }))
    const details = within(screen.getByRole('dialog', { name: 'Policy details' }))
    expect(details.getByLabelText('FC Code')).toHaveValue('FC007')
    await user.click(details.getByRole('button', { name: 'Edit policy' }))
    expect(details.getByLabelText('FC Code')).toHaveAttribute('readonly')
    expect(submitted).toBeUndefined()
  })

  it('offers only canonical payment modes and every agency including Others', async () => {
    const { user, form } = await openForm()
    expect(form.getByLabelText('FC Code')).toHaveValue('')
    expect(form.getByLabelText('FC Code')).not.toHaveAttribute('readonly')
    const modes = form.getByRole('combobox', { name: 'Payment mode' })
    const agents = form.getByRole('combobox', { name: 'Agent code' })
    expect([...modes.querySelectorAll('option')].map(option => option.value)).toEqual(['', 'M', 'Q', 'H', 'Y', 'SINGLE'])
    expect([...agents.querySelectorAll('option')].map(option => option.value)).toEqual(['', 'Others', '0007', 'B02'])
    expect(within(agents).getAllByRole('option', { name: 'Others' })).toHaveLength(1)
    await user.selectOptions(modes, 'Q')
    await user.selectOptions(agents, '0007')
    await user.type(form.getByLabelText('Policy number'), '000987')
    await user.click(form.getByRole('button', { name: 'Create policy' }))
    await waitFor(() => expect(submitted).toMatchObject({ policy_number: '000987', mode: 'Q', agent_code: '0007', f_code: '' }))
    expect(submitted).not.toHaveProperty('fc_code')
  })

  it('saves calendar dates in DD/MM/YYYY and supports blank optional dates', async () => {
    const { user, form } = await openForm()
    for (const [label, iso] of [['Date of birth', '2000-02-29'], ['Commencement date', '2026-11-09'], ['FUP date', '2027-02-01'], ['Maturity date', '2046-11-09']]) {
      expect(form.getByLabelText(label)).toHaveAttribute('type', 'date')
      fireEvent.change(form.getByLabelText(label), { target: { value: iso } })
    }
    fireEvent.change(form.getByLabelText('Maturity date'), { target: { value: '' } })
    await user.type(form.getByLabelText('Policy number'), '000987')
    await user.click(form.getByRole('button', { name: 'Create policy' }))
    await waitFor(() => expect(submitted).toMatchObject({ date_of_birth: '29/02/2000', commencement_date: '09/11/2026', fup_date: '01/02/2027', maturity_date: '' }))
  })

  it('copies the chosen member DOB and contacts, allows editing, and submits them on create', async () => {
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('Policy number'), '000987')
    await user.type(form.getByLabelText('Total premium'), '00123.00')
    await user.type(form.getByLabelText('FC Code'), 'FC001')
    await findAlice()
    expect(form.getByLabelText('Policyholder')).toHaveValue('')
    await user.selectOptions(form.getByLabelText('Existing family member'), '000001')
    expect(form.getByLabelText('Policyholder')).toHaveValue(alice.policy_holder)
    expect(form.getByLabelText('Mobile')).toHaveValue('00012345')
    expect(form.getByLabelText('Address')).toHaveValue(alice.address)
    expect(form.getByLabelText('Email')).toHaveValue(alice.email)
    expect(form.getByLabelText('Date of birth')).toHaveValue('1980-02-01')
    expect(form.getByLabelText('Policy number')).toHaveValue('000987')
    expect(form.getByLabelText('Total premium')).toHaveValue('00123.00')
    await user.clear(form.getByLabelText('Mobile'))
    await user.type(form.getByLabelText('Mobile'), '001111')
    expect(submitted).toBeUndefined()
    await user.click(form.getByRole('button', { name: 'Create policy' }))
    await waitFor(() => expect(submitted).toMatchObject({ fc_code: 'FC001', policy_holder: alice.policy_holder, date_of_birth: '01/02/1980', mobile: '001111', address: alice.address, email: alice.email, total_premium: '00123.00' }))
  })

  it('clears stale contact values when a different member has missing details', async () => {
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('FC Code'), 'FC001'); await findAlice()
    await user.selectOptions(form.getByLabelText('Existing family member'), '000001')
    await user.selectOptions(form.getByLabelText('Existing family member'), '000002')
    expect(form.getByLabelText('Policyholder')).toHaveValue('Bob Family')
    expect(form.getByLabelText('Date of birth')).toHaveValue('')
    expect(form.getByLabelText('Mobile')).toHaveValue('00999')
    expect(form.getByLabelText('Address')).toHaveValue('')
    expect(form.getByLabelText('Email')).toHaveValue('')
  })

  it('clears unchanged copied values on a family change and preserves manual edits', async () => {
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('FC Code'), 'FC001'); await findAlice()
    await user.selectOptions(form.getByLabelText('Existing family member'), '000001')
    await user.clear(form.getByLabelText('Email')); await user.type(form.getByLabelText('Email'), 'new@example.test')
    await user.clear(form.getByLabelText('FC Code'))
    expect(form.getByLabelText('Policyholder')).toHaveValue('')
    expect(form.getByLabelText('Address')).toHaveValue('')
    expect(form.getByLabelText('Date of birth')).toHaveValue('')
    expect(form.getByLabelText('Email')).toHaveValue('new@example.test')
    expect(form.queryByLabelText('Existing family member')).not.toBeInTheDocument()
    await user.type(form.getByLabelText('FC Code'), 'NEW')
    await screen.findByRole('option', { name: 'No existing members for this FC Code' })
    expect(form.getByLabelText('Policyholder')).toBeEnabled()
  })

  it('ignores a late response from an earlier FC Code', async () => {
    let release!: (value: Response) => void
    const delayed = new Promise<Response>(resolve => { release = resolve })
    membersResponse = url => url.searchParams.get('fc_code') === 'FC001' ? delayed : response({ total: 1, offset: 0, limit: 50, items: [bob] })
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('FC Code'), 'FC001')
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => input.includes('fc_code=FC001'))).toBe(true))
    await user.clear(form.getByLabelText('FC Code')); await user.type(form.getByLabelText('FC Code'), 'FC002')
    await screen.findByRole('option', { name: /Bob Family/ })
    release(response({ total: 1, offset: 0, limit: 50, items: [alice] }))
    await waitFor(() => expect(form.queryByRole('option', { name: /Alice Family/ })).not.toBeInTheDocument())
    await user.selectOptions(form.getByLabelText('Existing family member'), '000002')
    expect(form.getByLabelText('Policyholder')).toHaveValue('Bob Family')
  })

  it('keeps a manually edited DOB when the family code changes', async () => {
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('FC Code'), 'FC001'); await findAlice()
    await user.selectOptions(form.getByLabelText('Existing family member'), '000001')
    fireEvent.change(form.getByLabelText('Date of birth'), { target: { value: '1990-03-04' } })
    await user.clear(form.getByLabelText('FC Code'))
    expect(form.getByLabelText('Date of birth')).toHaveValue('1990-03-04')
    expect(form.getByLabelText('Policyholder')).toHaveValue('')
  })

  it('recognizes an ISO source DOB and saves the copied date in register format', async () => {
    membersResponse = () => response({ total: 1, offset: 0, limit: 50, items: [{ ...alice, date_of_birth: ' 1980-02-01 ' }] })
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('FC Code'), 'FC001'); await findAlice()
    await user.selectOptions(form.getByLabelText('Existing family member'), '000001')
    expect(form.getByLabelText('Date of birth')).toHaveValue('1980-02-01')
    await user.type(form.getByLabelText('Policy number'), 'NEW')
    await user.click(form.getByRole('button', { name: 'Create policy' }))
    await waitFor(() => expect(submitted?.date_of_birth).toBe('01/02/1980'))
  })

  it('asks for manual entry of an unrecognized source DOB', async () => {
    membersResponse = () => response({ total: 1, offset: 0, limit: 50, items: [{ ...alice, date_of_birth: 'Unknown' }] })
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('FC Code'), 'FC001'); await findAlice()
    await user.selectOptions(form.getByLabelText('Existing family member'), '000001')
    expect(form.getByLabelText('Date of birth')).toHaveValue('')
    expect(form.getByText(/saved DOB is not a recognized date/)).toBeInTheDocument()
    fireEvent.change(form.getByLabelText('Date of birth'), { target: { value: '1990-03-04' } })
    expect(form.queryByText(/saved DOB is not a recognized date/)).not.toBeInTheDocument()
  })

  it('loads later members and keeps a previous selection available', async () => {
    membersResponse = url => response({ total: 51, offset: Number(url.searchParams.get('offset')), limit: 50, items: url.searchParams.get('offset') === '50' ? [bob] : [alice] })
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('FC Code'), 'FC001'); await findAlice()
    await user.selectOptions(form.getByLabelText('Existing family member'), '000001')
    await user.click(form.getByRole('button', { name: 'Load more members' }))
    await screen.findByRole('option', { name: /Bob Family/ })
    expect(form.getByLabelText('Existing family member')).toHaveValue('000001')
    expect(submitted).toBeUndefined()
  })

  it('retries a failed member lookup without creating the filled policy', async () => {
    membersResponse = () => response({ detail: 'Lookup unavailable' }, 500)
    const { user, form } = await openForm()
    await user.type(form.getByLabelText('Policy number'), '000987')
    await user.type(form.getByLabelText('FC Code'), 'FC001')
    await screen.findByText('Lookup unavailable')
    membersResponse = () => response({ total: 1, offset: 0, limit: 50, items: [alice] })
    await user.click(form.getByRole('button', { name: 'Try again' }))
    await findAlice()
    expect(submitted).toBeUndefined()
    await user.click(form.getByRole('button', { name: 'Close' }))
    expect(submitted).toBeUndefined()
    expect(screen.getByRole('dialog', { name: 'Discard unsaved changes?' })).toBeVisible()
  })
})

it('rejects impossible calendar days and handles early years without timezone shifts', () => {
  expect(calendarDate('29/02/2025')).toBe('')
  expect(policyDate('2025-02-29')).toBe('')
  expect(calendarDate('01/01/0001')).toBe('0001-01-01')
  expect(policyDate('2000-02-29')).toBe('29/02/2000')
})
