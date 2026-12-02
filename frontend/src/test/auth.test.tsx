import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AuthGate } from '../auth'

const { auth } = vi.hoisted(() => ({ auth: {
  getSession: vi.fn(), onAuthStateChange: vi.fn(), signUp: vi.fn(), signInWithPassword: vi.fn(),
  resetPasswordForEmail: vi.fn(), updateUser: vi.fn(), signOut: vi.fn(), resend: vi.fn(),
} }))
vi.mock('../lib', async importOriginal => ({ ...await importOriginal<typeof import('../lib')>(), localAuth: false, supabase: { auth } }))
beforeEach(() => {
  vi.clearAllMocks()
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
    await waitFor(() => expect(auth.signUp).toHaveBeenCalledWith({ email: 'sample@example.test', password: 'sample-pass-123', options: { data: { full_name: 'Sample Applicant' }, emailRedirectTo: window.location.origin } }))
    expect(await screen.findByRole('status')).toHaveTextContent('Check your email')
    expect(screen.queryByText('Signed in')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Resend confirmation email' }))
    expect(auth.resend).toHaveBeenCalledWith({ type: 'signup', email: 'sample@example.test', options: { emailRedirectTo: window.location.origin } })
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
