import { useId, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, Check, History, Pencil, RotateCcw, Save } from 'lucide-react'
import { useAuth } from '../auth'
import { ApiError, json, request, timestamp } from '../lib'
import { emptyValues, fields, fieldLabel, policyStatusLabels, type Change, type FamilyMember, type Field, type ManualStatus, type Policy, type Values } from '../types'
import { Empty, ErrorNotice, Loading, Modal } from './ui'
import CommissionFlags from './CommissionFlags'
import { useWorkspace } from '../workspaces'
import { OTHER_AGENCY_CODE } from '../agency'
import { calendarDate, commonPaymentModes, memberAutofillFields, paymentModeNames, policyDate, policyDateFields } from '../policyForm'
import FamilyMemberPicker from './FamilyMemberPicker'
import PolicyStatus from './PolicyStatus'
import FprAutofill from './FprAutofill'

const formSections: { title: string; fields: Field[] }[] = [
  { title: 'Policy details', fields: ['policy_number', 'plan', 'agent_code', 'commencement_date', 'term', 'ppt', 'fup_date', 'maturity_date'] },
  { title: 'Premium details', fields: ['sum_assured', 'mode', 'base_premium', 'total_premium'] },
  { title: 'Policyholder & contact', fields: ['policy_holder', 'date_of_birth', 'mobile', 'email', 'address', 'nominee', 'neft'] },
  { title: 'Additional details', fields: ['f_code', 'source_page'] },
]

export default function PolicyModal({ policy, initialAgentCode = '', onClose, notify }: { policy: Policy | null; initialAgentCode?: string; onClose: () => void; notify: (value: string) => void }) {
  const { token } = useAuth()
  const { canWrite } = useWorkspace()
  const cache = useQueryClient()
  const agentCodeOptionsId = useId()
  const [current, setCurrent] = useState(policy)
  const [values, setValues] = useState<Values>(policy?.values ?? { ...emptyValues(), agent_code: initialAgentCode })
  const [manualStatus, setManualStatus] = useState<ManualStatus>(policy?.metadata.manual_status ?? null)
  const [editing, setEditing] = useState(!policy)
  const [tab, setTab] = useState<'details' | 'history'>('details')
  const [confirm, setConfirm] = useState<'archive' | 'restore' | 'discard' | null>(null)
  const [refreshError, setRefreshError] = useState<unknown>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [fprImportId, setFprImportId] = useState<string | null>(null)
  const [fprBusy, setFprBusy] = useState(false)
  const [fprNotes, setFprNotes] = useState<string[]>([])
  const [fprDue, setFprDue] = useState('')
  const [familyCode, setFamilyCode] = useState('')
  const [chosenMember, setChosenMember] = useState<FamilyMember | null>(null)
  const agents = useQuery({ queryKey: ['agent-codes'], enabled: !current, queryFn: ({ signal }) => request<{ items: string[] }>('/api/v1/agent-codes', token, { signal }) })
  const modes = useQuery({ queryKey: ['payment-modes'], enabled: !current, queryFn: ({ signal }) => request<{ items: string[] }>('/api/v1/payment-modes', token, { signal }) })
  const modeChoices = [...new Set([...commonPaymentModes, ...modes.data?.items ?? [], values.mode].filter(value => value.trim()))]
  const agentChoices = [...new Set([OTHER_AGENCY_CODE, ...agents.data?.items ?? [], values.agent_code].filter(value => value.trim()))]
  const archived = !!current?.metadata.deleted_at
  const statusChanged = manualStatus !== (current?.metadata.manual_status ?? null)
  const dirty = !!familyCode || statusChanged || JSON.stringify(values) !== JSON.stringify(current?.values ?? { ...emptyValues(), agent_code: initialAgentCode })
  const history = useQuery({ queryKey: ['history', current?.values.policy_number], queryFn: ({ signal }) => request<{ items: Change[] }>(`/api/v1/policies/${encodeURIComponent(current!.values.policy_number)}/history?limit=200`, token, { signal }), enabled: !!current && tab === 'history' })
  const save = useMutation({ mutationFn: async () => {
    if (!current) return request<Policy>('/api/v1/policies', token, { method: 'POST', body: json({ ...values, ...(familyCode ? { fc_code: familyCode } : {}), ...(fprImportId ? { fpr_import_id: fprImportId } : {}), ...(manualStatus ? { manual_status: manualStatus } : {}) }) })
    const changes = Object.fromEntries(fields.filter(([key]) => key !== 'policy_number' && values[key] !== current.values[key]).map(([key]) => [key, values[key]]))
    if (!Object.keys(changes).length && !statusChanged) return current
    return request<Policy>(`/api/v1/policies/${encodeURIComponent(current.values.policy_number)}`, token, { method: 'PATCH', body: json({ expected_version: current.metadata.version, values: changes, ...(statusChanged ? { manual_status: manualStatus } : {}) }) })
  }, onSuccess: () => { void cache.invalidateQueries(); notify(current ? 'Policy changes saved.' : 'New policy added to your workspace.'); onClose() } })
  const archive = useMutation({ mutationFn: () => request<Policy>(`/api/v1/policies/${encodeURIComponent(current!.values.policy_number)}${confirm === 'restore' ? '/restore' : `?expected_version=${current!.metadata.version}`}`, token, { method: confirm === 'restore' ? 'POST' : 'DELETE', ...(confirm === 'restore' ? { body: json({ expected_version: current!.metadata.version }) } : {}) }), onSuccess: () => { void cache.invalidateQueries(); notify(confirm === 'restore' ? 'Policy restored.' : 'Policy archived. You can restore it later.'); onClose() } })
  async function refresh() {
    setRefreshing(true); setRefreshError(null)
    try {
      const record = await request<Policy>(`/api/v1/policies/${encodeURIComponent(current!.values.policy_number)}?include_archived=true`, token)
      setCurrent(record); setValues(record.values); setManualStatus(record.metadata.manual_status ?? null); save.reset(); archive.reset(); setConfirm(null); void cache.invalidateQueries()
    } catch (e) { setRefreshError(e) } finally { setRefreshing(false) }
  }
  const conflict = [save.error, archive.error].some(error => error instanceof ApiError && error.status === 409)
  function close() { if (save.isPending || archive.isPending || fprBusy) return; if (dirty) setConfirm('discard'); else onClose() }
  function submit(e: FormEvent) { e.preventDefault(); if (!fprBusy) save.mutate() }
  function memberValue(member: FamilyMember, field: typeof memberAutofillFields[number]) {
    return field === 'date_of_birth' ? policyDate(calendarDate(member.date_of_birth)) : member[field]
  }
  function changeValue(key: Field, value: string) {
    setValues(previous => ({ ...previous, [key]: value }))
  }
  function changeFamilyCode(value: string) {
    setFamilyCode(value)
    setValues(previous => {
      const next = { ...previous }
      if (chosenMember) for (const field of memberAutofillFields) if (previous[field] === memberValue(chosenMember, field)) next[field] = ''
      return next
    })
    setChosenMember(null)
  }
  function chooseMember(member: FamilyMember | null) {
    setChosenMember(member)
    if (member) setValues(previous => ({ ...previous, ...Object.fromEntries(memberAutofillFields.map(field => [field, memberValue(member, field)])) }))
  }
  function control(key: Field, label: string) {
    if (!editing || archived) return <span className="detail-value">{values[key] || '—'}</span>
    if (!current && key === 'mode') return <select aria-label={label} value={values.mode} disabled={save.isPending || fprBusy} onChange={e => changeValue(key, e.target.value)}><option value="">Choose payment mode</option>{modeChoices.map(mode => <option key={mode} value={mode}>{mode}{paymentModeNames[mode] ? ` · ${paymentModeNames[mode]}` : ''}</option>)}</select>
    if (!current && key === 'agent_code') return <select aria-label={label} value={values.agent_code} disabled={save.isPending || fprBusy} onChange={e => changeValue(key, e.target.value)}><option value="">No agent code</option>{agentChoices.map(code => <option key={code} value={code}>{code}</option>)}</select>
    if (!current && policyDateFields.has(key)) return <><input aria-label={label} type="date" min="0001-01-01" max="9999-12-31" value={calendarDate(values[key])} disabled={save.isPending || fprBusy} onChange={e => changeValue(key, policyDate(e.target.value))} /></>
    if (key === 'address') return <textarea aria-label={label} value={values[key]} maxLength={10000} rows={3} disabled={save.isPending || fprBusy} onChange={e => changeValue(key, e.target.value)} />
    return <input aria-label={label} type="text" list={key === 'agent_code' ? agentCodeOptionsId : undefined} value={values[key]} maxLength={key === 'policy_number' ? 100 : 10000} required={key === 'policy_number'} pattern={key === 'policy_number' ? '[A-Za-z0-9][A-Za-z0-9._-]{0,99}' : undefined} readOnly={key === 'policy_number' && (!!current || !!fprImportId)} disabled={save.isPending || fprBusy} onChange={e => changeValue(key, e.target.value)} />
  }
  return <Modal title={current ? current.values.policy_holder || 'Policy details' : 'Add a policy'} description={current ? `Policy ${current.values.policy_number} · Version ${current.metadata.version}` : 'Upload a receipt to fill the form, or enter the policy details below.'} onClose={close} wide>
    {current && <div className="detail-toolbar"><div className="tabs"><button type="button" className={tab === 'details' ? 'selected' : ''} onClick={() => setTab('details')}>Policy details</button><button type="button" className={tab === 'history' ? 'selected' : ''} onClick={() => setTab('history')}><History size={15} />History</button></div><PolicyStatus policy={current} /></div>}
    {tab === 'history' ? <div className="modal-body">{history.isPending ? <Loading label="Loading policy history…" /> : history.error ? <ErrorNotice error={history.error} retry={() => void history.refetch()} /> : history.data?.items.length ? <div className="history-list">{history.data.items.map(change => <article key={change.id}><span className="history-dot"><Check size={14} /></span><div><strong>{change.action.replaceAll('_', ' ')}</strong><small>{timestamp(change.changed_at)}</small><p className="subtle">Account: {change.changed_by}</p>{change.source_filename && <p className="history-source">Source: {change.source_filename}</p>}{change.before && change.after && ('manual_status' in change.before || 'manual_status' in change.after) && <p className="subtle">Status setting: {change.before.manual_status ? policyStatusLabels[change.before.manual_status] : 'Automatic'} → {change.after.manual_status ? policyStatusLabels[change.after.manual_status] : 'Automatic'}</p>}{change.action === 'fc_code_transfer' && <p>FC Code: {change.before?.fc_code} → {change.after?.fc_code}</p>}{change.action === 'choose_family_head' && <p className="subtle">Family head policy: {change.before?.family_head_policy_number || 'Not chosen'} → {change.after?.family_head_policy_number}</p>}{change.before && change.after && <dl>{fields.filter(([key]) => change.before![key] !== change.after![key]).map(([key, label]) => <div key={key}><dt>{label}</dt><dd><del>{change.before![key] || '(empty)'}</del><span> → </span>{change.after![key] || '(empty)'}</dd></div>)}</dl>}</div></article>)}{history.data.items.length === 200 && <p className="subtle">Showing the 200 most recent changes.</p>}</div> : <Empty icon={<History />} title="No changes yet" description="Changes to this policy will appear here." />}</div> : <form onSubmit={submit}>
      <div className="modal-body">{!current && <FprAutofill policyNumber={values.policy_number} disabled={save.isPending} onBusy={setFprBusy} onLoaded={(id, incoming, warnings, rawDue) => { setValues(previous => Object.fromEntries(fields.map(([field]) => [field, previous[field].trim() ? previous[field] : incoming[field]])) as Values); setFprImportId(id); setFprNotes(warnings); setFprDue(rawDue) }} />}{fprImportId && <div className="warning-box"><strong>FPR linked to this policy</strong>{fprDue && <p>Receipt Next Premium Due: {fprDue}</p>}{fprNotes.map((note, i) => <p key={i}>{note}</p>)}<button type="button" className="text-button" disabled={save.isPending || fprBusy} onClick={() => { setFprImportId(null); setFprNotes([]); setFprDue('') }}>Remove FPR link (keep form values)</button></div>}{current && <div className="detail-commission-source"><CommissionFlags metadata={current.metadata} /></div>}
        {current && <datalist id={agentCodeOptionsId}><option value={OTHER_AGENCY_CODE}>Miscellaneous policies</option></datalist>}
        {!current && <>{agents.error && <ErrorNotice error={agents.error} retry={() => void agents.refetch()} />}{modes.error && <ErrorNotice error={modes.error} retry={() => void modes.refetch()} />}</>}
        <div className="policy-form-sections">{formSections.map((section, index) => <section className="policy-form-section" key={section.title} aria-label={section.title}>
          <div className="policy-section-heading"><span>{String(index + 1).padStart(2, '0')}</span><h3>{section.title}</h3></div>
          <div className="field-grid">
            {section.title === 'Policyholder & contact' && <><label className="field">FC Code<input aria-label="FC Code" type="text" value={current?.fc_code ?? familyCode} placeholder="New family (automatic)" pattern="FC[0-9]{3,19}" readOnly={!!current} disabled={save.isPending || fprBusy} onChange={e => changeFamilyCode(e.target.value.toUpperCase())} maxLength={21} /></label>{!current && <FamilyMemberPicker code={familyCode} selected={chosenMember?.policy_number ?? ''} disabled={save.isPending || fprBusy} onSelect={chooseMember} />}</>}
            {section.fields.map(key => <label key={key} className={`field ${key === 'address' ? 'field-full' : ''}`}>{fieldLabel(key)}{key === 'policy_number' && !current && <span className="required-mark"> *</span>}{control(key, fieldLabel(key))}</label>)}
            {index === 0 && editing && !archived && <fieldset className="policy-status-options field-full" disabled={save.isPending || fprBusy}><legend>Status</legend><div>{([['', 'Automatic'], ['surrender', 'Surrender'], ['death_claim', 'Death claim']] as const).map(([value, label]) => <label key={value} className={manualStatus === (value || null) ? 'is-selected' : ''}><input type="radio" name="policy-status" value={value} checked={manualStatus === (value || null)} onChange={() => setManualStatus(value || null)} />{label}</label>)}</div></fieldset>}
          </div>
        </section>)}</div>
        {chosenMember?.date_of_birth && !calendarDate(chosenMember.date_of_birth) && !values.date_of_birth && <p className="policy-dob-note">The selected member’s saved DOB is not a recognized date. Enter Date of birth manually.</p>}{current && <p className="record-meta">Created {timestamp(current.metadata.created_at)} · Updated {timestamp(current.metadata.updated_at)}</p>}
      </div>
      <div className="modal-footer-stack">{save.error && <ErrorNotice error={save.error} />}{!!refreshError && <ErrorNotice error={refreshError} />}{conflict && <div className="conflict-recovery"><p>This record may have changed. Refresh to load the latest values before trying again. Unsaved edits will be replaced.</p><button type="button" className="button" disabled={refreshing} onClick={() => void refresh()}>{refreshing ? 'Refreshing…' : 'Refresh latest record'}</button></div>}
        <div className="modal-footer"><div>{canWrite && current && <button type="button" className={`button ${archived ? '' : 'button-danger-subtle'}`} onClick={() => { archive.reset(); setConfirm(archived ? 'restore' : 'archive') }} disabled={save.isPending || fprBusy}>{archived ? <RotateCcw size={16} /> : <Archive size={16} />}{archived ? 'Restore policy' : 'Archive policy'}</button>}</div><div><button type="button" className="button" onClick={close} disabled={save.isPending || fprBusy}>Close</button>{canWrite && !archived && (editing ? <button type="submit" className="button button-primary" disabled={save.isPending || fprBusy || (!!current && !dirty)}><Save size={16} />{save.isPending ? 'Saving…' : current ? 'Save changes' : 'Create policy'}</button> : <button type="button" className="button button-primary" onClick={() => setEditing(true)}><Pencil size={16} />Edit policy</button>)}</div></div>
      </div>
    </form>}
    {confirm && <Modal title={confirm === 'discard' ? 'Discard unsaved changes?' : confirm === 'restore' ? 'Restore this policy?' : 'Archive this policy?'} description={confirm === 'discard' ? 'Your unsaved edits will be lost.' : confirm === 'restore' ? 'The policy will return to the active register.' : 'The record and its history are kept. You can restore it at any time.'} onClose={() => { if (!archive.isPending) setConfirm(null) }}>
      <div className="modal-body">{current && <p><strong>{current.values.policy_holder}</strong><br /><span className="subtle">Policy {current.values.policy_number}</span></p>}{archive.error && <ErrorNotice error={archive.error} />}{conflict && <button type="button" className="button" disabled={refreshing} onClick={() => void refresh()}>Refresh latest record</button>}</div><div className="modal-footer"><button type="button" className="button" disabled={archive.isPending} onClick={() => setConfirm(null)}>Cancel</button><button type="button" className={`button ${confirm === 'restore' ? 'button-primary' : 'button-danger'}`} disabled={archive.isPending} onClick={() => confirm === 'discard' ? onClose() : archive.mutate()}>{archive.isPending ? 'Saving…' : confirm === 'discard' ? 'Discard changes' : confirm === 'restore' ? 'Restore policy' : 'Archive policy'}</button></div>
    </Modal>}
  </Modal>
}
