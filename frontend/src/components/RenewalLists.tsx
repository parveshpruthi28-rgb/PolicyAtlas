import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, CalendarDays, ListChecks, Pencil, Trash2 } from 'lucide-react'
import { useAuth } from '../auth'
import { request, timestamp } from '../lib'
import type { Policy } from '../types'
import { Empty, ErrorNotice, Loading, Modal } from './ui'
import type { RenewalListSummary } from './CreateRenewalListModal'
import RenewalEntryModal, { renewalChannelLabels, renewalStatusLabels, type RenewalEntry } from './RenewalEntryModal'

type RenewalPolicy = Policy & { renewal: RenewalEntry }
interface RenewalListDetail extends RenewalListSummary { items: RenewalPolicy[]; missing_policy_numbers: string[] }
const showDate = (value: string) => {
  const [year, month, day] = value.split('-').map(Number)
  return new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(Date.UTC(year, month - 1, day)))
}

export default function RenewalLists({ canWrite }: { canWrite: boolean }) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const [selected, setSelected] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<RenewalListSummary | null>(null)
  const [editing, setEditing] = useState<RenewalPolicy | null>(null)
  const lists = useQuery({ queryKey: ['renewal-lists'], queryFn: ({ signal }) => request<{ items: RenewalListSummary[] }>('/api/v1/renewal-lists', token, { signal }) })
  const detail = useQuery({ queryKey: ['renewal-list', selected], enabled: !!selected, queryFn: ({ signal }) => request<RenewalListDetail>(`/api/v1/renewal-lists/${selected}`, token, { signal }) })
  const remove = useMutation({ mutationFn: (id: string) => request<{ id: string; deleted: boolean }>(`/api/v1/renewal-lists/${id}`, token, { method: 'DELETE' }), onSuccess: () => {
    void cache.invalidateQueries({ queryKey: ['renewal-lists'] })
    if (selected === deleting?.id) setSelected(null)
    setDeleting(null)
  } })

  if (selected) return <section className="panel renewal-lists-panel">
    <button className="button button-small" onClick={() => setSelected(null)}><ArrowLeft size={15} />All renewal lists</button>
    {detail.isPending ? <Loading label="Opening renewal list…" /> : detail.error ? <ErrorNotice error={detail.error} retry={() => void detail.refetch()} /> : detail.data && <>
      <div className="panel-heading renewal-list-heading"><div><h2>{detail.data.name} <span className="count-pill">{detail.data.policy_count}</span></h2><p>Saved {timestamp(detail.data.created_at)} · FUP {showDate(detail.data.date_from)} – {showDate(detail.data.date_to)}</p></div>{canWrite && <button className="button button-small button-danger" onClick={() => setDeleting(detail.data!)}><Trash2 size={15} />Delete list</button>}</div>
      {detail.data.missing_policy_numbers.length > 0 && <p className="due-unavailable">{detail.data.missing_policy_numbers.length} saved {detail.data.missing_policy_numbers.length === 1 ? 'policy is' : 'policies are'} no longer in the register.</p>}
      {!detail.data.items.length ? <Empty icon={<ListChecks size={25} />} title="No saved policies remain" description="These policies were removed from the register after this list was created." /> : <div className="table-scroll"><table className="data-table renewal-entries-table"><thead><tr><th>Policy number</th><th>Policyholder</th><th>FUP date</th><th>Premium</th><th>Renewal status</th><th>Last contact</th><th>Next follow-up</th><th>Note</th>{canWrite && <th />}</tr></thead><tbody>{detail.data.items.map(policy => <tr key={policy.values.policy_number}><td>{policy.values.policy_number}</td><td>{policy.values.policy_holder || '—'}</td><td>{policy.values.fup_date || '—'}</td><td className="numeric-text">{policy.values.total_premium || '—'}</td><td><span className={`renewal-status renewal-status-${policy.renewal.status}`}>{renewalStatusLabels[policy.renewal.status]}</span></td><td>{policy.renewal.contact_date ? `${showDate(policy.renewal.contact_date)}${policy.renewal.contact_channel ? ` · ${renewalChannelLabels[policy.renewal.contact_channel] ?? policy.renewal.contact_channel}` : ''}` : '—'}</td><td>{policy.renewal.next_follow_up_date ? showDate(policy.renewal.next_follow_up_date) : '—'}</td><td className="renewal-note-cell">{policy.renewal.note || '—'}</td>{canWrite && <td><button className="button button-small" onClick={() => setEditing(policy)}><Pencil size={14} />Update</button></td>}</tr>)}</tbody></table></div>}
    </>}
    {editing && selected && <RenewalEntryModal listId={selected} policyNumber={editing.values.policy_number} policyholder={editing.values.policy_holder} entry={editing.renewal} onClose={() => setEditing(null)} />}
    {deleting && <Modal title="Delete renewal list?" description={`“${deleting.name}” will be removed. Your policies will not change.`} onClose={() => { if (!remove.isPending) setDeleting(null) }}><div className="modal-body">{remove.error && <ErrorNotice error={remove.error} />}<div className="modal-footer"><button className="button" disabled={remove.isPending} onClick={() => setDeleting(null)}>Cancel</button><button className="button button-danger" disabled={remove.isPending} onClick={() => remove.mutate(deleting.id)}><Trash2 size={15} />{remove.isPending ? 'Deleting…' : 'Delete list'}</button></div></div></Modal>}
  </section>

  return <section className="panel renewal-lists-panel">
    <div className="panel-heading"><div><h2>Saved renewal lists <span className="count-pill">{lists.data?.items.length ?? '—'}</span></h2><p>Named snapshots created from matching Due List policies. Opening a list shows the policies’ current register details.</p></div></div>
    {lists.error ? <ErrorNotice error={lists.error} retry={() => void lists.refetch()} /> : lists.isPending ? <Loading label="Loading renewal lists…" /> : !lists.data.items.length ? <Empty icon={<CalendarDays size={26} />} title="No renewal lists yet" description="Open Due List, choose a period and filters, then save the matching policies as a named list." /> : <div className="renewal-list-grid">{lists.data.items.map(item => <article className="renewal-list-card" key={item.id}><div className="renewal-list-card-icon"><ListChecks size={19} /></div><div className="renewal-list-card-content"><h3>{item.name}</h3><p>FUP {showDate(item.date_from)} – {showDate(item.date_to)}</p><small>{item.policy_count.toLocaleString('en-IN')} {item.policy_count === 1 ? 'policy' : 'policies'} · Saved {timestamp(item.created_at)}</small></div><button className="button button-small" onClick={() => setSelected(item.id)}>Open list</button>{canWrite && <button className="icon-button" aria-label={`Delete ${item.name}`} onClick={() => setDeleting(item)}><Trash2 size={16} /></button>}</article>)}</div>}
    {deleting && <Modal title="Delete renewal list?" description={`“${deleting.name}” will be removed. Your policies will not change.`} onClose={() => { if (!remove.isPending) setDeleting(null) }}><div className="modal-body">{remove.error && <ErrorNotice error={remove.error} />}<div className="modal-footer"><button className="button" disabled={remove.isPending} onClick={() => setDeleting(null)}>Cancel</button><button className="button button-danger" disabled={remove.isPending} onClick={() => remove.mutate(deleting.id)}><Trash2 size={15} />{remove.isPending ? 'Deleting…' : 'Delete list'}</button></div></div></Modal>}
  </section>
}
