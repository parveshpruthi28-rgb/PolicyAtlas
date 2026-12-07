import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { emptyValues, type FamilyHead, type Policy } from '../types'

const alice: Policy = { fc_code: 'FC001', values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Alice Member', f_code: 'Imported', date_of_birth: '01/01/1980' }, metadata: { version: 7, created_at: '', updated_at: '', deleted_at: null, last_import_id: null } }
const zoya: Policy = { ...alice, values: { ...alice.values, policy_number: '000456', policy_holder: 'Zoya Head', address: 'Head house, Green Lane', mobile: '009876543210' }, metadata: { ...alice.metadata, version: 3 } }
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
let head: FamilyHead | null
let submitted: unknown
let fail: boolean
let fetchMock: ReturnType<typeof vi.fn>
let familyTotal: number

function records(): Policy[] {
  return [alice, zoya].map<Policy>(policy => ({ ...policy, family_head: head, family_role: head ? head.policy_number === policy.values.policy_number ? 'head' : 'member' : null })).sort((a, b) => Number(b.family_role === 'head') - Number(a.family_role === 'head'))
}
function family() { return { id: 'family:FC001', fc_code: 'FC001', family_head: head, policies: records().map(p => ({ ...p, matches_search: false, matched_fields: [] })), policy_count: 2, matching_policy_count: 0, total_premium: '20.00', premium_unavailable_count: 0 } }

beforeEach(() => {
  head = null; submitted = undefined; fail = false; familyTotal = 1
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/family-heads') && init.method === 'POST') {
      submitted = JSON.parse(init.body as string)
      if (fail) return response({ detail: 'Family head has changed; refresh and review the family again' }, 409)
      const chosen = (submitted as { policy_number: string }).policy_number === alice.values.policy_number ? alice : zoya
      head = { policy_number: chosen.values.policy_number, name: chosen.values.policy_holder, revision: 'new-revision' }
      return response({ fc_code: 'FC001', ...head })
    }
    if (url.pathname.endsWith('/family-heads/candidates')) {
      const search = (url.searchParams.get('search') ?? '').toLowerCase()
      const number = search.replace(/[\s()\-]/g, '')
      const matches = !search || [alice, zoya].some(p => [p.values.policy_holder, p.values.policy_number, p.fc_code ?? '', p.values.mobile].some(value => value.toLowerCase().includes(search)) || !!number && p.values.mobile.replace(/[\s()\-]/g, '').includes(number))
      return response({ total: matches ? familyTotal : 0, items: matches ? [family()] : [] })
    }
    if (url.pathname.endsWith('/due-list/payment-modes')) return response({ items: ['M', 'Q', 'Y'] })
    if (url.pathname.endsWith('/agent-codes')) return response({ items: [], has_unassigned: true })
    if (url.pathname.endsWith('/policies')) return response({ total: 2, items: records() })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    if (url.pathname.endsWith('/families') && url.pathname.includes('due-list')) return response({ total: 1, policy_total: 1, items: [{ ...family(), name: head?.name ?? 'Alice Member', policies: [records().find(p => p.values.policy_number === alice.values.policy_number)], policy_count: 1, phones: [], addresses: [], total_premium: '10.00' }] })
    if (url.pathname.endsWith('/families')) return response({ total: 1, items: [family()] })
    if (url.pathname.endsWith('/due-list')) return response({ total: 1, items: [alice] })
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})

async function signIn() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  return user
}
async function openDialog() {
  const user = await signIn()
  await chooseMenuItem(user, 'Workspace actions', 'Choose Family Head')
  await screen.findByLabelText('Choose Zoya Head (000456) as head of FC001')
  return user
}

describe('Choosing a family head', () => {
  it.each(['aLiCe', '045', 'fc00', '(98765) 43210'])('uses one search for names, numbers, FC Codes, and phones: %s', async search => {
    const user = await openDialog()
    const dialog = screen.getByRole('dialog', { name: 'Choose Family Head' })
    expect(within(dialog).getAllByRole('textbox')).toHaveLength(1)
    await user.type(screen.getByLabelText('Family search'), search)
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => new URL(input, 'http://localhost').searchParams.get('search') === search)).toBe(true))
    const head = await screen.findByLabelText('Choose Zoya Head (000456) as head of FC001')
    await waitFor(() => expect(head).toBeEnabled())
    expect(screen.getByLabelText('Choose Alice Member (000123) as head of FC001')).toBeInTheDocument()
    await user.click(head)
    expect(screen.getByRole('button', { name: 'Save family head' })).toBeEnabled()
    expect(submitted).toBeUndefined()
  })

  it('clears the head selection and resets pagination when the search changes', async () => {
    familyTotal = 11
    const user = await openDialog()
    await user.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001')).toBeEnabled())
    await user.click(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001'))
    await user.type(screen.getByLabelText('Family search'), '98765')
    expect(screen.getByRole('button', { name: 'Save family head' })).toBeDisabled()
    expect(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001')).not.toBeChecked()
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => {
      const url = new URL(input, 'http://localhost')
      return url.searchParams.get('search') === '98765' && url.searchParams.get('offset') === '0'
    })).toBe(true))
  })

  it('saves one chosen head with the reviewed snapshot and refreshes register roles', async () => {
    const user = await openDialog()
    const dialog = screen.getByRole('dialog', { name: 'Choose Family Head' })
    expect(within(dialog).getByRole('button', { name: 'Save family head' })).toBeDisabled()
    await user.click(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001'))
    expect(screen.getByLabelText('Choose Alice Member (000123) as head of FC001')).not.toBeChecked()
    expect(within(dialog).getByRole('status')).toHaveTextContent('other 1 policy becomes a member')
    expect(submitted).toBeUndefined()
    await user.click(within(dialog).getByRole('button', { name: 'Save family head' }))
    await waitFor(() => expect(submitted).toEqual({ policy_number: '000456', expected_version: 3, expected_fc_code: 'FC001', expected_head_revision: null }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.queryByRole('columnheader', { name: 'Family role' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Columns' }))
    expect(screen.getByRole('checkbox', { name: 'Family role' })).not.toBeChecked()
    await user.click(screen.getByRole('checkbox', { name: 'Family role' }))
    expect(screen.getByRole('columnheader', { name: 'Family role' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: '000456' }).closest('tr')).toHaveTextContent('Head'))
    expect(screen.getByRole('button', { name: '000123' }).closest('tr')).toHaveTextContent('Member')
  })

  it('uses a name search to find the whole family and clears the previous selection', async () => {
    const user = await openDialog()
    await user.click(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001'))
    await user.type(screen.getByLabelText('Family search'), 'Zoya')
    expect(screen.getByRole('button', { name: 'Save family head' })).toBeDisabled()
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => {
      const url = new URL(input as string, 'http://localhost')
      return url.pathname.endsWith('/family-heads/candidates') && url.searchParams.get('search') === 'Zoya' && !url.searchParams.has('name') && !url.searchParams.has('policy_number') && !url.searchParams.has('fc_code')
    })).toBe(true))
    expect(screen.getByLabelText('Choose Alice Member (000123) as head of FC001')).toBeInTheDocument()
    expect(submitted).toBeUndefined()
  })

  it('replaces an existing head using its revision and shows the head first in Family View', async () => {
    head = { policy_number: '000123', name: 'Alice Member', revision: 'old-revision' }
    const user = await openDialog()
    expect(screen.getByRole('region', { name: 'Choose head for family FC001' })).toHaveTextContent('Alice Member')
    await user.click(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001'))
    await user.click(screen.getByRole('button', { name: 'Save family head' }))
    await waitFor(() => expect(submitted).toMatchObject({ expected_head_revision: 'old-revision' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    const card = await screen.findByRole('article', { name: 'Family FC001' })
    const contact = within(card).getByRole('group', { name: 'Family head contact' })
    expect(contact).toHaveTextContent('Zoya Head')
    expect(contact).toHaveTextContent('Head house, Green Lane')
    expect(contact).toHaveTextContent('009876543210')
    expect(card.querySelector('header .family-premium')).toBeNull()
    expect(card.querySelector('footer .family-premium')).toHaveTextContent('20.00')
    expect(within(card).getAllByRole('columnheader', { name: 'Policy number' })).toHaveLength(1)
    const members = within(card).getAllByRole('rowgroup', { name: /^Policies for / })
    expect(members[0]).toHaveAccessibleName('Policies for Zoya Head')
    expect(members[0]).toHaveTextContent('Family head')
  })

  it('shows a head outside the due rows without adding their policy or changing the due count', async () => {
    head = { policy_number: '000456', name: 'Zoya Head', revision: 'existing' }
    const user = await signIn()
    await user.click(screen.getByRole('button', { name: 'Due List' }))
    await user.click(screen.getByRole('button', { name: 'Family view' }))
    const card = await screen.findByRole('article', { name: 'Due family FC001' })
    expect(card).toHaveTextContent('Family head: Zoya Head')
    expect(card).toHaveTextContent('1 due policy')
    expect(within(card).queryByRole('button', { name: '000456' })).not.toBeInTheDocument()
    expect(within(card).getByRole('button', { name: '000123' })).toBeInTheDocument()
    expect(card).toHaveTextContent('10.00')
  })

  it('shows the automatic singleton head contact in the header and premium only in the footer', async () => {
    const normal = fetchMock.getMockImplementation() as (input: string, init?: RequestInit) => Promise<Response>
    fetchMock.mockImplementation(async (input: string, init: RequestInit = {}) => {
      if (new URL(input, 'http://localhost').pathname.endsWith('/families')) return response({ total: 1, items: [{
        ...family(), policy_count: 1,
        family_head: { policy_number: '000456', name: 'Zoya Head', address: 'Head house, Green Lane', mobile: '009876543210', revision: null, automatic: true },
        policies: [{ ...zoya, family_role: 'head', matches_search: false, matched_fields: [] }],
      }] })
      return normal(input, init)
    })
    const user = await signIn()
    await user.click(screen.getByRole('button', { name: 'Family View' }))
    const card = await screen.findByRole('article', { name: 'Family FC001' })
    const contact = within(card).getByRole('group', { name: 'Family head contact' })
    expect(contact).toHaveTextContent('Automatic')
    expect(contact).toHaveTextContent('Zoya Head')
    expect(contact).toHaveTextContent('Head house, Green Lane')
    expect(contact).toHaveTextContent('009876543210')
    expect(card.querySelector('header .family-premium')).toBeNull()
    expect(card.lastElementChild?.tagName).toBe('FOOTER')
    expect(card.querySelector('footer')).toHaveTextContent('20.00')
  })

  it('requires refresh after a conflict and keeps cancel free of writes', async () => {
    fail = true
    const user = await openDialog()
    await user.click(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001'))
    await user.click(screen.getByRole('button', { name: 'Save family head' }))
    await screen.findByText('Family head has changed; refresh and review the family again')
    expect(screen.getByRole('button', { name: 'Save family head' })).toBeDisabled()
    head = { policy_number: '000123', name: 'Alice Member', revision: 'concurrent-choice' }
    await user.click(screen.getByRole('button', { name: 'Refresh families' }))
    await waitFor(() => expect(screen.getByRole('region', { name: 'Choose head for family FC001' })).toHaveTextContent('Alice Member'))
    expect(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001')).not.toBeChecked()
    const writes = fetchMock.mock.calls.filter(([, init]) => (init as RequestInit)?.method === 'POST').length
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(fetchMock.mock.calls.filter(([, init]) => (init as RequestInit)?.method === 'POST')).toHaveLength(writes)
  })

  it('shows no results for a missing family', async () => {
    const user = await openDialog()
    await user.type(screen.getByLabelText('Family search'), 'Missing')
    await screen.findByRole('heading', { name: 'No matching families' })
    expect(screen.getByRole('button', { name: 'Save family head' })).toBeDisabled()
  })

  it('keeps the reviewed selection stable while a save is in progress', async () => {
    familyTotal = 11
    const user = await openDialog()
    const dialog = screen.getByRole('dialog', { name: 'Choose Family Head' })
    expect(within(dialog).getByRole('button', { name: 'Next page' })).toBeEnabled()
    let release!: () => void
    const gate = new Promise<void>(resolve => { release = resolve })
    const normal = fetchMock.getMockImplementation() as (input: string, init?: RequestInit) => Promise<Response>
    fetchMock.mockImplementation(async (input: string, init: RequestInit = {}) => {
      if (input.endsWith('/family-heads') && init.method === 'POST') await gate
      return normal(input, init)
    })
    await user.click(screen.getByLabelText('Choose Zoya Head (000456) as head of FC001'))
    await user.click(screen.getByRole('button', { name: 'Save family head' }))
    expect(within(dialog).getByRole('button', { name: 'Saving…' })).toBeDisabled()
    expect(within(dialog).getByRole('button', { name: 'Next page' })).toBeDisabled()
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeDisabled()
    expect(screen.getByLabelText('Family search')).toBeDisabled()
    release()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByRole('status')).toHaveTextContent('Zoya Head is now the head of family FC001')
  })
})


it.each(['search', 'agency'])('handles pending family %s changes without crossing agency boundaries', async action => {
  const user = await signIn()
  await user.click(screen.getByRole('button', { name: 'Family View' }))
  await screen.findByRole('article', { name: 'Family FC001' })
  const normal = fetchMock.getMockImplementation() as (input: string, init?: RequestInit) => Promise<Response>
  let finish: (value: Response) => void = () => {}
  fetchMock.mockImplementation(async (input: string, init: RequestInit = {}) => {
    if (new URL(input, 'http://localhost').pathname.endsWith('/families')) return new Promise<Response>(resolve => { finish = resolve })
    return normal(input, init)
  })
  if (action === 'search') {
    await user.type(screen.getByLabelText('Search families'), 'Zoya')
    expect(await screen.findByRole('status', { name: 'Updating results' })).toHaveTextContent('Showing previous results')
    expect(screen.getByRole('article', { name: 'Family FC001' })).toBeVisible()
  } else {
    await user.selectOptions(screen.getByLabelText('Agency / Agent code'), 'unassigned')
    expect(await screen.findByText('Finding families and their policies…')).toBeVisible()
    expect(screen.queryByRole('article', { name: 'Family FC001' })).not.toBeInTheDocument()
  }
  finish(response({ total: 0, items: [] }))
  await screen.findByRole('heading', { name: action === 'search' ? 'No matching families' : 'No families to show yet' })
  expect(screen.queryByRole('status', { name: 'Updating results' })).not.toBeInTheDocument()
})
