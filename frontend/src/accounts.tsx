import { createContext, useContext, useState, type FormEvent, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Clock3, LogOut, RefreshCw, ShieldCheck, UserRound } from 'lucide-react'
import { Brand, useAuth } from './auth'
import { ApiError, json, request } from './lib'
import { ErrorNotice, Loading, Modal } from './components/ui'

export type AccountStatus = 'pending' | 'active' | 'rejected' | 'disabled'
export type Account = {
  id: string; email: string; full_name: string; mobile: string; agency_name: string;
  date_of_birth: string | null; status: AccountStatus; version: number; is_admin: boolean;
  created_at: string; updated_at: string; reviewed_at: string | null; reviewed_by: string | null;
}
const AccountContext = createContext({ account: null as Account | null, refreshAccount: async (): Promise<Account | undefined> => undefined })
export const useAccount = () => useContext(AccountContext)

export function AccountGate({ children }: { children: ReactNode }) {
  const { token, userId, signOut } = useAuth()
  const profile = useQuery({ queryKey: ['account', userId], queryFn: ({ signal }) => request<Account>('/api/v1/account', token, { signal }), refetchInterval: 30_000 })
  const [editing, setEditing] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const account = profile.data
  const refreshAccount = async () => (await profile.refetch()).data
  if (profile.isPending) return <main className="auth-loading"><Brand /><Loading label="Checking your account…" /></main>
  if (profile.error || !account) return <main className="auth-loading"><ErrorNotice error={profile.error || new Error('Your account could not be loaded.')} retry={() => void profile.refetch()} />{!!error && <ErrorNotice error={error} />}<button className="button" onClick={() => void signOut().catch(setError)}>Return to sign in</button></main>
  return <AccountContext.Provider value={{ account, refreshAccount }}>
    {account.status === 'active' ? children : <main className="account-wait-layout"><section className="account-wait-card"><Brand /><span className="account-wait-icon"><Clock3 size={30} /></span><span className="eyebrow">YOUR POLICYATLAS ACCOUNT</span>
      <h1>{account.status === 'pending' ? 'Awaiting approval' : account.status === 'rejected' ? 'Request not approved' : 'Access is disabled'}</h1>
      <p>{account.status === 'pending' ? 'Your email is verified. An administrator will review your request before you can open your private register.' : 'Please contact the PolicyAtlas administrator about your account.'}</p>
      <div className="account-identity"><strong>{account.full_name || 'Complete your profile'}</strong><span>{account.email}</span></div>
      {!account.full_name && <p>Add your full name so the administrator can review your request.</p>}
      <div className="account-wait-actions"><button className="button" onClick={() => setEditing(true)}><UserRound size={16} />Edit profile</button><button className="button button-primary" disabled={profile.isFetching} onClick={() => void profile.refetch()}><RefreshCw size={16} className={profile.isFetching ? 'spin' : ''} />Check approval</button></div>
      {!!error && <ErrorNotice error={error} />}<button className="text-button" onClick={() => void signOut().catch(setError)}><LogOut size={15} />Sign out</button>
    </section></main>}
    {editing && <ProfileModal onClose={() => setEditing(false)} />}
  </AccountContext.Provider>
}

export function ProfileModal({ onClose }: { onClose: () => void }) {
  const { account, refreshAccount } = useAccount()
  const { token } = useAuth()
  const [fullName, setFullName] = useState(account?.full_name || '')
  const [mobile, setMobile] = useState(account?.mobile || '')
  const [agency, setAgency] = useState(account?.agency_name || '')
  const [dob, setDob] = useState(account?.date_of_birth || '')
  const [version, setVersion] = useState(account!.version)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(null)
    try {
      await request<Account>('/api/v1/account', token, { method: 'PATCH', body: json({ full_name: fullName, mobile, agency_name: agency, date_of_birth: dob || null, expected_version: version }) })
      await refreshAccount(); onClose()
    } catch (e) { setError(e) } finally { setBusy(false) }
  }
  async function reload() {
    setBusy(true)
    try {
      const fresh = await refreshAccount()
      if (!fresh) throw new Error('Your profile could not be refreshed. Please try again.')
      setFullName(fresh.full_name); setMobile(fresh.mobile); setAgency(fresh.agency_name)
      setDob(fresh.date_of_birth || ''); setVersion(fresh.version); setError(null)
    } catch (e) { setError(e) } finally { setBusy(false) }
  }
  return <Modal fixedActions title="My profile" description="Your account details" onClose={onClose} dismissible={!busy}>
    <form className="profile-form" onSubmit={save}><div className="modal-body"><div className="profile-email"><ShieldCheck size={17} /><span>{account?.email || 'Local development account'}</span></div><div className="profile-fields">
      <label className="field">Full name<input autoComplete="name" required maxLength={200} value={fullName} onChange={e => setFullName(e.target.value)} /></label>
      <label className="field">Mobile number <small>Optional</small><input type="tel" autoComplete="tel" maxLength={40} value={mobile} onChange={e => setMobile(e.target.value)} /></label>
      <label className="field">Date of birth <small>Optional</small><input type="date" autoComplete="bday" value={dob} onChange={e => setDob(e.target.value)} /></label>
      <label className="field">Agency / business name <small>Optional</small><input autoComplete="organization" maxLength={200} value={agency} onChange={e => setAgency(e.target.value)} /></label>
    </div>{!!error && <ErrorNotice error={error} />}{error instanceof ApiError && error.status === 409 && <button type="button" className="text-button" disabled={busy} onClick={() => void reload()}>Reload profile</button>}</div><div className="modal-footer"><button type="button" className="button" disabled={busy} onClick={onClose}>Close</button><button className="button button-primary" disabled={busy || !fullName.trim()}>{busy ? 'Saving…' : 'Save profile'}</button></div></form>
  </Modal>
}
