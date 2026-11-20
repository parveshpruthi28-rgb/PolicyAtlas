import { useEffect, useId, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, Check, Search } from 'lucide-react'
import { useAuth } from '../auth'
import { ApiError, json, request } from '../lib'
import type { PolicyDepositPreview, PolicyDepositRequest, PolicyDepositResult } from '../types'
import { ErrorNotice, Loading, Modal } from './ui'

type Candidate = { policy_number: string; policy_holder: string }

export default function PolicyDepositModal({ onClose, notify }: { onClose: () => void; notify: (message: string) => void }) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const listId = useId()
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [highlighted, setHighlighted] = useState(-1)
  const [selected, setSelected] = useState('')
  const [installments, setInstallments] = useState(1)
  const inFlight = useRef(false)
  // Keep the reviewed request unchanged after an uncertain network result.
  const submitted = useRef<PolicyDepositRequest | null>(null)
  useEffect(() => {
    const timer = setTimeout(() => { setQuery(search.trim()); setHighlighted(-1) }, 250)
    return () => clearTimeout(timer)
  }, [search])
  const candidates = useQuery({ queryKey: ['policy-deposit-candidates', query], enabled: open && !!query && query === search.trim(), queryFn: ({ signal }) => request<{ total: number; items: Candidate[] }>(`/api/v1/policy-deposits/candidates?${new URLSearchParams({ policy_number: query, limit: '20' })}`, token, { signal }) })
  const preview = useQuery({ queryKey: ['policy-deposit-preview', selected, installments], enabled: !!selected, refetchOnWindowFocus: false, refetchOnReconnect: false, retry: false, queryFn: ({ signal }) => request<PolicyDepositPreview>(`/api/v1/policy-deposits/${encodeURIComponent(selected)}/preview?${new URLSearchParams({ installments: String(installments) })}`, token, { signal }) })
  const deposit = useMutation({ retry: false, mutationFn: (body: PolicyDepositRequest) => request<PolicyDepositResult>(`/api/v1/policy-deposits/${encodeURIComponent(selected)}`, token, { method: 'POST', body: json(body) }), onSuccess: result => {
    void cache.invalidateQueries()
    notify(`Policy ${result.policy_number} marked as paid. FUP: ${result.previous_fup_date} → ${result.fup_date}.`)
    onClose()
  }, onSettled: () => { inFlight.current = false } })
  const ready = candidates.data && query === search.trim() && !candidates.isFetching
  const items = ready ? candidates.data.items : []
  const review = preview.data
  const stale = deposit.error instanceof ApiError && deposit.error.status === 409
  function choose(candidate: Candidate) {
    if (inFlight.current) return
    submitted.current = null; deposit.reset(); setInstallments(1); setSelected(candidate.policy_number); setSearch(candidate.policy_number); setOpen(false)
  }
  function markPaid() {
    if (inFlight.current || !review?.can_mark_paid || !review.next_fup_date || preview.isFetching) return
    const body = submitted.current ?? { review_id: review.review_id, expected_version: review.policy.metadata.version, expected_fup_date: review.current_fup_date, expected_mode: review.policy.values.mode, expected_next_fup_date: review.next_fup_date, installments: review.installments }
    submitted.current = body; inFlight.current = true; deposit.mutate(body)
  }
  function refresh() {
    submitted.current = null; deposit.reset(); void preview.refetch()
  }
  function close() { if (!inFlight.current) onClose() }
  return <Modal title="Policy deposit" description="Find a policy, choose the installments paid, then review the final FUP before saving." onClose={close}>
    <div className="modal-body">
      <div className="deposit-picker"><label className="field">Policy number<div className="search-input"><Search size={17} /><input role="combobox" aria-label="Search policy number" aria-autocomplete="list" aria-expanded={open} aria-controls={listId} aria-activedescendant={open && items[highlighted] ? `${listId}-${highlighted}` : undefined} value={search} maxLength={100} disabled={deposit.isPending} autoComplete="off" placeholder="Type all or part of a policy number" onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} onChange={event => {
        setSearch(event.target.value); setSelected(''); setInstallments(1); setOpen(true); submitted.current = null; deposit.reset()
      }} onKeyDown={event => {
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
          event.preventDefault(); setOpen(true)
          setHighlighted(index => Math.max(0, Math.min(items.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1))))
        } else if (event.key === 'Enter' && open && items[highlighted]) {
          event.preventDefault(); choose(items[highlighted])
        } else if (event.key === 'Escape' && open) {
          event.preventDefault(); event.stopPropagation(); setOpen(false)
        }
      }} /></div></label>
        {open && <div className="deposit-dropdown">{!search.trim() ? <p>Start typing a policy number.</p> : query !== search.trim() || candidates.isFetching ? <p role="status">Searching policies…</p> : candidates.error ? <ErrorNotice error={candidates.error} retry={() => void candidates.refetch()} /> : <>
          <ul id={listId} role="listbox" aria-label="Matching policies">{items.map((item, index) => <li id={`${listId}-${index}`} key={item.policy_number} role="option" aria-selected={index === highlighted} onMouseDown={event => event.preventDefault()} onMouseEnter={() => setHighlighted(index)} onClick={() => choose(item)}><strong>{item.policy_number}</strong><span>{item.policy_holder || 'Unnamed policyholder'}</span></li>)}</ul>
          {!items.length && <p>No matching active policies.</p>}{candidates.data && candidates.data.total > items.length && <p>Showing the first {items.length} of {candidates.data.total} matches. Type more digits to narrow the search.</p>}
        </>}</div>}
      </div>
      {!!selected && <div className="deposit-installments" role="group" aria-label="Installments paid">
        <span>Installments paid</span><div>
          <button type="button" className="button" aria-label="Previous FUP installment" disabled={installments <= 1 || deposit.isPending || !!deposit.error} onClick={() => setInstallments(count => count - 1)}><ArrowLeft size={17} /></button>
          <strong aria-live="polite">{installments} {installments === 1 ? 'installment' : 'installments'}</strong>
          <button type="button" className="button" aria-label="Next FUP installment" disabled={installments >= 120000 || deposit.isPending || !!deposit.error || !!review && !review.can_mark_paid} onClick={() => setInstallments(count => count + 1)}><ArrowRight size={17} /></button>
        </div>
      </div>}
      {!!selected && (preview.isPending || preview.isFetching ? <Loading label="Loading policy details…" /> : preview.error ? <ErrorNotice error={preview.error} retry={() => void preview.refetch()} /> : review && <section className="deposit-review" aria-label="Review deposit">
        <h3>Review policy details</h3><dl>{[
          ['Policy number', review.policy.values.policy_number], ['Policyholder', review.policy.values.policy_holder],
          ['Premium', review.policy.values.total_premium], ['Payment mode', review.policy.values.mode],
          ['Agent code', review.policy.values.agent_code], ['FC Code', review.policy.fc_code ?? ''],
        ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || '—'}</dd></div>)}</dl>
        <div className="deposit-dates"><div><span>Current FUP</span><strong>{review.current_fup_date || '—'}</strong></div><ArrowRight size={20} /><div><span>Next FUP</span><strong>{review.next_fup_date || 'Unavailable'}</strong></div></div>
        {review.can_mark_paid ? <p className="subtle">{review.installments} {review.interval_label?.toLowerCase()} {review.installments === 1 ? 'installment' : 'installments'} · Advance the saved FUP by {review.months! * review.installments} {review.months! * review.installments === 1 ? 'month' : 'months'}. The arrows only change this preview; Mark as paid saves it.</p> : <p className="deposit-unavailable" role="status">{review.reason}</p>}
        <button type="button" className="text-button" disabled={deposit.isPending || !!deposit.error && !stale} onClick={refresh}>Refresh policy details</button>
      </section>)}
      {deposit.error && <ErrorNotice error={deposit.error} />}
      {deposit.error && !stale && <p className="subtle">If the save timed out, retry Mark as paid to check the same deposit. A retry will not add another installment.</p>}
    </div>
    <div className="modal-footer"><button className="button" disabled={deposit.isPending} onClick={close}>Cancel</button><button className="button button-primary" disabled={!selected || !review?.can_mark_paid || preview.isFetching || !!preview.error || deposit.isPending || stale} onClick={markPaid}><Check size={16} />{deposit.isPending ? 'Saving…' : 'Mark as paid'}</button></div>
  </Modal>
}
