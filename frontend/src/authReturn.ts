export function detectAuthReturn() {
  const url = new URL(window.location.href)
  const hash = new URLSearchParams(url.hash.slice(1))
  if (url.pathname === '/auth/confirm') return { kind: 'signup' as const, failed: url.searchParams.has('error') || hash.has('error') }
  if (url.searchParams.has('code') || url.searchParams.has('error') || hash.has('access_token') || hash.has('error')) {
    return { kind: hash.get('type') === 'recovery' ? 'recovery' as const : 'unknown' as const, failed: url.searchParams.has('error') || hash.has('error') }
  }
  return null
}

export const signupRedirect = () => `${window.location.origin}/auth/confirm`
