import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, Search, UserRound, UsersRound, X } from 'lucide-react'
import { useAuth } from '../auth'
import { request } from '../lib'
import { rupees } from '../money'
import { fieldLabel, type Family, type FamilyPolicy, type Page, type Policy } from '../types'
import { Empty, ErrorNotice, Loading, Pagination, UpdatingResults } from './ui'
import PolicyStatus from './PolicyStatus'
import PolicyModal from './PolicyModal'
import { agencyParams } from '../agency'

const displayDate = (value: string) => value.split('-').reverse().join('/')

function policyholders(policies: FamilyPolicy[]) {
  const members = new Map<string, FamilyPolicy[]>()
  for (const policy of policies) {
    const { policy_holder: name, date_of_birth: dob, policy_number: number } = policy.values
    const key = name.trim() ? JSON.stringify([name, dob]) : JSON.stringify(['', number])
    const records = members.get(key) ?? []
    records.push(policy); members.set(key, records)
  }
  return [...members.entries()]
}

function FamilyPremium({ family }: { family: Family }) {
  const [integer, fraction] = (family.total_premium ?? '').split('.')
  const amount = integer.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction ? `.${fraction}` : '')
  const unavailable = family.premium_unavailable_count ?? 0
  return <div className="family-premium"><span>Total premium</span><strong className="numeric-text">{!amount || unavailable === family.policy_count ? '—' : amount}</strong>{unavailable > 0 && <small>{unavailable} {unavailable === 1 ? 'policy' : 'policies'} without numeric premium · {unavailable === family.policy_count ? 'Total unavailable' : 'Partial total'}</small>}</div>
}

function FamilyHeadContact({ family }: { family: Family }) {
  const head = family.family_head
  if (!head) return <div className="family-head-contact"><p className="family-head-caption">Family head</p><strong className="family-head-title">Not chosen</strong></div>
  const policy = family.policies.find(policy => policy.values.policy_number === head.policy_number)
  const address = head.address ?? policy?.values.address ?? ''
  const mobile = head.mobile ?? policy?.values.mobile ?? ''
  return <div className="family-head-contact" role="group" aria-label="Family head contact">
    <p className="family-head-caption">Family head{head.automatic ? ' · Automatic' : ''}</p>
    <strong className="family-head-title">{head.name || 'Unnamed policyholder'}</strong>
    <p className="family-head-address">{address.trim() ? address : 'Address not saved'}</p>
    <p className="family-head-mobile"><span>Mobile</span> <strong>{mobile.trim() ? mobile : '—'}</strong></p>
  </div>
}

export default function Families({ agency, notify }: { agency: string; notify: (message: string) => void }) {
  const { token } = useAuth()
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [archived, setArchived] = useState(false)
  const [showLateFees, setShowLateFees] = useState(false)
  const [offset, setOffset] = useState(0)
  const [limit, setLimit] = useState(10)
  const [selected, setSelected] = useState<Policy | null>(null)
  useEffect(() => {
    const timer = setTimeout(() => { setQuery(search.trim()); setOffset(0) }, 300)
    return () => clearTimeout(timer)
  }, [search])
  useEffect(() => { setOffset(0); setSelected(null) }, [agency])
  const params = new URLSearchParams({ search: query, include_archived: String(archived), offset: String(offset), limit: String(limit) })
  if (showLateFees) params.set('include_late_fees', 'true')
  agencyParams(agency).forEach((value, key) => params.set(key, value))
  const families = useQuery({ queryKey: ['families', agency, params.toString()], queryFn: ({ signal }) => request<Page<Family>>(`/api/v1/families?${params}`, token, { signal }), placeholderData: (previous, previousQuery) => previousQuery?.queryKey[1] === agency ? previous : undefined })
  useEffect(() => {
    if (families.data && !families.isPlaceholderData && offset > 0 && offset >= families.data.total) setOffset(Math.max(0, Math.ceil(families.data.total / limit - 1) * limit))
  }, [families.data, families.isPlaceholderData, offset, limit])
  return <section className="panel family-panel">
    <div className="panel-heading"><div><h2>Family view <span className="count-pill">{families.data?.total ?? '—'}</span></h2><p>Find a policy. See everyone sharing its FC Code.</p></div><label className="archive-toggle"><input type="checkbox" checked={archived} onChange={e => { setArchived(e.target.checked); setOffset(0) }} />Include archived</label></div>
    <div className="table-toolbar"><div className="search-input family-search"><Search size={18} /><input aria-label="Search families" maxLength={200} placeholder="Search any policy detail: name, number, address, FC Code…" value={search} onChange={e => setSearch(e.target.value)} />{search && <button className="icon-button" aria-label="Clear family search" onClick={() => setSearch('')}><X size={15} /></button>}</div><button className={`button button-small ${showLateFees ? 'is-active' : ''}`} aria-pressed={showLateFees} title="Uses the calculator's default 9.5% rate and assumes all installments from FUP are unpaid." onClick={() => setShowLateFees(value => !value)}>{showLateFees ? 'Hide late fees' : 'Show late fees (today)'}</button></div>
    <p className="family-guidance">Search across all policy fields. {agency === 'all' ? 'Each result includes the whole family' : 'Each result includes family policies within the selected agency'}; highlighted policies match your search. New policies start in their own family until you transfer them to a shared FC Code.</p>
    {families.isFetching && families.data && !families.error && <UpdatingResults previous={families.isPlaceholderData} />}
    {families.error ? <ErrorNotice error={families.error} retry={() => void families.refetch()} /> : families.isPending ? <Loading label="Finding families and their policies…" /> : !families.data?.items.length ? <Empty icon={<UsersRound size={28} />} title={query ? 'No matching families' : 'No families to show yet'} description={query ? 'Try a name, policy number, mobile, email, address, or any other policy value.' : 'Add or import policies to see their families here.'} action={query ? <button className="button" onClick={() => setSearch('')}>Clear search</button> : undefined} /> : <div className={`family-results${families.isPlaceholderData ? ' is-refreshing' : ''}`} aria-busy={families.isFetching}>
      {families.data.items.map(family => <article className="family-card" key={family.id} aria-label={family.fc_code === null ? `No FC Code · ${family.policies[0]?.values.policy_number}` : `Family ${family.fc_code}`}>
        <header className="family-heading"><div className="family-title"><span className="family-icon"><UsersRound size={21} /></span><div><h3>{family.fc_code === null ? 'No FC Code' : <>FC Code <span className="numeric-text">{family.fc_code}</span></>}</h3><p>{family.policy_count} {family.policy_count === 1 ? 'policy' : 'policies'}{query && <> · {family.matching_policy_count} matching {family.matching_policy_count === 1 ? 'policy' : 'policies'}</>}</p></div></div><FamilyHeadContact family={family} />{family.fc_code === null && <span className="family-unlinked">Individual record</span>}</header>
        <div className="table-scroll"><table className="data-table family-table"><thead><tr><th>Policy number</th><th>Plan / Term</th><th>FUP date</th><th>Total premium</th>{showLateFees && <th>Late fees (today)</th>}<th>Mobile</th><th>Search match</th><th>Status</th><th><span className="sr-only">Details</span></th></tr></thead>
          {policyholders(family.policies).map(([key, policies]) => <tbody key={key} aria-label={`Policies for ${policies[0].values.policy_holder || 'unnamed policyholder'}`}>
            <tr><td colSpan={showLateFees ? 9 : 8}><div className="family-member-heading"><UserRound size={17} /><strong>{policies[0].values.policy_holder || 'Unnamed policyholder'}</strong>{policies.some(policy => policy.family_role === 'head') && <span className="family-head-label">Family head</span>}{policies[0].values.date_of_birth && <span>DOB {policies[0].values.date_of_birth}</span>}<small>{policies.length} {policies.length === 1 ? 'policy' : 'policies'}</small></div></td></tr>
            {policies.map(policy => <tr key={policy.values.policy_number} className={policy.matches_search ? 'family-match' : ''}>
            <td><button className="policy-number" onClick={() => setSelected(policy)}>{policy.values.policy_number}</button></td><td>{policy.values.plan || '—'} / {policy.values.term || '—'}</td><td>{policy.values.fup_date || '—'}</td><td className="numeric-text">{policy.values.total_premium || '—'}</td>{showLateFees && <td className="numeric-text" title={policy.late_fee_today ? `As of ${displayDate(policy.late_fee_today.as_of_date)} at 9.5% p.a. · valid through ${policy.late_fee_today.valid_until_date ? displayDate(policy.late_fee_today.valid_until_date) : 'no further fee increase at 0%'}` : 'Unavailable: check premium, recurring payment mode and FUP date.'}>{policy.late_fee_today ? rupees(policy.late_fee_today.amount) : '—'}</td>}<td>{policy.values.mobile || '—'}</td><td>{policy.matches_search ? <span className="family-match-label">Matched: {policy.matched_fields.map(fieldLabel).join(', ')}</span> : query ? 'Family policy' : '—'}</td><td><PolicyStatus policy={policy} /></td><td><button className="icon-button" aria-label={`View policy ${policy.values.policy_number}`} onClick={() => setSelected(policy)}><ChevronRight size={18} /></button></td>
          </tr>)}
          </tbody>)}
        </table></div>
        <footer className="family-footer" aria-label="Family premium total"><FamilyPremium family={family} /></footer>
      </article>)}
    </div>}
    <div className="table-bottom"><label className="page-size">Families per page<select aria-label="Families per page" value={limit} onChange={e => { setLimit(Number(e.target.value)); setOffset(0) }}>{[5, 10, 25, 50].map(value => <option key={value} value={value}>{value}</option>)}</select></label><Pagination offset={offset} limit={limit} total={families.data?.total ?? 0} onChange={setOffset} /></div>
    {selected && <PolicyModal policy={selected} onClose={() => setSelected(null)} notify={notify} />}
  </section>
}
