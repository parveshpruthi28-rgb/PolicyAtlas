import { useState } from 'react'
import { CalendarDays } from 'lucide-react'
import { currentBusinessYear, financialYearLabel, yearError } from '../newBusinessYear'
import Policies from './Policies'

export default function NewBusiness({ agency, notify }: { agency: string; notify: (message: string) => void }) {
  const [year, setYear] = useState(() => currentBusinessYear())
  const [draft, setDraft] = useState(String(year))
  const current = currentBusinessYear()
  const error = yearError(draft)

  function chooseYear(value: number) { setYear(value); setDraft(String(value)) }

  const controls = <div className="due-period-controls">
    <div className="due-period-top"><div className="due-presets" role="group" aria-label="Commencement financial year">
      <button className={`button button-small ${year === current ? 'is-active' : ''}`} aria-pressed={year === current} onClick={() => chooseYear(current)}>Current FY</button>
      <button className={`button button-small ${year === current - 1 ? 'is-active' : ''}`} aria-pressed={year === current - 1} disabled={current <= 1} onClick={() => chooseYear(current - 1)}>Last FY</button>
    </div><p className="due-period-summary"><CalendarDays size={16} /><span><strong>{financialYearLabel(year)}</strong> · 1 Apr {year} – 31 Mar {year + 1}</span></p></div>
    <form className="due-custom-range" aria-label="Custom financial year" onSubmit={event => {
      event.preventDefault()
      if (!error) setYear(Number(draft))
    }}>
      <label className="field">Custom FY · starting year<input aria-label="Financial year starting year" type="number" min="1" max="9998" step="1" required value={draft} onChange={event => setDraft(event.target.value)} /></label>
      <button type="submit" className="button button-primary button-small" disabled={!!error}>Apply FY</button>
      {error && <p className="due-range-error" role="alert">{error}</p>}
    </form>
  </div>

  return <Policies agency={agency} creating={false} onCreatingChange={() => {}} onUpload={() => {}} notify={notify} businessYear={year} periodControls={controls} />
}
