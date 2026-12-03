import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, RefreshCw, ShieldCheck, UserRoundCheck, X } from 'lucide-react'
import { useAuth } from '../auth'
import type { Account, AccountStatus } from '../accounts'
import { json, request, timestamp } from '../lib'
import { Empty, ErrorNotice, Loading, Modal, Pagination } from './ui'

const labels: Record<AccountStatus, string> = { pending: 'Awaiting approval', active: 'Approved', rejected: 'Rejected', disabled: 'Disabled' }
export default function UserApprovalsModal({ onClose }: { onClose: () => void }) {
  const { token } = useAuth()
  const [filter, setFilter] = useState<AccountStatus | ''>('pending')
  const [offset, setOffset] = useState(0)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [notice, setNotice] = useState('')
  const users = useQuery({ queryKey: ['user-approvals', filter, offset], queryFn: ({ signal }) => request<{ items: Account[]; total: number }>(`/api/v1/admin/users?offset=${offset}&limit=25${filter ? `&status=${filter}` : ''}`, token, { signal }), refetchInterval: 30_000 })
  async function decide(user: Account, status: 'active' | 'rejected' | 'disabled') {
    setBusy(user.id); setError(null); setNotice('')
    try {
      await request(`/api/v1/admin/users/${encodeURIComponent(user.id)}/access`, token, { method: 'PATCH', body: json({ status, expected_version: user.version }) })
      setNotice(`${user.full_name || user.email}: ${labels[status].toLowerCase()}.`)
    } catch (e) { setError(e) } finally { setBusy(''); await users.refetch() }
  }
  return <Modal fixedActions title="User approvals" description="Review access requests for PolicyAtlas" onClose={onClose} wide>
    <div className="modal-body approvals-body">
    <div className="approvals-toolbar"><label className="field">Account status<select value={filter} onChange={e => { setFilter(e.target.value as AccountStatus | ''); setOffset(0) }}><option value="pending">Awaiting approval</option><option value="active">Approved</option><option value="rejected">Rejected</option><option value="disabled">Disabled</option><option value="">All accounts</option></select></label><button className="button" aria-label="Refresh requests" onClick={() => void users.refetch()} disabled={users.isFetching}><RefreshCw size={16} />Refresh</button></div>
    {!!error && <ErrorNotice error={error} />}{users.error && <ErrorNotice error={users.error} retry={() => void users.refetch()} />}{notice && <p className="success-notice" role="status">{notice}</p>}
    {users.isPending ? <Loading label="Loading access requests…" /> : users.data?.items.length ? <div className="approval-list">{users.data.items.map(user => <article className="approval-card" key={user.id} aria-label={`Account ${user.email || user.id}`}><div className="approval-card-heading"><span className="approval-avatar"><UserRoundCheck size={22} /></span><div><h3>{user.full_name || 'Profile incomplete'}</h3><p>{user.email || user.id}</p></div><span className={`account-status account-status-${user.status}`}>{labels[user.status]}</span></div>
      {user.agency_name && <p className="approval-agency">{user.agency_name}</p>}<div className="approval-card-footer"><small>Requested {timestamp(user.created_at)}{user.reviewed_at && <> · Last reviewed {timestamp(user.reviewed_at)}</>}</small>
      {user.is_admin ? <span className="approval-admin"><ShieldCheck size={15} />Administrator</span> : <div className="approval-actions">
        {user.status === 'pending' && <button className="button" disabled={!!busy} onClick={() => void decide(user, 'rejected')}><X size={15} />Reject</button>}
        {user.status !== 'active' && <button className="button button-primary" disabled={!!busy || !user.full_name || !user.email} onClick={() => void decide(user, 'active')}><Check size={15} />{busy === user.id ? 'Saving…' : 'Approve'}</button>}
        {user.status === 'active' && <button className="button" disabled={!!busy} onClick={() => void decide(user, 'disabled')}>Disable access</button>}
      </div>}</div></article>)}</div> : !users.error && <Empty icon={<UserRoundCheck size={27} />} title="No accounts to review" description="New verified registrations will appear here." />}
    </div><div className="modal-footer approvals-footer">{users.data && <Pagination offset={offset} limit={25} total={users.data.total} onChange={setOffset} />}<button className="button" onClick={onClose}>Close</button></div>
  </Modal>
}
