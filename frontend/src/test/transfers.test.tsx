import { activeAccount } from './accountFixture'
import { chooseMenuItem } from './menu'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { emptyValues, type Policy } from '../types'

const source: Policy = { fc_code: 'FC001', values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Asha Sample', mobile: '00012 345-678', f_code: 'Imported' }, metadata: { version: 7, created_at: '', updated_at: '', deleted_at: null, last_import_id: null } }
const blank: Policy = { ...source, fc_code: 'FC003', values: { ...source.values, policy_number: '000456', policy_holder: 'Ravi Unlinked', mobile: '98765 43210', f_code: '' }, metadata: { ...source.metadata, version: 3 } }
const target: Policy = { ...source, fc_code: 'FC002', values: { ...source.values, policy_number: '000789', policy_holder: 'Maya Destination', mobile: '+91 (91234)-56789', f_code: 'Other' }, metadata: { ...source.metadata, version: 9 } }
const response = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
let fetchMock: ReturnType<typeof vi.fn>
let submitted: unknown
let fail: boolean
beforeEach(() => {
  submitted = undefined; fail = false
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/account')) return response(activeAccount)
    if (url.pathname.endsWith('/overview')) return response({ records: 1, all: 1, active: 1, due: 0, files: 1 })
    if (url.pathname.endsWith('/workspaces')) return response({ items: [{ id: 'workspace-a', name: 'My workspace', role: 'owner' }] })
    if (url.pathname.endsWith('/fc-code-transfers') && init.method === 'POST') {
      submitted = JSON.parse(init.body as string)
      return fail ? response({ detail: 'A selected policy has changed; refresh and review the transfer' }, 409) : response({ destination_fc_code: (submitted as { destination_fc_code: string }).destination_fc_code, updated: 2, unchanged: 0, policies: [] })
    }
    if (url.pathname.endsWith('/fc-code-transfers/candidates')) {
      let items = [source, blank, target]
      if (url.searchParams.get('offset') === '25') items = [blank]
      const search = url.searchParams.get('search')?.toLowerCase()
      if (search) items = items.filter(p => [p.values.policy_holder, p.values.policy_number, p.fc_code ?? '', p.values.mobile].some(value => value.toLowerCase().includes(search)) || p.values.mobile.replace(/[\s()\-]/g, '').includes(search.replace(/[\s()\-]/g, '')))
      if (url.searchParams.get('name')) items = items.filter(p => p.values.policy_holder.toLowerCase().includes(url.searchParams.get('name')!.toLowerCase()))
      if (url.searchParams.get('without_fccode') === 'true') items = items.filter(p => !p.fc_code)
      if (url.searchParams.get('fc_code')) items = items.filter(p => p.fc_code === url.searchParams.get('fc_code'))
      return response({ total: search || url.searchParams.get('name') || url.searchParams.get('fc_code') || url.searchParams.get('without_fccode') === 'true' ? items.length : 26, items })
    }
    if (url.pathname.endsWith('/agent-codes')) return response({ items: [], has_unassigned: true })
    if (url.pathname.endsWith('/policies')) return response({ total: 3, items: [source, blank, target] })
    if (url.pathname.endsWith('/uploaded-files')) return response({ total: 0, items: [] })
    throw new Error(`Unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})

async function openTransfer() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><App /></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  await screen.findByRole('button', { name: '000123' })
  await chooseMenuItem(user, 'Workspace actions', 'Transfer FC Code')
  await screen.findByLabelText('Select policy 000123')
  return user
}

describe('FC Code transfer', () => {
  it('finds source and destination policies by phone in the same search fields', async () => {
    const user = await openTransfer()
    await user.type(screen.getByLabelText('Source search'), '(98765)-43210')
    await waitFor(() => expect(screen.queryByLabelText('Select policy 000123')).not.toBeInTheDocument())
    await user.click(await screen.findByLabelText('Select policy 000456'))
    await user.type(screen.getByLabelText('Destination search'), '9123456789')
    await waitFor(() => expect(screen.queryByLabelText('Use FC Code FC001 from policy 000123')).not.toBeInTheDocument())
    await waitFor(() => expect(screen.getByLabelText('Use FC Code FC002 from policy 000789')).toBeChecked())
    expect(screen.getByRole('button', { name: 'Review transfer' })).toBeEnabled()
    expect(submitted).toBeUndefined()
  })

  it('moves only checked policies to an existing destination after confirmation', async () => {
    const user = await openTransfer()
    expect(screen.getByRole('button', { name: 'Review transfer' })).toBeDisabled()
    await user.click(screen.getByLabelText('Select policy 000123'))
    await user.click(screen.getByLabelText('Select policy 000456'))
    expect(screen.getByLabelText('Select policy 000789')).not.toBeChecked()
    await user.type(screen.getByLabelText('Destination search'), 'Maya')
    await waitFor(() => expect(screen.queryByLabelText('Use FC Code FC001 from policy 000123')).not.toBeInTheDocument())
    await user.click(await screen.findByLabelText('Use FC Code FC002 from policy 000789'))
    await user.click(screen.getByRole('button', { name: 'Review transfer' }))
    const confirm = screen.getByRole('dialog', { name: 'Transfer 2 policies?' })
    expect(confirm).toHaveTextContent('FC003')
    expect(submitted).toBeUndefined()
    await user.click(within(confirm).getByRole('button', { name: 'Transfer policies' }))
    await waitFor(() => expect(submitted).toEqual({ destination_fc_code: 'FC002', policies: [
      { policy_number: '000123', expected_version: 7, expected_fc_code: 'FC001' },
      { policy_number: '000456', expected_version: 3, expected_fc_code: 'FC003' },
    ], destination_policy: { policy_number: '000789', expected_version: 9, expected_fc_code: 'FC002' } }))
    expect(await screen.findByRole('status')).toHaveTextContent('FC Code transfer complete')
    expect(screen.getByRole('dialog', { name: 'Transfer FC Code' })).toBeVisible()
    expect(screen.queryByRole('dialog', { name: 'Transfer 2 policies?' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Selected policies' })).toHaveTextContent('0 policies selected')
    expect(screen.getByRole('button', { name: 'Review transfer' })).toBeDisabled()
    await user.click(screen.getByLabelText('Select policy 000123'))
    await user.click(screen.getByLabelText('Use FC Code FC002 from policy 000789'))
    await user.click(screen.getByRole('button', { name: 'Review transfer' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Transfer 1 policies?' })).getByRole('button', { name: 'Transfer policies' }))
    await waitFor(() => expect(fetchMock.mock.calls.filter(([url, init]) => url.endsWith('/fc-code-transfers') && init.method === 'POST')).toHaveLength(2))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Review transfer' })).toBeDisabled())
    expect(screen.getByRole('dialog', { name: 'Transfer FC Code' })).toBeVisible()
  })

  it('keeps source selections across pages and transfers to a chosen existing family', async () => {
    const user = await openTransfer()
    const sourceBox = screen.getByRole('region', { name: 'Transfer from' })
    await user.click(screen.getByLabelText('Select policy 000123'))
    await user.click(within(sourceBox).getByRole('button', { name: 'Next page' }))
    await user.click(await screen.findByLabelText('Select policy 000456'))
    expect(screen.getByRole('region', { name: 'Selected policies' })).toHaveTextContent('2 policies selected')
    await user.click(screen.getByRole('button', { name: 'Remove selected policy 000123' }))
    expect(screen.queryByLabelText('Enter FC Code')).not.toBeInTheDocument()
    await user.click(screen.getByLabelText('Use FC Code FC002 from policy 000789'))
    await user.click(screen.getByRole('button', { name: 'Review transfer' }))
    await user.click(screen.getByRole('button', { name: 'Back to selection' }))
    expect(submitted).toBeUndefined()
    await user.click(screen.getByRole('button', { name: 'Review transfer' }))
    await user.click(screen.getByRole('button', { name: 'Transfer policies' }))
    await waitFor(() => expect(submitted).toEqual({ destination_fc_code: 'FC002', policies: [{ policy_number: '000456', expected_version: 3, expected_fc_code: 'FC003' }], destination_policy: { policy_number: '000789', expected_version: 9, expected_fc_code: 'FC002' } }))
  })

  it('filters by FC Code, requires a destination, and allows cancellation', async () => {
    const user = await openTransfer()
    await user.type(screen.getByLabelText('Source search'), 'fc003')
    await waitFor(() => expect(screen.queryByLabelText('Select policy 000123')).not.toBeInTheDocument())
    await user.click(await screen.findByLabelText('Select policy 000456'))
    expect(screen.queryByLabelText('Destination FC Code')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Review transfer' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(submitted).toBeUndefined()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('uses one search per list for partial names, policy numbers, and FC Codes while keeping selections', async () => {
    const user = await openTransfer()
    const sourceBox = screen.getByRole('region', { name: 'Transfer from' })
    const destinationBox = screen.getByRole('region', { name: 'Transfer to' })
    expect(within(sourceBox).getAllByRole('textbox')).toHaveLength(1)
    expect(within(destinationBox).getAllByRole('textbox')).toHaveLength(1)
    const search = screen.getByLabelText('Source search')
    await user.click(within(sourceBox).getByRole('button', { name: 'Next page' }))
    await user.type(search, '  aSh  ')
    await user.click(await screen.findByLabelText('Select policy 000123'))
    expect(screen.queryByLabelText('Select policy 000456')).not.toBeInTheDocument()
    await user.clear(search)
    await user.type(search, '045')
    await user.click(await screen.findByLabelText('Select policy 000456'))
    expect(screen.queryByLabelText('Select policy 000123')).not.toBeInTheDocument()
    await user.clear(search)
    await user.type(search, 'fc00')
    expect(await screen.findByLabelText('Select policy 000123')).toBeChecked()
    expect(screen.getByLabelText('Select policy 000456')).toBeChecked()
    expect(screen.getByLabelText('Select policy 000789')).not.toBeChecked()
    await user.clear(search)
    await user.type(search, 'no matches')
    expect(await within(sourceBox).findByText('No matching policies')).toBeVisible()
    await user.clear(search)
    expect(await screen.findByLabelText('Select policy 000123')).toBeChecked()
  })

  it('shows a stale-selection error and clears snapshots before retrying', async () => {
    fail = true
    const user = await openTransfer()
    await user.click(screen.getByLabelText('Select policy 000123'))
    await user.click(screen.getByLabelText('Use FC Code FC002 from policy 000789'))
    await user.click(screen.getByRole('button', { name: 'Review transfer' }))
    await user.click(screen.getByRole('button', { name: 'Transfer policies' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('A selected policy has changed')
    await user.click(screen.getByRole('button', { name: 'Refresh and clear selection' }))
    expect(screen.getByText('0 policies selected')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Review transfer' })).toBeDisabled()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
