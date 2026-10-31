import { useState } from 'react'
import { CalendarDays } from 'lucide-react'
import { currentBusinessYear, yearError } from '../newBusinessYear'
import Policies from './Policies'

export default function NewBusiness({ agency, notify }: { agency: string; notify: (message: string) => void }) {
  const [year, setYear] = useState(() => currentBusinessYear())
  const [draft, setDraft] = useState(String(year))
  const current = currentBusinessYear()
  const error = yearError(draft)

  function chooseYear(value: number) { setYear(value); setDraft(String(value)) }

  const controls = <div className="due-period-controls">
    <div className="due-period-top"><div className="due-presets" role="group" aria-label="Commencement year">
      <button className={`button button-small ${year === current ? 'is-active' : ''}`} aria-pressed={year === current} onClick={() => chooseYear(current)}>Current year</button>
      <button className={`button button-small ${year === current - 1 ? 'is-active' : ''}`} aria-pressed={year === current - 1} disabled={current <= 1} onClick={() => chooseYear(current - 1)}>Last year</button>
    </div><p className="due-period-summary"><CalendarDays size={16} /><span>Commencement dates: <strong>1 Jan {year} – 31 Dec {year}</strong></span></p></div>
    <form className="due-custom-range" aria-label="Custom commencement year" onSubmit={event => {
      event.preventDefault()
      if (!error) setYear(Number(draft))
    }}>
      <label className="field">Custom year<input aria-label="Custom commencement year" type="number" min="1" max="9999" step="1" required value={draft} onChange={event => setDraft(event.target.value)} aria-describedby="business-year-help" /></label>
      <button type="submit" className="button button-primary button-small" disabled={!!error}>Apply year</button>
      <p className="due-range-help" id="business-year-help">Full calendar year · January through December</p>
      {error && <p className="due-range-error" role="alert">{error}</p>}
    </form>
  </div>

  return <Policies agency={agency} creating={false} onCreatingChange={() => {}} onUpload={() => {}} notify={notify} businessYear={year} periodControls={controls} />
}
