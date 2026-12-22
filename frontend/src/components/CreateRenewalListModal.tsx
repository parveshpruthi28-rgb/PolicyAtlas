import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ListPlus } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import { ErrorNotice, Modal } from './ui'

export interface RenewalListSummary {
  id: string; name: string; date_from: string; date_to: string; policy_count: number
  filters: Record<string, unknown>; created_at: string
}

export default function CreateRenewalListModal({ dateFrom, dateTo, filters, policyCount, onClose, notify }: {
  dateFrom: string; dateTo: string; filters: URLSearchParams; policyCount: number
  onClose: () => void; notify: (message: string) => void
}) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const [name, setName] = useState(`Renewals ${dateFrom} to ${dateTo}`)
  const [error, setError] = useState<unknown>(null)
  const create = useMutation({ mutationFn: () => {
    const params = new URLSearchParams(filters)
    params.delete('offset'); params.delete('limit')
    return request<RenewalListSummary>(`/api/v1/renewal-lists?${params}`, token, {
      method: 'POST', body: json({ name: name.trim() }),
    })
  }, onSuccess: result => {
    void cache.invalidateQueries({ queryKey: ['renewal-lists'] })
    notify(`Saved “${result.name}” with ${result.policy_count.toLocaleString('en-IN')} policies.`)
    onClose()
  }, onError: setError })

  return <Modal title="Create renewal list" description="Save every policy matching the current Due List period and filters." onClose={() => { if (!create.isPending) onClose() }}>
    <form className="modal-body renewal-list-create" onSubmit={event => { event.preventDefault(); setError(null); create.mutate() }}>
      <label className="field">List name<input autoFocus maxLength={80} value={name} onChange={event => setName(event.target.value)} required /></label>
      <p className="subtle">{policyCount.toLocaleString('en-IN')} matching {policyCount === 1 ? 'policy' : 'policies'} · FUP {dateFrom} to {dateTo}</p>
      {Boolean(error) && <ErrorNotice error={error} />}
      <div className="modal-footer"><button type="button" className="button" disabled={create.isPending} onClick={onClose}>Cancel</button><button className="button button-primary" disabled={!name.trim() || create.isPending}><ListPlus size={16} />{create.isPending ? 'Saving…' : 'Save renewal list'}</button></div>
    </form>
  </Modal>
}
