import { useId, useState, type FormEvent } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Calculator, Search } from 'lucide-react'
import { useAuth } from '../auth'
import { agencyParams } from '../agency'
import { json, request } from '../lib'
import { rupees } from '../money'
import { calendarDate } from '../policyForm'
import { lateFeeExclusionReason, type Family, type FamilyPolicy, type LateFeeResult, type Page, type Policy, type PolicyStatus } from '../types'
import { ErrorNotice, Modal } from './ui'

export { rupees } from '../money'

type Mode = '' | 'M' | 'Q' | 'H' | 'Y'
const modes: [Mode, string][] = [['M', 'Monthly'], ['Q', 'Quarterly'], ['H', 'Half-yearly'], ['Y', 'Yearly']]
function today() {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date())
  return ['year', 'month', 'day'].map(key => parts.find(part => part.type === key)!.value).join('-')
}
const displayDate = (value: string) => value.split('-').reverse().join('/')
type CalculatorView = 'policy' | 'family'

export default function LateFeeModal({ onClose, agency = 'all' }: { onClose: () => void; agency?: string }) {
  const { token } = useAuth()
  const formId = useId()
  const [calculatorView, setCalculatorView] = useState<CalculatorView>('policy')
  const [policyNumber, setPolicyNumber] = useState('')
  const [loadedName, setLoadedName] = useState('')
  const [loadedStatus, setLoadedStatus] = useState<PolicyStatus | null>(null)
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
    setLoadedStatus(policy.status ?? null)
    setPremium(policy.values.total_premium)
    setFup(policy.values.fup_date)
    const source = policy.values.mode.trim().toUpperCase()
    const normalized = ({ MLY: 'M', QLY: 'Q', HLY: 'H', YLY: 'Y' } as Record<string, string>)[source] || source
    setMode(modes.some(([value]) => value === normalized) ? normalized as Mode : '')
  } })
  const busy = calculate.isPending || load.isPending
  const result = calculate.data
  const savedPolicyExclusion = lateFeeExclusionReason(loadedStatus)
  function changed() { calculate.reset(); setValidation('') }
  return <Modal wide fixedActions title="Late fee calculator" description="Estimate unpaid premiums and late fees for a selected date." onClose={onClose}>
    <div className="modal-body late-fee-body">
      <div className="late-fee-mode" role="group" aria-label="Calculator type">
        <button type="button" aria-pressed={calculatorView === 'policy'} className={calculatorView === 'policy' ? 'selected' : ''} onClick={() => setCalculatorView('policy')}>Single policy</button>
        <button type="button" aria-pressed={calculatorView === 'family'} className={calculatorView === 'family' ? 'selected' : ''} onClick={() => setCalculatorView('family')}>Family view</button>
      </div>
      {calculatorView === 'family' ? <FamilyLateFeeCalculator agency={agency} /> : <>
      <form className="late-fee-policy" onSubmit={event => { event.preventDefault(); if (policyNumber.trim() && !busy) load.mutate() }}>
        <label className="field">Use a saved policy<div className="search-input"><Search size={16} /><input aria-label="Policy number for late fee" value={policyNumber} maxLength={100} disabled={busy} placeholder="Enter an exact policy number, or fill the form below" onChange={event => { setPolicyNumber(event.target.value); setLoadedName(''); setLoadedStatus(null); load.reset(); changed() }} /></div></label>
        <button type="submit" className="button" disabled={busy || !policyNumber.trim()}>{load.isPending ? 'Loading…' : 'Load policy'}</button>
      </form>
      {load.error && <ErrorNotice error={load.error} />}
      {loadedName && <p className="late-fee-loaded">{loadedName}</p>}
      {savedPolicyExclusion && <p className="late-fee-exclusion" role="status">{savedPolicyExclusion}</p>}
      <form id={formId} className="field-grid late-fee-fields" onSubmit={event => {
        event.preventDefault()
        if (busy || savedPolicyExclusion) return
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
      </>}
    </div>
    <div className="modal-footer"><p className="late-fee-footer-note">Calculation only · policy values are not changed</p><button type="button" className="button" onClick={onClose}>Close</button>{calculatorView === 'policy' && <button type="submit" form={formId} className="button button-primary" disabled={busy || !!savedPolicyExclusion}><Calculator size={16} />{calculate.isPending ? 'Calculating…' : 'Calculate late fee'}</button>}</div>
  </Modal>
}

type FamilyLateFeeEstimate = Pick<LateFeeResult, 'installment_count' | 'premium_total' | 'late_fee' | 'total_payable' | 'valid_until_date' | 'calculation_date'>
type FamilyFeeRow = { policy: FamilyPolicy; estimate: FamilyLateFeeEstimate | null; error?: string; notApplicable?: boolean }
type FamilyFeeResult = { family: Family; calculation_date: string; annual_rate: string; rows: FamilyFeeRow[] }
type FamilyFeeRequest = { family: Family; calculation_date: string; annual_rate: string }

function normalizedMode(value: string) {
  const source = value.trim().toUpperCase().replace(/[\s_-]+/g, '')
  const normalized = ({
    M: 'M', MLY: 'M', MONTHLY: 'M',
    Q: 'Q', QLY: 'Q', QUARTERLY: 'Q',
    H: 'H', HLY: 'H', HALFYEARLY: 'H', HALFANNUAL: 'H', SEMIANNUAL: 'H', SEMIANNUALLY: 'H',
    Y: 'Y', YLY: 'Y', YEARLY: 'Y', ANNUAL: 'Y', ANNUALLY: 'Y',
  } as Record<string, string>)[source] || source
  return modes.some(([mode]) => mode === normalized) ? normalized as Exclude<Mode, ''> : null
}

function addMonths(value: string, count: number) {
  const [year, month, day] = value.split('-').map(Number)
  const target = new Date(0)
  target.setUTCHours(0, 0, 0, 0)
  target.setUTCFullYear(year, month - 1 + count, 1)
  const targetYear = target.getUTCFullYear()
  if (targetYear < 1 || targetYear > 9999) return null
  const targetMonth = target.getUTCMonth()
  const monthEnd = new Date(0)
  monthEnd.setUTCHours(0, 0, 0, 0)
  monthEnd.setUTCFullYear(targetYear, targetMonth + 1, 0)
  return `${String(targetYear).padStart(4, '0')}-${String(targetMonth + 1).padStart(2, '0')}-${String(Math.min(day, monthEnd.getUTCDate())).padStart(2, '0')}`
}

function policyAmount(value: string) {
  const normalized = value.trim().replace(/,/g, '')
  return /^\d+(?:\.\d+)?$/.test(normalized) ? rupees(normalized) : value || '—'
}

function moneyTotal(values: string[]) {
  const cents = values.reduce((sum, value) => {
    const negative = value.startsWith('-')
    const [whole = '0', fraction = ''] = value.replace(/^-/, '').split('.')
    const amount = BigInt(whole || '0') * 100n + BigInt((fraction + '00').slice(0, 2))
    return sum + (negative ? -amount : amount)
  }, 0n)
  const whole = cents / 100n
  const fraction = cents < 0n ? -(cents % 100n) : cents % 100n
  return `${whole}.${fraction.toString().padStart(2, '0')}`
}

async function calculateFamilyFees(family: Family, calculation_date: string, annual_rate: string, token: string): Promise<FamilyFeeResult> {
  const rows = new Array<FamilyFeeRow>(family.policies.length)
  let nextIndex = 0
  async function calculateNext() {
    while (true) {
      const index = nextIndex++
      const policy = family.policies[index]
      if (!policy) return
      if (lateFeeExclusionReason(policy.status)) {
        rows[index] = { policy, estimate: null, notApplicable: true }
        continue
      }
      const rawPremium = policy.values.total_premium.trim().replace(/,/g, '')
      const premiumValue = Number(rawPremium)
      const premium = /^\d+(?:\.\d{1,2})?$/.test(rawPremium) && Number.isFinite(premiumValue) && premiumValue > 0 && premiumValue <= 1_000_000_000 ? rawPremium : ''
      const mode = normalizedMode(policy.values.mode)
      const fup = calendarDate(policy.values.fup_date)
      if (!premium) { rows[index] = { policy, estimate: null, error: 'A valid positive premium is required.' }; continue }
      if (!mode) { rows[index] = { policy, estimate: null, error: 'A recurring monthly, quarterly, half-yearly or yearly mode is required.' }; continue }
      if (!fup) { rows[index] = { policy, estimate: null, error: 'A complete valid FUP date is required.' }; continue }
      if (fup > calculation_date) {
        rows[index] = { policy, estimate: { installment_count: 0, premium_total: '0.00', late_fee: '0.00', total_payable: '0.00', valid_until_date: Number(annual_rate) > 0 ? addMonths(fup, 1) : null, calculation_date } }
        continue
      }
      try {
        const result = await request<LateFeeResult>('/api/v1/late-fees/calculate', token, {
          method: 'POST',
          body: json({ premium, mode, fup_date: fup, calculation_date, annual_rate }),
        })
        rows[index] = { policy, estimate: result }
      } catch (error) {
        rows[index] = { policy, estimate: null, error: error instanceof Error ? error.message : 'This policy could not be calculated.' }
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(6, family.policies.length) }, () => calculateNext()))
  return { family, calculation_date, annual_rate, rows }
}

function FamilyLateFeeCalculator({ agency }: { agency: string }) {
  const { token } = useAuth()
  const [search, setSearch] = useState('')
  const [asOf, setAsOf] = useState(today)
  const [rate, setRate] = useState('9.5')
  const [selectedFamily, setSelectedFamily] = useState<Family | null>(null)
  const familySearch = useMutation({ retry: false, mutationFn: async (term: string) => {
    const params = new URLSearchParams({ search: term, offset: '0', limit: '10' })
    agencyParams(agency).forEach((value, key) => params.set(key, value))
    return request<Page<Family>>(`/api/v1/families?${params}`, token)
  } })
  const familyCalculate = useMutation({ retry: false, mutationFn: ({ family, calculation_date, annual_rate }: FamilyFeeRequest) => calculateFamilyFees(family, calculation_date, annual_rate, token) })
  const busy = familySearch.isPending || familyCalculate.isPending
  function loadFamily(family: Family) {
    setSelectedFamily(family)
    familyCalculate.mutate({ family, calculation_date: asOf, annual_rate: rate })
  }
  async function searchFamilies(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const term = search.trim()
    if (!term || busy) return
    setSelectedFamily(null)
    familyCalculate.reset()
    try {
      const result = await familySearch.mutateAsync(term)
      if (result.items.length === 1) loadFamily(result.items[0])
    } catch { /* The mutation's error is shown below. */ }
  }
  function updateDate(value: string) {
    setAsOf(value)
    familyCalculate.reset()
  }
  function updateRate(value: string) {
    setRate(value)
    familyCalculate.reset()
  }
  const rateParts = rate.split('.')
  const validCalculationInputs = calendarDate(asOf) !== '' && /^\d{1,3}(?:\.\d{1,4})?$/.test(rate) && Number.isFinite(Number(rate)) && Number(rate) >= 0 && Number(rate) <= 100 && (rateParts[1]?.length ?? 0) <= 4
  const result = familyCalculate.data
  const usable = result?.rows.filter(row => row.estimate) ?? []
  const notApplicable = result?.rows.filter(row => row.notApplicable).length ?? 0
  const unavailable = result ? result.rows.length - usable.length - notApplicable : 0
  const hasEstimate = usable.length > 0
  const totalInstallments = usable.reduce((sum, row) => sum + (row.estimate?.installment_count ?? 0), 0)
  const totalPremium = moneyTotal(usable.map(row => row.estimate!.premium_total))
  const totalFees = moneyTotal(usable.map(row => row.estimate!.late_fee))
  const totalPayable = moneyTotal(usable.map(row => row.estimate!.total_payable))

  return <div className="family-fee-calculator">
    <form className="family-fee-controls" onSubmit={event => void searchFamilies(event)}>
      <label className="field family-fee-search-field">Search family<div className="search-input"><Search size={16} /><input aria-label="Family late fee search" value={search} maxLength={200} disabled={busy} placeholder="Mobile, FC code, name or policy number" onChange={event => { setSearch(event.target.value); familySearch.reset(); familyCalculate.reset(); setSelectedFamily(null) }} /></div></label>
      <label className="field">Calculate as of<input aria-label="Family late fee calculation date" required type="date" min="0001-01-01" max="9999-12-31" value={asOf} disabled={busy} onChange={event => updateDate(event.target.value)} /></label>
      <label className="field">Annual rate (%)<input aria-label="Family late fee annual rate" required type="number" min="0" max="100" step="0.0001" value={rate} disabled={busy} onChange={event => updateRate(event.target.value)} /></label>
      <button type="submit" className="button button-primary family-fee-search-button" disabled={busy || !search.trim()}>{familySearch.isPending ? 'Searching…' : 'Search'}</button>
    </form>
    <p className="family-fee-guidance">Search finds a family from any matching policy field. Estimates use the selected date and rate and assume each policy’s premiums from FUP onward remain unpaid.</p>
    {familySearch.error && <ErrorNotice error={familySearch.error} />}
    {familySearch.data && !selectedFamily && (familySearch.data.items.length ? <div className="family-fee-candidates" aria-label="Matching families">
      <p className="family-fee-result-count">{familySearch.data.total.toLocaleString('en-IN')} matching {familySearch.data.total === 1 ? 'family' : 'families'}{familySearch.data.total > familySearch.data.items.length ? ` · showing first ${familySearch.data.items.length}` : ''}</p>
      {familySearch.data.items.map(family => {
        const matches = family.policies.filter(policy => policy.matches_search)
        const matchText = matches.slice(0, 3).map(policy => `${policy.values.policy_holder || 'Unnamed'} · ${policy.values.policy_number}`).join('  /  ')
        return <button type="button" className="family-fee-candidate" key={family.id} onClick={() => loadFamily(family)}>
          <strong>{family.fc_code ? `FC Code ${family.fc_code}` : 'No FC Code'}</strong>
          <span>{family.policy_count} {family.policy_count === 1 ? 'policy' : 'policies'}{matchText ? ` · ${matchText}` : ''}</span>
        </button>
      })}
    </div> : <p className="family-fee-empty" role="status">No matching families. Try a mobile number, FC code, name or policy number.</p>)}
    {selectedFamily && <section className="family-fee-result" aria-label="Family late fee estimate">
      <header className="family-fee-result-heading">
        <div><h3>{selectedFamily.fc_code ? `FC Code ${selectedFamily.fc_code}` : 'Individual policy family'}</h3><p>{selectedFamily.family_head?.name ? `${selectedFamily.family_head.name} · ` : ''}{selectedFamily.policy_count} {selectedFamily.policy_count === 1 ? 'policy' : 'policies'} · as of {displayDate(asOf)} · {rate}% p.a.</p></div>
        {!familyCalculate.isPending && <button type="button" className="button button-small" disabled={!validCalculationInputs} onClick={() => familyCalculate.mutate({ family: selectedFamily, calculation_date: asOf, annual_rate: rate })}><Calculator size={15} />{result ? 'Recalculate' : 'Calculate fees'}</button>}
      </header>
      {familyCalculate.isPending ? <p className="family-fee-loading" role="status">Calculating family estimates…</p> : familyCalculate.error ? <ErrorNotice error={familyCalculate.error} /> : result && <>
        <div className="family-fee-summary">
          <div><span>Unpaid installments</span><strong>{hasEstimate ? totalInstallments.toLocaleString('en-IN') : '—'}</strong></div>
          <div><span>Unpaid premiums</span><strong>{hasEstimate ? rupees(totalPremium) : '—'}</strong></div>
          <div><span>Late fees</span><strong>{hasEstimate ? rupees(totalFees) : '—'}</strong></div>
          <div className="family-fee-payable"><span>Estimated payable</span><strong>{hasEstimate ? rupees(totalPayable) : '—'}</strong></div>
        </div>
        {notApplicable > 0 && <p className="family-fee-partial" role="status">Late fees were skipped for {notApplicable} {notApplicable === 1 ? 'policy' : 'policies'} with Maturity, Surrender or Death claim status.</p>}
        {unavailable > 0 && <p className="family-fee-partial" role="status">{unavailable} policy {unavailable === 1 ? 'estimate is' : 'estimates are'} unavailable; totals include available policies only.</p>}
        <div className="table-scroll family-fee-table-wrap"><table className="data-table family-fee-table">
          <caption className="sr-only">Policy values and family late fee estimates</caption>
          <thead><tr><th>Policy / name</th><th>Plan / T / PPT</th><th>Sum assured</th><th>Mode</th><th>Premium</th><th>FUP date</th><th>Status</th><th>Unpaid inst.</th><th>Late fee</th><th>Est. payable</th><th>Valid up to</th></tr></thead>
          <tbody>{result.rows.map(row => <tr key={row.policy.values.policy_number}>
            <td className="family-fee-policy"><strong>{row.policy.values.policy_number}</strong><span>{row.policy.values.policy_holder || 'Unnamed policyholder'}</span></td>
            <td>{[row.policy.values.plan, row.policy.values.term, row.policy.values.ppt].map(value => value || '—').join(' / ')}</td>
            <td>{policyAmount(row.policy.values.sum_assured)}</td>
            <td>{row.policy.values.mode || '—'}</td>
            <td>{policyAmount(row.policy.values.total_premium)}</td>
            <td>{row.policy.values.fup_date || '—'}</td>
            <td>{row.policy.status_label || '—'}</td>
            <td className="numeric-text">{row.estimate?.installment_count ?? '—'}</td>
            <td className="numeric-text" title={row.error} aria-label={row.error ? `Unavailable: ${row.error}` : row.notApplicable ? 'Not calculated for this policy status' : undefined}>{row.estimate ? rupees(row.estimate.late_fee) : row.notApplicable ? 'Not applicable' : 'Unavailable'}</td>
            <td className="numeric-text">{row.estimate ? rupees(row.estimate.total_payable) : '—'}</td>
            <td>{row.estimate?.valid_until_date ? displayDate(row.estimate.valid_until_date) : row.estimate && Number(result.annual_rate) === 0 ? 'No increase' : '—'}</td>
          </tr>)}</tbody>
        </table></div>
      </>}
    </section>}
  </div>
}
