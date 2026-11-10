import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'
import { fieldLabel, policyFieldValue, type DueFamily, type DisplayField, type Policy } from '../types'

type FamilySort = 'policy_number' | 'policy_holder' | 'fup_date'
export default function DueFamilyTable({ families, columns, onSelect, sort, descending, onSort }: {
  families: DueFamily[]; columns: DisplayField[]; onSelect: (policy: Policy) => void
  sort: string; descending: boolean; onSort: (field: FamilySort) => void
}) {
  return <div className="due-family-results">{families.map(family => <article className="due-family" key={family.id} aria-label={family.fc_code ? `Due family ${family.fc_code}` : `Due policy ${family.policies[0]?.values.policy_number}`}>
    <header><strong>{family.fc_code || 'No FC Code'}</strong><span>{family.family_head && 'Family head: '}{family.name || 'Unnamed policyholder'}</span><small>{family.policy_count} {family.policy_count === 1 ? 'due policy' : 'due policies'}</small></header>
    <div className="table-scroll"><table className="data-table due-family-table"><thead><tr>{columns.map(key => <th key={key} aria-sort={key === sort ? descending ? 'descending' : 'ascending' : undefined}>{['policy_number', 'policy_holder', 'fup_date'].includes(key) ? <button className="sort-button" onClick={() => onSort(key as FamilySort)}>{fieldLabel(key)}{sort === key ? descending ? <ArrowDown size={13} /> : <ArrowUp size={13} /> : <ArrowUpDown size={13} />}</button> : fieldLabel(key)}</th>)}</tr></thead><tbody>{family.policies.map(policy => <tr key={policy.values.policy_number}>{columns.map(key => <td key={key} className={key.includes('premium') || key === 'sum_assured' ? 'numeric-text' : ''}>{key === 'policy_number' || key === 'policy_holder' ? <button className={key === 'policy_number' ? 'policy-number' : 'text-button'} onClick={() => onSelect(policy)}>{policy.values[key] || 'Unnamed policyholder'}</button> : policyFieldValue(policy, key) || '—'}</td>)}</tr>)}</tbody></table></div>
    <footer><div><strong>Phone: </strong>{family.phones.join('; ') || '—'}</div><div><strong>Address: </strong>{family.addresses.join('; ') || '—'}</div><div className="due-family-total"><span>Total premium</span><strong>{family.premium_unavailable_count === family.policy_count ? '—' : family.total_premium}</strong>{family.premium_unavailable_count > 0 && <small>{family.premium_unavailable_count} blank or invalid {family.premium_unavailable_count === 1 ? 'premium' : 'premiums'} excluded{family.premium_unavailable_count < family.policy_count ? ' · Partial total' : ' · Total unavailable'}</small>}</div></footer>
  </article>)}</div>
}
