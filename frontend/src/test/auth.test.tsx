import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthGate, useAuth } from '../auth'

const { auth } = vi.hoisted(() => ({ auth: {
  initialize: vi.fn(), getSession: vi.fn(), onAuthStateChange: vi.fn(), signUp: vi.fn(), signInWithPassword: vi.fn(),
  resetPasswordForEmail: vi.fn(), updateUser: vi.fn(), signOut: vi.fn(), resend: vi.fn(),
} }))
vi.mock('../lib', async importOriginal => ({ ...await importOriginal<typeof import('../lib')>(), authReturn: null, localAuth: false, supabase: { auth } }))
beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState(null, '', '/')
  auth.initialize.mockResolvedValue({ error: null })
  auth.signOut.mockResolvedValue({ error: null })
  auth.getSession.mockResolvedValue({ data: { session: null }, error: null })
  auth.onAuthStateChange.mockReturnValue({ data: { subscription: { unsubscribe: vi.fn() } } })
  auth.signUp.mockResolvedValue({ data: { user: { id: 'new-user' }, session: null }, error: null })
  auth.resend.mockResolvedValue({ data: {}, error: null })
  auth.resetPasswordForEmail.mockResolvedValue({ error: null })
})
async function openSignup() {
  const user = userEvent.setup()
  render(<QueryClientProvider client={new QueryClient()}><AuthGate><p>Signed in</p></AuthGate></QueryClientProvider>)
  await user.click(await screen.findByRole('button', { name: 'New here? Create an account' }))
  await user.type(screen.getByLabelText('Full name'), 'Sample Applicant')
  await user.type(screen.getByLabelText('Email address'), 'sample@example.test')
  await user.type(screen.getByLabelText('Password', { exact: true }), 'sample-pass-123')
  return user
}
describe('Supabase signup', () => {
  it('creates an Auth account with the name and asks for email verification', async () => {
    const user = await openSignup()
    await user.type(screen.getByLabelText('Confirm password'), 'sample-pass-123')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    await waitFor(() => expect(auth.signUp).toHaveBeenCalledWith({ email: 'sample@example.test', password: 'sample-pass-123', options: { data: { full_name: 'Sample Applicant' }, emailRedirectTo: `${window.location.origin}/auth/confirm` } }))
    expect(await screen.findByRole('status')).toHaveTextContent('Check your email')
    expect(screen.queryByText('Signed in')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Resend confirmation email' }))
    expect(auth.resend).toHaveBeenCalledWith({ type: 'signup', email: 'sample@example.test', options: { emailRedirectTo: `${window.location.origin}/auth/confirm` } })
  })
  it('keeps mismatched passwords from being submitted', async () => {
    const user = await openSignup()
    await user.type(screen.getByLabelText('Confirm password'), 'different-pass-123')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Passwords do not match')
    expect(auth.signUp).not.toHaveBeenCalled()
  })
  it('shows Supabase signup errors and allows a retry', async () => {
    auth.signUp.mockResolvedValue({ data: {}, error: new Error('Signups are disabled') })
    const user = await openSignup()
    await user.type(screen.getByLabelText('Confirm password'), 'sample-pass-123')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Signups are disabled')
    expect(screen.getByRole('button', { name: 'Create account' })).toBeEnabled()
  })
})

describe('Confirmation session isolation', () => {
  const session = { access_token: 'saved-admin-token', user: { id: 'admin', email: 'admin@example.test' } }
  function open() { render(<QueryClientProvider client={new QueryClient()}><AuthGate><p>Private register opened</p></AuthGate></QueryClientProvider>) }
  it.each(['/auth/confirm?code=example', '/?code=old-link', '/#error=access_denied&error_code=otp_expired'])('never opens a saved admin session from %s', async path => {
    window.history.replaceState(null, '', path)
    auth.getSession.mockResolvedValue({ data: { session }, error: null })
    open()
    expect(await screen.findByRole('button', { name: 'Sign in to workspace' })).toBeVisible()
    expect(auth.signOut).toHaveBeenCalledWith({ scope: 'local' })
    expect(screen.queryByText('Private register opened')).not.toBeInTheDocument()
    expect(window.location.search).toBe('')
    expect(window.location.hash).toBe('')
    const callback = auth.onAuthStateChange.mock.calls[0][0]
    callback('SIGNED_IN', session)
    expect(screen.queryByText('Private register opened')).not.toBeInTheDocument()
  })
  it('shows callback errors instead of falling back to a saved session', async () => {
    window.history.replaceState(null, '', '/auth/confirm?code=invalid')
    auth.initialize.mockResolvedValue({ error: new Error('Missing verifier') })
    auth.getSession.mockResolvedValue({ data: { session }, error: null })
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('confirmation link could not complete')
    expect(screen.queryByText('Private register opened')).not.toBeInTheDocument()
  })
  it('allows an ordinary existing session when no email callback is present', async () => {
    auth.getSession.mockResolvedValue({ data: { session }, error: null })
    open()
    expect(await screen.findByText('Private register opened')).toBeVisible()
    expect(auth.signOut).not.toHaveBeenCalled()
  })
  it('opens only the account whose password is supplied after confirmation', async () => {
    window.history.replaceState(null, '', '/auth/confirm?code=example')
    auth.getSession.mockResolvedValue({ data: { session }, error: null })
    auth.signInWithPassword.mockResolvedValue({ data: { session: { access_token: 'new-token', user: { id: 'new-user' } } }, error: null })
    function Identity() { return <p>Account {useAuth().userId}</p> }
    render(<QueryClientProvider client={new QueryClient()}><AuthGate><Identity /></AuthGate></QueryClientProvider>)
    const user = userEvent.setup()
    await screen.findByRole('button', { name: 'Sign in to workspace' })
    await user.type(screen.getByLabelText('Email address'), 'new@example.test')
    await user.type(screen.getByLabelText('Password'), 'new-user-password')
    await user.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
    expect(await screen.findByText('Account new-user')).toBeVisible()
    expect(screen.queryByText('Account admin')).not.toBeInTheDocument()
  })
  it('keeps a valid password recovery callback in the password form', async () => {
    window.history.replaceState(null, '', '/?code=recovery')
    auth.initialize.mockImplementation(async () => {
      auth.onAuthStateChange.mock.calls[0][0]('PASSWORD_RECOVERY', session)
      return { error: null }
    })
    auth.getSession.mockResolvedValue({ data: { session }, error: null })
    open()
    expect(await screen.findByRole('heading', { name: 'Choose your password' })).toBeVisible()
    expect(screen.queryByText('Private register opened')).not.toBeInTheDocument()
    expect(auth.signOut).not.toHaveBeenCalled()
  })
})
