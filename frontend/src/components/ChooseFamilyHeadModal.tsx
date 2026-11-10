import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { UsersRound } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import { familyRoleLabel, type Family, type Page, type Policy } from '../types'
import { Empty, ErrorNotice, Loading, Modal, Pagination } from './ui'

type Selection = { policy: Policy; family: Family }

export default function ChooseFamilyHeadModal({ onClose, notify }: { onClose: () => void; notify: (message: string) => void }) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const [name, setName] = useState('')
  const [number, setNumber] = useState('')
  const [code, setCode] = useState('')
  const [filters, setFilters] = useState({ name: '', policy_number: '', fc_code: '' })
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState<Selection | null>(null)
  useEffect(() => {
    const timer = setTimeout(() => { setFilters({ name, policy_number: number, fc_code: code }); setOffset(0) }, 300)
    return () => clearTimeout(timer)
  }, [name, number, code])
  const params = new URLSearchParams({ ...filters, offset: String(offset), limit: '10' })
  const families = useQuery({ queryKey: ['family-head-candidates', params.toString()], queryFn: ({ signal }) => request<Page<Family>>(`/api/v1/family-heads/candidates?${params}`, token, { signal }), refetchOnWindowFocus: false })
  useEffect(() => {
    if (families.data && offset > 0 && offset >= families.data.total) { setOffset(Math.max(0, Math.ceil(families.data.total / 10 - 1) * 10)); setSelected(null) }
  }, [families.data, offset])
  const searching = name !== filters.name || number !== filters.policy_number || code !== filters.fc_code
  const save = useMutation({ mutationFn: (choice: Selection) => request('/api/v1/family-heads', token, { method: 'POST', body: json({
    policy_number: choice.policy.values.policy_number,
    expected_version: choice.policy.metadata.version,
    expected_fc_code: choice.policy.fc_code ?? '',
    expected_head_revision: choice.family.family_head?.revision ?? null,
  }) }), onSuccess: (_result, choice) => { void cache.invalidateQueries(); notify(`${choice.policy.values.policy_holder || choice.policy.values.policy_number} is now the head of family ${choice.family.fc_code}.`); onClose() } })
  function refresh() { setSelected(null); save.reset(); void families.refetch() }
  function changeFilter(setter: (value: string) => void, value: string) { setter(value); setSelected(null); save.reset() }
  return <Modal title="Choose Family Head" description="Find a family, then choose one policyholder as its head." onClose={() => { if (!save.isPending) onClose() }} wide>
    <div className="modal-body family-head-body">
      <p className="subtle">Search across all agencies in your workspace. Matching families show all active policies sharing their exact FC Code. Use Transfer FC Code to join policies into a family.</p>
      <p className="subtle">If a person has several policies, choose one as their head record; the other policies will be members.</p>
      <fieldset className="family-head-filters" disabled={save.isPending}><legend className="sr-only">Find a family</legend>
        <label className="field">Policyholder name<input aria-label="Family policyholder name" maxLength={200} placeholder="All or part of a name" value={name} onChange={e => changeFilter(setName, e.target.value)} /></label>
        <label className="field">Policy number<input aria-label="Family policy number" maxLength={100} placeholder="All or part of a number" value={number} onChange={e => changeFilter(setNumber, e.target.value)} /></label>
        <label className="field">FC Code<input aria-label="Family FC Code" maxLength={200} placeholder="All or part of an FC Code" value={code} onChange={e => changeFilter(setCode, e.target.value)} /></label>
      </fieldset>
      {families.error ? <ErrorNotice error={families.error} retry={refresh} /> : families.isPending ? <Loading label="Finding families…" /> : !families.data?.items.length ? <Empty icon={<UsersRound size={24} />} title="No matching families" description="Try another name, policy number, or FC Code. Only active policies with an FC Code can be selected." /> : <div className="family-head-results" aria-busy={families.isFetching || searching}>
        {families.data.items.map(family => <section className="family-head-card" key={family.id} aria-label={`Choose head for family ${family.fc_code}`}>
          <header><h3>FC Code {family.fc_code}</h3><p>Current head: <strong>{family.family_head?.name || (family.family_head ? 'Unnamed policyholder' : 'Not chosen')}</strong> · {family.policy_count} {family.policy_count === 1 ? 'policy' : 'policies'}</p></header>
          <div className="table-scroll"><table className="data-table"><thead><tr><th>Choose head</th><th>Policyholder</th><th>Policy number</th><th>Date of birth</th><th>Family role</th></tr></thead><tbody>{family.policies.map(policy => {
            const picked = selected?.family.id === family.id
            const isHead = picked && selected.policy.values.policy_number === policy.values.policy_number
            return <tr key={policy.values.policy_number} className={isHead ? 'family-head-selected' : ''}><td><input type="radio" name="family-head" aria-label={`Choose ${policy.values.policy_holder || 'unnamed policyholder'} (${policy.values.policy_number}) as head of ${family.fc_code}`} checked={!!isHead} disabled={save.isPending || families.isFetching || searching} onChange={() => { setSelected({ policy, family }); save.reset() }} /></td><td>{policy.values.policy_holder || 'Unnamed policyholder'}</td><td>{policy.values.policy_number}</td><td>{policy.values.date_of_birth || '—'}</td><td>{picked ? isHead ? 'Head' : 'Member' : familyRoleLabel(policy)}</td></tr>
          })}</tbody></table></div>
        </section>)}
      </div>}
      <fieldset disabled={save.isPending} className="family-head-pagination"><Pagination offset={offset} limit={10} total={families.data?.total ?? 0} onChange={value => { setOffset(value); setSelected(null); save.reset() }} /></fieldset>
      {selected && <p className="family-head-selection" role="status"><strong>{selected.policy.values.policy_holder || selected.policy.values.policy_number}</strong> will be the head of <strong>{selected.family.fc_code}</strong>. The other {selected.family.policy_count - 1} {selected.family.policy_count === 2 ? 'policy becomes a member' : 'policies become members'}.</p>}
      {save.error && <><ErrorNotice error={save.error} /><p className="subtle">Refresh the family to check its current head before selecting again.</p><button className="button" onClick={refresh}>Refresh families</button></>}
    </div>
    <div className="modal-footer"><span className="subtle">One head per FC Code.</span><div><button className="button" disabled={save.isPending} onClick={onClose}>Cancel</button><button className="button button-primary" disabled={!selected || save.isPending || save.isError || families.isFetching || searching} onClick={() => { if (selected) save.mutate(selected) }}>{save.isPending ? 'Saving…' : 'Save family head'}</button></div></div>
  </Modal>
}
