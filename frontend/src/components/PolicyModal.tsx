import { useId, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, Check, History, Pencil, RotateCcw, Save, ShieldCheck } from 'lucide-react'
import { useAuth } from '../auth'
import { ApiError, json, request, timestamp } from '../lib'
import { emptyValues, fields, fieldLabel, type Change, type Policy, type Values } from '../types'
import { Badge, Empty, ErrorNotice, Loading, Modal } from './ui'
import CommissionFlags from './CommissionFlags'
import { useWorkspace } from '../workspaces'
import { OTHER_AGENCY_CODE } from '../agency'

export default function PolicyModal({ policy, initialAgentCode = '', onClose, notify }: { policy: Policy | null; initialAgentCode?: string; onClose: () => void; notify: (value: string) => void }) {
  const { token } = useAuth()
  const { canWrite } = useWorkspace()
  const cache = useQueryClient()
  const agentCodeOptionsId = useId()
  const [current, setCurrent] = useState(policy)
  const [values, setValues] = useState<Values>(policy?.values ?? { ...emptyValues(), agent_code: initialAgentCode })
  const [editing, setEditing] = useState(!policy)
  const [tab, setTab] = useState<'details' | 'history'>('details')
  const [confirm, setConfirm] = useState<'archive' | 'restore' | 'discard' | null>(null)
  const [refreshError, setRefreshError] = useState<unknown>(null)
  const [refreshing, setRefreshing] = useState(false)
  const archived = !!current?.metadata.deleted_at
  const dirty = JSON.stringify(values) !== JSON.stringify(current?.values ?? { ...emptyValues(), agent_code: initialAgentCode })
  const history = useQuery({ queryKey: ['history', current?.values.policy_number], queryFn: ({ signal }) => request<{ items: Change[] }>(`/api/v1/policies/${encodeURIComponent(current!.values.policy_number)}/history?limit=200`, token, { signal }), enabled: !!current && tab === 'history' })
  const save = useMutation({ mutationFn: async () => {
    if (!current) return request<Policy>('/api/v1/policies', token, { method: 'POST', body: json(values) })
    const changes = Object.fromEntries(fields.filter(([key]) => key !== 'policy_number' && values[key] !== current.values[key]).map(([key]) => [key, values[key]]))
    if (!Object.keys(changes).length) return current
    return request<Policy>(`/api/v1/policies/${encodeURIComponent(current.values.policy_number)}`, token, { method: 'PATCH', body: json({ expected_version: current.metadata.version, values: changes }) })
  }, onSuccess: () => { void cache.invalidateQueries(); notify(current ? 'Policy changes saved.' : 'New policy added to your workspace.'); onClose() } })
  const archive = useMutation({ mutationFn: () => request<Policy>(`/api/v1/policies/${encodeURIComponent(current!.values.policy_number)}${confirm === 'restore' ? '/restore' : `?expected_version=${current!.metadata.version}`}`, token, { method: confirm === 'restore' ? 'POST' : 'DELETE', ...(confirm === 'restore' ? { body: json({ expected_version: current!.metadata.version }) } : {}) }), onSuccess: () => { void cache.invalidateQueries(); notify(confirm === 'restore' ? 'Policy restored.' : 'Policy archived. You can restore it later.'); onClose() } })
  async function refresh() {
    setRefreshing(true); setRefreshError(null)
    try {
      const record = await request<Policy>(`/api/v1/policies/${encodeURIComponent(current!.values.policy_number)}?include_archived=true`, token)
      setCurrent(record); setValues(record.values); save.reset(); archive.reset(); setConfirm(null); void cache.invalidateQueries()
    } catch (e) { setRefreshError(e) } finally { setRefreshing(false) }
  }
  const conflict = [save.error, archive.error].some(error => error instanceof ApiError && error.status === 409)
  function close() { if (save.isPending || archive.isPending) return; if (dirty) setConfirm('discard'); else onClose() }
  function submit(e: FormEvent) { e.preventDefault(); save.mutate() }
  return <Modal title={current ? current.values.policy_holder || 'Policy details' : 'Add a policy'} description={current ? `Policy ${current.values.policy_number} · Version ${current.metadata.version}` : 'Enter the details exactly as you want them stored.'} onClose={close} wide>
    {current && <div className="detail-toolbar"><div className="tabs"><button className={tab === 'details' ? 'selected' : ''} onClick={() => setTab('details')}>Policy details</button><button className={tab === 'history' ? 'selected' : ''} onClick={() => setTab('history')}><History size={15} />History</button></div><Badge value={archived ? 'archived' : 'active'} /></div>}
    {tab === 'history' ? <div className="modal-body">{history.isPending ? <Loading label="Loading policy history…" /> : history.error ? <ErrorNotice error={history.error} retry={() => void history.refetch()} /> : history.data?.items.length ? <div className="history-list">{history.data.items.map(change => <article key={change.id}><span className="history-dot"><Check size={14} /></span><div><strong>{change.action.replaceAll('_', ' ')}</strong><small>{timestamp(change.changed_at)}</small><p className="subtle">Account: {change.changed_by}</p>{change.source_filename && <p className="history-source">Source: {change.source_filename}</p>}{change.action === 'choose_family_head' && <p className="subtle">Family head policy: {change.before?.family_head_policy_number || 'Not chosen'} → {change.after?.family_head_policy_number}</p>}{change.before && change.after && <dl>{fields.filter(([key]) => change.before![key] !== change.after![key]).map(([key, label]) => <div key={key}><dt>{label}</dt><dd><del>{change.before![key] || '(empty)'}</del><span> → </span>{change.after![key] || '(empty)'}</dd></div>)}</dl>}</div></article>)}{history.data.items.length === 200 && <p className="subtle">Showing the 200 most recent changes.</p>}</div> : <Empty icon={<History />} title="No changes yet" description="Changes to this policy will appear here." />}</div> : <form onSubmit={submit}>
      <div className="modal-body">{current && <div className="detail-commission-source"><CommissionFlags metadata={current.metadata} /></div>}<div className="preserve-note"><ShieldCheck size={16} />Values are stored exactly as entered, including dates and leading zeros.</div>
        <datalist id={agentCodeOptionsId}><option value={OTHER_AGENCY_CODE}>Miscellaneous policies</option></datalist>
        <div className="field-grid">{fields.map(([key, label]) => <label className={`field ${key === 'address' ? 'field-full' : ''}`} key={key}>{label}{key === 'policy_number' && !current && <span className="required-mark"> *</span>}{editing && !archived ? key === 'address' ? <textarea value={values[key]} maxLength={10000} rows={3} onChange={e => setValues({ ...values, [key]: e.target.value })} /> : <input type="text" list={key === 'agent_code' ? agentCodeOptionsId : undefined} value={values[key]} maxLength={key === 'policy_number' ? 100 : 10000} required={key === 'policy_number'} pattern={key === 'policy_number' ? '[A-Za-z0-9][A-Za-z0-9._-]{0,99}' : undefined} readOnly={key === 'policy_number' && !!current} onChange={e => setValues({ ...values, [key]: e.target.value })} /> : <span className="detail-value">{values[key] || '—'}</span>}</label>)}</div>
        {current && <p className="record-meta">Created {timestamp(current.metadata.created_at)} · Updated {timestamp(current.metadata.updated_at)}</p>}
      </div>
      <div className="modal-footer-stack">{save.error && <ErrorNotice error={save.error} />}{!!refreshError && <ErrorNotice error={refreshError} />}{conflict && <div className="conflict-recovery"><p>This record may have changed. Refresh to load the latest values before trying again. Unsaved edits will be replaced.</p><button type="button" className="button" disabled={refreshing} onClick={() => void refresh()}>{refreshing ? 'Refreshing…' : 'Refresh latest record'}</button></div>}
        <div className="modal-footer"><div>{canWrite && current && <button type="button" className={`button ${archived ? '' : 'button-danger-subtle'}`} onClick={() => { archive.reset(); setConfirm(archived ? 'restore' : 'archive') }} disabled={save.isPending}>{archived ? <RotateCcw size={16} /> : <Archive size={16} />}{archived ? 'Restore policy' : 'Archive policy'}</button>}</div><div><button type="button" className="button" onClick={close} disabled={save.isPending}>Close</button>{canWrite && !archived && (editing ? <button className="button button-primary" disabled={save.isPending || (!!current && !dirty)}><Save size={16} />{save.isPending ? 'Saving…' : current ? 'Save changes' : 'Create policy'}</button> : <button type="button" className="button button-primary" onClick={() => setEditing(true)}><Pencil size={16} />Edit policy</button>)}</div></div>
      </div>
    </form>}
    {confirm && <Modal title={confirm === 'discard' ? 'Discard unsaved changes?' : confirm === 'restore' ? 'Restore this policy?' : 'Archive this policy?'} description={confirm === 'discard' ? 'Your unsaved edits will be lost.' : confirm === 'restore' ? 'The policy will return to the active register.' : 'The record and its history are kept. You can restore it at any time.'} onClose={() => { if (!archive.isPending) setConfirm(null) }}>
      <div className="modal-body">{current && <p><strong>{current.values.policy_holder}</strong><br /><span className="subtle">Policy {current.values.policy_number}</span></p>}{archive.error && <ErrorNotice error={archive.error} />}{conflict && <button className="button" disabled={refreshing} onClick={() => void refresh()}>Refresh latest record</button>}</div><div className="modal-footer"><button className="button" disabled={archive.isPending} onClick={() => setConfirm(null)}>Cancel</button><button className={`button ${confirm === 'restore' ? 'button-primary' : 'button-danger'}`} disabled={archive.isPending} onClick={() => confirm === 'discard' ? onClose() : archive.mutate()}>{archive.isPending ? 'Saving…' : confirm === 'discard' ? 'Discard changes' : confirm === 'restore' ? 'Restore policy' : 'Archive policy'}</button></div>
    </Modal>}
  </Modal>
}
