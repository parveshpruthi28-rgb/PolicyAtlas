import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRightLeft, Search, X } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import type { FCCodeTransferResult, Page, Policy, TransferSelection } from '../types'
import { Empty, ErrorNotice, Loading, Modal, Pagination } from './ui'

const codeLabel = (value: string) => value.trim() ? value : 'No FC Code'
const snapshot = (policy: Policy): TransferSelection => ({ policy_number: policy.values.policy_number, expected_version: policy.metadata.version, expected_fc_code: (policy.fc_code ?? '') })

function PolicyPicker({ side, selected, destination, disabled, onToggle, onChoose }: {
  side: 'Source' | 'Destination'; selected: Record<string, Policy>; destination: Policy | null; disabled: boolean
  onToggle: (policy: Policy) => void; onChoose: (policy: Policy) => void
}) {
  const { token } = useAuth()
  const [name, setName] = useState('')
  const [number, setNumber] = useState('')
  const [code, setCode] = useState('')
  const [filters, setFilters] = useState({ name: '', policy_number: '', fc_code: '' })
  const [offset, setOffset] = useState(0)
  useEffect(() => {
    const timer = setTimeout(() => { setFilters({ name, policy_number: number, fc_code: code }); setOffset(0) }, 300)
    return () => clearTimeout(timer)
  }, [name, number, code])
  const params = new URLSearchParams({ name: filters.name, policy_number: filters.policy_number, offset: String(offset), limit: '25' })
  if (filters.fc_code) params.set('fc_code', filters.fc_code)
  const candidates = useQuery({ queryKey: ['fccode-candidates', params.toString()], queryFn: ({ signal }) => request<Page<Policy>>(`/api/v1/fc-code-transfers/candidates?${params}`, token, { signal }), refetchOnWindowFocus: false })
  useEffect(() => {
    if (candidates.data && offset > 0 && offset >= candidates.data.total) setOffset(Math.max(0, Math.ceil(candidates.data.total / 25 - 1) * 25))
  }, [candidates.data, offset])
  return <div className="transfer-picker">
    <fieldset disabled={disabled} className="transfer-filter-fields"><legend className="sr-only">{side} filters</legend>
      <label className="field">Name<input aria-label={`${side} name`} maxLength={200} value={name} onChange={e => setName(e.target.value)} placeholder="Policyholder name" /></label>
      <label className="field">Policy number<input aria-label={`${side} policy number`} maxLength={100} value={number} onChange={e => setNumber(e.target.value)} placeholder="All or part of a number" /></label>
      <label className="field">FC Code · exact<input aria-label={`${side} FC Code filter`} maxLength={10000} value={code} onChange={e => setCode(e.target.value)} placeholder="e.g. FC001" /></label>

    </fieldset>
    {candidates.error ? <ErrorNotice error={candidates.error} retry={() => void candidates.refetch()} /> : candidates.isPending ? <Loading label={`Finding ${side.toLowerCase()} policies…`} /> : !candidates.data?.items.length ? <Empty icon={<Search size={22} />} title="No matching policies" description="Try another name, policy number, or FC Code." /> : <div className="table-scroll transfer-candidates"><table className="data-table"><thead><tr><th>{side === 'Source' ? 'Select' : 'Use'}</th><th>Policy</th><th>Name</th><th>FC Code</th></tr></thead><tbody>{candidates.data.items.map(policy => <tr key={policy.values.policy_number}>
      <td>{side === 'Source' ? <input type="checkbox" aria-label={`Select policy ${policy.values.policy_number}`} disabled={disabled || (!Object.hasOwn(selected, policy.values.policy_number) && Object.keys(selected).length >= 500)} checked={!!Object.hasOwn(selected, policy.values.policy_number)} onChange={() => onToggle(policy)} /> : <input type="radio" name="destination-policy" aria-label={`Use FC Code ${codeLabel(policy.fc_code ?? '')} from policy ${policy.values.policy_number}`} disabled={disabled || !(policy.fc_code ?? '').trim()} checked={destination?.values.policy_number === policy.values.policy_number} onChange={() => onChoose(policy)} />}</td>
      <td className="numeric-text">{policy.values.policy_number}</td><td>{policy.values.policy_holder || 'Unnamed policyholder'}</td><td className="transfer-code">{codeLabel(policy.fc_code ?? '')}</td>
    </tr>)}</tbody></table></div>}
    <Pagination offset={offset} limit={25} total={candidates.data?.total ?? 0} onChange={setOffset} />
  </div>
}

export default function TransferFCCodeModal({ onClose, notify }: { onClose: () => void; notify: (message: string) => void }) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const [selected, setSelected] = useState<Record<string, Policy>>({})
  const [mode, setMode] = useState<'existing' | 'manual'>('existing')
  const [destination, setDestination] = useState<Policy | null>(null)
  const [manualCode, setManualCode] = useState('')
  const [confirm, setConfirm] = useState(false)
  const policies = Object.values(selected)
  const targetCode = mode === 'manual' ? manualCode : destination?.fc_code ?? ''
  const transfer = useMutation({ mutationFn: () => request<FCCodeTransferResult>('/api/v1/fc-code-transfers', token, { method: 'POST', body: json({ destination_fc_code: targetCode, policies: policies.map(snapshot), ...(mode === 'existing' && destination ? { destination_policy: snapshot(destination) } : {}) }) }), onSuccess: result => { void cache.invalidateQueries(); notify(`FC Code transfer complete: ${result.updated} moved to ${result.destination_fc_code}, ${result.unchanged} already in that family.`); onClose() }, onError: () => setConfirm(false) })
  function toggle(policy: Policy) {
    transfer.reset()
    setSelected(current => { const next = { ...current }; if (Object.hasOwn(next, policy.values.policy_number)) delete next[policy.values.policy_number]; else if (Object.keys(next).length < 500) next[policy.values.policy_number] = policy; return next })
  }
  function refresh() { setSelected({}); setDestination(null); setConfirm(false); transfer.reset(); void cache.invalidateQueries() }
  return <Modal title="Transfer FC Code" description="Select the policies to move, then choose their destination family." onClose={() => { if (!transfer.isPending) onClose() }} wide>
    <div className="modal-body transfer-body"><p className="preserve-note"><ArrowRightLeft size={17} />Only selected policies’ FC Code changes. Other policy details and commission flags stay unchanged.</p>
      <div className="transfer-grid"><section className="transfer-box" aria-label="Transfer from"><header><span className="eyebrow">1 · SELECT POLICIES</span><h3>Transfer from</h3><p>Select up to 500 policies across pages. Unselected policies stay in their current families.</p></header><PolicyPicker side="Source" selected={selected} destination={destination} disabled={transfer.isPending} onToggle={toggle} onChoose={() => {}} /></section>
        <section className="transfer-box" aria-label="Transfer to"><header><span className="eyebrow">2 · CHOOSE A FAMILY</span><h3>Transfer to</h3><div className="transfer-mode"><label><input type="radio" name="destination-mode" checked={mode === 'existing'} disabled={transfer.isPending} onChange={() => { setMode('existing'); transfer.reset() }} />Existing FC Code</label><label><input type="radio" name="destination-mode" checked={mode === 'manual'} disabled={transfer.isPending} onChange={() => { setMode('manual'); transfer.reset() }} />Enter FC Code</label></div></header>
          {mode === 'existing' ? <><PolicyPicker side="Destination" selected={selected} destination={destination} disabled={transfer.isPending} onToggle={() => {}} onChoose={policy => { setDestination(policy); transfer.reset() }} /><p className="transfer-target">Destination: <strong>{destination ? codeLabel(destination.fc_code ?? '') : 'Choose a policy with an FC Code'}</strong></p></> : <div className="transfer-manual"><label className="field">Destination FC Code<input aria-label="Destination FC Code" maxLength={21} value={manualCode} disabled={transfer.isPending} onChange={e => { setManualCode(e.target.value.toUpperCase()); transfer.reset() }} placeholder="Enter a new or existing FC Code" /></label><p className="subtle">Use the format FC001, FC002, and so on. An unused FC Code starts a new family; future automatic codes continue above it.</p></div>}
        </section></div>
      <section className="transfer-selection" aria-label="Selected policies"><div className="transfer-selection-heading"><h3>{policies.length} policies selected</h3>{policies.length > 0 && <button className="text-button" disabled={transfer.isPending} onClick={() => setSelected({})}>Clear selection</button>}</div>{policies.length ? <div className="table-scroll transfer-selected-table"><table className="data-table"><thead><tr><th>Policy number</th><th>Policyholder</th><th>Current FC Code</th><th>Remove</th></tr></thead><tbody>{policies.map(policy => <tr key={policy.values.policy_number}><td>{policy.values.policy_number}</td><td>{policy.values.policy_holder || '—'}</td><td className="transfer-code">{codeLabel(policy.fc_code ?? '')}</td><td><button className="icon-button" aria-label={`Remove selected policy ${policy.values.policy_number}`} disabled={transfer.isPending} onClick={() => toggle(policy)}><X size={15} /></button></td></tr>)}</tbody></table></div> : <p className="subtle">Select individual policies from the source results. Searching does not select or move an entire family.</p>}</section>
      {transfer.error && <><ErrorNotice error={transfer.error} /><div className="conflict-recovery"><p>Check the current family if the connection was interrupted; the transfer may have completed. Refresh the results and select your policies again before retrying.</p><button className="button" onClick={refresh}>Refresh and clear selection</button></div></>}
    </div><div className="modal-footer"><span className="subtle">{policies.length} selected · destination {targetCode.trim() ? targetCode : 'not chosen'}</span><div><button className="button" disabled={transfer.isPending} onClick={onClose}>Cancel</button><button className="button button-primary" disabled={!policies.length || !/^FC[0-9]{3,19}$/i.test(targetCode) || transfer.isPending} onClick={() => setConfirm(true)}><ArrowRightLeft size={16} />Review transfer</button></div></div>
    {confirm && <Modal title={`Transfer ${policies.length} policies?`} description="Review the selected policies and destination before saving." onClose={() => { if (!transfer.isPending) setConfirm(false) }} wide><div className="modal-body"><p>Destination FC Code: <strong className="transfer-code">{targetCode}</strong></p><div className="table-scroll transfer-confirm-table"><table className="data-table"><thead><tr><th>Policy number</th><th>Policyholder</th><th>From</th><th>To</th></tr></thead><tbody>{policies.map(policy => <tr key={policy.values.policy_number}><td>{policy.values.policy_number}</td><td>{policy.values.policy_holder || '—'}</td><td className="transfer-code">{codeLabel(policy.fc_code ?? '')}</td><td className="transfer-code">{targetCode}</td></tr>)}</tbody></table></div><p className="subtle">Policies already under this FC Code stay unchanged. Unselected policies remain in their current families.</p></div><div className="modal-footer"><button className="button" disabled={transfer.isPending} onClick={() => setConfirm(false)}>Back to selection</button><button className="button button-primary" disabled={transfer.isPending} onClick={() => transfer.mutate()}>{transfer.isPending ? 'Transferring…' : 'Transfer policies'}</button></div></Modal>}
  </Modal>
}
