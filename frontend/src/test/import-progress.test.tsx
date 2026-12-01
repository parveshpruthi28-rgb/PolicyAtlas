import { useState } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import { AuthGate } from '../auth'
import ReviewModal from '../components/ReviewModal'
import { emptyValues, type ImportSaveJob } from '../types'

let job: ImportSaveJob | null
let loseStartResponse: boolean
let startResponse: Promise<void> | undefined
let fetchMock: ReturnType<typeof vi.fn>
const notify = vi.fn()
const response = (data: unknown) => new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
const running = (): ImportSaveJob => ({ id: 'job-1', import_id: 'test', status: 'running', phase: 'saving', percent: 33,
  processed_rows: 100, total_rows: 300, elapsed_seconds: 10, eta_seconds: 20, result: null, error: null })
beforeEach(() => {
  job = null; loseStartResponse = false; startResponse = undefined; notify.mockReset()
  fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, 'http://localhost')
    if (url.pathname.endsWith('/save')) {
      if (init.method === 'POST') {
        job = running()
        if (startResponse) await startResponse
        if (loseStartResponse) throw new Error('Connection lost after accepting the save')
      }
      return response(job)
    }
    if (url.pathname.endsWith('/imports/test')) return response({ id: 'test', status: job?.status === 'succeeded' ? 'committed' : 'preview',
      uploaded_file: { original_filename: 'test.xlsx' }, document_type: 'xlsx', total_rows: 1, counts: { new: 1 },
      rows: [{ row_id: 'row-1', row_number: 1, values: { ...emptyValues(), policy_number: '000123', policy_holder: 'Sample Person' },
        warnings: [], errors: [], proposed_action: 'new', current_version: null, changes: {}, requires_decision: false, conflicting_import_ids: [] }],
      commit_result: job?.result ?? null })
    throw new Error(`Unexpected request ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)
})
function Harness() {
  const [open, setOpen] = useState(true)
  return <>{open ? <ReviewModal id="test" onClose={() => setOpen(false)} notify={notify} /> : <button onClick={() => setOpen(true)}>Open import</button>}</>
}
async function openReview() {
  const user = userEvent.setup()
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  render(<QueryClientProvider client={cache}><AuthGate><Harness /></AuthGate></QueryClientProvider>)
  await user.type(screen.getByLabelText('Local development token'), 'test-token')
  await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
  if (job?.status === 'running' || job?.status === 'queued') await screen.findByRole('dialog', { name: 'Saving your import' })
  else await screen.findByText('Sample Person')
  return user
}
async function confirmSave(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Confirm import' }))
  expect(screen.getByText(/After confirmation, saving continues/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Save to policy register' }))
}

it('closes the progress popup while saving continues and resumes without another save', async () => {
  const user = await openReview()
  await confirmSave(user)
  const popup = await screen.findByRole('dialog', { name: 'Saving your import' })
  await waitFor(() => expect(within(popup).getByRole('progressbar', { name: 'Import save progress' })).toHaveValue(33))
  expect(screen.queryByRole('dialog', { name: 'Review your extracted policies' })).not.toBeInTheDocument()
  expect(screen.getByText('33%')).toBeVisible()
  expect(screen.getByText(/100 of 300 rows processed/)).toHaveTextContent('About 20s remaining')
  expect(within(popup).getByRole('button', { name: 'Close' })).toBeEnabled()
  expect(within(popup).queryByRole('button', { name: /Cancel|Back|Confirm import|Discard entire import/ })).not.toBeInTheDocument()
  await user.keyboard('{Escape}')
  fireEvent.pointerDown(document.querySelector('.modal-overlay')!)
  fireEvent.click(document.querySelector('.modal-overlay')!)
  expect(screen.getByRole('dialog', { name: 'Saving your import' })).toBeVisible()
  await user.click(within(popup).getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('dialog', { name: 'Saving your import' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Open import' })).toBeVisible()
  job = { ...running(), percent: 66, processed_rows: 200 }
  await user.click(screen.getByRole('button', { name: 'Open import' }))
  await waitFor(() => expect(screen.getByRole('progressbar', { name: 'Import save progress' })).toHaveValue(66), { timeout: 2500 })
  job = { ...running(), status: 'succeeded', percent: 100, phase: 'complete', processed_rows: 300,
    result: { inserted: 300, updated: 0, unchanged: 0, skipped: 0 } }
  await screen.findByText('Everything is accounted for.', {}, { timeout: 2500 })
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  expect(screen.queryByRole('dialog', { name: 'Saving your import' })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Close' }))
  expect(screen.getByRole('button', { name: 'Open import' })).toBeVisible()
  expect(fetchMock.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(1)
  expect(notify).toHaveBeenCalledWith('Import saved: 300 added, 0 updated, 0 unchanged, 0 skipped.')
})

it('recovers a running save after its start response is lost', async () => {
  loseStartResponse = true
  const user = await openReview()
  await confirmSave(user)
  await waitFor(() => expect(screen.getByRole('progressbar', { name: 'Import save progress' })).toHaveValue(33))
  expect(screen.queryByRole('button', { name: 'Confirm import' })).not.toBeInTheDocument()
})

it('enables closing once the server accepts the save and releases the popup on failure', async () => {
  let release: () => void = () => {}
  startResponse = new Promise<void>(resolve => { release = resolve })
  const user = await openReview()
  try {
    await confirmSave(user)
    const popup = await screen.findByRole('dialog', { name: 'Saving your import' })
    expect(within(popup).getByRole('progressbar')).not.toHaveAttribute('value')
    expect(within(popup).getByRole('button', { name: 'Close' })).toBeDisabled()
    expect(within(popup).queryByRole('button', { name: /Back|Cancel/ })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(popup).toBeVisible()
  } finally { release() }
  await waitFor(() => expect(screen.getByRole('progressbar')).toHaveValue(33))
  expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled()
  job = { ...running(), status: 'failed', error: { status: 503, detail: 'Save failed. No partial changes were saved.' } }
  expect(await screen.findByText('Save failed. No partial changes were saved.', {}, { timeout: 2500 })).toBeVisible()
  expect(screen.queryByRole('dialog', { name: 'Saving your import' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Refresh preview' })).toBeVisible()
})

it('restores progress and a Close button when opening an already running import', async () => {
  job = { ...running(), percent: 66, processed_rows: 200 }
  await openReview()
  expect(screen.getByRole('dialog', { name: 'Saving your import' })).toBeVisible()
  expect(screen.getByRole('progressbar')).toHaveValue(66)
  expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled()
  expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument()
  expect(fetchMock.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0)
})

it('reports a failed save without showing completion or retrying automatically', async () => {
  job = { ...running(), status: 'failed', error: { status: 503, detail: 'Save failed. No partial changes were saved.' } }
  await openReview()
  expect(await screen.findByText('Save failed. No partial changes were saved.')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Refresh preview' })).toBeVisible()
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  expect(screen.queryByText('Everything is accounted for.')).not.toBeInTheDocument()
  await waitFor(() => expect(fetchMock.mock.calls.filter(([, init]) => init.method === 'POST')).toHaveLength(0))
})
