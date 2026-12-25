import { useId, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Calculator, Search } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import { calendarDate } from '../policyForm'
import type { LateFeeResult, Policy } from '../types'
import { ErrorNotice, Modal } from './ui'

type Mode = '' | 'M' | 'Q' | 'H' | 'Y'
const modes: [Mode, string][] = [['M', 'Monthly'], ['Q', 'Quarterly'], ['H', 'Half-yearly'], ['Y', 'Yearly']]
function today() {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date())
  return ['year', 'month', 'day'].map(key => parts.find(part => part.type === key)!.value).join('-')
}
const displayDate = (value: string) => value.split('-').reverse().join('/')
export function rupees(value: string) {
  const negative = value.startsWith('-')
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.')
  return `${negative ? '−' : ''}₹${BigInt(whole || '0').toLocaleString('en-IN')}.${fraction.padEnd(2, '0')}`
}

export default function LateFeeModal({ onClose }: { onClose: () => void }) {
  const { token } = useAuth()
  const formId = useId()
  const [policyNumber, setPolicyNumber] = useState('')
  const [loadedName, setLoadedName] = useState('')
  const [premium, setPremium] = useState('')
  const [mode, setMode] = useState<Mode>('')
  const [fup, setFup] = useState('')
  const [asOf, setAsOf] = useState(today)
  const [rate, setRate] = useState('9.5')
  const [validation, setValidation] = useState('')
  const calculate = useMutation({ retry: false, mutationFn: (body: object) => request<LateFeeResult>('/api/v1/late-fees/calculate', token, { method: 'POST', body: json(body) }) })
  const load = useMutation({ retry: false, mutationFn: () => request<Policy>(`/api/v1/policies/${encodeURIComponent(policyNumber.trim())}`, token), onSuccess: policy => {
    calculate.reset(); setValidation('')
    setLoadedName(`${policy.values.policy_number} · ${policy.values.policy_holder || 'Unnamed policyholder'}`)
    setPremium(policy.values.total_premium)
    setFup(policy.values.fup_date)
    const source = policy.values.mode.trim().toUpperCase()
    const normalized = ({ MLY: 'M', QLY: 'Q', HLY: 'H', YLY: 'Y' } as Record<string, string>)[source] || source
    setMode(modes.some(([value]) => value === normalized) ? normalized as Mode : '')
  } })
  const busy = calculate.isPending || load.isPending
  const result = calculate.data
  function changed() { calculate.reset(); setValidation('') }
  return <Modal wide fixedActions title="Late fee calculator" description="Estimate unpaid premiums and late fees for a selected date." onClose={onClose}>
    <div className="modal-body late-fee-body">
      <form className="late-fee-policy" onSubmit={event => { event.preventDefault(); if (policyNumber.trim() && !busy) load.mutate() }}>
        <label className="field">Use a saved policy<div className="search-input"><Search size={16} /><input aria-label="Policy number for late fee" value={policyNumber} maxLength={100} disabled={busy} placeholder="Enter an exact policy number, or fill the form below" onChange={event => { setPolicyNumber(event.target.value); setLoadedName(''); load.reset(); changed() }} /></div></label>
        <button type="submit" className="button" disabled={busy || !policyNumber.trim()}>{load.isPending ? 'Loading…' : 'Load policy'}</button>
      </form>
      {load.error && <ErrorNotice error={load.error} />}
      {loadedName && <p className="late-fee-loaded">{loadedName}</p>}
      <form id={formId} className="field-grid late-fee-fields" onSubmit={event => {
        event.preventDefault()
        if (busy) return
        const amount = premium.replace(/,/g, '').trim()
        const date = calendarDate(fup)
        if (!/^\d+(?:\.\d{1,2})?$/.test(amount) || Number(amount) <= 0) { setValidation('Enter a positive installment premium with at most two decimal places.'); return }
        if (!date) { setValidation('Enter a complete valid FUP date, such as 15/06/2026.'); return }
        if (!mode) { setValidation('Choose a payment mode.'); return }
        setValidation('')
        calculate.mutate({ premium: amount, mode, fup_date: date, calculation_date: asOf, annual_rate: rate })
      }}>
        <label className="field">Installment premium (₹)<input aria-label="Installment premium" required inputMode="decimal" value={premium} maxLength={30} disabled={busy} onChange={event => { setPremium(event.target.value); changed() }} placeholder="e.g. 7,312.00" /></label>
        <label className="field">Payment mode<select aria-label="Late fee payment mode" required value={mode} disabled={busy} onChange={event => { setMode(event.target.value as Mode); changed() }}><option value="">Choose payment mode</option>{modes.map(([value, label]) => <option value={value} key={value}>{label} ({value})</option>)}</select></label>
        <label className="field">First unpaid premium date<input aria-label="Late fee FUP date" required value={fup} maxLength={20} disabled={busy} placeholder="DD/MM/YYYY" onChange={event => { setFup(event.target.value); changed() }} /></label>
        <label className="field">Calculate as of<input aria-label="Late fee calculation date" required type="date" min="0001-01-01" max="9999-12-31" value={asOf} disabled={busy} onChange={event => { setAsOf(event.target.value); changed() }} /></label>
        <label className="field">Annual interest rate (%)<input aria-label="Annual interest rate" required type="number" min="0" max="100" step="0.0001" value={rate} disabled={busy} onChange={event => { setRate(event.target.value); changed() }} /></label>
        <div className="late-fee-grace"><span>Initial installment grace</span><strong>One calendar month</strong><small>Later installments use their own fee schedule</small></div>
      </form>
      <p className="subtle late-fee-assumption">Estimate assumes every installment from the FUP remains unpaid at the entered premium through the selected date.</p>
      {validation && <p className="late-fee-validation" role="alert">{validation}</p>}
      {calculate.error && <ErrorNotice error={calculate.error} />}
      {result && <section className="late-fee-result" aria-label="Late fee estimate">
        <div className="late-fee-result-heading"><div><span className="eyebrow">ESTIMATE AS OF {displayDate(result.calculation_date)}</span><h3>{result.installment_count} unpaid {result.installment_count === 1 ? 'installment' : 'installments'}</h3></div><span className="late-fee-rate">{result.annual_rate}% p.a.</span></div>
        <div className="late-fee-totals"><div><span>Unpaid premiums</span><strong>{rupees(result.premium_total)}</strong></div><div><span>Late fee</span><strong>{rupees(result.late_fee)}</strong></div><div className="late-fee-payable"><span>Rounded payable</span><strong>{rupees(result.total_payable)}</strong></div><div><span>Late fee valid up to</span><strong>{result.valid_until_date ? displayDate(result.valid_until_date) : 'No fee increase at 0%'}</strong></div></div>
        <p className="subtle">Initial grace ends {displayDate(result.grace_end)}. Total before rounding: {rupees(result.unrounded_total)}. The validity date applies to the late fee; payable can change when another installment is included.</p>
        <div className="table-scroll late-fee-table"><table className="data-table"><caption className="sr-only">Installment-by-installment late fee breakdown</caption><thead><tr><th>Due date</th><th>Premium</th><th>Fee steps</th><th>Late fee</th><th>Subtotal</th></tr></thead><tbody>{result.installments.map(row => <tr key={row.installment}><td>{displayDate(row.due_date)}</td><td>{rupees(row.premium)}</td><td>{row.interest_months}</td><td>{rupees(row.late_fee)}</td><td>{rupees(row.amount)}</td></tr>)}</tbody></table></div>
      </section>}
      <details className="late-fee-rules"><summary>Calculation rules</summary><ul><li>The first installment gets one calendar month of grace; its first fee step starts the next day.</li><li>Later premiums join the payable amount the day after their due date. Their first fee step is 14 days after joining.</li><li>Each installment then gets another fee step 14 days after each monthly anniversary of its due date. This keeps charge dates tied to that installment, rather than one shared month-end cutoff.</li><li>Interest compounds after every six fee steps for each installment. Each installment’s interest is rounded to paise; the final payable is rounded to a rupee.</li></ul></details>
    </div>
    <div className="modal-footer"><p className="late-fee-footer-note">Calculation only · policy values are not changed</p><button type="button" className="button" onClick={onClose}>Close</button><button type="submit" form={formId} className="button button-primary" disabled={busy}><Calculator size={16} />{calculate.isPending ? 'Calculating…' : 'Calculate late fee'}</button></div>
  </Modal>
}
