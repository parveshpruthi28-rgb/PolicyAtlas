import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, Search, UsersRound, X } from 'lucide-react'
import { useAuth } from '../auth'
import { request } from '../lib'
import { rupees } from '../money'
import { type Family, type Page, type Policy } from '../types'
import { Empty, ErrorNotice, Loading, Pagination, UpdatingResults } from './ui'
import PolicyStatus from './PolicyStatus'
import PolicyModal from './PolicyModal'
import { agencyParams } from '../agency'

const displayDate = (value: string) => value.split('-').reverse().join('/')

function familyAmount(value: string) {
  const [integer, fraction] = (value ?? '').split('.')
  return integer.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction ? `.${fraction}` : '')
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
        <div className="table-scroll"><table className="data-table family-table">
          <thead><tr><th>Policy no.</th><th>Name</th><th>DOB</th><th>Plan / Term / PPT</th><th>Commenced</th><th>Sum assured</th><th>Mode</th><th>Premium</th><th>FUP date</th>{showLateFees && <><th>Unpaid inst.</th><th>Late fees (today)</th><th>Est. amount</th><th>Valid up to</th><th>Next FUP</th></>}<th>Status</th><th><span className="sr-only">Details</span></th></tr></thead>
          <tbody>{family.policies.map(policy => <tr key={policy.values.policy_number} className={policy.matches_search ? 'family-match' : ''}>
            <td><button className="policy-number" onClick={() => setSelected(policy)}>{policy.values.policy_number}</button></td>
            <td>{policy.values.policy_holder || '—'}</td>
            <td>{policy.values.date_of_birth || '—'}</td>
            <td>{policy.values.plan || '—'} / {policy.values.term || '—'} / {policy.values.ppt || '—'}</td>
            <td>{policy.values.commencement_date || '—'}</td>
            <td className="numeric-text">{policy.values.sum_assured || '—'}</td>
            <td>{policy.values.mode || '—'}</td>
            <td className="numeric-text">{policy.values.total_premium || '—'}</td>
            <td>{policy.values.fup_date || '—'}</td>
            {showLateFees && <>
              <td className="numeric-text">{policy.late_fee_today?.installment_count ?? '—'}</td>
              <td className="numeric-text" title={policy.late_fee_today ? `As of ${displayDate(policy.late_fee_today.as_of_date)} at 9.5% p.a.` : 'Unavailable: check premium, recurring payment mode and FUP date.'}>{policy.late_fee_today ? rupees(policy.late_fee_today.amount) : '—'}</td>
              <td className="numeric-text">{policy.late_fee_today ? rupees(policy.late_fee_today.total_payable) : '—'}</td>
              <td>{policy.late_fee_today?.valid_until_date ? displayDate(policy.late_fee_today.valid_until_date) : '—'}</td>
              <td>{policy.next_fup_date ? displayDate(policy.next_fup_date) : '—'}</td>
            </>}
            <td><PolicyStatus policy={policy} /></td>
            <td><button className="icon-button" aria-label={`View policy ${policy.values.policy_number}`} onClick={() => setSelected(policy)}><ChevronRight size={18} /></button></td>
          </tr>)}</tbody>
          <tfoot><tr className="family-total-row">
            <td colSpan={7}>Total</td>
            <td className="numeric-text" title={family.premium_unavailable_count ? `${family.premium_unavailable_count} policy premium value(s) unavailable` : undefined}>{family.premium_unavailable_count === family.policy_count ? '—' : familyAmount(family.total_premium)}</td>
            <td />
            {showLateFees && <>
              <td className="numeric-text" title={family.late_fee_summary?.unavailable_count ? `${family.late_fee_summary.unavailable_count} policy estimate(s) unavailable; total is partial` : undefined}>{family.late_fee_summary && family.late_fee_summary.unavailable_count < family.policy_count ? family.late_fee_summary.installment_count : '—'}</td>
              <td className="numeric-text" title={family.late_fee_summary?.unavailable_count ? `${family.late_fee_summary.unavailable_count} policy estimate(s) unavailable; total is partial` : undefined}>{family.late_fee_summary && family.late_fee_summary.unavailable_count < family.policy_count ? rupees(family.late_fee_summary.late_fee_total) : '—'}</td>
              <td className="numeric-text" title={family.late_fee_summary?.unavailable_count ? `${family.late_fee_summary.unavailable_count} policy estimate(s) unavailable; total is partial` : undefined}>{family.late_fee_summary && family.late_fee_summary.unavailable_count < family.policy_count ? rupees(family.late_fee_summary.estimated_payable_total) : '—'}</td>
              <td />
              <td />
            </>}
            <td colSpan={2} />
          </tr></tfoot>
        </table></div>
      </article>)}
    </div>}
    <div className="table-bottom"><label className="page-size">Families per page<select aria-label="Families per page" value={limit} onChange={e => { setLimit(Number(e.target.value)); setOffset(0) }}>{[5, 10, 25, 50].map(value => <option key={value} value={value}>{value}</option>)}</select></label><Pagination offset={offset} limit={limit} total={families.data?.total ?? 0} onChange={setOffset} /></div>
    {selected && <PolicyModal policy={selected} onClose={() => setSelected(null)} notify={notify} />}
  </section>
}
