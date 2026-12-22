import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Save } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import { ErrorNotice, Modal } from './ui'

export type RenewalStatus = 'not_contacted' | 'reached' | 'will_pay' | 'payment_reported' | 'renewal_confirmed' | 'needs_revival_help' | 'closed'
export interface RenewalEntry {
  status: RenewalStatus; contact_date: string | null; contact_channel: string | null
  note: string; next_follow_up_date: string | null; updated_at: string
}
export interface RenewalListPolicyEntry { renewal: RenewalEntry }
export const renewalStatusLabels: Record<RenewalStatus, string> = {
  not_contacted: 'Not contacted', reached: 'Reached', will_pay: 'Will pay',
  payment_reported: 'Payment reported', renewal_confirmed: 'Renewal confirmed',
  needs_revival_help: 'Needs revival help', closed: 'Closed',
}
export const renewalChannelLabels: Record<string, string> = {
  call: 'Call', whatsapp: 'WhatsApp', sms: 'SMS', email: 'Email', in_person: 'In person', other: 'Other',
}
const channels = [
  ['call', 'Call'], ['whatsapp', 'WhatsApp'], ['sms', 'SMS'],
  ['email', 'Email'], ['in_person', 'In person'], ['other', 'Other'],
] as const

export default function RenewalEntryModal({ listId, policyNumber, policyholder, entry, onClose }: {
  listId: string; policyNumber: string; policyholder: string; entry: RenewalEntry; onClose: () => void
}) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const [status, setStatus] = useState<RenewalStatus>(entry.status)
  const [contactDate, setContactDate] = useState(entry.contact_date ?? '')
  const [channel, setChannel] = useState(entry.contact_channel ?? '')
  const [note, setNote] = useState(entry.note)
  const [nextFollowUpDate, setNextFollowUpDate] = useState(entry.next_follow_up_date ?? '')
  const save = useMutation({ mutationFn: () => request(`/api/v1/renewal-lists/${listId}/policies/${encodeURIComponent(policyNumber)}`, token, {
    method: 'PUT', body: json({ status, contact_date: contactDate || null, contact_channel: channel || null, note, next_follow_up_date: nextFollowUpDate || null }),
  }), onSuccess: () => {
    void cache.invalidateQueries({ queryKey: ['renewal-list', listId] })
    onClose()
  } })

  return <Modal title="Update renewal follow-up" description={`${policyholder || 'Policyholder'} · Policy ${policyNumber}`} onClose={() => { if (!save.isPending) onClose() }}>
    <form className="modal-body renewal-entry-form" onSubmit={event => { event.preventDefault(); save.mutate() }}>
      <label className="field">Status<select value={status} onChange={event => setStatus(event.target.value as RenewalStatus)}>{Object.entries(renewalStatusLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <div className="renewal-entry-fields"><label className="field">Contact date<input type="date" value={contactDate} onChange={event => setContactDate(event.target.value)} /></label><label className="field">Contact channel<select value={channel} onChange={event => setChannel(event.target.value)}><option value="">Not recorded</option>{channels.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label></div>
      <label className="field">Short note<textarea maxLength={500} rows={3} value={note} onChange={event => setNote(event.target.value)} placeholder="What did the policyholder say or need?" /></label>
      <label className="field">Next follow-up date<input type="date" value={nextFollowUpDate} onChange={event => setNextFollowUpDate(event.target.value)} /></label>
      {save.error && <ErrorNotice error={save.error} />}
      <div className="modal-footer"><button type="button" className="button" disabled={save.isPending} onClick={onClose}>Cancel</button><button className="button button-primary" disabled={save.isPending}><Save size={16} />{save.isPending ? 'Saving…' : 'Save follow-up'}</button></div>
    </form>
  </Modal>
}
