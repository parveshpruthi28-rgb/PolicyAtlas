import { createContext, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowRight, KeyRound, ShieldCheck } from 'lucide-react'
import { authReturn, localAuth, supabase } from './lib'
import { detectAuthReturn, signupRedirect } from './authReturn'
import { ErrorNotice, Loading } from './components/ui'

const AuthContext = createContext({ token: '', email: '', userId: '', signOut: async () => {} })
export const useAuth = () => useContext(AuthContext)
export function Brand() { return <div className="brand"><span className="brand-mark"><ShieldCheck size={24} strokeWidth={1.7} /></span><span>Policy<span className="brand-light">Atlas</span><small>YOUR POLICY WORKSPACE</small></span></div> }

export function AuthGate({ children }: { children: ReactNode }) {
  const cache = useQueryClient()
  const [token, setToken] = useState('')
  const [email, setEmail] = useState('')
  const [userId, setUserId] = useState('')
  const [loading, setLoading] = useState(!localAuth && !!supabase)
  const [recovery, setRecovery] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [callback] = useState(() => authReturn ?? detectAuthReturn())
  const [notice, setNotice] = useState('')
  const requireSignIn = useRef(false)
  useEffect(() => {
    if (!supabase || localAuth) return
    let active = true
    let initializingCallback = !!callback
    let passwordRecovery = callback?.kind === 'recovery'
    const { data } = supabase.auth.onAuthStateChange((event, session) => {
      if (!active) return
      if (event === 'PASSWORD_RECOVERY') passwordRecovery = true
      if (initializingCallback || requireSignIn.current) return
      if (event === 'SIGNED_OUT') cache.clear()
      setToken(session?.access_token ?? ''); setEmail(session?.user.email ?? ''); setUserId(session?.user.id ?? ''); setLoading(false)
      if (event === 'PASSWORD_RECOVERY') setRecovery(true)
    })
    async function loadSession() {
      const initialized = await supabase!.auth.initialize()
      const result = await supabase!.auth.getSession()
      return { data: result.data, error: initialized.error ?? result.error }
    }
    loadSession().then(async ({ data, error: sessionError }) => {
      if (!active) return
      if (callback && !(passwordRecovery && callback.kind !== 'signup' && !sessionError && !callback.failed)) {
        requireSignIn.current = true
        cache.clear()
        setToken(''); setEmail(''); setUserId(''); setRecovery(false)
        const result = await supabase!.auth.signOut({ scope: 'local' })
        if (!active) return
        if (result.error) { setError(new Error('Could not clear the previous session. Reload this confirmation link before signing in.')); setLoading(false); return }
        setNotice('Sign in with the email and password you registered. New accounts require administrator approval.')
        if (sessionError || callback.failed) setError(new Error('The confirmation link could not complete sign-in. Try signing in with your registered account, or request a new confirmation email if it is still unverified.'))
        window.history.replaceState(null, '', '/')
        initializingCallback = false
        setLoading(false)
        return
      }
      if (sessionError) setError(sessionError)
      initializingCallback = false
      setToken(data.session?.access_token ?? ''); setEmail(data.session?.user.email ?? ''); setUserId(data.session?.user.id ?? ''); setRecovery(passwordRecovery); setLoading(false)
    }).catch(e => { if (active) { if (callback) { requireSignIn.current = true; cache.clear() }; initializingCallback = false; setError(e); setLoading(false) } })
    return () => { active = false; data.subscription.unsubscribe() }
  }, [cache, callback])
  async function signOut() {
    const result = await supabase?.auth.signOut({ scope: 'local' })
    if (result?.error) throw result.error
    cache.clear(); setToken(''); setEmail(''); setUserId(''); setRecovery(false)
  }
  if (loading) return <main className="auth-loading"><Brand /><Loading label="Checking your session…" /></main>
  if (token && !recovery) return <AuthContext.Provider key={userId} value={{ token, email, userId, signOut }}>{children}</AuthContext.Provider>
  return <Login error={error} initialNotice={notice} recovery={recovery} onLogin={(value, name, id) => { requireSignIn.current = false; setToken(value); setEmail(name); setUserId(id) }} onRecovered={() => setRecovery(false)} />
}

function Login({ error: initialError, initialNotice, recovery, onLogin, onRecovered }: {
  error: unknown; initialNotice: string; recovery: boolean; onLogin: (token: string, email: string, userId: string) => void; onRecovered: () => void
}) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [repeat, setRepeat] = useState('')
  const [fullName, setFullName] = useState('')
  const [signup, setSignup] = useState(false)
  const [verificationEmail, setVerificationEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(initialError)
  const [notice, setNotice] = useState(initialNotice)
  const [reset, setReset] = useState(false)
  const configured = localAuth || !!supabase
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(null); setNotice('')
    try {
      if (localAuth) { onLogin(password, 'Local workspace', 'local-developer'); return }
      if (!supabase) throw new Error('Supabase login has not been configured.')
      if (recovery) {
        if (password !== repeat) throw new Error('Passwords do not match.')
        const { error } = await supabase.auth.updateUser({ password }); if (error) throw error
        onRecovered()
      } else if (signup) {
        if (!fullName.trim()) throw new Error('Enter your full name.')
        if (password !== repeat) throw new Error('Passwords do not match.')
        const { data, error } = await supabase.auth.signUp({ email, password, options: { data: { full_name: fullName.trim() }, emailRedirectTo: signupRedirect() } })
        if (error) throw error
        if (data.session) onLogin(data.session.access_token, email, data.session.user.id)
        else { setVerificationEmail(email); setNotice('Check your email to confirm your account, then sign in. Your access request will be sent for approval.'); setSignup(false); setPassword(''); setRepeat('') }
      } else if (reset) {
        const { error } = await supabase.auth.resetPasswordForEmail(email, { redirectTo: window.location.origin })
        if (error) throw error
        setNotice('If this email belongs to an account, a password reset link will arrive shortly.'); setReset(false)
      } else {
        const { data, error } = await supabase.auth.signInWithPassword({ email, password })
        if (error) throw error
        onLogin(data.session.access_token, email, data.session.user.id)
      }
    } catch (e) { setError(e) } finally { setBusy(false) }
  }
  return <div className="login-layout">
    <aside className="login-story"><Brand /><div className="story-content"><span className="eyebrow">A LITTLE CLARITY. EVERY DAY.</span><h1>Every policy.<br />One clear view.</h1><p>A quieter way to manage your policies,<br className="desktop-only" /> paperwork, and everything in between.</p><div className="story-orbit"><ShieldCheck size={68} strokeWidth={1} /><span className="orbit-label orbit-one">Organized records</span><span className="orbit-label orbit-two">Original documents</span><span className="orbit-label orbit-three">Peace of mind</span></div></div><span className="story-footer">Your records, thoughtfully organized.</span></aside>
    <main className="login-main"><div className="login-form"><span className="login-icon"><KeyRound size={25} /></span><span className="eyebrow">WELCOME TO POLICYATLAS</span>
      <h2>{recovery ? 'Choose your password' : signup ? 'Create your account.' : reset ? 'Reset your password' : 'Your workspace awaits.'}</h2>
      <p>{localAuth ? 'Connect to your local development backend.' : recovery ? 'Set a new password for your PolicyAtlas account.' : signup ? 'A private policy register, ready after email verification and approval.' : reset ? 'We’ll email you a link to set a new password.' : 'Sign in to pick up where you left off.'}</p>
      {!configured && <div className="setup-notice"><strong>One small setup step</strong><p>Configure the public Supabase URL and publishable key in the frontend environment settings. See <code>docs/frontend.md</code> for instructions.</p></div>}
      <form onSubmit={submit}>
        {signup && !localAuth && <label className="field">Full name<input autoComplete="name" required maxLength={200} value={fullName} onChange={e => setFullName(e.target.value)} /></label>}
        {!localAuth && !recovery && <label className="field">Email address<input type="email" autoComplete="username" required value={email} onChange={e => setEmail(e.target.value)} placeholder="you@example.com" /></label>}
        {(!reset || localAuth) && <label className="field">{localAuth ? 'Local development token' : recovery ? 'New password' : 'Password'}<input type="password" autoComplete={recovery || signup ? 'new-password' : 'current-password'} minLength={recovery || signup ? 8 : 1} required value={password} onChange={e => setPassword(e.target.value)} placeholder={localAuth ? 'Enter the token from your local .env' : 'Enter your password'} /></label>}
        {(recovery || signup) && <label className="field">Confirm password<input type="password" autoComplete="new-password" minLength={8} required value={repeat} onChange={e => setRepeat(e.target.value)} /></label>}
        {!!error && <ErrorNotice error={error} />}{notice && <p className="success-notice" role="status">{notice}</p>}
        <button className="button button-primary login-submit" disabled={busy || !configured}>{busy ? 'Please wait…' : recovery ? 'Save password' : signup ? 'Create account' : reset ? 'Send reset link' : 'Sign in to workspace'}<ArrowRight size={17} /></button>
      </form>
      {!localAuth && !recovery && <div className="login-links">{!signup && <button disabled={busy} className="text-button reset-link" onClick={() => { setReset(!reset); setError(null); setNotice('') }}>{reset ? 'Back to sign in' : 'Forgot your password?'}</button>}<button disabled={busy} className="text-button reset-link" onClick={() => { setSignup(!signup); setReset(false); setError(null); setNotice(''); setPassword(''); setRepeat('') }}>{signup ? 'Already have an account? Sign in' : 'New here? Create an account'}</button></div>}
      {verificationEmail && !signup && <button disabled={busy} className="text-button reset-link" onClick={async () => {
        setBusy(true); setError(null)
        try { const result = await supabase!.auth.resend({ type: 'signup', email: verificationEmail, options: { emailRedirectTo: signupRedirect() } }); if (result.error) throw result.error; setNotice('Confirmation email requested. Please check your inbox.') } catch (e) { setError(e) } finally { setBusy(false) }
      }}>Resend confirmation email</button>}
      <p className="login-footnote"><ShieldCheck size={15} />A private workspace for approved accounts.</p>
    </div></main>
  </div>
}
