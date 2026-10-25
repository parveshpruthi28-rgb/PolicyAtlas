import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRightLeft, Search, X } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import type { FCodeTransferResult, Page, Policy, TransferSelection } from '../types'
import { Empty, ErrorNotice, Loading, Modal, Pagination } from './ui'

const codeLabel = (value: string) => value.trim() ? value : 'No F Code'
const snapshot = (policy: Policy): TransferSelection => ({ policy_number: policy.values.policy_number, expected_version: policy.metadata.version, expected_f_code: policy.values.f_code })

function PolicyPicker({ side, selected, destination, disabled, onToggle, onChoose }: {
  side: 'Source' | 'Destination'; selected: Record<string, Policy>; destination: Policy | null; disabled: boolean
  onToggle: (policy: Policy) => void; onChoose: (policy: Policy) => void
}) {
  const { token } = useAuth()
  const [name, setName] = useState('')
  const [number, setNumber] = useState('')
  const [code, setCode] = useState('')
  const [withoutCode, setWithoutCode] = useState(false)
  const [filters, setFilters] = useState({ name: '', policy_number: '', f_code: '', without_fcode: false })
  const [offset, setOffset] = useState(0)
  useEffect(() => {
    const timer = setTimeout(() => { setFilters({ name, policy_number: number, f_code: code, without_fcode: withoutCode }); setOffset(0) }, 300)
    return () => clearTimeout(timer)
  }, [name, number, code, withoutCode])
  const params = new URLSearchParams({ name: filters.name, policy_number: filters.policy_number, without_fcode: String(filters.without_fcode), offset: String(offset), limit: '25' })
  if (filters.f_code) params.set('f_code', filters.f_code)
  const candidates = useQuery({ queryKey: ['fcode-candidates', params.toString()], queryFn: ({ signal }) => request<Page<Policy>>(`/api/v1/fcode-transfers/candidates?${params}`, token, { signal }), refetchOnWindowFocus: false })
  useEffect(() => {
    if (candidates.data && offset > 0 && offset >= candidates.data.total) setOffset(Math.max(0, Math.ceil(candidates.data.total / 25 - 1) * 25))
  }, [candidates.data, offset])
  return <div className="transfer-picker">
    <fieldset disabled={disabled} className="transfer-filter-fields"><legend className="sr-only">{side} filters</legend>
      <label className="field">Name<input aria-label={`${side} name`} maxLength={200} value={name} onChange={e => setName(e.target.value)} placeholder="Policyholder name" /></label>
      <label className="field">Policy number<input aria-label={`${side} policy number`} maxLength={100} value={number} onChange={e => setNumber(e.target.value)} placeholder="All or part of a number" /></label>
      <label className="field">F Code · exact<input aria-label={`${side} F Code filter`} disabled={withoutCode} maxLength={10000} value={code} onChange={e => setCode(e.target.value)} placeholder="e.g. F001" /></label>
      {side === 'Source' && <label className="transfer-no-code"><input type="checkbox" checked={withoutCode} onChange={e => { setWithoutCode(e.target.checked); if (e.target.checked) setCode('') }} />Only policies without an F Code</label>}
    </fieldset>
    {candidates.error ? <ErrorNotice error={candidates.error} retry={() => void candidates.refetch()} /> : candidates.isPending ? <Loading label={`Finding ${side.toLowerCase()} policies…`} /> : !candidates.data?.items.length ? <Empty icon={<Search size={22} />} title="No matching policies" description="Try another name, policy number, or F Code." /> : <div className="table-scroll transfer-candidates"><table className="data-table"><thead><tr><th>{side === 'Source' ? 'Select' : 'Use'}</th><th>Policy</th><th>Name</th><th>F Code</th></tr></thead><tbody>{candidates.data.items.map(policy => <tr key={policy.values.policy_number}>
      <td>{side === 'Source' ? <input type="checkbox" aria-label={`Select policy ${policy.values.policy_number}`} disabled={disabled || (!Object.hasOwn(selected, policy.values.policy_number) && Object.keys(selected).length >= 500)} checked={!!Object.hasOwn(selected, policy.values.policy_number)} onChange={() => onToggle(policy)} /> : <input type="radio" name="destination-policy" aria-label={`Use F Code ${codeLabel(policy.values.f_code)} from policy ${policy.values.policy_number}`} disabled={disabled || !policy.values.f_code.trim()} checked={destination?.values.policy_number === policy.values.policy_number} onChange={() => onChoose(policy)} />}</td>
      <td className="numeric-text">{policy.values.policy_number}</td><td>{policy.values.policy_holder || 'Unnamed policyholder'}</td><td className="transfer-code">{codeLabel(policy.values.f_code)}</td>
    </tr>)}</tbody></table></div>}
    <Pagination offset={offset} limit={25} total={candidates.data?.total ?? 0} onChange={setOffset} />
  </div>
}

export default function TransferFCodeModal({ onClose, notify }: { onClose: () => void; notify: (message: string) => void }) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const [selected, setSelected] = useState<Record<string, Policy>>({})
  const [mode, setMode] = useState<'existing' | 'manual'>('existing')
  const [destination, setDestination] = useState<Policy | null>(null)
  const [manualCode, setManualCode] = useState('')
  const [confirm, setConfirm] = useState(false)
  const policies = Object.values(selected)
  const targetCode = mode === 'manual' ? manualCode : destination?.values.f_code ?? ''
  const transfer = useMutation({ mutationFn: () => request<FCodeTransferResult>('/api/v1/fcode-transfers', token, { method: 'POST', body: json({ destination_f_code: targetCode, policies: policies.map(snapshot), ...(mode === 'existing' && destination ? { destination_policy: snapshot(destination) } : {}) }) }), onSuccess: result => { void cache.invalidateQueries(); notify(`F Code transfer complete: ${result.updated} moved to ${result.destination_f_code}, ${result.unchanged} already in that family.`); onClose() }, onError: () => setConfirm(false) })
  function toggle(policy: Policy) {
    transfer.reset()
    setSelected(current => { const next = { ...current }; if (Object.hasOwn(next, policy.values.policy_number)) delete next[policy.values.policy_number]; else if (Object.keys(next).length < 500) next[policy.values.policy_number] = policy; return next })
  }
  function refresh() { setSelected({}); setDestination(null); setConfirm(false); transfer.reset(); void cache.invalidateQueries() }
  return <Modal title="Transfer F Code" description="Select the policies to move, then choose their destination family." onClose={() => { if (!transfer.isPending) onClose() }} wide>
    <div className="modal-body transfer-body"><p className="preserve-note"><ArrowRightLeft size={17} />Only selected policies’ F Code changes. Other policy details and commission flags stay unchanged.</p>
      <div className="transfer-grid"><section className="transfer-box" aria-label="Transfer from"><header><span className="eyebrow">1 · SELECT POLICIES</span><h3>Transfer from</h3><p>Use checkboxes, including for policies without a code. Select up to 500 across pages.</p></header><PolicyPicker side="Source" selected={selected} destination={destination} disabled={transfer.isPending} onToggle={toggle} onChoose={() => {}} /></section>
        <section className="transfer-box" aria-label="Transfer to"><header><span className="eyebrow">2 · CHOOSE A FAMILY</span><h3>Transfer to</h3><div className="transfer-mode"><label><input type="radio" name="destination-mode" checked={mode === 'existing'} disabled={transfer.isPending} onChange={() => { setMode('existing'); transfer.reset() }} />Existing F Code</label><label><input type="radio" name="destination-mode" checked={mode === 'manual'} disabled={transfer.isPending} onChange={() => { setMode('manual'); transfer.reset() }} />Enter F Code</label></div></header>
          {mode === 'existing' ? <><PolicyPicker side="Destination" selected={selected} destination={destination} disabled={transfer.isPending} onToggle={() => {}} onChoose={policy => { setDestination(policy); transfer.reset() }} /><p className="transfer-target">Destination: <strong>{destination ? codeLabel(destination.values.f_code) : 'Choose a policy with an F Code'}</strong></p></> : <div className="transfer-manual"><label className="field">Destination F Code<input aria-label="Destination F Code" maxLength={10000} value={manualCode} disabled={transfer.isPending} onChange={e => { setManualCode(e.target.value); transfer.reset() }} placeholder="Enter a new or existing F Code" /></label><p className="subtle">The exact text will be saved, including leading zeros. A new F Code creates a family group automatically.</p></div>}
        </section></div>
      <section className="transfer-selection" aria-label="Selected policies"><div className="transfer-selection-heading"><h3>{policies.length} policies selected</h3>{policies.length > 0 && <button className="text-button" disabled={transfer.isPending} onClick={() => setSelected({})}>Clear selection</button>}</div>{policies.length ? <div className="table-scroll transfer-selected-table"><table className="data-table"><thead><tr><th>Policy number</th><th>Policyholder</th><th>Current F Code</th><th>Remove</th></tr></thead><tbody>{policies.map(policy => <tr key={policy.values.policy_number}><td>{policy.values.policy_number}</td><td>{policy.values.policy_holder || '—'}</td><td className="transfer-code">{codeLabel(policy.values.f_code)}</td><td><button className="icon-button" aria-label={`Remove selected policy ${policy.values.policy_number}`} disabled={transfer.isPending} onClick={() => toggle(policy)}><X size={15} /></button></td></tr>)}</tbody></table></div> : <p className="subtle">Select individual policies from the source results. Searching does not select or move an entire family.</p>}</section>
      {transfer.error && <><ErrorNotice error={transfer.error} /><div className="conflict-recovery"><p>Check the current family if the connection was interrupted; the transfer may have completed. Refresh the results and select your policies again before retrying.</p><button className="button" onClick={refresh}>Refresh and clear selection</button></div></>}
    </div><div className="modal-footer"><span className="subtle">{policies.length} selected · destination {targetCode.trim() ? targetCode : 'not chosen'}</span><div><button className="button" disabled={transfer.isPending} onClick={onClose}>Cancel</button><button className="button button-primary" disabled={!policies.length || !targetCode.trim() || transfer.isPending} onClick={() => setConfirm(true)}><ArrowRightLeft size={16} />Review transfer</button></div></div>
    {confirm && <Modal title={`Transfer ${policies.length} policies?`} description="Review the selected policies and destination before saving." onClose={() => { if (!transfer.isPending) setConfirm(false) }} wide><div className="modal-body"><p>Destination F Code: <strong className="transfer-code">{targetCode}</strong></p><div className="table-scroll transfer-confirm-table"><table className="data-table"><thead><tr><th>Policy number</th><th>Policyholder</th><th>From</th><th>To</th></tr></thead><tbody>{policies.map(policy => <tr key={policy.values.policy_number}><td>{policy.values.policy_number}</td><td>{policy.values.policy_holder || '—'}</td><td className="transfer-code">{codeLabel(policy.values.f_code)}</td><td className="transfer-code">{targetCode}</td></tr>)}</tbody></table></div><p className="subtle">Policies already under this F Code stay unchanged. Unselected policies remain in their current families.</p></div><div className="modal-footer"><button className="button" disabled={transfer.isPending} onClick={() => setConfirm(false)}>Back to selection</button><button className="button button-primary" disabled={transfer.isPending} onClick={() => transfer.mutate()}>{transfer.isPending ? 'Transferring…' : 'Transfer policies'}</button></div></Modal>}
  </Modal>
}
