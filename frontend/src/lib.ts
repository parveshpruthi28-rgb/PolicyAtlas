import { createClient } from '@supabase/supabase-js'
import { detectAuthReturn } from './authReturn'

// Capture callback markers before Supabase consumes/removes the code from the URL.
export const authReturn = detectAuthReturn()

export const API_URL = (import.meta.env.VITE_API_URL || '/backend').replace(/\/$/, '')
export const localAuth = import.meta.env.DEV && import.meta.env.VITE_AUTH_MODE === 'development'
const publicKey = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY || ''
function validPublicKey(key: string) {
  if (key.startsWith('sb_publishable_')) return true
  try { return JSON.parse(atob(key.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).role === 'anon' } catch { return false }
}
export const supabase = import.meta.env.VITE_SUPABASE_URL && validPublicKey(publicKey)
  ? createClient(import.meta.env.VITE_SUPABASE_URL, publicKey, {
    auth: { flowType: 'pkce', detectSessionInUrl: true, autoRefreshToken: true, persistSession: true },
  }) : null

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}
function detailMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map(d => `${d.loc?.slice(1).join('.') || 'Value'}: ${d.msg}`).join('; ')
  if (detail && typeof detail === 'object' && 'message' in detail) return String(detail.message)
  return 'The request could not be completed. Please try again.'
}
let activeWorkspaceId: string | null = null
export function setActiveWorkspaceId(value: string | null) { activeWorkspaceId = value }

export async function request<T>(path: string, token: string, options: RequestInit = {}): Promise<T> {
  // Capture scope before awaiting auth: a switch cannot retarget an in-flight request.
  const workspaceId = activeWorkspaceId
  // Fetch the current session for every request so refreshed tokens take effect.
  const accessToken = localAuth ? token : (await supabase?.auth.getSession())?.data.session?.access_token ?? token
  const headers = new Headers(options.headers)
  headers.set('Authorization', `Bearer ${accessToken}`)
  if (workspaceId) headers.set('X-Workspace-ID', workspaceId)
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  let response: Response
  try { response = await fetch(`${API_URL}${path}`, { ...options, headers, cache: 'no-store', signal: options.signal ?? AbortSignal.timeout(180_000) }) }
  catch (error) {
    if (options.signal?.aborted) throw error
    throw new ApiError(0, 'Could not reach the server. It may be starting up; check your connection and try again.')
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new ApiError(response.status, detailMessage(payload.detail))
  }
  if (path.split('?')[0].endsWith('/download')) return await response.blob() as T
  return await response.json() as T
}
export const json = (value: unknown) => JSON.stringify(value)
export function timestamp(value: string | null) {
  if (!value) return '—'
  return new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(value))
}
export function fileSize(value: number) {
  return value < 1024 * 1024 ? `${(value / 1024).toFixed(1)} KB` : `${(value / 1024 / 1024).toFixed(1)} MB`
}
